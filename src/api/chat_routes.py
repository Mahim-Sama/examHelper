# src/api/chat_routes.py
"""
Chatbot endpoints. The work happens in src/services/chat.py.

Streaming uses Server-Sent Events (SSE): the response stays open and the
server writes small text blocks, "event: <name>" plus "data: <json>".
"""
import json
import queue
import threading
from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.responses import StreamingResponse
import config
from src import storage
from src.services import chat as chat_service
from .errors import APIError, describe_error
from .routes import NOT_FOUND, get_course_or_404, make_pagination, make_sources, pick_model
from .schemas import (
    Chat, ChatCreate, ChatMessage, ChatMessageCreate, ChatMessageSent, ChatReply, ErrorResponse, Page,
)
from .security import current_user

router = APIRouter(
    prefix="/v1/chats", tags=["chat"], dependencies=[Depends(current_user)],
    responses={401: {"model": ErrorResponse, "description": "Not logged in, or the session expired"},
               422: {"model": ErrorResponse, "description": "Invalid request"}},
)

SEND_ERRORS = {**NOT_FOUND, 402: {"model": ErrorResponse, "description": "Not enough credits"},
               403: {"model": ErrorResponse, "description": "This model has a minimum age"},
               409: {"model": ErrorResponse, "description": "The chat is still answering"},
               429: {"model": ErrorResponse, "description": "Too many messages"},
               502: {"model": ErrorResponse, "description": "Search or AI provider failed"}}


def _get_chat_or_404(chat_id: str, user: dict) -> dict:
    chat = storage.get_chat(chat_id, user["id"])
    if chat is None:
        raise APIError(404, "CHAT_NOT_FOUND", f"Chat '{chat_id}' does not exist.")
    return chat


def _message(turn: dict) -> dict:
    sources = json.loads(turn["sources"] or "[]")
    return {
        "id": turn["id"], "client_message_id": turn["client_message_id"],
        "content": turn["content"], "created_at": turn["created_at"],
        "reply": ChatReply(kind=turn["kind"], content=turn["answer"], grounded=bool(sources),
                           sources=make_sources(sources), model=turn["model"], credits_used=turn["credits_used"]),
    }


def _sent(turn: dict, user: dict) -> ChatMessageSent:
    return ChatMessageSent(**_message(turn), balance=storage.get_balance(user["id"]))


@router.post("", response_model=Chat, status_code=status.HTTP_201_CREATED, responses=NOT_FOUND)
def create_chat(body: ChatCreate, user: dict = Depends(current_user)):
    """Start a chat. With a `courseId`, answers use that course's material when it is relevant."""
    if body.course_id:
        get_course_or_404(body.course_id, user)
    return storage.create_chat(user["id"], body.course_id, body.title)


@router.get("", response_model=Page[Chat])
def list_chats(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100, alias="pageSize"),
               user: dict = Depends(current_user)):
    """The student's chats, most recently used first."""
    rows, total = storage.list_chats(user["id"], offset=(page - 1) * page_size, limit=page_size)
    return Page[Chat](data=rows, pagination=make_pagination(page, page_size, total))


@router.get("/{chat_id}", response_model=Chat, responses=NOT_FOUND)
def get_chat(chat_id: str, user: dict = Depends(current_user)):
    return _get_chat_or_404(chat_id, user)


@router.delete("/{chat_id}", status_code=status.HTTP_204_NO_CONTENT,
               responses={**NOT_FOUND, 409: {"model": ErrorResponse}})
def delete_chat(chat_id: str, user: dict = Depends(current_user)):
    _get_chat_or_404(chat_id, user)
    if not storage.delete_chat(chat_id):
        raise APIError(409, "CHAT_BUSY", "This chat is still answering a message. Please wait for it to finish.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{chat_id}/messages", response_model=Page[ChatMessage], responses=NOT_FOUND)
def list_messages(chat_id: str, page: int = Query(1, ge=1),
                  page_size: int = Query(20, ge=1, le=100, alias="pageSize"), user: dict = Depends(current_user)):
    """Answered messages with their replies, **newest first**. Page 2 holds older ones."""
    _get_chat_or_404(chat_id, user)
    rows, total = storage.list_turns(chat_id, offset=(page - 1) * page_size, limit=page_size)
    return Page[ChatMessage](data=[_message(t) for t in rows], pagination=make_pagination(page, page_size, total))


@router.post("/{chat_id}/messages", response_model=ChatMessageSent, responses=SEND_ERRORS)
def send_message(chat_id: str, body: ChatMessageCreate, user: dict = Depends(current_user)):
    """
    Send a message and wait for the whole reply.

    `reply.kind` is `answer`, `redirect` (not an academic question), `off_course`
    (academic, but unrelated to this chat's course) or `support` (the student may
    need help); all except `answer` are free. Label answers with
    `grounded: false` as general knowledge, not from the student's material.
    """
    chat     = _get_chat_or_404(chat_id, user)
    model_id = pick_model(body.model, user)
    turn     = chat_service.start(user, chat, body.content, body.client_message_id)
    if turn["status"] != "done":
        turn = chat_service.answer(user, chat, turn, model_id)
    return _sent(turn, user)


@router.post("/{chat_id}/messages/stream", response_class=StreamingResponse,
             responses={**SEND_ERRORS, 200: {"content": {"text/event-stream": {}},
                                             "description": "Events: `delta`, then `done` or `error`"}})
def stream_message(chat_id: str, body: ChatMessageCreate, user: dict = Depends(current_user)):
    """
    Same as above, but the reply arrives piece by piece as Server-Sent Events:

    - `delta`: `{"text": "..."}`, add it to what is on screen
    - `done`: the same object the plain endpoint returns; replace the text with it
    - `error`: `{"error": {"code", "message", "details"}}`; discard the partial text

    Problems found before answering starts (404, 409, 422, 429) are normal HTTP errors.
    If the connection drops, the reply is still finished, charged and saved: send the
    same `clientMessageId` again, or reload the messages.
    """
    chat     = _get_chat_or_404(chat_id, user)
    model_id = pick_model(body.model, user)
    turn     = chat_service.start(user, chat, body.content, body.client_message_id)
    events: queue.Queue = queue.Queue()

    # A separate thread, so a student closing the page can't stop the work
    # halfway: we pay the provider either way, and the reply must be saved.
    def work():
        try:
            done = turn
            if turn["status"] != "done":
                done = chat_service.answer(user, chat, turn, model_id,
                                           on_text=lambda text: events.put(("delta", {"text": text})))
            events.put(("done", _sent(done, user).model_dump(mode="json", by_alias=True)))
        except Exception as e:
            _, error = describe_error(e)
            events.put(("error", error))

    threading.Thread(target=work, daemon=True).start()

    def body_parts():
        while True:
            try:
                name, data = events.get(timeout=15)
            except queue.Empty:
                yield ": still working\n\n"   # stops proxies closing a quiet connection
                continue
            yield f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
            if name != "delta":
                return

    return StreamingResponse(body_parts(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
