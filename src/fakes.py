# src/fakes.py
"""
Stand-ins for the paid services, used when FAKE_SERVICES=true in .env.

They let the whole API run with no keys, no cost and no internet, so the
frontend can be built before any key is bought. Replies are canned: they have
the right shape (Markdown, LaTeX, sources) but no real knowledge.
"""
import time
from typing import Callable

# Small pauses so the frontend can see its loading states and progress bars.
LLM_DELAY   = 1.0   # seconds per reply
EMBED_DELAY = 0.5   # seconds per progress step
EMBED_STEPS = 4


def complete(user_content: str) -> str:
    """A canned reply that quotes the end of the prompt (the student's request)."""
    time.sleep(LLM_DELAY)
    request = user_content.strip().splitlines()[-1][:300] if user_content.strip() else ""
    return (
        "**Test reply (FAKE_SERVICES is on, no AI model was called).**\n\n"
        f"> {request}\n\n"
        "Sample formatting for the frontend:\n\n"
        "1. Inline math: $P(X = x)$\n"
        "2. Block math:\n\n"
        "$$\\int_{-\\infty}^{\\infty} f(x)\\,dx = 1$$\n"
    )


def complete_in_pieces(user_content: str, on_text: Callable[[str], None]) -> str:
    """The same reply, handed over a few words at a time like a streaming model."""
    text   = complete(user_content)
    pieces = [text[i:i + 20] for i in range(0, len(text), 20)]
    for piece in pieces:
        time.sleep(LLM_DELAY / len(pieces))
        on_text(piece)
    return text


TOPICS = "probability, statistics, random variables"


def classify(message: str, in_course: bool = False) -> str:
    """Simple keywords, so the frontend can see every kind of chatbot reply."""
    text = message.lower()
    if "hopeless" in text:
        return "needs_support"
    if "french revolution" in text and in_course:
        return "off_course"
    if any(word in text for word in ("movie", "football", "recipe", "shopping")):
        return "not_academic"
    return "academic"


def embed_and_store(on_progress: Callable[[float], None] | None = None) -> None:
    """Store nothing, but report progress like a real upload."""
    for step in range(1, EMBED_STEPS + 1):
        time.sleep(EMBED_DELAY)
        if on_progress is not None:
            on_progress(step / EMBED_STEPS)


def retrieve(top_k: int, filter_priority: str | None = None) -> list[dict]:
    """Canned search results in the same shape as the real retriever's."""
    chunks = [
        {"text": "A probability mass function gives P(X = x) for a discrete random variable.",
         "score": 0.92, "rerank_score": 0.97, "source": "sample-notes.pdf", "page": 3,
         "priority": "normal", "material_id": None},
        {"text": "A probability density function describes a continuous random variable.",
         "score": 0.87, "rerank_score": 0.91, "source": "sample-past-paper.pdf", "page": 1,
         "priority": "exam_hint", "material_id": None},
    ]
    if filter_priority:
        chunks = [c for c in chunks if c["priority"] == filter_priority]
    return chunks[:top_k]
