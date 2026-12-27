# tests/test_api.py
"""
API tests. External services (Cohere, Pinecone, the LLM) are replaced with
fakes, so these run offline, fast and free:

    pip install -r requirements-dev.txt
    pytest
"""
import pytest
from fastapi.testclient import TestClient
import config
from decimal import Decimal
from src.generation.llm import LLMError, LLMResult


@pytest.fixture
def fake(monkeypatch, tmp_path):
    """Point storage at a temp folder and record calls to external services."""
    monkeypatch.setattr(config, "APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setattr(config, "UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr(config, "FAKE_SERVICES", False)

    calls = {"embed": [], "delete_ns": [], "delete_prefix": [], "retrieve": [], "llm": []}

    def fake_embed(chunks, namespace="", id_prefix=None, on_progress=None, **_):
        calls["embed"].append({"chunks": chunks, "namespace": namespace, "id_prefix": id_prefix})
        if on_progress:
            on_progress(1.0)

    def fake_retrieve(query, namespace="", **_):
        calls["retrieve"].append({"query": query, "namespace": namespace})
        return [
            {"text": "A PMF gives P(X=x).", "source": "notes.txt", "page": 1, "priority": "normal",
             "material_id": "mat_x", "score": 0.9},
            {"text": "More on PMFs.", "source": "notes.txt", "page": 1, "priority": "normal",
             "material_id": "mat_x", "score": 0.8},
        ]

    def fake_chat(messages, model_id, max_tokens, on_text=None):
        calls["llm"].append({"system": messages[0]["content"], "user": messages[-1]["content"], "model": model_id})
        return LLMResult("**Answer** with $x^2$", 1000, 200, Decimal("0.002"))   # 3 credits at 1.5x

    monkeypatch.setattr("src.services.ingest.embed_and_store", fake_embed)
    monkeypatch.setattr("src.api.routes.retrieve", fake_retrieve)
    monkeypatch.setattr("src.api.routes.delete_namespace", lambda ns: calls["delete_ns"].append(ns))
    monkeypatch.setattr("src.api.routes.delete_vectors_by_prefix",
                        lambda prefix, namespace="": calls["delete_prefix"].append((prefix, namespace)))
    monkeypatch.setattr(config, "CREDIT_MARKUP", Decimal("1.5"))
    monkeypatch.setattr("src.services.credits.chat", fake_chat)
    # The filter and the topic list use a small model of our own: never call it for real.
    monkeypatch.setattr("src.services.academic.chat", lambda *a, **k: LLMResult("academic", 1, 1, Decimal(0)))
    return calls


@pytest.fixture
def client(fake):
    """A client logged in as one test student. Real token checks: see test_auth.py."""
    from src import storage
    from src.api.app import create_app
    from src.api.security import current_user
    app = create_app()
    app.dependency_overrides[current_user] = lambda: storage.get_or_create_user("user-1", "one@example.com", 1000)
    with TestClient(app) as c:   # `with` runs startup (creates the database)
        yield c


def make_course(client, name="Probability"):
    r = client.post("/v1/courses", json={"name": name, "examDate": "2027-01-15"})
    assert r.status_code == 201, r.text
    return r.json()


def upload(client, course_id, name="notes.txt", content=b"A PMF gives P(X=x).\n\nA PDF is for continuous variables.",
           material_type="exam_hint"):
    return client.post(f"/v1/courses/{course_id}/materials",
                       files={"file": (name, content, "text/plain")}, data={"type": material_type})


def assert_error(response, status, code):
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"error"}
    assert body["error"]["code"] == code
    assert body["error"]["message"]


# --- Health ------------------------------------------------------------------------

