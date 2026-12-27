# src/api/routes.py
"""
All /v1 endpoints except the chatbot (chat_routes.py).

Route functions are plain `def`, not `async def`, on purpose: they call
blocking libraries (Cohere, Pinecone, the LLM over httpx). FastAPI runs
plain `def` routes in a thread pool, so one slow LLM call doesn't freeze
the whole server.
"""
import logging
import math
import shutil
from datetime import datetime, timezone
from pathlib import Path
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, Response, UploadFile, status
import config
from src import storage
from src.ingestion.loader import SUPPORTED_EXTENSIONS
from src.ingestion.embedder import delete_namespace, delete_vectors_by_prefix
from src.retrieval.retriever import retrieve
from src.generation.generator import Prompt, problems_prompt, question_prompt, recap_prompt
from src.generation.llm import cost_of
from src.services import accounts, credits
from src.services.academic import ACADEMIC, FREE_REPLIES, classify
from src.services.ingest import run_ingest_job
from .errors import APIError
from .schemas import (
    AskRequest, AskResponse, Course, CourseCreate, ErrorResponse, Job, Material,
    MaterialType, MaterialUploadResponse, Model, ModelList, Page, Pagination, PaidRequest, ProblemsRequest,
    ProblemsResponse, RecapRequest, RecapResponse, Source, User, UserUpdate,
)
from .security import current_user, logged_in_user

log = logging.getLogger(__name__)

# /v1/me needs only a login: a new student has no birth date yet and saves it here.
account_router = APIRouter(
    prefix="/v1", tags=["account"], dependencies=[Depends(logged_in_user)],
    responses={401: {"model": ErrorResponse, "description": "Not logged in, or the session expired"},
               422: {"model": ErrorResponse, "description": "Invalid request"}},
)

# Every other route requires a logged-in user with a birth date (403
# BIRTH_DATE_REQUIRED) and documents the shared error format in /docs.
router = APIRouter(
    prefix="/v1",
    dependencies=[Depends(current_user)],
    responses={
        401: {"model": ErrorResponse, "description": "Not logged in, or the session expired"},
        422: {"model": ErrorResponse, "description": "Invalid request"},
    },
)

NOT_FOUND = {404: {"model": ErrorResponse, "description": "Not found"}}


# --- Helpers ---------------------------------------------------------------------

def make_pagination(page: int, page_size: int, total: int) -> Pagination:
    return Pagination(page=page, page_size=page_size, total_items=total,
                      total_pages=math.ceil(total / page_size) if total else 0)


def get_course_or_404(course_id: str, user: dict) -> dict:
    """Someone else's course gives the same 404 as a missing one, so IDs can't be probed."""
    course = storage.get_course(course_id, user["id"])
    if course is None:
        raise APIError(404, "COURSE_NOT_FOUND", f"Course '{course_id}' does not exist.")
    return course


def _get_material_or_404(course_id: str, material_id: str, user: dict) -> dict:
    get_course_or_404(course_id, user)
    material = storage.get_material(material_id)
    if material is None or material["course_id"] != course_id:
        raise APIError(404, "MATERIAL_NOT_FOUND", f"Material '{material_id}' does not exist in this course.")
    return material


def _course_upload_dir(course_id: str) -> Path:
    return Path(config.UPLOAD_DIR) / course_id


def _ready_course(course_id: str, user: dict) -> dict:
    """The course with its topics. Fails clearly if no file is ready yet."""
    course = get_course_or_404(course_id, user)
    if storage.count_materials(course_id, status="ready") == 0:
        raise APIError(409, "NO_MATERIALS",
                       "This course has no processed material yet. Upload a file and wait for it to finish.")
    return {**course, "topics": storage.course_topics(course_id)}


def _retrieve_for_course(course_id: str, query: str) -> list[dict]:
    try:
        return retrieve(query, namespace=course_id)
    except Exception:
        log.exception("Retrieval failed for course %s", course_id)
        raise APIError(502, "SEARCH_ERROR", "Searching your material failed. Please try again later.")


def pick_model(requested: str | None, user: dict) -> str:
    model_id = requested or config.DEFAULT_MODEL
    if model_id not in config.MODELS:
        raise APIError(422, "UNKNOWN_MODEL", f"There is no model called '{model_id}'.",
                       {"supported": [m for m in config.MODELS if accounts.may_use(user, m)]})
    if not accounts.may_use(user, model_id):
        min_age = config.MODELS[model_id]["min_age"]
        raise APIError(403, "MODEL_AGE_RESTRICTED", f"This model is only for students aged {min_age} or over.",
                       {"minAge": min_age, "birthDateNeeded": user["birth_date"] is None})
    return model_id


