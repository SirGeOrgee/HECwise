# Design decisions, limitations and open issues

## Key decisions

### 1. Three agent roles, used adaptively, with no separate analysis or routing agent
The course rule is that "not every step needs its own agent. Each agent adds cost and a chance of error." The Orchestrator therefore does scope gating, retrieval for simple questions, analysis and synthesis itself. Subagents exist only where they bring one of the three benefits the course names:
- **Research Agent:** a clean context for reading-heavy, multi-document work.
- **Verifier:** independence. It never sees the orchestrator's reasoning, only the question, the draft and the cited evidence.
- **Web worker:** privacy isolation.

The orchestrator decides when to delegate, and code decides when to verify (see 6). A greeting costs one call; a multi-paper synthesis can use all of them.

### 2. Scope Gate inside the orchestrator, with security in code
- The gate distinguishes six labels: *conversational*, *in_scope*, *insufficient_evidence*, *needs_clarification*, *out_of_scope* and *unauthorized*. It uses the conversation history, so follow-ups such as "and for auditors?" are understood in context rather than rejected.
- The prompt states explicitly that *missing information is not out of scope*.
- The label comes back in a machine-readable tag (`<hecwise scope="…" verify="…"/>`). Code strips it and logs it, which avoids an extra classifier call.
- Security never depends on the label. Restricted documents cannot be read because the tool layer refuses them. Web access is not offered as a tool while it is off. File writes are confined to `outputs/`.

### 3. A manual agent loop on the Messages API, not a framework
- HECwise needs inline control of every call: deterministic access checks, per-tool logging, hard iteration caps, a stop tool for structured hand-off, parallel execution of slow tools, and graceful degradation.
- A ~100-line loop (`agents/loop.py`) is easier to audit than LangChain or LlamaIndex, and the course explicitly favours understanding the building blocks.
- Managed Agents (hosted) was considered and rejected for this prototype. The knowledge base and the access-control code must stay on the student's machine, and confidential documents must not be mounted into a hosted sandbox.

### 4. Model selection (verified against the live Models API on 2026-12-11)

| Role | Model | Rationale |
|---|---|---|
| Orchestrator | `claude-opus-5-5`, effort `medium` | The hardest reasoning in the system: scope judgment, synthesis, methodology application, deciding when to delegate. Opus 5.5 is $4/$20 per MTok. Medium effort keeps latency and cost reasonable. `high` is one config line away. |
| Research and Verifier | `claude-sonnet-5-5`, effort `medium` | Reading-heavy and checking work. Half the price of Opus; a strong reader. A different model from the orchestrator also gives the verifier some independence. |
| Web worker | `claude-sonnet-5-5`, effort `low` | Search and summarise with strict output rules. |
| Visual pages at ingestion | `claude-haiku-5-5` | Transcribing ten diagram or slide pages cost under $0.01. |
| Eval judge | `claude-sonnet-5-5` | Consistent structured grading at low cost. |
| Embeddings | OpenAI `text-embedding-3-large` at 1024 dimensions | Strong multilingual (FR/EN) retrieval. Embedding the whole corpus costs about $0.03, and queries cost fractions of a cent. A local model was considered (which would avoid sending text to a second provider). It was not chosen because these documents are authorized for external processing, and quality on French and English mattered more. Switching is a config and `Embedder` change. |

Other settings:
- **Prompt caching:** an explicit breakpoint on the system prompt (tools plus system are reused across turns) and automatic caching of the growing tool loop.
- **Server-side refusal fallbacks** (beta) are enabled and can be turned off in config. All models and parameters live in `config/settings.yaml`, with environment overrides.

### 5. Retrieval: SQLite FTS5 and NumPy instead of a vector database
- About 600 chunks fit in memory, and exact cosine search takes milliseconds.
- A single SQLite file provides persistence, BM25 (FTS5), page text for verification and incremental updates, with no server to run.
- Reciprocal Rank Fusion is robust without tuning score scales.
- Multi-query input (FR and EN phrasings) addresses the French slides and English readings. Measured during development: French and English queries both retrieve the right slides and readings.
- Page-level chunk boundaries are a deliberate trade-off. Exact page citations matter more than the occasional chunk that splits an idea across two pages; the verifier and `read_document_pages` see whole pages.

### 6. Verification is proportionate, but documentary claims are always checked
- **Deterministic checks run on every answer:** citation IDs must exist, quotations must be verbatim, and numbers must be grounded.
- **The independent verifier runs when** an answer cites sources and either is substantive or contains numbers, or when the orchestrator flags `verify="recommended"`, or when the user types `/verify`. It does not run on greetings, clarifying questions and refusals.
- **When the verifier flags problems:** exactly one revision, then one re-check. Whatever is still unsupported is shown to the user in a visible caveat, one line per statement: the kind of problem (not found in the cited source, only partly supported, citation incomplete, contradicted, quotation not word for word), the cited source and the verifier's reason. An incomplete citation is sent back as such, so the revision can add the missing page instead of deleting a correct statement. Recommendations and designs the answer proposes are not treated as documentary claims; only what they attribute to a source is checked. The quality status is computed by code, so an answer is never labelled *verified* unless the verifier actually confirmed it.
- **The course's own principle applies:** a valid citation ID does not prove support. That is why the verifier reads the cited text, including the whole page around a passage.

