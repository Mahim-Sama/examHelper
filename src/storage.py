# src/storage.py
"""
The API's own records: courses, materials (uploaded files) and jobs.

Uses SQLite: a whole database in one file (data/app.db), built into Python,
no server to run. Good enough for development and a small launch. In Phase 2
this moves to Postgres (e.g. Supabase); keeping all SQL in this one module
makes that swap local.

Vectors are NOT stored here; they live in Pinecone. This file only tracks
which courses and files exist and what state their processing is in.
"""
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS courses (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    exam_date   TEXT,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS materials (
    id           TEXT PRIMARY KEY,
    course_id    TEXT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    filename     TEXT NOT NULL,
    type         TEXT NOT NULL,
    status       TEXT NOT NULL,          -- processing | ready | failed
    page_count   INTEGER,
    chunk_count  INTEGER,
    error        TEXT,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_materials_course ON materials(course_id);

CREATE TABLE IF NOT EXISTS jobs (
    id           TEXT PRIMARY KEY,
    kind         TEXT NOT NULL,          -- ingest (more kinds later, e.g. plan)
    material_id  TEXT REFERENCES materials(id) ON DELETE CASCADE,
    status       TEXT NOT NULL,          -- queued | running | succeeded | failed
    progress     REAL NOT NULL DEFAULT 0,
    error        TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    """Readable random IDs, e.g. crs_3f9a1c2b7d4e5f60. The prefix shows what it is."""
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


@contextmanager
def _db():
    """Open a connection, commit on success, roll back on error, always close."""
    conn = sqlite3.connect(config.APP_DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db() -> None:
    """Create tables if needed. Jobs left running by a crash/restart are marked failed."""
    Path(config.APP_DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    with _db() as conn:
        conn.executescript(SCHEMA)
        msg = "The server restarted while this was processing. Please upload the file again."
        conn.execute(
            "UPDATE jobs SET status='failed', error=?, updated_at=? WHERE status IN ('queued','running')",
            (msg, _now()),
        )
        conn.execute("UPDATE materials SET status='failed', error=? WHERE status='processing'", (msg,))


def _update(table: str, allowed: set[str], row_id: str, fields: dict) -> None:
    unknown = set(fields) - allowed
    if unknown:
        raise ValueError(f"Cannot update {table} fields: {unknown}")
    if not fields:
        return
    assignments = ", ".join(f"{name} = ?" for name in fields)
    with _db() as conn:
        conn.execute(f"UPDATE {table} SET {assignments} WHERE id = ?", (*fields.values(), row_id))


def _page(conn, sql_rows: str, sql_count: str, params: tuple, offset: int, limit: int):
    total = conn.execute(sql_count, params).fetchone()[0]
    rows  = conn.execute(f"{sql_rows} LIMIT ? OFFSET ?", (*params, limit, offset)).fetchall()
    return [dict(r) for r in rows], total


# --- Courses -------------------------------------------------------------------

def create_course(name: str, exam_date: str | None) -> dict:
    course = {"id": new_id("crs"), "name": name, "exam_date": exam_date, "created_at": _now()}
    with _db() as conn:
        conn.execute(
            "INSERT INTO courses (id, name, exam_date, created_at) VALUES (:id, :name, :exam_date, :created_at)",
            course,
        )
    return course


def get_course(course_id: str) -> dict | None:
    with _db() as conn:
        row = conn.execute("SELECT * FROM courses WHERE id = ?", (course_id,)).fetchone()
    return dict(row) if row else None


def list_courses(offset: int, limit: int) -> tuple[list[dict], int]:
    with _db() as conn:
        return _page(conn, "SELECT * FROM courses ORDER BY created_at DESC, id",
                     "SELECT COUNT(*) FROM courses", (), offset, limit)


def delete_course(course_id: str) -> None:
    with _db() as conn:
        conn.execute("DELETE FROM courses WHERE id = ?", (course_id,))


# --- Materials -----------------------------------------------------------------

def create_material(material_id: str, course_id: str, filename: str, material_type: str) -> dict:
    material = {
        "id": material_id, "course_id": course_id, "filename": filename, "type": material_type,
        "status": "processing", "page_count": None, "chunk_count": None, "error": None,
        "created_at": _now(),
    }
    with _db() as conn:
        conn.execute(
            """INSERT INTO materials (id, course_id, filename, type, status, page_count, chunk_count, error, created_at)
               VALUES (:id, :course_id, :filename, :type, :status, :page_count, :chunk_count, :error, :created_at)""",
            material,
        )
    return material


def get_material(material_id: str) -> dict | None:
    with _db() as conn:
        row = conn.execute("SELECT * FROM materials WHERE id = ?", (material_id,)).fetchone()
    return dict(row) if row else None


def list_materials(course_id: str, offset: int, limit: int) -> tuple[list[dict], int]:
    with _db() as conn:
        return _page(conn, "SELECT * FROM materials WHERE course_id = ? ORDER BY created_at DESC, id",
                     "SELECT COUNT(*) FROM materials WHERE course_id = ?", (course_id,), offset, limit)


def count_materials(course_id: str, status: str | None = None) -> int:
    sql, params = "SELECT COUNT(*) FROM materials WHERE course_id = ?", [course_id]
    if status:
        sql += " AND status = ?"
        params.append(status)
    with _db() as conn:
        return conn.execute(sql, params).fetchone()[0]


def update_material(material_id: str, **fields) -> None:
    _update("materials", {"status", "page_count", "chunk_count", "error"}, material_id, fields)


def delete_material(material_id: str) -> None:
    with _db() as conn:
        conn.execute("DELETE FROM materials WHERE id = ?", (material_id,))


# --- Jobs ----------------------------------------------------------------------

def create_job(kind: str, material_id: str | None = None) -> dict:
    now = _now()
    job = {"id": new_id("job"), "kind": kind, "material_id": material_id, "status": "queued",
           "progress": 0.0, "error": None, "created_at": now, "updated_at": now}
    with _db() as conn:
        conn.execute(
            """INSERT INTO jobs (id, kind, material_id, status, progress, error, created_at, updated_at)
               VALUES (:id, :kind, :material_id, :status, :progress, :error, :created_at, :updated_at)""",
            job,
        )
    return job


def get_job(job_id: str) -> dict | None:
    with _db() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return dict(row) if row else None


def update_job(job_id: str, **fields) -> None:
    if fields:
        fields["updated_at"] = _now()
    _update("jobs", {"status", "progress", "error", "updated_at"}, job_id, fields)
