# src/services/ingest.py
"""
Background job that turns one uploaded file into searchable vectors.

Runs after the upload request has already returned, so the student isn't
left waiting (embedding can pause for a minute at a time because of Cohere's
rate limit). The frontend follows progress through GET /v1/jobs/{jobId}.
"""
import logging
from pathlib import Path
from src import storage
from src.ingestion.loader import load_file
from src.ingestion.chunker import chunk_documents
from src.ingestion.embedder import embed_and_store
from src.services.academic import describe_topics

log = logging.getLogger(__name__)


class IngestError(Exception):
    """A problem with the file itself; the message is safe to show the student."""


def run_ingest_job(job_id: str, material_id: str, course_id: str,
                   file_path: Path, filename: str, material_type: str) -> None:
    storage.update_job(job_id, status="running", progress=0.0)
    try:
        docs = load_file(file_path, priority=material_type, source_name=filename)
        if not docs:
            raise IngestError(
                "No text could be read from this file. If it is a scan or photo, "
                "try a clearer image; scanned-PDF support is coming."
            )
        for doc in docs:
            doc.metadata["course_id"]   = course_id
            doc.metadata["material_id"] = material_id

        chunks = chunk_documents(docs)
        storage.update_job(job_id, progress=0.05)

        # Loading/chunking is quick; embedding is the slow part (5% -> 95%).
        embed_and_store(
            chunks,
            namespace   = course_id,
            id_prefix   = material_id,
            on_progress = lambda fraction: storage.update_job(job_id, progress=round(0.05 + 0.9 * fraction, 3)),
        )

        storage.update_material(material_id, status="ready", page_count=len(docs), chunk_count=len(chunks),
                                topics=describe_topics(chunks))
        storage.update_job(job_id, status="succeeded", progress=1.0)

    except Exception as e:
        if isinstance(e, IngestError):
            message = str(e)
        else:
            # Full details go to the server log; the student gets a safe message.
            log.exception("Ingest job %s failed for material %s", job_id, material_id)
            message = "Processing failed because of a server or service error. Please try again later."
        storage.update_material(material_id, status="failed", error=message)
        storage.update_job(job_id, status="failed", error=message)
