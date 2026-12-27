# src/services/academic.py
"""
The gatekeeper: keeps every AI feature for studying.

A small, cheap model sorts each message before the expensive one sees it:
  academic       -> answer it
  not_academic   -> politely redirect, free of charge
  off_course     -> academic, but unrelated to the course it was sent in; free
  needs_support  -> a caring reply that points to real help, free of charge

Inside a course it also gets the course name and a topic list, which
describe_topics() makes from each uploaded file. Searching the files isn't
enough: machine learning notes never mention "The Imitation Game", yet a
question about it is connected to the course.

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
from src.generation.prompts import GATEKEEPER_COURSE_RULE, GATEKEEPER_PROMPT, TOPICS_PROMPT

log = logging.getLogger(__name__)

ACADEMIC, NOT_ACADEMIC, NEEDS_SUPPORT, OFF_COURSE = "academic", "not_academic", "needs_support", "off_course"

REDIRECT_REPLY = (
    "I'm a study assistant, so I can only help with academic topics: explaining a concept, working "
    "through a problem, feedback on your writing, or planning your revision. What are you studying?"
)

OFF_COURSE_REPLY = (
    "That doesn't look connected to this course, so I can't help with it here. For another subject, start a "
    "general chat or open the course it belongs to. If it is connected, tell me how and I'll take another look."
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


# What the student gets instead of an answer: (reply kind, text). All free.
FREE_REPLIES = {
    NOT_ACADEMIC:  ("redirect", REDIRECT_REPLY),
    OFF_COURSE:    ("off_course", OFF_COURSE_REPLY),
    NEEDS_SUPPORT: ("support", SUPPORT_REPLY),
}


def course_block(course: dict) -> str:
    """course: {name, topics}, as the models see it."""
    return f"<course>\nName: {course['name']}\nTopics: {course['topics'] or '(unknown)'}\n</course>\n\n"


def classify(message: str, recent: list[dict], course: dict | None = None) -> str:
    """
    recent: earlier turns, oldest first, so 'explain that again' makes sense.
    course: {name, topics} when the message was sent inside a course.
    """
    if config.FAKE_SERVICES:
        return fakes.classify(message, in_course=course is not None)

    context = "\n".join(
        f"Student: {t['content'][:300]}\nTutor: {(t['answer'] or '')[:300]}" for t in recent
    ) or "(none)"
    try:
        reply = chat(
            [{"role": "system", "content": GATEKEEPER_PROMPT + (GATEKEEPER_COURSE_RULE if course else "")},
             {"role": "user", "content": f"{course_block(course) if course else ''}<earlier>\n{context}\n</earlier>\n\n<message>\n{message}\n</message>\n\nLabel:"}],
            config.GATEKEEPER_MODEL, max_tokens=300, attempts=1, timeout=15,
        ).text
    except LLMError as e:
        log.warning("Gatekeeper failed, letting the message through: %s", e)
        return ACADEMIC

    # "not_academic" contains "academic", so the longer labels are tried first.
    labels = "needs_support|not_academic|academic" + ("|off_course" if course else "")
    found = re.search(labels, reply.lower())
    if not found:
        log.warning("Gatekeeper gave no label: %r", reply[:100])
        return ACADEMIC
    return found.group()


def describe_topics(chunks: list) -> str | None:
    """
    A short topic list for one uploaded file, for the course filter. We pay for it.
    None if it fails: the upload still works, and the filter uses the course name.
    """
    if config.FAKE_SERVICES:
        return fakes.TOPICS
    # Pieces spread over the whole file, so a long book isn't judged by its preface.
    step   = max(1, len(chunks) // 40)
    sample = "\n---\n".join(c.text[:400] for c in chunks[::step][:40])
    try:
        reply = chat([{"role": "system", "content": TOPICS_PROMPT},
                      {"role": "user", "content": f"<file>\n{sample}\n</file>\n\nTopics:"}],
                     config.GATEKEEPER_MODEL, max_tokens=500, attempts=2, timeout=30).text
    except LLMError as e:
        log.warning("Could not list the topics of a file: %s", e)
        return None
    return " ".join(reply.split())[:1000] or None
