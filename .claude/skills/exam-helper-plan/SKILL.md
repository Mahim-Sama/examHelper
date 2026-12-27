---
name: exam-helper-plan
description: Roadmap, status and decisions for the ExamHelper project. Use when planning next steps, picking up work after a break, deciding on hosting, designing the backend API, or preparing a handover/discussion with the frontend developer. Also use when the user asks "what's left", "what should I do next", or wants a frontend concept explained.
---

# ExamHelper: project plan

## How to use this file (for Claude)

1. Read the **Status** and **Roadmap** sections before suggesting work. Do not re-propose finished items.
2. When a task is finished, tick its checkbox here and add the date. When a decision is made, record it under **Decisions log**.
3. Verify against the code before trusting a checkbox. This file can go stale.
4. The owner (backend developer) is learning the frontend side. When frontend topics come up, explain them in plain terms and point to the **Frontend primer** section.
5. Free tiers and model names change often. Re-check provider pages before recommending one; figures below were checked on 2026-12-20.

---

## Product in one paragraph

Students who start studying a week before a final, or the night before a quiz, are overwhelmed and don't know where to begin. They upload whatever they have: textbooks, teacher's notes and slides, lecture material, demo questions, previous years' questions. ExamHelper tells them **what to study, in what order, for the time they have left**, and then helps them study it (answers grounded in their material, practice problems, recap sheets).

- **Backend:** the project owner (Python).
- **Clients:** a **web app and a smartphone app**. Both call the same backend HTTP API; students never touch the backend's operating system.
- **Frontend:** a separate contributor. Stack not decided yet.
- **Model choice:** users pick their LLM provider and may bring their own paid key. Free providers must work well enough for testing and for free users.

---

## Status (as of 2026-12-20)

### Done
- [x] Ingestion: PDF (per page), txt/md, images via Tesseract OCR. (`src/ingestion/loader.py`)
- [x] Chunking: 512 chars, 64 overlap. (`src/ingestion/chunker.py`)
- [x] Embedding: Cohere dense + BM25 sparse into a Pinecone `dotproduct` index, with Cohere rate-limit throttling. (`src/ingestion/embedder.py`)
- [x] Retrieval: hybrid search (alpha 0.75), fetch 20, Cohere rerank to 8. (`src/retrieval/retriever.py`)
- [x] Generation: `ask`, `problems`, `recap` (recap exported to PDF via Pandoc). (`src/generation/`)
- [x] Priority tag on material: `normal` vs `exam_hint`.
- [x] Provider-agnostic LLM client: Gemini (default), Groq, OpenRouter, Ollama, Anthropic, or any `/chat/completions` service, chosen in `.env`. (`src/generation/llm.py`, 2026-12-20)
- [x] One-shot CLI (`main.py`): ingest / ask / problems / recap / status.
- [x] HTTP API v1 with FastAPI (`src/api/`), SQLite records (`src/storage.py`), background ingestion (`src/services/ingest.py`), offline tests (`tests/`). (2026-12-20)

### Not done: see Roadmap.

---

## Roadmap

Ordered so the frontend developer is unblocked as early as possible.

