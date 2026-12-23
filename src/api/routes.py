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
from pathlib import Path
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, Response, UploadFile, status
import config
from src import storage
from src.ingestion.loader import SUPPORTED_EXTENSIONS
from src.ingestion.embedder import delete_namespace, delete_vectors_by_prefix
from src.retrieval.retriever import retrieve
from src.generation.generator import Prompt, problems_prompt, question_prompt, recap_prompt
from src.generation.llm import cost_of
from src.services import credits
from src.services.ingest import run_ingest_job
from .errors import APIError
from .schemas import (
    AskRequest, AskResponse, Course, CourseCreate, ErrorResponse, Job, Material,
    MaterialType, MaterialUploadResponse, Model, ModelList, Page, Pagination, PaidRequest, ProblemsRequest,
    ProblemsResponse, RecapRequest, RecapResponse, Source, User,
)
from .security import current_user

log = logging.getLogger(__name__)

# Every route below requires a logged-in user and
# documents the shared error format in /docs.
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


def _retrieve_for_course(course_id: str, query: str, user: dict) -> list[dict]:
    """Search one course's material. Fails clearly if nothing is ready yet."""
    get_course_or_404(course_id, user)
    if storage.count_materials(course_id, status="ready") == 0:
        raise APIError(409, "NO_MATERIALS",
                       "This course has no processed material yet. Upload a file and wait for it to finish.")
    try:
        return retrieve(query, namespace=course_id)
    except Exception:
        log.exception("Retrieval failed for course %s", course_id)
        raise APIError(502, "SEARCH_ERROR", "Searching your material failed. Please try again later.")


def pick_model(requested: str | None) -> str:
    model_id = requested or config.DEFAULT_MODEL
    if model_id not in config.MODELS:
        raise APIError(422, "UNKNOWN_MODEL", f"There is no model called '{model_id}'.",
                       {"supported": list(config.MODELS)})
    return model_id


def _check_can_pay(user: dict, body: PaidRequest) -> str:
    """Cheap checks before any paid search or model call. Returns the model ID to use."""
    model_id = pick_model(body.model)
    credits.require_some_credit(user["id"])
    return model_id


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

@router.get("/me", response_model=User, tags=["account"])
def get_me(user: dict = Depends(current_user)):
    """The logged-in user. Call it after login to check that the token works."""
    return user


# --- Models ----------------------------------------------------------------------

@router.get("/models", response_model=ModelList, tags=["models"])
def list_models():
    """The AI models a student can choose from, with a rough price for each."""
    return ModelList(data=[
        Model(id=model_id, name=model["name"], is_default=model_id == config.DEFAULT_MODEL,
              # About 1,500 tokens of notes and question in, 800 tokens of answer out.
              typical_credits=credits.to_credits(cost_of(model_id, 1500, 800)))
        for model_id, model in config.MODELS.items()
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
                409: {"model": ErrorResponse, "description": "No processed material yet"},
                502: {"model": ErrorResponse, "description": "Search or AI provider failed"}}


@router.post("/courses/{course_id}/ask", response_model=AskResponse, responses=STUDY_ERRORS, tags=["study"])
def ask(course_id: str, body: AskRequest, user: dict = Depends(current_user)):
    """Answer a question using only this course's material, with sources."""
    model_id = _check_can_pay(user, body)
    chunks = _retrieve_for_course(course_id, body.question, user)
    reply = _run(user, model_id, question_prompt(body.question, chunks))
    return AskResponse(answer=reply.text, sources=make_sources(chunks),
                       credits_used=reply.credits_used, balance=reply.balance)


@router.post("/courses/{course_id}/problems", response_model=ProblemsResponse, responses=STUDY_ERRORS, tags=["study"])
def problems(course_id: str, body: ProblemsRequest, user: dict = Depends(current_user)):
    """Generate practice problems with solutions on a topic."""
    model_id = _check_can_pay(user, body)
    chunks = _retrieve_for_course(course_id, body.topic, user)
    reply = _run(user, model_id, problems_prompt(chunks, n=body.count, topic=body.topic))
    return ProblemsResponse(markdown=reply.text, sources=make_sources(chunks),
                            credits_used=reply.credits_used, balance=reply.balance)


@router.post("/courses/{course_id}/recap", response_model=RecapResponse, responses=STUDY_ERRORS, tags=["study"])
def recap(course_id: str, body: RecapRequest, user: dict = Depends(current_user)):
    """Generate a dense exam-prep summary of a topic."""
    model_id = _check_can_pay(user, body)
    chunks = _retrieve_for_course(course_id, body.topic, user)
    reply = _run(user, model_id, recap_prompt(body.topic, chunks))
    return RecapResponse(markdown=reply.text, sources=make_sources(chunks),
                         credits_used=reply.credits_used, balance=reply.balance)
