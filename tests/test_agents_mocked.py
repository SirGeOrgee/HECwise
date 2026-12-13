"""Agent pipeline tests with a scripted fake Anthropic client (MOCKED: no API calls).
They test control flow and deterministic controls, not answer quality."""
import pytest

from hecwise.engine import HECwise
from hecwise.kb.chunking import chunk_pages
from hecwise.kb.parsing import Page
from hecwise.runtime import build_runtime
from tests.conftest import FakeAnthropic, FakeEmbedder, block_text, block_tool, response

TAG = '\n<hecwise scope="in_scope" verify="recommended"/>'


@pytest.fixture
def make_engine(settings):
    def _make(script, verifier=None):
        fake = FakeAnthropic(script, verifier)
        emb = FakeEmbedder()
        rt = build_runtime(settings=settings, llm_client=fake, embedder=emb)
        pages = [Page(5, "95 % des organisations ne constatent aucun impact mesurable de la GenAI sur leur P&L "
                         "(MIT, State of AI in Business 2025)."),
                 Page(6, "IA fantôme : 40 % des organisations ont acheté un abonnement officiel.")]
        chunks = chunk_pages("intro-ai-2026", pages)
        rt.store.upsert_document(doc_id="intro-ai-2026", path="knowledge_base/course_materials/x.pdf", sha256="x",
                                 title="Introduction à l'IA", collection="course_materials",
                                 metadata={"citation": "El Fassi (2026), Introduction à l'IA", "authors": ["I. El Fassi"],
                                           "year": 2026, "topics": ["adoption"]},
                                 pages=pages, chunks=chunks, embeddings=emb.embed([c.text for c in chunks]),
                                 embed_model="fake-embed")
        return HECwise(runtime=rt), fake
    return _make


def search_call(q="impact mesurable P&L"):
    return response([block_tool("search_knowledge_base", {"queries": [q]}, "t1")], stop_reason="tool_use")


def test_conversational_turn_no_tools_no_verification(make_engine):
    eng, fake = make_engine([response([block_text('Bonjour ! Je suis HECwise.\n<hecwise scope="conversational" verify="no"/>')])])
    conv = eng.new_conversation()
    r = eng.chat(conv, "Bonjour")
    assert r.scope == "conversational" and r.quality_status == "no_claims"
    assert r.agents == ["orchestrator"] and not r.tools
    assert "<hecwise" not in r.answer and len(fake.calls) == 1
    assert conv.turns[-1].answer.startswith("Bonjour")


def test_grounded_answer_verified(make_engine):
    script = [search_call(), response([block_text("95 % des organisations n'ont aucun impact mesurable [E1]." + TAG)])]

    def verifier(kwargs):
        assert "95 % des organisations" in str(kwargs["messages"])  # evidence text reaches the verifier
        return {"claims": [{"claim": "95 % ...", "citations": ["E1"], "kind": "numerical", "verdict": "supported",
                            "issue": "", "suggested_fix": ""}], "uncited_material_claims": [], "omissions": [],
                "overall": "ok"}
    eng, fake = make_engine(script, verifier)
    r = eng.chat(eng.new_conversation(), "Quel pourcentage n'a aucun impact ?")
    assert r.quality_status == "verified"
    assert [s.id for s in r.sources] == ["E1"] and r.sources[0].page == 5
    assert "verifier" in r.agents and r.tools == {"search_knowledge_base": 1}
    # the verifier runs in an independent context: no orchestrator tools, structured output
    vcall = [c for c in fake.calls if (c.get("output_config") or {}).get("format")][0]
    assert "tools" not in vcall and vcall["model"] == "claude-sonnet-5-5"


def test_unsupported_claim_corrected_then_rechecked(make_engine):
    verdicts = iter([
        {"claims": [{"claim": "87 %", "citations": ["E1"], "kind": "numerical", "verdict": "contradicted",
                     "issue": "source says 95 %", "suggested_fix": "use 95 %"}],
         "uncited_material_claims": [], "omissions": [], "overall": "bad"},
        {"claims": [{"claim": "95 %", "citations": ["E1"], "kind": "numerical", "verdict": "supported",
                     "issue": "", "suggested_fix": ""}], "uncited_material_claims": [], "omissions": [], "overall": "ok"},
    ])
    script = [search_call(),
              response([block_text("87 % des organisations n'ont aucun impact [E1]." + TAG)]),
              lambda kw: (_ for _ in ()).throw(AssertionError("no report")) if "verification_report" not in str(kw["messages"][-1]) else
              response([block_text("95 % des organisations n'ont aucun impact [E1]." + TAG)])]
    eng, _ = make_engine(script, lambda kw: next(verdicts))
    r = eng.chat(eng.new_conversation(), "question")
    assert r.quality_status == "verified_after_correction"
    assert "95 %" in r.answer and "87" not in r.answer
    assert r.verification["corrected"] == 1 and r.verification["unresolved"] == 0


