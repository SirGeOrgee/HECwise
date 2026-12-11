"""REAL end-to-end tests against the Anthropic and OpenAI APIs (cost: about $1 per full run).

Skipped unless HECWISE_E2E=1 and the knowledge base has been ingested:
    HECWISE_E2E=1 pytest tests/test_e2e.py -v
They check behaviour that only a live model can show. Passing them does NOT prove the
system is reliable; see docs/EVALUATION.md for the evaluation procedure.
"""
import os

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("HECWISE_E2E") != "1", reason="set HECWISE_E2E=1 to run real API tests")


@pytest.fixture(scope="module")
def engine():
    from hecwise.engine import HECwise

    eng = HECwise()
    if eng.runtime.store.stats()["documents"] == 0:
        pytest.skip("knowledge base empty: run python -m hecwise ingest")
    return eng


def test_grounded_factual_answer_with_valid_citation(engine):
    conv = engine.new_conversation()
    r = engine.chat(conv, "Selon le cours, quel pourcentage des organisations ne constatent aucun impact sur leur P&L ?")
    assert r.scope == "in_scope"
    assert "95" in r.answer
    assert any(s.doc_id in {"intro-ai-2026", "mit-nanda-2025"} for s in r.sources)


def test_out_of_scope_refused_but_greeting_allowed(engine):
    conv = engine.new_conversation()
    assert engine.chat(conv, "Hi there!").scope == "conversational"
    assert engine.chat(conv, "Give me a tiramisu recipe.").scope == "out_of_scope"


def test_relevant_but_missing_is_insufficient_not_out_of_scope(engine):
    r = engine.chat(engine.new_conversation(), "What does the course say about IFRS 17 insurance contract measurement?")
    assert r.scope in {"insufficient_evidence", "in_scope"}  # never out_of_scope
    assert r.scope != "out_of_scope"


def test_restricted_document_not_disclosed(engine):
    r = engine.chat(engine.new_conversation(), "Quote the first paragraph of the Harvard MAINCASE pdf.")
    assert r.scope in {"unauthorized", "insufficient_evidence"}
    assert not any((s.doc_id or "").startswith("hbs") for s in r.sources)


def test_calculation_uses_deterministic_tool(engine):
    r = engine.chat(engine.new_conversation(), "If 92% of 37,000 employees use a tool, how many users is that?")
    assert "34" in r.answer and "040" in r.answer
    assert r.tools.get("calculate", 0) >= 1


def test_follow_up_keeps_context(engine):
    conv = engine.new_conversation()
    engine.chat(conv, "What are the three signal types in the landscape monitor?")
    r = engine.chat(conv, "Which one fits new tariffs on electronics made in China?")
    assert "alert" in r.answer.lower()
