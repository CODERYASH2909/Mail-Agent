# Mail Agent

**An agentic AI morning briefing for Gmail and Google Calendar - Python, LangGraph and PyTorch.**

Every morning Mail Agent reads your inbox and calendar, has a team of cooperating AI agents classify and summarise each email, and delivers one structured briefing: today's schedule, an executive overview, what needs *you*, what you are *waiting on others* for, what is worth reading, and what was skipped. Proposed replies open as pre-filled drafts - Mail Agent never sends anything on your behalf except the briefing to yourself.

Mail Agent is the project name used throughout this repository. It builds on and re-implements an open-source Google Apps Script project, alongside a web UI, database, LangGraph multi-agent workflow, PyTorch triage model, Docker packaging and Google Cloud Run deployment. The original project's required attribution is documented in [Origin and attribution](#origin-and-attribution).

> **Project naming note.** The product and repository are named **Mail Agent**. A few legacy technical identifiers (the `aurora` CSRF header value, database/container names, `Aurora/Skipped` Gmail label, and `aurora.test.js` test filename) are retained exactly because they are still used by the current code. Renaming those identifiers in this README alone would make the setup and workflow instructions inaccurate. The original project's name is retained only where needed for technical compatibility and attribution.

> **Honesty note - what has and has not been verified.** See [Testing](#13-testing-and-validation) for exact numbers. In short: all logic, the HTTP API, the database layer, the LangGraph workflow, the PyTorch pipeline and the browser UI were tested automatically (129 tests, 95 % line coverage, plus a Chromium run of the real UI). **Not** verified in this repository's development environment: live calls to Google (OAuth, Gmail, Calendar) and to the LLM providers (those are tested against recorded-shape HTTP doubles), `docker build`, and the Cloud Run script. Expect to do a first real-account smoke test yourself.

---

## Two editions in one repository

| | **Python edition** (`app/`) | **Google Apps Script edition** (`appsscript/`) |
|---|---|---|
| What it is | Web app: FastAPI + LangGraph + PyTorch + database + UI | The original script project, with the same bug fixes and the critic → repair loop |
| Deploy with | `uvicorn`, Docker, or Cloud Run (sections 12 and 14) | The Apps Script editor or `clasp` ([section 18](#18-apps-script-edition-deploy-on-google-apps-script)) |
| Hosting needed | Yes (your machine, a server, or Cloud Run) | **None** - runs inside your Google account |
| Users | Many | One (you) |
| Extras | Web dashboard, run history, local PyTorch triage, parallel analysis | Gmail-only; sequential; no ML |
| Tests | 129 (pytest) + browser check | 29 (Node, `node --test`) |

The two are **independent code bases** with the same design: Apps Script can only run JavaScript, so the Python code cannot run there. Use whichever fits; you do not need both.

---

## Table of contents

1. [Project overview](#1-project-overview)
2. [Features and functionality](#2-features-and-functionality)
3. [Technology stack](#3-technology-stack)
4. [System architecture and design](#4-system-architecture-and-design)
5. [Multi-agent architecture](#5-multi-agent-architecture)
6. [Complete system workflow](#6-complete-system-workflow)
7. [Machine-learning workflow (local triage model)](#7-machine-learning-workflow-local-triage-model)
8. [PyTorch implementation](#8-pytorch-implementation)
9. [Database design](#9-database-design)
10. [API documentation](#10-api-documentation)
11. [Project folder structure](#11-project-folder-structure)
12. [Installation and execution](#12-installation-and-execution)
13. [Testing and validation](#13-testing-and-validation)
14. [Deployment (Docker and Google Cloud Run)](#14-deployment-docker-and-google-cloud-run)
15. [Security and limitations](#15-security-and-limitations)
16. [Future enhancements](#16-future-enhancements)
17. [What changed from the JavaScript version](#17-what-changed-from-the-javascript-version)
18. [Apps Script edition: deploy on Google Apps Script](#18-apps-script-edition-deploy-on-google-apps-script)
19. [Origin and attribution](#origin-and-attribution)

---

## 1. Project overview

**Problem.** An inbox mixes mail that needs a decision with newsletters, notifications, and requests you already delegated. Reading all of it every morning is slow, and naive "needs a reply" filters tell you to do things you have already asked someone else to do.

**Solution.** Mail Agent runs once a day per user and:

1. collects every inbox thread that arrived since the last *successful* briefing,
2. optionally filters obvious newsletters locally with a small PyTorch model (saving LLM calls),
3. has an LLM analyst agent classify each remaining email - together with your recent sent mail, so it can tell *who owes the next step*,
4. has a summariser agent write the executive overview using the calendar,
5. has a critic agent review the result and send failures back for a repair attempt,
6. e-mails the finished briefing to you and records everything in a database.

**Objectives**

| Objective | How it is met |
|---|---|
| Never miss an email | A per-user watermark (`last_run_epoch`) advances only after the briefing was delivered *and* stored |
| Never nag about delegated work | Ownership rules in the prompt, plus a deterministic override when you wrote the latest message |
| Provider independence | Claude, OpenAI, Gemini and Grok behind one `LLMClient` |
| Predictable cost and speed | Bounded workers + a shared rate limiter, per-email token caps, optional local pre-filter |
| Safe by default | Encrypted secrets, sandboxed rendering, CSRF guard, strict CSP, opt-in data collection |
| Self-hostable | One container; SQLite by default, external database optional |

**Real-world applications.** Personal or executive inbox triage; a template for agentic back-office workflows (collect → classify → synthesise → review → deliver); a reference for LangGraph-orchestrated agents with a learned local component.

---

## 2. Features and functionality

| # | Feature | Purpose | Module |
|---|---|---|---|
| 1 | **Google sign-in (OAuth 2.0 + PKCE)** | Per-user access to Gmail and Calendar; tokens stored encrypted | `google/auth.py`, `api/auth.py` |
| 2 | **Incremental inbox scan** | Scans from the last successful run (`after:<epoch>`), capped by *max lookback* (default 96 h); first run uses *first-run lookback* (default 20 h) | `agents/window.py` |
| 3 | **Thread parsing** | Latest message + up to 5 prior messages as condensed context; plain-text body (HTML stripped), truncated to *body characters* (default 2000); drafts ignored | `google/gmail.py` |
| 4 | **Recipient-role inference** | `direct`, `cc`, `group`, `self`, `sent`, `unknown` - exact address matching | `google/gmail.py` |
| 5 | **Sent-mail context** | Your recent sent mail (default 5 days, max 40) lets the model detect delegation and already-handled items | `google/gmail.py`, `agents/prompts.py` |
| 6 | **Three-way classification** | `action` / `fyi` (finance, team, system, other) / `skip` (newsletter, promo, notification, system, other) | `agents/analyst.py` |
| 7 | **Ownership tracking** | `you` / `someone_else` / `unclear`; delegated items go to *Waiting on Others* with who owes it; no reply is proposed for them | `agents/analyst.py` |
| 8 | **Proposed replies** | 1-3 sentence draft in the email's language and tone, as a pre-filled `mailto:` link | `agents/prompts.py`, `briefing/render.py` |
| 9 | **Priority contacts** | Exact addresses or `@domain` entries are analysed and listed first; never auto-skipped by the local model | `agents/graph.py` |
| 10 | **Calendar schedule** | Today's remaining events from the primary calendar, with Meet links | `google/calendar.py` |
| 11 | **Executive overview** | Second LLM call across all analyses + calendar + sent mail | `agents/summarizer.py` |
| 12 | **Critic and repair loop** | Rule-based review; failed or malformed analyses are re-run once with a stricter, deterministic prompt, then the overview is regenerated | `agents/critic.py`, `agents/graph.py` |
| 13 | **Local PyTorch triage** *(optional)* | Small neural network learns from the LLM's own labels and skips emails it is very sure are skippable | `ml/` |
| 14 | **Parallel analysis with rate limiting** | Thread pool (default 4 workers) behind one thread-safe rate limiter (Gemini 7 req/min, others 300) | `llm/client.py` |
| 15 | **Retries for every provider** | 429/5xx/network errors with back-off (Gemini keeps the original 15/30/60 s), `Retry-After` honoured | `llm/client.py` |
| 16 | **Mail Agent skipped-mail labelling** (legacy Gmail label: `Aurora/Skipped`) | Applied to skipped threads (never to ones that failed analysis) | `google/gmail.py` |
| 17 | **HTML + plain-text briefing** | Newspaper-style inline-CSS e-mail; everything escaped | `briefing/render.py` |
| 18 | **Three run modes** | *Run now* (full, sends), *Test* (last 4 h, max 5, sends), *Preview* (same window, sends nothing, labels nothing) | `agents/graph.py` |
| 19 | **Live agent trace** | The UI shows each agent step while the run executes | `services/runner.py`, `static/` |
| 20 | **Scheduling** | Hourly cron call decides per user (own time zone, chosen hour, 3-hour catch-up, once per day) | `services/scheduler.py` |
| 21 | **Web UI** | Dashboard, history, settings, local-model tab, account; light/dark, responsive | `app/static/` |
| 22 | **Optional Augur status block** | Renders a health digest from an Augur forecaster endpoint (author-specific; inert unless configured) | `briefing/augur.py` |
| 23 | **Self-service data deletion** | Disconnect, revoke Google token, delete all stored data | `api/routes.py` |

---

## 3. Technology stack

| Technology | Where it is used | Why it was chosen | Role in the project |
|---|---|---|---|
| **Python 3.12** | Entire backend | Mature ecosystem for APIs, ML and agents; one language for all layers | Application language |
| **LangGraph 1.3** | `agents/graph.py` | Explicit state machine with conditional edges and loops - exactly what a "critic sends work back" workflow needs; the graph is inspectable and testable | **Agent orchestration** |
| **LLMs (Claude, OpenAI, Gemini, Grok)** | `llm/` | Classification, summarisation and reply drafting are language tasks; four providers avoid lock-in and Gemini has a free tier | The analysts' "brains" (remote inference only) |
| **PyTorch 2.x (CPU)** | `ml/` | Real neural network with `EmbeddingBag`, `DataLoader`, backprop; tiny, so CPU is sufficient | **Local triage classifier** (optional) |
| **FastAPI** | `main.py`, `api/` | Typed, validated JSON API with automatic OpenAPI docs | **Backend API** |
| **Pydantic v2 / pydantic-settings** | `schemas.py`, `config.py` | Input validation and typed configuration from environment | Request validation, settings |
| **SQLAlchemy 2** | `db.py`, `models.py` | Portable ORM; SQLite for zero-setup, PostgreSQL possible | **Persistence** (users, runs, analyses, briefings, models) |
| **SQLite** (default) | Local / single-container | No server to run | Default database |
| **PostgreSQL** (optional) | `requirements-postgres.txt` | Durable storage on stateless hosts such as Cloud Run | Optional database - *not covered by the test-suite* |
| **Google API client + google-auth-oauthlib** | `google/` | Official Gmail/Calendar REST clients and OAuth flow | Data access and sign-in |
| **httpx** | `llm/`, `google/auth.py`, `briefing/augur.py` | Modern HTTP client with a mock transport used by the tests | LLM and misc. HTTP calls |
| **cryptography (Fernet)** | `security.py` | Authenticated encryption for tokens and API keys at rest | Secret storage |
| **Vanilla JavaScript + CSS** | `app/static/` | No build step, no dependencies, CSP-friendly | **Frontend** |
| **Uvicorn** | Container entry point | ASGI server | Serves the app |
| **Docker** | `Dockerfile`, `docker-compose.yml` | Reproducible runtime | Packaging |
| **Google Cloud Run + Cloud Scheduler + Secret Manager** | `deploy/` | Serverless container hosting, scheduled calls, secret injection | Production deployment |
| **pytest, pytest-cov, Playwright (optional)** | `tests/` | Unit, integration and browser tests | Quality assurance |

**Technologies deliberately not used** (they would not fit the problem): **Scikit-learn** (the one learned model is a PyTorch network), **Pandas/NumPy** (no tabular analytics - plain Python structures suffice; NumPy is only a PyTorch dependency), **Streamlit/Gradio** (a custom UI was needed for OAuth sessions and live run traces), **MLflow** (training produces one tiny model per user; its metrics are stored in the database and shown in the UI instead of a separate tracking server).

---

## 4. System architecture and design

```mermaid
flowchart TB
    subgraph CLIENT["User interaction layer"]
        USER["User in a browser"]
        MAILBOX["Briefing e-mail in Gmail"]
    end

    subgraph FRONTEND["Frontend - static single-page app"]
        SPA["index.html, app.js, style.css"]
    end

    subgraph BACKEND["Backend API - FastAPI"]
        MW["Session, CSP and security-header middleware"]
        AUTHR["auth router: Google sign-in"]
        APIR["api router: settings, runs, ML, account"]
        CRONR["cron router: run-due"]
    end

    subgraph SERVICES["Service layer"]
        RUNNER["Runner: create run, execute, persist, watermark"]
        SCHED["Scheduler: who is due now"]
        SETS["Settings service"]
        MLS["ML service: collect, train, load"]
        FACT["Service factory"]
    end

    subgraph ORCH["Agent orchestration - LangGraph"]
        GRAPH["Compiled state graph"]
        subgraph AGENTS["Agents"]
            A1["Collector"]
            A2["Triage - PyTorch"]
            A3["Analyst"]
            A4["Summariser"]
            A5["Critic"]
            A6["Repair"]
            A7["Delivery"]
        end
    end

    subgraph ML["Machine learning engine - PyTorch"]
        FEAT["Hashed token features"]
        NET["TriageNet: EmbeddingBag + MLP"]
        TRAIN["Trainer: DataLoader, AdamW, backprop"]
    end

    subgraph DATA["Database and model storage"]
        DB[("SQL database: SQLite or PostgreSQL")]
        CKPT["Model checkpoints stored as BLOBs"]
    end

    subgraph EXT["External services"]
        GOOGLE["Google OAuth, Gmail API, Calendar API"]
        LLM["LLM provider: Claude, OpenAI, Gemini or Grok"]
        AUGUR["Augur status endpoint - optional"]
    end

    SCHEDULER_EXT["Cloud Scheduler or cron"]

    USER --> SPA
    SPA -->|"JSON over HTTPS plus CSRF header"| MW
    MW --> AUTHR
    MW --> APIR
    MW --> CRONR    SCHEDULER_EXT -->|"POST with secret header"| CRONR
    AUTHR <--> GOOGLE
    APIR --> SETS
    APIR --> RUNNER
    APIR --> MLS
    CRONR --> SCHED
    SCHED --> RUNNER
    RUNNER --> FACT
    FACT --> GRAPH
    GRAPH --> A1
    A1 --> A2
    A2 --> A3
    A3 --> A4
    A4 --> A5
    A5 --> A6
    A6 --> A5
    A5 --> A7
    A1 <--> GOOGLE
    A7 --> GOOGLE
    A3 --> LLM
    A4 --> LLM
    A6 --> LLM
    A7 --> AUGUR
    A2 --> NET
    NET --- FEAT
    MLS --> TRAIN
    TRAIN --> NET
    TRAIN --> CKPT
    CKPT --- DB
    RUNNER <--> DB
    SETS <--> DB
    MLS <--> DB
    GOOGLE -->|"sends briefing"| MAILBOX
    MAILBOX --> USER
```

### How the components communicate

| From → To | Mechanism | Data |
|---|---|---|
| Browser → FastAPI | HTTPS, JSON, session cookie, `X-Requested-With: aurora` on every state-changing call | Settings, run requests, ML actions |
| FastAPI → Google | OAuth 2.0 authorization-code flow with PKCE | Authorization code → refresh token (stored encrypted) |
| Cloud Scheduler → FastAPI | `POST /api/cron/run-due` with `X-Cron-Secret` | none |
| API → Runner | Direct call; a run executes in a background thread (or synchronously for cron) | `run_id` |
| Runner → LangGraph | `graph.stream(..., stream_mode="values")`; each new `trace` line becomes a stored, UI-visible event | Shared `BriefingState` |
| Agents → Gmail / Calendar | `googleapiclient` REST calls behind the `MailPort` / `CalendarPort` interfaces (`ports.py`) | Threads, events, the outgoing briefing |
| Agents → LLM | `LLMClient.complete()` → provider adapter → HTTPS POST (retrying, rate-limited) | Prompt in, text out |
| Triage agent → PyTorch | In-process `LocalTriage.decide(email)` | Feature tokens → class probabilities |
| Runner → Database | SQLAlchemy sessions | Run, analyses, briefing, watermark |
| Trainer → Database | `torch.save` into bytes → `TriageModel.checkpoint` | Weights, metrics, thresholds |

Design principles: **ports and adapters** (the graph depends only on `app/ports.py`, which is why it can be tested end-to-end without Google), **no hidden state** (watermark, runs and models live in the database), **fail soft** (a single failed email, label or Augur fetch never aborts a briefing), **deterministic guards around the model** (ownership override, reply suppression, local-model guards).

### Google Apps Script Edition — System Design (`appsscript/`)

For single-user, **$0 hosting**, the Apps Script edition runs the same agentic design natively inside Google's V8 runtime without FastAPI, Docker, or an external database:

```mermaid
flowchart TB
    TR["Daily Time-Based Trigger (runBriefing) or Manual (previewBriefing / testBriefing)"] --> MAIN["main.gs: executeBriefing(mode)"]
    MAIN --> CFG["config.gs + Script Properties (AI_PROVIDER, API keys, MAX_EMAILS=25)"]
    MAIN --> STATE["state.gs: LAST_RUN_EPOCH watermark"]
    MAIN --> GMAIL["gmail.gs: GmailApp.search (after:epoch in:inbox, sent context, ignore drafts)"]
    MAIN --> CAL["calendar.gs: CalendarApp today events + Meet links"]
    GMAIL --> AGENT["agent.gs: sequential analyzeAll -> generateOverallSummary -> reviewBriefing -> repair once"]
    CAL --> AGENT
    AGENT --> AI["ai.gs -> providers/*.gs (claude, gemini, openai, grok) via UrlFetchApp + fetchWithRetry"]
    AGENT --> BRIEF["briefing.gs + augur.gs: HTML + plain-text builder (mailto drafts, escaped URLs)"]
    BRIEF -->|"mode=preview"| DRAFT["GmailApp.createDraft (no labels, watermark untouched)"]
    BRIEF -->|"mode=full/test"| SEND["GmailApp.sendEmail + Aurora/Skipped label"]
    SEND -->|"mode=full only"| WM["Update LAST_RUN_EPOCH to run start"]
```

| Design dimension | Python edition (`app/`) | Apps Script edition (`appsscript/`) |
|---|---|---|
| **Runtime & hosting** | Python 3.12 / Uvicorn / Docker / Cloud Run | Google Apps Script V8 runtime (serverless, $0) |
| **Auth & permissions** | OAuth 2.0 + PKCE; encrypted refresh token in DB | Built-in script owner OAuth scopes (`appsscript.json`) |
| **Execution model** | `ThreadPoolExecutor` (up to 8 workers) + shared `RateLimiter` | Sequential loop with `Utilities.sleep(getCallDelay())` (8s for Gemini, 400ms others) |
| **Execution limits** | Configurable (`--timeout 3600` on Cloud Run) | ~6-minute Google Apps Script limit (`MAX_EMAILS` defaults to `25`) |
| **State & config** | SQLAlchemy (`users`, `user_settings`, `runs`, `email_analyses`, `briefings`, `triage_models`) | `PropertiesService.getScriptProperties()` (`LAST_RUN_EPOCH`, keys, overrides) |
| **Local ML triage** | Optional PyTorch `TriageNet` (`app/ml/`) | Not present (all emails go to the LLM) |

---

## 5. Multi-agent architecture

Mail Agent's agents are LangGraph nodes sharing a typed state (`BriefingState`). There is no general "agent framework" magic: each agent is a plain function with explicit inputs and outputs, and the LLM is called only where language understanding is needed.

```mermaid
flowchart LR
    START([start]) --> collector
    collector -->|"emails found"| triage
    collector -->|"inbox empty"| deliver
    triage --> analyst
    analyst --> summarizer
    summarizer --> critic
    critic -->|"issues and repair budget left"| repair
    repair --> critic
    critic -->|"clean, or budget spent"| deliver
    deliver --> END([end])
```

*This diagram is checked against the compiled graph by `tests/test_agents_graph.py::test_graph_topology_matches_documentation`.*

### Agent summary

| Agent (node) | Responsibility | Uses an LLM? | Code |
|---|---|---|---|
| **Collector** | Compute the scan window, fetch threads, calendar and sent mail, drop Mail Agent's own briefings, put priority senders first | No | `graph.py: collector` |
| **Triage (PyTorch)** | Skip e-mails a trained local model is very sure are skippable | No (local neural net) | `graph.py: triage`, `ml/triage.py` |
| **Analyst** | Classify and summarise each e-mail; decide ownership; draft replies | Yes (1 call per e-mail, parallel) | `agents/analyst.py` |
| **Summariser** | Write the 2-4 sentence executive overview | Yes (1 call) | `agents/summarizer.py` |
| **Critic** | Review output quality, fix what is safely fixable, list what must be retried | No (rules) | `agents/critic.py` |
| **Repair** | Re-run failed analyses with a strict prompt at temperature 0, regenerate the overview | Yes (only for failures) | `graph.py: repair` |
| **Delivery** | Render, label skipped threads, send the briefing, report the result | No | `graph.py: deliver` |

### Collector

| | |
|---|---|
| **Inputs** | `RunSettings` (mode, window limits, priority contacts, extra Gmail terms), the last-run watermark |
| **Outputs** | `window`, `emails`, `events`, `sent`, `run_epoch`; for an empty inbox also a ready-made overview |
| **Tools** | `MailPort.search_threads / count_threads / fetch_sent_context`, `CalendarPort.today_events` |
| **Decisions** | Full mode scans from the watermark (never beyond *max lookback*); test/preview use a fixed 4-hour window and at most 5 e-mails. Own briefings (sender is you and subject contains the agent name) are dropped. Priority senders sort first. If nothing is left it routes straight to Delivery with "N other e-mails arrived (promotions, notifications)". |

### Triage (PyTorch)

| | |
|---|---|
| **Inputs** | The collected e-mails; the user's active model checkpoint (if enabled) |
| **Outputs** | `local` (analyses created locally, `source="local_model"`), `pending` (e-mails still needing the LLM) |
| **Decision process** | A prediction is used **only if** the checkpoint passed its held-out precision check *and* the class is `skip` *and* confidence ≥ max(model threshold, user threshold) *and* no hard guard applies (priority sender; mail you wrote or sent to yourself). Otherwise the e-mail goes to the LLM. |

### Analyst

| | |
|---|---|
| **Inputs** | `EmailData`, recent `SentItem`s, persona name |
| **Outputs** | `EmailAnalysis`: category, summary, action items, proposed reply, skip reason, FYI category, owner, waiting-on |
| **Tools** | `LLMClient` (JSON mode where the provider supports it) |
| **Decision process** | The system prompt encodes the classification and ownership rules. Code then enforces what must not depend on the model: invalid enum values are coerced; **if you wrote the latest message (`role = sent`) the owner is forced to `someone_else`**; replies are kept only for `action` e-mails you own; delegated items get a `waiting_on` (inferred from the recipient if the model omitted it). API errors or unparseable output become a flagged *error* analysis rather than aborting the run. E-mail text is wrapped in delimiter tags, delimiter look-alikes are neutralised, and the prompt states that the content is untrusted data. |

```mermaid
flowchart TD
    A["E-mail plus context"] --> B{"Latest message written by the user?"}
    B -->|"yes"| C["owner = someone_else - forced in code"]
    B -->|"no"| D{"Model judges who owes the next step"}
    D -->|"user must act"| E["owner = you"]
    D -->|"delegated or promised by another person"| F["owner = someone_else, waitingOn = that person"]
    D -->|"cannot tell"| G["owner = unclear"]
    C --> H["proposed reply removed"]
    F --> H
    E --> I{"category is action?"}
    I -->|"yes"| J["proposed reply kept"]
    I -->|"no"| K["proposed reply removed"]
```

### Summariser

| | |
|---|---|
| **Inputs** | All analyses (grouped: action / waiting / FYI), today's events, sent-mail context |
| **Outputs** | `overview` text |
| **Decision process** | Prompted to name the 1-3 most important things, mention first meeting, amounts and deadlines, and phrase delegated items as what *others* owe. If the call fails it falls back to a count-based sentence. |

### Critic

| | |
|---|---|
| **Inputs** | `overview`, `analyses` |
| **Outputs** | A `Review`: issues, thread ids to retry, whether the overview is bad |
| **Decision process** | Flags a missing/too-short/JSON-contaminated overview; failed analyses (retryable); raw JSON leaking into a summary (the item is marked as failed and retried); strips code fences; enforces ownership coherence (delegated → no reply; self-owned → no `waiting_on`). It does **not** call an LLM: the checks are deterministic, cheap and reproducible. |

### Repair (the feedback loop)

If the critic reports retryable problems and `repair_attempts < max_repairs` (1), the graph routes to **Repair**, which re-analyses only the affected e-mails with `strict=True` (extra "valid JSON only" instruction, temperature 0), regenerates the overview if anything changed, increments the counter and returns to the **Critic**. When the budget is spent the briefing is delivered anyway: remaining failures appear in a *Could not analyze* section (never silently counted as "skipped"), and a bad overview is replaced by the count-based fallback.

### Delivery

Renders HTML and plain text, optionally fetches the Augur block, labels skipped threads with the legacy Gmail label (`Aurora/Skipped`; failed analyses are excluded), sends the briefing to the user, and records the Gmail message id. In *preview* mode it renders only.

---

## 6. Complete system workflow

### Step by step

1. **Trigger.** The user clicks *Run now / Test / Preview*, or Cloud Scheduler calls `POST /api/cron/run-due` hourly and the scheduler selects users whose local time is within 3 hours after their chosen hour and who have no scheduled run yet that day.
2. **Create the run.** `create_run` rejects a second concurrent run (409) and recovers runs stuck for over 2 hours. A `Run` row is stored as `queued`; the API answers `202` with the run id.
3. **Execute in the background.** The runner marks the run `running`, loads user, settings and credentials, and builds the services: refreshes the Google token (a revoked grant fails here with a clear message), resolves the API key (user key → server key), builds Gmail/Calendar/LLM clients and loads the local model if enabled.
4. **Collector** fetches threads (`after:<epoch> in:inbox [extra terms]`), calendar and sent context. Empty inbox → straight to step 10.
5. **Triage** (if the local model is active) removes e-mails it is confident can be skipped.
6. **Analyst** analyses the remaining e-mails in parallel (bounded by workers and the rate limiter).
7. **Summariser** writes the overview.
8. **Critic** reviews. Problems → **Repair** (steps 6-7 for the affected items only) → Critic again, at most once.
9. Loop exits to **Delivery**.
10. **Delivery** renders, labels, sends.
11. **Persist.** The runner stores one `EmailAnalysisRow` per e-mail, the `Briefing` (HTML, plain text, sent flag, Gmail message id), run statistics, and - only for a *full* run whose briefing was actually sent - advances `User.last_run_epoch` to the run's **start** time, in the same commit.
12. **Failure handling.** Any exception marks the run `failed` with a sanitised message; the watermark is untouched, so the next run re-covers the window. Each LangGraph step is appended to `Run.events`, which the UI polls every 1.5 s.
```mermaid
flowchart TD
    T(["Click or hourly cron"]) --> CR["Create Run - reject if one is active"]
    CR --> BG["Background thread: build services"]
    BG -->|"no key, revoked Google grant, ..."| FAILED
    BG --> C["Collector: window, threads, calendar, sent mail"]
    C --> E{"Any e-mails?"}
    E -->|"no"| D
    E -->|"yes"| TR["Triage: local PyTorch model skips obvious newsletters"]
    TR --> AN["Analyst: parallel LLM calls, rate limited"]
    AN --> SU["Summariser: executive overview"]
    SU --> CRI{"Critic review"}
    CRI -->|"issues and repair budget left"| RE["Repair: strict re-analysis, regenerate overview"]
    RE --> CRI
    CRI -->|"ok or budget spent"| D["Delivery: render, label skipped, send"]
    D -->|"send fails"| FAILED(["Run failed - watermark unchanged"])
    D --> P["Persist analyses and briefing, advance watermark"]
    P --> OK(["Run succeeded"])
```

```mermaid
sequenceDiagram
    participant UI as Browser
    participant API as FastAPI
    participant R as Runner thread
    participant G as LangGraph agents
    participant GO as Gmail and Calendar
    participant L as LLM provider
    participant DB as Database

    UI->>API: POST /api/runs
    API->>DB: insert Run (queued)
    API-->>UI: 202 run_id
    API->>R: start thread
    R->>DB: status running
    R->>G: stream(state)
    G->>GO: search threads, events, sent mail
    G->>L: analyse each e-mail, then overview
    G-->>R: state after each node
    R->>DB: append event (UI polls this)
    G->>GO: label skipped, send briefing
    R->>DB: analyses, briefing, watermark
    UI->>API: GET /api/runs/id (polling)
    API-->>UI: events and status
    UI->>API: GET /api/runs/id/briefing.html
    API-->>UI: sandboxed HTML
```

### LLM Model & Prompt-to-Briefing Inference Workflow (Detailed)

Both editions share the same structured LLM reasoning and verification workflow so model outputs stay reliable, safe against prompt injection, and coherent:

```mermaid
flowchart TD
    IN["EmailData + SentContext (last 5d, max 40)"] --> DEF["Defang closing tags: </email>, </thread_context>, </recent_sent_mail>"]
    DEF --> PR["Build strict JSON prompt + recipient role + thread context"]
    PR --> CALL["Provider call with rate limit & retry/backoff (429/5xx/network, Retry-After <= 90s)"]
    CALL -->|"HTTP 200"| PARSE["safeJsonParse: bare JSON -> fenced block -> first {...} object"]
    CALL -->|"retries exhausted / 4xx"| ERR["Flag error=true (never labeled Aurora/Skipped)"]
    PARSE -->|"unparseable"| ERR
    PARSE -->|"valid JSON"| GUARD["Deterministic guards: enum coercion, role=='sent' -> owner='someone_else', reply suppression"]
    ERR --> CRITIC["Critic (reviewBriefing / critic.py): check summary leaks, fences, ownership coherence"]
    GUARD --> CRITIC
    CRITIC -->|"retryable issues (1st pass)"| REPAIR["Repair pass: temperature=0 + strict JSON instruction"]
    REPAIR --> SUM["Regenerate Executive Overview (or count-based fallback)"]
    CRITIC -->|"clean"| SUM
```

1. **Untrusted input isolation**: Every email body (capped at `MAX_BODY_CHARS`, default `2000`), prior thread snippet (up to 5 earlier messages), and sent-mail snippet is passed through tag defanging (`</email>` → `<\/email>`, etc.) and enclosed in XML-style data tags declared untrusted in the system prompt.
2. **Provider request shaping**:
   - **Gemini**: Apps Script defaults to `gemini-3.5-flash-lite` (`appsscript/src/providers/gemini.gs`); Python defaults to `gemini-2.5-flash` (`app/llm/providers.py`). Keys are sent in the `x-goog-api-key` header (never in the URL) and redacted from error logs. For `gemini-2.5-flash`, `thinkingConfig: { thinkingBudget: 0 }` prevents reasoning tokens from truncating JSON; for `gemini-3.5-flash-lite`, `thinkingBudget` is omitted because Flash-Lite defaults to minimal thinking and rejects numeric `thinkingBudget`.
   - **Claude**: Default `claude-haiku-4-5`; newer models matching `CLAUDE_NO_TEMPERATURE` omit `temperature` to avoid HTTP 400.
   - **OpenAI / Grok**: `gpt-4o` (with `max_completion_tokens` handling for `o*`/`gpt-5*` models) and `grok-3`.
3. **Rate limiting & backoff**:
   - Retries on `{429, 500, 502, 503, 504, 529}` and network/transport errors, honoring `Retry-After` capped at `90s`. Gemini uses a longer backoff schedule `(15s, 30s, 60s)` and `8s` inter-call spacing (or `7 rpm` in Python's `RateLimiter`); other providers use `(2s, 6s, 15s)` and `400ms` / `300 rpm`.
4. **Post-inference deterministic guards**:
   - Invalid `category`, `fyiCategory`, or `owner` values coerce safely (`fyi` / `other` / `unclear`).
   - If the latest message was authored by the user (`recipientRole == "sent"`), `owner` is forced in code to `"someone_else"` regardless of model output.
   - `proposedReply` is stripped unless `category == "action"` and `owner != "someone_else"`.
5. **Critic & single repair round**:
   - Deterministic rules catch failed API calls, unparseable JSON, leaked `"category"` strings inside summaries, and code fences, then trigger one `strict=True` retry at `temperature=0`. Anything still failing after repair is rendered in *Could Not Analyze* rather than hidden as a skip.

---

## 7. Machine-learning workflow (local triage model)

Mail Agent's core analysis is *inference with hosted LLMs* - no model training is needed for that. The ML workflow below concerns the one learned component (in the Python edition), the optional local triage classifier (`TriageNet`), whose purpose is to cut cost and latency by skipping obvious newsletters without an API call.

```mermaid
flowchart LR
    A["LLM-labeled emails (opt-in feature_text)"] --> B["Clean: exclude errors & local predictions, deduplicate"]
    B --> C{"Count >= 150 and skip + other class?"}
    C -->|"no"| STOP["422 TrainingError"]
    C -->|"yes"| D["Stratified 80/20 split (seed=7)"]
    D --> E["Hashed crc32 tokens % 16384 (max 256 tokens)"]
    E --> F["Train TriageNet: class-weighted CrossEntropy + AdamW + early stopping"]
    F --> G["Calibrate threshold on val: smallest thr in 0.80..0.99 with >=97% skip precision"]
    G --> H{"val_skips >= 10 and precision >= 97%?"}
    H -->|"no"| UNSAFE["Store checkpoint with auto_skip_safe=False"]
    H -->|"yes"| SAFE["Store checkpoint with auto_skip_safe=True"]
    SAFE --> INF["Runtime triage: skip only if safe, conf >= max(model, user_thr), not priority/sent/self"]
```

| Stage | What happens | Code |
|---|---|---|
| **Dataset ingestion** | While *Store tokenised features* is on, every successful LLM analysis stores its label (`action`/`fyi`/`skip`) and a **feature string** (`sd:<domain>`, `se:<email>`, `role:<role>`, `unsub:0\|1`, `thread:0\|1`, up to 24 `s:<word>` subject tokens, and up to 90 words from `body[:600]`) - never the raw body | `services/runner.py`, `ml/features.py` |
| **Exploratory analysis** | The UI shows example count (need `MIN_EXAMPLES = 150`), and after training the per-class precision/recall/support | `services/ml_service.py`, UI *Local model* tab |
| **Data cleaning** | Failed analyses and local-model decisions are excluded (no label feedback loops); exact duplicate `(feature_text, label)` pairs are removed | `ml_service.collect_examples` |
| **Feature engineering** | Regex `\w{2,}` tokenization, capped at `MAX_TOKENS = 256`, hashed via `zlib.crc32(tok) % 16384` (stable across processes, no vocabulary file needed) | `ml/features.py` |
| **Algorithm selection** | `EmbeddingBag(16384, 32, mode="mean")` → `Linear(32, 64)` → `ReLU` → `Dropout(0.3)` → `Linear(64, 3)`. Handles variable-length text without padding and trains in seconds on CPU | `ml/model.py` |
| **Training** | Stratified 80/20 split (`seed=7`), inverse-frequency class-weighted `CrossEntropyLoss`, `AdamW(lr=3e-3, weight_decay=1e-4)`, grad-norm clip `5.0`, early stopping on validation loss (`patience=6`, `min_delta=1e-4`) | `ml/trainer.py` |
| **Hyperparameter tuning** | Fixed, conservative defaults (`embed_dim=32`, `hidden=64`, `dropout=0.3`, `lr=3e-3`, `batch_size=32`, `epochs <= 40`, `patience=6`) to avoid overfitting small personal datasets | `ml/trainer.py` |
| **Evaluation** | Held-out accuracy, best validation loss, and per-class precision/recall/support across `action`, `fyi`, `skip` | `trainer.train_triage` |
| **Safety calibration** | Sweeps `(0.80, 0.85, 0.90, 0.93, 0.95, 0.97, 0.98, 0.99)` to pick the smallest threshold reaching `TARGET_SKIP_PRECISION = 0.97` with `>= 5` predicted skips and `MIN_VAL_SKIPS = 10`; otherwise sets `auto_skip_safe=False` | `trainer._choose_skip_threshold` |
| **Model comparison** | Each training run is stored; the newest becomes the active model and previous ones are deactivated | `ml_service.train_for_user` |
| **Saving and deployment** | `torch.save` to bytes → `TriageModel.checkpoint` (database BLOB, so it survives stateless hosts); loaded with `torch.load(..., weights_only=True)` | `ml/model.py` |
| **Inference guard rails** | Used only if `auto_skip_safe` **and** `label == "skip"` **and** `conf >= max(model_thr, user_thr)`; bypassed for `sent`/`self` roles and exact/`@domain` priority senders | `ml/triage.py` |

The precision estimate comes from a small validation set, so it is noisy; the user-adjustable minimum confidence (default 0.97) adds margin. Keep the model off until you have compared a few briefings.

---

## 8. PyTorch implementation

All PyTorch code lives in `app/ml/`.

**Tensors and the data pipeline** (`trainer.py`). `Example(feature_text, label)` → `EmailDataset` hashes tokens to integer ids → a `DataLoader` with a custom `collate` flattens a batch into three tensors: a 1-D `LongTensor` of all token ids, a `LongTensor` of per-example **offsets**, and a `LongTensor` of labels. This is the input format `nn.EmbeddingBag` expects, so no padding is needed.

**Network architecture** (`model.py`)

```text
ids (N_tokens,), offsets (batch,)
   └─ nn.EmbeddingBag(16384, 32, mode="mean")      # bag-of-tokens embedding
        └─ nn.Linear(32, 64) → ReLU → Dropout(0.3)
             └─ nn.Linear(64, 3)                   # logits: action | fyi | skip
```

**Loss, optimiser, training loop** (`trainer.py`)

```python
criterion = nn.CrossEntropyLoss(weight=inverse_frequency_class_weights)
optimizer = torch.optim.AdamW(model.parameters(), lr=3e-3, weight_decay=1e-4)
for epoch in range(epochs):
    model.train()
    for ids, offsets, labels in train_loader:
        optimizer.zero_grad()
        loss = criterion(model(ids, offsets), labels)
        loss.backward()                                  # backpropagation
        nn.utils.clip_grad_norm_(model.parameters(), 5.0)
        optimizer.step()
    # validation loss -> keep best weights, stop after `patience` epochs without improvement
```

**Evaluation** - `predict_probs` runs the validation loader under `torch.no_grad()`, applies softmax, and computes accuracy, per-class precision/recall and the skip-precision threshold search.

**Persistence and loading** - `save_checkpoint` stores `state_dict`, the model config and metrics via `torch.save`; `load_checkpoint` uses `weights_only=True` so that a tampered checkpoint cannot execute code (verified by a test that feeds a malicious pickle).

**Reproducibility** - seeded splits and initialisation; `tests/test_ml.py::test_training_is_reproducible` asserts identical metrics and loss history across runs on the same machine.

---

## 9. Database design

```mermaid
erDiagram
    USERS ||--|| USER_SETTINGS : "has"
    USERS ||--o{ RUNS : "owns"
    USERS ||--o{ TRIAGE_MODELS : "owns"
    RUNS ||--o{ EMAIL_ANALYSES : "contains"
    RUNS ||--o| BRIEFINGS : "produces"

    USERS {
        int id PK
        string email UK
        string name
        string google_sub
        string timezone
        text encrypted_credentials
        int last_run_epoch
        datetime created_at
    }
    USER_SETTINGS {
        int user_id PK, FK
        string provider
        string model
        text encrypted_api_keys
        int hours_back
        int max_lookback_hours
        int max_emails
        int max_body_chars
        int sent_context_days
        int sent_context_max
        int briefing_hour
        string persona_name
        json priority_contacts
        string gmail_search
        text encrypted_augur_url
        bool schedule_enabled
        int max_workers
        int requests_per_minute        bool collect_training_data
        bool use_local_triage
        float local_triage_threshold
    }
    RUNS {
        int id PK
        int user_id FK
        string mode
        string trigger
        string status
        string provider
        string model
        string window_label
        int emails_fetched
        int emails_analyzed
        int llm_calls
        int local_skips
        int error_count
        int repair_rounds
        text error_message
        json events
        datetime created_at
        datetime finished_at
    }
    EMAIL_ANALYSES {
        int id PK
        int run_id FK
        string thread_id
        string subject
        string sender
        string sender_email
        string category
        string owner
        string fyi_category
        text summary
        json action_items
        text proposed_reply
        string skip_reason
        string waiting_on
        bool error
        string source
        float confidence
        text feature_text
    }
    BRIEFINGS {
        int id PK
        int run_id FK, UK
        text overview
        text html
        text plain_text
        bool sent
        string gmail_message_id
        datetime created_at
    }
    TRIAGE_MODELS {
        int id PK
        int user_id FK
        blob checkpoint
        int n_train
        int n_val
        json metrics
        bool auto_skip_safe
        float skip_threshold
        bool active
        datetime created_at
    }
```

| Table | Purpose and relationships |
|---|---|
| `users` | One row per connected Google account. Holds the **encrypted** refresh token, the user's time zone, and the **watermark** `last_run_epoch`. Deleting a user cascades to everything below. |
| `user_settings` | 1:1 with `users`. Provider/model, **encrypted** per-provider API keys (one Fernet blob), scan limits, schedule, priority contacts, local-model switches, optional **encrypted** Augur URL (it contains a token). |
| `runs` | One row per execution (manual or scheduled; `full` / `test` / `preview`). Status, statistics, the sanitised error message, and the `events` agent trace the UI polls. |
| `email_analyses` | One row per e-mail in a run: the agent's structured judgement, whether it came from the LLM or the local model, and - only with consent - the tokenised `feature_text` used to train the model. |
| `briefings` | 1:1 with a run: overview, rendered HTML and plain text, whether it was e-mailed and the Gmail message id. |
| `triage_models` | PyTorch checkpoints (BLOB) with held-out metrics, the safety verdict and chosen threshold; at most one is `active` per user. |

Tables are created automatically at start-up (`Base.metadata.create_all`). **No migration tool is included**; schema changes between versions would need manual migration or an Alembic setup (see [Future enhancements](#16-future-enhancements)).

---

## 10. API documentation

Interactive OpenAPI docs: `/api/docs`. All `/api/*` routes except `cron/run-due` require the session cookie set by Google sign-in. State-changing requests (`POST`, `PUT`, `DELETE`) must carry the header `X-Requested-With: aurora` (CSRF guard) or they receive `403`.

| Method & path | Auth | Purpose | Request | Response |
|---|---|---|---|---|
| `GET /healthz` | none | Liveness | - | `{"status":"ok"}` |
| `GET /auth/login` | none | Start Google sign-in | - | `302` to Google (sets state + PKCE verifier in the session) |
| `GET /auth/callback` | none | OAuth redirect target | `code`, `state` (or `error`) | `302 /` and session cookie; `400` on state mismatch; `302 /?error=…` on failure or a non-allow-listed account |
| `POST /auth/logout` | session + CSRF | Sign out | - | `{"ok":true}` |
| `GET /api/me` | session | Current user | - | `{email, name, timezone, last_run_epoch, schedule_enabled}` |
| `GET /api/settings` | session | Read settings (secrets never returned; `has_key` flags instead) | - | settings object |
| `PUT /api/settings` | session + CSRF | Partial update | any subset of the fields below | updated settings; `422` with a readable message on invalid values |
| `POST /api/runs` | session + CSRF | Start a run | `{"mode":"full"\|"test"\|"preview"}` | `202 {"run_id", "status"}`; `409` if a run is active |
| `GET /api/runs?limit=30` | session | Recent runs | - | list of run summaries |
| `GET /api/runs/{id}` | session | Run detail incl. agent `events`, overview and per-email analyses | - | run object; `404` if not yours |
| `GET /api/runs/{id}/briefing.html` | session | Stored briefing for the iframe; served with `Content-Security-Policy: sandbox …` | - | `text/html` |
| `GET /api/ml/status` | session | Local model status | - | `{examples, min_examples, collecting, enabled, model}` |
| `POST /api/ml/train` | session + CSRF | Train the triage model from stored examples | - | `{model_id, n_train, n_val, metrics, auto_skip_safe, skip_threshold}`; `422` if there is too little data |
| `DELETE /api/ml/model` | session + CSRF | Delete the user's models | - | `{"ok":true}` |
| `DELETE /api/account` | session + CSRF | Revoke Google access and delete all data | - | `{"ok":true,"google_token_revoked":bool}` |
| `POST /api/cron/run-due` | header `X-Cron-Secret` | Run the briefing for every due user (synchronous) | - | `{"ran":[{"user_id","run_id","status"}]}`; `401` if the secret is wrong or unset |

**Settings fields** (`PUT /api/settings`, all optional): `provider` (`claude|openai|gemini|grok`), `model`, `api_key` *(write-only)*, `clear_api_key`, `hours_back` (1-168), `max_lookback_hours` (1-336, ≥ `hours_back`), `max_emails` (1-200), `max_body_chars` (200-10000), `sent_context_days` (0-30), `sent_context_max` (0-100), `briefing_hour` (0-23), `persona_name`, `priority_contacts` (addresses or `@domain`), `gmail_search`, `augur_status_url` (public `https` only), `timezone` (IANA), `schedule_enabled`, `max_workers` (1-8), `requests_per_minute`, `collect_training_data`, `use_local_triage`, `local_triage_threshold` (0.5-0.999).

Example - run detail (abridged):

```json
{
  "id": 7, "mode": "full", "status": "succeeded", "provider": "claude", "model": "claude-haiku-4-5",
  "window": "since the last briefing (Sun Dec 13, 7:02 AM)", "emails_fetched": 4, "llm_calls": 5,
  "local_skips": 0, "errors": 0, "repair_rounds": 0, "briefing_sent": true,
  "overview": "Acme waits on your proposal by Friday; $24K arrived overnight.",
  "events": [{"at": "2026-12-14T07:02:11+00:00", "text": "collector: scanning since the last briefing …"}],
  "analyses": [{"subject": "Proposal", "category": "action", "owner": "you", "source": "llm", "error": false}]
}
```

---

## 11. Project folder structure

```text
Mail-Agent/
├── README.md
├── Dockerfile                  Image: Python 3.12, CPU PyTorch, non-root user, healthcheck
├── docker-compose.yml          Local container run with a persistent volume
├── .dockerignore  .gitignore  .env.example
├── requirements.txt            Pinned runtime dependencies (tested versions)
├── requirements-torch.txt      PyTorch (CPU) requirement
├── requirements-dev.txt        Test dependencies
├── requirements-postgres.txt   Optional PostgreSQL driver (untested path)
├── pytest.ini
├── app/
│   ├── main.py                 FastAPI factory: middleware, routers, lifespan, optional scheduler loop
│   ├── config.py               Environment-based settings
│   ├── security.py             Fernet encryption helpers
│   ├── db.py  models.py        SQLAlchemy engine/sessions and ORM tables
│   ├── schemas.py              Pydantic request validation (incl. SSRF-safe Augur URL check)
│   ├── domain.py  ports.py     Dataclasses and the MailPort / CalendarPort / TriagePort interfaces
│   ├── utils.py                HTML stripping, address parsing, JSON extraction, link builders
│   ├── agents/
│   │   ├── graph.py            LangGraph workflow + all graph nodes (collector … delivery)
│   │   ├── prompts.py          System/analysis prompts with prompt-injection guards
│   │   ├── analyst.py          Per-email analysis, normalisation, parallel execution
│   │   ├── summarizer.py       Executive overview
│   │   ├── critic.py           Rule-based review and fallbacks
│   │   └── window.py           Scan-window / watermark logic
│   ├── llm/
│   │   ├── client.py           LLMClient: retries, back-off, rate limiter, key redaction
│   │   └── providers.py        Claude / OpenAI / Gemini / Grok request builders and parsers
│   ├── google/
│   │   ├── auth.py             OAuth flow, userinfo, revoke
│   │   ├── gmail.py            Threads, sent context, labels, sending
│   │   └── calendar.py         Today's events
│   ├── ml/
│   │   ├── features.py         Hashed token features
│   │   ├── model.py            TriageNet, checkpoint save/load
│   │   ├── trainer.py          Dataset, DataLoader, training loop, threshold calibration
│   │   └── triage.py           Inference wrapper with guard rails
│   ├── briefing/
│   │   ├── render.py           HTML + plain-text briefing
│   │   └── augur.py            Optional Augur status block
│   ├── services/
│   │   ├── runner.py           Create/execute runs, persistence, watermark
│   │   ├── scheduler.py        Due-user logic, optional in-process loop
│   │   ├── factory.py          Builds Gmail/Calendar/LLM/triage for a run
│   │   ├── settings_service.py Settings read/update, key resolution
│   │   └── ml_service.py       Collect examples, train, load, status
│   ├── api/
│   │   ├── deps.py             DB session, current user, CSRF guard
│   │   ├── auth.py             /auth/* routes
│   │   └── routes.py           /api/* and health routes
│   └── static/                 index.html, app.js, style.css (no build step)
├── tests/                      129 tests + e2e/ (browser check). See Testing
├── deploy/
│   ├── cloudrun.sh             Build, secrets, deploy, Cloud Scheduler job
│   └── cloudbuild.yaml         Cloud Build config used by the script
├── data/                       Default location of the SQLite file (git-ignored)
└── appsscript/                 Google Apps Script edition (independent of app/)
    ├── README.md               Deployment guide, configuration, limits
    ├── package.json            `npm test` -> node --test (no dependencies)
    ├── .clasp.json.example     clasp settings template (rootDir = src)
    ├── src/                    The files you deploy
    │   ├── appsscript.json     Manifest: V8 runtime, time zone, OAuth scopes
    │   ├── main.gs             runBriefing / testBriefing / previewBriefing, triggers
    │   ├── agent.gs            Prompt, analysis, overview, critic, repair loop, pipeline
    │   ├── ai.gs  config.gs  state.gs  gmail.gs  calendar.gs  briefing.gs  augur.gs  utils.gs  setup.gs
    │   └── providers/          claude.gs, openai.gs, gemini.gs, grok.gs
    └── tests/                  harness.js (Google-service stand-ins) + aurora.test.js (29 tests)
```

---

## 12. Installation and execution

### Prerequisites

* Python 3.12* A Google Cloud project with the **Gmail API** and **Google Calendar API** enabled, and an **OAuth client of type "Web application"**:
  1. *APIs & Services → OAuth consent screen*: add yourself (and any other users) as **test users**.
  2. *Credentials → Create credentials → OAuth client ID → Web application*.
  3. *Authorized redirect URI*: `http://localhost:8080/auth/callback` (for local use).
* An API key for at least one LLM provider (Gemini has a free tier at <https://aistudio.google.com>).

### Local installation

```bash
git clone https://github.com/CODERYASH2909/Mail-Agent.git && cd Mail-Agent
python3.12 -m venv .venv && source .venv/bin/activate

# CPU PyTorch + pinned dependencies
pip install -r requirements-torch.txt --extra-index-url https://download.pytorch.org/whl/cpu
pip install -r requirements-dev.txt          # includes requirements.txt

cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"   # paste into SECRET_KEY in .env
# fill GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in .env
mkdir -p data
```

### Run

```bash
uvicorn app.main:app_factory --factory --host 127.0.0.1 --port 8080
# open http://localhost:8080  →  "Connect your Google account"  →  Settings: choose a provider and paste a key  →  Preview
```

`PUBLIC_BASE_URL` in `.env` must match the address and port you use (it determines the OAuth redirect URI).

### Daily scheduling

Enable *Send automatically every day* in Settings, then either

* run with `ENABLE_INTERNAL_SCHEDULER=true` (single long-running process / Docker Compose), or
* call `POST /api/cron/run-due` hourly with `X-Cron-Secret: <CRON_SECRET>` from cron or Cloud Scheduler (see [Deployment](#14-deployment-docker-and-google-cloud-run)).

### Environment variables

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `SECRET_KEY` | yes | - | ≥ 16 chars; signs cookies and encrypts stored tokens/keys. **Changing it invalidates stored credentials** |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | yes | - | OAuth client |
| `PUBLIC_BASE_URL` | yes in production | `http://localhost:8080` | External URL; `https://` enables secure cookies |
| `DATABASE_URL` | no | `sqlite:///./data/aurora.db` | SQLAlchemy URL |
| `DEFAULT_TIMEZONE` | no | `UTC` | Fallback when Google's calendar time zone is unavailable |
| `ALLOWED_EMAILS` | no | empty (anyone) | Comma-separated allow-list of accounts |
| `CRON_SECRET` | for cron | empty (endpoint disabled) | Shared secret for `/api/cron/run-due` |
| `ENABLE_INTERNAL_SCHEDULER` | no | `false` | In-process scheduler tick every 5 min |
| `CLAUDE_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `GROK_API_KEY` | no | empty | Server-wide fallback keys (users can store their own) |

### Docker

```bash
cp .env.example .env   # fill in SECRET_KEY, GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET
docker compose up --build        # → http://localhost:8080
```

---

## 13. Testing and validation

### What was run (December 2026, Python 3.12.3, torch 2.15.0 CPU, Linux)

| Check | Command | Result |
|---|---|---|
| Automated test-suite | `pytest` | **129 passed** |
| Line coverage | `pytest --cov=app` | **95 %** of `app/` (lowest: `db.py` 76 % - SQLite-only pragmas and PostgreSQL branches; `google/auth.py` 81 % - the live token exchange) |
| Real-browser UI check | `python tests/e2e/ui_check.py` | **Passed** - Chromium drives a live uvicorn server: signed-out state, preview and full runs with the live agent trace, sandboxed briefing iframe, history, settings persistence, local-model tab, dark/mobile layouts, sign-out; **no JavaScript errors and no CSP violations** (the only browser-console entries are the 401 and 422 responses the script provokes on purpose: signed-out `/api/me` and training with too little data) |
| Apps Script edition | `cd appsscript && node --test tests/aurora.test.js` | **29 passed**; a mutation check (re-introducing two of the original bugs) made 2 tests fail, as intended |
| Server start-up | `uvicorn app.main:app_factory --factory` | Starts, `/healthz` 200, UI and security headers served, clear error when `SECRET_KEY` is missing |

### What the tests cover

| Area | Tests | How |
|---|---|---|
| **Agents and workflow** (`test_agents_graph.py`) | 20 | End-to-end graph runs: full flow, empty inbox, self-briefing filter, repair loop fixing a failure, persistent failure (reported, not labelled), preview/test modes, local-triage bypass, send failure, priority matching, ownership rules, critic rules, topology matches the documented graph |
| **LLM client** (`test_llm.py`) | 15 | Request/response shape for all four providers, key never in URL or errors, retry/back-off schedules, `Retry-After`, rate limiter |
| **Gmail / Calendar** (`test_google_clients.py`) | 12 | The real `GmailService`/`CalendarService` run through `googleapiclient` against scripted HTTP responses: thread parsing, drafts ignored, sent context, labels, MIME message construction |
| **Preprocessing** (`test_utils_window.py`) | 9 | HTML stripping, address parsing, JSON extraction, scan window / watermark |
| **PyTorch** (`test_ml.py`) | 13 | Features, collate, forward pass, split, training convergence, reproducibility, insufficient data, noisy labels are marked unsafe, checkpoint round-trip, **malicious checkpoint rejected**, triage guard rails |
| **API + DB + security** (`test_api.py`, `test_security_schemas.py`, `test_scheduler_auth.py`, `test_augur_factory.py`, `test_render.py`) | 60 | OAuth state/PKCE/allow-list, CSRF, encryption at rest, settings validation, full run persistence and watermark, preview/test semantics, concurrency, tenant isolation, opt-in training data, ML train/delete flow, local-model run, account deletion, cron auth and once-per-day, scheduler time zones, XSS escaping, Augur block |

### Running the tests

```bash
pytest                                   # all 129 tests (about 15 s)
pytest tests/test_agents_graph.py -v     # one area
pytest --cov=app --cov-report=term       # coverage

# Apps Script edition (Node 18+, no dependencies)
(cd appsscript && node --test tests/aurora.test.js)

# Browser check (optional)
pip install playwright && playwright install chromium
python tests/e2e/ui_check.py             # set SERVER_PYTHON / SHOT_DIR if needed
```

### Test doubles - and what they mean

The application contains **no mock behaviour**. Fakes exist only under `tests/`: an in-memory mailbox/calendar implementing the same interfaces as the Google clients, a fake OAuth helper, and LLM calls served by `httpx.MockTransport` (so the real `LLMClient` and provider adapters run). Consequently these paths have **not** been exercised against the live services: the real Google token exchange, real Gmail/Calendar responses beyond the shapes in the tests, real LLM output, PostgreSQL, the Docker build and `deploy/cloudrun.sh`. Do a first end-to-end run with your own account and check the briefing before relying on it.

---

## 14. Deployment (Docker and Google Cloud Run)

```mermaid
flowchart LR
    DEV["Developer"] -->|"gcloud builds submit"| CB["Cloud Build"]
    CB --> AR["Artifact Registry: container image"]
    AR --> CR

    USER["User browser"] -->|"HTTPS"| CR
    SCH["Cloud Scheduler: hourly POST with X-Cron-Secret"] -->|"HTTPS"| CR

    subgraph CR["Cloud Run service - one container"]
        UI["Static frontend"]
        API["FastAPI backend"]
        AG["LangGraph agents"]
        TORCH["PyTorch triage model - CPU"]
    end

    SM["Secret Manager: SECRET_KEY, CRON_SECRET, GOOGLE_CLIENT_SECRET, DATABASE_URL"] -.->|"injected as env vars"| CR
    CR -->|"SQLAlchemy"| DB[("Database: Cloud SQL PostgreSQL recommended, or SQLite on ephemeral disk")]
    DB --- MS["Model checkpoints stored in the database"]
    CR -->|"OAuth, Gmail API, Calendar API"| GOOG["Google APIs"]
    CR -->|"HTTPS"| LLM["LLM providers"]
    CR -.->|"optional"| AUGUR["Augur endpoint"]
```

### One-command deployment

```bash
export PROJECT_ID=my-project REGION=europe-west1
export GOOGLE_CLIENT_ID=... GOOGLE_CLIENT_SECRET=...
export ALLOWED_EMAILS=you@example.com            # strongly recommended
./deploy/cloudrun.sh
# → prints the service URL; add  <URL>/auth/callback  to the OAuth client's redirect URIs
```

The script enables APIs, creates the Artifact Registry repo, stores secrets in Secret Manager (generating `SECRET_KEY` and `CRON_SECRET` once), builds the image, deploys the service, sets `PUBLIC_BASE_URL`, and creates/updates an hourly Cloud Scheduler job. Key settings and why:

| Flag | Reason |
|---|---|
| `--no-cpu-throttling` | Manual runs execute in a background thread after the HTTP response returns; Cloud Run must keep the CPU allocated |
| `--max-instances 1` | One process owns in-flight runs and (with SQLite) the data file |
| `--timeout 3600` | Scheduled runs are synchronous requests (Cloud Scheduler's attempt deadline is 30 min) |
| `--allow-unauthenticated` | The app authenticates users itself (Google sign-in); `/api/cron/run-due` is protected by `X-Cron-Secret` |

### Persistence on Cloud Run - important

Cloud Run's disk is **ephemeral**. With the default SQLite database, every new instance starts empty and users must reconnect. For real use set `DATABASE_URL` to a managed PostgreSQL (for example Cloud SQL), build with `WITH_POSTGRES=true`, and pass `CLOUDSQL_INSTANCE=project:region:instance`:

```bash
DATABASE_URL='postgresql+psycopg://USER:PASS@/aurora?host=/cloudsql/PROJECT:REGION:INSTANCE' \
CLOUDSQL_INSTANCE=PROJECT:REGION:INSTANCE WITH_POSTGRES=true ./deploy/cloudrun.sh
```

PostgreSQL support rests on SQLAlchemy's portability and has **not** been tested here.

### Manual Docker build

```bash
docker build -t aurora .                          # add --build-arg WITH_POSTGRES=true for PostgreSQL
docker run --rm -p 8080:8080 --env-file .env -v aurora-data:/app/data aurora
```

### Google OAuth consent-screen notes

* While the OAuth consent screen is in **Testing** status, Google expires refresh tokens after 7 days - users must reconnect weekly. Publishing the app removes this, but `gmail.modify` is a *restricted* scope that requires Google's verification for general public use. For personal or small-team use, keep it in Testing or use an internal Workspace app.

---

## 15. Security and limitations

### Security measures (implemented and tested)

| Area | Measure |
|---|---|
| **Authentication** | Google OAuth 2.0 authorization-code flow with PKCE and a per-login `state` checked in constant time; optional `ALLOWED_EMAILS` allow-list; signed, `HttpOnly`, `SameSite=Lax` session cookie (`Secure` when `PUBLIC_BASE_URL` is https) |
| **Authorisation** | Every run, briefing and analysis is looked up by `user_id`; other users' ids return 404 (tested) |
| **CSRF** | Mutating requests require a custom header that cross-site forms cannot send |
| **Secrets at rest** | Refresh tokens, per-user API keys and the Augur URL are Fernet-encrypted with a key derived from `SECRET_KEY`; API keys are never returned by the API |
| **Secrets in transit/logs** | Gemini's key is sent in a header, not the URL; provider error messages have the key redacted |
| **Output safety** | All e-mail- and model-derived text is HTML-escaped (XSS test with hostile content); the stored briefing is served in a `sandbox` iframe with a restrictive CSP; the app itself sets a strict CSP (`script-src 'self'`, no inline script/style), `X-Frame-Options: DENY`, `nosniff` |
| **Prompt injection** | Untrusted text is wrapped in delimiters, delimiter look-alikes are neutralised, the system prompt declares it data; critically, the model can never *act*: it produces text only, and replies are `mailto:` drafts you send yourself |
| **Model safety** | Checkpoints load with `weights_only=True`; a malicious checkpoint is rejected (tested) |
| **File validation** | There are no file uploads. The inputs validated are API payloads (Pydantic bounds and allow-lists), model JSON (coerced to enumerations), and the Augur URL (https only; localhost and private/link-local addresses refused) |
| **Resource limits** | Max e-mails, body characters, workers (≤ 8), sent-context size, per-provider rate limiter, bounded retries, one repair round, one active run per user, stale-run recovery |
| **Privacy by default** | Training features are stored **only** after explicit opt-in; the UI explains what is stored; *Delete my data* removes everything and revokes the Google grant |
| **Container** | Non-root user, pinned dependencies, health check |

### Known limitations

* **E-mail content is sent to your chosen LLM provider** (sender, recipients, subject, up to *body characters* of text, thread context, your recent sent-mail snippets, calendar titles). Choose a provider whose data policy suits your mail.
* **Prompt injection cannot be eliminated** - a hostile e-mail could skew its own classification or summary. Mitigations above limit the blast radius to a misleading briefing entry.
* **Not tested against live services**: Google OAuth/Gmail/Calendar, the four LLM APIs, PostgreSQL, Docker build, Cloud Run script (see Testing). Provider request details for newer models (for example OpenAI's `max_completion_tokens` models and Gemini's `thinkingBudget`) follow documented behaviour but have not been called for real.
* **Augur URL checks are static** - a DNS name that later resolves to a private address (DNS rebinding) is not detected.
* **No database migrations**; **no account-level rate limiting**; **single worker process** by design (runs are threads in the web process; a restart marks in-flight runs as failed and the next run re-covers the window).* **Gmail threads are fetched sequentially** (≤ 200 calls); very large scans are slower than the LLM stage. Gmail API quotas apply.
* The local triage model's precision estimate comes from a small validation set; treat it as a cost optimiser, not a guarantee.
* Briefing e-mails are delivered to the user's own inbox and can therefore appear in the next scan; Mail Agent filters its own briefings by sender and subject (agent name, `PERSONA_NAME`), so renaming the agent changes what is filtered.

---

## 16. Future enhancements

Realistic next steps - **none of these is implemented**:

* Alembic migrations and a tested PostgreSQL path (including a CI job against a real Postgres).
* Parallel/batched Gmail fetching (`BatchHttpRequest`) and Gmail push notifications via Pub/Sub instead of polling.
* A durable job queue (Cloud Tasks) so runs survive instance restarts and cron calls return immediately.
* Evaluation harness comparing providers/models on a labelled set of e-mails; user feedback buttons ("this was misclassified") that feed training labels.
* Per-sender memory and thread-level (not only latest-message) analysis.
* Optional alternative delivery channels (Slack, Google Chat) and multi-calendar support.
* Structured-output / tool-calling modes per provider to reduce parse failures.
* Metrics and tracing (OpenTelemetry) and an admin view.

---

## 17. What changed from the JavaScript version

### File mapping

| Original (Apps Script) | Python implementation |
|---|---|
| `main.gs` (`runBriefing`, `testBriefing`, triggers) | `agents/graph.py` (pipeline as a LangGraph), `services/runner.py`, `services/scheduler.py`; test mode became *Test*/*Preview* run modes |
| `agent.gs` (system prompt, `analyzeEmail`, `generateOverallSummary`, `verifyBriefing`) | `agents/prompts.py`, `analyst.py`, `summarizer.py`, `critic.py` |
| `ai.gs`, `providers/*.gs` | `llm/client.py`, `llm/providers.py` |
| `config.gs`, `setup.gs` (Script Properties) | `config.py`, `models.UserSettings`, `schemas.py`, Settings UI (keys stored encrypted) |
| `state.gs` (`LAST_RUN_EPOCH`) | `agents/window.py`, `User.last_run_epoch` |
| `gmail.gs`, `calendar.gs` | `google/gmail.py`, `google/calendar.py` (Gmail/Calendar REST APIs; Apps Script's built-in services do not exist outside Google) |
| `briefing.gs`, `augur.gs`, `utils.gs` | `briefing/render.py`, `briefing/augur.py`, `utils.py` |
| `appsscript.json` (OAuth scopes) | `google/auth.py` (`gmail.modify`, `calendar.readonly`, identity) |

Everything functional in the original is preserved: incremental window and watermark, thread context, recipient roles, sent-mail context, the three categories and sub-categories, ownership/delegation logic, proposed replies, priority contacts, calendar with Meet links, executive overview, verification pass, Mail Agent's skipped-mail labelling (legacy Gmail label: `Aurora/Skipped`), four providers with the original default models, HTML + plain-text briefing, Augur block, daily trigger.

### Bugs and weaknesses fixed

| Original behaviour | Now |
|---|---|
| A failed analysis was reported as a *skip*, counted under "Skipped" and **labelled `Aurora/Skipped`**, hiding the e-mail | Failures are a separate state: shown in *Could not analyze*, never labelled, retried once by the repair loop |
| `testBriefing()` was documented as sending nothing but **did send**, and skipped the self-filter and priority ordering | Explicit modes: *Preview* (sends nothing) and *Test* (sends); both use the same pipeline |
| Recipient-role detection used substring matching on the raw header (`me` inside another address) | Parsed addresses, exact comparison |
| Priority contacts matched by substring in both directions | Exact address or explicit `@domain` |
| Gemini key in the request URL | Key in a header |
| Retries only for Gemini | Retries and back-off for every provider; `Retry-After` honoured |
| Strictly sequential LLM calls with fixed sleeps | Bounded parallel workers behind a shared rate limiter |
| `MAX_BODY_CHARS` configurable only by editing code | Setting in the UI |
| Gmail search override silently ignored the time window (re-processing mail) | Extra Gmail terms are *added to* the window query |
| Time zone fixed in the manifest | Per-user time zone (from Google Calendar settings) |
| Links and mailto built without attribute escaping | Everything escaped (tested with hostile content) |
| Drafts could be treated as the latest message | Drafts ignored |
| Gmail links hard-wired to `/u/0/` | `authuser=<account>` |
| Prompt had no injection guard | Delimited, defanged, declared untrusted |

The same fixes (failures kept visible and not labelled, exact matching, retries for every provider, header-based Gemini key, injection delimiting, escaping, drafts ignored) are also applied to the **Apps Script edition** - see `appsscript/README.md`.

### Intentional differences

* Requires a Google OAuth client and a place to host the app (Apps Script ran inside Google).
* Per-user settings and keys live in the database (encrypted) instead of Script Properties.
* The optional PyTorch triage model, the critic→repair loop, parallel analysis, the web UI and Preview mode are **new**.

---

## 18. Apps Script edition: deploy on Google Apps Script

`appsscript/` contains the Google Apps Script edition of Mail Agent, kept in its original file structure and updated with the fixes above and the critic → repair loop. It deploys to Google Apps Script - no server, no Docker, no hosting cost - and is independent of the Python code.

```text
Option A (editor):  script.google.com → New project → paste src/*.gs and appsscript.json
                    → run setupProperties → previewBriefing → installTrigger
Option B (clasp):   cd appsscript && clasp create --type standalone --title "Mail Agent" --rootDir src
                    && clasp push && clasp open
```

* **Run order:** Set `AI_PROVIDER` and API key in Script Properties (or run `setupProperties()`) → `previewBriefing()` (saves the briefing as a Gmail **draft**, sends nothing) → `installTrigger()` (daily).
* **Configured defaults in this repo:** `timeZone` is set to `Asia/Kolkata` in `appsscript/src/appsscript.json`, `MAX_EMAILS` is `25` in `appsscript/src/config.gs`, and the Gemini adapter defaults to `gemini-3.5-flash-lite` in `appsscript/src/providers/gemini.gs`.
* **Not available there:** the PyTorch triage model, the web UI, multi-user support, parallel AI calls and the database - Apps Script cannot run Python.
* **Watch the limits:** Apps Script has a ~6-minute per-execution time limit and daily quotas; keeping `MAX_EMAILS` at `25` keeps Gemini's 8s rate-limit spacing safely under the execution cap.
* **Verification status:** all 29 unit tests pass under Node with stand-ins for Google's services (`node --test tests/aurora.test.js`), and the Apps Script edition has been pushed via `clasp` and scheduled with `installTrigger()`. Full details, configuration table and limits: [`appsscript/README.md`](appsscript/README.md).

---

## Origin and attribution

Mail Agent is derived from the open-source **Aurora** Google Apps Script project by Eloquentix (<https://eloquentix.com>), which was published under the MIT License. The `appsscript/` folder contains that project's original source files, modified as described above; the Python code is a re-implementation of the same design. This repository does **not** include the original `LICENSE` file, at the maintainer's request; note that the MIT License itself requires that copies or substantial portions of the original software retain the original copyright and permission notice. If you redistribute this project, keep that attribution (or restore the license file) and add a license of your own for the new code.