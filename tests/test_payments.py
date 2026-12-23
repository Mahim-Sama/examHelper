# tests/test_payments.py
"""Payments: credits arrive once, only for real payments, and leave again on refunds."""
import hashlib
import hmac
import json
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import pytest
import stripe
from fastapi.testclient import TestClient
import config
from src import storage
from src.api.security import current_user
from src.services import payments

SECRET = "whsec_test"


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setattr(config, "UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr(config, "APP_ENV", "development")
    monkeypatch.setattr(config, "FAKE_SERVICES", False)
    monkeypatch.setattr(config, "FRONTEND_URL", "https://app.example")
    monkeypatch.setattr(config, "STRIPE_SECRET_KEY", "sk_test_x")
    monkeypatch.setattr(config, "STRIPE_WEBHOOK_SECRET", SECRET)
    monkeypatch.setattr(config, "CREDIT_PACKS", {"starter": {
        "name": "Starter", "credits": 5000, "prices": {"aud": 800, "gbp": 400, "usd": 500, "eur": 500}}})
    from src.api.app import create_app
    return create_app()


@pytest.fixture
def stripe_calls(monkeypatch):
    calls = []
    def create(params, options):
        calls.append((params, options))
        return SimpleNamespace(id=f"cs_{len(calls)}", url="https://checkout.stripe.com/pay")
    sessions = SimpleNamespace(create=create)
    monkeypatch.setattr(payments, "_client", lambda key: SimpleNamespace(
        v1=SimpleNamespace(checkout=SimpleNamespace(sessions=sessions))))
    return calls


@pytest.fixture
def client(app, stripe_calls):
    app.dependency_overrides[current_user] = lambda: storage.get_or_create_user("u1", "a@example.com")
    with TestClient(app) as c:
        yield c


def buy(client, currency="gbp"):
    r = client.post("/v1/purchases", json={"packId": "starter", "currency": currency})
    assert r.status_code == 201, r.text
    return r.json()["purchase"]["id"]


def post_event(client, kind, item, event_id, secret=SECRET, age=0):
    payload = json.dumps({"id": event_id, "object": "event", "type": kind, "data": {"object": item}})
    stamp = int(time.time()) - age
    signature = hmac.new(secret.encode(), f"{stamp}.{payload}".encode(), hashlib.sha256).hexdigest()
    return client.post("/v1/webhooks/stripe", content=payload, headers={"Stripe-Signature": f"t={stamp},v1={signature}"})


def session(purchase_id, **changes):
    return {"id": "cs_1", "payment_status": "paid", "payment_intent": "pi_1", "currency": "gbp",
            "amount_subtotal": 400, "metadata": {"purchase_id": purchase_id}, **changes}


def pay(client, purchase_id, event_id="evt_pay", **changes):
    return post_event(client, "checkout.session.completed", session(purchase_id, **changes), event_id)


def refund(client, refunded, event_id):
    item = {"payment_intent": "pi_1", "amount": 480, "amount_refunded": refunded, "metadata": {"purchase_id": "p"}}
    return post_event(client, "charge.refunded", item, event_id)   # 480 = 400 plus tax


def state(client, purchase_id):
    with storage._db() as conn:
        total = conn.execute("SELECT COALESCE(SUM(amount), 0) FROM credit_ledger WHERE user_id='u1'").fetchone()[0]
    balance = storage.get_balance("u1")
    assert total == balance   # the ledger always explains the balance
    return client.get(f"/v1/purchases/{purchase_id}").json()["status"], balance


# --- Buying --------------------------------------------------------------------------

def test_checkout_uses_our_price(client, stripe_calls):
    r = client.post("/v1/purchases", json={"packId": "starter", "currency": "gbp", "amount": 1, "credits": 9_999_999})
    body = r.json()
    assert body["checkoutUrl"] == "https://checkout.stripe.com/pay"
    assert body["purchase"]["status"] == "pending" and body["purchase"]["credits"] == 5000
    params, options = stripe_calls[0]
    price = params["line_items"][0]["price_data"]
    assert (price["currency"], price["unit_amount"]) == ("gbp", 400)
    assert params["success_url"] == f"https://app.example/credits/success?purchaseId={body['purchase']['id']}"
    assert options["idempotency_key"] == params["metadata"]["purchase_id"] == body["purchase"]["id"]
    assert storage.get_balance("u1") == 0


def test_bad_choices(client):
    for body, code in (({"packId": "nope", "currency": "gbp"}, "UNKNOWN_PACK"),
                       ({"packId": "starter", "currency": "jpy"}, "VALIDATION_ERROR")):
        r = client.post("/v1/purchases", json=body)
        assert (r.status_code, r.json()["error"]["code"]) == (422, code)


def test_every_pack_has_every_currency():
    for pack in config.CREDIT_PACKS.values():
        assert set(pack["prices"]) == {"aud", "gbp", "usd", "eur"} and pack["credits"] > 0


def test_stripe_failure_is_reported_safely(client, monkeypatch):
    def fail(*a):
        raise stripe.APIConnectionError("secret detail")
    monkeypatch.setattr(payments, "_open_stripe_checkout", fail)
    r = client.post("/v1/purchases", json={"packId": "starter", "currency": "gbp"})
    assert (r.status_code, r.json()["error"]["code"]) == (502, "PAYMENT_ERROR") and "secret" not in r.text
    assert client.get("/v1/purchases").json()["data"][0]["status"] == "failed"


# --- Stripe's messages ---------------------------------------------------------------

def test_payment_adds_credits_once(client):
    p = buy(client)
    assert pay(client, p).status_code == 200
    assert state(client, p) == ("paid", 5000)
    with ThreadPoolExecutor(5) as pool:
        list(pool.map(lambda i: pay(client, p, f"evt_{i % 2}"), range(10)))
    pay(client, p)
    assert state(client, p) == ("paid", 5000)


def test_unsigned_messages_are_refused(client):
    p = buy(client)
    bad = [client.post("/v1/webhooks/stripe", json={"type": "checkout.session.completed"}),
           post_event(client, "checkout.session.completed", session(p), "e1", secret="whsec_wrong"),
           post_event(client, "checkout.session.completed", session(p), "e2", age=3600)]
    assert [(r.status_code, r.json()["error"]["code"]) for r in bad] == [(400, "INVALID_SIGNATURE")] * 3
    assert state(client, p) == ("pending", 0)


@pytest.mark.parametrize("change", [
    {"payment_status": "unpaid"}, {"amount_subtotal": 1}, {"currency": "usd"}, {"id": "cs_other"}, {"metadata": {}},
], ids=["unpaid", "amount", "currency", "session", "not-ours"])
def test_payments_that_do_not_match_add_nothing(client, change):
    p = buy(client)
    assert pay(client, p, **change).status_code == 200
    assert state(client, p) == ("pending", 0)


def test_slow_payment_methods(client):
    p = buy(client)
    pay(client, p, payment_status="unpaid")
    post_event(client, "checkout.session.async_payment_succeeded", session(p), "evt_later")
    assert state(client, p) == ("paid", 5000)


def test_expiry_never_undoes_a_payment(client):
    p = buy(client)
    post_event(client, "checkout.session.expired", session(p), "evt_1")
    assert state(client, p) == ("expired", 0)
    pay(client, p)
    post_event(client, "checkout.session.expired", session(p), "evt_2")
    assert state(client, p) == ("paid", 5000)


# --- Refunds and disputes --------------------------------------------------------------

def test_refunds_are_proportional_and_not_repeated(client):
    p = buy(client)
    pay(client, p)
    refund(client, 240, "evt_r1")
    refund(client, 240, "evt_r1")
    assert state(client, p) == ("partially_refunded", 2500)
    refund(client, 480, "evt_r2")
    refund(client, 240, "evt_r3")   # an older total arriving late
    assert state(client, p) == ("refunded", 0)


def test_refund_after_spending_stops_at_zero(client):
    p = buy(client)
    pay(client, p)
    storage.hold_credits("u1", "req_1", 4000, "claude")
    storage.settle_hold("req_1", 4000, 1, 1)
    refund(client, 480, "evt_r1")
    assert state(client, p) == ("refunded", 0)


def test_dispute_lost_then_won(client):
    p = buy(client)
    pay(client, p)
    storage.hold_credits("u1", "req_1", 1000, "claude")
    storage.settle_hold("req_1", 1000, 1, 1)
    for _ in range(2):
        post_event(client, "charge.dispute.funds_withdrawn", {"payment_intent": "pi_1"}, "evt_d1")
    assert state(client, p) == ("disputed", 0)
    for _ in range(2):
        post_event(client, "charge.dispute.funds_reinstated", {"payment_intent": "pi_1"}, "evt_d2")
    post_event(client, "charge.dispute.funds_withdrawn", {"payment_intent": "pi_1"}, "evt_d1")
    assert state(client, p) == ("paid", 4000)   # exactly what was taken comes back


def test_refund_before_its_payment_is_retried(client):
    p = buy(client)
    assert refund(client, 480, "evt_r").status_code == 503
    pay(client, p)
    assert refund(client, 480, "evt_r").status_code == 200
    assert state(client, p) == ("refunded", 0)


def test_other_events_are_accepted(client):
    assert post_event(client, "customer.created", {"id": "cus_1"}, "evt_x").status_code == 200


# --- Privacy, test mode, production ----------------------------------------------------

def test_purchases_are_private(client, app):
    p = buy(client)
    app.dependency_overrides[current_user] = lambda: storage.get_or_create_user("u2", None)
    assert client.get(f"/v1/purchases/{p}").json()["error"]["code"] == "PURCHASE_NOT_FOUND"
    assert client.get("/v1/purchases").json()["data"] == []


def test_test_checkout_page(client, monkeypatch):
    monkeypatch.setattr(config, "FAKE_SERVICES", True)
    body = client.post("/v1/purchases", json={"packId": "starter", "currency": "aud"}).json()
    p, url = body["purchase"]["id"], body["checkoutUrl"]
    page = client.get(url)
    assert page.status_code == 200 and "8.00 AUD" in page.text
    assert client.post(f"{url}/cancel", follow_redirects=False).headers["location"].startswith("https://app.example/credits/cancelled")
    assert state(client, p) == ("pending", 0)
    for _ in range(2):
        r = client.post(f"{url}/pay", follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"] == f"https://app.example/credits/success?purchaseId={p}"
    assert state(client, p) == ("paid", 5000)


def test_test_checkout_is_off_in_real_mode(client, monkeypatch):
    monkeypatch.setattr(config, "FAKE_SERVICES", True)
    url = client.post("/v1/purchases", json={"packId": "starter", "currency": "aud"}).json()["checkoutUrl"]
    monkeypatch.setattr(config, "FAKE_SERVICES", False)
    assert client.get(url).status_code == 404
    assert client.post(f"{url}/pay").status_code == 404
    assert storage.get_balance("u1") == 0


def test_production_refuses_stripe_test_keys(app, monkeypatch):
    monkeypatch.setattr(config, "APP_ENV", "production")
    with pytest.raises(RuntimeError, match="test key"):
        with TestClient(app):
            pass


def test_payments_not_configured(client, monkeypatch):
    monkeypatch.setattr(config, "STRIPE_SECRET_KEY", "")
    r = client.post("/v1/purchases", json={"packId": "starter", "currency": "gbp"})
    assert (r.status_code, r.json()["error"]["code"]) == (503, "PAYMENTS_UNAVAILABLE")
    monkeypatch.setattr(config, "STRIPE_WEBHOOK_SECRET", "")
    assert pay(client, "pur_x").status_code == 503
