"""Löscht den in der Oberfläche festgelegten Zugang: docker compose exec tibber-upload python -m app.reset_password"""
import os

from .db import Store

if __name__ == "__main__":
    Store(os.environ.get("DB_PATH") or "/data/app.db").delete_account()
    print("Zugang gelöscht. Beim nächsten Aufruf der Oberfläche legst du einen neuen fest.")
