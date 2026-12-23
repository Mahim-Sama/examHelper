# config.py
from dotenv import load_dotenv
import os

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
PINECONE_REGION     = "us-east-1"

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
# Shared secret for the API until real user logins exist (Phase 2).
# If set, every request except /v1/health needs: Authorization: Bearer <APP_API_KEY>
# Leave empty only on your own machine.
APP_API_KEY = os.getenv("APP_API_KEY", "")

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
