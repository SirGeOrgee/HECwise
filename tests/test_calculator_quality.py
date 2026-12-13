import math

import pytest

from hecwise.agents import quality
from hecwise.agents.evidence import Ledger, cited_ids
from hecwise.tools.calculator import CalcError, calculate, format_number


# ------------------------------------------------------------- calculator
def test_case_brief_numbers():
    assert calculate("employees * adoption", {"employees": 37000, "adoption": 0.92}) == pytest.approx(34040)
    assert calculate("compound(1.3, 0.10, 12)") == pytest.approx(1.3 * 1.1 ** 12)


def test_financial_functions():
    assert calculate("npv(0.1, [-100, 60, 60])") == pytest.approx(-100 + 60 / 1.1 + 60 / 1.21)
    r = calculate("irr([-100, 60, 60])")
    assert calculate("npv(r, [-100, 60, 60])", {"r": r}) == pytest.approx(0, abs=1e-6)
    assert calculate("cagr(100, 121, 2)") == pytest.approx(0.1)
    assert calculate("roi(150, 100)") == pytest.approx(0.5)
    assert calculate("payback(100, [40, 40, 40])") == pytest.approx(2.5)
    assert calculate("pct_change(80, 100)") == pytest.approx(0.25)


@pytest.mark.parametrize("expr", ["__import__('os').system('x')", "open('f')", "(1).__class__",
                                  "[x for x in range(3)]", "lambda: 1", "a.b"])
def test_calculator_rejects_code(expr):
    with pytest.raises(CalcError):
        calculate(expr, {"a": 1})


def test_calculator_errors():
    with pytest.raises(CalcError):
        calculate("1/0")
    with pytest.raises(CalcError):
        calculate("2 ** 100000")
    with pytest.raises(CalcError):
        calculate("x + 1")  # unknown variable


def test_format_number():
    assert format_number(34040.0) == "34,040"
    assert format_number(0.25) == "0.25"


# ---------------------------------------------------------------- quality
def ledger_with(text="95 % des organisations ne constatent aucun impact mesurable (MIT, 2025)."):
    led = Ledger()
    led.add_kb(chunk_id="intro:p5:c0", doc_id="intro", page=5, text=text, title="Intro", citation="El Fassi (2026)",
               collection="course_materials", derived=False, turn=1, origin="orchestrator")
    return led


def test_parse_meta():
    text, scope, verify = quality.parse_meta('Answer here.\n<hecwise scope="in_scope" verify="recommended"/>')
    assert text == "Answer here." and scope == "in_scope" and verify == "recommended"
    text, scope, _ = quality.parse_meta("No tag")
    assert scope == "unknown" and text == "No tag"
    _, scope, _ = quality.parse_meta('x\n<hecwise scope="bogus" verify="no"/>')
    assert scope == "unknown"


def test_invalid_citation_detected_and_stripped():
    led = ledger_with()
    ans = "Claim A [E1]. Claim B [E7]. Both [E1, E9]."
    rep = quality.run_checks(ans, led)
    assert rep.invalid_citations == ["E7", "E9"]
    fixed = quality.strip_invalid_citations(ans, rep.invalid_citations)
    assert "[E7]" not in fixed and "[E1]" in fixed and "E9" not in fixed


def test_quote_check():
    led = ledger_with()
    ok = quality.run_checks('Le cours indique « 95 % des organisations ne constatent aucun impact mesurable » [E1].', led)
    assert not ok.quote_failures
    bad = quality.run_checks('Le cours indique « toutes les entreprises gagnent beaucoup d argent avec l IA » [E1].', led)
    assert bad.quote_failures


def test_number_hints():
    led = ledger_with()
    good = quality.run_checks("Selon le cours, 95 % des organisations n'ont aucun impact [E1].", led)
    assert not good.number_hints
    bad = quality.run_checks("Selon le cours, 87 % des organisations n'ont aucun impact [E1].", led)
    assert bad.number_hints


def test_cited_ids_order_and_dedup():
    assert cited_ids("a [E2] b [E1, W3] c [E2] d [C1]") == ["E2", "E1", "W3", "C1"]


def test_ledger_dedup_and_roundtrip():
    led = ledger_with()
    again = led.add_kb(chunk_id="intro:p5:c0", doc_id="intro", page=5, text="short", title="Intro",
                       citation="x", collection="c", derived=False, turn=2, origin="research")
    assert again.id == "E1" and len(led.items) == 1
    w = led.add_web(url="https://a.org", title="A", text="t", turn=1, origin="web")
    c = led.add_calc("x = 2", 1, "orchestrator")
    assert (w.id, c.id) == ("W1", "C1")
    led2 = Ledger.from_dict(led.to_dict())
    assert led2.get("W1").url == "https://a.org" and led2.counters == led.counters
    assert led2.add_web(url="https://a.org", title="A", text="t2", turn=2, origin="web").id == "W1"


# ------------------------------------------------- quotations: pairing, PDF layout, readable note
# Synthetic page text in the shape PDF extraction gives a table whose cell wraps over two rows.
TABLE_PAGE = ("|**In the design**|**What happened**|**Lesson**|\n|---|---|---|\n"
              "|Review drops weak|3 dropped, 1 corrected, out of 40|Keep the reviewer separate: it uses|\n"
              "|items||other tools and has not read the<br>first draft|\n")


