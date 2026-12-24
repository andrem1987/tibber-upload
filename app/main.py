import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints

from . import sources
from .auth import COOKIE, Auth
from .db import SECRETS, Store
from .errors import AppError
from .service import Service, next_run, to_int
from .tibber import Tibber

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)

TZ_NAME = os.environ.get("TZ") or "Europe/Berlin"
TZ = ZoneInfo(TZ_NAME)
PUBLIC = ("/healthz", "/login", "/api/auth", "/api/login", "/api/setup")
PAGE_SIZE = 25  # Protokolleinträge pro Seite
STATIC = Path(__file__).parent / "static"
store = Store(os.environ.get("DB_PATH") or "/data/app.db")
service = Service(store, TZ)
auth = Auth(store)


@asynccontextmanager
async def lifespan(_):
    threading.Thread(target=service.loop, daemon=True).start()
    yield
    service.stop.set()


app = FastAPI(title="Tibber Zählerstand", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    # Eigener Header verhindert, dass fremde Webseiten im Browser Aktionen auslösen.
    if request.method not in ("GET", "HEAD") and request.headers.get("x-app") != "1":
        return JSONResponse({"detail": "Header X-App fehlt."}, 403)
    if path not in PUBLIC and not path.startswith("/static/") and not auth.valid(request.cookies.get(COOKIE)):
        if path.startswith("/api/"):
            return JSONResponse({"detail": "Bitte melde dich an."}, 401)
        return RedirectResponse("/login", 303)
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'self'")
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.exception_handler(AppError)
async def app_error(_, e: AppError):
    return JSONResponse({"detail": str(e)}, 502)


# --- Modelle ---
Day = Annotated[str, StringConstraints(pattern=r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")]
Clock = Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]
Repeat = Literal["once", "daily", "weekly", "monthly", "month_end"]


User = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
NewPassword = Annotated[str, StringConstraints(min_length=8, max_length=200)]


class LoginIn(BaseModel):
    user: str = Field(max_length=100)
    password: str = Field(max_length=200)
    remember: bool = False


class SetupIn(BaseModel):
    user: User
    password: NewPassword


class PasswordIn(BaseModel):
    current: str = Field(max_length=200)
    new: NewPassword


class SettingsIn(BaseModel):
    source: Literal["openhab", "homeassistant"] | None = None
    source_url: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^(https?://\S+)?$")] | None = None
    source_token: str | None = None
    source_item: Annotated[str, StringConstraints(strip_whitespace=True)] | None = None
    source_verify_tls: bool | None = None
    source_unit: Literal["Wh", "kWh", "MWh"] | None = None
    tibber_email: Annotated[str, StringConstraints(strip_whitespace=True)] | None = None
    tibber_password: str | None = None
    tibber_meter_id: str | None = None
    tibber_register_id: str | None = None
    rounding: Literal["down", "half_up"] | None = None
    max_kwh_per_day: float | None = Field(None, ge=0, le=100000)
    retry_count: int | None = Field(None, ge=0, le=50)
    retry_minutes: int | None = Field(None, ge=1, le=720)
    catchup_hours: float | None = Field(None, ge=0, le=168)


class SchedulesIn(BaseModel):
    repeat: Repeat
    dates: list[Day] = Field(min_length=1, max_length=366)
    times: list[Clock] = Field(min_length=1, max_length=24)


class ScheduleIn(BaseModel):
    repeat: Repeat
    date: Day
    time: Clock


class EnabledIn(BaseModel):
    enabled: bool


class SendIn(BaseModel):
    force: bool = False


def compute(repeat: str, day: str, hhmm: str) -> float:
    try:
        nxt = next_run(repeat, day, hhmm, time.time(), TZ)
    except ValueError as e:
        raise HTTPException(422, f"Das Datum {day} gibt es nicht.") from e
    if nxt is None:
        raise HTTPException(422, f"Der Zeitpunkt {day[8:]}.{day[5:7]}.{day[:4]} {hhmm} liegt in der Vergangenheit.")
    return nxt


def key(repeat: str, day: str, hhmm: str) -> tuple:
    """Zwei Zeitpunkte mit gleichem Schlüssel lösen zur selben Zeit aus."""
    d = date.fromisoformat(day)
    part = {"once": day, "daily": "", "weekly": d.weekday(), "monthly": d.day, "month_end": ""}[repeat]
    return repeat, part, hhmm


def public_settings() -> dict:
    s = store.settings()
    for k in SECRETS:
        s[f"{k}_set"] = bool(s.pop(k))
    return s


# --- Anmeldung ---
def open_session(request: Request, response: Response, remember: bool):
    token, ttl = auth.start(remember)
    https = "https" in (request.url.scheme, request.headers.get("x-forwarded-proto"))
    response.set_cookie(COOKIE, token, max_age=ttl if remember else None, httponly=True, samesite="lax", secure=https)


def check_password(user: str, password: str):
    ok, wait = auth.attempt(user, password)
    if wait:
        raise HTTPException(429, f"Zu viele Fehlversuche. Versuche es in {wait} Sekunden noch einmal.")
    if not ok:
        raise HTTPException(403, "Benutzername oder Passwort ist falsch.")


@app.get("/api/auth")
def auth_state():
    return {"setup": auth.credentials() is None}


@app.post("/api/login")
def login(body: LoginIn, request: Request, response: Response):
    check_password(body.user.strip(), body.password)
    open_session(request, response, body.remember)
    return {"ok": True}


@app.post("/api/setup")
def setup(body: SetupIn, request: Request, response: Response):
    with auth.lock:
        if auth.credentials():
            raise HTTPException(409, "Der Zugang ist schon festgelegt. Lade die Seite neu und melde dich an.")
        auth.set_account(body.user, body.password)
    open_session(request, response, False)
    return {"ok": True}


@app.post("/api/logout")
def logout(request: Request, response: Response):
    auth.end(request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE)
    return {"ok": True}


@app.post("/api/password")
def change_password(body: PasswordIn, request: Request, response: Response):
    if auth.from_env():
        raise HTTPException(409, "Das Passwort ist über APP_PASSWORD vorgegeben.")
    user = auth.credentials()[0]
    try:
        check_password(user, body.current)
    except HTTPException as e:
        raise HTTPException(e.status_code, "Das aktuelle Passwort ist falsch." if e.status_code == 403 else e.detail) from e
    auth.set_account(user, body.new)
    open_session(request, response, True)
    return {"ok": True}


@app.get("/login")
def login_page(request: Request):
    if auth.valid(request.cookies.get(COOKIE)):
        return RedirectResponse("/", 303)
    return FileResponse(STATIC / "login.html")


# --- API ---
@app.get("/api/state")
def state():
    return {"settings": public_settings(), "env": store.env_keys(), "schedules": store.schedules(),
            "last_ok": store.last_ok(), "timezone": TZ_NAME, "password_from_env": auth.from_env()}


@app.get("/api/runs")
def runs(page: int = 1):
    total = store.count_runs()
    pages = max(1, -(-total // PAGE_SIZE))
    page = min(max(1, page), pages)
    return {"runs": store.runs(PAGE_SIZE, (page - 1) * PAGE_SIZE), "page": page, "pages": pages, "total": total}


@app.put("/api/settings")
def put_settings(body: SettingsIn):
    # Leere Geheimnisse bedeuten „unverändert lassen“, das Formular zeigt sie nie an.
    store.save_settings({k: v for k, v in body.model_dump(exclude_none=True).items() if v != "" or k not in SECRETS})
    return public_settings()


@app.get("/api/reading")
def reading():
    cfg = store.settings()
    kwh = sources.read_kwh(cfg)
    return {"kwh": kwh, "value": to_int(kwh, cfg["rounding"])}


@app.get("/api/items")
def items():
    return sources.list_items(store.settings())


@app.post("/api/tibber/meters")
def meters():
    return Tibber(store.settings()).meters()


@app.post("/api/schedules")
def add_schedules(body: SchedulesIn):
    seen = {key(s["repeat"], s["date"], s["time"]) for s in store.schedules() if s["next_run"]}
    new = []
    for day in sorted(set(body.dates)):
        for hhmm in sorted(set(body.times)):
            nxt = compute(body.repeat, day, hhmm)
            k = key(body.repeat, day, hhmm)
            if k not in seen:
                seen.add(k)
                new.append((body.repeat, day, hhmm, nxt))
    for row in new:
        store.add_schedule(*row)
    return {"added": len(new)}


def existing(sid: int) -> dict:
    s = store.schedule(sid)
    if not s:
        raise HTTPException(404, "Diesen Zeitpunkt gibt es nicht mehr.")
    return s


@app.put("/api/schedules/{sid}")
def edit_schedule(sid: int, body: ScheduleIn):
    existing(sid)
    nxt = compute(body.repeat, body.date, body.time)
    store.update_schedule(sid, repeat=body.repeat, date=body.date, time=body.time, enabled=1,
                          next_run=nxt, retry_at=None, attempt=0)
    return {"ok": True}


@app.patch("/api/schedules/{sid}")
def toggle_schedule(sid: int, body: EnabledIn):
    s = existing(sid)
    nxt = compute(s["repeat"], s["date"], s["time"]) if body.enabled else s["next_run"]
    store.update_schedule(sid, enabled=int(body.enabled), next_run=nxt, retry_at=None, attempt=0)
    return {"ok": True}


@app.delete("/api/schedules/{sid}")
def delete_schedule(sid: int):
    store.delete_schedule(sid)
    return {"ok": True}


@app.post("/api/send")
def send(body: SendIn):
    return service.send("Manuell", body.force)[0]


@app.get("/healthz")
def healthz():
    """Für Docker und Monitoring; enthält nur den Status der letzten Übermittlung."""
    last = store.runs(1)
    return {"status": "ok", "last_run": last[0]["status"] if last else None,
            "last_run_ts": last[0]["ts"] if last else None}


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
