# src/api/schemas.py
"""
Request and response shapes: the contract between backend and frontend.

Pydantic validates incoming JSON against these classes and FastAPI turns
them into the interactive docs at /docs, so the frontend developer can
see every field without reading Python.

Python code uses snake_case (exam_date); JSON uses camelCase (examDate),
which is the norm in JavaScript. The alias generator converts between them.

Rule for changes: ADD optional fields, never rename or remove existing ones,
or installed copies of the mobile app break.
"""
from datetime import date
from enum import Enum
from typing import Generic, TypeVar
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

T = TypeVar("T")


class APIModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


# --- Shared ----------------------------------------------------------------------

class ErrorDetail(APIModel):
    code: str = Field(examples=["COURSE_NOT_FOUND"], description="Machine-readable; branch on this in the frontend.")
    message: str = Field(description="Human-readable; may be shown to the user.")
    details: list | dict | None = None


class ErrorResponse(APIModel):
    error: ErrorDetail


class Pagination(APIModel):
    page: int
    page_size: int
    total_items: int
    total_pages: int


class Page(APIModel, Generic[T]):
    data: list[T]
    pagination: Pagination


class Health(APIModel):
    status: str = "ok"
    version: str
    llm_provider: str
    llm_model: str
    fake_services: bool = Field(description="True when replies are canned test data (no real AI or search).")


# --- Account ---------------------------------------------------------------------

class User(APIModel):
    id: str
    email: str | None
    balance: int = Field(description="Credits left. 1 credit = US$0.001.")
    created_at: str
    birth_date: date | None = Field(default=None, description="Null until given; nothing else works before that.")


class UserUpdate(APIModel):
    birth_date: date = Field(description="Can be given once. Must be at least 14 years ago.")


# --- Models ----------------------------------------------------------------------

class Model(APIModel):
    id: str = Field(examples=["claude"], description="Send this as `model` when asking.")
    name: str = Field(examples=["Claude Sonnet 5.6"], description="Show this to the student.")
    is_default: bool
    typical_credits: int = Field(description="Rough cost of one normal answer. A longer one costs more.")


class ModelList(APIModel):
    data: list[Model]


# --- Courses ---------------------------------------------------------------------

class CourseCreate(APIModel):
    name: str = Field(min_length=1, max_length=200, examples=["Probability & Statistics"])
    exam_date: date | None = Field(default=None, description="Used later for study planning.")


class Course(APIModel):
    id: str
    name: str
    exam_date: date | None
    created_at: str


# --- Materials and jobs ----------------------------------------------------------

class MaterialType(str, Enum):
    """What kind of material a file is. More types come in Phase 3 (slides, past_questions, ...)."""
    normal    = "normal"      # textbooks, notes, lecture material
    exam_hint = "exam_hint"   # past/demo questions, teacher's hints: weighted higher later


class MaterialStatus(str, Enum):
    processing = "processing"
    ready      = "ready"
    failed     = "failed"


class Material(APIModel):
    id: str
    course_id: str
    filename: str
    type: MaterialType
    status: MaterialStatus
    page_count: int | None = None
    chunk_count: int | None = None
    error: str | None = Field(default=None, description="Why processing failed; safe to show the user.")
    created_at: str


class JobStatus(str, Enum):
    queued    = "queued"
    running   = "running"
    succeeded = "succeeded"
    failed    = "failed"


class Job(APIModel):
    id: str
    kind: str
    status: JobStatus
    progress: float = Field(ge=0, le=1, description="0.0 to 1.0, for a progress bar.")
    material_id: str | None = None
    error: str | None = None
    created_at: str
    updated_at: str


class MaterialUploadResponse(APIModel):
    material: Material
    job_id: str = Field(description="Poll GET /v1/jobs/{jobId} until status is succeeded or failed.")


# --- Studying --------------------------------------------------------------------

class Source(APIModel):
    """Where part of an answer came from, so the student can check the original."""
    file: str
    page: int | str
    material_id: str | None = None


class PaidRequest(APIModel):
    model: str | None = Field(default=None, examples=["claude"],
                              description="A model ID from GET /v1/models. Leave out for the default.")


