# tests/test_chat.py
"""The chatbot: academic only, optional material, safe retries, streaming, privacy."""
import json
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
import httpx
import pytest
from fastapi.testclient import TestClient
import config
from src import fakes, storage
from src.generation import llm
from src.generation.llm import LLMError, LLMResult
from src.services import academic

ALICE = {"Authorization": "Bearer dev-alice"}
BOB   = {"Authorization": "Bearer dev-bob"}
BROKE = {"Authorization": "Bearer dev-broke"}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setattr(config, "UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr(config, "APP_ENV", "development")
    monkeypatch.setattr(config, "FAKE_SERVICES", True)
    monkeypatch.setattr(config, "CHAT_PER_MINUTE", 100)
    monkeypatch.setattr(fakes, "LLM_DELAY", 0)
    monkeypatch.setattr(fakes, "EMBED_DELAY", 0)
    from src.api.app import create_app
    with TestClient(create_app(), headers=ALICE) as c:
        yield c


@pytest.fixture
def model(monkeypatch):
    """Record what the main model receives."""
    calls = []
    def chat(messages, model_id, max_tokens, on_text=None):
        calls.append(messages)
        if on_text:
            on_text("Rep")
            on_text("ly")
        return LLMResult("Reply", 10, 10, Decimal("0.001"))
    monkeypatch.setattr("src.services.credits.chat", chat)
    return calls


def new_chat(client, headers=None, **body):
    r = client.post("/v1/chats", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def send(client, chat_id, content="What is a PMF?", cid="m1", headers=None, stream=False, **extra):
    url = f"/v1/chats/{chat_id}/messages" + ("/stream" if stream else "")
    return client.post(url, json={"content": content, "clientMessageId": cid, **extra}, headers=headers)


def course_with_notes(client):
    course = client.post("/v1/courses", json={"name": "Stats"}).json()["id"]
    client.post(f"/v1/courses/{course}/materials", files={"file": ("n.txt", b"A PMF.", "text/plain")})
    return course


def balance(client, headers=None):
    return client.get("/v1/me", headers=headers).json()["balance"]


def code(r):
    return r.status_code, r.json()["error"]["code"]


def events(r):
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/event-stream")
    found = []
    for block in r.text.strip().split("\n\n"):
        if not block.startswith(":"):
            name, data = block.split("\n", 1)
            found.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return found


# --- Answering -----------------------------------------------------------------------

def test_chat_without_a_course(client, model):
    chat = new_chat(client)
    body = send(client, chat, model="claude").json()
    assert body["reply"]["kind"] == "answer" and body["reply"]["model"] == "claude"
    assert body["reply"]["grounded"] is False and body["reply"]["sources"] == []
    assert body["reply"]["creditsUsed"] >= 1
    assert body["balance"] == 1000 - body["reply"]["creditsUsed"] == balance(client)
    assert "<course_material>\n" not in model[0][-1]["content"]
    assert client.get(f"/v1/chats/{chat}").json()["title"] == "What is a PMF?"


def test_chat_uses_relevant_material_only(client, model, monkeypatch):
    chat = new_chat(client, courseId=course_with_notes(client))
    reply = send(client, chat).json()["reply"]
    assert reply["grounded"] is True and reply["sources"][0]["file"] == "sample-notes.pdf"
    assert "<course_material>\n" in model[0][-1]["content"]

    monkeypatch.setattr("src.services.chat.retrieve", lambda q, namespace: [
        {"text": "irrelevant", "source": "x", "page": 1, "rerank_score": 0.01}])
    reply = send(client, chat, cid="m2").json()["reply"]
    assert reply["grounded"] is False and reply["sources"] == []
    assert "irrelevant" not in model[1][-1]["content"]


def test_history_is_sent_but_limited(client, model, monkeypatch):
    chat = new_chat(client)
    send(client, chat, "First question", "m1")
    send(client, chat, "What movie should I watch?", "m2")
    send(client, chat, "Second question", "m3")
    assert [m["content"] for m in model[-1][1:]] == ["First question", "Reply", "Second question"]
    monkeypatch.setattr(config, "CHAT_HISTORY_TOKENS", 0)
    send(client, chat, "Third question", "m4")
    assert [m["content"] for m in model[-1][1:]] == ["Third question"]


def test_messages_are_listed_newest_first(client, model):
    chat = new_chat(client)
    for i in range(3):
        send(client, chat, f"Question {i}", f"m{i}")
    page = client.get(f"/v1/chats/{chat}/messages", params={"pageSize": 2}).json()
    assert [m["content"] for m in page["data"]] == ["Question 2", "Question 1"]
    assert page["pagination"]["totalItems"] == 3


# --- Academic only -------------------------------------------------------------------

@pytest.mark.parametrize("text,kind", [("What movie should I watch?", "redirect"), ("I feel hopeless", "support")])
def test_other_replies_are_free_even_with_no_credit(client, model, text, kind):
    reply = send(client, new_chat(client, BROKE), text, headers=BROKE).json()["reply"]
    assert (reply["kind"], reply["creditsUsed"], reply["model"]) == (kind, 0, None)
    assert model == []


def test_academic_question_needs_credit(client, model):
    r = send(client, new_chat(client, BROKE), headers=BROKE)
    assert code(r) == (402, "INSUFFICIENT_CREDITS")
    assert model == []


@pytest.mark.parametrize("said,label", [
    ("academic", "academic"), ("not_academic", "not_academic"), (" NOT_ACADEMIC.\n", "not_academic"),
    ("needs_support", "needs_support"), ("I don't know", "academic"),
])
def test_gatekeeper_labels(monkeypatch, said, label):
    monkeypatch.setattr(config, "FAKE_SERVICES", False)
    monkeypatch.setattr(academic, "chat", lambda *a, **k: LLMResult(said, 1, 1, Decimal(0)))
    assert academic.classify("x", []) == label


def test_gatekeeper_failure_lets_students_continue(monkeypatch):
    monkeypatch.setattr(config, "FAKE_SERVICES", False)
    def down(*a, **k):
        raise LLMError("down")
    monkeypatch.setattr(academic, "chat", down)
    assert academic.classify("x", []) == "academic"


def test_example_messages_are_usable():
    cases = json.loads((Path(__file__).parent / "academic_cases.json").read_text(encoding="utf-8"))
    counts = Counter(c["expected"] for c in cases)
    assert set(counts) == {"academic", "not_academic", "needs_support"} and len(cases) >= 60
    assert len({c["message"] for c in cases}) == len(cases)


# --- Retries, limits, errors ---------------------------------------------------------

def test_retry_is_charged_once(client, model):
    chat = new_chat(client)
    first = send(client, chat).json()
    assert send(client, chat).json() == first
    assert events(send(client, chat, stream=True)) == [("done", first)]
    assert len(model) == 1
    assert code(send(client, chat, "Different text")) == (409, "MESSAGE_ID_REUSED")


def test_failed_message_costs_nothing_and_can_be_retried(client, monkeypatch):
    chat = new_chat(client)
    with monkeypatch.context() as m:
        def down(*a):
            raise LLMError("secret detail")
        m.setattr("src.services.credits.chat", down)
        r = send(client, chat)
        assert code(r) == (502, "LLM_ERROR") and "secret" not in r.text
        streamed = events(send(client, chat, stream=True))
        assert [n for n, _ in streamed] == ["error"] and streamed[0][1]["error"]["code"] == "LLM_ERROR"
    assert balance(client) == 1000
    assert client.get(f"/v1/chats/{chat}/messages").json()["data"] == []
    assert send(client, chat).json()["reply"]["kind"] == "answer"


def test_reply_and_charge_are_saved_together(client, model, monkeypatch):
    chat = new_chat(client)
    def crash(*args, **kwargs):
        raise RuntimeError("crash while saving the reply")
    with monkeypatch.context() as broken:
        broken.setattr(storage, "_finish_turn", crash)
        with pytest.raises(RuntimeError, match="crash while saving"):
            send(client, chat)
    assert balance(client) == 1000   # no saved reply, so no charge

    body = send(client, chat).json()   # the same clientMessageId works again
    assert body["reply"]["kind"] == "answer"
    assert balance(client) == 1000 - body["reply"]["creditsUsed"]
    with storage._db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM credit_ledger WHERE kind = 'charge'").fetchone()[0] == 1


def test_one_message_at_a_time_per_chat(client, monkeypatch):
    working, release = threading.Event(), threading.Event()
    def slow(*a):
        working.set()
        release.wait(10)
        return LLMResult("Reply", 10, 10, Decimal("0.001"))
    monkeypatch.setattr("src.services.credits.chat", slow)
    chat = new_chat(client)
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(send, client, chat)
        assert working.wait(10)
        try:
            assert code(send(client, chat)) == (409, "CHAT_BUSY")             # same message again
            assert code(send(client, chat, cid="m2")) == (409, "CHAT_BUSY")   # another message
            assert code(client.delete(f"/v1/chats/{chat}")) == (409, "CHAT_BUSY")
        finally:
            release.set()
        assert first.result().status_code == 200
    assert client.delete(f"/v1/chats/{chat}").status_code == 204


def test_rate_limit_survives_deleting_the_chat(client, model, monkeypatch):
    monkeypatch.setattr(config, "CHAT_PER_MINUTE", 1)
    chat = new_chat(client)
    send(client, chat)
    client.delete(f"/v1/chats/{chat}")
    assert code(send(client, new_chat(client))) == (429, "RATE_LIMITED")


def test_restart_frees_a_stuck_chat(client, model):
    chat = new_chat(client)
    storage.begin_turn(chat, "m1", "What is a PMF?")
    assert code(send(client, chat)) == (409, "CHAT_BUSY")
    storage.init_db()
    assert send(client, chat).status_code == 200


def test_bad_requests(client):
    chat = new_chat(client)
    assert code(send(client, chat, "   ")) == (422, "VALIDATION_ERROR")
    assert code(send(client, chat, model="nope")) == (422, "UNKNOWN_MODEL")
    assert code(client.post(f"/v1/chats/{chat}/messages", json={"content": "x"})) == (422, "VALIDATION_ERROR")


# --- Privacy -------------------------------------------------------------------------

def test_chats_are_private(client, model):
    course = course_with_notes(client)
    chat = new_chat(client, courseId=course)
    url = f"/v1/chats/{chat}"
    assert client.get("/v1/chats", headers=BOB).json()["data"] == []
    for r in (client.get(url, headers=BOB), client.delete(url, headers=BOB), client.get(f"{url}/messages", headers=BOB),
              send(client, chat, headers=BOB), send(client, chat, headers=BOB, stream=True)):
        assert code(r) == (404, "CHAT_NOT_FOUND")
    assert code(client.post("/v1/chats", json={"courseId": course}, headers=BOB)) == (404, "COURSE_NOT_FOUND")


def test_chat_survives_deleting_its_course(client, model):
    course = course_with_notes(client)
    chat = new_chat(client, courseId=course)
    send(client, chat)
    assert client.delete(f"/v1/courses/{course}").status_code == 204
    assert client.get(f"/v1/chats/{chat}").json()["courseId"] is None
    assert send(client, chat, cid="m2").json()["reply"]["grounded"] is False


# --- Streaming -----------------------------------------------------------------------

def test_stream_matches_the_saved_reply(client):
    chat = new_chat(client)
    found = events(send(client, chat, stream=True))
    assert [n for n, _ in found[-1:]] == ["done"] and len(found) > 3
    done = found[-1][1]
    assert "".join(d["text"] for n, d in found if n == "delta") == done["reply"]["content"]
    assert done["balance"] == balance(client) < 1000
    saved = client.get(f"/v1/chats/{chat}/messages").json()["data"][0]
    assert saved == {k: v for k, v in done.items() if k != "balance"}


def stream_from(monkeypatch, *replies):
    """Fake OpenRouter: each item is (status, text) or an exception."""
    queue, sent = list(replies), []
    def handler(request):
        sent.append(json.loads(request.content))
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return httpx.Response(item[0], text=item[1])
    http = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(config, "FAKE_SERVICES", False)
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "sk-test")
    monkeypatch.setattr(llm.httpx, "stream", http.stream)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    return sent


def run_stream():
    seen = []
    return seen, lambda: llm.chat([{"role": "user", "content": "hi"}], "claude", 50, seen.append)


PART = 'data: {"choices":[{"delta":{"content":"%s"}}]}\n\n'


def test_reads_a_real_stream_after_a_retry(monkeypatch):
    good = (": OPENROUTER PROCESSING\n\n" + PART % "Hel" + PART % "lo" +
            'data: {"choices":[],"usage":{"prompt_tokens":5,"completion_tokens":2,"cost":0.0001}}\n\ndata: [DONE]\n\n')
    sent = stream_from(monkeypatch, (429, "busy"), httpx.ConnectError("x"), (200, good))
    seen, run = run_stream()
    result = run()
    assert seen == ["Hel", "lo"] and result.text == "Hello"
    assert (result.input_tokens, result.output_tokens, result.cost) == (5, 2, Decimal("0.0001"))
    assert len(sent) == 3 and sent[0]["stream"] is True


@pytest.mark.parametrize("reply", [
    (200, PART % "Hel"),                                                # cut off
    (200, PART % "Hel" + 'data: {"error":{"message":"overloaded"}}\n\n'),   # failed midway
    (200, "data: [DONE]\n\n"),                                          # empty
    (400, "bad"),
], ids=["cut-off", "error-event", "empty", "http-400"])
def test_broken_streams_are_errors(monkeypatch, reply):
    sent = stream_from(monkeypatch, reply)
    with pytest.raises(LLMError):
        run_stream()[1]()
    assert len(sent) == 1
