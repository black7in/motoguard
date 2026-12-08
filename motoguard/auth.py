"""Inicio de sesión del operador.

* Visitante (sin sesión): solo consulta (mapa, videos, casos con rostros difuminados, informe).
* Operador (con sesión): valida casos, sube videos y edita la escena y las reglas.

Las contraseñas se guardan cifradas con PBKDF2-SHA256 (nunca en texto plano) y la
sesión es una cookie firmada con HMAC. Al iniciar, si no hay usuarios se crea
el usuario "admin" con la contraseña de MOTOGUARD_ADMIN_PASSWORD o, si no está
definida, con la contraseña por defecto (cámbiela con `cli user admin`).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import time

from . import config, db

DEFAULT_USER = "admin"
DEFAULT_PASSWORD = "motoguard"
COOKIE = "mg_session"
SESSION_HOURS = 12
_ITER = 200_000
SECRET_FILE = config.ROOT / ".motoguard_secret"   # fuera de data/ para que no se publique


# ------------------------------------------------------------ contraseñas
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITER)
    return f"pbkdf2${_ITER}${salt.hex()}${h.hex()}"


def check_password(password: str, stored: str) -> bool:
    try:
        _, it, salt, h = stored.split("$")
        calc = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(it))
        return hmac.compare_digest(calc.hex(), h)
    except ValueError:
        return False


def set_user(username: str, password: str) -> None:
    with db.conn() as c:
        c.execute("INSERT INTO users (username, pw_hash) VALUES (?, ?) "
                  "ON CONFLICT(username) DO UPDATE SET pw_hash=excluded.pw_hash",
                  (username, hash_password(password)))


def authenticate(username: str, password: str) -> bool:
    with db.conn() as c:
        r = c.execute("SELECT pw_hash FROM users WHERE username=?", (username,)).fetchone()
    return bool(r) and check_password(password, r["pw_hash"])


def ensure_admin() -> bool:
    """Crea el usuario admin si no hay usuarios. Devuelve True si se usó la contraseña por defecto."""
    with db.conn() as c:
        if c.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
            return False
    pw = os.environ.get("MOTOGUARD_ADMIN_PASSWORD") or DEFAULT_PASSWORD
    set_user(DEFAULT_USER, pw)
    return pw == DEFAULT_PASSWORD


def using_default_password() -> bool:
    return authenticate(DEFAULT_USER, DEFAULT_PASSWORD)


# ----------------------------------------------------------------- sesión
def _secret() -> bytes:
    env = os.environ.get("MOTOGUARD_SECRET")
    if env:
        return env.encode()
    if not SECRET_FILE.exists():
        SECRET_FILE.write_text(secrets.token_hex(32), encoding="utf-8")
    return SECRET_FILE.read_text(encoding="utf-8").strip().encode()


def _sign(payload: str) -> str:
    return hmac.new(_secret(), payload.encode(), hashlib.sha256).hexdigest()


def make_token(username: str) -> str:
    payload = f"{username}|{int(time.time()) + SESSION_HOURS * 3600}"
    return base64.urlsafe_b64encode(payload.encode()).decode() + "." + _sign(payload)


def user_from_token(token: str | None) -> str | None:
    if not token or "." not in token:
        return None
    b64, sig = token.rsplit(".", 1)
    try:
        payload = base64.urlsafe_b64decode(b64.encode()).decode()
        user, exp = payload.split("|")
    except (ValueError, UnicodeDecodeError):
        return None
    if not hmac.compare_digest(_sign(payload), sig) or int(exp) < time.time():
        return None
    return user