### Paid service build (approved 2026-12-24)
Accounts, academic chatbot and prepaid credits. Runs on fake services until real keys are bought. This takes priority over the phases below and replaces their auth and per-user model items (students do not bring their own keys).
- [x] Stage 1: `FAKE_SERVICES` mode, no keys needed. (`src/fakes.py`, done 2026-12-24)
- [x] Stage 2: Supabase login; courses, materials and jobs belong to a user; `GET /v1/me`. (`src/api/security.py`, done 2026-12-24; still to test against a real Supabase project)
- [x] Stage 3: model catalogue (`MODELS` in `config.py`), credit ledger, hold then charge per request, daily upload limit. (`src/services/credits.py`, done 2026-12-24; still to test with a real OpenRouter key)
- [x] Stage 4: academic-only chatbot with streaming, course material optional; gatekeeper model + tutor prompt + rate limits. (`src/services/chat.py`, `src/services/academic.py`, done 2026-12-24)
- [ ] With a real OpenRouter key: run `scripts/check_academic_filter.py`, try every model once, tune `CHAT_MIN_RELEVANCE`.
- [x] Stage 5: Stripe credit packs; credit added only by verified webhook; refunds and disputes take credits back. (`src/services/payments.py`, done 2026-12-24)
- [ ] Decide real pack prices (`CREDIT_PACKS` in `config.py` holds placeholders) and test with a Stripe test-mode account.
- [ ] Stage 6: before launch: Postgres, production keys, pinned versions, provider terms, tax, GDPR (deletion, export, data stored outside the EU/UK), refunds.
- [x] Chat reply and its charge are saved in one transaction, so a crash can't charge a student for a lost reply. (`settle_hold` in `src/storage.py`, 2026-12-26)
- [x] Course filter: requests inside a course must be connected to it, in chat, `ask`, `problems` and `recap`. (`src/services/academic.py`, done 2026-12-28; accuracy not measured yet, needs a real key)
- [x] Birth date (`PATCH /v1/me`) and 18+ limit on Gemini. (`src/services/accounts.py`, done 2026-12-28)
- [ ] Before launch: get Google's written answer on offering Gemini in an app that under-18s use. Its terms cover the whole app, not only the user. If the answer is no, remove `gemini` from `MODELS`.
- [x] Birth date required before anything except `/v1/me` works. (`current_user` in `src/api/security.py`, done 2026-12-28)
- [ ] Before launch: delete the account of anyone refused for being under 14 (their email stays in our database and Supabase today), and stop them simply trying another date.
- [ ] Before launch: handle parental consent for 14 and 15-year-olds in EU countries that need it.
- [ ] Links as sources: fetching web pages needs its own security checks.
- [ ] After launch, only when a second server copy is needed: **run more than one copy safely.** Today startup (`init_db`) cancels all unfinished work, including another copy's. Until this is done: one copy only, no `--workers 2`, and the host must stop the old version before starting the new one.
  1. Shared Postgres and shared file storage first (Stage 6).
  2. Label each upload, chat reply and credit hold with its owner copy **and attempt** (a retried chat message reuses the same row, so a slow old attempt could overwrite the new one).
  3. Heartbeat: the owner updates a "still alive" time every few seconds.
  4. Cleanup cancels only work whose heartbeat stopped a while ago (e.g. 2 minutes), and runs regularly, not only at startup.
  5. Only the first of "finished" and "cancelled" succeeds. Credit holds already work this way (UNIQUE ledger rule); chat replies and uploads don't yet.
  6. Test with two copies: restart one while the other uploads (upload carries on); kill the working one (job fails after the timeout, credits come back).
  7. If uploads get heavy: a job queue with separate workers. Chat replies still need steps 2 to 5.
- [ ] Stage 7: iOS/Android after the web launch; check in-app purchase rules.

### Phase 0: Setup that works on any OS
The team is mixed: the backend owner is on Linux, the frontend developer on Windows, and production servers run Linux. This phase makes the developer/server environment OS-neutral. It is not about what students use. Follow the **Team conventions** section below.
- [x] Add `.gitattributes` (LF everywhere, CRLF only for `.ps1`/`.bat`) and convert all text files to LF in **one separate commit**. (done 2026-12-20)
- [x] Add `.env.example` listing every variable with no real values. (done 2026-12-20)
- [x] Find `xelatex` and `pandoc` with `shutil.which()`, with optional `XELATEX_PATH` / `PANDOC_PATH` in `.env`, instead of the hardcoded Windows MiKTeX path in `main.py` (`save_recap_pdf`). (done 2026-12-20)
- [x] Add `Dockerfile` + `docker-compose.yml` (Python, Tesseract, Pandoc, LaTeX). Runs the API by default; CLI via `docker compose run --rm examhelper python main.py`. (done 2026-12-20)
- [x] Rewrite README setup as three paths: Docker (recommended), Linux, Windows. (done 2026-12-20)
- [ ] Create venv (or use Docker), install requirements, create `.env` from `.env.example` (Gemini, Cohere, Pinecone keys).
- [ ] Without Docker: install Tesseract and Pandoc + a LaTeX engine (Linux: `apt`; Windows: installers).
- [ ] Check whether the Pinecone index still exists; re-ingest if not.
- [ ] Commit the multi-provider LLM change.
- [ ] Repo hygiene: the textbook PDF and WhatsApp image are in git history. Remove them from history if the GitHub repo is public (copyright).

