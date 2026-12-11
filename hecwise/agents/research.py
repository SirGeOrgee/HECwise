"""Research Agent: multi-document (and optionally web) research in its own context.
Returns structured, traceable findings to the orchestrator."""
from __future__ import annotations

from datetime import date

from hecwise.agents.loop import run_tool_loop
from hecwise.agents.prompts import RESEARCH
from hecwise.agents.tools import Toolbox, definitions
from hecwise.llm.client import LLMError
from hecwise.ops import trace


def run_research(ctx, *, task: str, doc_ids: list[str], skill: str | None, use_web: bool) -> str:
    rt = ctx.runtime
    ctx.agent("research")
    ctx.status("research agent: working")
    trace.emit("agent_start", agent="research", task=task[:400], doc_ids=doc_ids[:8], skill=skill, web=use_web)
    models, limits = rt.settings.models, rt.settings.limits
    method = ctx.skills.get("research-evidence").body
    extra = ""
    if skill and ctx.skills.get(skill) and skill != "research-evidence":
        extra = f"\n\nAlso apply this method:\n# Skill: {ctx.skills.get(skill).title}\n{ctx.skills.get(skill).body}"
        if skill not in ctx.skills_loaded:
            ctx.skills_loaded.append(skill)
    system = RESEARCH.format(research_skill=method + extra,
                             web_line=", web_research (external, labelled W#)" if use_web else
                             " (web access is OFF: internal sources only)",
                             max_iter=limits.get("research_max_iterations", 8))
    focus = f"\nFocus documents (doc_ids): {', '.join(doc_ids)}" if doc_ids else ""
    user = f"Date: {date.today().isoformat()}\nResearch task from the orchestrator:\n{task}{focus}"
    att = ctx.attachments
    if att:
        listing = "; ".join(f"{m.id} = '{m.name}' ({m.kind}, {m.pages} page(s))" for m in att.metas.values()
                            if not m.deleted)
        user += (f"\nPrivate files the user attached to this conversation (read with read_attachment, cite A#; "
                 f"never put their content into web questions): {listing}")
    toolbox = Toolbox(ctx, origin="research")
    try:
        res = run_tool_loop(llm=rt.llm, model=models["research"], effort=models.get("research_effort", "medium"),
                            agent="research", system=system, messages=[{"role": "user", "content": user}],
                            tools=definitions("research", use_web, attachments=bool(ctx.attachments)), toolbox=toolbox,
                            max_iterations=limits.get("research_max_iterations", 8), stop_tool="submit_findings",
                            max_tokens=16000)
    except LLMError as exc:
        rt.metrics.event("research_failed", {"kind": exc.kind})
        trace.emit("agent_end", agent="research", ok=False, error=exc.user_message)
        return (f"Research agent failed ({exc.user_message}). Continue with your own searches "
                f"or tell the user the research could not be completed.")

    if not res.stop_payload:
        rt.metrics.event("research_unstructured", {"iterations": res.iterations, "hit_limit": res.hit_limit})
        trace.emit("agent_end", agent="research", ok=True, structured=False, iterations=res.iterations)
        return ("Research Agent returned unstructured notes (no submit_findings). Evidence IDs inside remain "
                "valid only if they appear in earlier tool results:\n" + (res.text or "(empty)"))

    p = res.stop_payload
    ledger = ctx.ledger
    lines, dropped = ["Research Agent findings (structured; cite the evidence IDs shown):"], 0
    for i, f in enumerate(p.get("findings") or [], 1):
        ids = [e for e in (f.get("evidence") or []) if ledger.get(e)]
        bad = [e for e in (f.get("evidence") or []) if not ledger.get(e)]
        if not ids:
            dropped += 1
            continue
        tag = f"{f.get('strength', '?')}, {f.get('corroboration', '?')}"
        lines.append(f"{i}. {f.get('statement', '').strip()} [{', '.join(ids)}] ({tag})"
                     + (f" — removed invalid IDs {bad}" if bad else ""))
    if dropped:
        lines.append(f"({dropped} finding(s) dropped: no valid evidence ID — not usable as sourced facts.)")
    if p.get("contradictions"):
        lines.append("Contradictions:\n" + "\n".join(f"- {c}" for c in p["contradictions"]))
    if p.get("gaps"):
        lines.append("Gaps / not found in sources:\n" + "\n".join(f"- {g}" for g in p["gaps"]))
    if p.get("synthesis"):
        lines.append("Synthesis (researcher's interpretation): " + p["synthesis"])
    trace.emit("agent_end", agent="research", ok=True, structured=True, iterations=res.iterations,
               findings=len(p.get("findings") or []), dropped=dropped, gaps=len(p.get("gaps") or []),
               contradictions=len(p.get("contradictions") or []))
    rt.metrics.event("research_completed", {"findings": len(p.get("findings") or []), "dropped": dropped,
                                            "iterations": res.iterations, "web": use_web})
    return "\n".join(lines)
