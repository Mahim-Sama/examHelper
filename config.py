# config.py
from dotenv import load_dotenv
import os
from decimal import Decimal

load_dotenv()

# --- Environment --------------------------------------------------------------
# "development" (default) or "production". Set production on the real server.
APP_ENV = os.getenv("APP_ENV", "development").strip().lower()

# true = no calls to Cohere, Pinecone or any LLM; canned data from src/fakes.py
# is used instead, so no API keys are needed. The API refuses to start with
# this switched on in production.
FAKE_SERVICES = os.getenv("FAKE_SERVICES", "false").strip().lower() in ("1", "true", "yes", "on")

# API Keys
COHERE_API_KEY    = os.getenv("COHERE_API_KEY")
PINECONE_API_KEY  = os.getenv("PINECONE_API_KEY")

# Pinecone settings
PINECONE_INDEX_NAME = os.getenv("PINECONE_INDEX_NAME", "exam-rag")
PINECONE_CLOUD      = "aws"
# Singapore: the closest region to Australia. Needs a paid Pinecone plan (the free
# one only has us-east-1). Only used when the index is created; an existing index
# can't be moved.
PINECONE_REGION     = "ap-southeast-1"

# Cohere settings
# embed-english-v3.0 produces 1024-dimensional vectors - the dimension
# you'll set when creating your Pinecone index. Don't change this
# after you've already indexed documents or you'll get dimension errors.
COHERE_EMBED_MODEL  = "embed-english-v3.0"
EMBEDDING_DIMENSION = 1024

# Chunking settings - we'll explain these in Step 2
CHUNK_SIZE          = 512   # characters per chunk
CHUNK_OVERLAP       = 64    # overlap between chunks to preserve context

# --- LLM provider (generation) ----------------------------------------------
# Pick a provider with LLM_PROVIDER in .env. Each entry gives the API address,
# the .env variable holding its key, and a default model. LLM_MODEL,
# LLM_API_KEY and LLM_BASE_URL in .env override these defaults, so any
# service using the common /chat/completions format can be plugged in.
LLM_PROVIDERS = {
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "key_env":  "GEMINI_API_KEY",
        "model":    "gemini-3.8-flash",
    },
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "key_env":  "GROQ_API_KEY",
        "model":    "qwen/qwen3.8-27b",
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "key_env":  "OPENROUTER_API_KEY",
        "model":    "google/gemma-4-31b-it:free",
    },
    "ollama": {
        "base_url": "http://localhost:11434/v1",
        "key_env":  "OLLAMA_API_KEY",     # not needed for a local Ollama
        "model":    "gemma4",
    },
    "anthropic": {
        "base_url": "",                    # uses the anthropic SDK instead
        "key_env":  "ANTHROPIC_API_KEY",
        "model":    "claude-sonnet-4-6",
    },
}

LLM_PROVIDER = os.getenv("LLM_PROVIDER", "gemini").strip().lower()
if LLM_PROVIDER not in LLM_PROVIDERS and not os.getenv("LLM_BASE_URL"):
    raise ValueError(
        f"Unknown LLM_PROVIDER '{LLM_PROVIDER}'. Use one of {list(LLM_PROVIDERS)} "
        f"or set LLM_BASE_URL for a custom provider."
    )
_provider = LLM_PROVIDERS.get(LLM_PROVIDER, {})

LLM_BASE_URL = os.getenv("LLM_BASE_URL") or _provider.get("base_url", "")
LLM_MODEL    = os.getenv("LLM_MODEL")    or _provider.get("model", "")
LLM_API_KEY  = os.getenv("LLM_API_KEY")  or os.getenv(_provider.get("key_env", ""), "")

# Optional: "low" / "medium" / "high" for thinking models. Empty = provider default.
LLM_REASONING_EFFORT = os.getenv("LLM_REASONING_EFFORT", "")
LLM_TIMEOUT          = float(os.getenv("LLM_TIMEOUT", "120"))   # seconds per request

# --- Models students can choose (API) -----------------------------------------
# All go through OpenRouter with our one key. The dictionary key ("claude") is
# our own stable ID: apps send it, so never rename one. "slug" is OpenRouter's
# name and can be changed to a newer model at any time.
# Prices are US dollars per million tokens, checked 2026-12-24 on
# https://openrouter.ai/api/v1/models. Requests refuse to run at a higher price,
# so update these when OpenRouter's prices rise.
# "min_age" hides a model from younger students and refuses their requests for it.
MODELS = {
    "claude-mini": {"name": "Claude Haiku 5.5",  "slug": "anthropic/claude-haiku-5.5",
                    "input": Decimal("0.10"),  "output": Decimal("0.50")},
    "claude":      {"name": "Claude Sonnet 5.6", "slug": "anthropic/claude-sonnet-5.6",
                    "input": Decimal("2.00"),  "output": Decimal("10.00")},
    "chatgpt":     {"name": "GPT-6.2 Sol",       "slug": "openai/gpt-6.2-sol",
                    "input": Decimal("2.00"),  "output": Decimal("10.00")},
    "gemini":      {"name": "Gemini 4 Hydrogen", "slug": "google/gemini-4-hydrogen",
                    "input": Decimal("1.50"),  "output": Decimal("7.50"),
                    "min_age": 18},   # Google's terms: no under-18s
    "qwen":        {"name": "Qwen4 Max",         "slug": "qwen/qwen4-max",
                    "input": Decimal("1.425"), "output": Decimal("4.275")},
    "kimi":        {"name": "Kimi K3.1 Pro",     "slug": "moonshotai/kimi-k3.1-pro",
                    "input": Decimal("0.30"),  "output": Decimal("8.00")},
    "glm":         {"name": "GLM 5.4",           "slug": "z-ai/glm-5.4",
                    "input": Decimal("1.40"),  "output": Decimal("4.40")},
}
DEFAULT_MODEL      = "claude-mini"   # used when the app doesn't send a model; must have no min_age
MIN_STUDENT_AGE    = 14              # the app is for students from 14 to PhD
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")

