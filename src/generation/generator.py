# src/generation/generator.py
from dataclasses import dataclass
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


@dataclass
class Prompt:
    """Everything a model needs for one request."""
    system: str
    user: str
    max_tokens: int

    @property
    def messages(self) -> list[dict]:
        return [{"role": "system", "content": self.system}, {"role": "user", "content": self.user}]


# Building a prompt is separate from sending it: the API needs to see the
# prompt first to work out how many credits to hold.
#
# Token budgets are generous because Gemini 3+ and other "thinking" models
# spend part of max_tokens on internal reasoning before writing the answer.

def question_prompt(query: str, chunks: list[dict]) -> Prompt:
    return Prompt(
        system     = QA_SYSTEM_PROMPT,
        user       = f"Context from course material:\n\n{_build_context(chunks)}\n\nQuestion: {query}",
        max_tokens = 4096,
    )


def problems_prompt(chunks: list[dict], n: int = 3, topic: str | None = None) -> Prompt:
    about = f" on the topic '{topic}'" if topic else ""
    return Prompt(
        system     = PROBLEM_GENERATOR_PROMPT.format(n=n),
        user       = f"Course material:\n\n{_build_context(chunks)}\n\nGenerate {n} practice problems{about}.",
        max_tokens = 8192,
    )


def recap_prompt(topic: str, chunks: list[dict]) -> Prompt:
    return Prompt(
        system     = TOPIC_RECAP_PROMPT,
        user       = f"Course material on '{topic}':\n\n{_build_context(chunks)}\n\nGive me an exam recap.",
        max_tokens = 4096,
    )


# --- Command line (main.py): send straight to the provider in .env -------------

def _send(prompt: Prompt) -> str:
    return complete(system=prompt.system, user_content=prompt.user, max_tokens=prompt.max_tokens)


def answer_question(query: str, chunks: list[dict]) -> str:
    return _send(question_prompt(query, chunks))


def generate_problems(chunks: list[dict], n: int = 3, topic: str | None = None) -> str:
    return _send(problems_prompt(chunks, n, topic))


def recap_topic(topic: str, chunks: list[dict]) -> str:
    return _send(recap_prompt(topic, chunks))
