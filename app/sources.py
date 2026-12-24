"""Liest den Zählerstand aus openHAB oder Home Assistant."""
import math
import re
from urllib.parse import quote

import httpx

from .errors import AppError

NAMES = {"openhab": "openHAB", "homeassistant": "Home Assistant"}
FACTORS = {"wh": 0.001, "kwh": 1.0, "mwh": 1000.0}
STATE = re.compile(r"^\s*([+-]?\d+(?:[.,]\d+)?(?:[eE][+-]?\d+)?)\s*([^\d\s]\S*)?\s*$")


def parse_kwh(state, unit: str | None, default_unit: str) -> float:
    """'12345.6 kWh', '12345600' + 'Wh' usw. in kWh umrechnen."""
    m = STATE.match(str(state))
    if not m:
        raise AppError(f"Das Item liefert keinen Zahlenwert, sondern „{state}“.")
    unit = m.group(2) or unit or default_unit
    factor = FACTORS.get(unit.lower())
    if factor is None:
        raise AppError(f"Die Einheit „{unit}“ passt nicht zu einem Zählerstand (erwartet: Wh, kWh oder MWh).", retry=False)
    value = float(m.group(1).replace(",", ".")) * factor
    if not math.isfinite(value) or value < 0:
        raise AppError(f"Der Zählerstand „{state}“ ist ungültig.")
    return value


def _get(cfg: dict, path: str, params: dict | None = None):
    name = NAMES[cfg["source"]]
    if not cfg["source_url"]:
        raise AppError(f"Die Adresse von {name} fehlt in den Einstellungen.", retry=False)
    headers = {"Accept": "application/json"}
    if cfg["source_token"]:
        headers["Authorization"] = f"Bearer {cfg['source_token']}"
    try:
        r = httpx.get(cfg["source_url"].rstrip("/") + path, params=params, headers=headers, timeout=20,
                      verify=cfg["source_verify_tls"], follow_redirects=False)
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        raise AppError(f"{name} ist unter {cfg['source_url']} nicht erreichbar: {e or type(e).__name__}") from e
    if r.status_code in (401, 403):
        raise AppError(f"{name} lehnt den Zugriff ab (HTTP {r.status_code}). Prüfe den API-Token.", retry=False)
    if r.status_code == 404:
        raise AppError(f"{name} kennt „{cfg['source_item']}“ nicht (HTTP 404). Prüfe Item und Adresse.", retry=False)
    if r.status_code != 200:
        raise AppError(f"{name} antwortet mit HTTP {r.status_code}. Prüfe die Adresse.")
    try:
        return r.json()
    except ValueError as e:
        raise AppError(f"{name} liefert keine gültige Antwort. Prüfe die Adresse.") from e


def read_kwh(cfg: dict) -> float:
    if not cfg["source_item"]:
        raise AppError("In den Einstellungen ist noch kein Item ausgewählt.", retry=False)
    item = quote(cfg["source_item"], safe="")
    if cfg["source"] == "openhab":
        data = _get(cfg, f"/rest/items/{item}")
        unit = None
    else:
        data = _get(cfg, f"/api/states/{item}")
        unit = (data.get("attributes") or {}).get("unit_of_measurement")
    state = data.get("state")
    if state in (None, "NULL", "UNDEF", "unavailable", "unknown", ""):
        raise AppError(f"„{cfg['source_item']}“ hat gerade keinen Wert ({state}).")
    return parse_kwh(state, unit, cfg["source_unit"])


def list_items(cfg: dict) -> list[dict]:
    """Alle Items mit Zahlenwert, Energie-Items zuerst."""
    cfg = {**cfg, "source_item": "die Item-Liste"}
    out = []
    if cfg["source"] == "openhab":
        for i in _get(cfg, "/rest/items", {"fields": "name,label,type,state"}):
            if str(i.get("type", "")).startswith("Number"):
                out.append({"id": i["name"], "label": i.get("label") or "", "state": i.get("state") or "",
                            "energy": i["type"] == "Number:Energy"})
    else:
        for e in _get(cfg, "/api/states"):
            a = e.get("attributes") or {}
            unit = a.get("unit_of_measurement") or ""
            if not e["entity_id"].startswith(("sensor.", "input_number.", "number.")):
                continue
            if unit.lower() not in FACTORS and not (unit == "" and STATE.match(str(e.get("state")))):
                continue
            out.append({"id": e["entity_id"], "label": a.get("friendly_name") or "",
                        "state": f"{e.get('state')} {unit}".strip(), "energy": unit.lower() in FACTORS})
    return sorted(out, key=lambda i: (not i["energy"], i["id"].lower()))