def _check_request(course_id: str, user: dict, body: PaidRequest, text: str) -> tuple[str, dict | None]:
    """
    Everything that comes before a paid search or model call. Returns the model ID,
    and the free reply to send instead if the request doesn't belong in this course.
    """
    model_id = pick_model(body.model, user)
    course   = _ready_course(course_id, user)
    # The filter costs us money even when the student pays nothing.
    if not storage.record_usage(user["id"], "study", [(config.CHAT_PER_MINUTE, 60), (config.CHAT_PER_DAY, 86400)]):
        raise APIError(429, "RATE_LIMITED", "You're sending requests too quickly. Please wait a little and try again.")
    label = classify(text, [], course)
    if label != ACADEMIC:
        kind, reply = FREE_REPLIES[label]
        return model_id, {"text": reply, "kind": kind, "sources": [], "credits_used": 0,
                          "balance": storage.get_balance(user["id"])}
    credits.require_some_credit(user["id"])
    return model_id, None


def _run(user: dict, model_id: str, prompt: Prompt) -> credits.PaidReply:
    return credits.run_paid(user["id"], model_id, prompt.messages, prompt.max_tokens)


def make_sources(chunks: list[dict]) -> list[Source]:
    """One entry per (file, page), in relevance order."""
    seen, sources = set(), []
    for chunk in chunks:
        key = (chunk["source"], chunk["page"])
        if key not in seen:
            seen.add(key)
            sources.append(Source(file=chunk["source"], page=chunk["page"], material_id=chunk.get("material_id")))
    return sources


# --- Account ---------------------------------------------------------------------

@account_router.get("/me", response_model=User)
def get_me(user: dict = Depends(logged_in_user)):
    """
    The logged-in user. Call it first after login. If `birthDate` is null, ask for
    it and send it with `PATCH /v1/me`: until then every other request gives
    `403 BIRTH_DATE_REQUIRED`.
    """
    return user


@account_router.patch("/me", response_model=User,
                      responses={403: {"model": ErrorResponse, "description": "Too young to use the app"},
                                 409: {"model": ErrorResponse, "description": "Already given"}})
def update_me(body: UserUpdate, user: dict = Depends(logged_in_user)):
    """
    Save the student's birth date, which opens the rest of the API. It can be
    given **once**, so that nobody changes it to unlock a model.
    """
    age = accounts.age_on(body.birth_date, datetime.now(timezone.utc).date())
    if not 0 <= age <= 120:
        raise APIError(422, "INVALID_BIRTH_DATE", "Please enter a real birth date.")
    if age < config.MIN_STUDENT_AGE:
        raise APIError(403, "TOO_YOUNG", f"ExamHelper is for students aged {config.MIN_STUDENT_AGE} or over.")
    if not storage.set_birth_date(user["id"], body.birth_date.isoformat()):
        raise APIError(409, "BIRTH_DATE_ALREADY_SET", "Your birth date is already saved. Contact support to correct it.")
    return {**user, "birth_date": body.birth_date}


# --- Models ----------------------------------------------------------------------

@router.get("/models", response_model=ModelList, tags=["models"])
def list_models(user: dict = Depends(current_user)):
    """
    The AI models this student can choose from, with a rough price for each.
    Models with a minimum age are left out until the student's birth date allows them.
    """
    return ModelList(data=[
        Model(id=model_id, name=model["name"], is_default=model_id == config.DEFAULT_MODEL,
              # About 1,500 tokens of notes and question in, 800 tokens of answer out.
              typical_credits=credits.to_credits(cost_of(model_id, 1500, 800)))
        for model_id, model in config.MODELS.items() if accounts.may_use(user, model_id)
    ])


# --- Courses ---------------------------------------------------------------------

@router.post("/courses", response_model=Course, status_code=status.HTTP_201_CREATED, tags=["courses"])
def create_course(body: CourseCreate, user: dict = Depends(current_user)):
    """Create a course (one subject/exam). Materials and questions belong to a course."""
    exam_date = body.exam_date.isoformat() if body.exam_date else None
    return storage.create_course(user["id"], body.name.strip(), exam_date)


