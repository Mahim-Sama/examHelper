# src/api/payment_routes.py
"""Buying credits. The work happens in src/services/payments.py."""
from html import escape
from fastapi import APIRouter, Depends, Header, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
import config
from src import storage
from src.services import payments
from .errors import APIError
from .routes import NOT_FOUND, make_pagination
from .schemas import CreditPack, CreditPackList, ErrorResponse, Page, Purchase, PurchaseCreate, PurchaseCreated
from .security import current_user

router = APIRouter(
    prefix="/v1", tags=["payments"], dependencies=[Depends(current_user)],
    responses={401: {"model": ErrorResponse, "description": "Not logged in, or the session expired"},
               422: {"model": ErrorResponse, "description": "Invalid request"}},
)

# No login here: Stripe's servers and the test page call these. Stripe is
# checked by its signature instead. Hidden from /docs; apps never use them.
public_router = APIRouter(include_in_schema=False)


@router.get("/credit-packs", response_model=CreditPackList)
def list_credit_packs():
    """What can be bought. Prices are in the smallest unit: 500 means 5.00."""
    return CreditPackList(data=[CreditPack(id=i, **pack) for i, pack in config.CREDIT_PACKS.items()])


@router.post("/purchases", response_model=PurchaseCreated, status_code=status.HTTP_201_CREATED,
             responses={429: {"model": ErrorResponse}, 502: {"model": ErrorResponse}, 503: {"model": ErrorResponse}})
def create_purchase(body: PurchaseCreate, request: Request, user: dict = Depends(current_user)):
    """
    Start buying a pack, then send the student to `checkoutUrl`.

    Afterwards they return to `/credits/success` or `/credits/cancelled` on the web app,
    with `?purchaseId=...`. On the success page, poll `GET /v1/purchases/{id}` until
    `status` is `paid`: the credits can arrive a few seconds after the student does.
    """
    purchase, url = payments.create_purchase(user, body.pack_id, body.currency.value, str(request.base_url))
    return PurchaseCreated(purchase=Purchase(**purchase), checkout_url=url)


@router.get("/purchases", response_model=Page[Purchase])
def list_purchases(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100, alias="pageSize"),
                   user: dict = Depends(current_user)):
    """The student's purchases, newest first."""
    rows, total = storage.list_purchases(user["id"], offset=(page - 1) * page_size, limit=page_size)
    return Page[Purchase](data=rows, pagination=make_pagination(page, page_size, total))


@router.get("/purchases/{purchase_id}", response_model=Purchase, responses=NOT_FOUND)
def get_purchase(purchase_id: str, user: dict = Depends(current_user)):
    purchase = storage.get_purchase(purchase_id)
    if purchase is None or purchase["user_id"] != user["id"]:
        raise APIError(404, "PURCHASE_NOT_FOUND", f"Purchase '{purchase_id}' does not exist.")
    return purchase


# --- Called by Stripe --------------------------------------------------------------

async def _raw_body(request: Request) -> bytes:
    return await request.body()   # the signature covers the exact bytes, so don't parse first


@public_router.post("/v1/webhooks/stripe")
def stripe_webhook(payload: bytes = Depends(_raw_body), stripe_signature: str | None = Header(default=None)):
    payments.handle_stripe_event(payload, stripe_signature)
    return {"received": True}


# --- Test checkout page (FAKE_SERVICES only) ---------------------------------------

def _test_purchase(purchase_id: str) -> dict:
    purchase = storage.get_purchase(purchase_id) if config.FAKE_SERVICES else None
    if purchase is None or purchase["provider"] != "fake":
        raise APIError(404, "NOT_FOUND", "Not Found")
    return purchase


@public_router.get("/test-checkout/{purchase_id}", response_class=HTMLResponse)
def test_checkout(purchase_id: str):
    p = _test_purchase(purchase_id)
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width"><title>Test checkout</title>
<body style="font-family:sans-serif;max-width:24rem;margin:4rem auto;padding:0 1rem">
<h1>Test checkout</h1><p>No real money. This stands in for Stripe's payment page.</p>
<p><strong>{p['credits']:,} credits: {p['amount'] / 100:.2f} {escape(p['currency'].upper())}</strong></p>
<form method="post"><button formaction="{escape(p['id'])}/pay">Pay</button>
<button formaction="{escape(p['id'])}/cancel">Cancel</button></form></body></html>"""


@public_router.post("/test-checkout/{purchase_id}/{result}")
def finish_test_checkout(purchase_id: str, result: str):
    if result not in ("pay", "cancel"):
        raise APIError(404, "NOT_FOUND", "Not Found")
    return RedirectResponse(payments.finish_test_checkout(_test_purchase(purchase_id), paid=result == "pay"), 303)
