import os
import tempfile
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
import uvicorn

os.environ.update(DB_PATH=tempfile.mkdtemp() + "/t.db", TIBBER_BASE_URL="http://127.0.0.1:8899", TZ="Europe/Berlin")
from fastapi.testclient import TestClient  # noqa: E402

from app import main, service, sources  # noqa: E402
from app.errors import AppError  # noqa: E402
from tests import mock  # noqa: E402

TZ = ZoneInfo("Europe/Berlin")
MOCK = "http://127.0.0.1:8899"


@pytest.fixture(scope="session", autouse=True)
def servers():
    s = uvicorn.Server(uvicorn.Config(mock.app, port=8899, log_level="error"))
    threading.Thread(target=s.run, daemon=True).start()
    while not s.started:
        time.sleep(.05)


@pytest.fixture
def c(monkeypatch):
    mock.reset()
    monkeypatch.setenv("APP_PASSWORD", "test-passwort")
    monkeypatch.setattr(main, "auth", main.Auth(main.store))
    with main.store.conn() as db:
        for t in ("settings", "schedules", "runs", "account", "sessions"):
            db.execute(f"DELETE FROM {t}")
    c = TestClient(main.app, headers={"X-App": "1"})  # ohne "with": der Zeitplaner-Thread startet nicht
    assert c.post("/api/login", json=dict(user="admin", password="test-passwort")).status_code == 200
    r = c.put("/api/settings", json=dict(source="openhab", source_url=MOCK, source_item="Stromzaehler_Bezug",
                                         tibber_email="a@b.de", tibber_password="geheim"))
    assert r.status_code == 200
    return c


def ts(s):
    return datetime.fromisoformat(s).replace(tzinfo=TZ).timestamp()


@pytest.mark.parametrize("repeat,start,hhmm,after,want", [
    ("once", "2026-12-31", "23:45", "2026-12-24T09:00", "2026-12-31T23:45"),
    ("once", "2026-12-01", "23:45", "2026-12-24T09:00", None),
    ("daily", "2026-12-01", "08:00", "2026-12-24T09:00", "2026-12-25T08:00"),
    ("daily", "2027-01-05", "08:00", "2026-12-24T09:00", "2027-01-05T08:00"),
    ("weekly", "2026-12-21", "08:00", "2026-12-24T09:00", "2026-12-28T08:00"),
    ("monthly", "2026-12-31", "23:45", "2027-01-31T23:45", "2027-02-28T23:45"),
    ("monthly", "2026-12-01", "00:05", "2026-12-24T09:00", "2027-01-01T00:05"),
    ("month_end", "2026-12-24", "23:45", "2028-02-01T00:00", "2028-02-29T23:45"),
    ("daily", "2027-03-01", "12:00", "2027-03-27T12:00", "2027-03-28T12:00"),   # Sommerzeit
    ("daily", "2027-10-01", "12:00", "2027-10-30T12:00", "2027-10-31T12:00"),   # Winterzeit
])
def test_next_run(repeat, start, hhmm, after, want):
    assert service.next_run(repeat, start, hhmm, ts(after), TZ) == (ts(want) if want else None)


@pytest.mark.parametrize("state,unit,default,want", [
    ("45678.94 kWh", None, "kWh", 45678.94), ("45678940", "Wh", "kWh", 45678.94), ("1.5E+4 kWh", None, "kWh", 15000),
    ("45.5 MWh", None, "kWh", 45500), ("12345600", None, "Wh", 12345.6), ("0", None, "kWh", 0)])
def test_parse(state, unit, default, want):
    assert sources.parse_kwh(state, unit, default) == pytest.approx(want)


@pytest.mark.parametrize("bad", ["ON", "21 °C", "-5 kWh", "", "1.234,5 kWh", "nan"])
def test_parse_bad(bad):
    with pytest.raises(AppError):
        sources.parse_kwh(bad, None, "kWh")


def test_rounding():
    assert service.to_int(45678.94, "down") == 45678
    assert service.to_int(45678.5, "half_up") == 45679
    assert service.to_int(12345.9999999999, "down") == 12346


def test_send_openhab(c):
    r = c.post("/api/send", json={}).json()
    assert r["status"] == "ok" and r["message"] == "Zählerstand gespeichert"
    today = datetime.now(TZ).date().isoformat()
    assert mock.S["sent"] == [{"meterId": "m1", "registerId": "1-0:1.8.0", "readingDate": today, "value": 45678}]
    assert c.post("/api/send", json={}).json()["status"] == "skipped"
    assert len(mock.S["sent"]) == 1


