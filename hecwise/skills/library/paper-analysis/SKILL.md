---
name: paper-analysis
title: Scientific Paper Analysis
description: Structured analysis of an academic article - research question, theory, method, sample, results, contributions, limitations, relevance for accounting/finance practice. Use when the user asks to analyse, summarise, critique or extract data from a paper.
agents: [orchestrator, research]
sources: [lit-review-agentic-workflow, cao-2024, kokina-2025, lebovitz-2022, shao-2025, eloundou-2024]
---
# Scientific Paper Analysis

Mirrors Stage 3.4 (data extraction) of the course's agentic literature-review protocol (Davila, El Fassi, Lahrach & Srinivasan): fill a fixed schema from the full text, content only when supported by the text, "NA" otherwise.

## Procedure
1. Identify the document (`list_documents` / `get_document_info`). Read the abstract and introduction pages, then the method/data and results sections (`read_document_pages`), and search for specifics (sample size, period, variables).
2. Fill the extraction schema below. Every non-NA field gets an evidence citation [E#] with a page.
3. Quote sparingly and exactly; numbers must be copied from the text, not recalled.

## Extraction schema
| Field | Content |
|---|---|
| Reference | authors, year, title, venue |
| Research question(s) | what the paper asks |
| Theoretical framework | theory/lens used, or NA |
| Method | standardized term: survey, archival/econometric, field experiment, lab experiment, qualitative case study, interviews, mixed methods, simulation, conceptual |
| Sample & data | who/what, size, period, setting |
| Key variables / constructs | dependent, independent, moderators, or NA |
| Main findings | 3-5 bullets, each cited |
| Contributions | to research and to practice |
| Limitations | stated by the authors (cite) + your critical assessment (labelled) |
| Relevance for the course | link to accounting, auditing, control, finance, consulting |

## Quality appraisal (label as your assessment)
Design appropriateness, sample representativeness, identification/causality, generalisability, transparency. Distinguish authors' claims from your evaluation.

## Short form
If asked for a table row (for a literature matrix), produce the condensed version: method in canonical form, sample in <= 12 words, findings in <= 25 words.
