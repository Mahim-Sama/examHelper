# src/api/security.py
"""
Temporary protection until real logins exist (Phase 2).

If APP_API_KEY is set in .env, requests must send
    Authorization: Bearer <APP_API_KEY>
Without it, anyone who finds the URL could spend your API quotas.

Phase 2 replaces the shared key with per-user tokens (e.g. Supabase JWTs).
The header stays the same, so the frontend won't need to change how it
sends it.
"""
import secrets
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import config
from .errors import APIError

_bearer = HTTPBearer(auto_error=False, description="Value of APP_API_KEY from the backend's .env")


def require_api_key(credentials: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> None:
    if not config.APP_API_KEY:
        return  # protection disabled (local development)
    # compare_digest takes the same time whether the first or last character
    # differs, so the key can't be guessed by measuring response times.
    if credentials is None or not secrets.compare_digest(credentials.credentials, config.APP_API_KEY):
        raise APIError(401, "UNAUTHORIZED", "Missing or invalid API key.")
