# tests/test_auth.py
"""Login checks and privacy between users. Tokens are signed with a throwaway key; nothing goes online."""
import sqlite3
import time
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
import config
from src import fakes
from src.api import security

URL = "https://test-project.supabase.co"
KEY = ec.generate_private_key(ec.SECP256R1())


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setattr(config, "UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr(config, "APP_ENV", "development")
    monkeypatch.setattr(config, "FAKE_SERVICES", False)
    monkeypatch.setattr(config, "SUPABASE_URL", URL)
    monkeypatch.setattr(security, "_signing_key", lambda token: KEY.public_key())
    monkeypatch.setattr(fakes, "LLM_DELAY", 0)
    monkeypatch.setattr(fakes, "EMBED_DELAY", 0)
    from src.api.app import create_app
    return create_app()


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


def token(key=KEY, algorithm="ES256", drop=(), **changes):
    claims = {"sub": "uuid-1", "email": "a@example.com", "aud": "authenticated",
              "iss": f"{URL}/auth/v1", "exp": time.time() + 600, **changes}
    return jwt.encode({k: v for k, v in claims.items() if k not in drop}, key, algorithm=algorithm)


def me(client, value):
    return client.get("/v1/me", headers={"Authorization": f"Bearer {value}"})


def code(response):
    return response.status_code, response.json()["error"]["code"]


def test_valid_token_logs_in_and_updates_email(client):
    r = me(client, token())
    assert r.status_code == 200, r.text
    assert r.json()["id"] == "uuid-1" and r.json()["email"] == "a@example.com"
    again = me(client, token(email="new@example.com")).json()
    assert again["email"] == "new@example.com"
    assert again["createdAt"] == r.json()["createdAt"]


def test_every_route_except_health_needs_login(client):
    checked = 0
    for path, operations in client.get("/openapi.json").json()["paths"].items():
        for method in operations:
            if path == "/v1/health":
                continue
            assert code(client.request(method, path)) == (401, "UNAUTHORIZED"), (method, path)
            checked += 1
    assert checked >= 13
    assert client.get("/v1/health").status_code == 200


@pytest.mark.parametrize("bad", [
    lambda: "garbage",
    lambda: "dev-alice",   # test logins must not work outside fake mode
    lambda: token(key=ec.generate_private_key(ec.SECP256R1())),
    lambda: token(key="x" * 32, algorithm="HS256"),
    lambda: token(key=None, algorithm="none"),
    lambda: token(aud="other"),
    lambda: token(iss="https://evil.example/auth/v1"),
    lambda: token(drop=("exp",)),
    lambda: token(drop=("sub",)),
], ids=["garbage", "dev", "forged", "hs256", "unsigned", "audience", "issuer", "no-exp", "no-sub"])
def test_bad_tokens_are_rejected(client, bad):
    assert code(me(client, bad())) == (401, "UNAUTHORIZED")


def test_expired_token(client):
    assert code(me(client, token(exp=time.time() - 60))) == (401, "TOKEN_EXPIRED")


def test_supabase_problems_are_not_reported_as_bad_logins(client, monkeypatch):
    def offline(_):
        raise jwt.PyJWKClientConnectionError("offline")
    monkeypatch.setattr(security, "_signing_key", offline)
    assert code(me(client, token())) == (503, "AUTH_UNAVAILABLE")
    monkeypatch.setattr(config, "SUPABASE_URL", "")
    assert code(me(client, token())) == (503, "AUTH_UNAVAILABLE")


def test_users_cannot_reach_each_others_data(app, monkeypatch):
    monkeypatch.setattr(config, "FAKE_SERVICES", True)
    alice = {"Authorization": "Bearer dev-alice"}
    bob   = {"Authorization": "Bearer dev-bob"}
    with TestClient(app) as c:
        base = "/v1/courses/" + c.post("/v1/courses", json={"name": "Stats"}, headers=alice).json()["id"]
        note = {"file": ("n.txt", b"A PMF gives P(X=x).", "text/plain")}
        up = c.post(f"{base}/materials", files=note, headers=alice).json()
        material, job = f"{base}/materials/{up['material']['id']}", f"/v1/jobs/{up['jobId']}"

        assert c.get("/v1/courses", headers=bob).json()["pagination"]["totalItems"] == 0
        attempts = [
            c.get(base, headers=bob), c.delete(base, headers=bob),
            c.get(f"{base}/materials", headers=bob), c.post(f"{base}/materials", files=note, headers=bob),
            c.get(material, headers=bob), c.delete(material, headers=bob), c.get(job, headers=bob),
            c.post(f"{base}/ask", json={"question": "x"}, headers=bob),
            c.post(f"{base}/problems", json={"topic": "x"}, headers=bob),
            c.post(f"{base}/recap", json={"topic": "x"}, headers=bob),
        ]
        assert [r.status_code for r in attempts] == [404] * len(attempts)

        # Bob's own course must not open a side door to Alice's file.
        bobs = c.post("/v1/courses", json={"name": "Mine"}, headers=bob).json()["id"]
        assert c.get(f"/v1/courses/{bobs}/materials/{up['material']['id']}", headers=bob).status_code == 404

        for url in (base, material, job):
            assert c.get(url, headers=alice).status_code == 200


def test_old_database_gives_a_clear_error(app):
    conn = sqlite3.connect(config.APP_DB_PATH)
    conn.execute("CREATE TABLE courses (id TEXT PRIMARY KEY, name TEXT)")
    conn.commit()
    conn.close()
    with pytest.raises(RuntimeError, match="older version"):
        with TestClient(app):
            pass
