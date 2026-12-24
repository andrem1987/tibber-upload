#!/bin/sh
# Übergibt /data dem gewünschten Benutzer und startet die App ohne Root-Rechte.
set -e
PUID="${PUID:-1000}"
PGID="${PGID:-1000}"
# Genau ein Prozess: der Zeitplaner läuft in der App.
set -- python -m uvicorn app.main:app --host 0.0.0.0 --port 8080 --no-access-log
if [ "$(id -u)" = 0 ]; then
  mkdir -p /data
  chown -R "$PUID:$PGID" /data
  exec setpriv --reuid "$PUID" --regid "$PGID" --clear-groups "$@"
fi
exec "$@"