### 7. Evidence ledger and IDs instead of free-form citations
- The model never writes bibliographic references. It writes `[E3]`, and code maps E3 to the passage that was actually retrieved (document, page, chunk).
- Because of this, a fabricated reference cannot be rendered: unknown IDs trigger a revision, then are stripped.
- IDs persist across turns, so follow-ups can reuse earlier evidence. The ledger is saved with the conversation.

### 8. Web research is isolated and screened
- The orchestrator or research agent sends only a short question. A deterministic filter blocks:
  - verbatim course text (12-word n-gram overlap with retrieved passages)
  - names of restricted documents
  - credential-like strings
  - queries over 400 characters
- The worker uses Anthropic's server-side web search and fetch tools (no extra API key or vendor). Its findings are kept only if the URL is among those the tools really returned.
- Web access is off by default and toggled per conversation.

### 9. Human-in-the-loop that stays conversational
- There is no approval step before ordinary answers. HECwise is an academic assistant that never takes external actions.
- The human levers are:
  - clarifying questions when a request is materially ambiguous
  - `/assume` for explicit assumptions, injected into every turn
  - `/sources` to inspect evidence
  - `/verify` to request an independent check without regenerating the answer
  - `/feedback`
  - free-form challenges ("are you sure about the 95 %?")
- These interventions are recorded on the conversation and in RAGOps.

### 10. Skills: the 11 requested capabilities kept, written from the course documents
- Each skill is a `SKILL.md` with frontmatter (name, description, which agents use it, source documents) and a method body.
- Only the one-line descriptions sit in the orchestrator prompt; the body is loaded on demand. This is the "progressive disclosure" principle from the *Extending Claude* slides.
- The workflow-design, literature-review, landscape-monitoring and verification skills paraphrase the professor's documents. They include the seven steps, the four-stage protocol, the Alert/Trend/Opportunity vocabulary and "you must not trust them".
- Overlaps were resolved by role rather than by merging:
  - *research-evidence* is the Research Agent's core method.
  - *evidence-verification* is the Verifier's core method.
  - *case-study-analysis* (decision-centred) is distinct from *strategic-analysis* (framework-centred).

### 11. Conversation memory
- Previous turns are replayed as user text plus final answer text (up to 12 turns). Old tool traffic and thinking blocks are not replayed.
- This keeps each request small and append-only within a turn, which is compatible with the API's preserved-thinking rules.
- Earlier evidence IDs are listed in a `session_state` block, so the model can cite them or re-read them.
- Per-turn state (date, web toggle, assumptions) goes in the user turn, never in the system prompt, so the cache prefix stays byte-stable.

### 12. Observability without storing sensitive content
RAGOps stores ids, page references, counts, models, tokens, cost estimates, latencies, scope labels, verification outcomes, events (refusals, access denials, injection warnings, fallbacks, interventions) and errors. By default it does not store question text: `log_user_text: false` keeps only the length and a hash. It never stores document text. Conversations are saved locally for `/resume` and can be disabled with `save_conversations: false`.

### 13. Web application: one backend, FastAPI + SSE, and a frontend with no build step
- **One backend.** The web app wraps `engine.HECwise` instead of re-implementing it, so the CLI and the web share the agents, controls and quality gate. Only persistence differs (`WebEngine.persist`).
- **SSE rather than WebSockets.** Traffic is one-way: progress events and then the final answer. SSE gives replay after reconnect (`?after=n`) and runs over plain HTTP, with no extra protocol to secure. Cancel is a separate POST.
- **No token streaming of the answer.** The answer is shown only after deterministic checks and verification. Streaming draft tokens would show unverified text, which the specification forbids. The live trace keeps the wait readable.
- **Frontend:**
  - Preact and htm as ES modules, with every library vendored under `static/vendor/`: marked, DOMPurify, KaTeX, highlight.js, Mermaid, Inter and Source Serif 4 fonts, with their licences.
  - There is no Node toolchain and no CDN. The app runs offline, and the strict CSP (`script-src 'self'`, no `unsafe-eval`) holds.
  - Markdown is sanitised with DOMPurify. Mermaid runs with `securityLevel: strict`, and its output is sanitised again.
- **SQLite for accounts and conversations** (`data/app.sqlite`, WAL mode). This matches the local-prototype scope. The existing `ragops.sqlite` is reused and migrated in place (it gains `user_id` and `source` columns), not replaced.
- **Design.** The visual identity is original:
  - deep navy, warm paper neutrals and a brass accent
  - serif display type
  - a "w" mark whose last stroke rises like a check
  
  It uses no university logos or names in the brand, and a disclaimer appears on the login screen and in the sidebar.
