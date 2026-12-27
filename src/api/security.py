# src/api/security.py
"""
Who is making this request?

Students log in through Supabase in the web/mobile app. Supabase gives the app
a login token (a JWT), which the app sends with every request:
    Authorization: Bearer <token>

The backend never sees a password. It checks that Supabase really signed the
token, using Supabase's public keys, and reads the user's ID from it.

With FAKE_SERVICES=true there is no Supabase: "Bearer dev-alice" logs in as a
test user called dev-alice. Use different names to act as different students.
Test users start with 1000 credits, except dev-broke, who has none. They are
adults, except dev-teen... (16) and dev-new... (no birth date yet, like a real
new student). The dots can be anything, so dev-new2 is another new student.

Two levels:
  logged_in_user  a valid login; only for /v1/me
  current_user    also has a birth date; for everything else
"""
import logging
import re
from datetime import date
from functools import lru_cache
import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import config
from src import storage
from .errors import APIError

log = logging.getLogger(__name__)

_bearer = HTTPBearer(
    auto_error=False,
    description="Supabase access token. With FAKE_SERVICES on, use dev-<name>, e.g. dev-alice",
)

_DEV_TOKEN = re.compile(r"dev-[a-z0-9_-]{1,40}")


@lru_cache(maxsize=1)
def _jwks_client(url: str) -> jwt.PyJWKClient:
    """Downloads Supabase's public keys and caches them between requests."""
    return jwt.PyJWKClient(url, cache_keys=False, lifespan=600, timeout=10)


def _signing_key(token: str):
    return _jwks_client(f"{config.SUPABASE_URL}/auth/v1/.well-known/jwks.json").get_signing_key_from_jwt(token).key


def _verify_supabase_token(token: str) -> dict:
    """Return the token's contents, or raise 401 if it isn't valid."""
    if not config.SUPABASE_URL:
        log.error("SUPABASE_URL is not set, so logins cannot be checked.")
        raise APIError(503, "AUTH_UNAVAILABLE", "Login is not available right now. Please try again later.")
    try:
        return jwt.decode(
            token,
            _signing_key(token),
            # Fixed list: the token must not be able to choose a weaker algorithm.
            algorithms = ["ES256", "RS256"],
            audience   = "authenticated",
            issuer     = f"{config.SUPABASE_URL}/auth/v1",
            options    = {"require": ["exp", "sub", "aud", "iss"]},
            leeway     = 10,   # seconds of clock difference to tolerate
        )
    except jwt.PyJWKClientConnectionError:
        # Our problem, not a bad token: the app should not log the student out.
        log.exception("Could not download Supabase's public keys")
        raise APIError(503, "AUTH_UNAVAILABLE", "Login is not available right now. Please try again later.")
    except jwt.ExpiredSignatureError:
        raise APIError(401, "TOKEN_EXPIRED", "Your session has expired. Please log in again.")
    except jwt.PyJWTError:
        raise APIError(401, "UNAUTHORIZED", "Please log in.")


def _test_user(name: str) -> dict:
    user = storage.get_or_create_user(name, f"{name}@example.com", 0 if name == "dev-broke" else 1000)
    if user["birth_date"] is None and not name.startswith("dev-new"):
        year = date.today().year - (16 if name.startswith("dev-teen") else 25)
        user["birth_date"] = f"{year}-01-01"
        storage.set_birth_date(name, user["birth_date"])
    return user


def logged_in_user(credentials: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> dict:
    """The logged-in user's record, created the first time they call the API."""
    if credentials is None:
        raise APIError(401, "UNAUTHORIZED", "Please log in.")
    token = credentials.credentials

    if config.FAKE_SERVICES:
        if not _DEV_TOKEN.fullmatch(token):
            raise APIError(401, "UNAUTHORIZED", "Test mode: use a token like dev-alice.")
        return _test_user(token)

    claims = _verify_supabase_token(token)
    return storage.get_or_create_user(claims["sub"], claims.get("email") or None, config.SIGNUP_CREDITS)


def current_user(user: dict = Depends(logged_in_user)) -> dict:
    """A logged-in user who may use the app: update_me() only saves allowed birth dates."""
    if user["birth_date"] is None:
        raise APIError(403, "BIRTH_DATE_REQUIRED", "Please enter your birth date to start using ExamHelper.")
    return user
