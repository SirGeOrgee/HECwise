# Requirements coverage

The status column means: ✅ implemented and exercised (by tests and/or real runs); ◐ implemented with a stated limitation; ⏸ deliberately deferred. Where a cell says a real run "showed" something, that is an observation from one development run, not a measured rate; measured results are in [EVALUATION.md](EVALUATION.md).

| # | Requirement (project specification) | Status | Where / how |
|---|---|---|---|
| 1 | Mini-Lilli for the course: RAG over slides and readings, citations, refusal out of scope | ✅ | whole system; case brief "prototype idea (1)" |
| 2 | Study the materials; respect licensing and confidentiality; rely on the case brief, not MAINCASE | ✅ | MAINCASE never opened; case brief indexed in its place (approved 2026-12-11); `documents.yaml` records every decision; Cao et al. licence confirmed by the project owner |
| 2 | Document eligibility mechanism before ingestion; identify documents needing authorization | ✅ | [security/policy.py](../hecwise/security/policy.py), `python -m hecwise kb policy`; `hbs-maincase` is `pending_authorization` |
| 2 | Do not auto-index reference materials | ✅ | policy rejects anything outside `knowledge_base/` (tested) |
| 3 | Orchestrator: conversation, intent, scope gate, reasoning, skill selection, tools, direct retrieval, delegation, verification trigger, clarification, final answer | ✅ | [agents/orchestrator.py](../hecwise/agents/orchestrator.py), [prompts.py](../hecwise/agents/prompts.py) |
| 3 | Research Agent: multi-document, internal and web, evidence extraction, paper analysis, contradictions and gaps, structured findings | ✅ | [agents/research.py](../hecwise/agents/research.py) (`submit_findings` schema; evidence IDs validated in code) |
| 3 | Independent Verifier: claim support, unsupported conclusions, numbers, contradictions and omissions | ✅ | [agents/verifier.py](../hecwise/agents/verifier.py) (fresh context, JSON schema verdicts) |
| 3 | Adaptive: not all agents every time; latency, cost and reliability | ✅ | proportionality table in ARCHITECTURE.md; agents per turn are logged |
| 4 | Scope gate inside the orchestrator; conversational turns allowed; distinguishes out of scope, insufficient evidence, ambiguous and unauthorized; follow-ups preserved | ✅ | six scope labels; mocked and e2e tests; eval categories |
| 4 | Security and permissions in deterministic code | ✅ | tool-layer `_check_access`, web tool not offered while off, outbound filter, `outputs/` confinement |
| 5 | Persistent, maintainable hybrid RAG (semantic + BM25 + ranking/filtering + multi-document) | ✅ | [kb/](../hecwise/kb) — SQLite FTS5 + embeddings + RRF + filters + diversity cap |
| 5 | Parsing, chunking, embeddings, metadata, page references, diversity, multilingual, tables/diagrams, incremental indexing, duplicates, persistence | ◐ | all implemented; diagrams via flagged vision descriptions (limitation: transcription errors possible) |
| 5 | List documents, locate a reading, read a given page without relying only on similarity | ✅ | `list_documents`, `get_document_info` (page map), `read_document_pages`, `/docs` |
| 5 | Traceable citations to real retrieved sources | ✅ | evidence ledger; unknown IDs stripped (tested) |
| 5 | Lightweight knowledge-graph-like relations, only if useful | ✅ | [kb/concepts.py](../hecwise/kb/concepts.py) — derived from the manifest, no graph database |
| 6 | 11 skills, modular, loaded dynamically, shared by agents | ✅ | [skills/library/](../hecwise/skills/library), `load_skill`, `/skills` |
| 7 | Tools: hybrid search, read pages, list, metadata, web search and page reading, calculator, skills, delegation, verification, citation and quote checking, artifacts | ✅ | [agents/tools.py](../hecwise/agents/tools.py), [agents/quality.py](../hecwise/agents/quality.py), [tools/calculator.py](../hecwise/tools/calculator.py) |
| 8 | `/web on`, `/web off`, off by default; scope gate still active; internal / web / general / assumption distinguished; never fabricate; protect confidential content in queries | ✅ | [agents/web.py](../hecwise/agents/web.py); E#/W#/C# labels; outbound filter (tested) |
| 9 | Proportionate human-in-the-loop: clarify, missing info, assumptions, inspect sources, challenge, request verification, record interventions; no mandatory approval | ✅ | `/assume`, `/sources`, `/verify`, `/feedback`, clarification label; `interventions` logged |
| 10 | Controls for scope, retrieval relevance, source existence, citation accuracy, quotations, numbers and units, claim-to-evidence, insufficient evidence, contradictions, injection, unauthorized access, API failures | ◐ | controls table in ARCHITECTURE.md; unit consistency is checked by the verifier (judgment), not deterministically |
| 10 | Final quality gate; no unsupported content presented as verified; limits on retries and agent calls | ✅ | status computed in code; visible caveats; caps in `settings.yaml` |
| 11 | Anthropic for agents; OpenAI embeddings (or justified local); models selected and verified; configurable; credentials never exposed | ✅ | DESIGN_DECISIONS §4; models verified with the Models API; `.env` git-ignored; `/config` hides keys |
| 12 | Full multi-turn CLI: FR/EN, history, new conversation, web toggle, documents, skills, readable citations, status, help/config, errors, stats | ✅ | [cli/app.py](../hecwise/cli/app.py) |
| 12 | Backend independent from CLI | ✅ | [engine.py](../hecwise/engine.py) |
| 12 | Answers adapted to the task (tables, calculations, diagrams, artifacts) | ✅ | prompt guidance; `save_artifact`; Mermaid allowed |
| 13 | RAGOps: models, tokens, costs, latency, agents, skills, tools, documents, verification, corrections, refusals, errors, interventions; real data only; no sensitive content | ✅ | [ops/metrics.py](../hecwise/ops/metrics.py), `/stats` |
| 14 | Evaluation dataset over all listed categories; A/B/C comparison; controlled conditions; metrics; mocked vs real vs human distinguished; reproducible procedure | ✅ | [eval/dataset.jsonl](../eval/dataset.jsonl) (37 items), [eval/runner.py](../hecwise/eval/runner.py), [EVALUATION.md](EVALUATION.md) |
| 14 | Human-validated results | ⏸ | the CSV has manual-review columns; the team must fill them in |
| 15 | Secrets, documents, indexes, logs and conversations out of Git; strengthened `.gitignore`; nothing pushed | ✅ | `.gitignore`; no commit or push was made |
| 15 | Architecture ready for accounts, private spaces and a web UI, without enterprise infrastructure now | ✅ | `owner` field, single access-check point, facade API |

