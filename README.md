# tibber-upload

Web-App im Docker-Container, die den Stand deines Stromzählers aus **openHAB** oder **Home Assistant** liest und zu frei wählbaren Zeitpunkten an **Tibber** sendet.

> **Inoffizielle Schnittstelle:** Die offizielle Tibber-API nimmt [keine Zählerstände an](https://support.tibber.com/hc/de/articles/50471060343441-Tibber-API-f%C3%BCr-eigene-Automatisierungen). Diese App nutzt deshalb die Schnittstelle der Tibber-App (`app.tibber.com`) und braucht dafür E-Mail und Passwort deines Tibber-Kontos. Tibber kann diese Schnittstelle jederzeit ändern oder sperren. Kontrolliere die ersten Übermittlungen in der Tibber-App.

## Funktionen

- Beliebig viele Zeitpunkte per Date/Timepicker: einmalig, täglich, wöchentlich, monatlich an einem Tag oder am Monatsletzten. Mehrere Tage und Uhrzeiten lassen sich in einem Schritt anlegen.
- Liest Items (openHAB) oder Entitäten (Home Assistant) und rechnet Wh und MWh in kWh um.
- Plausibilitätsprüfung: Kleinere Stände als der letzte und unrealistische Sprünge werden nicht gesendet.
- Neue Versuche bei Verbindungsfehlern, verpasste Termine werden nachgeholt. Bei falschem Passwort gibt es keine Wiederholung, damit das Konto nicht gesperrt wird.
- Protokoll jeder Übermittlung mit der Antwort von Tibber.

## Installation

```bash
git clone https://github.com/andrem1987/tibber-upload.git
cd tibber-upload
cp .env.example .env
docker compose up -d --build
```

Danach `http://<server>:8090` öffnen und **gleich** Benutzername und Passwort festlegen: Das kann, wer die Seite als Erstes aufruft. Alternativ gibst du den Zugang mit `APP_USER` und `APP_PASSWORD` in der `.env` vor.

Passwort vergessen? Dieser Befehl löscht den Zugang, Einstellungen und Zeitpunkte bleiben erhalten:

```bash
docker compose exec tibber-upload python -m app.reset_password
```

## Einrichtung

1. **Einstellungen > Quelle:** openHAB oder Home Assistant wählen, Adresse eintragen, „Speichern und Items laden“ klicken und den Stromzähler auswählen.
   - openHAB: zum Beispiel `http://openhab:8080`. Ein API-Token ist nur nötig, wenn der Zugriff ohne Anmeldung gesperrt ist.
   - Home Assistant: zum Beispiel `http://homeassistant:8123`, mit langlebigem Zugangstoken.
   - Containernamen funktionieren nur, wenn beide Container im selben Docker-Netzwerk sind. Sonst die IP-Adresse des Servers verwenden.
2. **Einstellungen > Tibber-Konto:** E-Mail und Passwort eintragen und „Speichern und Anmeldung prüfen“ klicken.
3. Den angezeigten Stand mit dem echten Zähler vergleichen, dann einmal **Jetzt senden** und das Ergebnis in der Tibber-App kontrollieren.
4. **Zeitpunkte hinzufügen.**

Das Item muss den gesamten Zählerstand des Bezugs liefern (OBIS 1.8.0), nicht den Tagesverbrauch.

## Umgebungsvariablen

| Variable | Standard | Bedeutung |
|---|---|---|
| `TZ` | `Europe/Berlin` | Zeitzone aller Zeitpunkte |
| `APP_USER`, `APP_PASSWORD` | `admin`, leer | Fester Zugang zur Oberfläche; ohne Passwort wird er beim ersten Aufruf festgelegt |
| `TIBBER_EMAIL`, `TIBBER_PASSWORD` | leer | Tibber-Zugang, hat Vorrang vor der Oberfläche |
| `SOURCE` | `openhab` | `openhab` oder `homeassistant` |
| `SOURCE_URL`, `SOURCE_TOKEN`, `SOURCE_ITEM` | leer | Quelle, hat Vorrang vor der Oberfläche |
| `PUID`, `PGID` | `1000` | Besitzer der Dateien in `./data` |

## Sicherheit und Daten

- Alles liegt in `./data/app.db`. In der Oberfläche eingetragene Zugangsdaten stehen dort **unverschlüsselt** (Dateirechte 600), das gilt auch für Backups. Die Oberfläche zeigt sie nie an.
- Das Passwort der Oberfläche wird nur als Hash gespeichert, wenn du es dort festlegst. Nach fünf Fehlversuchen ist nur noch alle 30 Sekunden eine Anmeldung möglich.
- Die App von außen nur über HTTPS erreichbar machen. Traefik-Labels stehen auskommentiert in der `compose.yml`.

## Monitoring

`GET /healthz` antwortet ohne Anmeldung, zum Beispiel für Checkmk:

```json
{"status": "ok", "last_run": "error", "last_run_ts": 1798757100.0}
```

`last_run` ist `ok`, `skipped`, `error`, `missed` oder `null`.

## Tests

```bash
pip install -r requirements.txt pytest
python -m pytest
```

Die Tests laufen gegen einen Nachbau von openHAB, Home Assistant und Tibber (`tests/mock.py`) und senden nichts an echte Dienste.

## Quellen

Die Tibber-Aufrufe orientieren sich an [MarvinEis/tibber_reading_uploader](https://github.com/MarvinEis/tibber_reading_uploader) und [micw/tibber-meter-uploader](https://github.com/micw/tibber-meter-uploader). Enthalten sind [flatpickr](https://flatpickr.js.org) (MIT) und die Schrift [Barlow](https://github.com/jpt/barlow) (OFL).
