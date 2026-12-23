# src/services/payments.py
"""
Selling credit packs.

  1. The app asks for a purchase and gets a checkoutUrl.
  2. The student pays on Stripe's page. We never see card details.
  3. Stripe calls our webhook, and only then are credits added.

Step 3 is the only proof of payment. The student landing on a "success" page
proves nothing: anyone can type that address.

Stripe may send the same event more than once, so storage.py records event IDs
and ignores repeats.

With FAKE_SERVICES on, checkoutUrl is a small test page on this server.
"""
import json
import logging
from functools import lru_cache
import stripe
import config
from src import storage
from src.api.errors import APIError

log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _client(key: str) -> stripe.StripeClient:
    return stripe.StripeClient(key, max_network_retries=2)


def _return_url(result: str, purchase_id: str) -> str:
    return f"{config.FRONTEND_URL}/credits/{result}?purchaseId={purchase_id}"


def create_purchase(user: dict, pack_id: str, currency: str, base_url: str) -> tuple[dict, str]:
    """Record a pending purchase and open a checkout for it. Returns (purchase, checkout URL)."""
    pack = config.CREDIT_PACKS.get(pack_id)
    if pack is None:
        raise APIError(422, "UNKNOWN_PACK", f"There is no credit pack called '{pack_id}'.",
                       {"supported": list(config.CREDIT_PACKS)})
    if not config.FAKE_SERVICES and not config.STRIPE_SECRET_KEY:
        log.error("STRIPE_SECRET_KEY is not set, so nothing can be sold.")
        raise APIError(503, "PAYMENTS_UNAVAILABLE", "Payments are not available right now. Please try again later.")
    if not storage.record_usage(user["id"], "purchase", [(20, 3600)]):
        raise APIError(429, "RATE_LIMITED", "Too many purchase attempts. Please try again later.")

    # Price and credits come from our own list, never from the app.
    purchase = storage.create_purchase(user["id"], pack_id, pack["credits"], currency, pack["prices"][currency],
                                       provider="fake" if config.FAKE_SERVICES else "stripe")
    if config.FAKE_SERVICES:
        storage.set_checkout_ref(purchase["id"], purchase["id"])
        return purchase, f"{base_url.rstrip('/')}/test-checkout/{purchase['id']}"

    try:
        session = _open_stripe_checkout(user, purchase, pack)
    except stripe.StripeError:
        log.exception("Stripe checkout failed for %s", purchase["id"])
        storage.close_purchase(f"local:{purchase['id']}", purchase["id"], "failed")
        raise APIError(502, "PAYMENT_ERROR", "The payment page could not be opened. You have not been charged.")
    storage.set_checkout_ref(purchase["id"], session.id)
    return purchase, session.url


def _open_stripe_checkout(user: dict, purchase: dict, pack: dict):
    about = {"purchase_id": purchase["id"]}   # comes back in the webhook
    params = {
        "mode": "payment",
        "line_items": [{"quantity": 1, "price_data": {
            "currency": purchase["currency"], "unit_amount": purchase["amount"],
            "product_data": {"name": f"ExamHelper {pack['name']}: {pack['credits']:,} credits"},
        }}],
        "success_url": _return_url("success", purchase["id"]),
        "cancel_url": _return_url("cancelled", purchase["id"]),
        "client_reference_id": user["id"],
        "metadata": about,
        "payment_intent_data": {"metadata": about},
        "adaptive_pricing": {"enabled": False},   # we set a price per currency ourselves
        "automatic_tax": {"enabled": config.STRIPE_TAX},
    }
    if user["email"]:
        params["customer_email"] = user["email"]
    return _client(config.STRIPE_SECRET_KEY).v1.checkout.sessions.create(
        params=params, options={"idempotency_key": purchase["id"]})


def handle_stripe_event(payload: bytes, signature: str | None) -> None:
    """Check that Stripe really sent this, then act on it."""
    if not config.STRIPE_WEBHOOK_SECRET:
        log.error("STRIPE_WEBHOOK_SECRET is not set, so Stripe's messages cannot be checked.")
        raise APIError(503, "PAYMENTS_UNAVAILABLE", "Webhooks are not configured.")
    try:
        stripe.Webhook.construct_event(payload, signature, config.STRIPE_WEBHOOK_SECRET)
    except (ValueError, stripe.SignatureVerificationError):
        raise APIError(400, "INVALID_SIGNATURE", "This request was not signed by Stripe.")

    event = json.loads(payload)
    kind, event_id, item = event["type"], event["id"], event["data"]["object"]

    if kind.startswith("checkout.session."):
        _handle_checkout(kind, event_id, item)
    elif kind == "charge.refunded":
        known = storage.apply_refund(event_id, item["payment_intent"], item["amount"], item["amount_refunded"])
        if not known and (item.get("metadata") or {}).get("purchase_id"):
            # Our purchase, but its payment event hasn't arrived yet. An error
            # makes Stripe send this one again later.
            raise APIError(503, "RETRY_LATER", "The payment for this refund has not been processed yet.")
    elif kind == "charge.dispute.funds_withdrawn":
        storage.set_disputed(event_id, item["payment_intent"], True)
    elif kind == "charge.dispute.funds_reinstated":
        storage.set_disputed(event_id, item["payment_intent"], False)
    # Anything else: accepted and ignored.


def _handle_checkout(kind: str, event_id: str, session: dict) -> None:
    purchase_id = (session.get("metadata") or {}).get("purchase_id")
    if not purchase_id:
        return   # something else sold on the same Stripe account
    if kind in ("checkout.session.completed", "checkout.session.async_payment_succeeded"):
        # Some payment methods "complete" first and are paid days later.
        if session["payment_status"] == "paid":
            storage.complete_purchase(event_id, purchase_id, session["id"], session["payment_intent"],
                                      session["currency"], session["amount_subtotal"])
    elif kind == "checkout.session.expired":
        storage.close_purchase(event_id, purchase_id, "expired")
    elif kind == "checkout.session.async_payment_failed":
        storage.close_purchase(event_id, purchase_id, "failed")


# --- Test checkout (FAKE_SERVICES only) ----------------------------------------

def finish_test_checkout(purchase: dict, paid: bool) -> str:
    """Pretend the student paid or cancelled. Returns where to send the browser."""
    if paid:
        storage.complete_purchase(f"fake:{purchase['id']}", purchase["id"], purchase["id"], f"fake_{purchase['id']}",
                                  purchase["currency"], purchase["amount"])
    return _return_url("success" if paid else "cancelled", purchase["id"])