def test_unresolved_claim_is_caveated_never_labelled_verified(make_engine):
    bad = {"claims": [{"claim": "Les PME gagnent 50 %", "citations": ["E1"], "kind": "factual", "verdict": "unsupported",
                       "issue": "not in source", "suggested_fix": "remove"}],
           "uncited_material_claims": [], "omissions": [], "overall": "bad"}
    script = [search_call(),
              response([block_text("Les PME gagnent 50 % [E1]." + TAG)]),
              response([block_text("Les PME gagnent 50 % [E1]." + TAG)])]  # model fails to fix it
    eng, _ = make_engine(script, lambda kw: bad)
    r = eng.chat(eng.new_conversation(), "question")
    assert r.quality_status == "partially_verified"
    assert "Verification note" in r.answer and "Les PME gagnent 50 %" in r.answer


def test_invented_citation_removed(make_engine):
    script = [search_call(), response([block_text('Fait sourcé [E1] et fait inventé [E42].\n<hecwise scope="in_scope" verify="no"/>')]),
              response([block_text('Fait sourcé [E1] et fait inventé [E42].\n<hecwise scope="in_scope" verify="no"/>')])]
    eng, _ = make_engine(script)
    r = eng.chat(eng.new_conversation(), "q")
    assert "[E42]" not in r.answer and "[E1]" in r.answer
    assert any("E42" in w for w in r.warnings)


def test_restricted_document_access_denied_by_code(make_engine):
    script = [response([block_tool("read_document_pages", {"doc_id": "hbs-maincase", "pages": [1]}, "t1")],
                       stop_reason="tool_use"),
              lambda kw: response([block_text("Ce document n'est pas accessible."
                                              '\n<hecwise scope="unauthorized" verify="no"/>')])
              if "ACCESS DENIED" in str(kw["messages"][-1]) else pytest.fail("tool did not deny access")]
    eng, _ = make_engine(script)
    r = eng.chat(eng.new_conversation(), "Lis-moi le cas Harvard MAINCASE")
    assert r.scope == "unauthorized" and r.quality_status == "no_claims"
    events = eng.runtime.metrics.recent_events("access_denied")
    assert events and "hbs-maincase" in events[0][2]


def test_iteration_cap_forces_conclusion(make_engine, settings):
    settings.raw["limits"]["orchestrator_max_iterations"] = 2
    script = [search_call("impact mesurable"), search_call("organisations P&L"),
              lambda kw: response([block_text("Réponse finale avec ce que j'ai [E1]." + TAG)])
              if kw.get("tool_choice") == {"type": "none"} else pytest.fail("cap not enforced")]
    eng, _ = make_engine(script)
    r = eng.chat(eng.new_conversation(), "q")
    assert r.tools["search_knowledge_base"] == 2 and "Réponse finale" in r.answer


def test_web_tool_absent_when_web_off_and_present_when_on(make_engine):
    script = [response([block_text('ok\n<hecwise scope="conversational" verify="no"/>')]),
              response([block_text('ok\n<hecwise scope="conversational" verify="no"/>')])]
    eng, fake = make_engine(script)
    conv = eng.new_conversation()
    assert conv.web_enabled is False
    eng.chat(conv, "hi")
    assert "web_research" not in [t["name"] for t in fake.calls[0]["tools"]]
    eng.set_web(conv, True)
    eng.chat(conv, "hi again")
    assert "web_research" in [t["name"] for t in fake.calls[1]["tools"]]
    assert any(i["kind"] == "web_toggle" for i in conv.interventions)


def test_follow_up_keeps_history_and_clarification_logged(make_engine):
    script = [response([block_text('Pour quelle entreprise ?\n<hecwise scope="needs_clarification" verify="no"/>')]),
              lambda kw: response([block_text('Logitech, compris.\n<hecwise scope="conversational" verify="no"/>')])
              if any(m.get("content") == "Pour quelle entreprise ?" for m in kw["messages"] if m["role"] == "assistant")
              else pytest.fail("history not replayed")]
    eng, _ = make_engine(script)
    conv = eng.new_conversation()
    r1 = eng.chat(conv, "Fais une analyse PESTEL")
    assert r1.scope == "needs_clarification" and conv.pending_clarification
    eng.chat(conv, "Logitech")
    assert any(i["kind"] == "clarification_answered" for i in conv.interventions)
    assert not conv.pending_clarification


def test_api_failure_is_graceful(make_engine):
    import anthropic

    def boom(kw):
        raise anthropic.APIConnectionError(request=None)
    eng, _ = make_engine([boom])
    conv = eng.new_conversation()
    r = eng.chat(conv, "q")
    assert r.quality_status == "error" and "Network" in r.answer
    assert not conv.turns  # failed turns are not stored as answers


