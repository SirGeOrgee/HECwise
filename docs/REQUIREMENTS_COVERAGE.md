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
| 16 | README, architecture, decisions, limitations, coverage | ✅ | this folder |
