# HECwise — Learn. Analyze. Apply.

HECwise is an AI assistant for the Master's course **"AI in Accounting, Control and Finance"** (HEC Lausanne). It is a "mini-Lilli": an agentic, retrieval-augmented assistant over the course's slides, readings, methodologies and examples. It cites its sources, verifies important claims and refuses requests that are out of scope.

It is an academic prototype with a command-line interface. The backend is kept separate from the CLI so a web interface can be added later.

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

## Commands

| CLI | |
|---|---|
| `python -m hecwise` | interactive assistant |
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
pytest -q                                   # 49 offline tests (deterministic + mocked LLM), about 10 s, no API cost
HECWISE_E2E=1 pytest tests/test_e2e.py -v   # 6 real end-to-end API tests (about $1)
```

The mocked tests cover control flow and the deterministic controls. They do not test answer quality: the evaluation does that (see [docs/EVALUATION.md](docs/EVALUATION.md)).

## Project layout

```
hecwise/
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
  eval/runner.py       A/B/C evaluation + LLM judge
config/                settings.yaml (models, limits, pricing), documents.yaml (eligibility manifest)
eval/dataset.jsonl     37 evaluation items with reference answers and expected sources
docs/                  architecture, design decisions, evaluation, requirements coverage
```

Data that never goes to Git: `.env`, `knowledge_base/`, `reference_materials/`, `data/` (index, RAGOps database, conversations), `outputs/` and `eval/results/`.

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): components, turn workflow, controls.
- [docs/DESIGN_DECISIONS.md](docs/DESIGN_DECISIONS.md): choices and their justification, limitations, open issues.
- [docs/EVALUATION.md](docs/EVALUATION.md): evaluation procedure, results, manual review protocol.
- [docs/REQUIREMENTS_COVERAGE.md](docs/REQUIREMENTS_COVERAGE.md): each course requirement and where it is implemented.

*HECwise is a learning tool. Its answers can be wrong; the student keeps final judgment and responsibility.*
