# src/services/accounts.py
"""
What a student may use, depending on their age.

Some AI companies don't allow under-18s, so a model in config.MODELS can have
a "min_age". Students must give a birth date before using the app (see
src/api/security.py). The birth date is what the student typed, not proof of age.
"""
from datetime import date, datetime, timezone
import config


def age_on(birth_date: date, today: date) -> int:
    had_birthday = (today.month, today.day) >= (birth_date.month, birth_date.day)
    return today.year - birth_date.year - (0 if had_birthday else 1)


def age_of(user: dict) -> int | None:
    """None if there is no birth date yet; may_use() then counts the student as too young."""
    if not user["birth_date"]:
        return None
    return age_on(date.fromisoformat(user["birth_date"]), datetime.now(timezone.utc).date())


def may_use(user: dict, model_id: str) -> bool:
    min_age = config.MODELS[model_id].get("min_age")
    if min_age is None:
        return True
    age = age_of(user)
    return age is not None and age >= min_age
