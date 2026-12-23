# src/storage.py
"""
The API's own records: users, courses, materials (uploaded files) and jobs.

Every course belongs to one user. Functions that read on behalf of a student
take user_id and return nothing for someone else's data.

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
CREATE TABLE IF NOT EXISTS users (
    id          TEXT PRIMARY KEY,        -- the user's ID in Supabase Auth
    email       TEXT,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS courses (
    id          TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    exam_date   TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_courses_user ON courses(user_id);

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
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(courses)")}
        if columns and "user_id" not in columns:
            raise RuntimeError(
                f"{config.APP_DB_PATH} was made by an older version without user accounts. "
                "Move or delete that file, then start again."
            )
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


# --- Users ---------------------------------------------------------------------

def get_or_create_user(user_id: str, email: str | None) -> dict:
    """Find the user, adding them on their first request. Keeps the email up to date."""
    with _db() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None or row["email"] != email:
            # ON CONFLICT: two first requests arriving together must not clash.
            conn.execute(
                """INSERT INTO users (id, email, created_at) VALUES (?, ?, ?)
                   ON CONFLICT (id) DO UPDATE SET email = excluded.email""",
                (user_id, email, _now()),
            )
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return dict(row)


# --- Courses -------------------------------------------------------------------

def create_course(user_id: str, name: str, exam_date: str | None) -> dict:
    course = {"id": new_id("crs"), "user_id": user_id, "name": name, "exam_date": exam_date, "created_at": _now()}
    with _db() as conn:
        conn.execute(
            "INSERT INTO courses (id, user_id, name, exam_date, created_at) "
            "VALUES (:id, :user_id, :name, :exam_date, :created_at)",
            course,
        )
    return course


def get_course(course_id: str, user_id: str) -> dict | None:
    with _db() as conn:
        row = conn.execute("SELECT * FROM courses WHERE id = ? AND user_id = ?", (course_id, user_id)).fetchone()
    return dict(row) if row else None


def list_courses(user_id: str, offset: int, limit: int) -> tuple[list[dict], int]:
    with _db() as conn:
        return _page(conn, "SELECT * FROM courses WHERE user_id = ? ORDER BY created_at DESC, id",
                     "SELECT COUNT(*) FROM courses WHERE user_id = ?", (user_id,), offset, limit)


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


def get_job(job_id: str, user_id: str) -> dict | None:
    """A job belongs to whoever owns the course its material is in."""
    with _db() as conn:
        row = conn.execute(
            """SELECT jobs.* FROM jobs
               JOIN materials ON materials.id = jobs.material_id
               JOIN courses   ON courses.id   = materials.course_id
               WHERE jobs.id = ? AND courses.user_id = ?""",
            (job_id, user_id),
        ).fetchone()
    return dict(row) if row else None


def update_job(job_id: str, **fields) -> None:
    if fields:
        fields["updated_at"] = _now()
    _update("jobs", {"status", "progress", "error", "updated_at"}, job_id, fields)
