"""Orchestrator turn pipeline.

  user turn -> orchestrator agent loop (scope gate, skills, tools, optional
  delegation to Research / Web) -> deterministic checks -> proportionate independent
  verification -> at most one revision -> re-check -> final quality gate -> answer.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from datetime import date
from functools import partial

from hecwise.agents import quality
from hecwise.attachments import AttachmentContext
from hecwise.agents.evidence import Evidence, cited_ids
from hecwise.agents.loop import run_tool_loop
from hecwise.agents.prompts import REVISION_INSTRUCTION
from hecwise.agents.research import run_research
from hecwise.agents.tools import ToolContext, Toolbox, definitions, image_evidence_text, page_map
from hecwise.agents.verifier import verify_answer
from hecwise.agents.web import run_web_research
from hecwise.llm.client import LLMError
from hecwise.ops import trace
from hecwise.ops.metrics import text_hash
from hecwise.security.sanitize import wrap_untrusted
from hecwise.session import Conversation, Turn

STATUS_TEXT = {
    "verified": "Verified: all checked claims are supported by the cited sources.",
    "verified_after_correction": "Verified after correction: unsupported statements were corrected or removed, "
                                 "then re-checked.",
    "corrected_not_rechecked": "Corrected: flagged statements were revised but not re-verified.",
    "partially_verified": "Partially verified: some statements could not be confirmed (see note).",
    "not_verified": "Not independently verified (verifier unavailable); deterministic checks only.",
    "deterministic_only": "Deterministic checks only (citations and quotations); no independent verification "
                          "was needed for this answer.",
    "general_knowledge": "No course sources cited: general knowledge / reasoning, not grounded in the course "
                         "materials.",
    "no_claims": "Conversational answer: no factual claims to verify.",
    "error": "The turn failed.",
}


@dataclass
class TurnResult:
    answer: str
    scope: str
    quality_status: str
    sources: list[Evidence] = field(default_factory=list)
    verification: dict = field(default_factory=dict)
    agents: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    tools: dict = field(default_factory=dict)
    artifacts: list[str] = field(default_factory=list)
    cost_usd: float = 0.0
    latency_s: float = 0.0
    warnings: list[str] = field(default_factory=list)
    error: str | None = None
    turn_id: str = ""

    @property
    def status_text(self) -> str:
        return STATUS_TEXT.get(self.quality_status, self.quality_status)


LANGUAGE_NAMES = {"fr": "French", "en": "English"}


def _session_state(conv: Conversation, web_enabled: bool, preferences: dict | None = None) -> str:
    earlier = [f"{e.id}={e.short_ref()}" for e in list(conv.ledger.items.values())[-30:]]
    assumptions = "; ".join(f"{k} = {v}" for k, v in conv.assumptions.items()) or "none"
    lines = [f"date: {date.today().isoformat()}",
             f"web_access: {'on' if web_enabled else 'off'}",
             f"user_assumptions: {assumptions}",
             f"turn: {len(conv.turns) + 1}"]
    lang = (preferences or {}).get("language")
    if lang in LANGUAGE_NAMES:
        lines.append(f"user_preferred_answer_language: {LANGUAGE_NAMES[lang]} (unless the user writes in another "
                     f"language or asks otherwise)")
    live = [a for a in conv.attachments if not a.get("deleted")]
    gone = [a for a in conv.attachments if a.get("deleted")]
    if live:
        lines.append("attachments (private files the user attached to this conversation; read with read_attachment, "
                     "cite A#): " + "; ".join(f"{a['id']} = '{a['name']}' ({a['kind']}, "
                                               + (f"{a['pages']} page(s)" if a['kind'] != 'image' else "image")
                                               + ")" for a in live))
    if gone:
        lines.append("deleted attachments (content no longer available; do not use or cite): "
                     + ", ".join(f"'{a['name']}'" for a in gone))
    if earlier:
        lines.append("evidence_ids_from_earlier_turns (citable; re-read if you need their text): " + ", ".join(earlier))
    if conv.pending_clarification:
        lines.append("note: your previous turn asked the user a clarifying question; this message is likely the answer.")
    return "<session_state>\n" + "\n".join(lines) + "\n</session_state>"


INLINE_TOTAL_CHARS = 30000
INLINE_DOC_CHARS = 12000
MAX_INLINE_IMAGES = 6


def _attachment_blocks(ctx, att: AttachmentContext, new_ids: list[str]) -> tuple[list[dict], list[dict]]:
    """Content blocks for the files attached to THIS message: short documents inline (registered
    as A# evidence), long ones as a page map plus the first page (rest via read_attachment), images
    as image blocks. Returns (blocks, trace items)."""
    metas = [att.get(i) for i in new_ids]
    metas = [m for m in metas if m]
    if not metas:
        return [], []
    text_total = sum(m.chars for m in metas if m.kind != "image")
    blocks, items, n_images = [], [], 0
    for m in metas:
        item = {"id": m.id, "name": m.name, "kind": m.kind, "pages": m.pages, "evidence": [],
                "processing_ms": m.processing_ms, "warnings": m.warnings[:3]}
        if m.kind == "image":
            ev = ctx.ledger.add_attachment(att_id=m.id, name=m.name, page=None, image=True,
                                           text=image_evidence_text(m), turn=ctx.turn, origin="orchestrator")
            block = att.image_block(m.id, m.images[0]) if m.images and n_images < MAX_INLINE_IMAGES else None
            if block:
                blocks += [{"type": "text", "text": f"[{ev.id}] Attached image '{m.name}' (attachment_id={m.id}):"},
                           block]
                n_images += 1
            item.update(mode="image", evidence=[ev.id])
            items.append(item)
            continue
        pages = att.pages(m.id)
        inline = text_total <= INLINE_TOTAL_CHARS or m.chars <= INLINE_DOC_CHARS
        shown = range(1, len(pages) + 1) if inline else range(1, min(2, len(pages)) + 1)
        parts = []
        for n in shown:
            ev = ctx.ledger.add_attachment(att_id=m.id, name=m.name, page=n, text=pages[n - 1], image=False,
                                           turn=ctx.turn, origin="orchestrator")
            item["evidence"].append(ev.id)
            parts.append(f"[{ev.id}] attachment '{m.name}' | attachment_id={m.id} | p. {n} of {len(pages)}\n"
                         + (pages[n - 1] or "(no text on this page)"))
        if not inline:
            parts.append(f"(Only the first page(s) are shown. '{m.name}' has {len(pages)} pages: use "
                         f"read_attachment(attachment_id='{m.id}', pages=[...]) for the parts you need.)\n"
                         "Page map:\n" + page_map(pages))
        if m.warnings:
            parts.append("Processing notes: " + " ".join(m.warnings))
        blocks.append({"type": "text", "text": wrap_untrusted("\n\n---\n\n".join(parts), "user_attachment")})
        for f in [f for f in m.images if f.startswith("page-")]:
            if n_images >= MAX_INLINE_IMAGES:
                break
            n = int(f[5:].split(".")[0])
            ev = ctx.ledger.add_attachment(att_id=m.id, name=m.name, page=n, text=pages[n - 1] if n <= len(pages)
                                           else "", image=False, turn=ctx.turn, origin="orchestrator")
            block = att.image_block(m.id, f)
            if block:
                blocks += [{"type": "text", "text": f"[{ev.id}] Image of page {n} of '{m.name}' (no text layer):"},
                           block]
                n_images += 1
        item["mode"] = "inline" if inline else "page map + on demand"
        items.append(item)
    return blocks, items


def _history(conv: Conversation, max_turns: int) -> list[dict]:
    msgs = []
    for t in conv.turns[-max_turns:]:
        msgs.append({"role": "user", "content": t.user})
        msgs.append({"role": "assistant", "content": t.answer or "(no answer)"})
    return msgs


def _needs_verification(mode: str, scope: str, verify_flag: str, det, answer: str, min_chars: int,
                        force: bool) -> bool:
    if force:
        return True
    if mode == "off" or scope in {"conversational", "needs_clarification", "out_of_scope", "unauthorized"}:
        return False
    has_citations = bool(det.cited)
    if mode == "always":
        return has_citations
    if verify_flag == "recommended" and has_citations:
        return True
    has_numbers = any(ch.isdigit() for ch in quality.CITE_RX.sub("", answer))
    return has_citations and (len(answer) >= min_chars or has_numbers)


def _verify_reason(do_verify: bool, force: bool, scope: str, det, mode: str) -> str:
    if force:
        return "requested by the user"
    if do_verify:
        return "the answer makes cited factual or numerical claims"
    if mode == "off":
        return "verification disabled by configuration"
    if scope in {"conversational", "needs_clarification", "out_of_scope", "unauthorized"}:
        return f"not needed ({scope.replace('_', ' ')})"
    if not det.cited:
        return "no course sources cited"
    return "short answer without numbers: deterministic checks are sufficient"


def run_turn(engine, conv: Conversation, user_text: str, status=lambda m: None,
             force_verify: bool = False, preferences: dict | None = None,
             attachment_ids: list[str] | None = None) -> TurnResult:
    rt = engine.runtime
    s = rt.settings
    turn_id = uuid.uuid4().hex[:12]
    rt.metrics.begin_turn(turn_id, conv.id)
    t0 = time.time()
    web_enabled = conv.web_enabled
    trace.emit("turn_start", turn=len(conv.turns) + 1, web_enabled=web_enabled,
               model=s.models["orchestrator"])

    if conv.pending_clarification:
        conv.record_intervention("clarification_answered")
        rt.metrics.event("human_intervention", {"kind": "clarification_answered"})
    low = user_text.lower()
    if any(term in low for term in rt.manifest.restricted_terms() if len(term) > 4):
        rt.metrics.event("restricted_reference", {"query_hash": text_hash(user_text)})

    ctx = ToolContext(runtime=rt, skills=engine.skills, ledger=conv.ledger, turn=len(conv.turns) + 1,
                      web_enabled=web_enabled, status=status)
    ctx.agent("orchestrator")
    ctx.research_fn = partial(run_research, ctx)
    ctx.web_fn = partial(run_web_research, ctx)
    att_store = getattr(engine, "attachments", None)
    ctx.attachments = AttachmentContext(att_store, conv.owner, conv.attachments) \
        if (att_store is not None and conv.attachments) else None
    attachment_ids = [a for a in (attachment_ids or []) if ctx.attachments and ctx.attachments.get(a)]
    toolbox = Toolbox(ctx, origin="orchestrator")
    tools = definitions("orchestrator", web_enabled, attachments=bool(ctx.attachments))
    messages = _history(conv, s.limits.get("history_turns", 12))
    att_blocks, att_items = _attachment_blocks(ctx, ctx.attachments, attachment_ids) if attachment_ids else ([], [])
    if att_items:
        trace.emit("attachments", items=att_items)
        rt.metrics.event("attachments_in_turn", {"n": len(att_items),
                                                 "kinds": sorted({i["kind"] for i in att_items}),
                                                 "images": sum(1 for i in att_items if i["kind"] == "image"),
                                                 "inline_pages": sum(len(i["evidence"]) for i in att_items
                                                                     if i["kind"] != "image")})
    messages.append({"role": "user", "content": [
        {"type": "text", "text": _session_state(conv, web_enabled, preferences)}, *att_blocks,
        {"type": "text", "text": user_text}]})
    models = s.models
    loop_kwargs = dict(llm=rt.llm, model=models["orchestrator"], effort=models.get("orchestrator_effort", "medium"),
                       agent="orchestrator", system=engine.system_prompt, tools=tools, toolbox=toolbox)

    def finish(result: TurnResult) -> TurnResult:
        result.latency_s = time.time() - t0
        result.cost_usd = rt.metrics.turn_totals()["cost"]
        result.agents, result.skills = list(ctx.agents_used), list(ctx.skills_loaded)
        result.tools, result.artifacts, result.turn_id = dict(ctx.tool_counts), list(ctx.artifacts), turn_id
        if ctx.injection_warnings:
            result.warnings.append(f"{ctx.injection_warnings} retrieved passage(s) contained instruction-like text; "
                                   "treated as data.")
        if ctx.degraded:
            result.warnings.append("Semantic search was unavailable; keyword search only.")
        rt.metrics.record_turn(turn_id=turn_id, conversation=conv.id, query=user_text, scope=result.scope,
                               agents=result.agents, skills=result.skills, tools=result.tools,
                               evidence_refs=[e.short_ref() for e in result.sources],
                               verification=result.verification, quality_status=result.quality_status,
                               latency_s=result.latency_s, web_enabled=web_enabled, degraded=ctx.degraded)
        if result.quality_status != "error":
            conv.turns.append(Turn(user=user_text, answer=result.answer, scope=result.scope,
                                   quality_status=result.quality_status,
                                   evidence_ids=[e.id for e in result.sources], ts=time.time(),
                                   verification=result.verification, attachments=list(attachment_ids)))
            conv.pending_clarification = result.scope == "needs_clarification"
        engine.persist(conv)
        return result

    # ------------------------------------------------------------ 1. draft
    try:
        res = run_tool_loop(messages=messages, max_iterations=s.limits.get("orchestrator_max_iterations", 10),
                            **loop_kwargs)
    except LLMError as exc:
        return finish(TurnResult(answer=f"Sorry — {exc.user_message}", scope="error", quality_status="error",
                                 error=exc.kind))
    if res.stop_reason == "refusal":
        rt.metrics.event("scope_refusal", {"kind": "model_refusal"})
        return finish(TurnResult(answer="I can't help with that request. I can help with the course, AI in "
                                        "accounting, auditing, control and finance, and related research.",
                                 scope="out_of_scope", quality_status="no_claims"))

    draft, scope, verify_flag = quality.parse_meta(res.text)
    trace.emit("scope", scope=scope, verify_flag=verify_flag, iterations=res.iterations, hit_limit=res.hit_limit)
    if not draft.strip():
        draft = "I could not produce an answer this time. Please rephrase or try again."
    if scope in {"out_of_scope", "unauthorized"}:
        rt.metrics.event("scope_refusal", {"scope": scope})
    if res.hit_limit:
        rt.metrics.event("iteration_limit", {"agent": "orchestrator"})

    # ------------------------------------------------- 2. quality gate loop
    vcfg = s.verification
    det = quality.run_checks(draft, conv.ledger, rt.store)
    verification: dict = {"rounds": 0, "checked": 0, "supported": 0, "flagged_initial": 0, "corrected": 0,
                          "unresolved": 0}
    report = None
    max_rounds = s.limits.get("max_verification_rounds", 2)
    max_revisions = s.limits.get("max_revision_rounds", 1)
    do_verify = _needs_verification(vcfg.get("mode", "auto"), scope, verify_flag, det, draft,
                                    vcfg.get("min_answer_chars", 350), force_verify)
    trace.emit("checks", stage="draft", cited=det.cited, invalid=det.invalid_citations,
               quote_failures=len(det.quote_failures), blocking=len(det.blocking))
    trace.emit("verify_decision", verify=do_verify, reason=_verify_reason(do_verify, force_verify, scope, det,
                                                                          vcfg.get("mode", "auto")))
    if force_verify:
        conv.record_intervention("verification_requested")
    revised = False
    rechecked = False

    if do_verify:
        report = verify_answer(ctx, question=user_text, answer=draft, det_report_text=det.as_text())
        verification["rounds"] = 1
        problems = quality.problems_from(report)
        n_problems = len(problems) + len((report or {}).get("uncited_material_claims", [])) + len(det.blocking)
        verification["flagged_initial"] = n_problems
        if report is not None:
            claims = [c for c in report.get("claims", []) if c.get("verdict") != "not_checkable"]
            verification["checked"] = len(claims)
            verification["supported"] = sum(1 for c in claims if c.get("verdict") == "supported")
        if n_problems and max_revisions > 0:
            status("revising answer after verification")
            trace.emit("revision_start", flagged=n_problems)
            messages.append({"role": "user", "content": REVISION_INSTRUCTION.format(
                report=quality.format_report(report, det))})
            try:
                rev = run_tool_loop(messages=messages, max_iterations=3, **loop_kwargs)
                new_draft, new_scope, _ = quality.parse_meta(rev.text)
                if new_draft.strip():
                    draft, scope = new_draft, (new_scope if new_scope != "unknown" else scope)
                    revised = True
                    rt.metrics.event("answer_revised", {"flagged": n_problems})
            except LLMError as exc:
                rt.metrics.record_error("revision", exc.kind)
            trace.emit("revision_end", revised=revised)
            det = quality.run_checks(draft, conv.ledger, rt.store)
            trace.emit("checks", stage="revised", cited=det.cited, invalid=det.invalid_citations,
                       quote_failures=len(det.quote_failures), blocking=len(det.blocking))
            if revised and report is not None and max_rounds >= 2:
                report2 = verify_answer(ctx, question=user_text, answer=draft, det_report_text=det.as_text())
                if report2 is not None:
                    rechecked = True
                    verification["rounds"] = 2
                    remaining = quality.problems_from(report2)
                    verification["unresolved"] = len(remaining) + len(det.blocking)
                    verification["corrected"] = max(0, n_problems - verification["unresolved"])
                    report = report2
            elif revised:
                verification["corrected"] = n_problems  # revised but not re-verified
    elif det.blocking:
        # no verifier for this answer, but deterministic failures still trigger one revision
        if max_revisions > 0:
            trace.emit("revision_start", flagged=len(det.blocking), deterministic=True)
            messages.append({"role": "user", "content": REVISION_INSTRUCTION.format(
                report=quality.format_report(None, det))})
            try:
                rev = run_tool_loop(messages=messages, max_iterations=2, **loop_kwargs)
                new_draft, _, _ = quality.parse_meta(rev.text)
                if new_draft.strip():
                    draft, revised = new_draft, True
            except LLMError as exc:
                rt.metrics.record_error("revision", exc.kind)
            trace.emit("revision_end", revised=revised)
            det = quality.run_checks(draft, conv.ledger, rt.store)

    # ------------------------------------------------------ 3. final gate
    warnings: list[str] = []
    if det.invalid_citations:  # never display a citation that points to nothing
        draft = quality.strip_invalid_citations(draft, det.invalid_citations)
        warnings.append(f"Removed citation IDs that did not match retrieved evidence: {det.invalid_citations}")
        rt.metrics.event("invalid_citations_removed", {"ids": det.invalid_citations})
    unresolved_claims = quality.problems_from(report) if (report and (rechecked or not revised)) else []
    if det.quote_failures or unresolved_claims:
        in_answer = set(cited_ids(draft))
        note_lines = quality.verification_note(unresolved_claims, det,
                                               valid_id=lambda i: i in in_answer and conv.ledger.get(i) is not None)
        draft += ("\n\n> **Verification note:** the independent check could not fully confirm the statement(s) below "
                  "against the cited sources. Treat them with caution and open the sources before relying on them.\n>\n"
                  + "\n".join(f"> - {n}" for n in note_lines))
        verification["unresolved"] = len(note_lines)

    cited = [conv.ledger.get(i) for i in cited_ids(draft) if conv.ledger.get(i)]
    if scope in {"conversational", "needs_clarification", "out_of_scope", "unauthorized"} and not cited:
        qstatus = "no_claims"
    elif do_verify and report is None:
        qstatus = "not_verified"
    elif do_verify:
        if verification["unresolved"]:
            qstatus = "partially_verified"
        elif revised and rechecked:
            qstatus = "verified_after_correction"
        elif revised:
            qstatus = "corrected_not_rechecked"
        else:
            qstatus = "verified"
    elif not cited:
        qstatus = "general_knowledge" if scope not in {"conversational"} else "no_claims"
    else:
        qstatus = "deterministic_only"
    if any(e.kind == "attachment" and e.media == "image" for e in cited):
        warnings.append("Statements about images were checked by the verifier looking at the image itself; visual "
                        "readings (small print, handwriting, charts) can still be wrong." if do_verify and report
                        else "Statements about images were not independently verified.")
    trace.emit("final_gate", status=qstatus, invalid_removed=det.invalid_citations,
               unresolved=verification.get("unresolved", 0), corrected=verification.get("corrected", 0),
               sources=len(cited))
    if qstatus == "partially_verified" or det.quote_failures:
        rt.metrics.event("unsupported_claims_flagged", {"n": verification["unresolved"]})

    return finish(TurnResult(answer=draft, scope=scope, quality_status=qstatus, sources=cited,
                             verification=verification, warnings=warnings))