def test_send_homeassistant(c):
    c.put("/api/settings", json=dict(source="homeassistant", source_item="sensor.zaehler", source_token="falsch"))
    assert "Token" in c.post("/api/send", json={}).json()["message"]
    c.put("/api/settings", json=dict(source_token="ha-token"))
    assert [i["id"] for i in c.get("/api/items").json()] == ["sensor.zaehler"]
    assert c.post("/api/send", json={}).json()["value"] == 45678


def test_plausibility(c):
    c.post("/api/send", json={})
    for bad in ("45000 kWh", "99999 kWh"):
        mock.S["state"] = bad
        assert c.post("/api/send", json={}).json()["status"] == "error"
    assert len(mock.S["sent"]) == 1
    mock.S["state"] = "12 kWh"  # Zählerwechsel
    assert c.post("/api/send", json={"force": True}).json()["status"] == "ok"


@pytest.mark.parametrize("state", ["NULL", "UNDEF"])
def test_no_value(c, state):
    mock.S["state"] = state
    assert c.post("/api/send", json={}).json()["status"] == "error"
    assert not mock.S["sent"]


def test_reject_and_meters(c):
    mock.S["reject"] = "Datum liegt zu weit zurück"
    assert "Datum liegt" in c.post("/api/send", json={}).json()["message"]
    mock.S.update(reject=None, meters=[("m1", ["ht", "nt"])])
    assert "mehrere Zählwerke" in c.post("/api/send", json={}).json()["message"]
    c.put("/api/settings", json=dict(tibber_meter_id="m1", tibber_register_id="nt"))
    c.post("/api/send", json={})
    assert mock.S["sent"][0]["registerId"] == "nt"


def test_secrets_hidden_and_kept(c):
    assert "geheim" not in c.get("/api/state").text
    c.put("/api/settings", json=dict(tibber_password=""))
    assert main.store.settings()["tibber_password"] == "geheim"
    assert os.stat(main.store.path).st_mode & 0o77 == 0


def test_schedules(c):
    body = dict(repeat="once", dates=["2099-01-01", "2099-01-02"], times=["08:00", "20:15"])
    assert c.post("/api/schedules", json=body).json()["added"] == 4
    assert c.post("/api/schedules", json=body).json()["added"] == 0
    assert "Vergangenheit" in c.post("/api/schedules", json={**body, "dates": ["2020-01-01"]}).json()["detail"]
    assert c.post("/api/schedules", json={**body, "dates": ["2099-02-30"]}).status_code == 422
    assert len(c.get("/api/state").json()["schedules"]) == 4


def add(c, repeat="daily"):
    c.post("/api/schedules", json=dict(repeat=repeat, dates=["2099-01-01"], times=["08:00"]))
    s = main.store.schedules()[0]
    return s["id"], s["next_run"]


def test_scheduler_runs_once_and_advances(c):
    sid, due = add(c)
    main.service.tick(due - 1)
    assert not mock.S["sent"]
    main.service.tick(due)
    main.service.tick(due + 5)
    assert len(mock.S["sent"]) == 1 and main.store.schedule(sid)["next_run"] == due + 86400


def test_once_is_finished(c):
    sid, due = add(c, "once")
    main.service.tick(due)
    s = main.store.schedule(sid)
    assert s["next_run"] is None and not s["enabled"]


def test_retry_then_success(c):
    sid, due = add(c)
    mock.S["gql_down"] = 1
    main.service.tick(due)
    assert main.store.schedule(sid)["retry_at"] == due + 900
    main.service.tick(due + 899)
    assert not mock.S["sent"]
    main.service.tick(due + 900)
    s = main.store.schedule(sid)
    assert len(mock.S["sent"]) == 1 and s["retry_at"] is None and s["attempt"] == 0


def test_retry_gives_up(c):
    sid, due = add(c)
    mock.S["gql_down"] = 99
    for i in range(20):
        main.service.tick(due + i * 900)
    assert len(main.store.runs()) == 6 and main.store.schedule(sid)["next_run"] == due + 86400


def test_wrong_password_no_retry(c):
    sid, due = add(c)
    c.put("/api/settings", json=dict(tibber_password="falsch"))
    main.service.tick(due)
    assert main.store.schedule(sid)["retry_at"] is None and mock.S["logins"] == 1


def test_catchup(c):
    sid, due = add(c)
    main.service.tick(due + 3600)          # kurz verpasst: nachholen
    assert len(mock.S["sent"]) == 1
    main.service.tick(due + 86400 * 3 + 13 * 3600)   # zu lange her: nur protokollieren
    assert len(mock.S["sent"]) == 1 and main.store.runs(1)[0]["status"] == "missed"


