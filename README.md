# ExamHelper

A Retrieval-Augmented Generation (RAG) system for exam preparation. Load your course materials, then ask questions, generate practice problems, or create summarized recap PDFs — all grounded in your actual study content.

## How It Works

**Three-stage pipeline:**

1. **Ingest** — Load PDFs, text files, and handwritten note images (OCR). Chunks are embedded with Cohere (dense) and BM25 (sparse), then stored in Pinecone.
2. **Retrieve** — Hybrid search combines semantic similarity and keyword matching, followed by Cohere cross-encoder reranking.
3. **Generate** — An LLM of your choice (Gemini by default; also Groq, OpenRouter, Ollama, or Claude) uses the retrieved context to answer questions, write practice problems, or produce a recap.

## Prerequisites

- API keys: **Cohere**, **Pinecone**, and one LLM provider (a free **Gemini** key from [Google AI Studio](https://aistudio.google.com/) is the default)
- Either **Docker** (recommended, same setup on every OS), or Python 3.11+ with Tesseract, Pandoc and a LaTeX engine installed locally

## Configuration

Copy the example file and fill in your keys:

```bash
cp .env.example .env        # Linux / macOS
copy .env.example .env      # Windows
```

**No keys yet?** Keep `FAKE_SERVICES=true` (the value in `.env.example`). The whole API then runs on canned test data: nothing is charged and no keys are needed. `GET /v1/health` shows `"fakeServices": true` in this mode. Set it to `false` and add your keys for real answers. The server refuses to start with it on when `APP_ENV=production`.

`.env.example` lists every variable with comments. Only the key for the LLM provider you choose is needed. Never commit `.env`.

## Setup

Pick **one** of the three options.

### Option A: Docker (recommended, Linux and Windows)

Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) (Windows) or Docker Engine (Linux), then:

```bash
docker compose up --build                          # starts the API on http://localhost:8000
docker compose run --rm examhelper python main.py  # or: the interactive CLI
```

Tesseract, Pandoc and LaTeX are already inside the image. The `data/` folder is shared with the container, so put materials in `data/raw` and find recap PDFs in `data/recaps`.

### Option B: Linux (without Docker)

```bash
sudo apt install tesseract-ocr pandoc texlive-xetex texlive-latex-recommended texlive-fonts-recommended lmodern
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

### Option C: Windows (without Docker)

1. Install [Tesseract](https://github.com/UB-Mannheim/tesseract/wiki), [Pandoc](https://pandoc.org/) and [MiKTeX](https://miktex.org/), and tick "add to PATH" in each installer.
2. In PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

If `pandoc` or `xelatex` isn't on PATH, set `PANDOC_PATH` / `XELATEX_PATH` in `.env` to the full path of the `.exe`.

Key settings in `config.py` (edit as needed):

| Setting | Default | Description |
|---|---|---|
| `CHUNK_SIZE` | `512` | Characters per chunk |
| `CHUNK_OVERLAP` | `64` | Overlap between chunks |
| `TOP_K_FETCH` | `20` | Candidates fetched before reranking |
| `TOP_K_RETRIEVAL` | `8` | Final chunks returned after reranking |
| `HYBRID_ALPHA` | `0.75` | Semantic vs. keyword weight (1.0 = fully semantic) |
| `LLM_PROVIDERS` | see file | Base URL, key variable and default model per provider |

## HTTP API (for the web and mobile apps)

```bash
uvicorn src.api.app:app --reload     # without Docker; with Docker: docker compose up
```

Open **http://localhost:8000/docs** for interactive documentation of every endpoint, with a *Try it out* button. This page is the reference for frontend development.

**Typical flow**

1. `POST /v1/courses` with `{"name": "...", "examDate": "2027-01-15"}` and get the course `id`.
2. `POST /v1/courses/{id}/materials` (multipart: `file`, `type` = `normal` | `exam_hint`) returns **202** with a `jobId`.
3. Poll `GET /v1/jobs/{jobId}` every 1-2 s until `status` is `succeeded` (or `failed`, with a user-safe `error`). `progress` goes 0 to 1.
4. `POST /v1/courses/{id}/ask` `{"question"}`, `/problems` `{"topic", "count"}`, `/recap` `{"topic"}`. Responses contain Markdown with LaTeX math plus `sources` (file and page).

**Models and credits**

- `GET /v1/models` lists the models this student can pick (Gemini is 18+, see **Age** below). Send its `id` as `model` in `ask`, `problems` or `recap`, or leave it out for the default.
- Each reply returns `creditsUsed` and `balance`; `GET /v1/me` also shows the balance. 1 credit = US$0.001.
- The most a request could cost is held first, then the real cost is charged and the rest returned. A failed request costs nothing. So `402 INSUFFICIENT_CREDITS` can appear while some credit is left: `details` has `balance` and `required`.
- The API calls every model through OpenRouter (`OPENROUTER_API_KEY`). `LLM_PROVIDER` only affects the command line. Models and prices are in `MODELS` in `config.py`.
- In test mode, users start with 1000 credits; log in as `dev-broke` to see the "no credits" screen. Test users are adults, except `dev-teen` (16) and `dev-new` (no birth date yet; `dev-new2`, `dev-new3` and so on also work).
- Uploads are free, up to `MAX_UPLOADS_PER_DAY` (then `429 UPLOAD_LIMIT_REACHED`).

**Age**

- **A birth date is required before anything else works.** After login call `GET /v1/me`; if `birthDate` is null, show a birth date screen. Every other request gives `403 BIRTH_DATE_REQUIRED` until it is saved.
- Send it once: `PATCH /v1/me` with `{"birthDate": "2008-05-31"}`. Under 14 gives `403 TOO_YOUNG`. It can't be changed afterwards (`409 BIRTH_DATE_ALREADY_SET`).
- Gemini is hidden, and refused with `403 MODEL_AGE_RESTRICTED`, for anyone under 18. Set limits with `min_age` in `MODELS`.

**Staying on the course**

- Inside a course, requests must be about the course or reasonably connected to it. A small model checks this using the course name and a topic list made from each upload.
- `ask`, `problems` and `recap` return `kind`. If it isn't `answer`, the text is a free message to show instead of a result. They share the chatbot's limits per minute and day, counted separately.
- For another subject, use a general chat (no `courseId`).

**Chatbot**

1. `POST /v1/chats` with `{}` or `{"courseId": "..."}`. The course is optional.
2. `POST /v1/chats/{id}/messages` with `{"content", "model", "clientMessageId"}`. Make a new random `clientMessageId` for each message, and reuse it only to retry that message: a retry is never charged twice.
3. For a typing effect use `POST /v1/chats/{id}/messages/stream` with the same body. It sends `delta` events, then `done` or `error`. Read it with `fetch`; the browser's `EventSource` can't send a POST or a login header.

- `reply.kind` is `answer`, `redirect` (not academic), `off_course` (academic, but unrelated to the chat's course) or `support` (the student may need help). All except `answer` are free.
- `reply.grounded` is false when the answer is general knowledge rather than the student's material. Show that to the student.
- Limits: `CHAT_PER_MINUTE` and `CHAT_PER_DAY` (then `429 RATE_LIMITED`). A chat answers one message at a time (`409 CHAT_BUSY`).
- In test mode, a message containing "movie" shows a redirect, "hopeless" shows the support reply, and "French Revolution" inside a course shows the off-course reply.

With a real key, measure the academic filter before launch and after changing its prompt or model: `python scripts/check_academic_filter.py`.

**Buying credits**

1. `GET /v1/credit-packs` lists packs. Prices are in the smallest unit (500 = 5.00).
2. `POST /v1/purchases` with `{"packId", "currency"}` returns a `checkoutUrl`. Send the student there.
3. They come back to `{FRONTEND_URL}/credits/success?purchaseId=...` or `/credits/cancelled?purchaseId=...`; the web app needs both pages.
4. On the success page, poll `GET /v1/purchases/{id}` until `status` is `paid`, then refresh the balance. Reaching that page is not proof of payment; only Stripe's message to the backend adds credits.

In test mode, `checkoutUrl` is a test page with *Pay* and *Cancel* buttons, and no money moves.

To try Stripe's own test mode, set `FAKE_SERVICES=false` and a `sk_test_...` key (you also need Supabase for login), then run `stripe listen --forward-to localhost:8000/v1/webhooks/stripe` and copy the `whsec_...` value it prints into `STRIPE_WEBHOOK_SECRET`. On a real server, add the webhook in Stripe's dashboard with these events: `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`, `checkout.session.expired`, `charge.refunded`, `charge.dispute.funds_withdrawn`, `charge.dispute.funds_reinstated`.

Refunds are made in Stripe's dashboard; the matching credits are removed automatically, as far as the student still has them.

**Conventions**

- All URLs start with `/v1`. JSON fields are camelCase.
- Errors always look like `{"error": {"code": "COURSE_NOT_FOUND", "message": "...", "details": null}}`. Branch on `code`.
- Lists are paginated: `?page=1&pageSize=20` returns `{"data": [...], "pagination": {...}}`.
- Every request except `/v1/health` needs a login: `Authorization: Bearer <token>`. The app gets the token from Supabase Auth; the backend needs `SUPABASE_URL` in `.env` to check it. With `FAKE_SERVICES=true`, use `dev-alice` (or any `dev-<name>`) as the token.
- On `401` with code `TOKEN_EXPIRED`, refresh the Supabase session and retry. On `503` with `AUTH_UNAVAILABLE`, keep the user logged in and retry later.
- `GET /v1/me` returns the logged-in user. Users only see their own courses, materials and jobs; anyone else's return `404`.
- Each course has its own search space; material from one course never appears in another.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

The tests replace Cohere, Pinecone and the LLM with fakes, so they run offline and cost nothing.

## Command-line usage

```bash
python main.py
```

The CLI works on the default (shared) search space, separate from API courses. It has five commands:

### `ingest`
Load documents into the vector database. Accepts any folder path.

- Place regular course materials in `data/raw/`
- Place high-priority exam hints in `data/exam_hints/`
- Supported formats: `.pdf`, `.txt`, `.md`, `.jpg`, `.png`, `.jpeg` (images use OCR)

```
Command: ingest
Folder path: data/raw
Priority (normal/exam_hint): normal
```

### `ask`
Ask a question grounded in your ingested course materials.

```
Command: ask
Query: What is the difference between PDF and PMF?
```

### `problems`
Generate practice problems with detailed solutions for a given topic.

```
Command: problems
Topic: Probability Density Functions
Number of problems: 3
```

### `recap`
Generate a dense exam-prep summary and save it as a formatted PDF to `data/recaps/`.

```
Command: recap
Topic: Probability Mass Function
```

### `status`
Check Pinecone index stats and verify that exam-hint filtering is working correctly.

## Project Structure

```
examHelper/
├── main.py                  # CLI entry point
├── scripts/                 # check_academic_filter.py (needs a real key)
├── tests/                   # pytest API tests (offline, mocked services)
├── config.py                # All configurable settings
├── requirements.txt
├── .env.example             # Template for .env (copy to .env)
├── .env                     # API keys (not committed)
├── Dockerfile               # Image with Python, Tesseract, Pandoc, LaTeX
├── docker-compose.yml       # `docker compose run --rm examhelper`
├── .gitattributes           # LF line endings on every OS
├── src/
│   ├── api/
│   │   ├── app.py           # FastAPI app: CORS, errors, health
│   │   ├── routes.py        # /v1 endpoints
│   │   ├── schemas.py       # Request/response contract (shown in /docs)
│   │   ├── errors.py        # Shared error format
│   │   ├── payment_routes.py # Credit packs, purchases, Stripe webhook
│   │   ├── chat_routes.py   # /v1/chats endpoints, streaming
│   │   └── security.py      # Checks login tokens
│   ├── services/
│   │   ├── academic.py      # Gatekeeper: is this message academic?
│   │   ├── chat.py          # One chatbot message, start to finish
│   │   ├── payments.py      # Stripe checkout and webhook handling
│   │   ├── credits.py       # Charging students for AI replies
│   │   └── ingest.py        # Background ingestion job
│   ├── fakes.py             # Canned data when FAKE_SERVICES=true
│   ├── clients.py           # Shared Cohere / Pinecone / BM25 clients
│   ├── storage.py           # SQLite: users, courses, materials, jobs
│   ├── ingestion/
│   │   ├── loader.py        # Load PDFs, text, images (OCR)
│   │   ├── chunker.py       # Split documents into overlapping chunks
│   │   └── embedder.py      # Embed with Cohere + store in Pinecone
│   ├── retrieval/
│   │   └── retriever.py     # Hybrid search + cross-encoder reranking
│   └── generation/
│       ├── generator.py     # Ask / problems / recap logic
│       ├── llm.py           # Provider-agnostic LLM client
│       └── prompts.py       # Claude system prompts
└── data/
    ├── raw/                 # Input: course documents
    ├── exam_hints/          # Input: high-priority exam material
    └── recaps/              # Output: generated recap PDFs
```

### LLM providers

| `LLM_PROVIDER` | Default model | Key variable | Notes |
|---|---|---|---|
| `gemini` | `gemini-3.8-flash` | `GEMINI_API_KEY` | Free tier available. Free-tier prompts may be used by Google to improve its products. |
| `groq` | `qwen/qwen3.8-27b` | `GROQ_API_KEY` | Free tier: 100 requests/day, 8K tokens/min. |
| `openrouter` | `google/gemma-4-31b-it:free` | `OPENROUTER_API_KEY` | Free models: 50 requests/day (1,000/day after a one-time $10 credit purchase). |
| `ollama` | `gemma4` | none | Runs locally; no limits. |
| `anthropic` | `claude-sonnet-4-6` | `ANTHROPIC_API_KEY` | Paid. |

Free-tier limits change often; check each provider's pricing page.

## Rate Limiting

- **Cohere**: Automatically pauses ingestion when approaching the 90K tokens/60s limit.
- **LLM providers**: Retries on rate-limit / overload responses (429, 5xx), honouring `Retry-After`, up to 5 attempts.

## Dependencies

| Package | Purpose |
|---|---|
| `httpx` | Calls Gemini / Groq / OpenRouter / Ollama |
| `anthropic` | Claude (optional provider) |
| `cohere` / `langchain-cohere` | Embeddings and reranking |
| `pinecone` / `pinecone-text` | Vector storage and hybrid search |
| `pymupdf` | PDF text extraction |
| `pytesseract` + `Pillow` | Handwritten note OCR |
| `rich` | CLI formatting |
| `fastapi` / `uvicorn` / `python-multipart` | HTTP API, server, file uploads |
| `PyJWT[crypto]` | Checks Supabase login tokens |
| `stripe` | Payments |
| `python-dotenv` | `.env` loading |
