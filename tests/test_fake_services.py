# tests/test_fake_services.py
"""FAKE_SERVICES=true must run the whole API with no keys and no outside calls."""
import pytest
from fastapi.testclient import TestClient
import config
from src import fakes


@pytest.fixture
def fake_mode(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setattr(config, "UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr(config, "APP_API_KEY", "")
    monkeypatch.setattr(config, "APP_ENV", "development")
    monkeypatch.setattr(config, "FAKE_SERVICES", True)
    monkeypatch.setattr(config, "LLM_API_KEY", "")
    monkeypatch.setattr(fakes, "LLM_DELAY", 0)
    monkeypatch.setattr(fakes, "EMBED_DELAY", 0)

    # Any attempt to reach a real service fails the test.
    def blocked(*args, **kwargs):
        raise AssertionError("a real service was called in fake mode")
    for target in ("src.ingestion.embedder.get_cohere", "src.ingestion.embedder.get_pinecone",
                   "src.ingestion.embedder.get_index", "src.ingestion.embedder.get_bm25",
                   "src.retrieval.retriever.get_cohere", "src.retrieval.retriever.get_index",
                   "src.retrieval.retriever.get_bm25", "src.generation.llm.httpx.post"):
        monkeypatch.setattr(target, blocked)


def test_full_flow_without_keys(fake_mode):
    from src.api.app import create_app
    with TestClient(create_app()) as client:
        assert client.get("/v1/health").json()["fakeServices"] is True

        course_id = client.post("/v1/courses", json={"name": "Stats"}).json()["id"]
        base = f"/v1/courses/{course_id}"
        up = client.post(f"{base}/materials", files={"file": ("notes.txt", b"A PMF gives P(X=x).", "text/plain")})
        assert up.status_code == 202, up.text
        job = client.get(f"/v1/jobs/{up.json()['jobId']}").json()
        assert job["status"] == "succeeded" and job["progress"] == 1.0

        answer = client.post(f"{base}/ask", json={"question": "What is a PMF?"}).json()
        assert "What is a PMF?" in answer["answer"]
        assert answer["sources"]
        assert client.post(f"{base}/problems", json={"topic": "PMF"}).status_code == 200
        assert client.post(f"{base}/recap", json={"topic": "PMF"}).status_code == 200

        assert client.delete(f"{base}/materials/{up.json()['material']['id']}").status_code == 204
        assert client.delete(base).status_code == 204


def test_refuses_to_start_in_production(fake_mode, monkeypatch):
    from src.api.app import create_app
    monkeypatch.setattr(config, "APP_ENV", "production")
    with pytest.raises(RuntimeError, match="FAKE_SERVICES"):
        with TestClient(create_app()):
            pass
