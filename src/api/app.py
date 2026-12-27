# src/api/app.py
"""
FastAPI application: the HTTP API the web and mobile apps call.

Run locally:
    uvicorn src.api.app:app --reload
Then open http://localhost:8000/docs for interactive documentation.
"""
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
import config
from src import storage
from .errors import register_error_handlers
from .chat_routes import router as chat_router
from .payment_routes import public_router, router as payment_router
from .routes import account_router, router
from .schemas import Health

API_VERSION = "0.1.0"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Runs once at startup (before the first request).
    if config.FAKE_SERVICES:
        if config.APP_ENV == "production":
            raise RuntimeError("FAKE_SERVICES must be off when APP_ENV=production.")
        log.warning("FAKE_SERVICES is on: replies and search results are canned test data.")
    if config.APP_ENV == "production" and "_test_" in config.STRIPE_SECRET_KEY:
        # Anyone could "buy" credits with Stripe's public test card numbers.
        raise RuntimeError("STRIPE_SECRET_KEY is a test key but APP_ENV=production.")
    storage.init_db()
    Path(config.UPLOAD_DIR).mkdir(parents=True, exist_ok=True)
    yield
    # Code after `yield` would run at shutdown.


def create_app() -> FastAPI:
    app = FastAPI(
        title="ExamHelper API",
        version=API_VERSION,
        description=(
            "Backend for the ExamHelper web and mobile apps.\n\n"
            "**Flow:** create a course → upload materials (poll the job until it succeeds) → "
            "ask questions, generate problems or recaps. The chatbot (`/v1/chats`) also works without a course.\n\n"
            "**Errors** always look like `{\"error\": {\"code\", \"message\", \"details\"}}`. "
            "Branch on `code`.\n\n"
            "**Credits:** AI replies cost credits and return `creditsUsed` and `balance`. Too few gives "
            "`402 INSUFFICIENT_CREDITS`. `GET /v1/models` lists the models to choose from.\n\n"
            "**Login:** click *Authorize* and paste a Supabase access token. In test mode "
            "(`fakeServices` is true in `/v1/health`), type `dev-alice` or any `dev-<name>`.\n\n"
            "**Birth date:** required before anything except `/v1/me` works (`403 BIRTH_DATE_REQUIRED`). "
            "Test users already have one, except `dev-new`."
        ),
        lifespan=lifespan,
    )

    # CORS: browsers block calls from a web page to a different domain unless
    # the API allows that domain. Mobile apps aren't affected by CORS.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.CORS_ORIGINS,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_error_handlers(app)

    @app.get("/v1/health", response_model=Health, tags=["health"])
    def health():
        """Is the server up? No login needed. Also shows the default AI model."""
        return Health(version=API_VERSION, llm_provider="openrouter",
                      llm_model=config.MODELS[config.DEFAULT_MODEL]["slug"],
                      fake_services=config.FAKE_SERVICES)

    app.include_router(account_router)
    app.include_router(router)
    app.include_router(chat_router)
    app.include_router(payment_router)
    app.include_router(public_router)
    return app


app = create_app()