def test_paused(c):
    sid, due = add(c)
    c.patch(f"/api/schedules/{sid}", json={"enabled": False})
    main.service.tick(due)
    assert not main.store.runs()


def anon(**kw):
    return TestClient(main.app, headers={"X-App": "1"}, follow_redirects=False, **kw)


def test_guard(c):
    a = anon()
    assert a.get("/").headers["location"] == "/login"
    for method, path in (("GET", "/api/state"), ("GET", "/api/runs"), ("POST", "/api/send"), ("PUT", "/api/settings"),
                         ("POST", "/api/password"), ("DELETE", "/api/schedules/1")):
        assert a.request(method, path, json={}).status_code == 401
    assert a.get("/healthz").status_code == a.get("/login").status_code == a.get("/static/login.js").status_code == 200
    a.cookies.set(main.COOKIE, "erfunden")
    assert a.get("/api/state").status_code == 401
    assert c.post("/api/send", json={}, headers={"X-App": ""}).status_code == 403
    assert a.post("/api/setup", json=dict(user="x", password="12345678")).status_code == 409


def test_login_logout_and_cookie(c):
    a = anon()
    assert a.post("/api/login", json=dict(user="admin", password="falsch")).status_code == 403
    assert a.post("/api/login", json=dict(user="anderer", password="test-passwort")).status_code == 403
    r = a.post("/api/login", json=dict(user="admin", password="test-passwort"))
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Max-Age" not in cookie and "Secure" not in cookie
    r = a.post("/api/login", json=dict(user="admin", password="test-passwort", remember=True), headers={"X-Forwarded-Proto": "https"})
    assert "Max-Age=2592000" in r.headers["set-cookie"] and "Secure" in r.headers["set-cookie"]
    old = c.cookies[main.COOKIE]
    c.post("/api/logout")
    c.cookies.set(main.COOKIE, old)
    assert c.get("/api/state").status_code == 401   # auch serverseitig beendet


def test_expired_and_changed_password(c, monkeypatch):
    assert c.get("/api/state").status_code == 200
    monkeypatch.setenv("APP_PASSWORD", "neues-passwort")
    assert c.get("/api/state").status_code == 401
    monkeypatch.setenv("APP_PASSWORD", "test-passwort")
    with main.store.conn() as db:
        db.execute("UPDATE sessions SET expires=1")
    assert c.get("/api/state").status_code == 401


def test_throttle(c):
    a = anon()
    for _ in range(5):
        assert a.post("/api/login", json=dict(user="admin", password="x")).status_code == 403
    assert a.post("/api/login", json=dict(user="admin", password="test-passwort")).status_code == 429
    main.auth.blocked_until = 0
    assert a.post("/api/login", json=dict(user="admin", password="test-passwort")).status_code == 200


def test_setup_and_change(c, monkeypatch):
    monkeypatch.delenv("APP_PASSWORD")
    a, b = anon(), anon()
    assert a.get("/api/auth").json() == {"setup": True} and a.get("/api/state").status_code == 401
    assert a.post("/api/setup", json=dict(user="andre", password="kurz")).status_code == 422
    assert a.post("/api/setup", json=dict(user="andre", password="lang-genug")).status_code == 200
    assert a.get("/api/state").status_code == 200 and "lang-genug" not in str(main.store.account())
    assert b.post("/api/setup", json=dict(user="x", password="lang-genug")).status_code == 409
    assert b.post("/api/login", json=dict(user="andre", password="lang-genug")).status_code == 200
    assert a.post("/api/password", json=dict(current="falsch", new="noch-laenger")).status_code == 403
    assert a.post("/api/password", json=dict(current="lang-genug", new="noch-laenger")).status_code == 200
    assert a.get("/api/state").status_code == 200 and b.get("/api/state").status_code == 401
    main.store.delete_account()
    assert a.get("/api/state").status_code == 401 and a.get("/api/auth").json() == {"setup": True}


def test_run_pages(c):
    assert c.get("/api/runs").json() == {"runs": [], "page": 1, "pages": 1, "total": 0}
    for i in range(51):
        main.store.add_run(ts=i, origin="Test", status="error", message=str(i))
    pages = [c.get(f"/api/runs?page={p}").json() for p in (1, 2, 3, 99, -1)]
    assert [len(p["runs"]) for p in pages] == [25, 25, 1, 1, 25]
    assert pages[0]["runs"][0]["message"] == "50" and pages[1]["runs"][0]["message"] == "25"
    assert pages[3]["page"] == pages[3]["pages"] == 3