@router.get("/courses", response_model=Page[Course], tags=["courses"])
def list_courses(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100, alias="pageSize"),
                 user: dict = Depends(current_user)):
    rows, total = storage.list_courses(user["id"], offset=(page - 1) * page_size, limit=page_size)
    return Page[Course](data=rows, pagination=make_pagination(page, page_size, total))


@router.get("/courses/{course_id}", response_model=Course, responses=NOT_FOUND, tags=["courses"])
def get_course(course_id: str, user: dict = Depends(current_user)):
    return get_course_or_404(course_id, user)


@router.delete("/courses/{course_id}", status_code=status.HTTP_204_NO_CONTENT,
               responses={**NOT_FOUND, 409: {"model": ErrorResponse}}, tags=["courses"])
def delete_course(course_id: str, user: dict = Depends(current_user)):
    """Delete a course with all its materials, uploaded files and search data."""
    get_course_or_404(course_id, user)
    if storage.count_materials(course_id, status="processing") > 0:
        raise APIError(409, "COURSE_BUSY", "A file in this course is still processing. Try again when it finishes.")
    delete_namespace(course_id)
    shutil.rmtree(_course_upload_dir(course_id), ignore_errors=True)
    storage.delete_course(course_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Materials -------------------------------------------------------------------

@router.post("/courses/{course_id}/materials", response_model=MaterialUploadResponse,
             status_code=status.HTTP_202_ACCEPTED,
             responses={**NOT_FOUND, 413: {"model": ErrorResponse}, 415: {"model": ErrorResponse},
                        429: {"model": ErrorResponse}},
             tags=["materials"])
def upload_material(
    course_id: str,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(description="PDF, TXT, MD, PNG, JPG or JPEG"),
    material_type: MaterialType = Form(MaterialType.normal, alias="type"),
    user: dict = Depends(current_user),
):
    """
    Upload one file. Returns immediately with **202 Accepted**; processing runs
    in the background. Poll `GET /v1/jobs/{jobId}` for progress.
    """
    get_course_or_404(course_id, user)

    filename = Path(file.filename or "upload").name[:255]   # drop any folder path the client sent
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise APIError(415, "UNSUPPORTED_FILE_TYPE",
                       f"'{ext or 'no extension'}' files are not supported.",
                       {"supported": sorted(SUPPORTED_EXTENSIONS)})

    # Save under a generated name: two students' "notes.pdf" never collide,
    # and a crafted filename can't write outside the upload folder.
    material_id = storage.new_id("mat")
    dest_dir = _course_upload_dir(course_id)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{material_id}{ext}"

    max_bytes = int(config.MAX_UPLOAD_MB * 1024 * 1024)
    written = 0
    with dest.open("wb") as out:
        while chunk := file.file.read(1024 * 1024):
            written += len(chunk)
            if written > max_bytes:
                break
            out.write(chunk)
    if written > max_bytes:
        dest.unlink(missing_ok=True)
        raise APIError(413, "FILE_TOO_LARGE", f"Files can be at most {config.MAX_UPLOAD_MB:g} MB.")
    if written == 0:
        dest.unlink(missing_ok=True)
        raise APIError(422, "EMPTY_FILE", "The uploaded file is empty.")

    if not storage.record_usage(user["id"], "upload", [(config.MAX_UPLOADS_PER_DAY, 86400)]):
        dest.unlink(missing_ok=True)
        raise APIError(429, "UPLOAD_LIMIT_REACHED",
                       f"You can upload {config.MAX_UPLOADS_PER_DAY} files per day. Please try again later.")

    material = storage.create_material(material_id, course_id, filename, material_type.value)
    job = storage.create_job("ingest", material_id=material_id)
    background_tasks.add_task(run_ingest_job, job["id"], material_id, course_id, dest, filename, material_type.value)

    return MaterialUploadResponse(material=Material(**material), job_id=job["id"])


@router.get("/courses/{course_id}/materials", response_model=Page[Material], responses=NOT_FOUND, tags=["materials"])
def list_materials(course_id: str, page: int = Query(1, ge=1),
                   page_size: int = Query(20, ge=1, le=100, alias="pageSize"),
                   user: dict = Depends(current_user)):
    get_course_or_404(course_id, user)
    rows, total = storage.list_materials(course_id, offset=(page - 1) * page_size, limit=page_size)
    return Page[Material](data=rows, pagination=make_pagination(page, page_size, total))


@router.get("/courses/{course_id}/materials/{material_id}", response_model=Material,
            responses=NOT_FOUND, tags=["materials"])
def get_material(course_id: str, material_id: str, user: dict = Depends(current_user)):
    return _get_material_or_404(course_id, material_id, user)


@router.delete("/courses/{course_id}/materials/{material_id}", status_code=status.HTTP_204_NO_CONTENT,
               responses={**NOT_FOUND, 409: {"model": ErrorResponse}}, tags=["materials"])
def delete_material(course_id: str, material_id: str, user: dict = Depends(current_user)):
    """Delete one file and its search data."""
    material = _get_material_or_404(course_id, material_id, user)
    if material["status"] == "processing":
        raise APIError(409, "MATERIAL_PROCESSING", "This file is still processing. Try again when it finishes.")
    delete_vectors_by_prefix(f"{material_id}_", namespace=course_id)
    for path in _course_upload_dir(course_id).glob(f"{material_id}.*"):
        path.unlink(missing_ok=True)
    storage.delete_material(material_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Jobs ------------------------------------------------------------------------

@router.get("/jobs/{job_id}", response_model=Job, responses=NOT_FOUND, tags=["jobs"])
def get_job(job_id: str, user: dict = Depends(current_user)):
    """Progress of a background job. Poll every 1-2 seconds until `succeeded` or `failed`."""
    job = storage.get_job(job_id, user["id"])
    if job is None:
        raise APIError(404, "JOB_NOT_FOUND", f"Job '{job_id}' does not exist.")
    return job


# --- Studying --------------------------------------------------------------------

STUDY_ERRORS = {**NOT_FOUND, 402: {"model": ErrorResponse, "description": "Not enough credits"},
                403: {"model": ErrorResponse, "description": "This model has a minimum age"},
                429: {"model": ErrorResponse, "description": "Too many requests"},
                409: {"model": ErrorResponse, "description": "No processed material yet"},
                502: {"model": ErrorResponse, "description": "Search or AI provider failed"}}


@router.post("/courses/{course_id}/ask", response_model=AskResponse, responses=STUDY_ERRORS, tags=["study"])
def ask(course_id: str, body: AskRequest, user: dict = Depends(current_user)):
    """
    Answer a question using only this course's material, with sources.
    If `kind` isn't `answer`, the question didn't fit the course and was free.
    """
    model_id, declined = _check_request(course_id, user, body, body.question)
    if declined:
        return AskResponse(answer=declined.pop("text"), **declined)
    chunks = _retrieve_for_course(course_id, body.question)
    reply = _run(user, model_id, question_prompt(body.question, chunks))
    return AskResponse(answer=reply.text, sources=make_sources(chunks),
                       credits_used=reply.credits_used, balance=reply.balance)


@router.post("/courses/{course_id}/problems", response_model=ProblemsResponse, responses=STUDY_ERRORS, tags=["study"])
def problems(course_id: str, body: ProblemsRequest, user: dict = Depends(current_user)):
    """Generate practice problems with solutions on a topic. `kind` works as in `ask`."""
    model_id, declined = _check_request(course_id, user, body, f"Practice problems on: {body.topic}")
    if declined:
        return ProblemsResponse(markdown=declined.pop("text"), **declined)
    chunks = _retrieve_for_course(course_id, body.topic)
    reply = _run(user, model_id, problems_prompt(chunks, n=body.count, topic=body.topic))
    return ProblemsResponse(markdown=reply.text, sources=make_sources(chunks),
                            credits_used=reply.credits_used, balance=reply.balance)


@router.post("/courses/{course_id}/recap", response_model=RecapResponse, responses=STUDY_ERRORS, tags=["study"])
def recap(course_id: str, body: RecapRequest, user: dict = Depends(current_user)):
    """Generate a dense exam-prep summary of a topic. `kind` works as in `ask`."""
    model_id, declined = _check_request(course_id, user, body, f"Exam recap of: {body.topic}")
    if declined:
        return RecapResponse(markdown=declined.pop("text"), **declined)
    chunks = _retrieve_for_course(course_id, body.topic)
    reply = _run(user, model_id, recap_prompt(body.topic, chunks))
    return RecapResponse(markdown=reply.text, sources=make_sources(chunks),
                         credits_used=reply.credits_used, balance=reply.balance)
