"""Sign-in with a JWT (PDF item 3).

    POST /auth/login   {email, password}                          -> {access_token, token_type, expires_in, user}
    POST /auth/signup  {company_name, full_name, email, password} -> same; a new company with its first admin
    PATCH /me          {language?, full_name?}                    -> the user
    POST /me/password  {current_password, new_password}           -> 204

The token carries user_id (sub), company_id and role. deps.current_user reads it; the role and company of the stored
user win over the token, so a role change or a deactivation applies at once.
"""
import os
import secrets
import threading
import time
from collections import deque
from datetime import UTC, datetime
from functools import cache

import jwt
from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from securefin_contracts import Language, Role, User

from .deps import StoreDep, UserDep, dev_login_enabled
from .passwords import check_strength, hash_password, verify_password
from .store import DuplicateRecord

router = APIRouter()

ALGORITHM = "HS256"
LOCAL_SECRET = "local-development-jwt-secret-never-deploy-this-0001"
EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


def _secret() -> str:
    secret = os.environ.get("JWT_SECRET", "")
    if secret and secret != "change-me":
        return secret
    if os.environ.get("VERCEL"):
        # a guessable key on a public deployment would let anyone mint tokens: closed instead
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "sign-in is not configured (JWT_SECRET)")
    return LOCAL_SECRET


def _expire_minutes() -> int:
    try:
        return max(5, int(os.environ.get("JWT_EXPIRE_MINUTES", "480")))
    except ValueError:
        return 480


def create_token(user: User) -> tuple[str, int]:
    expires_in = _expire_minutes() * 60
    now = int(time.time())
    claims = {"sub": str(user.id), "company_id": user.company_id, "role": user.role.value, "iat": now,
              "exp": now + expires_in}
    return jwt.encode(claims, _secret(), algorithm=ALGORITHM), expires_in


def decode_token(token: str) -> dict:
    """The claims, or 401. Expired, tampered or foreign tokens all read as 'not signed in'."""
    try:
        claims = jwt.decode(token, _secret(), algorithms=[ALGORITHM])
        int(claims["sub"]), int(claims["company_id"])
    except (jwt.InvalidTokenError, KeyError, ValueError, TypeError):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid or expired token",
                            headers={"WWW-Authenticate": "Bearer"}) from None
    return claims


class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    email: str = Field(max_length=254)
    password: str = Field(min_length=1, max_length=200)


class SignupIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    company_name: str = Field(min_length=2, max_length=200)
    full_name: str = Field(min_length=2, max_length=120)
    email: str = Field(max_length=254, pattern=EMAIL_PATTERN)
    password: str = Field(min_length=8, max_length=200)
    language: Language = Language.AR


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: User


class ProfileIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    language: Language | None = None
    full_name: str | None = Field(default=None, min_length=1, max_length=120)


class PasswordIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=8, max_length=200)


def _token_for(user: User) -> TokenOut:
    token, expires_in = create_token(user)
    return TokenOut(access_token=token, expires_in=expires_in, user=user)


class LoginThrottle:
    """Failed sign-ins per e-mail in a sliding window; over the limit -> 429 for that e-mail only.

    Not per client address: behind the frontend proxy every browser call comes from one address, so an address
    limit would lock everyone out after one person's typos (decision 2026-12-09; revisit when hosted behind a proxy
    that sends the real address). In memory, per process: enough for one api container. Several instances
    (serverless) each keep their own count, so there the limit is per instance."""

    def __init__(self, per_email: int = 5, window_seconds: int = 900):
        self.limit = per_email
        self.window = window_seconds
        self._failures: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, email: str, now: float) -> deque[float]:
        times = self._failures.get(email, deque())
        while times and now - times[0] > self.window:
            times.popleft()
        if not times:
            self._failures.pop(email, None)  # old e-mails leave memory: random e-mails cannot grow it for ever
        return times

    def retry_after(self, email: str) -> int:
        """Seconds until a new try is allowed; 0 = allowed now."""
        now = time.monotonic()
        with self._lock:
            times = self._recent(email, now)
            wait = self.window - (now - times[0]) if len(times) >= self.limit else 0
            return int(wait) + 1 if wait > 0 else 0

    def failed(self, email: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._failures[email] = self._recent(email, now)
            self._failures[email].append(now)

    def succeeded(self, email: str) -> None:
        with self._lock:
            self._failures.pop(email, None)


@cache
def _dummy_hash() -> str:
    """Checked when the e-mail is unknown, so that answer takes as long as a wrong password (no e-mail probing)."""
    return hash_password(secrets.token_urlsafe(16))


@router.post("/auth/login")
def login(body: LoginIn, store: StoreDep, request: Request) -> TokenOut:
    email = body.email.strip().lower()
    throttle: LoginThrottle = request.app.state.login_throttle  # created in main.create_app
    if wait := throttle.retry_after(email):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "too many failed sign-ins: try again later",
                            headers={"Retry-After": str(wait)})
    user = store.user_by_email(body.email)
    stored = store.password_hash(user.id) if user is not None else None
    password_ok = verify_password(body.password, stored or _dummy_hash())  # same work for an unknown e-mail
    # one message for unknown e-mail, wrong password and inactive user: nothing to learn from the answer
    if user is None or stored is None or not user.is_active or not password_ok:
        throttle.failed(email)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "wrong e-mail or password")
    throttle.succeeded(email)
    return _token_for(user)


def signup_enabled() -> bool:
    return os.environ.get("SIGNUP_ENABLED", "1") != "0"


@router.post("/auth/signup", status_code=status.HTTP_201_CREATED)
def signup(body: SignupIn, store: StoreDep) -> TokenOut:
    """A new company and its first user (Admin). Turn off with SIGNUP_ENABLED=0."""
    if not signup_enabled():
        raise HTTPException(status.HTTP_403_FORBIDDEN, "sign-up is closed on this deployment")
    if reason := check_strength(body.password):
        raise HTTPException(422, reason)
    if store.user_by_email(body.email) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "this e-mail is already registered")
    company = store.add_company(body.company_name, default_language=body.language)
    try:
        user = store.add_user(company.id, body.email, body.full_name, Role.ADMIN, body.language,
                              hash_password(body.password))
    except DuplicateRecord:
        raise HTTPException(status.HTTP_409_CONFLICT, "this e-mail is already registered") from None
    return _token_for(user)


@router.get("/auth/config")
def auth_config() -> dict:
    """What the sign-in screen may offer (no secrets)."""
    return {"signup": signup_enabled(), "dev_login": dev_login_enabled(),
            "server_time": datetime.now(UTC).isoformat()}


@router.patch("/me")
def update_me(body: ProfileIn, user: UserDep, store: StoreDep) -> User:
    changes = body.model_dump(exclude_none=True)
    return store.update_user(user.id, **changes) if changes else user


@router.post("/me/password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(body: PasswordIn, user: UserDep, store: StoreDep) -> None:
    if not verify_password(body.current_password, store.password_hash(user.id)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "current password is wrong")
    if reason := check_strength(body.new_password):
        raise HTTPException(422, reason)
    store.set_password(user.id, hash_password(body.new_password))
