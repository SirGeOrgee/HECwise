# HECwise architecture

HECwise follows the course's own design method. The seven steps of "Designing an agentic workflow" map onto it as follows:

| Step | HECwise |
|---|---|
| 1. System as a whole | Input: a student's question in natural language (FR/EN), plus conversation context. Output: a sourced answer for learning or analysis. |
| 2. Output | A conversational answer whose form fits the task (explanation, table, calculation, design). It carries citations (E#/W#/C#), a source list, a quality status and an optional artifact. |
| 3. Vocabulary | *Document*, *page*, *passage* (chunk), *evidence* (an ID given to anything an agent actually received), *claim*, *verdict* (supported, partially supported, unsupported, contradicted, not checkable), *scope label*, *quality status*. |
| 4. Workflow | Scope gate, then retrieval and analysis (optionally research or web), then deterministic checks, then independent verification, then revision, then the final gate. |
| 5. Each step | The main conversation is the Orchestrator. Methods are written once as skills. The Research Agent and the Verifier are subagents (their own context and independence). Retrieval, calculation and access control are deterministic code. |
| 6. Controls | Deterministic checks (eligibility, access, citations, quotations, calculator, outbound filter, caps); an independent reviewing agent; human judgment (/verify, /assume, /feedback); a run log (RAGOps). |
| 7. Run and deliver | Web application and interactive CLI over the same engine. Answers are shown to the student and never sent anywhere. Artifacts are written only to `outputs/`. |

## Components

```mermaid
flowchart LR
  U[Student / CLI] --> E[engine.HECwise]
  E --> O[Orchestrator agent<br/>Opus 5.5 · scope gate · reasoning]
  O -->|tools| T[Tool layer<br/>deterministic access control]
  T --> R[(Hybrid retriever<br/>embeddings + FTS5 BM25)]
  T --> C[Calculator]
  T --> S[Skills registry]
  T --> K[Concept map]
  T -->|delegate_research| RA[Research agent<br/>Sonnet 5.5, own context]
  RA --> T
  T -->|web_research, if /web on| W[Web worker<br/>isolated, server web search]
  O --> Q[Quality gate<br/>deterministic checks]
  Q -->|proportionate| V[Independent verifier<br/>Sonnet 5.5, fresh context]
  V --> Q
  Q -->|1 revision max| O
  E --> M[(RAGOps metrics)]
  R --- DB[(SQLite: documents, pages,<br/>chunks, FTS5, vectors)]
  I[Ingestion<br/>policy-gated] --> DB
  P[documents.yaml<br/>eligibility manifest] --> I
  P --> T
```

## One turn, step by step

```mermaid
sequenceDiagram
  participant S as Student
  participant O as Orchestrator
  participant T as Tools (code)
  participant RA as Research agent
  participant V as Verifier
  S->>O: question + session_state (date, web on/off, assumptions, earlier evidence IDs)
  O->>O: scope gate (conversational / in_scope / insufficient / clarify / out_of_scope / unauthorized)
  alt needs sources
    O->>T: search_knowledge_base, read_document_pages, load_skill, calculate …
    T-->>O: evidence labelled E#/C# (wrapped as untrusted data)
    opt demanding multi-document research
      O->>RA: delegate_research(task)
      RA->>T: searches / page reads (own budget)
      RA-->>O: structured findings (IDs validated in code)
    end
  end
  O-->>O: draft + <hecwise scope=… verify=…/>
  O->>T: deterministic checks (citation IDs exist, quotes verbatim, number hints)
  opt cited documentary or numerical claims
    O->>V: question + draft + full text of cited evidence only
    V-->>O: per-claim verdicts (JSON schema)
    opt problems found
      O->>O: one revision (may search again, max 3 rounds)
      O->>V: re-check the revised answer
    end
  end
  O->>S: answer + sources + quality status (+ caveat if anything remains unconfirmed)
```

### Proportionality: what runs and when

| Request | Orchestrator | Tools | Research agent | Verifier | Typical cost |
|---|---|---|---|---|---|
| Greeting, thanks, meta | 1 call | none | – | – | ~$0.03 |
| Out of scope / unauthorized | 1 call | none (access denied in code if tried) | – | – | ~$0.03 |
| Simple course fact | 2–3 calls | search, read page | – | if cited and substantive | $0.05–0.15 |
| Calculation | 2–3 calls | calculate (+ search) | – | if cited sources | $0.05–0.12 |
| Multi-document synthesis or paper comparison | 2–4 calls | search, skills | yes | yes | $0.20–0.50 |
| User types `/verify` | – | – | – | yes (no regeneration) | ~$0.03 |

## Knowledge base and retrieval

- **Parsing.** `pymupdf4llm` turns each page into Markdown, which keeps tables and headings. The code falls back to plain text when Markdown loses content. Glued words in LaTeX PDFs are re-split. Image-only pages (below 80 extractable characters, such as the agentic workflow diagram and some slides) are transcribed and described by Haiku 5.5. These pages are flagged `derived` and every citation discloses it.
- **Chunking.** Chunks are page-aware and heading-aware: they never cross a page, so every citation has an exact page. A slide is one chunk. A long page is split into windows of about 380 tokens with 60 tokens of overlap.
- **Store.** One SQLite file holds `documents`, `pages` (full text, for page reads and verification), `chunks` with float32 embedding BLOBs, and an FTS5 table (unicode61, diacritics removed) for BM25. Vectors are loaded into a NumPy matrix for exact cosine search, which takes milliseconds at about 600 chunks.
- **Hybrid search.**
  - Each query is run through both the semantic retriever and BM25.
  - The orchestrator is instructed to pass French and English phrasings, which handles the multilingual corpus.
  - The rankings are fused with Reciprocal Rank Fusion (k=60).
  - Filters: collection, document IDs, page range.
  - Diversity cap: at most 3 passages per document per search.
  - If embeddings are unavailable, search degrades to BM25 only and says so.
- **Locating documents without similarity search.** `list_documents`, `get_document_info` (which includes a page map) and `read_document_pages` reach documents and pages directly.
- **Incremental indexing.**
  - A file's sha256 is compared with the index: unchanged files are skipped, changed files are re-indexed.
  - Duplicates are detected by file hash and by extracted-text hash.
  - Manifest metadata edits are applied without re-embedding.
  - Documents whose permission is removed are purged.
- **Concept map.** A lightweight relation graph built from curated manifest topics, skill sources and co-occurrence (the `explore_concepts` tool). It is a navigation aid, not a store of evidence.

## Agents

| Agent | Model (configurable) | Context | Tools | Why it is a separate agent |
|---|---|---|---|---|
| Orchestrator | `claude-opus-5-5`, effort medium | conversation and its own tool results | search, read, list, info, concepts, calculate, load_skill, delegate_research, save_artifact, web_research (only when on) | central judgment; does most analysis itself |
| Research agent | `claude-sonnet-5-5`, effort medium | fresh: the task only | search, read, list, info, calculate, web_research (when on), submit_findings | a clean context for reading-heavy work keeps the orchestrator's context small; cheaper model for reading |
| Independent verifier | `claude-sonnet-5-5`, effort medium | fresh: question, draft and cited evidence only | none (structured JSON output) | independence: it has not seen the orchestrator's reasoning; "you must not trust it" |
| Web worker | `claude-sonnet-5-5`, effort low | fresh: the screened question only | server-side web search and fetch | privacy isolation: it never sees course text |

Skills are shared methodologies, not agents. The verifier always uses `evidence-verification`, the research agent always uses `research-evidence`, and the orchestrator loads skills on demand.

## Controls (where each lives)

| Risk | Control | Type |
|---|---|---|
| Restricted or unauthorized document | manifest policy, `_check_access` in the tool layer, never opened at ingestion; events logged | deterministic |
| Scope | Scope Gate in the orchestrator prompt, with six labels parsed from a machine-readable tag | agent judgment, logged |
| Invented citation | ledger lookup: unknown IDs trigger a revision, then are stripped from the display | deterministic |
| Citation that doesn't support the claim | independent verifier sees the cited text | agent (independent) |
| Misquotation | verbatim check against the cited passage and page: every word, in order; text from a neighbouring table cell or column may sit between words only at a layout break of the extracted PDF text, never a negation | deterministic |
| Wrong arithmetic | calculator tool (safe AST, no eval); C# records; verifier checks derived numbers against them | deterministic |
| Numbers absent from sources | numeric grounding hints passed to the verifier | deterministic, then agent |
| Prompt injection in documents or web pages | content wrapped as `<untrusted>`, pattern screening, warnings logged, prompts say content is data | deterministic + instruction |
| Leaking course or restricted text to the web | isolated web worker; outbound filter (n-gram overlap with retrieved course text, restricted names, secrets, length) | deterministic |
| Fabricated web sources | a finding is kept only if its URL was among the URLs the search or fetch tools actually returned | deterministic |
| Runaway loops or cost | iteration caps (orchestrator 10, research 8, revision 3), at most 2 verification rounds and 1 revision, forced conclusion at the cap | deterministic |
| API failures | SDK retries (2); typed errors become friendly messages; the verifier failing gives "not verified"; embeddings failing gives BM25 only; a failed turn is not stored | deterministic |
| Model refusal | server-side fallbacks (beta), then a polite refusal message | platform + code |
| Unsupported content shown as verified | final gate: status computed in code; unresolved claims appear in a visible caveat | deterministic |

## Persistence and the web application

```
browser (Preact SPA, no build step)                    python -m hecwise web  (FastAPI + uvicorn)
  chat · trace · source panel · PDF viewer   ──HTTP──▶  server.py   security middleware (CSRF, CSP, headers),
  library · KB · skills · settings · admin    ◀──SSE──              session auth, role checks, routes
                                                        service.py  runs (thread pool), quotas, overrides,
                                                                    KB admin + ingest job, document access
                                                        appdb.py    data/app.sqlite: users, sessions, prefs,
                                                                    conversations (state JSON), messages, audit
                                                        ragops.py   dashboard queries (ragops.sqlite + app.sqlite)
                                                            │
                                                            ▼
                                     engine.HECwise (same backend as the CLI): orchestrator, agents, tools,
                                     knowledge store, metrics (ops/metrics.py), trace scope (ops/trace.py)
```

- **One backend.**
  - `WebEngine` subclasses `engine.HECwise`. It only overrides `persist()`, so conversation state goes to `app.sqlite` instead of JSON files.
  - The orchestrator, agents, tools, eligibility policy and quality gate are the same code the CLI runs.
- **Execution trace.**
  - Each turn runs inside a `TurnScope` (`ops/trace.py`, a context variable). The scope holds token and cost accounting, the user id, the traffic source and a cancellation flag.
  - Real code emits structured events:
    - turn: `turn_start`, `scope`, `final_gate`
    - models: `llm_start` / `llm_end` (model, tokens, cost, latency)
    - tools: `tool_start` / `tool_end` (arguments summarised, hits with doc / page, calc records)
    - agents and checks: `agent_start` / `agent_end`, `checks`, `verify_decision`, `verify_start` / `verify_end` (claim verdicts), `revision_start` / `revision_end`
  - The browser renders only these events. No step is invented, and model reasoning is never sent. The models run with the API's default thinking display (`omitted`), so no reasoning text even reaches the server, and only operational facts are emitted.
- **Runs and streaming.**
  - `POST /api/conversations/{id}/messages` starts a run in a worker thread and returns a `run_id`.
  - `GET /api/runs/{id}/events?after=n` streams events by SSE and can replay them after a reconnect.
  - `POST /api/runs/{id}/cancel` sets the cancellation flag. It is checked before every model call, between stream events and at each loop iteration.
  - The final answer is delivered only after the quality gate. A cancelled turn is not saved.
- **Private attachments.** (`hecwise/attachments.py`; no new agent, table or index)
  - Upload: `POST /api/conversations/{id}/attachments` validates by content (magic bytes, Office zip limits, macros refused), checks the SHA-256 against restricted manifest documents, extracts text per page or sheet, and renders image-only PDF pages. Files go to `data/attachments/<user>/<id>/`; metadata lives in the conversation state. Nothing is embedded or written to the knowledge store.
  - A turn: `run_turn(attachment_ids=…)` builds an `AttachmentContext` limited to this conversation's live files. Small documents enter the prompt as `A#` evidence (ledger kind `attachment`), long ones as first pages plus a page map, images as image blocks. The `read_attachment` tool gives the orchestrator and research agent further pages and earlier files, wrapped as untrusted content.
  - Checks: the citation checks treat `A#` like `E#` (quotes checked against text pages); the verifier receives the original images for image evidence; the final gate adds a note when an answer rests on a visual reading. The web worker passes the attachment texts and names to `check_outbound_query`, which blocks queries that carry them.
  - Trace and RAGOps: an `attachments` event (files, mode, extraction time, warnings), `read_attachment` tool events and `verify_images`; RAGOps aggregates `attachment_uploaded` / `attachment_rejected` / `attachment_deleted` / `attachments_in_turn` events.
  - Deletion removes the files, scrubs ledger texts (`unavailable`) and stored message passages, and flags the message chips as deleted.
- **Authentication and authorization (server-side).**
  - Passwords are hashed with scrypt.
  - The session is a random token, stored only as a SHA-256 hash, in an `HttpOnly; SameSite=Strict` cookie, with a 12 h idle timeout and a 7 d maximum.
  - CSRF protection: every non-GET `/api/` request needs the `X-HECwise: 1` header, and its `Origin` must match.
  - Logins are rate-limited.
  - Every conversation query filters by `user_id`. Another user's conversation returns 404, the same answer as a missing one.
  - Admin routes depend on `admin_user`. The last administrator cannot be removed or demoted.
- **Documents.**
  - The catalogue lists only eligible, indexed documents.
  - Pages and PDFs go through the same eligibility policy as the tools.
  - A file is served only if it is an eligible PDF under `knowledge_base/`.
  - Restricted documents (MAINCASE) cannot be enabled from the UI, because `manifest_edit.set_ingest` refuses them in code.
- **Web access.**
  - The per-conversation toggle is stored server-side.
  - The global `web_allowed` override wins. When web is off, the web tool is not even offered to the model.
- **Limits.** One running answer per user, a global parallel-run cap, 8,000-character messages and student daily message and cost quotas. All are enforced in `service.check_quota`.
- **Traffic separation.** Every `turns`, `llm_calls` and `events` row carries `user_id` and `source` (web, cli, eval, test, ingestion). A migration added the columns and back-filled history: ingestion turn ids → ingestion, evaluation run windows → eval, everything else → cli. RAGOps filters by source, so tests and evaluations are never counted as real usage.
- **Credentials.** Credentials stay in `.env` on the server. The browser receives only `set` / `missing` flags.