def test_health(client):
    r = client.get("/v1/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert "llmProvider" in r.json()


# --- Courses -----------------------------------------------------------------------

def test_course_lifecycle_and_camel_case(client, fake):
    course = make_course(client)
    assert course["id"].startswith("crs_")
    assert course["examDate"] == "2027-01-15"
    assert "createdAt" in course and "created_at" not in course

    assert client.get(f"/v1/courses/{course['id']}").json() == course

    r = client.delete(f"/v1/courses/{course['id']}")
    assert r.status_code == 204
    assert fake["delete_ns"] == [course["id"]]
    assert_error(client.get(f"/v1/courses/{course['id']}"), 404, "COURSE_NOT_FOUND")


def test_course_list_is_paginated(client):
    for i in range(3):
        make_course(client, f"Course {i}")
    body = client.get("/v1/courses", params={"page": 2, "pageSize": 2}).json()
    assert len(body["data"]) == 1
    assert body["pagination"] == {"page": 2, "pageSize": 2, "totalItems": 3, "totalPages": 2}


def test_validation_error_shape(client):
    r = client.post("/v1/courses", json={"name": ""})
    assert_error(r, 422, "VALIDATION_ERROR")
    assert r.json()["error"]["details"][0]["loc"][-1] == "name"


def test_unknown_route_uses_error_shape(client):
    assert_error(client.get("/v1/nope"), 404, "NOT_FOUND")


# --- Materials and jobs ------------------------------------------------------------

def test_upload_processes_in_background(client, fake):
    course = make_course(client)
    r = upload(client, course["id"])
    assert r.status_code == 202, r.text
    body = r.json()
    material_id = body["material"]["id"]
    assert body["material"]["filename"] == "notes.txt"
    assert body["material"]["type"] == "exam_hint"

    # TestClient runs background tasks before returning, so the job is done.
    job = client.get(f"/v1/jobs/{body['jobId']}").json()
    assert job["status"] == "succeeded" and job["progress"] == 1.0

    material = client.get(f"/v1/courses/{course['id']}/materials/{material_id}").json()
    assert material["status"] == "ready"
    assert material["chunkCount"] >= 1

    # Vectors go into the course's namespace, IDs prefixed by the material ID,
    # and chunks cite the original filename with the student's chosen type.
    call = fake["embed"][0]
    assert call["namespace"] == course["id"]
    assert call["id_prefix"] == material_id
    meta = call["chunks"][0].metadata
    assert meta["source"] == "notes.txt" and meta["priority"] == "exam_hint"
    assert meta["material_id"] == material_id and meta["course_id"] == course["id"]

    listing = client.get(f"/v1/courses/{course['id']}/materials").json()
    assert listing["pagination"]["totalItems"] == 1


def test_upload_rejects_bad_files(client, monkeypatch):
    course = make_course(client)
    assert_error(upload(client, course["id"], name="virus.exe"), 415, "UNSUPPORTED_FILE_TYPE")
    assert_error(upload(client, course["id"], content=b""), 422, "EMPTY_FILE")
    monkeypatch.setattr(config, "MAX_UPLOAD_MB", 0.00001)   # about 10 bytes
    assert_error(upload(client, course["id"]), 413, "FILE_TOO_LARGE")
    assert_error(upload(client, "crs_missing"), 404, "COURSE_NOT_FOUND")


def test_upload_path_in_filename_is_ignored(client):
    course = make_course(client)
    r = upload(client, course["id"], name="../../etc/notes.txt")
    assert r.status_code == 202
    assert r.json()["material"]["filename"] == "notes.txt"


def test_failed_ingest_reports_safe_message(client, monkeypatch):
    def broken_embed(*a, **k):
        raise RuntimeError("cohere: secret internal detail")
    monkeypatch.setattr("src.services.ingest.embed_and_store", broken_embed)

    course = make_course(client)
    body = upload(client, course["id"]).json()
    job = client.get(f"/v1/jobs/{body['jobId']}").json()
    assert job["status"] == "failed"
    assert "secret" not in job["error"]
    material = client.get(f"/v1/courses/{course['id']}/materials/{body['material']['id']}").json()
    assert material["status"] == "failed"


def test_delete_material_removes_its_vectors(client, fake):
    course = make_course(client)
    material_id = upload(client, course["id"]).json()["material"]["id"]
    r = client.delete(f"/v1/courses/{course['id']}/materials/{material_id}")
    assert r.status_code == 204
    assert fake["delete_prefix"] == [(f"{material_id}_", course["id"])]
    assert_error(client.get(f"/v1/courses/{course['id']}/materials/{material_id}"), 404, "MATERIAL_NOT_FOUND")


# --- Studying ----------------------------------------------------------------------

def test_ask_needs_processed_material(client):
    course = make_course(client)
    assert_error(client.post(f"/v1/courses/{course['id']}/ask", json={"question": "What is a PMF?"}),
                 409, "NO_MATERIALS")


def test_ask_searches_course_and_returns_sources(client, fake):
    course = make_course(client)
    upload(client, course["id"])
    r = client.post(f"/v1/courses/{course['id']}/ask", json={"question": "What is a PMF?"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["answer"] == "**Answer** with $x^2$"
    assert body["sources"] == [{"file": "notes.txt", "page": 1, "materialId": "mat_x"}]   # deduplicated
    assert fake["retrieve"][0] == {"query": "What is a PMF?", "namespace": course["id"]}


def test_problems_sends_topic_to_llm(client, fake):
    course = make_course(client)
    upload(client, course["id"])
    r = client.post(f"/v1/courses/{course['id']}/problems", json={"topic": "Bayes rule", "count": 2})
    assert r.status_code == 200, r.text
    assert "Bayes rule" in fake["llm"][-1]["user"]
    assert_error(client.post(f"/v1/courses/{course['id']}/problems", json={"topic": "x", "count": 50}),
                 422, "VALIDATION_ERROR")


def test_recap(client):
    course = make_course(client)
    upload(client, course["id"])
    r = client.post(f"/v1/courses/{course['id']}/recap", json={"topic": "PMF"})
    assert r.status_code == 200
    assert r.json()["markdown"]


def test_llm_failure_returns_502(client, monkeypatch):
    def failing(*a, **k):
        raise LLMError("gemini API error 400: key=abc")
    monkeypatch.setattr("src.services.credits.chat", failing)
    course = make_course(client)
    upload(client, course["id"])
    r = client.post(f"/v1/courses/{course['id']}/ask", json={"question": "hi"})
    assert_error(r, 502, "LLM_ERROR")
    assert "abc" not in r.text
