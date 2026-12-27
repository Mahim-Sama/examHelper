# src/services/credits.py
"""
Charging students for AI replies.

Every paid call goes through run_paid():
  1. HOLD    take the most this request could cost out of the balance
  2. CALL    ask the model
  3. SETTLE  give the hold back, charge what it really cost, save the chat reply
If the call or the saving fails, the whole hold is given back.

Holding first means a student can't start ten requests at once with credit for
only one. Money is worked out with Decimal because ordinary floats have
rounding errors (0.1 + 0.2 is not exactly 0.3).
"""
import logging
from dataclasses import dataclass
from typing import Callable
from decimal import ROUND_CEILING, Decimal
import config
from src import storage
from src.generation.llm import chat, cost_of, estimate_tokens

log = logging.getLogger(__name__)

USD_PER_CREDIT = Decimal("0.001")   # retail value of one credit


class InsufficientCredits(Exception):
    def __init__(self, balance: int, required: int):
        super().__init__(f"balance {balance}, required {required}")
        self.balance  = balance
        self.required = required


@dataclass
class PaidReply:
    text: str
    credits_used: int
    balance: int


def to_credits(cost_usd: Decimal) -> int:
    """Our cost in US dollars -> credits charged, always rounded up."""
    return int((cost_usd * config.CREDIT_MARKUP / USD_PER_CREDIT).to_integral_value(ROUND_CEILING))


def require_some_credit(user_id: str) -> None:
    """Stop early, before a search that costs us money, if the balance is empty."""
    balance = storage.get_balance(user_id)
    if balance <= 0:
        raise InsufficientCredits(balance, 1)


def run_paid(user_id: str, model_id: str, messages: list[dict], max_tokens: int,
             on_text: Callable[[str], None] | None = None, turn: dict | None = None) -> PaidReply:
    """
    Call a model and charge the student for it.
    turn: for the chatbot, {turn_id, kind, model, sources} of the message being
    answered. The reply is then saved together with the charge: both or neither.
    """
    most = to_credits(cost_of(model_id, estimate_tokens(messages), max_tokens))
    ref  = storage.new_id("req")
    if not storage.hold_credits(user_id, ref, most, model_id):
        raise InsufficientCredits(storage.get_balance(user_id), most)

    try:
        result = chat(messages, model_id, max_tokens, on_text)
        used = to_credits(result.cost)
        if used > most:
            # Never take more than was held; we absorb the difference.
            log.warning("Request %s (%s) cost %s credits but only %s were held", ref, model_id, used, most)
            used = most
        if turn:
            turn = {**turn, "answer": result.text, "credits_used": used}
        balance = storage.settle_hold(ref, used, result.input_tokens, result.output_tokens, turn)
    except BaseException:
        storage.release_hold(ref)
        raise
    return PaidReply(text=result.text, credits_used=used, balance=balance)
