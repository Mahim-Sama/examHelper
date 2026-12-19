# src/generation/generator.py
from .llm import complete
from .prompts import QA_SYSTEM_PROMPT, PROBLEM_GENERATOR_PROMPT, TOPIC_RECAP_PROMPT


def _build_context(chunks: list[dict]) -> str:
    """Format retrieved chunks into a numbered block with source info."""
    parts = []
    for i, chunk in enumerate(chunks, 1):
        parts.append(
            f"[Source {i}: {chunk['source']}, page {chunk['page']}]\n{chunk['text']}"
        )
    return "\n\n---\n\n".join(parts)


# Token budgets are generous because Gemini 3+ and other "thinking" models
# spend part of max_tokens on internal reasoning before writing the answer.

def answer_question(query: str, chunks: list[dict]) -> str:
    context = _build_context(chunks)
    return complete(
        system       = QA_SYSTEM_PROMPT,
        user_content = f"Context from course material:\n\n{context}\n\nQuestion: {query}",
        max_tokens   = 4096,
    )


def generate_problems(chunks: list[dict], n: int = 3, topic: str | None = None) -> str:
    context = _build_context(chunks)
    about   = f" on the topic '{topic}'" if topic else ""
    return complete(
        system       = PROBLEM_GENERATOR_PROMPT.format(n=n),
        user_content = f"Course material:\n\n{context}\n\nGenerate {n} practice problems{about}.",
        max_tokens   = 8192,
    )


def recap_topic(topic: str, chunks: list[dict]) -> str:
    context = _build_context(chunks)
    return complete(
        system       = TOPIC_RECAP_PROMPT,
        user_content = f"Course material on '{topic}':\n\n{context}\n\nGive me an exam recap.",
        max_tokens   = 4096,
    )
