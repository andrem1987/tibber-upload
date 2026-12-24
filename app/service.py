"""Terminberechnung, Übermittlung und Zeitplaner."""
import calendar
import logging
import math
import threading
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import sources
from .db import Store
from .errors import AppError
from .tibber import Tibber

log = logging.getLogger("tibber-zaehlerstand")
REPEATS = ("once", "daily", "weekly", "monthly", "month_end")


def next_run(repeat: str, start: str, hhmm: str, after: float, tz: ZoneInfo) -> float | None:
    """Nächster Termin (Unix-Zeit) nach `after`; None, wenn keiner mehr kommt."""
    first = date.fromisoformat(start)
    h, m = map(int, hhmm.split(":"))
    day = max(first, datetime.fromtimestamp(after, tz).date())
    if repeat == "once":
        day = first
    for _ in range(1 if repeat == "once" else 63):
        last = calendar.monthrange(day.year, day.month)[1]
        hit = (repeat in ("once", "daily")
               or repeat == "weekly" and day.weekday() == first.weekday()
               or repeat == "monthly" and day.day == min(first.day, last)
               or repeat == "month_end" and day.day == last)
        if hit:
            ts = datetime(day.year, day.month, day.day, h, m, tzinfo=tz).timestamp()
            if ts > after:
                return ts
        day += timedelta(days=1)
    return None


def to_int(kwh: float, rounding: str) -> int:
    # round(…, 6) fängt Fließkomma-Reste aus der Wh-Umrechnung ab (12345.999999999 -> 12346).
    return math.floor(round(kwh, 6) + (0.5 if rounding == "half_up" else 0))


class Service:
    def __init__(self, store: Store, tz: ZoneInfo):
        self.store, self.tz = store, tz
        self.lock = threading.Lock()
        self.stop = threading.Event()

    def check(self, kwh: float, value: int, today: str, cfg: dict):
        last = self.store.last_ok()
        if not last:
            return
        if value < last["value"]:
            raise AppError(f"Der Zählerstand {value} kWh ist kleiner als der zuletzt gesendete ({last['value']} kWh).")
        limit = float(cfg["max_kwh_per_day"])
        days = max(1, (date.fromisoformat(today) - date.fromisoformat(last["reading_date"])).days)
        if limit and value - last["value"] > limit * days:
            raise AppError(f"Der Zählerstand {value} kWh liegt {value - last['value']} kWh über dem letzten "
                           f"({days} Tag{'e' if days > 1 else ''}). Erlaubt sind {limit:g} kWh pro Tag.")

    def send(self, origin: str, force: bool = False) -> tuple[dict, bool]:
        """Liest, prüft und sendet. Liefert (Protokolleintrag, Wiederholung sinnvoll)."""
        with self.lock:
            today = datetime.now(self.tz).date().isoformat()
            info = {"raw": None, "value": None, "reading_date": today}
            retry = False
            try:
                cfg = self.store.settings()
                kwh = sources.read_kwh(cfg)
                value = to_int(kwh, cfg["rounding"])
                info.update(raw=kwh, value=value)
                last = self.store.last_ok()
                if not force and last and (last["value"], last["reading_date"]) == (value, today):
                    status, msg = "skipped", "Dieser Stand wurde heute schon gesendet."
                else:
                    if not force:
                        self.check(kwh, value, today, cfg)
                    tibber = Tibber(cfg)
                    status, msg = "ok", tibber.send(tibber.pick(cfg), today, value) or "Von Tibber angenommen."
            except AppError as e:
                status, msg, retry = "error", str(e), e.retry
            except Exception as e:  # noqa: BLE001 - der Zeitplaner darf nie stehen bleiben
                log.exception("Unerwarteter Fehler")
                status, msg, retry = "error", f"Unerwarteter Fehler: {type(e).__name__}: {e}", True
            log.log(logging.ERROR if status == "error" else logging.INFO, "%s: %s kWh – %s", origin, info["value"], msg)
            return self.store.add_run(ts=time.time(), origin=origin, status=status, message=msg, **info), retry

    def tick(self, now: float | None = None):
        now = now or time.time()
        for s in self.store.schedules():
            due = s["retry_at"] or s["next_run"]
            if s["enabled"] and due and due <= now:
                self._run(s, now)

    def _run(self, s: dict, now: float):
        cfg = self.store.settings()
        planned = datetime.fromtimestamp(s["next_run"], self.tz).strftime("%d.%m.%Y %H:%M")
        attempt, retry = s["attempt"] + 1, False
        if now - s["next_run"] > float(cfg["catchup_hours"]) * 3600 + 60 and not s["attempt"]:
            self.store.add_run(ts=now, origin="Zeitplan", status="missed", message=(
                f"Termin {planned} verpasst, weil die App nicht lief."))
        else:
            _, retry = self.send("Zeitplan" if attempt == 1 else f"Zeitplan, Versuch {attempt}")
        # Zwischenzeitlich gelöschte oder geänderte Termine nicht überschreiben.
        cur = self.store.schedule(s["id"])
        if not cur or cur["next_run"] != s["next_run"] or not cur["enabled"]:
            return
        if retry and attempt <= int(cfg["retry_count"]):
            self.store.update_schedule(s["id"], attempt=attempt, retry_at=now + int(cfg["retry_minutes"]) * 60)
            return
        nxt = next_run(s["repeat"], s["date"], s["time"], max(now, s["next_run"]), self.tz)
        self.store.update_schedule(s["id"], attempt=0, retry_at=None, next_run=nxt, enabled=int(nxt is not None))

    def loop(self):
        while not self.stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                log.exception("Fehler im Zeitplaner")
            self.stop.wait(5)
