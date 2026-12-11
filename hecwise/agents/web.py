"""Isolated web research worker.

Privacy by construction: the worker receives only the short question (screened by a
deterministic outbound filter), never knowledge-base passages, so restricted or
course content cannot leak into search queries. Source existence is enforced in
code: a finding is kept only if its URL was actually returned by the search/fetch
tools in this call.
"""
from __future__ import annotations

import json
import re
from datetime import date

from hecwise.agents.prompts import WEB
from hecwise.llm.client import LLMError, text_of
from hecwise.ops import trace
from hecwise.security.sanitize import check_outbound_query, detect_injection, wrap_untrusted


def _norm_url(u: str) -> str:
    return (u or "").strip().rstrip("/").replace("http://", "https://").lower()


def _collect_sources(blocks) -> dict[str, dict]:
    """Walk response blocks and collect every URL the server tools really returned."""
    found: dict[str, dict] = {}

    def walk(obj, in_result: bool):
        if isinstance(obj, dict):
            t = obj.get("type", "")
            inside = in_result or t.endswith("tool_result") or t in {"web_search_result", "web_fetch_result"}
            url = obj.get("url")
            if url and (inside or t in {"web_search_result_location", "char_location"}):
                entry = found.setdefault(_norm_url(url), {"url": url, "title": obj.get("title") or "",
                                                          "snippets": []})
                if obj.get("title") and not entry["title"]:
                    entry["title"] = obj["title"]
                if obj.get("cited_text"):
                    entry["snippets"].append(obj["cited_text"])
                if obj.get("page_age"):
                    entry["date"] = obj.get("page_age")
            for v in obj.values():
                walk(v, inside)
        elif isinstance(obj, list):
            for v in obj:
                walk(v, in_result)

    for b in blocks:
        d = b.model_dump() if hasattr(b, "model_dump") else b
        walk(d, False)
    return found


def _parse_json(text: str) -> dict | None:
    m = re.search(r"```json\s*(\{.*?\})\s*```", text, re.S) or re.search(r"(\{.*\})", text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except json.JSONDecodeError:
        return None


def run_web_research(ctx, *, question: str, origin: str) -> str:
    rt = ctx.runtime
    ctx.agent("web")
    protected = [e.text for e in ctx.ledger.items.values() if e.kind == "kb"]
    att = getattr(ctx, "attachments", None)
    private_texts = att.private_texts() if att else []
    private_names = [m.name for m in att.metas.values()] if att else []
    ok, reason = check_outbound_query(question, protected, rt.manifest.restricted_terms(),
                                      private_texts=private_texts, private_names=private_names)
    trace.emit("agent_start", agent="web", question=question[:300], private_filter=bool(att))
    if not ok:
        rt.metrics.event("outbound_blocked", {"reason": reason, "agent": origin})
        trace.emit("agent_end", agent="web", ok=False, blocked=True, reason=reason)
        return (f"Web query blocked by the privacy filter: {reason}. Rephrase as a short, generic question "
                f"without document excerpts or restricted material.")
    ctx.status(f"web search: {question[:70]}")
    models, limits, web = rt.settings.models, rt.settings.limits, rt.settings.web
    version = web.get("tool_version", "web_search_20260318")
    fetch_version = version.replace("web_search", "web_fetch")
    tools = [{"type": version, "name": "web_search", "max_uses": limits.get("web_max_searches", 5)},
             {"type": fetch_version, "name": "web_fetch", "max_uses": 3}]
    messages = [{"role": "user", "content": f"Today is {date.today().isoformat()}.\nResearch question: {question}"}]
    all_blocks, container = [], None
    try:
        for _ in range(5):  # resume paused server-side loops, capped
            resp = rt.llm.create(model=models["web"], agent="web", system=WEB.format(), messages=messages,
                                 tools=tools, effort=models.get("web_effort", "low"), max_tokens=16000,
                                 container=container)
            all_blocks.extend(resp.content)
            c = getattr(resp, "container", None)
            if c is not None and getattr(c, "id", None):
                container = c.id
            if resp.stop_reason != "pause_turn":
                break
            messages.append({"role": "assistant", "content": resp.content})
    except LLMError as exc:
        rt.metrics.event("web_failed", {"kind": exc.kind})
        trace.emit("agent_end", agent="web", ok=False, error=exc.user_message)
        return f"Web research unavailable right now ({exc.user_message}). Tell the user honestly."

    sources = _collect_sources(all_blocks)
    final_text = text_of(resp)
    data = _parse_json(final_text) or {}
    kept, dropped = [], []
    for f in data.get("findings") or []:
        url = f.get("url") or ""
        src = sources.get(_norm_url(url))
        if not src:
            dropped.append(url or "(no url)")
            continue
        snippet = " ".join(src.get("snippets", []))[:1500]
        evidence_text = (f"{f.get('statement', '')}\nQuote reported by web worker: {f.get('quote') or '—'}\n"
                         f"Search snippet(s): {snippet or '—'}\nDate: {f.get('date') or src.get('date') or 'n/a'}")
        if detect_injection(evidence_text):
            rt.metrics.event("injection_warning", {"where": "web", "url": url[:120]})
        with ctx.lock:
            ev = ctx.ledger.add_web(url=src["url"], title=f.get("title") or src.get("title") or src["url"],
                                    text=evidence_text, turn=ctx.turn, origin=origin)
        kept.append(f"[{ev.id}] {f.get('statement', '').strip()} — {ev.title} ({src['url']})"
                    + (f", {f.get('date')}" if f.get("date") else ""))
    rt.metrics.event("web_research", {"sources_returned": len(sources), "findings_kept": len(kept),
                                      "findings_dropped": len(dropped)})
    trace.emit("agent_end", agent="web", ok=True, sources_returned=len(sources), findings_kept=len(kept),
               findings_dropped=len(dropped),
               urls=[{"url": v["url"], "title": v.get("title", "")[:120]} for v in list(sources.values())[:10]])
    if not kept:
        msg = "Web research found no verifiable findings (no finding had a URL actually returned by search)."
        if data.get("notes"):
            msg += f" Worker notes: {data['notes'][:500]}"
        return msg
    out = "External web findings (cite W# and label them as external):\n" + "\n".join(kept)
    if dropped:
        out += f"\n({len(dropped)} finding(s) dropped: URL not among the pages actually returned.)"
    if data.get("notes"):
        out += f"\nWorker notes: {data['notes'][:500]}"
    return wrap_untrusted(out, "web")