- **Charts** follow a validated categorical palette, run through the dataviz validator for both the light and the dark (#101b30) surface. Each chart has a legend, a tooltip and a table view, and a single axis.

### 14. Server-side enforcement first
Roles, conversation ownership, document eligibility, the web switch, quotas, the message length and upload attestation are all checked by the server. The frontend only mirrors them, for usability. The administrator's switch is a convenience over `config/documents.yaml`:
- Edits are textual and validated by re-parsing, with rollback on failure.
- The switch refuses restricted documents and documents not authorized for external AI processing.
- Granting that authorization remains a deliberate edit of the manifest by the data owner.

### 15. Attachments as private evidence, not as knowledge-base documents
Uploaded files extend one conversation; they never modify the shared KB, which only administrators manage.
- **No embedding, no new agent.** Files are small and conversation-scoped, so pages are given directly (inline, or on demand through one new tool) instead of being indexed. This keeps the KB, the hybrid RAG and the agents unchanged and makes deletion complete.
- **Scope stays about the request.** The Scope Gate judges whether the task relates to the course (e.g. "analyse this memo with the variance-analysis method"), not whether the file is a course document.
- **Controls in code.** Ownership, the notice acknowledgement, type and size limits, the restricted-hash block, the per-conversation limit and the outbound query filter are enforced by the server. The filter is deliberately conservative: it can block a harmless query, never the reverse by design.
- **Distinct citations.** `A#` keeps attachment evidence separate from course (`E#`) and web (`W#`) sources in the answer, the source panel and the verifier.

## Limitations (honest list)

- **Small corpus.** There are 18 documents (16 course documents plus the case brief and the group report). Many professional questions will fall under "insufficient evidence" or general knowledge. That is by design, but it limits usefulness.
- **The scope gate is a model judgment.** It can mislabel edge cases. Security does not depend on it.
- **The verifier is also an LLM.** It reduces unsupported claims but cannot guarantee their absence, and it judges only against the evidence it is given. A claim with no citation, presented as general knowledge, is not checked.
- **Visual pages** (the diagram and some slides) are model-generated descriptions. They are flagged in citations but could contain transcription errors.
- **Parsing artefacts** remain in a few places: glued words in the Shao et al. PDF were mostly repaired, and some slide layouts are imperfect.
- **Cost and latency.** A verified course answer typically takes 20–60 s and $0.05–0.25 with Opus as orchestrator, because of the verification and revision rounds. Switching the orchestrator to Sonnet 5.5 roughly halves the cost; this was not evaluated.
- **Cost estimates** use list prices cached in `settings.yaml` (2026-11). The provider invoice is authoritative.
- **Web research** depends on the server-side search tool; snippet-level evidence is weaker than a full page read. No `web` evaluation item was run with web on by default (see EVALUATION.md).
- **Licensing.** The Cao et al. (JFE) PDF carries a publisher notice that reserves text-and-data-mining and AI-training rights. It is indexed for course retrieval (not training), flagged with a `license_note`, and can be excluded with one line in the manifest. The project owner confirmed on 2026-12-11 that the course licence covers this use.
- **Web app is a local prototype.** It runs on one process with SQLite and in-memory run state: a server restart drops running answers, while saved conversations persist. It needs HTTPS and a deployment review before network exposure. There is no password-reset e-mail flow; an administrator resets passwords.
- **Cancelled turns.** Tokens of a model call interrupted mid-stream are not recorded in RAGOps, so the cost of stopped answers is slightly under-reported.
- **Transient API retries** happen inside the Anthropic SDK and are not individually observable. RAGOps reports server-side model fallbacks, user regenerations and errors instead.
- **Knowledge map.** It is derived from curated manifest topics and skill sources, not from the documents' content. It shows only what the metadata states.
- **Attachments.**
  - No `.doc`, `.xls` or HEIC; Excel formulas are not recalculated (the cached values are read, with a warning); embedded images inside Word files are not analysed.
  - At most 5 image-only PDF pages per file are rendered for vision; further scanned pages are not readable.
  - Attachments are not semantically searched: the agents read them page by page. Very long files therefore cost more tokens per turn than KB retrieval.
  - Readings of photos and screenshots are model judgements. The verifier checks them against the image, but this is still an LLM check; the answer says so.
  - The outbound web filter is heuristic (n-grams, figures, file-name words, identifiers): it can block harmless queries, and a paraphrase that shares none of these signals is not detected.
  - Answers given before an attachment was deleted keep their text, which may contain derived information. The note says so; the text is not rewritten.
  - The CLI has no attach command; attachments are a web-app feature.
- **Browser PDF viewer.** The PDF view uses the browser's built-in viewer (`#page=N`). The page-text tab is the fallback and highlights the cited passage.

## Open issues and next steps

1. *(Resolved 2026-12-11.)* The case brief and the group report were approved and indexed; MAINCASE stays restricted until written authorization.
2. Human validation of the evaluation (fill in the `results_for_manual_review.csv` columns) before quoting results in the report.
3. A reranker (a cross-encoder, or Haiku as a cheap LLM reranker) could improve precision on long papers. It was not added because current retrieval quality was adequate in tests.
4. *(Done 2026-12-11.)* Web interface: see ARCHITECTURE.md, "Persistence and the web application".
5. Before any shared deployment: HTTPS, `HECWISE_COOKIE_SECURE=1`, a reverse proxy, backups of `data/`, and a fresh security review.
