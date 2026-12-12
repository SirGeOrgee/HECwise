# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

HECwise is an agentic RAG assistant for an HEC Lausanne Master's course. It answers over course PDFs with page-level citations, an independent verifier and a scope gate. There are two front ends (a rich CLI and a FastAPI web app) over one backend. Detailed design lives in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/DESIGN_DECISIONS.md](docs/DESIGN_DECISIONS.md). Read them before changing agent flow, verification or security controls.

## Commands

```bash
nix develop                                # the whole environment (flake.nix + flake.lock); API keys go in .env (copy .env.example)
nix develop -c pytest -q                   # or run any command without entering the shell
# pip alternative: python -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
pytest -q                                  # offline suite: mocked LLM + fake embedder, no API cost
pytest tests/test_web.py -q                # one file
pytest tests/test_kb.py::test_name -q      # one test
HECWISE_E2E=1 pytest tests/test_e2e.py -v  # real Anthropic/OpenAI calls (~$1), needs an ingested KB

python -m hecwise                          # interactive CLI
python -m hecwise ingest [--force] [--no-vision]   # index eligible docs (incremental, costs API credits)
python -m hecwise kb status|scan|policy
python -m hecwise users init               # create missing admin/student accounts (usually unnecessary: see bootstrap.py)
python -m hecwise web [--host 127.0.0.1] [--port 8000] [--public-url https://…]
python -m hecwise eval [--systems A,B,C] [--ids ...] [--limit N] [--no-judge]   # costs API credits
python -m hecwise stats
```

The supported environment is `flake.nix`: Python 3.14 and every dependency. `requirements.txt` is the pip route documented in the README for readers without Nix (minimum versions; verified to pass the offline suite). When you add a library, add it to both the flake's `withPackages` list and `requirements.txt`. `anthropic` is overridden there to a newer release than nixpkgs ships; bump its `version` and `hash` together. On NixOS, pip-installed wheels such as PyMuPDF fail to find `libstdc++`, which is one reason to stay inside the flake. No linter or formatter is configured for Python (`nix fmt` formats the flake). The frontend (`hecwise/web/static/`) is a Preact + `htm` SPA served as plain ES modules, with vendored libraries and **no build step**. Edit the JS directly.

## Architecture

**One backend facade.** `hecwise/engine.py::HECwise` is the only thing the front ends call. `runtime.py::build_runtime` wires settings, metrics, the LLM wrapper, the manifest, the SQLite store, the embedder and the retriever. Tests inject fakes there (`llm_client=`, `embedder=`). The web app's `WebEngine` (`web/service.py`) subclasses `HECwise` and overrides only `persist()`, so conversation state goes to `data/app.sqlite` instead of JSON files. Any behavioural change belongs in the shared engine/agents, not in a front end.

**A turn** (`agents/orchestrator.py::run_turn`):
1. The orchestrator (Opus) runs in `agents/loop.py::run_tool_loop`, a hand-written Messages API tool loop (deliberately no framework), with iteration caps from `config/settings.yaml`.
2. The model ends its answer with `<hecwise scope="…" verify="…"/>`. Code parses, strips and logs that tag. Scope is one of six labels (conversational, in_scope, insufficient_evidence, needs_clarification, out_of_scope, unauthorized). Security never depends on this label.
3. Deterministic checks run in `agents/quality.py`: citation IDs exist, quotes are verbatim, numbers are grounded.
4. The independent verifier (`agents/verifier.py`, Sonnet) runs with fresh context and structured JSON output, proportionately (see `_needs_verification`). At most one revision follows, then a re-check.
5. The final quality status is computed in code, never by the model.

**Evidence ledger** (`agents/evidence.py`). Models never write references. Every tool result is registered in the ledger under an ID: `E#` course passage, `A#` private attachment, `W#` web, `C#` calculator record. The model cites `[E3]`, and code resolves it. Unknown IDs trigger a revision and are then stripped. The ledger persists with the conversation, so follow-ups can reuse IDs.

**Tools** (`agents/tools.py`). Tool schemas are module-level constants. `definitions(agent, web_enabled, attachments)` decides which tools each agent is offered: the web tool is not offered at all when web is off. `Toolbox._dispatch` routes `name` → `self._t_<name>(**args)`. To add a tool, define the schema, add it to `definitions`, and implement `_t_<name>`. Tool failures are returned as error strings and never raised into the loop. Document access goes through `_check_access`, which enforces the manifest policy in code.

**Subagents.**
- `agents/research.py` (Sonnet) gets its own context and hands off through the `submit_findings` stop tool. Code validates the IDs it returns.
- `agents/web.py` is an isolated worker using server-side web search. Its queries pass `security/sanitize.py::check_outbound_query`, which blocks course-text n-gram overlap, restricted document names, secrets and attachment content. A web finding is kept only if its URL was actually returned by the search tool.

**Knowledge base** (`kb/`):
- `parsing.py`: pymupdf4llm page Markdown, with a Haiku vision transcription for image-only pages (flagged `derived`).
- `chunking.py`: chunks never cross a page.
- `store.py`: one SQLite file holding documents, pages, chunks with float32 embedding BLOBs, and FTS5.
- `retrieval.py`: exact NumPy cosine search plus BM25, fused with RRF, with a per-document diversity cap. Falls back to BM25 only if embeddings fail.