class ReplyKind(str, Enum):
    answer     = "answer"
    redirect   = "redirect"     # not an academic question; free
    off_course = "off_course"   # academic, but unrelated to this course; free
    support    = "support"      # the student may need help; free


class PaidResponse(APIModel):
    kind: ReplyKind = Field(default=ReplyKind.answer,
                            description="Anything but `answer` is a free message to show instead of a result.")
    credits_used: int
    balance: int = Field(description="Credits left after this request.")


class AskRequest(PaidRequest):
    question: str = Field(min_length=1, max_length=2000, examples=["What is the difference between a PDF and a PMF?"])


class AskResponse(PaidResponse):
    answer: str = Field(description="Markdown; may contain LaTeX math ($...$, $$...$$).")
    sources: list[Source]


class ProblemsRequest(PaidRequest):
    topic: str = Field(min_length=1, max_length=300, examples=["Probability density functions"])
    count: int = Field(default=3, ge=1, le=10)


class ProblemsResponse(PaidResponse):
    markdown: str = Field(description="Problems with solutions as Markdown + LaTeX math.")
    sources: list[Source]


class RecapRequest(PaidRequest):
    topic: str = Field(min_length=1, max_length=300, examples=["Probability mass function"])


class RecapResponse(PaidResponse):
    markdown: str = Field(description="Exam recap as Markdown + LaTeX math.")
    sources: list[Source]


# --- Chat ------------------------------------------------------------------------

class ChatCreate(APIModel):
    course_id: str | None = Field(default=None, description="Optional: use this course's material.")
    title: str | None = Field(default=None, max_length=200, description="Leave out to use the first message.")


class Chat(APIModel):
    id: str
    course_id: str | None
    title: str | None
    created_at: str
    updated_at: str


class ChatMessageCreate(APIModel):
    content: str = Field(min_length=1, max_length=4000, examples=["Explain the difference between a PDF and a PMF"])
    model: str | None = Field(default=None, examples=["claude"],
                              description="A model ID from GET /v1/models. Leave out for the default.")
    client_message_id: str = Field(
        min_length=1, max_length=100, examples=["3f1c9a52-6f0e-4a53-9f43-0c2f1f1f7d11"],
        description="A new random ID (UUID) per message. Send the SAME one when retrying, so it isn't charged twice.")

    @field_validator("content")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value.strip()


class ChatReply(APIModel):
    kind: ReplyKind
    content: str = Field(description="Markdown; may contain LaTeX math.")
    grounded: bool = Field(description="True if the student's material was used. If false, label it as general knowledge.")
    sources: list[Source]
    model: str | None
    credits_used: int


class ChatMessage(APIModel):
    """The student's message together with its reply."""
    id: str
    client_message_id: str
    content: str
    reply: ChatReply
    created_at: str


class ChatMessageSent(ChatMessage):
    balance: int = Field(description="Credits left.")


# --- Payments --------------------------------------------------------------------

class Currency(str, Enum):
    aud = "aud"
    gbp = "gbp"
    usd = "usd"
    eur = "eur"


class CreditPack(APIModel):
    id: str = Field(examples=["starter"])
    name: str
    credits: int
    prices: dict[Currency, int] = Field(description="Smallest unit: 500 means 5.00.")


class CreditPackList(APIModel):
    data: list[CreditPack]


class PurchaseCreate(APIModel):
    pack_id: str = Field(examples=["starter"])
    currency: Currency


class PurchaseStatus(str, Enum):
    pending            = "pending"
    paid               = "paid"
    expired            = "expired"
    failed             = "failed"
    partially_refunded = "partially_refunded"
    refunded           = "refunded"
    disputed           = "disputed"


class Purchase(APIModel):
    id: str
    pack_id: str
    credits: int
    currency: Currency
    amount: int = Field(description="Smallest unit, before any tax added at checkout.")
    status: PurchaseStatus
    created_at: str
    paid_at: str | None


class PurchaseCreated(APIModel):
    purchase: Purchase
    checkout_url: str = Field(description="Send the student here to pay.")
