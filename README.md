# HECwise — Learn. Analyze. Apply.

HECwise is an AI assistant for the Master's course **"AI in Accounting, Control and Finance"** (HEC Lausanne). It is a "mini-Lilli": an agentic, retrieval-augmented assistant over the course's slides, readings, methodologies and examples. It cites its sources, verifies important claims and refuses requests that are out of scope.

It is an academic prototype with two front ends over one backend: a **web application** (accounts, persistent chats, live workflow trace, document viewer, administration and RAGOps dashboard) and a **command-line interface**. Both call the same engine, agents, tools and knowledge base.

*Independent academic prototype — not affiliated with or endorsed by HEC Lausanne or UNIL.*

Illustrative, abridged transcript (answer text shortened; figures are typical of real runs, not from one specific run):

```
you › Selon le cours, quel pourcentage des organisations ne constatent aucun impact de la GenAI sur leur P&L ?

Selon le cours, 95 % des organisations ne constatent aucun impact mesurable … [E2]
┌─ Sources ──────────────────────────────────────────────────────────────────────┐
│ E2  course  Ismail El Fassi (2026), Introduction à l'IA (Session 1), p. 5      │
│ E3  course  Challapally & NANDA (2025), The GenAI Divide …, p. 3               │
└────────────────────────────────────────────────────────────────────────────────┘
✔ Verified: all checked claims are supported by the cited sources. · claims checked …
scope: in_scope · agents: orchestrator+verifier · tools: search_knowledge_base×2 · ~20–55 s · ~$0.10–0.25
```

## What it does

- **Natural conversation** in French and English, with follow-ups, clarifying questions and a new-conversation command.
- **Hybrid RAG** over the authorized course documents: semantic search (OpenAI embeddings) and BM25 (SQLite FTS5) are combined, then filtered by collection, document or page and capped per document for source diversity. Every citation gives the document and the page.
- **Three agents, used only when needed:**
  - The **Orchestrator** (Claude Opus 5.5) holds the conversation, applies the Scope Gate and does the reasoning.
  - The **Research Agent** (Claude Sonnet 5.5) handles multi-document research.
  - The **Independent Verifier** (Claude Sonnet 5.5) checks claims against the cited evidence in a separate context.
- **11 skills** (course methodologies, loaded on demand): the professor's seven-step agentic workflow design, the 4-stage literature review protocol, paper analysis, PESTEL and landscape monitoring, AI governance, quantitative analysis and others.
- **Deterministic controls:**
  - Document eligibility and access control.
  - Citation existence and exact-quotation checks.
  - A safe financial calculator.
  - Prompt-injection screening and an outbound web-query privacy filter.
  - Iteration caps and graceful API-error recovery.
- **Optional web research** (`/web on`, off by default). It runs in an isolated worker. A web source is kept only if its URL was actually returned by the search tool.
- **RAGOps metrics** (`/stats`), recorded from real runs: tokens, estimated cost, latency, agents, skills, tools, documents cited, verification outcomes, refusals, errors and human interventions.
- **Evaluation framework** comparing three systems: (A) the LLM alone, (B) the LLM with basic RAG, (C) full HECwise.

## Installation (Windows, macOS, Linux)

Requirements: Python 3.11 or later (tested with 3.13), and an Anthropic and an OpenAI API key.

```bash
git clone <repo> HECwise && cd HECwise
python -m venv .venv
# Windows:  .venv\Scripts\activate        macOS/Linux:  source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # then put ANTHROPIC_API_KEY and OPENAI_API_KEY in .env
```

Put the course PDFs in `knowledge_base/<collection>/` (that folder is git-ignored and never committed). Each document must be registered in [config/documents.yaml](config/documents.yaml); see "Document eligibility" below.

```bash
python -m hecwise ingest      # index the eligible documents (incremental; about $0.04 for the current corpus)
python -m hecwise             # start the assistant
```

## Web application

```bash
python -m hecwise users init     # once: creates the demo accounts "admin" and "student"
python -m hecwise web            # serves http://127.0.0.1:8000 (local only by default)
```

`users init` creates two accounts:
- **admin** (administrator)
- **student** (student)

Passwords are never hardcoded. Each password is taken from `HECWISE_INIT_ADMIN_PASSWORD` or `HECWISE_INIT_STUDENT_PASSWORD` if that variable is set (it is then not displayed). Otherwise the command generates a strong random password and shows it once.

More account commands:

```bash
python -m hecwise users list
python -m hecwise users create <name> --role student|admin    # generated password, shown once
python -m hecwise users reset-password <name>
```

The server binds to `127.0.0.1` and warns if you pass another `--host`. Do not expose it on a network without HTTPS and a review. Set `HECWISE_COOKIE_SECURE=1` behind HTTPS.