**Document eligibility** (`security/policy.py` + `config/documents.yaml`). Access is denied by default. A file is parsed, embedded or retrieved only if all of these hold:
- it is registered in the manifest
- `ingest: true`
- `access` is course or public
- `external_ai_processing: allowed`
- it is under `knowledge_base/`

`MAINCASE.pdf` is restricted and must never be opened, parsed or enabled. This is enforced in tools, ingestion, `web/manifest_edit.set_ingest`, and by attachment SHA-256 blocking. Preserve these code-level checks.

**Tracing and metrics.**
- `ops/trace.py` holds a per-turn `TurnScope` (a contextvar) for cost accounting, user id, traffic source and the cancellation flag. Call `trace.check_cancel()` before model calls and inside loops.
- Structured events from `trace.emit(...)` are exactly what the web UI's workflow trace renders. Never send model reasoning.
- `ops/metrics.py` writes RAGOps rows to `data/ragops.sqlite`, tagged by `source` (web/cli/eval/test/ingestion).

**Web app** (`web/`):
- `server.py`: routes, auth, CSRF, CSP and SSE. Every non-GET `/api/` request needs an `X-HECwise: 1` header and a matching Origin.
- `service.py`: runs in a thread pool, quotas, KB admin.
- `appdb.py`: users, sessions, conversations, audit.
- `bootstrap.py`: `run_web` creates the `admin` and `student` accounts at startup from `HECWISE_INIT_*_PASSWORD`, only while the account table is empty. It never generates or logs a password, and a deleted account does not come back. `users init` uses the same account list.
- Every conversation query filters by `user_id`. Another user's conversation returns 404.
- `index.html` contains `__ORIGIN__` placeholders. The `/` route replaces them with the operator-configured public URL (`create_app(public_url=)` / `--public-url`, else `HECWISE_PUBLIC_URL`; validated by `resolve_public_url`, never derived from the request; empty means relative links) for the canonical, Open Graph and JSON-LD URLs. The security middleware redirects the other spelling of the public host (`www_twin`: `hecwise.ch` ↔ `www.hecwise.ch`) to the public URL with a 301, or a 308 for non-GET requests. Every other Host, including the health check's `127.0.0.1`, is served normally. `robots.txt`, `sitemap.xml`, favicons and `site.webmanifest` are root routes in `server.py`. The PNG/ICO icons and `og-image.png` are generated by `scripts/make_web_icons.py`; rerun it if `mark.svg` changes.

**Skills** (`skills/library/*/SKILL.md`). Frontmatter holds `name`, `description`, `agents` and `sources`. Only the descriptions go into the orchestrator system prompt (`agents/prompts.py`). The body is loaded on demand through the `load_skill` tool.

## Docker image

`nix build .#docker` (in `flake.nix`, `dockerImage`) builds the image with `dockerTools`. There is no Dockerfile. `${self}` is copied to `/app`, so only git-tracked files are included: `git add` new files before building. The deployment-specific paths are symlinks into the single `/data` volume (`.env`, `data/`, `knowledge_base/`, `outputs/`, `eval/results/`, `config/documents.yaml`), which keeps the code's `ROOT`-relative paths unchanged.
- **Settings:** they come from `/data/.env`, read by `config.load_env`, not from Docker env vars. `load_env` calls `time.tzset()` so that a `TZ` from `.env` applies.
- **First start:** the entrypoint seeds `documents.yaml` from `config/documents.dist.yaml` and `.env` from `.env.example`.
- **User:** the container runs as 1000:100.
- **Image size:** the image overrides Tesseract to eng+fra, which rebuilds mupdf/pymupdf but saves about 1 GB.

The compose file and the nginx site live on the server, not in the repo. The service has no published port and no `env_file`; it sits on `public_net`. It forwards `$http_host`, overwrites `X-Forwarded-For` and resolves `hecwise` through Docker DNS at request time.

The test suite pins `HECWISE_COOKIE_SECURE=0` and `HECWISE_PUBLIC_URL=""` (autouse fixture in `conftest.py`), because a developer's `.env` may hold production values.

## Configuration

All models, limits, retrieval parameters and pricing are in `config/settings.yaml`. Any value can be overridden with `HECWISE_<SECTION>__<KEY>` (e.g. `HECWISE_MODELS__ORCHESTRATOR=claude-sonnet-5-5`). Secrets come only from `.env` or the environment.

## Testing conventions

`tests/conftest.py` provides `FakeAnthropic` and `FakeEmbedder`. `FakeAnthropic` takes a script of responses built with `response`, `block_text` and `block_tool`; calls that request structured output (`output_config.format`) are routed to the `verifier` callback. `FakeEmbedder` is a hashing bag-of-words embedder. The `settings` fixture points `data_dir` at `tmp_path`. Mocked tests check control flow and deterministic controls, not answer quality; answer quality is measured by the A/B/C evaluation (`eval/dataset.jsonl`, [docs/EVALUATION.md](docs/EVALUATION.md)).

## Never committed

`.env`, `knowledge_base/`, `reference_materials/`, `data/`, `outputs/`, `eval/results/`.