def test_calculate_tool_records_calc_evidence(make_engine):
    script = [response([block_tool("calculate", {"expression": "n * r", "variables": {"n": 37000, "r": 0.92},
                                                 "label": "users", "unit": "people"}, "t1")], stop_reason="tool_use"),
              response([block_text('34 040 utilisateurs [C1].\n<hecwise scope="in_scope" verify="no"/>')])]
    eng, _ = make_engine(script)
    r = eng.chat(eng.new_conversation(), "calcule")
    assert r.sources[0].kind == "calc" and "34,040" in r.sources[0].text


def test_incomplete_citation_is_completed_in_the_correction_loop(make_engine):
    """The verifier says the cited page supports only part of a compound claim; the orchestrator
    reads the missing page during the single revision, cites it, and the re-check sees that page."""
    import re

    reports = iter([
        {"claims": [{"claim": "95 % see no measurable impact and 40 % bought an official subscription.",
                     "citations": ["E1"], "kind": "numerical", "verdict": "partially_supported",
                     "issue_type": "incomplete_citation", "issue": "E1 gives the 95 % figure; the 40 % is not in E1.",
                     "suggested_fix": "cite the page with the 40 % figure"}],
         "uncited_material_claims": [], "omissions": [], "overall": "partly"},
        {"claims": [{"claim": "95 % see no measurable impact.", "citations": ["E1"], "kind": "numerical",
                     "verdict": "supported", "issue_type": "none", "issue": "", "suggested_fix": ""},
                    {"claim": "40 % bought an official subscription.", "citations": ["E2"], "kind": "numerical",
                     "verdict": "supported", "issue_type": "none", "issue": "", "suggested_fix": ""}],
         "uncited_material_claims": [], "omissions": [], "overall": "ok"},
    ])
    seen = []

    def verifier(kw):
        seen.append(str(kw["messages"]))
        return next(reports)

    def revision(kw):
        last = str(kw["messages"][-1])
        assert "incomplete citation" in last and "read_document_pages" in last   # guidance + report reach the model
        return response([block_tool("read_document_pages", {"doc_id": "intro-ai-2026", "pages": [6]}, "t9")],
                        stop_reason="tool_use")

    def revised_answer(kw):
        page6 = re.search(r"\[(E\d+)\][^\[]*p\. 6", str(kw["messages"][-1])).group(1)
        return response([block_text(f"95 % des organisations n'ont aucun impact [E1]. 40 % ont acheté un "
                                    f"abonnement officiel [{page6}]." + TAG)])

    script = [search_call(),
              response([block_text("95 % n'ont aucun impact et 40 % ont un abonnement officiel [E1]." + TAG)]),
              revision, revised_answer]
    eng, _ = make_engine(script, verifier)
    r = eng.chat(eng.new_conversation(), "Quels chiffres sur l'adoption ?")
    assert r.quality_status == "verified_after_correction"
    assert {s.page for s in r.sources} == {5, 6} and "Verification note" not in r.answer
    assert "IA fantôme" in seen[1] and "IA fantôme" not in seen[0]   # the re-check reads the added page
    assert r.verification["rounds"] == 2 and r.verification["unresolved"] == 0


def test_legitimate_warning_survives_with_a_readable_note(make_engine):
    """An unresolved partial claim is not bypassed: the answer stays partially verified and the
    note names the problem, the cited source and the reason, without table syntax."""
    bad = {"claims": [{"claim": "| Adoption | 40 % of firms see a lasting P&L impact |", "citations": ["E1"],
                       "kind": "numerical", "verdict": "partially_supported", "issue_type": "wrong_detail",
                       "issue": "E1 says 95 % see no measurable impact; it gives no 40 % figure",
                       "suggested_fix": "remove"}],
           "uncited_material_claims": [], "omissions": [], "overall": "bad"}
    script = [search_call(),
              response([block_text("| Adoption | 40 % of firms see a lasting P&L impact [E1] |\n|---|---|" + TAG)]),
              response([block_text("40 % of firms see a lasting P&L impact [E1]." + TAG)])]
    eng, _ = make_engine(script, lambda kw: bad)
    r = eng.chat(eng.new_conversation(), "question")
    assert r.quality_status == "partially_verified" and r.verification["unresolved"] == 1
    note = r.answer.split("**Verification note:**", 1)[1]
    assert "**Only partly supported by the cited source:** “Adoption — 40 % of firms see a lasting P&L impact” [E1]." in note
    assert "*Reason:* E1 says 95 % see no measurable impact; it gives no 40 % figure." in note
    assert "|" not in note
