# tests/test_credits.py
"""Credits: students pay the right amount, never overspend, and never pay for failures."""
import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import httpx
import pytest
from fastapi.testclient import TestClient
import config
from src import fakes, storage
from src.generation import llm
from src.generation.llm import LLMError, LLMResult
from src.services import credits

MESSAGES = [{"role": "user", "content": "What is a PMF?"}]


@pytest.fixture
def db(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setattr(config, "UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr(config, "APP_ENV", "development")
    monkeypatch.setattr(config, "FAKE_SERVICES", False)
    monkeypatch.setattr(config, "CREDIT_MARKUP", Decimal("1.5"))
    storage.init_db()


def add_user(balance, name="u1"):
    storage.get_or_create_user(name, None, balance)
    return name


def ledger(user="u1"):
    with storage._db() as conn:
        rows = conn.execute("SELECT kind, amount FROM credit_ledger WHERE user_id=? ORDER BY rowid", (user,)).fetchall()
    return [tuple(r) for r in rows]


def reply(cost):
    return lambda *a: LLMResult("ok", 10, 10, Decimal(cost))


def test_rounding_is_exact_and_upwards():
    assert credits.to_credits(Decimal("0")) == 0
    assert credits.to_credits(Decimal("0.0000001")) == 1
    assert credits.to_credits(Decimal("0.002")) == int(2 * config.CREDIT_MARKUP)


def test_charges_real_cost_and_ledger_adds_up(db, monkeypatch):
    user = add_user(100)
    monkeypatch.setattr(credits, "chat", reply("0.002"))
    result = credits.run_paid(user, "claude", MESSAGES, 1000)
    assert (result.credits_used, result.balance) == (3, 97)
    assert [k for k, _ in ledger()] == ["grant", "hold", "release", "charge"]
    assert sum(a for _, a in ledger()) == storage.get_balance(user) == 97


def test_never_charges_more_than_was_held(db, monkeypatch):
    user = add_user(20)
    monkeypatch.setattr(credits, "chat", reply("5"))
    result = credits.run_paid(user, "claude", MESSAGES, 1000)
    assert 0 <= result.balance and result.credits_used <= 20


def test_failed_call_returns_everything(db, monkeypatch):
    user = add_user(100)
    def fail(*a):
        assert storage.get_balance(user) < 100   # held while the model works
        raise LLMError("down")
    monkeypatch.setattr(credits, "chat", fail)
    with pytest.raises(LLMError):
        credits.run_paid(user, "claude", MESSAGES, 1000)
    assert storage.get_balance(user) == 100


def test_parallel_requests_cannot_overspend(db, monkeypatch):
    need = credits.to_credits(llm.cost_of("claude", llm.estimate_tokens(MESSAGES), 1000))
    user = add_user(need * 3 + 1)   # enough for three at once
    done = threading.Event()
    def slow(*a):
        done.wait(10)
        return LLMResult("ok", 10, 10, Decimal("0.002"))
    monkeypatch.setattr(credits, "chat", slow)

    def attempt(_):
        try:
            credits.run_paid(user, "claude", MESSAGES, 1000)
            return True
        except credits.InsufficientCredits:
            refused.release()
            return False
    refused = threading.Semaphore(0)
    with ThreadPoolExecutor(10) as pool:
        results = pool.map(attempt, range(10))
        for _ in range(7):
            assert refused.acquire(timeout=10)
        done.set()
        results = list(results)
    assert results.count(True) == 3
    assert storage.get_balance(user) == need * 3 + 1 - 9 == sum(a for _, a in ledger())


def test_crash_leftovers_are_returned_once(db):
    user = add_user(100)
    storage.hold_credits(user, "req_1", 40, "claude")
    storage.init_db()
    storage.init_db()
    assert storage.get_balance(user) == 100


def test_signup_credits_are_granted_once(db):
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: storage.get_or_create_user("new", "a@b.c", 50), range(8)))
    storage.get_or_create_user("new", "changed@b.c", 50)
    assert storage.get_balance("new") == 50


# --- Talking to OpenRouter -----------------------------------------------------------

def openrouter(monkeypatch, content="Hi", usage=None):
    sent = {}
    def post(url, headers, json, timeout):
        sent.update(url=url, headers=headers, json=json)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}], "usage": usage})
    monkeypatch.setattr(config, "FAKE_SERVICES", False)
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "sk-test")
    monkeypatch.setattr(llm.httpx, "post", post)
    return sent