def test_short_quote_does_not_shift_the_pairing_of_quotation_marks():
    led = ledger_with(TABLE_PAGE)
    # "draft" is short: it must not make the check pair its closing mark with the next quote's opening mark
    answer = ('| Control | How | Lesson |\n|---|---|---|\n'
              '| Sign-off | Messages stay a "draft" and stays visible | Independent subagent. Course lesson: '
              '"Keep the reviewer separate: it uses other tools and has not read the first draft." [E1] |')
    quotes = [q for q, _ in quality.iter_quotes(answer)]
    assert quotes == ["Keep the reviewer separate: it uses other tools and has not read the first draft."]
    assert not any("stays visible" in q for q in quotes)
    rep = quality.run_checks(answer, led)
    assert not rep.quote_failures   # the real quotation is found despite the table layout


def test_prose_between_two_quotes_is_never_checked_as_a_quotation():
    answer = ('Read as "directional at best", as they come from summarised notes "rather than precise '
              'accounting of each firm" [E1].')
    assert [q for q, _ in quality.iter_quotes(answer)] == ["rather than precise accounting of each firm"]


@pytest.mark.parametrize("quote", [
    "Keep the reviewer separate: it uses other tools and has not read the first draft",    # exact words
    "Keep the reviewer separate … has not read the first draft",                            # ellipsis
])
def test_quote_split_by_pdf_layout_is_found(quote):
    assert quality.quote_in_sources(quote, ["E1"], ledger_with(TABLE_PAGE)) is True


@pytest.mark.parametrize("quote", [
    "Keep the reviewer separate: it uses better tools and has not read the first draft",   # word changed
    "Keep the reviewer separate: it always uses other tools and has not read the first draft",  # word added
    "Keep the reviewer separate: it uses other tools and has read the first draft",          # negation removed
    "3 dropped, 1 corrected, out of 400",                                                     # number changed
])
def test_altered_quotation_still_fails(quote):
    assert quality.quote_in_sources(quote, ["E1"], ledger_with(TABLE_PAGE)) is False


def test_layout_tolerance_never_skips_a_negation():
    led = ledger_with("The pilot did not\nreach production in most firms.")
    assert quality.quote_in_sources("The pilot did reach production in most firms", ["E1"], led) is False
    assert quality.quote_in_sources("The pilot did not reach production in most firms", ["E1"], led) is True


def test_verification_note_is_readable():
    led = ledger_with()
    claims = [
        {"claim": "| Human sign-off | **Draft, not sent** [E1] |", "citations": ["E1"], "verdict": "unsupported",
         "issue_type": "not_in_cited_source", "issue": "E1 does not mention drafts or sending", "suggested_fix": ""},
        {"claim": "5% of organisations reach production with lasting impact, as stated on pages 3 and 7.",
         "citations": ["E1", "E99"], "verdict": "partially_supported", "issue_type": "incomplete_citation",
         "issue": "E1 gives the 5% figure but not the lasting-impact wording.", "suggested_fix": ""},
        {"claim": "x |", "citations": ["E1"], "verdict": "contradicted", "issue_type": "contradiction",
         "issue": "E1 says the opposite of the statement.", "suggested_fix": ""},
    ]
    det = quality.DeterministicReport(quote_details=[("Draft, not sent to anyone at all today", ["E1"])])
    lines = quality.verification_note(claims, det, valid_id=lambda i: led.get(i) is not None)
    assert lines[0] == ("**Not found in the cited source:** “Human sign-off — Draft, not sent” [E1]. "
                        "*Reason:* E1 does not mention drafts or sending.")
    assert lines[1].startswith("**Only partly covered by the cited source (citation incomplete):** “5% of")
    assert "[E1]." in lines[1] and "E99" not in lines[1]   # an ID that was never retrieved is not shown
    assert lines[2] == "**Contradicted by the cited source:** E1 says the opposite of the statement. [E1]"
    assert lines[3] == ("**Quotation not found word for word in the cited source:** "
                        "“Draft, not sent to anyone at all today” [E1].")
    assert not any("|" in ln or "**Draft" in ln for ln in lines)
    long = quality._clip("word " * 200, 100)
    assert len(long) <= 102 and long.endswith("…") and "  " not in long


def test_calc_record_never_labels_a_decimal_rate_as_percent(tmp_path, settings):
    """irr() returns 0.097; with unit '%' the C# record must not read '0.097 %' (wrong by x100)."""
    from hecwise.agents.tools import Toolbox, ToolContext
    from hecwise.runtime import build_runtime
    from tests.conftest import FakeAnthropic, FakeEmbedder

    rt = build_runtime(settings=settings, llm_client=FakeAnthropic([]), embedder=FakeEmbedder())
    ctx = ToolContext(runtime=rt, skills=None, ledger=Ledger(), turn=1, web_enabled=False, status=lambda m: None)
    tb = Toolbox(ctx, origin="orchestrator")
    out = tb._t_calculate("irr([-200000, 80000, 80000, 80000])", "IRR", unit="%")
    assert "(decimal) = 9.701 %" in out and "0.097 %" not in out
    out = tb._t_calculate("irr([-200000, 80000, 80000, 80000]) * 100", "IRR in percent", unit="%")
    assert out.split("\n")[0].endswith("* 100 = 9.701 %")   # already in percent: unchanged
    out = tb._t_calculate("npv(0.08, [-200000, 80000, 80000, 80000])", "NPV", unit="CHF")
    assert "= 6,167.759 CHF" in out
