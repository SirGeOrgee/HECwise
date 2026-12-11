---
name: agentic-workflow-design
title: Agentic Workflow Design
description: Design an agentic workflow with the professor's seven-step method - system as a whole, output, vocabulary, workflow steps, who performs each step (main conversation, skill, subagent, connector), controls, run and delivery. Use when the user wants to design, review or critique an AI agent / workflow / automation.
agents: [orchestrator]
sources: [designing-agentic-workflow, building-logitech-monitor, extending-claude, agent-platforms, logitech-brief-2026-10-19]
---
# Agentic Workflow Design (seven steps)

Source: course document "Designing an agentic workflow" (worked example: Logitech landscape monitor) and "Building the Logitech landscape monitor". Rule: **design first, build second.**

Definitions (course): *prompt* = one question, one answer; *workflow* = fixed sequence designed by you; *agent* = Claude given a goal and tools decides the steps. Most useful systems combine them: a designed workflow in which some steps are delegated to agents.

## The seven steps - produce each as a section
1. **See the system as a whole** - what problem, who uses the result for which decision, what goes in, what must come out (one line).
2. **Define the output** - structure (framework: PESTEL, Porter, SWOT, own categories), layout (table columns, report sections), artefact (Word brief, dashboard, deck, email).
3. **Define your vocabulary** - glossary of every object with its fields and scales (e.g. source -> topic -> signal -> insight); scored fields need a written scale.
4. **Design the workflow** - ordered steps, input and output of each, which run in parallel, where a human steps in.
5. **Design each step** - who performs it: main conversation (simple steps), skill (fixed method/format written once), subagent (clean context, independence, or parallel copies), connector/MCP (external system). "Not every step needs its own agent. Each agent adds cost and a chance of error."
6. **Build in controls** - where can it go wrong; what is checked and by whom: hook/script (deterministic), independent reviewing agent, human sign-off, run log.
7. **Run and deliver** - once or scheduled; artefact; who signs off before anything leaves the system (draft, never send).

## Output format
A table per step 4-5: `# | Step | Input | Output | Performed by | Tools`, and a controls table: `Control | How it works | Building block`. End with risks and open questions for the user.

## Guidance
- Retrieve the course document passages for the steps you apply and cite them.
- Ask the user for missing essentials (user, decision, input data, delivery) before a full design if they are genuinely unknown; otherwise state assumptions.
- Prefer deterministic code for deterministic checks (format validation, totals), agents for judgment.
- In accounting/audit settings add: data confidentiality (never connect client data to personal accounts), audit trail, reviewer accountability.
