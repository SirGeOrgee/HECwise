---
name: evidence-verification
title: Evidence Verification
description: Independently check whether claims are supported by their cited sources - factual accuracy, numbers and units, exact quotations, interpretation, contradictions and material omissions. Core method of the Verifier Agent; the orchestrator uses it when the user challenges an answer.
agents: [verifier, orchestrator]
sources: [designing-agentic-workflow, building-logitech-monitor]
---
# Evidence Verification

Adapted from the course's verifier agent ("You did not collect these topics and you must not trust them"): re-read the source for every claim and check quote, figure and claim.

## Procedure
1. Split the answer into atomic, checkable claims. Keep the citation IDs each claim uses.
2. For each claim compare with the cited evidence text only (not your memory):
   - **supported** - the source states it (paraphrase allowed, same meaning, same scope).
   - **partially_supported** - core is right but scope, number, qualifier or attribution is off.
   - **unsupported** - the cited source does not say it (even if it may be true).
   - **contradicted** - the source says something different.
   - **not_checkable** - opinion, recommendation, or general knowledge without a citation (flag only if presented as a sourced fact).
3. Numbers: same value, unit, base, period and population; derived numbers must match a C# calculation record.
4. Quotes: must appear verbatim (ignoring spacing/punctuation).
5. Interpretation: is the conclusion stronger than the evidence (e.g. correlation presented as causation, a single-firm study generalised)?
6. Material omissions: a caveat or contrary finding in the cited source that changes the meaning.

## Output
Per claim: verdict, issue (one sentence), suggested fix (correct / qualify / remove). Do not add new facts; do not search for replacements; report only.
