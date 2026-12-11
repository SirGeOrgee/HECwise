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