**Students:**
- **Chat.** Conversations are persistent, searchable, renameable and deletable. Answers render markdown, math (KaTeX), tables, code and Mermaid diagrams. From an answer you can copy, regenerate, edit-and-rerun, rate it, or stop it while it runs.
- **Composer toggles.** **Web** is off by default and enforced by the server. **Workflow** shows the real execution trace, step by step.
- **Attachments.** Attach PDF, Word (.docx), Excel (.xlsx), CSV, text and images (PNG, JPEG, WebP, GIF) with the paperclip, by drag-and-drop, or by pasting a screenshot. Files are private to the conversation and never added to the shared knowledge base (see "Attachments" below).
- **Citations.** Clickable `E#` (course) / `A#` (your attachment) / `W#` (web) / `C#` (calculation) citations open a source panel. From there the PDF viewer opens at the cited page, or a page-text view highlights the passage.
- **Library pages:**
  - Prompt Library (10 categories, editable templates)
  - Knowledge Base catalogue and knowledge map
  - Skills page, where each example launches a conversation
- **Settings:** theme (light, dark or system), language, defaults, password, and your own usage.

**Administrators** also get:
- **RAGOps** dashboard on real recorded runs. Traffic is split into web app, CLI, evaluation, automated tests and ingestion. It has time ranges and a drill-down per turn.
- **Users:** create, change role, disable, reset password, and an audit log.
- **Knowledge Base Management:** status, eligibility, the ingest switch (locked for restricted documents), incremental or forced reindex with a live log, and PDF upload with an authorization attestation.
- **Health & Evaluations:** checks, runtime overrides (global web switch, verification mode, student quotas), A/B/C results and the technical event log.

### Attachments

- **Formats and limits:** PDF, DOCX, XLSX, CSV, TXT/MD, PNG, JPEG, WebP, GIF; 20 MB per file, 150 pages, 10 attachments per conversation. `.doc`, `.xls`, macro-enabled Office files and HEIC are refused with an explanation.
- **Privacy:** a one-time notice explains the handling before the first upload (the server refuses uploads with `428` until it is accepted). Files live in `data/attachments/<user>/<id>/` (git-ignored), only the owner can read them, and they are never embedded or indexed into the shared KB.
- **How they are used:** small documents go into the turn as `A#` evidence; long ones send the first pages and a page map, and the agents read further pages with the `read_attachment` tool (also for follow-up questions). Images and image-only PDF pages are sent to the vision-capable models; the independent verifier also receives the original images it has to check.
- **Restricted documents:** a file whose SHA-256 matches a manifest document that is not authorized for external AI processing (e.g. MAINCASE) is refused; it is hashed locally, never parsed.
- **Web search:** when a conversation has attachments, outbound web queries carrying passages, figures, file-name words, e-mail addresses or IBANs from the files are blocked in code.
- **Deletion:** removing an attachment deletes the original, its extracted text and images, and scrubs its passages from the conversation state and stored sources. Earlier answers are kept; their `A#` citations are marked as deleted, with a note that the answer may still contain derived information. Deleting the conversation or the account removes all its files.

Answers appear only after the quality gate. Progress is streamed live (Server-Sent Events), but a draft is never shown as if it were verified.

## Commands

| CLI | |
|---|---|
| `python -m hecwise` | interactive assistant |
| `python -m hecwise web [--host 127.0.0.1] [--port 8000]` | web application |
| `python -m hecwise users init / list / create / reset-password` | web accounts |
| `python -m hecwise ingest [--force] [--no-vision]` | index the eligible documents incrementally (unchanged files are skipped) |
| `python -m hecwise kb status / scan / policy` | indexed documents / unregistered files / eligibility decision for every document |
| `python -m hecwise stats` | RAGOps metrics |
| `python -m hecwise eval [--systems A,B,C] [--ids ...] [--limit N] [--no-judge]` | evaluation (costs API credits) |

| In the chat | |
|---|---|
| `/new` | new conversation |
| `/web on`, `/web off` | turn external web research on or off |
| `/docs [collection]`, `/skills` | list documents or skills |
| `/sources` | full evidence text behind the last answer |
| `/verify` | independent verification of the last answer |
| `/assume key=value`, `/assume list`, `/assume clear` | assumptions the assistant must use |
| `/feedback good\|bad [note]` | record your judgment of the last answer |
| `/export [name]` | save the last answer and its sources to `outputs/` |
| `/history`, `/resume <id>` | saved conversations |
| `/stats`, `/config`, `/help`, `/quit` | |

How to read the answer footer:

- **Quality status:**
  - *Verified*: the verifier checked the claims and all are supported.
  - *Verified after correction*: the verifier flagged claims, they were fixed, and the fixed answer was checked again.
  - *Partially verified*: some claims could not be confirmed and are listed in a caveat.
  - *Deterministic only*: only the code checks ran (citations and quotations).
  - *General knowledge*: no course source was cited.