def test_chat_uses_our_key_and_the_reported_cost(monkeypatch):
    sent = openrouter(monkeypatch, usage={"prompt_tokens": 12, "completion_tokens": 34, "cost": 0.00042})
    result = llm.chat(MESSAGES, "claude", 500)
    assert (result.input_tokens, result.output_tokens, result.cost) == (12, 34, Decimal("0.00042"))
    assert sent["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert sent["headers"]["Authorization"] == "Bearer sk-test"
    assert sent["json"]["model"] == config.MODELS["claude"]["slug"]
    assert sent["json"]["max_tokens"] == 500
    assert sent["json"]["provider"]["max_price"] == {"prompt": 2.0, "completion": 10.0}
    assert sent["json"]["provider"]["data_collection"] == "deny"


def test_chat_uses_list_price_when_cost_is_missing(monkeypatch):
    openrouter(monkeypatch, usage={"prompt_tokens": 1_000_000, "completion_tokens": 100_000})
    assert llm.chat(MESSAGES, "claude", 500).cost == Decimal("3")


def test_empty_reply_is_an_error(monkeypatch):
    openrouter(monkeypatch, content="")
    with pytest.raises(LLMError):
        llm.chat(MESSAGES, "claude", 500)


# --- Over HTTP -----------------------------------------------------------------------

@pytest.fixture
def client(db, monkeypatch):
    monkeypatch.setattr(config, "FAKE_SERVICES", True)
    monkeypatch.setattr(fakes, "LLM_DELAY", 0)
    monkeypatch.setattr(fakes, "EMBED_DELAY", 0)
    from src.api.app import create_app
    with TestClient(create_app(), headers={"Authorization": "Bearer dev-alice"}) as c:
        yield c


def ready_course(client, headers=None):
    base = "/v1/courses/" + client.post("/v1/courses", json={"name": "Stats"}, headers=headers).json()["id"]
    r = client.post(f"{base}/materials", files={"file": ("n.txt", b"A PMF.", "text/plain")}, headers=headers)
    assert r.status_code == 202
    return base


def test_models_list(client):
    models = client.get("/v1/models").json()["data"]
    assert {m["id"] for m in models} == set(config.MODELS)
    assert [m["id"] for m in models if m["isDefault"]] == [config.DEFAULT_MODEL]
    assert all(m["typicalCredits"] >= 1 for m in models)


def test_replies_cost_credits(client):
    base, balance = ready_course(client), client.get("/v1/me").json()["balance"]
    assert balance == 1000
    for path, body in (("ask", {"question": "PMF?", "model": "claude"}), ("problems", {"topic": "PMF"}),
                       ("recap", {"topic": "PMF", "model": "glm"})):
        r = client.post(f"{base}/{path}", json=body)
        assert r.status_code == 200, r.text
        assert r.json()["creditsUsed"] >= 1
        balance -= r.json()["creditsUsed"]
        assert r.json()["balance"] == balance == client.get("/v1/me").json()["balance"]


def test_unknown_model(client):
    r = client.post(f"{ready_course(client)}/ask", json={"question": "x", "model": "nope"})
    assert (r.status_code, r.json()["error"]["code"]) == (422, "UNKNOWN_MODEL")
    assert client.get("/v1/me").json()["balance"] == 1000


def test_no_credit_stops_before_the_search(client, monkeypatch):
    broke = {"Authorization": "Bearer dev-broke"}
    base = ready_course(client, broke)
    def no_search(*a, **k):
        raise AssertionError("searched for a user with no credit")
    monkeypatch.setattr("src.api.routes.retrieve", no_search)
    r = client.post(f"{base}/ask", json={"question": "x"}, headers=broke)
    assert (r.status_code, r.json()["error"]["code"]) == (402, "INSUFFICIENT_CREDITS")
    assert r.json()["error"]["details"]["balance"] == 0


def test_upload_limit_survives_deleting_files(client, monkeypatch):
    monkeypatch.setattr(config, "MAX_UPLOADS_PER_DAY", 1)
    base = ready_course(client)
    material = client.get(f"{base}/materials").json()["data"][0]["id"]
    assert client.delete(f"{base}/materials/{material}").status_code == 204
    r = client.post(f"{base}/materials", files={"file": ("n.txt", b"A PMF.", "text/plain")})
    assert (r.status_code, r.json()["error"]["code"]) == (429, "UPLOAD_LIMIT_REACHED")
