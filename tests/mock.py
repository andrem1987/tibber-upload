"""Nachbau von openHAB, Home Assistant und der Tibber-App-Schnittstelle für Tests."""
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

app = FastAPI()
S = {}


def reset():
    S.clear()
    S.update(state="45678.94 kWh", ha=("45678940", "Wh"), sent=[], logins=0, gql_down=0, reject=None,
             meters=[("m1", ["1-0:1.8.0"])], homes=[("m1", "1EMH0012345678")])


reset()


@app.get("/rest/items")
def oh_items():
    return [{"name": "Licht_Alle", "type": "Switch", "state": "ON"},
            {"name": "Aussentemperatur", "label": "Außen", "type": "Number:Temperature", "state": "3 °C"},
            {"name": "Stromzaehler_Bezug", "label": "Zählerstand Bezug", "type": "Number:Energy", "state": S["state"]}]


@app.get("/rest/items/{name}")
def oh_item(name: str):
    if name != "Stromzaehler_Bezug":
        return JSONResponse({"error": {"message": "not found"}}, 404)
    return {"name": name, "type": "Number:Energy", "state": S["state"]}


def ha_state():
    return {"entity_id": "sensor.zaehler", "state": S["ha"][0],
            "attributes": {"unit_of_measurement": S["ha"][1], "friendly_name": "Zähler"}}


@app.get("/api/states")
def ha_all(r: Request):
    if r.headers.get("authorization") != "Bearer ha-token":
        return JSONResponse({}, 401)
    return [ha_state(), {"entity_id": "light.x", "state": "on", "attributes": {}}]


@app.get("/api/states/{e}")
def ha_one(e: str, r: Request):
    if r.headers.get("authorization") != "Bearer ha-token":
        return JSONResponse({}, 401)
    return ha_state()


@app.post("/v1/login.credentials")
async def login(r: Request):
    S["logins"] += 1
    if (await r.json()) != {"email": "a@b.de", "password": "geheim"}:
        return JSONResponse({"message": "nope"}, 400)
    return {"token": "T"}


@app.post("/v4/gql")
async def gql(r: Request):
    if S["gql_down"]:
        S["gql_down"] -= 1
        return JSONResponse({}, 503)
    if r.headers.get("authorization") != "Bearer T":
        return JSONResponse({}, 401)
    b = await r.json()
    if "addMeterReadings" in b["query"]:
        if S["reject"]:
            return {"data": {"me": {"addMeterReadings": {"success": None, "error": {
                "statusCode": 400, "title": "Ungültig", "message": S["reject"]}}}}}
        S["sent"].append(b["variables"])
        return {"data": {"me": {"addMeterReadings": {"error": None, "success": {
            "title": "Danke", "descriptionHtml": "<p>Zählerstand gespeichert</p>"}}}}}
    return {"data": {"me": {
        "meters": {"items": [{"meter": {"id": i, "registers": [{"id": x} for x in regs]}} for i, regs in S["meters"]]},
        "homes": [{"id": "h", "currentMeter": {"id": i, "meterNo": n}} for i, n in S["homes"]] + [{"id": "h2", "currentMeter": None}]}}}
