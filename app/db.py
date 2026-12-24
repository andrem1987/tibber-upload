"""SQLite-Ablage für Einstellungen, Zeitpunkte und Protokoll."""
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

DEFAULTS = {
    "source": "openhab",          # openhab | homeassistant
    "source_url": "",
    "source_token": "",
    "source_item": "",
    "source_verify_tls": True,
    "source_unit": "kWh",         # gilt nur, wenn das Item keine Einheit liefert
    "tibber_email": "",
    "tibber_password": "",
    "tibber_meter_id": "",        # leer = automatisch
    "tibber_register_id": "",
    "rounding": "down",           # down | half_up
    "max_kwh_per_day": 200,       # 0 = keine Prüfung
    "retry_count": 5,
    "retry_minutes": 15,
    "catchup_hours": 12,
}
SECRETS = ("source_token", "tibber_password")
# Diese Werte lassen sich auch über Umgebungsvariablen vorgeben (haben dann Vorrang).
ENV = {k: k.upper() for k in (
    "source", "source_url", "source_token", "source_item", "tibber_email", "tibber_password")}

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS account (id INTEGER PRIMARY KEY CHECK (id = 1), user TEXT NOT NULL, hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (key TEXT PRIMARY KEY, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS schedules (
  id INTEGER PRIMARY KEY, repeat TEXT NOT NULL, date TEXT NOT NULL, time TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1, next_run REAL, retry_at REAL, attempt INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, origin TEXT NOT NULL, status TEXT NOT NULL,
  raw REAL, value INTEGER, reading_date TEXT, message TEXT NOT NULL);
"""


class Store:
    def __init__(self, path: str):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.conn() as c:
            c.executescript(SCHEMA)
        os.chmod(path, 0o600)

    @contextmanager
    def conn(self):
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        try:
            with c:
                yield c
        finally:
            c.close()

    # --- Einstellungen ---
    def settings(self) -> dict:
        with self.conn() as c:
            saved = {r["key"]: json.loads(r["value"]) for r in c.execute("SELECT * FROM settings")}
        out = {**DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS}}
        out.update({k: os.environ[k.upper()] for k in self.env_keys()})
        return out

    @staticmethod
    def env_keys() -> list[str]:
        return [k for k, name in ENV.items() if os.environ.get(name)]

    def save_settings(self, values: dict):
        with self.conn() as c:
            for k, v in values.items():
                if k in DEFAULTS:
                    c.execute("INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                              (k, json.dumps(v)))

    # --- Zugang und Sitzungen ---
    def account(self) -> tuple[str, str] | None:
        with self.conn() as c:
            r = c.execute("SELECT user, hash FROM account").fetchone()
        return (r["user"], r["hash"]) if r else None

    def save_account(self, user: str, digest: str):
        with self.conn() as c:
            c.execute("INSERT OR REPLACE INTO account VALUES (1,?,?)", (user, digest))

    def delete_account(self):
        with self.conn() as c:
            c.execute("DELETE FROM account")
            c.execute("DELETE FROM sessions")

    def add_session(self, key: str, expires: float):
        with self.conn() as c:
            c.execute("DELETE FROM sessions WHERE expires < ?", (time.time(),))
            c.execute("INSERT INTO sessions VALUES (?,?)", (key, expires))

    def session_valid(self, key: str) -> bool:
        with self.conn() as c:
            return bool(c.execute("SELECT 1 FROM sessions WHERE key=? AND expires>?", (key, time.time())).fetchone())

    def delete_session(self, key: str):
        with self.conn() as c:
            c.execute("DELETE FROM sessions WHERE key=?", (key,))

    # --- Zeitpunkte ---
    def schedules(self) -> list[dict]:
        with self.conn() as c:
            return [dict(r) for r in c.execute(
                "SELECT * FROM schedules ORDER BY next_run IS NULL, next_run, id")]

    def schedule(self, sid: int) -> dict | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM schedules WHERE id=?", (sid,)).fetchone()
        return dict(r) if r else None

    def add_schedule(self, repeat, date, time, next_run) -> int:
        with self.conn() as c:
            return c.execute("INSERT INTO schedules(repeat,date,time,next_run) VALUES (?,?,?,?)",
                             (repeat, date, time, next_run)).lastrowid

    def update_schedule(self, sid: int, **f):
        cols = ",".join(f"{k}=?" for k in f)
        with self.conn() as c:
            c.execute(f"UPDATE schedules SET {cols} WHERE id=?", (*f.values(), sid))

    def delete_schedule(self, sid: int):
        with self.conn() as c:
            c.execute("DELETE FROM schedules WHERE id=?", (sid,))

    # --- Protokoll ---
    def add_run(self, **f) -> dict:
        with self.conn() as c:
            rid = c.execute(f"INSERT INTO runs({','.join(f)}) VALUES ({','.join('?' * len(f))})",
                            tuple(f.values())).lastrowid
            c.execute("DELETE FROM runs WHERE status != 'ok' AND id <= ? - 1000", (rid,))
            return dict(c.execute("SELECT * FROM runs WHERE id=?", (rid,)).fetchone())

    def runs(self, limit=50, offset=0) -> list[dict]:
        with self.conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset))]

    def count_runs(self) -> int:
        with self.conn() as c:
            return c.execute("SELECT COUNT(*) FROM runs").fetchone()[0]

    def last_ok(self) -> dict | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM runs WHERE status='ok' ORDER BY id DESC LIMIT 1").fetchone()
        return dict(r) if r else None
