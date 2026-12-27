# src/services/chat.py
"""
One chatbot message, start to finish.

  start()   check limits and record the message
  answer()  gatekeeper -> credit check -> search notes -> model -> charge and save

start() is quick and its errors are normal HTTP errors. answer() is the slow
part: the plain endpoint waits for it, the streaming one runs it in a thread.

A turn is one student message plus its reply. Its clientMessageId, chosen by
the app, makes retries safe: sending the same one again returns the saved
reply instead of charging twice.
"""
import logging
from typing import Callable
import config
from src import storage
from src.api.errors import APIError
from src.generation.generator import build_context
from src.generation.llm import estimate_tokens
from src.generation.prompts import TUTOR_COURSE_RULE, TUTOR_PROMPT
from src.retrieval.retriever import retrieve
from src.services import credits
from src.services.academic import ACADEMIC, FREE_REPLIES, classify, course_block

log = logging.getLogger(__name__)

MAX_TOKENS = 4096


def start(user: dict, chat: dict, content: str, client_id: str) -> dict:
    """Record the message. Returns the turn; status 'done' means it was already answered."""
    existing = storage.find_turn(chat["id"], client_id)
    if existing and existing["content"] != content:
        raise APIError(409, "MESSAGE_ID_REUSED", "This clientMessageId was already used for a different message.")
    if existing and existing["status"] == "done":
        return existing
    if not storage.record_usage(user["id"], "chat", [(config.CHAT_PER_MINUTE, 60), (config.CHAT_PER_DAY, 86400)]):
        raise APIError(429, "RATE_LIMITED", "You're sending messages too quickly. Please wait a little and try again.")
    turn = storage.begin_turn(chat["id"], client_id, content)
    if turn is None:
        raise APIError(409, "CHAT_BUSY", "This chat is still answering a message. Please wait for it to finish.")
    return turn


def answer(user: dict, chat: dict, turn: dict, model_id: str,
           on_text: Callable[[str], None] | None = None) -> dict:
    """Produce and save the reply. on_text receives it piece by piece (streaming)."""
    try:
        return _answer(user, chat, turn, model_id, on_text)
    except BaseException:
        storage.fail_turn(turn["id"])   # lets the app retry with the same clientMessageId
        raise


def _answer(user, chat, turn, model_id, on_text) -> dict:
    earlier = storage.recent_turns(chat["id"], limit=20)   # oldest first
    course  = storage.get_course(chat["course_id"], user["id"]) if chat["course_id"] else None
    if course:
        course["topics"] = storage.course_topics(course["id"])

    # Before the credit check on purpose: someone in distress must get the
    # support reply even with an empty balance.
    label = classify(turn["content"], earlier[-3:], course)
    if label != ACADEMIC:
        kind, text = FREE_REPLIES[label]
        if on_text:
            on_text(text)
        return storage.finish_turn(turn["id"], kind=kind, answer=text)

    credits.require_some_credit(user["id"])
    answered = [t for t in earlier if t["kind"] == "answer"]
    chunks   = _find_notes(chat, turn["content"], answered)
    credits.run_paid(user["id"], model_id, _messages(turn["content"], answered, chunks, course), MAX_TOKENS, on_text,
                     turn={"turn_id": turn["id"], "kind": "answer", "model": model_id, "sources": chunks})
    return storage.find_turn(chat["id"], turn["client_message_id"])


def _find_notes(chat: dict, question: str, answered: list[dict]) -> list[dict]:
    """Relevant pieces of the course material; empty if there is no course or nothing fits."""
    course_id = chat["course_id"]
    if not course_id or storage.count_materials(course_id, status="ready") == 0:
        return []
    query = question
    if len(question) < 60 and answered:
        # "Explain that again" finds nothing on its own; add what came before.
        query = f"{answered[-1]['content'][:500]}\n{question}"
    try:
        chunks = retrieve(query, namespace=course_id)
    except Exception:
        log.exception("Retrieval failed for course %s", course_id)
        raise APIError(502, "SEARCH_ERROR", "Searching your material failed. Please try again later.")
    # Search always returns its best matches, even when nothing really matches.
    return [c for c in chunks if c.get("rerank_score", 0) >= config.CHAT_MIN_RELEVANCE]


def _messages(question: str, answered: list[dict], chunks: list[dict], course: dict | None) -> list[dict]:
    """The conversation as sent to the model: rules, recent turns, then the new message."""
    # The model remembers nothing, so history is resent (and paid for) every
    # time. Keep the newest turns that fit the budget.
    history, used = [], 0
    for turn in reversed(answered):
        pair = [{"role": "user", "content": turn["content"]}, {"role": "assistant", "content": turn["answer"]}]
        used += estimate_tokens(pair)
        if used > config.CHAT_HISTORY_TOKENS:
            break
        history = pair + history

    notes = f"<course_material>\n{build_context(chunks)}\n</course_material>\n\n" if chunks else ""
    system = TUTOR_PROMPT + (TUTOR_COURSE_RULE if course else "")
    about  = course_block(course) if course else ""
    return [{"role": "system", "content": system}, *history, {"role": "user", "content": about + notes + question}]
