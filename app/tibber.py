"""Anbindung an die inoffizielle Schnittstelle der Tibber-App.

Die offizielle Tibber-API (api.tibber.com) nimmt keine Zählerstände an: die Mutation
sendMeterReading ist abgeschaltet. Endpunkte und Felder hier entsprechen dem, was die
Projekte MarvinEis/tibber_reading_uploader und micw/tibber-meter-uploader verwenden.
Ändert Tibber die Schnittstelle, ist nur diese Datei anzupassen.
"""
import os
import re

import httpx

from .errors import AppError

BASE = os.environ.get("TIBBER_BASE_URL", "https://app.tibber.com").rstrip("/")

METERS = """query MeterInfo { me {
  meters { items { meter { id registers { id } } } }
  homes { id currentMeter { id meterNo } }
} }"""

ADD = """mutation AddMeterReadings($meterId: String!, $readingDate: String!, $registerId: String!, $value: Float!) {
  me { addMeterReadings(meterId: $meterId, readingDate: $readingDate, readings: [{ id: $registerId, value: $value }]) {
    success { title descriptionHtml }
    error { statusCode title message }
  } }
}"""


def _post(path: str, body: dict, token: str | None = None) -> httpx.Response:
    headers = {"User-Agent": "tibber-zaehlerstand/1.0"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        r = httpx.post(BASE + path, json=body, headers=headers, timeout=30)
    except httpx.HTTPError as e:
        raise AppError(f"Tibber ist nicht erreichbar: {e or type(e).__name__}") from e
    if r.status_code == 429 or r.status_code >= 500:
        raise AppError(f"Tibber ist gerade nicht verfügbar (HTTP {r.status_code}).")
    return r


def _json(r: httpx.Response) -> dict:
    try:
        data = r.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise AppError(f"Tibber liefert keine gültige Antwort (HTTP {r.status_code}). "
                       "Möglicherweise hat sich die Schnittstelle geändert.", retry=False)
    return data


class Tibber:
    def __init__(self, cfg: dict):
        if not cfg["tibber_email"] or not cfg["tibber_password"]:
            raise AppError("Die Tibber-Zugangsdaten fehlen in den Einstellungen.", retry=False)
        r = _post("/v1/login.credentials", {"email": cfg["tibber_email"], "password": cfg["tibber_password"]})
        if r.status_code in (400, 401, 403):
            # Nicht wiederholen, damit das Konto nicht gesperrt wird.
            raise AppError(f"Tibber lehnt die Anmeldung ab (HTTP {r.status_code}). Prüfe E-Mail und Passwort.", retry=False)
        self.token = _json(r).get("token")
        if r.status_code != 200 or not self.token:
            raise AppError(f"Die Tibber-Anmeldung liefert keinen Token (HTTP {r.status_code}).", retry=False)

    def _gql(self, query: str, variables: dict | None = None) -> dict:
        r = _post("/v4/gql", {"query": query, "variables": variables or {}}, self.token)
        data = _json(r)
        if data.get("errors"):
            msg = "; ".join(str(e.get("message", e)) if isinstance(e, dict) else str(e) for e in data["errors"])
            raise AppError(f"Tibber meldet einen Fehler: {msg}", retry=False)
        if r.status_code != 200:
            raise AppError(f"Tibber antwortet mit HTTP {r.status_code}.", retry=False)
        return (data.get("data") or {}).get("me") or {}

    def meters(self) -> list[dict]:
        """Alle Zählwerke; die aktuell einem Zuhause zugeordneten zuerst."""
        me = self._gql(METERS)
        current = {h["currentMeter"]["id"]: h["currentMeter"].get("meterNo")
                   for h in me.get("homes") or [] if h and h.get("currentMeter")}
        out = []
        for item in (me.get("meters") or {}).get("items") or []:
            meter = (item or {}).get("meter") or {}
            for reg in meter.get("registers") or []:
                out.append({"meter_id": meter["id"], "register_id": reg["id"],
                            "meter_no": current.get(meter["id"]) or "", "current": meter["id"] in current})
        return sorted(out, key=lambda m: not m["current"])

    def pick(self, cfg: dict) -> dict:
        meters = self.meters()
        if cfg["tibber_register_id"]:
            for m in meters:
                if (m["meter_id"], m["register_id"]) == (cfg["tibber_meter_id"], cfg["tibber_register_id"]):
                    return m
            raise AppError("Der gewählte Zähler ist im Tibber-Konto nicht mehr vorhanden. "
                           "Wähle ihn in den Einstellungen neu aus.", retry=False)
        current = [m for m in meters if m["current"]]
        if not current:
            raise AppError("Im Tibber-Konto gibt es keinen Zähler für die Selbstablesung.", retry=False)
        if len(current) > 1:
            raise AppError("Im Tibber-Konto gibt es mehrere Zählwerke. "
                           "Wähle in den Einstellungen das richtige aus.", retry=False)
        return current[0]

    def send(self, meter: dict, date: str, value: int) -> str:
        me = self._gql(ADD, {"meterId": meter["meter_id"], "registerId": meter["register_id"],
                             "readingDate": date, "value": value})
        res = me.get("addMeterReadings") or {}
        if res.get("error"):
            e = res["error"]
            text = " ".join(t for t in (e.get("title"), e.get("message")) if t)
            raise AppError(f"Tibber hat den Zählerstand abgelehnt: {text or e.get('statusCode')}", retry=False)
        if not res.get("success"):
            raise AppError("Tibber hat den Zählerstand nicht bestätigt. Prüfe ihn in der Tibber-App.", retry=False)
        s = res["success"]
        return re.sub(r"<[^>]+>", " ", s.get("descriptionHtml") or s.get("title") or "").strip()
