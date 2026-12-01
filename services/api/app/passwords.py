"""Password hashing for sign-in: PBKDF2-HMAC-SHA256 from the standard library (no native build on Vercel).

Stored as  pbkdf2_sha256$<iterations>$<salt hex>$<hash hex>. verify() is constant-time and never raises on a
malformed hash (it just says no).
"""
import hashlib
import hmac
import secrets
from functools import lru_cache

ALGO = "pbkdf2_sha256"
ITERATIONS = 240_000
MIN_LENGTH = 8

# The sample users' password (app/store.py seeded_store). Sample data only, never a real account.
DEMO_PASSWORD = "SecureFin@2026"


def hash_password(password: str, *, iterations: int = ITERATIONS, salt: bytes | None = None) -> str:
    salt = salt if salt is not None else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"{ALGO}${iterations}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored or not password:
        return False
    try:
        algo, iterations, salt_hex, digest_hex = stored.split("$")
        if algo != ALGO:
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


@lru_cache(maxsize=1)
def demo_password_hash() -> str:
    """One hash for all sample users, computed once (tests build many sample stores)."""
    return hash_password(DEMO_PASSWORD)


def check_strength(password: str) -> str | None:
    """None when acceptable, else the reason (English; the screens translate the code)."""
    if len(password) < MIN_LENGTH:
        return f"password must be at least {MIN_LENGTH} characters"
    if password.isdigit() or password.isalpha():
        return "password must mix letters and numbers or symbols"
    return None


def temporary_password() -> str:
    """For invited users: shown once to the admin who invites, changed by the user after the first sign-in."""
    return "Sf-" + secrets.token_urlsafe(9)
