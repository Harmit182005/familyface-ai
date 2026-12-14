"""Admin login: one admin account whose ID and password hash live in the settings table.

Visitors can browse photos and people; everything that changes data, scans, connects Drive or
shows the review queues needs the admin to be signed in.
"""
import hashlib
import hmac
import os
import secrets
import time

from . import db

COOKIE = "ff_admin"
MAX_AGE = 12 * 3600          # admin session lasts 12 hours
_fails: dict[str, list[float]] = {}


def _hash(password: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310_000).hex()


def set_credentials(username: str, password: str):
    salt = secrets.token_bytes(16)
    db.set_setting("admin_user", username)
    db.set_setting("admin_pw", f"pbkdf2_sha256${salt.hex()}${_hash(password, salt)}")


def bootstrap_from_env():
    """On hosts with no disk the database starts empty after every restart. If ADMIN_USER and ADMIN_PASSWORD are set
    as environment variables, the admin login is (re)created from them, so nobody is locked out by a restart."""
    user, pw = os.environ.get("ADMIN_USER", "").strip(), os.environ.get("ADMIN_PASSWORD", "")
    if not user or len(pw) < 8:
        return
    if db.get_setting("admin_user") == user and check(user, pw):
        return
    set_credentials(user, pw)


def env_secret() -> str:
    """A signing key that stays the same across restarts (derived from ADMIN_PASSWORD), so login cookies survive them."""
    pw = os.environ.get("ADMIN_PASSWORD", "")
    return hashlib.sha256(b"familyface-cookie-key|" + pw.encode()).hexdigest() if pw else ""


def configured() -> bool:
    return bool(db.get_setting("admin_user") and db.get_setting("admin_pw"))


def check(username: str, password: str) -> bool:
    user, stored = db.get_setting("admin_user"), db.get_setting("admin_pw")
    if not user or not stored:
        return False
    _, salt, digest = stored.split("$")
    ok_pw = hmac.compare_digest(_hash(password or "", bytes.fromhex(salt)), digest)
    return hmac.compare_digest((username or "").encode(), user.encode()) and ok_pw


def locked_out(ip: str) -> int:
    """Seconds left before this address may try again (5 wrong attempts = 10 minute pause)."""
    now = time.time()
    recent = [t for t in _fails.get(ip, []) if now - t < 600]
    _fails[ip] = recent
    return int(600 - (now - recent[0])) if len(recent) >= 5 else 0


def failed(ip: str):
    _fails.setdefault(ip, []).append(time.time())


def cleared(ip: str):
    _fails.pop(ip, None)


# GET endpoints that only the admin may read
ADMIN_GET_PREFIXES = ("/api/settings", "/api/review/", "/api/clusters", "/api/jobs/", "/api/auth/login", "/api/backup")
PUBLIC_POSTS = ("/api/admin/login", "/api/admin/logout", "/api/viewer/login", "/api/viewer/logout")


def needs_admin(method: str, path: str) -> bool:
    if not path.startswith("/api/"):
        return False
    if method in ("GET", "HEAD"):
        return path.startswith(ADMIN_GET_PREFIXES)
    return path not in PUBLIC_POSTS


# ---------------------------------------------------------------- family (viewer) password
# When set, nobody can see photos without it (or the admin login). Stored as a salted hash like the admin one.
VIEW_COOKIE = "ff_family"
VIEW_MAX_AGE = 30 * 24 * 3600
VIEW_OPEN_PREFIXES = ("/api/viewer/", "/api/admin/", "/api/auth/callback")


def set_view_password(password: str | None):
    if not password:
        db.set_setting("view_pw", None)
        return
    salt = secrets.token_bytes(16)
    db.set_setting("view_pw", f"pbkdf2_sha256${salt.hex()}${_hash(password, salt)}")


def view_required() -> bool:
    return bool(db.get_setting("view_pw"))


def view_token() -> str:
    """Changes whenever the family password changes, so old family sessions stop working."""
    return hashlib.sha256((db.get_setting("view_pw") or "").encode()).hexdigest()[:16]


def check_view(password: str) -> bool:
    stored = db.get_setting("view_pw")
    if not stored:
        return True
    _, salt, digest = stored.split("$")
    return hmac.compare_digest(_hash(password or "", bytes.fromhex(salt)), digest)
