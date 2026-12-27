# tests/test_course_filter_and_age.py
"""Requests must fit the course they are sent in, and some models have a minimum age."""
import json
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
import config
from src import fakes, storage
from src.generation.llm import LLMError, LLMResult
from src.ingestion.loader import Document
from src.services import academic, accounts

COURSE = {"name": "Machine Learning", "topics": "neural networks, probability"}
BROKE  = {"Authorization": "Bearer dev-broke"}
TEEN   = {"Authorization": "Bearer dev-teen"}
NEW    = {"Authorization": "Bearer dev-new"}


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
    with TestClient(create_app(), headers={"Authorization": "Bearer dev-alice"}) as c:
        yield c


def ready_course(client, headers=None):
    course = client.post("/v1/courses", json={"name": "Stats"}, headers=headers).json()["id"]
    client.post(f"/v1/courses/{course}/materials", files={"file": ("n.txt", b"A PMF.", "text/plain")}, headers=headers)
    return course


def send(client, course, content, model=None):
    chat = client.post("/v1/chats", json={"courseId": course} if course else {}).json()["id"]
    return client.post(f"/v1/chats/{chat}/messages", json={"content": content, "model": model, "clientMessageId": "m1"})


def code(r):
    return r.status_code, r.json()["error"]["code"]


def balance(client):
    return client.get("/v1/me").json()["balance"]


# --- Staying on the course -----------------------------------------------------------

def test_chat_in_a_course_declines_other_subjects_for_free(client):
    course = ready_course(client)
    reply = send(client, course, "What caused the French Revolution?").json()["reply"]
    assert (reply["kind"], reply["creditsUsed"]) == ("off_course", 0)
    assert balance(client) == 1000
    # The same question is fine in a general chat.
    assert send(client, None, "What caused the French Revolution?").json()["reply"]["kind"] == "answer"


@pytest.mark.parametrize("path,field,result", [
    ("ask", "question", "answer"), ("problems", "topic", "markdown"), ("recap", "topic", "markdown")])
@pytest.mark.parametrize("text,kind", [
    ("French Revolution", "off_course"), ("Best movie of 2020", "redirect"), ("I feel hopeless", "support")])
def test_every_study_feature_is_filtered(client, monkeypatch, path, field, result, text, kind):
    course = ready_course(client)
    def no_search(*a, **k):
        raise AssertionError("searched for a declined request")
    monkeypatch.setattr("src.api.routes.retrieve", no_search)
    body = client.post(f"/v1/courses/{course}/{path}", json={field: text}).json()
    assert (body["kind"], body["creditsUsed"], body["sources"]) == (kind, 0, [])
    assert body[result] and balance(client) == 1000


def test_support_reply_needs_no_credit(client):
    course = ready_course(client, BROKE)
    r = client.post(f"/v1/courses/{course}/ask", json={"question": "I feel hopeless"}, headers=BROKE)
    assert r.json()["kind"] == "support"


def test_study_requests_are_rate_limited(client, monkeypatch):
    monkeypatch.setattr(config, "CHAT_PER_MINUTE", 1)
    url = f"/v1/courses/{ready_course(client)}/ask"
    assert client.post(url, json={"question": "PMF?"}).json()["kind"] == "answer"
    assert code(client.post(url, json={"question": "PMF?"})) == (429, "RATE_LIMITED")


def test_filter_is_told_about_the_course(monkeypatch):
    sent = []
    def chat(messages, *a, **k):
        sent.append(messages)
        return LLMResult("off_course", 1, 1, Decimal(0))
    monkeypatch.setattr(config, "FAKE_SERVICES", False)
    monkeypatch.setattr(academic, "chat", chat)
    assert academic.classify("x", [], COURSE) == "off_course"
    assert "Machine Learning" in sent[0][1]["content"] and "neural networks" in sent[0][1]["content"]
    assert "off_course" in sent[0][0]["content"]
    # Without a course that label means nothing, so the student isn't blocked.
    assert academic.classify("x", []) == "academic"
    assert "off_course" not in sent[1][0]["content"]


def test_tutor_is_told_about_the_course(client, monkeypatch):
    sent = []
    def chat(messages, *a, **k):
        sent.append(messages)
        return LLMResult("Reply", 1, 1, Decimal(0))
    monkeypatch.setattr("src.services.credits.chat", chat)
    send(client, ready_course(client), "What is a PMF?")
    send(client, None, "What is a PMF?")
    assert "Name: Stats" in sent[0][-1]["content"] and fakes.TOPICS in sent[0][-1]["content"]
    assert "<course>" not in sent[1][-1]["content"]


def test_topics_follow_the_files(client):
    course = ready_course(client)
    ready_twice = client.post(f"/v1/courses/{course}/materials", files={"file": ("b.txt", b"A PDF.", "text/plain")})
    assert storage.course_topics(course) == fakes.TOPICS   # repeated topics are listed once
    for material in client.get(f"/v1/courses/{course}/materials").json()["data"]:
        client.delete(f"/v1/courses/{course}/materials/{material['id']}")
    assert ready_twice.status_code == 202 and storage.course_topics(course) == ""


