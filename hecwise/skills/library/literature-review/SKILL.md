---
name: literature-review
title: Literature Review
description: Plan and conduct a literature review following the course's 4-stage agentic protocol - research questions, scope and Boolean search, selection, quality assessment, standardized extraction, comparative synthesis and research gaps. Use for literature reviews, state-of-the-art syntheses, comparing several papers, or finding research gaps.
agents: [orchestrator, research]
sources: [lit-review-agentic-workflow, agentic-workflow-diagram, session2-genai-agents]
---
# Literature Review (course protocol)

Source: "An Agentic Workflow for Augmenting Literature Reviews" (Davila, El Fassi, Lahrach & Srinivasan, 2025) and Session 2 slides. Design principle from the slides: **AI proposes, the researcher decides, with quality controls at each step.**

## Stages
1. **Brainstorming** - propose 4-6 guiding research questions for the topic; propose up to three alternative conceptual frameworks (title, organizing logic, 3-5 thematic sections mapped to the questions). The user selects/refines (human-in-the-loop: ask).
2. **Scope & search** - inclusion criteria (period, fields, document types, journal lists such as FT50/ABS if relevant); a title-focused Boolean query, e.g.
   `TI=("term1" OR "term2*") AND PY=(2014-2024) AND SO=("Journal 1" OR "Journal 2") AND DT=("ARTICLE" OR "REVIEW")`.
   Avoid long AND chains, use wildcards, consolidate synonyms, pass journal names explicitly. Refine the structure against the retrieved corpus.
3. **Extraction & analysis** - categorize each article to ONE primary section (YES/NO marking, "Exclude" if none fits), backward reference analysis, iterate until conceptual saturation; extract a standardized table (use the `paper-analysis` schema, short form); descriptive statistics by section/method/theory.
4. **Writing** - synthesize from the structured table, not from memory: state of knowledge per theme, debates, contradictions, gaps, future research directions.

## Inside HECwise
- The internal corpus is small (course readings). Say clearly which papers are in the knowledge base and that a real review needs database searches (Web of Science, Scopus); with web access on, external candidates may be found and must be labelled external.
- For multi-paper comparisons, delegate to the Research Agent (`delegate_research`) so each paper is read properly.
- Output a comparison table (paper | question | method | sample | key finding | limitation) with [E#] citations, then the synthesis and a "research gaps" section that distinguishes gaps stated by authors from gaps you infer.

## Quality controls
No invented references. Every paper listed must exist in the knowledge base or in a web result. Mark single-source claims. Flag contradictory findings explicitly.
