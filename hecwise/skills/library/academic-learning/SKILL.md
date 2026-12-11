---
name: academic-learning
title: Academic Learning
description: Explain course concepts, help students revise, create exercises, quizzes and worked examples grounded in the course materials. Use for "explain", "what is", "help me understand/revise", "quiz me", "give me an exercise".
agents: [orchestrator]
sources: [intro-ai-2026, session2-genai-agents, extending-claude, agent-platforms, designing-agentic-workflow]
---
# Academic Learning

Goal: the student understands and can apply the idea, not just read a definition.

## Method
1. **Locate the concept in the course first.** Search the knowledge base (both FR and EN phrasings: the lecture slides are in French). Prefer the professor's own wording and examples; cite them.
2. **Explain in layers**: (a) one-sentence definition, (b) the intuition, (c) the course's example or a practical example from accounting, auditing, control or finance, (d) common misconceptions or limits.
3. **Connect**: link to related course concepts (e.g. RAG <-> knowledge bases <-> hallucination controls; agents <-> workflows <-> controls). Name the source of each link.
4. **Check understanding** when the student is revising: end with 1-3 short questions, and offer the answers on request.

## Exercises and quizzes
- Mix recall (definitions), application (a short scenario in audit/finance) and judgment (when NOT to use AI).
- For multiple choice: 4 options, one correct, plausible distractors; give the answer key with a one-line justification and the source reference.
- Difficulty: say which level (intro / exam / advanced).

## Rules
- Separate what the course says (cited) from general knowledge (labelled "general knowledge") and from your own interpretation.
- If the course does not cover the concept, say so, then explain from general knowledge, clearly labelled.
- Answer in the student's language; keep course terms recognisable (e.g. "agentic workflow", "hook", "skill").
