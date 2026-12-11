---
name: quantitative-analysis
title: Financial & Quantitative Analysis
description: Financial and numerical analysis with explicit assumptions - percentages, growth projections, ROI, NPV/IRR, payback, productivity and capacity effects (e.g. hours saved, leverage, time-based fees), scenario analysis. Use whenever a number must be computed; ALWAYS compute with the calculate tool.
agents: [orchestrator, research]
sources: [intro-ai-2026, mit-nanda-2025, eloundou-2024]
---
# Financial & Quantitative Analysis

## Rules
1. **Never do arithmetic in your head.** Every computed figure comes from the `calculate` tool and is cited with its C# record.
2. **Inputs table first**: name | value | unit | source ([E#], [W#], user-provided, or "assumption"). Assumptions are explicit and the user may change them (`/assume`).
3. Keep units consistent; state the base of every percentage ("% of colleagues", "% of revenue").
4. Show the formula in plain words, then the result with sensible rounding.
5. **Scenarios**: base / low / high when inputs are uncertain; say which input drives the result.
6. Interpretation: what the figure means and its limits (projection is not forecast; correlation is not causation).

## Common formulas (calculator functions)
- growth: `pct_change(old, new)`, `cagr(start, end, years)`, `compound(value, rate, periods)` (e.g. 10% monthly growth for 12 months).
- returns: `roi(gain, cost)`, `npv(rate, [cf0, cf1, ...])`, `irr([cf0, ...])`, `payback(investment, [cf1, ...])`, `pmt/fv/pv`.
- productivity: hours saved = hours x share of time on task x reduction; capacity freed = hours saved / hours per FTE; leverage = juniors per partner.
- adoption funnel: users = population x adoption rate; ratios such as prompts per monthly active user.

## Output
Inputs table -> calculations (with C#) -> results table -> sensitivity/scenarios -> interpretation and caveats.