# --- Credits ------------------------------------------------------------------
# 1 credit = US$0.001 of retail value. Charge = our cost x CREDIT_MARKUP.
# The markup must also cover search, hosting, payment and OpenRouter fees.
CREDIT_MARKUP = Decimal(os.getenv("CREDIT_MARKUP") or "1.5")
if CREDIT_MARKUP < 1:
    raise ValueError("CREDIT_MARKUP below 1 would sell every reply at a loss.")
SIGNUP_CREDITS      = int(os.getenv("SIGNUP_CREDITS") or "50")   # free, once per account
MAX_UPLOADS_PER_DAY = int(os.getenv("MAX_UPLOADS_PER_DAY") or "20")   # uploads are free but cost us

# --- Payments -----------------------------------------------------------------
# PLACEHOLDER prices, in the smallest unit (500 = 5.00). Decide the real ones
# before launch. The dictionary key is a stable ID the apps send; never rename one.
CREDIT_PACKS = {
    "starter":  {"name": "Starter",  "credits": 5_000,  "prices": {"aud": 800,  "gbp": 400,  "usd": 500,  "eur": 500}},
    "standard": {"name": "Standard", "credits": 10_000, "prices": {"aud": 1600, "gbp": 800,  "usd": 1000, "eur": 1000}},
    "large":    {"name": "Large",    "credits": 25_000, "prices": {"aud": 3900, "gbp": 2000, "usd": 2500, "eur": 2500}},
}
STRIPE_SECRET_KEY     = os.getenv("STRIPE_SECRET_KEY", "")
STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "")
# Let Stripe work out VAT/GST/sales tax. Needs tax registrations set up in Stripe first.
STRIPE_TAX   = os.getenv("STRIPE_TAX", "false").strip().lower() in ("1", "true", "yes", "on")
# Web app address; students return here after paying.
FRONTEND_URL = (os.getenv("FRONTEND_URL") or "http://localhost:3000").rstrip("/")

# --- Chatbot ------------------------------------------------------------------
GATEKEEPER_MODEL    = "claude-mini"   # from MODELS; decides if a message is academic. We pay for it.
CHAT_HISTORY_TOKENS = 4000            # how much earlier conversation is resent with each message
CHAT_MIN_RELEVANCE  = 0.3             # rerank score a note needs to be used; tune with real data
CHAT_PER_MINUTE     = int(os.getenv("CHAT_PER_MINUTE") or "10")    # messages per student
CHAT_PER_DAY        = int(os.getenv("CHAT_PER_DAY") or "300")

# Retrieval settings
TOP_K_RETRIEVAL     = 8     # final number of chunks passed to the LLM after reranking

# --- Phase 2: Advanced Retrieval --------------------------------------------
# Hybrid search needs dotproduct metric, which is incompatible with the cosine
# index from Phase 1. We create a new index rather than mutating the old one.
PINECONE_HYBRID_INDEX_NAME = os.getenv("PINECONE_HYBRID_INDEX_NAME", "exam-rag-hybrid")

# Alpha controls the dense/sparse balance in hybrid search.
#   alpha=1.0  →  pure dense (semantic, like Phase 1)
#   alpha=0.0  →  pure sparse (BM25 keyword matching)
#   alpha=0.75 →  semantic-leaning but keyword-aware (good default)
HYBRID_ALPHA        = 0.75

# Fetch more candidates from Pinecone than you need, then let the reranker
# pick the best TOP_K_RETRIEVAL from among them. More headroom = better rerank.
TOP_K_FETCH         = 20

# Cohere cross-encoder reranker. Unlike the bi-encoder used for embedding,
# this model reads the query and each chunk *together* to score relevance.
# Much more accurate but too slow to run on the whole index — hence the
# fetch-then-rerank pattern.
COHERE_RERANK_MODEL = "rerank-english-v3.0"
# --- HTTP API (src/api) -------------------------------------------------------
# Supabase project address, e.g. https://abcdefgh.supabase.co. Used to check
# login tokens. Not a secret. Not needed while FAKE_SERVICES is on.
SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip().rstrip("/")

# Frontend origins allowed to call the API from a browser (comma-separated).
# Defaults cover common local dev servers: Next.js/React (3000), Vite (5173),
# Expo web (8081).
CORS_ORIGINS = [
    o.strip() for o in os.getenv(
        "CORS_ORIGINS",
        "http://localhost:3000,http://localhost:5173,http://localhost:8081",
    ).split(",") if o.strip()
]

MAX_UPLOAD_MB = float(os.getenv("MAX_UPLOAD_MB", "25"))

# Where the API keeps its own data (course list, job status, uploaded files)
APP_DB_PATH = os.getenv("APP_DB_PATH", "data/app.db")
UPLOAD_DIR  = os.getenv("UPLOAD_DIR", "data/uploads")