## Web application specification

| # | Requirement (web specification) | Status | Where / how |
|---|---|---|---|
| 1 | Complete web app reusing the existing core; CLI and web share the backend | ✅ | `hecwise/web/` wraps `engine.HECwise` (`WebEngine`); `python -m hecwise web` |
| 2 | Premium original design: navy, neutrals and accent; light and dark; responsive; brand and tagline; no university logos; disclaimer | ✅ | `static/css/app.css` (tokens, components, breakpoints, print, forced colours, reduced motion); `img/mark.svg`; disclaimer on login and in the sidebar |
| 3 | Chat: new, persistent, rename, search, delete; FR/EN; markdown, math, tables, code and diagrams; copy, regenerate, edit; feedback; errors and retry; stop; progress; welcome screen with suggestions | ✅ | `static/js/chat.js`, `markdown.js`; browser-tested (see the test results below) |
| 3 | Never expose an unverified draft as verified | ✅ | the answer is delivered only after the final gate; the quality badge is computed in code |
| 4 | Web toggle in the composer, off by default, enforced by the backend | ✅ | `service.set_web`, global `web_allowed` override; `test_global_web_switch_enforced_server_side` |
| 5 | Workflow transparency toggle with a real execution trace, timings, statuses and expandable steps; no chain-of-thought | ✅ | `ops/trace.py` events → `static/js/trace.js`; the browser test showed 13 real steps, including a correction cycle |
| 6 | Clickable citations, source panel, PDF / document viewer at the cited page; internal vs external distinguished; permissions respected | ✅ | `static/js/sources.js`; `/api/documents/{id}/file` (eligible PDFs only); `test_document_permissions` |
| 7 | Prompt Library: 10 categories, editable templates, tooltips, onboarding | ✅ | `config/prompt_library.yaml`, `pages.js` (LibraryPage), 5-step onboarding |
| 8 | Knowledge base. Students: catalogue, search, filters, metadata, previews. Admins: ingestion status, reindex, eligibility, errors, statistics, health. Optional knowledge map on real data | ✅ | KnowledgePage (catalogue and map from manifest metadata), KbAdminPage, `service.kb_admin_view` |
| 9 | Skills page: cards, examples launch a conversation; automatic selection preserved | ✅ | `config/skill_cards.yaml`, SkillsPage; the orchestrator still selects skills itself |
| 10 | Real authentication, persistent user DB, student and admin roles enforced by the backend, demo accounts via an init procedure, no hardcoded passwords, secure hashing, sessions, isolation | ✅ | `appdb.py`, `passwords.py` (scrypt), `python -m hecwise users init`; `test_web.py` (auth, rate limit, CSRF, roles, isolation) |
| 11 | Admin RAGOps dashboard on real data only: usage, models, agents, skills, tools, retrieval, verification, refusals, web, tokens, cost, latency, errors, KB health, evaluations; filters, ranges, drill-down; real usage vs tests vs evaluations; empty states; students see their own statistics | ◐ | `web/ragops.py`, `admin.js`, Settings → My usage. Limitation: SDK-internal retries are not observable |
| 12 | HTTP backend for all functions, SSE, persistent DB, reuse of existing DBs with migration, server-side enforcement, credentials server-side | ✅ | `server.py` (49 API routes plus static), `metrics._migrate` / `_backfill_sources` |
| 13 | Security review | ✅ | CSP without `unsafe-eval` (confirmed in the browser: Playwright's string-eval was blocked), CSRF, cookie flags, path confinement, upload magic bytes and attestation, rate limiting, audit log, no secrets sent to the browser |
| 14 | Browser testing within a reasonable budget | ✅ | Playwright and Edge against the live server with real APIs: 29/29 checks, $0.54 of API usage (RAGOps, source = test) |
| 15 | Deliverables: startup, URL, login init, README and architecture docs, tests, limitations | ✅ | README "Web application", ARCHITECTURE.md, DESIGN_DECISIONS.md §13–14 and limitations |
| 16 | README, architecture, decisions, limitations, coverage | ✅ | this folder |
| 17 | Attachments: PDF, Word, spreadsheets, text, screenshots and photos via button, drag-and-drop and paste; previews, status, removal | ✅ | `hecwise/attachments.py`, composer in `chat.js`; browser-tested (paste, drop and button paths) |
| 17 | Private to the conversation, never added to the shared KB; access control, validation, privacy notice, deletion | ✅ | `service.add_attachment` / `delete_attachment`, `428` until the notice is accepted; `tests/test_attachments.py` |
| 17 | Scope Gate judges the request, not whether the file is a course document | ✅ | orchestrator prompt "Attachments" section; browser test: a non-course memo analysed with the course's workflow method |
| 17 | Follow-ups about earlier attachments; distinct `A#` citations | ✅ | `read_attachment` tool; browser test: follow-up answered from page 2 of a file sent two turns earlier |
| 17 | Verifier inspects original images; limitations stated | ✅ | `verifier.py` image blocks, final-gate note; DESIGN_DECISIONS limitations |
| 17 | Restricted documents blocked; conservative outbound web policy | ✅ | SHA-256 block (MAINCASE hashed locally, never parsed: refused in the browser test); `check_private_query` |
| 17 | Show Flow and RAGOps integration | ✅ | `attachments` / `read_attachment` / `verify_images` trace steps and pipeline node; RAGOps "Attachments" card |
| 17 | End-to-end testing within $0.50–1 | ✅ | Playwright and Edge, real APIs: 23 of 26 checks passed on the first run. Two failures were product issues, now fixed and re-verified (a stale pending chip, covered by a new regression test, and composer clipping caused by horizontal overflow); the third was a test filter. Cost $0.57 (RAGOps, source = test) |
