"""Anmeldung: Zugang aus der Umgebung oder in der Oberfläche festgelegt, Sitzungen in SQLite."""
import hashlib
import os
import secrets
import threading
import time

from .db import Store

COOKIE = "tibber_upload_session"
LONG = 30 * 86400      # „Angemeldet bleiben“
SHORT = 12 * 3600
MAX_FAILS, WAIT = 5, 30  # nach 5 Fehlversuchen nur noch ein Versuch alle 30 Sekunden


def _scrypt(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()


class Auth:
    def __init__(self, store: Store):
        self.store = store
        self.lock = threading.Lock()
        self.fails, self.blocked_until = 0, 0.0

    @staticmethod
    def from_env() -> bool:
        return bool(os.environ.get("APP_PASSWORD"))

    def credentials(self) -> tuple[str, str] | None:
        """(Benutzername, Passwort bzw. Hash) oder None, wenn noch kein Zugang festgelegt ist."""
        if self.from_env():
            return os.environ.get("APP_USER") or "admin", os.environ["APP_PASSWORD"]
        return self.store.account()

    def verify(self, user: str, password: str) -> bool:
        cred = self.credentials()
        if not cred:
            return False
        if self.from_env():
            ok = secrets.compare_digest(password.encode(), cred[1].encode())
        else:
            salt, digest = cred[1].split("$")
            ok = secrets.compare_digest(_scrypt(password, bytes.fromhex(salt)), digest)
        return ok & secrets.compare_digest(user.encode(), cred[0].encode())

    def attempt(self, user: str, password: str) -> tuple[bool, int]:
        """Prüft mit Bremse gegen Ausprobieren. Liefert (erfolgreich, Wartezeit in Sekunden)."""
        with self.lock:
            wait = self.blocked_until - time.time()
            if wait > 0:
                return False, int(wait) + 1
            if self.verify(user, password):
                self.fails = 0
                return True, 0
            self.fails += 1
            if self.fails >= MAX_FAILS:
                self.blocked_until = time.time() + WAIT
            return False, 0

    def set_account(self, user: str, password: str):
        salt = secrets.token_bytes(16)
        self.store.save_account(user, f"{salt.hex()}${_scrypt(password, salt)}")

    # --- Sitzungen ---
    def _key(self, token: str) -> str | None:
        # Enthält die Zugangsdaten: ein neues Passwort beendet damit alle alten Sitzungen.
        cred = self.credentials()
        return hashlib.sha256("\0".join((token, *cred)).encode()).hexdigest() if cred else None

    def start(self, remember: bool) -> tuple[str, int]:
        token, ttl = secrets.token_urlsafe(32), LONG if remember else SHORT
        self.store.add_session(self._key(token), time.time() + ttl)
        return token, ttl

    def valid(self, token: str | None) -> bool:
        key = self._key(token) if token else None
        return bool(key) and self.store.session_valid(key)

    def end(self, token: str | None):
        if token and (key := self._key(token)):
            self.store.delete_session(key)
