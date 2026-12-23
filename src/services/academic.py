# src/services/academic.py
"""
The gatekeeper: keeps the chatbot for studying.

A small, cheap model sorts each message before the expensive one sees it:
  academic       -> answer it
  not_academic   -> politely redirect, free of charge
  needs_support  -> a caring reply that points to real help, free of charge

It isn't perfect, so the tutor prompt (TUTOR_PROMPT) repeats the rule. If the
gatekeeper is down or gives an odd reply, we let the message through and rely
on that prompt: blocking a real student is worse than one off-topic answer.
Measure it with scripts/check_academic_filter.py.
"""
import logging
import re
import config
from src import fakes
from src.generation.llm import LLMError, chat
from src.generation.prompts import GATEKEEPER_PROMPT

log = logging.getLogger(__name__)

ACADEMIC, NOT_ACADEMIC, NEEDS_SUPPORT = "academic", "not_academic", "needs_support"

REDIRECT_REPLY = (
    "I'm a study assistant, so I can only help with academic topics: explaining a concept, working "
    "through a problem, feedback on your writing, or planning your revision. What are you studying?"
)

SUPPORT_REPLY = (
    "I'm really sorry you're going through this, and I'm glad you said something. You matter far more than "
    "any exam. I'm an AI study assistant, so I'm not the right support for this, but there are people who "
    "want to help right now.\n\n"
    "**If you are in immediate danger, call emergency services:** 000 (Australia), 999 (UK), 911 (USA), "
    "112 (EU).\n\n"
    "**To talk to someone, day or night:**\n\n"
    "- Australia: Lifeline, 13 11 14\n"
    "- UK and Ireland: Samaritans, 116 123\n"
    "- USA: call or text 988\n"
    "- Elsewhere: findahelpline.com lists free services by country\n\n"
    "If you can, please also tell someone you trust, such as a friend, a family member or your school's "
    "student support team."
)


def classify(message: str, recent: list[dict]) -> str:
    """recent: earlier turns, oldest first, so 'explain that again' makes sense."""
    if config.FAKE_SERVICES:
        return fakes.classify(message)

    context = "\n".join(
        f"Student: {t['content'][:300]}\nTutor: {(t['answer'] or '')[:300]}" for t in recent
    ) or "(none)"
    try:
        reply = chat(
            [{"role": "system", "content": GATEKEEPER_PROMPT},
             {"role": "user", "content": f"<earlier>\n{context}\n</earlier>\n\n<message>\n{message}\n</message>\n\nLabel:"}],
            config.GATEKEEPER_MODEL, max_tokens=300, attempts=1, timeout=15,
        ).text
    except LLMError as e:
        log.warning("Gatekeeper failed, letting the message through: %s", e)
        return ACADEMIC

    # "not_academic" contains "academic", so the longer labels are tried first.
    found = re.search(r"needs_support|not_academic|academic", reply.lower())
    if not found:
        log.warning("Gatekeeper gave no label: %r", reply[:100])
        return ACADEMIC
    return found.group()
