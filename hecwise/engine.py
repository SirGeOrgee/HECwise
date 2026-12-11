"""HECwise backend facade. The CLI (and later a web API) only talks to this class;
no presentation logic lives in the core."""
from __future__ import annotations

import time

from hecwise.agents import quality
from hecwise.agents.orchestrator import TurnResult, run_turn
from hecwise.agents.prompts import ORCHESTRATOR
from hecwise.agents.tools import ToolContext
from hecwise.agents.verifier import verify_answer
from hecwise.attachments import AttachmentContext, AttachmentStore, blocked_hashes_from_manifest
from hecwise.kb.ingest import ingest
from hecwise.runtime import Runtime, build_runtime
from hecwise.session import Conversation, Turn, list_conversations
from hecwise.skills.registry import SkillRegistry


class HECwise:
    def __init__(self, runtime: Runtime | None = None, skills: SkillRegistry | None = None):
        self.runtime = runtime or build_runtime()
        self.skills = skills or SkillRegistry()
        self.system_prompt = ORCHESTRATOR.format(skill_catalog=self.skills.catalog("orchestrator"))
        manifest = self.runtime.manifest
        self.attachments = AttachmentStore(self.runtime.settings.data_dir / "attachments",
                                           blocked_hashes=lambda: blocked_hashes_from_manifest(manifest))

    # ------------------------------------------------------------ conversations
    def new_conversation(self) -> Conversation:
        conv = Conversation(web_enabled=bool(self.runtime.settings.web.get("enabled_by_default", False)))
        return conv

    def load_conversation(self, conv_id: str) -> Conversation:
        path = self.runtime.settings.conversations_dir / f"{conv_id}.json"
        return Conversation.load(path)

    def list_conversations(self):
        return list_conversations(self.runtime.settings.conversations_dir)

    def chat(self, conv: Conversation, message: str, status=lambda m: None, force_verify: bool = False,
             preferences: dict | None = None, attachments: list[str] | None = None) -> TurnResult:
        return run_turn(self, conv, message, status=status, force_verify=force_verify, preferences=preferences,
                        attachment_ids=attachments)

    def persist(self, conv: Conversation) -> None:
        """Save conversation state. The CLI stores JSON files; the web server overrides this
        to store the same state in its database, per user."""
        if self.runtime.settings.privacy.get("save_conversations", True):
            conv.save(self.runtime.settings.conversations_dir)

    # ------------------------------------------------------- human in the loop
    def set_web(self, conv: Conversation, enabled: bool) -> None:
        conv.web_enabled = enabled
        conv.record_intervention("web_toggle", "on" if enabled else "off")
        self.runtime.metrics.event("human_intervention", {"kind": "web_toggle", "value": enabled})

    def set_assumption(self, conv: Conversation, key: str, value: str) -> None:
        conv.assumptions[key] = value
        conv.record_intervention("assumption_set", f"{key}={value}")
        self.runtime.metrics.event("human_intervention", {"kind": "assumption_set"})

    def clear_assumptions(self, conv: Conversation) -> None:
        conv.assumptions.clear()
        conv.record_intervention("assumptions_cleared")

    def feedback(self, conv: Conversation, rating: str, note: str = "") -> None:
        conv.record_intervention("feedback", f"{rating} {note}")
        self.runtime.metrics.event("human_feedback", {"rating": rating, "note_len": len(note)})

    def verify_last(self, conv: Conversation, status=lambda m: None) -> dict | None:
        """User-requested independent verification of the last answer (no regeneration)."""
        if not conv.turns:
            return None
        rt = self.runtime
        last = conv.turns[-1]
        rt.metrics.begin_turn(f"verify-{int(time.time())}", conv.id)
        ctx = ToolContext(runtime=rt, skills=self.skills, ledger=conv.ledger, turn=len(conv.turns),
                          web_enabled=conv.web_enabled, status=status)
        if conv.attachments:
            ctx.attachments = AttachmentContext(self.attachments, conv.owner, conv.attachments)
        det = quality.run_checks(last.answer, conv.ledger, rt.store)
        report = verify_answer(ctx, question=last.user, answer=last.answer, det_report_text=det.as_text())
        conv.record_intervention("verification_requested")
        rt.metrics.event("human_intervention", {"kind": "verification_requested"})
        result = {"report": report, "deterministic": det}
        if report is not None:
            problems = quality.problems_from(report)
            summary = quality.format_report(report, det) if problems or det.blocking else \
                "Independent verification found no unsupported claims in the previous answer."
            # keep the verification in the conversation so follow-ups ("correct it") have context
            conv.turns.append(Turn(user="[user requested independent verification of the previous answer]",
                                   answer=summary, scope="conversational", quality_status="verification_report",
                                   evidence_ids=[], ts=time.time()))
            self.persist(conv)
        return result

    # --------------------------------------------------------------- knowledge
    def ingest(self, use_vision: bool = True, force: bool = False, progress=None):
        from hecwise.ops import trace

        rt = self.runtime
        scope = trace.ensure()
        previous = scope.source
        scope.source = "ingestion"
        try:
            rt.metrics.begin_turn(f"ingest-{int(time.time())}", "ingestion")
            return ingest(rt.store, rt.manifest, rt.embedder, rt.settings, llm=rt.llm, use_vision=use_vision,
                          force=force, progress=progress)
        finally:
            scope.source = previous

    def documents(self, collection: str | None = None) -> list[dict]:
        docs = self.runtime.store.documents()
        return [d for d in docs if not collection or d["collection"] == collection]

    def not_indexed(self) -> list[tuple[str, str, str]]:
        from hecwise.security.policy import evaluate

        out = []
        indexed = {d["doc_id"] for d in self.runtime.store.documents()}
        for d in self.runtime.manifest.documents.values():
            if d.id not in indexed:
                out.append((d.id, d.title, evaluate(d).reason))
        return out