### Phase 1: HTTP API (unblocks frontend)
- [x] Add **FastAPI** + `uvicorn`. FastAPI auto-generates interactive API docs at `/docs`: this is the main thing to hand the frontend developer. (done 2026-12-20)
- [x] Endpoints: health, courses (CRUD), materials (upload/list/get/delete), jobs, ask, problems, recap. See `src/api/routes.py` and `/docs`. (done 2026-12-20)
- [x] Create Cohere, Pinecone and BM25 clients once at startup, not per request. (done 2026-12-20)
- [x] Ingestion becomes a **background job**: upload returns a `job_id` immediately; frontend polls job status. (Ingestion can take minutes because of rate-limit pauses.) (done 2026-12-20)
- [x] CORS configured for the frontend's domain. (done 2026-12-20)
- [x] Consistent error format: `{"error": {"code": "...", "message": "..."}}`. (done 2026-12-20)
- [x] Stream answers token by token (Server-Sent Events). Chatbot only. (done 2026-12-24)
- [ ] Recap PDF over the API (`pdfUrl` field added to the recap response; today only the CLI makes PDFs).
- [ ] Structured problems (`problems: [{question, solution}]` added next to `markdown`), e.g. via JSON output mode.
- [ ] **Pin dependency versions** (`requirements.txt` is unpinned; Pinecone jumped to v11 with API changes, found 2026-12-20). Use a lock file or `==` pins.
- [ ] Background jobs run inside the API process: fine for now, but a restart fails running jobs (they're marked failed on startup). Move to a real queue if uploads get heavy.
- [x] Design the API for **both web and mobile**: plain JSON, camelCase, `Authorization: Bearer` header, JPG/PNG uploads (camera photos), paginated lists. (done 2026-12-20)
- [x] Version the API (`/v1/...`): old app versions stay installed on phones, so breaking changes need a new version. (done 2026-12-20)

### Phase 2: Multiple users and courses
- [ ] Auth (recommended: Supabase Auth; the frontend gets a login UI almost for free and the backend verifies the JWT).
- [ ] Data model: `user -> course (name, exam_date) -> materials`. Courses and materials exist (SQLite, `src/storage.py`); the `user` level comes with auth.
- [x] Isolate vectors per user/course (Pinecone **namespace** per course, or a metadata filter). (done 2026-12-20)
- [x] Fix vector IDs: API uses `{material_id}_p{page}_c{chunk}` inside a per-course namespace, so same-named files never collide and a material's vectors can be deleted by prefix. (done 2026-12-20)
- [ ] Move `src/storage.py` from SQLite to Postgres (Supabase). All SQL lives in that one file.
- [ ] Store original uploads in Supabase Storage (today: `data/uploads/` on the server's disk) so material can be re-processed.
- [x] Delete material / delete course (also deletes its vectors). (done 2026-12-20)

### Phase 3: Use the material types properly
- [ ] Replace binary `normal/exam_hint` with material types: `textbook`, `notes`, `slides`, `lecture`, `past_questions`, `demo_questions`, `teacher_hints`.
- [ ] Weight past/demo questions and teacher hints in retrieval for `ask`, `problems`, `recap` (today only `status` uses the filter).
- [ ] `problems`: model questions on the style of the student's past papers when available.
- [x] Fix bug: `generate_problems` never sends the topic to the LLM. (done 2026-12-20)
- [x] Prompts suit every level from age 14 to PhD, not only MSc CSE. (done 2026-12-28)
- [ ] `status`: stop hardcoding the query "probability distribution".

### Phase 4: The core feature: "What do I study?"
This is what the product promises and nothing does it yet. All current commands assume the student already knows the topic.
- [ ] **Topic map:** extract the topic list (chapters/sections) from the uploaded material.
- [ ] **Importance score per topic:** how often it appears in past/demo questions and teacher hints, how much marks it carried, how much material covers it.
- [ ] **Study plan:** given exam date (or hours left) and hours per day, produce an ordered plan: highest value first, with time estimates, and a "night before" emergency mode (only the top topics plus a recap sheet).
- [ ] Each plan item links to actions: recap, practice problems, ask.
- [ ] Optional: progress tracking (student marks topics done; plan re-balances).

### Phase 5: Better input handling
- [ ] Scanned PDFs: pages with no text layer are silently skipped today. Send them to a vision-capable model (Gemini reads images/PDFs) instead of dropping them.
- [ ] Handwriting: Tesseract is weak; use the vision model for photos of notes.
- [ ] Slides (`.pptx`) and Word (`.docx`) loaders.
- [ ] Open question: are "lectures" slides, or audio/video recordings? Recordings need transcription (Gemini and Groq Whisper have free tiers).

### Phase 6: Per-user model choice and free-only stack
- [ ] Model choice per user (stored in settings) instead of one global `.env`. User-supplied keys must be **encrypted at rest** and never sent back to the frontend or logged.
- [ ] Optional free-only stack: replace Cohere (trial key, not for commercial use) with free embeddings/rerank (local `bge` models, Gemini embeddings, or OpenRouter's free Nemotron embed/rerank). Changing embedding model means re-ingesting everything.
- [ ] Optional: replace Pinecone with Supabase `pgvector` (one less service; verify pgvector + hybrid search fit first).

### Phase 7: Hosting (see **Hosting decision** below)
- [ ] Dockerfile for the backend.
- [ ] Deploy backend, set secrets in the host's dashboard.
- [ ] Frontend deployed separately; points at backend URL.
- [ ] Basic monitoring: health endpoint, request logs.

### Phase 8: Quality
- [ ] Tests: unit tests for chunking/ID/scaling logic; mocked tests for LLM/retrieval; one end-to-end smoke test.
- [ ] Usage limits per user (protect your own free quotas when users don't bring a key).
- [ ] **CI with GitHub Actions:** run the tests on Linux and Windows on every push, so nobody breaks the other OS without noticing.

---

## Team conventions

Agreed rules for everyone working on the repo, so mixed Linux/Windows development doesn't cause surprises.
- **Line endings:** LF, enforced by `.gitattributes`. Don't fight it in your editor settings.
- **Filenames:** lowercase (Linux treats `Notes.py` and `notes.py` as different files; Windows doesn't).
- **Paths:** never hardcode machine-specific paths. Use `pathlib`, `shutil.which()`, or a variable in `.env`.
- **Secrets:** only in `.env` (never committed). Never in code, commit messages, or frontend env vars (those are visible to users). New variables go into `.env.example` too.
- **Setup:** every setup step must work on Linux and Windows, or through Docker. Docker is the recommended path.
- **Commits:** the project owner commits; Claude suggests commit messages but never commits.
- **Frontend:** the frontend designer owns it, including `demo/`. Claude changes the frontend only when the project owner agrees, never on the designer's `frontend-demo` branch, and otherwise writes down what the frontend needs.

---

## Hosting decision

### Do we need n8n?
Probably **not as the backend**. The backend is already Python; FastAPI exposes it directly and gives the frontend auto-generated docs. n8n would add a second system the frontend has to call through webhooks, and long ingestion jobs fit poorly there.

Facts about n8n:
- **Self-hosted n8n (Community edition) is free.** Only n8n Cloud is paid. You can run it free on any free VM.
- Its license (Sustainable Use License) is not standard open source. Using it to power a product for outside users may fall under their separate "embed/OEM" terms. **Read the license before relying on it for the product.**
- Good later use: side automations (email reminders before an exam, admin notifications).

### Free hosting options (checked 2026-12-20)

| Option | What you get free | Fit for this backend |
|---|---|---|
| **Render** (free web service) | 0.1 CPU, 512 MB RAM, 750 h/month. Sleeps after 15 min idle (~1 min wake-up). No persistent disk. Free Postgres deleted after 30 days. | OK for **demos/testing**. Tight on RAM (BM25 + PyMuPDF); long ingestion jobs may be killed on spin-down. |
| **Oracle Cloud Always Free** | A full VM (historically up to 4 ARM cores / 24 GB RAM). Card needed for signup. *Could not verify current terms today.* | **Best free option for real use**: always on, enough RAM, can also run n8n, Tesseract, Pandoc. You manage the server yourself (good fullstack learning). |
| **Google Cloud Run** | 2M requests, 180K vCPU-s, 360K GiB-s per month. Requests up to 60 min. **Requires a billing account** (card). | Good if you accept linking a card; scales to zero. |
| **Supabase** (free) | Postgres 500 MB, Storage 1 GB (50 MB/file), Auth 50K monthly users, 2 projects. **Pauses after 1 week idle.** | Not a Python host, but covers **auth, database, file storage** for both frontend and backend. |
| **Vercel / Netlify / Cloudflare Pages** | Free static/frontend hosting. | For the **frontend**, not this backend. |
| Hugging Face Spaces | Docker Spaces now **require a paid plan**. | Ruled out. |
| Koyeb, Railway, Fly.io | No meaningful free compute tier anymore. | Ruled out. |

### Recommendation
- **Now (testing):** run locally; share with the frontend dev using a tunnel (e.g. Cloudflare Tunnel) or deploy to Render free.
- **Launch (free):** backend on an **Oracle Always Free VM** (Docker), **Supabase** for auth/DB/storage, frontend on **Vercel or Netlify**.
- **If it grows:** Cloud Run or a small paid VM.

---

## API contract draft (to discuss with the frontend developer)

All JSON. Auth via `Authorization: Bearer <token>` header (token from Supabase Auth).

| Method & path | Body | Returns |
|---|---|---|
| `GET /health` | | `{"status": "ok"}` |
| `POST /courses` | `{name, exam_date}` | course |
| `GET /courses` | | list of courses |
| `POST /courses/{id}/materials` | multipart file + `type` | `{material_id, job_id}` |
| `GET /jobs/{job_id}` | | `{status: queued/running/done/failed, progress, error}` |
| `GET /courses/{id}/materials` | | list of materials with type and status |
| `DELETE /materials/{id}` | | 204 |
| `POST /courses/{id}/ask` | `{question}` | `{answer, sources: [{file, page}]}` |
| `POST /courses/{id}/problems` | `{topic, n}` | `{problems: [{question, solution}]}` |
| `POST /courses/{id}/recap` | `{topic}` | `{markdown, pdf_url}` |
| `GET /courses/{id}/topics` | | topic map with importance scores |
| `POST /courses/{id}/plan` | `{hours_per_day, mode: normal/night_before}` | ordered plan items |
| `GET /settings/llm` / `PUT /settings/llm` | `{provider, model, api_key?}` | settings (key never returned) |

Return **structured JSON** (lists of problems, sources) rather than one big text blob, so the frontend can lay it out. Answers can include Markdown and LaTeX math; the frontend needs a Markdown + math renderer (e.g. KaTeX).

---

## Working with the frontend developer

### What to hand them
1. The running API's `/docs` page (FastAPI generates it, with a "Try it out" button).
2. The API contract table above, plus example responses.
3. A test account and the backend URL.
4. Known slow operations (ingestion, plan generation) and how to show progress.

### Questions to ask them
- Web and mobile from **one codebase** (React Native/Expo, Flutter), or separate web (React/Next.js) and mobile apps?
- Mobile: camera upload of notes, offline access to recaps/plans, push notifications (e.g. "exam in 2 days")?
- Will they use Supabase Auth on the frontend, or want the backend to handle login?
- Do they want answers streamed (typing effect) or returned whole?
- How do they want errors and loading states reported?
- How will they render Markdown and math?
- Where will they deploy (Vercel/Netlify)? What domain? (Needed for CORS.)
- What screens do they imagine? (Upload, course dashboard, study plan, chat, practice, recap.)
- How will they reach the API while developing: the deployed URL, a tunnel to the backend owner's laptop (e.g. Cloudflare Tunnel), or running it locally with Docker?
- Building the **iPhone** app needs a Mac or a cloud build service (e.g. Expo EAS). Do they have one?

### Frontend primer (for the backend owner)
| Term | Meaning |
|---|---|
| **React / Vue / Svelte** | Libraries for building the UI out of reusable pieces ("components"). React is the most common. |
| **Next.js** | A framework on top of React that adds routing, server rendering and simple deployment (Vercel). |
| **Component** | A reusable UI piece (a button, an upload box, a chat message). |
| **State** | Data the UI is currently showing or editing (the uploaded file list, the current answer). |
| **SPA** | Single-page app: the page loads once, then talks to your API with `fetch` in the background. |
| **SSR** | Server-side rendering: the page HTML is built on a server before reaching the browser. |
| **fetch / axios** | How the frontend calls your API. |
| **CORS** | Browser security rule: your API must explicitly allow the frontend's domain, or the browser blocks the call. Configure on the backend. |
| **JWT** | A signed token proving who the user is; sent in the `Authorization` header; your backend verifies it. |
| **Env vars (frontend)** | Config like the API URL. Anything in frontend env vars is **visible to users**: never put secret keys there. |
| **Build / bundle** | Turning the frontend source into static files the browser can load. |
| **SSE / streaming** | Sending a response bit by bit so text appears as it is generated. |
| **React Native / Expo** | Build iOS and Android apps with React and JavaScript; Expo makes setup and builds easier. Lets one team share code between web and mobile. |
| **Flutter** | Google's toolkit for iOS, Android and web from one codebase, in the Dart language. |
| **App store release** | Mobile apps go through Google Play / Apple App Store review; updates are not instant like on the web. Apple's developer account is paid. |
| **Push notifications** | Messages sent to the phone even when the app is closed (Firebase Cloud Messaging / Expo Notifications). |
| **Tailwind / component libraries** | Styling tools (Tailwind, shadcn/ui, MUI) for making it look good fast. |

### Fullstack learning path (suggested)
1. HTTP basics: methods, status codes, headers, JSON. (You'll learn this building the FastAPI layer.)
2. JavaScript/TypeScript basics, then React fundamentals (components, props, state, effects).
3. Build one tiny page yourself that calls `/health` and `/ask`. That alone covers most of what the frontend dev does day to day.
4. Auth flow end to end (Supabase login in the frontend, JWT check in FastAPI).
5. Deploying both halves and connecting them (CORS, env vars, domains).

---

## Decisions log
- 2026-03: RAG pipeline with Cohere (embed + rerank) and Pinecone hybrid index.
- 2026-12-20: Generation made provider-agnostic; **Gemini (`gemini-3.8-flash`) is the default** for free use and testing; users may choose other providers or bring paid keys.
- 2026-12-20: Leaning towards **FastAPI instead of n8n** for the backend API. Hosting not yet decided (see recommendation).
- 2026-12-20: Clients will be a **web app and a smartphone app**, sharing one backend API.
- 2026-12-20: Mixed-OS team (Linux + Windows): LF line endings, Docker as the recommended setup, OS-neutral code (see Team conventions).
- 2026-12-20: **API v1 built with FastAPI.** Conventions: `/v1` prefix, camelCase JSON, one error shape `{error: {code, message, details}}`, paginated lists `{data, pagination}`, uploads return 202 + `jobId`, one Pinecone namespace per course. Optional shared `APP_API_KEY` until Phase 2 auth.
- 2026-12-20: API records in **SQLite for now** (`data/app.db`), to move to Postgres with auth.
- 2026-12-24: **Paid service:** students buy prepaid credits from us and choose a model; we hold one OpenRouter key. Markets: Australia, UK, USA, EU. Stripe for payments, Supabase Auth for login, web app before mobile. Chat is academic only and works without uploads. English only at launch (the Cohere models are English-only).
- 2026-12-24: Shared `APP_API_KEY` removed; every request except health needs a user token.
- 2026-12-24: The API reaches all models through OpenRouter; `LLM_PROVIDER` now only affects the CLI. 1 credit = US$0.001 retail, charge = real cost x `CREDIT_MARKUP` (1.5 is a placeholder), rounded up.
- 2026-12-26: **Data region: Australia for now** (Supabase Sydney, `ap-southeast-2`). Still changeable until the production Supabase project is created; the region is fixed after that. Pinecone has no Australian region, so its index goes in **Singapore** (`PINECONE_REGION = ap-southeast-1`). That needs a paid Pinecone plan (free is `us-east-1` only), and an existing index can't be moved.
- 2026-12-28: **Students from age 14 to PhD.** Gemini only for students aged 18 or over; a birth date is required before using the app.
- 2026-12-28: Inside a course, questions must be connected to that course; general chats accept any academic subject. Unclear cases are allowed.
- Pending: frontend stack (after discussion with frontend developer).
