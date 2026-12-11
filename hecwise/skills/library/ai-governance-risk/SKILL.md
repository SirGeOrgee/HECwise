---
name: ai-governance-risk
title: AI Governance & Risk
description: Analyse risks and controls of AI use in professional services - hallucinations, confidentiality, shadow AI, professional responsibility and accountability, deskilling and apprenticeship, opacity and human judgment, transparency/disclosure to clients, audit trail. Use for governance, ethics, risk, control design or disclosure questions.
agents: [orchestrator, research]
sources: [kokina-2025, lebovitz-2022, mit-nanda-2025, intro-ai-2026, davenport-alavi-2023, extending-claude, shao-2025]
---
# AI Governance & Risk

## Analysis grid (use the relevant rows)
| Risk | Question | Typical controls |
|---|---|---|
| Hallucination / unsupported output | can a wrong answer reach a decision or a client? | retrieval with citations, independent verification, human review, refusal when evidence is missing |
| Confidentiality & data protection | where does client data go? | approved tools only, no client data in personal accounts, data residency, access rights |
| Shadow AI | are employees using unapproved tools? | sanctioned alternatives, policy, monitoring |
| Accountability | who owns an agent's output? | named reviewer/sign-off, audit trail, RACI |
| Opacity & judgment | can professionals evaluate an opaque recommendation? | explainability, engagement practices (Lebovitz et al. 2022), escalation rules |
| Deskilling / apprenticeship | do juniors still learn the craft? | deliberate practice, review roles, rotation |
| Over-reliance | errors when following non-consensus AI advice | calibrated trust, second opinion, sampling checks |
| Regulation & professional standards | does use comply with audit/professional standards? | documentation, standards mapping, regulator dialogue (Kokina et al. 2025) |
| Disclosure | what should clients be told? | AI-use disclosure statement, consent, limits |

## Method
1. Define the use case and who relies on the output for which decision.
2. Retrieve course evidence for the relevant risks (cite); add web evidence only if enabled and labelled.
3. For each material risk: likelihood, impact, existing controls, residual risk, recommended control (preventive / detective / corrective; deterministic vs human vs agent review).
4. Conclude with a proportionate control set, not a list of everything.

## Rules
Distinguish empirical findings (cited) from normative recommendations (your reasoning). Do not overstate study results beyond their setting (e.g. medical diagnosis -> audit is an analogy, say so).