- **Citations:** `E#` is an internal course source, `W#` an external web source, `C#` a deterministic calculation.

## Document eligibility (confidentiality)

[config/documents.yaml](config/documents.yaml) is the ingestion policy, and the default is to deny. A file is parsed, embedded, sent to an AI service or retrieved only if it is registered there **and** all four conditions hold:

- `ingest: true`
- `access` is `course` or `public`
- `external_ai_processing` is `allowed`
- the file is inside `knowledge_base/`

The current decisions:

- **The licensed Harvard case (`MAINCASE.pdf`) is restricted** (`pending_authorization`). The pipeline never opens it, and the tools deny access to it in code.
- **The McKinsey Lilli case brief and the group report** were approved for indexing by the project owner (2026-12-11). They are copied into `knowledge_base/case_materials/` and indexed in the `case_materials` collection. The case brief is used instead of the restricted Harvard case.
- **The rest of `reference_materials/` is not indexed** (technical examples, requirements). The policy only accepts files under `knowledge_base/`.
- **Files found under `knowledge_base/` but not registered** are reported by `kb scan` and are not indexed.
- **Removing a document's permission** in the manifest purges it from the index at the next `ingest`.

## Tests

```bash
pytest -q                                   # 78 offline tests (deterministic, mocked LLM, web API), about 15 s, no API cost
HECWISE_E2E=1 pytest tests/test_e2e.py -v   # 6 real end-to-end API tests (about $1)
```

`tests/test_web.py` covers:
- authentication, sessions, rate limiting and CSRF
- admin-only endpoints and conversation isolation between users
- SSE run streaming
- document permissions (restricted and path-traversal requests are denied)
- the server-side web switch
- upload attestation
- safe manifest editing

`tests/test_attachments.py` covers validation (magic bytes, refused types, zip bombs, macros), extraction of every format, the restricted-hash block, privacy notice and isolation, the per-conversation limit, `A#` citations, image blocks, follow-up reads with `read_attachment`, deletion scrubbing and the private web-query filter.

The mocked tests cover control flow and the deterministic controls. They do not test answer quality: the evaluation does that (see [docs/EVALUATION.md](docs/EVALUATION.md)).

## Project layout

```
hecwise/
  attachments.py       private chat attachments: validation, extraction, per-user store, per-turn access
  engine.py            backend facade (the CLI or a future web API only talk to this)
  agents/              orchestrator pipeline, research agent, verifier, web worker, tool layer,
                       evidence ledger, deterministic quality checks, prompts, agent loop
  kb/                  parsing, chunking, embeddings, SQLite store (FTS5 + vectors), ingestion,
                       hybrid retrieval, concept map
  skills/library/      11 SKILL.md methodologies + registry (progressive disclosure)
  security/            eligibility policy, access control, injection/outbound/secret filters
  tools/calculator.py  safe deterministic financial calculator
  ops/metrics.py       RAGOps logging (SQLite)
  llm/client.py        Anthropic wrapper: caching, fallbacks, usage/cost accounting, error handling
  cli/app.py           rich/prompt_toolkit CLI
  web/                 FastAPI app: server.py (HTTP + SSE + security), service.py (runs, quotas, KB admin),
                       appdb.py (users, sessions, conversations), ragops.py (dashboard queries),
                       static/ (no-build Preact SPA, vendored libraries, fonts, CSS design system)
  ops/trace.py         per-turn execution scope: structured events, cancellation, traffic source
  eval/runner.py       A/B/C evaluation + LLM judge
config/                settings.yaml (models, limits, pricing), documents.yaml (eligibility manifest),
                       prompt_library.yaml, skill_cards.yaml (web content)
eval/dataset.jsonl     37 evaluation items with reference answers and expected sources
docs/                  architecture, design decisions, evaluation, requirements coverage
```

Data that never goes to Git: `.env`, `knowledge_base/`, `reference_materials/`, `data/` (index, RAGOps database, web accounts and conversations in `app.sqlite`, private attachments in `data/attachments/`), `outputs/` and `eval/results/`.

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): components, turn workflow, controls.
- [docs/DESIGN_DECISIONS.md](docs/DESIGN_DECISIONS.md): choices and their justification, limitations, open issues.
- [docs/EVALUATION.md](docs/EVALUATION.md): evaluation procedure, results, manual review protocol.
- [docs/REQUIREMENTS_COVERAGE.md](docs/REQUIREMENTS_COVERAGE.md): each course requirement and where it is implemented.

*HECwise is a learning tool. Its answers can be wrong; the student keeps final judgment and responsibility.*
