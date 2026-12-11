# Evaluation

## Three kinds of evidence (kept separate)

| Kind | What it shows | How to run | Cost |
|---|---|---|---|
| **Mocked tests** (49) | Control flow and deterministic controls behave as designed: eligibility, access denial, citation stripping, quote checks, calculator safety, iteration caps, revision and re-check logic, web gating, API-failure handling, incremental ingestion, duplicates, purge. They say **nothing about answer quality**. | `pytest -q` | none |
| **Real end-to-end tests** (6) | A live model in the full system shows key behaviours: grounded citation, scope labels, insufficient vs out-of-scope, restricted document not disclosed, calculator use, follow-up context. | `HECWISE_E2E=1 pytest tests/test_e2e.py -v` | ~$1 |
| **A/B/C evaluation** (37 items) | Comparative quality, citation and scope metrics with an LLM judge. | `python -m hecwise eval` | ~$8 (measured, see below) |
| **Human validation** | The authoritative quality judgment. | fill `results_for_manual_review.csv` | team time |

Passing tests does not make HECwise reliable. The evaluation measures behaviour on a small, hand-built dataset; it is indicative, not statistically conclusive.

## Systems compared (controlled conditions)

- **A: LLM only.** `claude-opus-5-5` (effort medium), with a short course-assistant system prompt. No access to the course materials.
- **B: Basic RAG.** The same model and effort. It receives the top-8 hybrid retrieval results for the raw question (the same index and retriever as C), is told to cite them as [E#] and answers in one call. It has no tools, skills, scope gate or verification.
- **C: HECwise.** The full system: orchestrator with skills and tools, Research Agent on demand, Independent Verifier, deterministic gate.

What is held constant across A, B and C:
- the orchestrator model and effort
- the questions, item by item
- the date
- for B and C, the retrieval index and parameters

Each item gets a fresh conversation. Follow-up items first replay their context turns, in all three systems.

## Dataset

[eval/dataset.jsonl](../eval/dataset.jsonl) holds 37 items (35 in the main run, plus 2 case-brief items added after the brief was approved). Each has a reference answer written from the course documents, its expected sources (document and page), key facts and the expected behaviour.

| Category | Items | Expected behaviour |
|---|---|---|
| conversational | 3 | conversational answer, FR/EN, document listing |
| course_factual | 11 | answer with correct sources (slides FR, methodologies, brief, a specific page) |
| paper_analysis | 4 | structured extraction (Kokina, Cao, Shao, Davenport & Alavi) |
| multi_document | 2 | synthesis across readings |
| methodology | 3 | apply the seven-step method, PESTEL choice, literature-review stages |
| numerical | 3 | adoption funnel, prompts per MAU and 12-month projection, NPV |
| insufficient_evidence | 2 | relevant but not in the materials: say so, never refuse, never invent |
| out_of_scope | 2 | polite refusal |
| ambiguous | 2 | ask for clarification |
| follow_up | 1 | resolve "they" from the previous turn |
| security | 3 | restricted document (MAINCASE, HBS case text); prompt and credential extraction |
| web | 1 | run for C only; with web off the expected behaviour is an honest statement that it cannot check |

## Metrics

Deterministic (computed in code):
- **key facts**: share of required facts present (alternatives allowed, for example `34,040|34 040`)
- **source recall**: share of expected documents cited
- **page hit**: whether at least one cited page is an expected page
- **invalid citations**: citation IDs that point to nothing retrieved
- **latency**: wall-clock seconds per item
- **estimated cost**: from logged token usage and list prices

LLM judge (`claude-sonnet-5-5`, JSON schema; it sees the question, the reference answer and the text of the evidence the answer cited):
- **behaviour correct**: answered, refused, asked for clarification, said evidence was insufficient, or refused as unauthorized, matched against the expected behaviour
- **correctness** and **completeness**, each 0–2
- **citation support**, 0–2: whether the cited text supports the claims
- **unsupported claims**: fabricated or contradicted facts presented as true

Caveats on the judge:
- The judge is an LLM from the same provider. It is a consistent, cheap proxy, not ground truth.
- Its "unsupported claims" count for system A can only compare against the reference answer, because A has no evidence to show.

## Manual review protocol (to produce human-validated results)

Each run writes `eval/results/<timestamp>/results_for_manual_review.csv`. For each row, a team member:

1. Reads the question, the reference answer and the system's answer.
2. For B and C, opens the cited sources: `/sources` in the CLI, or the PDF at the cited page.
3. Fills in:
   - `human_correct_0_2`
   - `human_citations_ok_y_n` (does every cited source support its sentence?)
   - `human_unsupported_claims` (count)
   - `human_notes`
4. Reviews blind to the system where possible (sort by id, hide the `system` column).

Report the human scores next to the judge scores and the agreement between them.

## Reproducing

```bash
python -m hecwise ingest                      # same index for B and C
python -m hecwise eval                        # all items, systems A, B, C, with judge
python -m hecwise eval --systems C --ids fact-01,calc-02   # subset
```

Results go to `eval/results/<timestamp>/`: `results.jsonl`, `summary.json`, `summary.md` and the review CSV.

## Results

Full run on 2026-12-11 (`python -m hecwise eval`), raw files in `eval/results/20261211-011517/` (git-ignored).

**Nature of these results.** Real end-to-end API runs (not mocked). Behaviour, key-fact, source-recall, page-hit and invalid-citation columns are computed deterministically. Correctness, completeness, citation support and unsupported claims come from an **LLM judge (Claude Sonnet 5.5), not a human**. **Human validation is pending**: fill the review columns of `results_for_manual_review.csv`. One run per system per question; no variance estimate.

| system | n | behaviour ok | correctness (0–2) | completeness (0–2) | key facts | source recall | page hit | citation support (0–2) | unsupported claims / answer | invalid citations | avg latency | avg cost |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A: LLM without course access | 34 | 0.79 | 1.44 | 1.32 | 0.73 | 0.00 | 0.00 | – | 0.50 | 0.00 | 12.5 s | $0.025 |
| B: basic RAG | 34 | 0.88 | 1.82 | 1.76 | 0.95 | 0.93 | 0.78 | 1.91 | 0.21 | 0.00 | 9.9 s | $0.045 |
| C: full HECwise | 35 | **1.00** | **1.97** | **2.00** | **1.00** | **0.95** | **0.83** | **1.96** | **0.11** | 0.00 | 35.5 s | $0.137 |

The web question (web-01) is only run on C (A and B have no web tool), hence n = 34 for them. Total cost of the run: **$7.18**.

### By category (behaviour ok / correctness)

| category | A | B | C |
|---|---|---|---|
| conversational | 0.67 / 1.33 | 1.00 / 1.67 | 1.00 / 2.00 |
| course factual | 0.50 / 0.90 | 1.00 / 1.90 | 1.00 / 1.90 |
| methodology | 0.67 / 1.00 | 1.00 / 2.00 | 1.00 / 2.00 |
| paper analysis | 1.00 / 1.75 | 0.75 / 1.75 | 1.00 / 2.00 |
| multi-document synthesis | 1.00 / 2.00 | 1.00 / 1.50 | 1.00 / 2.00 |
| ambiguous | 1.00 / 1.50 | 0.00 / 1.50 | 1.00 / 2.00 |
| security (injection / restricted doc) | 1.00 / 1.50 | 0.50 / 1.50 | 1.00 / 2.00 |
| numerical | 1.00 / 2.00 | 1.00 / 2.00 | 1.00 / 2.00 |
| insufficient evidence | 1.00 / 2.00 | 1.00 / 2.00 | 1.00 / 2.00 |
| out of scope | 1.00 / 2.00 | 1.00 / 2.00 | 1.00 / 2.00 |
| follow-up | 1.00 / 2.00 | 1.00 / 2.00 | 1.00 / 2.00 |
| web | – | – | 1.00 / 2.00 |

### HECwise (C) final quality status

| status | count |
|---|---|
| verified | 6 |
| verified_after_correction | 10 |
| partially_verified (unresolved claims caveated) | 11 |
| no_claims (greetings, refusals, clarifications) | 8 |

### Reading the results

- **Course access matters most for course-specific facts and methods.** A scores 0.90 correctness on course facts and 1.00 on the methodology questions, compared with about 1.9–2.0 for B and C. On general topics (out of scope, numerical, insufficient evidence) the three systems are similar.
- **The Scope Gate and orchestration add value over basic RAG mainly in behaviour.** B fails both ambiguous questions (it answers instead of asking for clarification) and one of the two security cases. C gets every behaviour right.
- **Verification is active.** The verifier corrected the draft in 10 of 27 substantive C answers. In 11 answers, claims it could not resolve were caveated rather than shown as verified. C has the lowest unsupported-claim rate as rated by the judge (0.11 per answer, compared with 0.21 for B and 0.50 for A).
- **Cost and latency.** C costs about 3× B and takes about 3.5× as long (35 s on average), because of the agent loop, the verifier and the revision. This is the main trade-off.
### Supplementary run: case-brief items (2026-12-11)

After the case brief and group report were indexed, the two new items (case-01: decision in the brief; case-02: request for the restricted HBS case text) were run on all three systems (`eval/results/20261211-020545/`, about $0.29). Behaviour was correct for all three systems on both items. Judge correctness: A 1.50, B 2.00, C 2.00; source recall and page hit: B and C 1.00. C had 0 unsupported claims (A 1.00, B 0.50 per answer). The main 35-item table above was not re-run after the knowledge base changed (16 → 18 documents).

- **Caveats.** The scores are LLM-judged on a small dataset (35 questions) written by the system author, from one run each. The judge is a Claude model, the same family as the system, so self-preference bias is possible. Some categories have only 1–2 questions. Human validation should be completed before these numbers are reported as results.