def test_topic_list_reads_the_whole_file(monkeypatch):
    sent = []
    def chat(messages, *a, **k):
        sent.append(messages[1]["content"])
        return LLMResult("neural networks,\n probability", 1, 1, Decimal(0))
    monkeypatch.setattr(config, "FAKE_SERVICES", False)
    monkeypatch.setattr(academic, "chat", chat)
    pieces = [Document(text=f"piece {i}.") for i in range(400)]
    assert academic.describe_topics(pieces) == "neural networks, probability"
    assert "piece 0." in sent[0] and "piece 390." in sent[0]


def test_topic_list_failure_does_not_break_uploads(monkeypatch):
    def down(*a, **k):
        raise LLMError("down")
    monkeypatch.setattr(config, "FAKE_SERVICES", False)
    monkeypatch.setattr(academic, "chat", down)
    assert academic.describe_topics([Document(text="x")]) is None


def test_course_examples_are_usable():
    data = json.loads((Path(__file__).parent / "course_cases.json").read_text(encoding="utf-8"))
    assert set(data["course"]) == {"name", "topics"}
    assert {c["expected"] for c in data["cases"]} == {"academic", "declined", "needs_support"}


# --- Age -----------------------------------------------------------------------------

def born(years_ago):
    today = date.today()
    return f"{today.year - years_ago}-01-01"


def model_ids(client):
    return {m["id"] for m in client.get("/v1/models").json()["data"]}


def test_age_changes_on_the_birthday():
    assert accounts.age_on(date(2009, 6, 15), date(2027, 6, 14)) == 17
    assert accounts.age_on(date(2009, 6, 15), date(2027, 6, 15)) == 18
    assert accounts.age_on(date(2008, 2, 29), date(2026, 2, 28)) == 17


def test_gemini_is_closed_to_minors(client):
    client.headers.update(TEEN)
    course = ready_course(client)
    assert "gemini" not in model_ids(client) and "claude" in model_ids(client)
    # Calling the API directly doesn't get around it.
    assert code(send(client, None, "What is a PMF?", "gemini")) == (403, "MODEL_AGE_RESTRICTED")
    for path, body in (("ask", {"question": "PMF?"}), ("problems", {"topic": "PMF"}), ("recap", {"topic": "PMF"})):
        r = client.post(f"/v1/courses/{course}/{path}", json={**body, "model": "gemini"})
        assert code(r) == (403, "MODEL_AGE_RESTRICTED")
    assert balance(client) == 1000


def test_nothing_works_before_the_birth_date(client):
    client.headers.update(NEW)
    checked = 0
    for path, operations in client.get("/openapi.json").json()["paths"].items():
        for method in operations:
            if path in ("/v1/health", "/v1/me"):
                continue
            assert code(client.request(method, path)) == (403, "BIRTH_DATE_REQUIRED"), (method, path)
            checked += 1
    assert checked >= 20
    assert client.get("/v1/me").json()["birthDate"] is None

    # Too young: still closed. Old enough: open.
    client.patch("/v1/me", json={"birthDate": born(10)})
    assert code(client.get("/v1/courses")) == (403, "BIRTH_DATE_REQUIRED")
    assert client.patch("/v1/me", json={"birthDate": born(14)}).status_code == 200
    assert client.get("/v1/courses").status_code == 200


def test_adults_can_use_gemini(client):
    client.headers.update(NEW)
    r = client.patch("/v1/me", json={"birthDate": born(19)})
    assert r.json()["birthDate"] == born(19) == client.get("/v1/me").json()["birthDate"]
    assert model_ids(client) == set(config.MODELS)
    assert send(client, None, "What is a PMF?", "gemini").json()["reply"]["model"] == "gemini"


def test_birth_date_rules(client):
    client.headers.update(NEW)
    assert code(client.patch("/v1/me", json={"birthDate": born(10)})) == (403, "TOO_YOUNG")
    assert code(client.patch("/v1/me", json={"birthDate": born(-2)})) == (422, "INVALID_BIRTH_DATE")
    assert client.get("/v1/me").json()["birthDate"] is None   # refused dates are not stored
    assert client.patch("/v1/me", json={"birthDate": born(16)}).status_code == 200
    assert code(client.patch("/v1/me", json={"birthDate": born(30)})) == (409, "BIRTH_DATE_ALREADY_SET")


def test_our_own_models_have_no_age_limit():
    assert "min_age" not in config.MODELS[config.DEFAULT_MODEL]
    assert "min_age" not in config.MODELS[config.GATEKEEPER_MODEL]


def test_older_database_gets_the_new_columns(monkeypatch, tmp_path):
    path = tmp_path / "old.db"
    monkeypatch.setattr(config, "APP_DB_PATH", str(path))
    storage.init_db()
    conn = sqlite3.connect(path)
    conn.execute("ALTER TABLE users DROP COLUMN birth_date")
    conn.execute("ALTER TABLE materials DROP COLUMN topics")
    conn.execute("INSERT INTO users (id, balance, created_at) VALUES ('u1', 70, 'x')")
    conn.commit()
    conn.close()
    storage.init_db()
    assert storage.get_or_create_user("u1", None)["birth_date"] is None
    assert storage.get_balance("u1") == 70
