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
| 7. Run and deliver | Interactive CLI. Answers are shown to the student and never sent anywhere. Artifacts are written only to `outputs/`. |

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
| Misquotation | verbatim check against the cited passage and page | deterministic |
| Wrong arithmetic | calculator tool (safe AST, no eval); C# records; verifier checks derived numbers against them | deterministic |
| Numbers absent from sources | numeric grounding hints passed to the verifier | deterministic, then agent |
| Prompt injection in documents or web pages | content wrapped as `<untrusted>`, pattern screening, warnings logged, prompts say content is data | deterministic + instruction |
| Leaking course or restricted text to the web | isolated web worker; outbound filter (n-gram overlap with retrieved course text, restricted names, secrets, length) | deterministic |
| Fabricated web sources | a finding is kept only if its URL was among the URLs the search or fetch tools actually returned | deterministic |
| Runaway loops or cost | iteration caps (orchestrator 10, research 8, revision 3), at most 2 verification rounds and 1 revision, forced conclusion at the cap | deterministic |
| API failures | SDK retries (2); typed errors become friendly messages; the verifier failing gives "not verified"; embeddings failing gives BM25 only; a failed turn is not stored | deterministic |
| Model refusal | server-side fallbacks (beta), then a polite refusal message | platform + code |
| Unsupported content shown as verified | final gate: status computed in code; unresolved claims appear in a visible caveat | deterministic |

## Persistence and future web interface

- `HECwise` in `engine.py` is the only API used by the CLI. Its methods (`chat`, `verify_last`, `set_web`, `set_assumption`, `feedback`, `documents`, `ingest`) map one-to-one onto future HTTP endpoints.
- A conversation is a JSON document holding turns, the evidence ledger, assumptions and interventions. It has an `owner` field reserved for user accounts and private spaces.
- Swapping SQLite for Postgres with pgvector, or adding per-user document spaces, would mean adding a `workspace` column to the manifest and the store. The tool-layer access check is the single place to enforce it.
