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
import json
import logging
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import config

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id          TEXT PRIMARY KEY,        -- the user's ID in Supabase Auth
    email       TEXT,
    balance     INTEGER NOT NULL DEFAULT 0 CHECK (balance >= 0),   -- credits
    created_at  TEXT NOT NULL,
    birth_date  TEXT                     -- typed by the student; empty until they give it
);

-- Every change to a balance, forever. Rows are only ever added, never edited,
-- and a user's amounts always add up to users.balance.
CREATE TABLE IF NOT EXISTS credit_ledger (
    id             TEXT PRIMARY KEY,
    user_id        TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind           TEXT NOT NULL,        -- grant | hold | release | charge | purchase | refund | refund_reversed
    amount         INTEGER NOT NULL,     -- + adds credit, - takes it
    reference      TEXT NOT NULL,        -- what caused it, e.g. the request ID
    model          TEXT,
    input_tokens   INTEGER,
    output_tokens  INTEGER,
    created_at     TEXT NOT NULL,
    UNIQUE (kind, reference)             -- the same event can never count twice
);
CREATE INDEX IF NOT EXISTS idx_ledger_user ON credit_ledger(user_id);

-- For rate limits. Kept separately from materials and chats, so deleting those
-- doesn't reset the limit.
CREATE TABLE IF NOT EXISTS usage_log (
    user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    action      TEXT NOT NULL,           -- upload | chat | purchase
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_log ON usage_log(user_id, action, created_at);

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
    created_at   TEXT NOT NULL,
    topics       TEXT                    -- short list made by a model, for the course filter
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

CREATE TABLE IF NOT EXISTS chats (
    id          TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    course_id   TEXT REFERENCES courses(id) ON DELETE SET NULL,   -- optional
    title       TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chats_user ON chats(user_id, updated_at);

-- One row = the student's message and its reply.
CREATE TABLE IF NOT EXISTS chat_turns (
    id                 TEXT PRIMARY KEY,
    chat_id            TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    client_message_id  TEXT NOT NULL,    -- chosen by the app, makes retries safe
    content            TEXT NOT NULL,
    status             TEXT NOT NULL,    -- pending | done | failed
    kind               TEXT,             -- answer | redirect | support
    answer             TEXT,
    model              TEXT,
    sources            TEXT,             -- JSON list of {source, page, material_id}
    credits_used       INTEGER NOT NULL DEFAULT 0,
    created_at         TEXT NOT NULL,
    UNIQUE (chat_id, client_message_id)
);
-- At most one message per chat can be waiting for its reply.
CREATE UNIQUE INDEX IF NOT EXISTS idx_turns_one_pending ON chat_turns(chat_id) WHERE status = 'pending';

-- No ON DELETE CASCADE: payment records usually have to be kept for tax, even
-- after an account is closed.
CREATE TABLE IF NOT EXISTS purchases (
    id               TEXT PRIMARY KEY,
    user_id          TEXT NOT NULL REFERENCES users(id),
    pack_id          TEXT NOT NULL,
    credits          INTEGER NOT NULL,
    currency         TEXT NOT NULL,
    amount           INTEGER NOT NULL,   -- smallest unit, e.g. cents, before tax
    provider         TEXT NOT NULL,      -- fake | stripe (later: apple, google)
    checkout_ref     TEXT,               -- the provider's checkout ID
    payment_ref      TEXT,               -- the provider's payment ID, once paid
    status           TEXT NOT NULL,      -- pending | paid | expired | failed | partially_refunded | refunded | disputed
    credits_to_undo  INTEGER NOT NULL DEFAULT 0,   -- owed back because of refunds
    disputed         INTEGER NOT NULL DEFAULT 0,
    credits_undone   INTEGER NOT NULL DEFAULT 0,   -- actually taken back so far
    created_at       TEXT NOT NULL,
    paid_at          TEXT
);
CREATE INDEX IF NOT EXISTS idx_purchases_user ON purchases(user_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_purchases_payment ON purchases(payment_ref);

-- Payment messages already handled, so a repeat does nothing.
CREATE TABLE IF NOT EXISTS payment_events (
    id          TEXT PRIMARY KEY,
    created_at  TEXT NOT NULL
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
        for table, column in (("courses", "user_id"), ("users", "balance")):
            columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
            if not columns or column in columns:
                continue
            raise RuntimeError(
                f"{config.APP_DB_PATH} was made by an older version (no {table}.{column}). "
                "Move or delete that file, then start again."
            )
        conn.executescript(SCHEMA)
        # Columns added later. CREATE TABLE IF NOT EXISTS doesn't change an existing table.
        for table, column in (("users", "birth_date"), ("materials", "topics")):
            if column not in {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")
        msg = "The server restarted while this was processing. Please upload the file again."
        conn.execute(
            "UPDATE jobs SET status='failed', error=?, updated_at=? WHERE status IN ('queued','running')",
            (msg, _now()),
        )
        conn.execute("UPDATE materials SET status='failed', error=? WHERE status='processing'", (msg,))
        conn.execute("UPDATE chat_turns SET status='failed' WHERE status='pending'")
        # Requests cut off by a crash never finished: give their credits back.
        # (Assumes one server process, like the job cleanup above.)
        for hold in conn.execute(
            """SELECT reference FROM credit_ledger h WHERE kind = 'hold' AND NOT EXISTS
               (SELECT 1 FROM credit_ledger r WHERE r.kind = 'release' AND r.reference = h.reference)"""
        ).fetchall():
            _release(conn, hold["reference"])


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

def get_or_create_user(user_id: str, email: str | None, signup_credits: int = 0) -> dict:
    """Find the user, adding them (with their free credits) on their first request."""
    with _db() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            # DO NOTHING: if two first requests arrive together, only one creates
            # the user, and only that one grants the credits.
            created = conn.execute(
                "INSERT INTO users (id, email, created_at) VALUES (?, ?, ?) ON CONFLICT (id) DO NOTHING",
                (user_id, email, _now()),
            ).rowcount
            if created and signup_credits > 0:
                _change_balance(conn, user_id, "grant", signup_credits, reference=f"signup:{user_id}")
        elif row["email"] != email:
            conn.execute("UPDATE users SET email = ? WHERE id = ?", (email, user_id))
        else:
            return dict(row)
        return dict(conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone())


def set_birth_date(user_id: str, birth_date: str) -> bool:
    """False if one is already saved: it can be given once, not changed to unlock models."""
    with _db() as conn:
        return conn.execute("UPDATE users SET birth_date = ? WHERE id = ? AND birth_date IS NULL",
                            (birth_date, user_id)).rowcount == 1


# --- Credits -------------------------------------------------------------------
# src/services/credits.py decides how much; this part records it safely. Each
# function is one transaction: the balance and its ledger rows change together
# or not at all.

def _change_balance(conn, user_id: str, kind: str, amount: int, reference: str,
                    model: str | None = None, input_tokens: int | None = None,
                    output_tokens: int | None = None) -> None:
    conn.execute("UPDATE users SET balance = balance + ? WHERE id = ?", (amount, user_id))
    conn.execute(
        """INSERT INTO credit_ledger
           (id, user_id, kind, amount, reference, model, input_tokens, output_tokens, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (new_id("led"), user_id, kind, amount, reference, model, input_tokens, output_tokens, _now()),
    )


def _release(conn, reference: str) -> sqlite3.Row:
    """Put a hold back. Fails if it was already put back (UNIQUE rule on the ledger)."""
    hold = conn.execute("SELECT * FROM credit_ledger WHERE kind = 'hold' AND reference = ?", (reference,)).fetchone()
    _change_balance(conn, hold["user_id"], "release", -hold["amount"], reference, hold["model"])
    return hold


def get_balance(user_id: str) -> int:
    with _db() as conn:
        return conn.execute("SELECT balance FROM users WHERE id = ?", (user_id,)).fetchone()[0]


def hold_credits(user_id: str, reference: str, amount: int, model: str) -> bool:
    """Set credits aside. False if the balance is too low."""
    with _db() as conn:
        # Check and subtract in ONE statement, so two requests at the same
        # moment can't both spend the same credits.
        enough = conn.execute(
            "UPDATE users SET balance = balance - ? WHERE id = ? AND balance >= ?", (amount, user_id, amount)
        ).rowcount
        if not enough:
            return False
        conn.execute(
            """INSERT INTO credit_ledger (id, user_id, kind, amount, reference, model, created_at)
               VALUES (?, ?, 'hold', ?, ?, ?, ?)""",
            (new_id("led"), user_id, -amount, reference, model, _now()),
        )
    return True


def release_hold(reference: str) -> None:
    """The request failed: give everything back."""
    with _db() as conn:
        _release(conn, reference)


def settle_hold(reference: str, used: int, input_tokens: int, output_tokens: int,
                turn: dict | None = None) -> int:
    """
    The request worked: give the hold back and charge the real cost. Returns the balance.
    turn: the chat reply to save (arguments of _finish_turn). It is saved in the
    same transaction, so a crash can't leave a student charged for a lost reply.
    """
    with _db() as conn:
        hold = _release(conn, reference)
        _change_balance(conn, hold["user_id"], "charge", -used, reference, hold["model"], input_tokens, output_tokens)
        if turn:
            _finish_turn(conn, **turn)
        return conn.execute("SELECT balance FROM users WHERE id = ?", (hold["user_id"],)).fetchone()[0]


def record_usage(user_id: str, action: str, limits: list[tuple[int, int]]) -> bool:
    """
    Count one use of an action, unless it would break a limit.
    limits: (how many, in how many seconds), e.g. [(10, 60), (300, 86400)].
    """
    now, checks, params = datetime.now(timezone.utc), [], []
    for allowed, seconds in limits:
        since = (now - timedelta(seconds=seconds)).isoformat(timespec="seconds")
        checks.append("(SELECT COUNT(*) FROM usage_log WHERE user_id = ? AND action = ? AND created_at > ?) < ?")
        params += [user_id, action, since, allowed]
    with _db() as conn:
        return conn.execute(
            f"INSERT INTO usage_log (user_id, action, created_at) SELECT ?, ?, ? WHERE {' AND '.join(checks)}",
            (user_id, action, _now(), *params),
        ).rowcount == 1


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


def course_topics(course_id: str) -> str:
    """The topics of all the course's ready files, without repeats. Empty if none are known."""
    with _db() as conn:
        rows = conn.execute("SELECT topics FROM materials WHERE course_id = ? AND status = 'ready' "
                            "AND topics IS NOT NULL ORDER BY created_at, id", (course_id,)).fetchall()
    topics = {}
    for row in rows:
        for topic in row["topics"].split(","):
            if topic.strip():
                topics.setdefault(topic.strip().lower(), topic.strip())
    return ", ".join(topics.values())[:3000]


def update_material(material_id: str, **fields) -> None:
    _update("materials", {"status", "page_count", "chunk_count", "error", "topics"}, material_id, fields)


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


# --- Chats -----------------------------------------------------------------------

def create_chat(user_id: str, course_id: str | None, title: str | None) -> dict:
    now  = _now()
    chat = {"id": new_id("cht"), "user_id": user_id, "course_id": course_id, "title": title,
            "created_at": now, "updated_at": now}
    with _db() as conn:
        conn.execute(
            """INSERT INTO chats (id, user_id, course_id, title, created_at, updated_at)
               VALUES (:id, :user_id, :course_id, :title, :created_at, :updated_at)""",
            chat,
        )
    return chat


def get_chat(chat_id: str, user_id: str) -> dict | None:
    with _db() as conn:
        row = conn.execute("SELECT * FROM chats WHERE id = ? AND user_id = ?", (chat_id, user_id)).fetchone()
    return dict(row) if row else None


def list_chats(user_id: str, offset: int, limit: int) -> tuple[list[dict], int]:
    with _db() as conn:
        return _page(conn, "SELECT * FROM chats WHERE user_id = ? ORDER BY updated_at DESC, rowid DESC",
                     "SELECT COUNT(*) FROM chats WHERE user_id = ?", (user_id,), offset, limit)


def delete_chat(chat_id: str) -> bool:
    """False if a message in it is still being answered."""
    with _db() as conn:
        return conn.execute(
            """DELETE FROM chats WHERE id = ? AND NOT EXISTS
               (SELECT 1 FROM chat_turns WHERE chat_id = chats.id AND status = 'pending')""",
            (chat_id,),
        ).rowcount == 1


def find_turn(chat_id: str, client_message_id: str) -> dict | None:
    with _db() as conn:
        row = conn.execute("SELECT * FROM chat_turns WHERE chat_id = ? AND client_message_id = ?",
                           (chat_id, client_message_id)).fetchone()
    return dict(row) if row else None


def begin_turn(chat_id: str, client_message_id: str, content: str) -> dict | None:
    """Record a new message, or restart a failed one. None if the chat is busy."""
    try:
        with _db() as conn:
            started = conn.execute(
                """INSERT INTO chat_turns (id, chat_id, client_message_id, content, status, created_at)
                   VALUES (?, ?, ?, ?, 'pending', ?)
                   ON CONFLICT (chat_id, client_message_id)
                   DO UPDATE SET status = 'pending' WHERE status = 'failed'""",
                (new_id("msg"), chat_id, client_message_id, content, _now()),
            ).rowcount
    except sqlite3.IntegrityError:   # another message in this chat is pending
        return None
    return find_turn(chat_id, client_message_id) if started else None


def _finish_turn(conn, turn_id: str, kind: str, answer: str, model: str | None = None,
                 sources: list[dict] | None = None, credits_used: int = 0) -> dict:
    kept = [{"source": c["source"], "page": c["page"], "material_id": c.get("material_id")} for c in sources or []]
    conn.execute(
        """UPDATE chat_turns SET status = 'done', kind = ?, answer = ?, model = ?, sources = ?, credits_used = ?
           WHERE id = ?""",
        (kind, answer, model, json.dumps(kept), credits_used, turn_id),
    )
    turn = dict(conn.execute("SELECT * FROM chat_turns WHERE id = ?", (turn_id,)).fetchone())
    # The first message also becomes the title of an untitled chat.
    title = " ".join(turn["content"].split())[:60]
    conn.execute("UPDATE chats SET updated_at = ?, title = COALESCE(title, ?) WHERE id = ?",
                 (_now(), title, turn["chat_id"]))
    return turn


def finish_turn(turn_id: str, kind: str, answer: str) -> dict:
    """Save a free reply. Paid replies are saved by settle_hold, together with the charge."""
    with _db() as conn:
        return _finish_turn(conn, turn_id, kind, answer)


def fail_turn(turn_id: str) -> None:
    with _db() as conn:
        conn.execute("UPDATE chat_turns SET status = 'failed' WHERE id = ? AND status = 'pending'", (turn_id,))


def list_turns(chat_id: str, offset: int, limit: int) -> tuple[list[dict], int]:
    """Answered turns, newest first."""
    with _db() as conn:
        return _page(conn, "SELECT * FROM chat_turns WHERE chat_id = ? AND status = 'done' ORDER BY rowid DESC",
                     "SELECT COUNT(*) FROM chat_turns WHERE chat_id = ? AND status = 'done'", (chat_id,), offset, limit)


def recent_turns(chat_id: str, limit: int) -> list[dict]:
    """The last answered turns, oldest first."""
    return list_turns(chat_id, 0, limit)[0][::-1]


# --- Purchases -------------------------------------------------------------------
# Functions taking event_id do nothing if that event was already handled. The
# event is recorded in the same transaction as its effect, so a crash in
# between undoes both and the provider's next attempt works normally.

def create_purchase(user_id: str, pack_id: str, credits: int, currency: str, amount: int, provider: str) -> dict:
    purchase_id = new_id("pur")
    with _db() as conn:
        conn.execute(
            """INSERT INTO purchases (id, user_id, pack_id, credits, currency, amount, provider, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)""",
            (purchase_id, user_id, pack_id, credits, currency, amount, provider, _now()),
        )
    return get_purchase(purchase_id)


def get_purchase(purchase_id: str) -> dict | None:
    """Not limited to one user; callers showing it to a student must check user_id."""
    with _db() as conn:
        row = conn.execute("SELECT * FROM purchases WHERE id = ?", (purchase_id,)).fetchone()
    return dict(row) if row else None


def list_purchases(user_id: str, offset: int, limit: int) -> tuple[list[dict], int]:
    with _db() as conn:
        return _page(conn, "SELECT * FROM purchases WHERE user_id = ? ORDER BY rowid DESC",
                     "SELECT COUNT(*) FROM purchases WHERE user_id = ?", (user_id,), offset, limit)


def set_checkout_ref(purchase_id: str, checkout_ref: str) -> None:
    with _db() as conn:
        conn.execute("UPDATE purchases SET checkout_ref = ? WHERE id = ?", (checkout_ref, purchase_id))


def _is_new_event(conn, event_id: str) -> bool:
    return conn.execute("INSERT INTO payment_events (id, created_at) VALUES (?, ?) ON CONFLICT (id) DO NOTHING",
                        (event_id, _now())).rowcount == 1


def complete_purchase(event_id: str, purchase_id: str, checkout_ref: str, payment_ref: str,
                      currency: str, amount: int) -> None:
    """The money arrived: add the credits, once."""
    with _db() as conn:
        if not _is_new_event(conn, event_id):
            return
        # The details must match what we asked for. paid_at IS NULL also stops a
        # second, different event from paying out the same purchase again.
        updated = conn.execute(
            """UPDATE purchases SET status = 'paid', payment_ref = ?, paid_at = ?
               WHERE id = ? AND checkout_ref = ? AND currency = ? AND amount = ? AND paid_at IS NULL""",
            (payment_ref, _now(), purchase_id, checkout_ref, currency, amount),
        ).rowcount
        if not updated:
            log.error("Payment %s not credited: purchase %s is already paid or does not match", payment_ref, purchase_id)
            return
        purchase = conn.execute("SELECT * FROM purchases WHERE id = ?", (purchase_id,)).fetchone()
        _change_balance(conn, purchase["user_id"], "purchase", purchase["credits"], reference=purchase_id)


def close_purchase(event_id: str, purchase_id: str, status: str) -> None:
    """The checkout expired or failed. Never touches a paid purchase."""
    with _db() as conn:
        if _is_new_event(conn, event_id):
            conn.execute("UPDATE purchases SET status = ? WHERE id = ? AND paid_at IS NULL", (status, purchase_id))


def apply_refund(event_id: str, payment_ref: str, paid: int, refunded: int) -> bool:
    """Take back credits in proportion to the money refunded so far. False if the payment is unknown."""
    with _db() as conn:
        purchase = conn.execute("SELECT * FROM purchases WHERE payment_ref = ?", (payment_ref,)).fetchone()
        if purchase is None:
            return False
        if _is_new_event(conn, event_id):
            # MAX: "refunded" is a running total, and events can arrive out of order.
            conn.execute("UPDATE purchases SET credits_to_undo = MAX(credits_to_undo, ?) WHERE id = ?",
                         (purchase["credits"] * refunded // paid, purchase["id"]))
            _undo_credits(conn, purchase["id"], event_id)
    return True


def set_disputed(event_id: str, payment_ref: str, disputed: bool) -> None:
    """The student's bank pulled the money back (True), or returned it to us (False)."""
    with _db() as conn:
        purchase = conn.execute("SELECT id FROM purchases WHERE payment_ref = ?", (payment_ref,)).fetchone()
        if purchase is None:
            log.warning("Dispute for unknown payment %s", payment_ref)
        elif _is_new_event(conn, event_id):
            conn.execute("UPDATE purchases SET disputed = ? WHERE id = ?", (int(disputed), purchase["id"]))
            _undo_credits(conn, purchase["id"], event_id)


def _undo_credits(conn, purchase_id: str, event_id: str) -> None:
    """Move the balance to match the purchase's refunds and disputes."""
    p      = conn.execute("SELECT * FROM purchases WHERE id = ?", (purchase_id,)).fetchone()
    target = p["credits"] if p["disputed"] else p["credits_to_undo"]
    change = target - p["credits_undone"]
    if change > 0:
        balance = conn.execute("SELECT balance FROM users WHERE id = ?", (p["user_id"],)).fetchone()[0]
        if balance < change:
            log.warning("Purchase %s: %s credits to take back but only %s left", purchase_id, change, balance)
            change = balance   # already spent; a balance never goes below zero
    if change:
        _change_balance(conn, p["user_id"], "refund" if change > 0 else "refund_reversed", -change, reference=event_id)
    if p["disputed"]:
        status = "disputed"
    elif p["credits_to_undo"] >= p["credits"]:
        status = "refunded"
    else:
        status = "partially_refunded" if p["credits_to_undo"] else "paid"
    conn.execute("UPDATE purchases SET credits_undone = credits_undone + ?, status = ? WHERE id = ?",
                 (change, status, purchase_id))
