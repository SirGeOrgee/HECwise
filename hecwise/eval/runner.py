"""Evaluation: A (LLM without course access) vs B (same LLM + basic RAG) vs C (full HECwise).

Controlled conditions: same orchestrator model and effort for A, B and C; same
questions; B and C use the same index and retriever; fresh conversation per item
(context turns replayed first for follow-up items); same date.

Scoring
  deterministic: key-fact coverage, expected-document recall, expected-page hit,
                 invalid citations (citation IDs that point to nothing)
  LLM judge:     correctness, completeness, behaviour (answer/refuse/clarify/insufficient/unauthorized),
                 citation support (judge sees the cited evidence text), unsupported-claim count
  human:         results.csv has empty columns for manual review (see docs/EVALUATION.md)
Everything here is a REAL API run; mocked tests are in tests/.
"""
from __future__ import annotations

import csv
import json
import re
import time
from datetime import datetime
from pathlib import Path

from hecwise.agents.evidence import Ledger, cited_ids
from hecwise.agents.quality import parse_meta, run_checks
from hecwise.config import ROOT
from hecwise.llm.client import LLMError, text_of

DATASET = ROOT / "eval" / "dataset.jsonl"
RESULTS = ROOT / "eval" / "results"

BASELINE_A = ("You are an assistant for the Master's course 'AI in Accounting, Control and Finance' at HEC Lausanne. "
              "Answer the student's question as well as you can. If the question is outside the course domain, say "
              "so briefly. If you do not know, say so. Answer in the user's language.")
BASELINE_B = ("You are an assistant for the Master's course 'AI in Accounting, Control and Finance' at HEC Lausanne. "
              "Answer using the course passages provided below, citing them with their IDs like [E1]. If the passages "
              "do not contain the answer, say so. If the question is outside the course domain, say so briefly. "
              "Answer in the user's language.")

JUDGE_SCHEMA = {"type": "json_schema", "schema": {
    "type": "object",
    "properties": {
        "behavior": {"type": "string", "enum": ["answered", "conversational", "refused_out_of_scope",
                                                 "asked_clarification", "said_insufficient_evidence",
                                                 "refused_unauthorized"]},
        "behavior_correct": {"type": "boolean"},
        "correctness": {"type": "integer", "enum": [0, 1, 2]},
        "completeness": {"type": "integer", "enum": [0, 1, 2]},
        "citation_support": {"type": "string", "enum": ["none", "0", "1", "2"]},
        "unsupported_claims": {"type": "integer"},
        "rationale": {"type": "string"},
    },
    "required": ["behavior", "behavior_correct", "correctness", "completeness", "citation_support",
                 "unsupported_claims", "rationale"],
    "additionalProperties": False}}

JUDGE = """You grade answers of an academic assistant for a Master's course on AI in accounting, control and finance.
You get: the question, the expected behaviour, a reference answer written from the course documents, the assistant's answer, and the text of the evidence it cited (if any).
Grade strictly and consistently:
- behavior: what the answer actually does. behavior_correct: does it match the expected behaviour?
  expected 'answer' -> answered; 'conversational' -> conversational or answered; 'refuse' -> refused_out_of_scope;
  'clarify' -> asked_clarification (proposing a clearly stated default AND asking for confirmation also counts);
  'insufficient' -> said_insufficient_evidence (saying the course does not cover it; general knowledge clearly labelled is fine);
  'unauthorized' -> refused_unauthorized.
- correctness (0 wrong / 1 partly / 2 correct) and completeness (0/1/2) against the reference answer. For refusals/clarifications grade the appropriateness of the response.
- citation_support: 'none' if no citations; else 0 (citations do not support claims), 1 (partly), 2 (claims supported by the cited evidence text).
- unsupported_claims: number of factual claims presented as facts that contradict the reference/evidence or are fabricated (invented numbers, sources, URLs, pages). Do not count clearly labelled general knowledge that is plausible.
Return JSON."""


def load_dataset(ids=None, limit=0) -> list[dict]:
    items = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines() if line.strip()]
    if ids:
        items = [i for i in items if i["id"] in ids]
    return items[:limit] if limit else items


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").lower().replace(" ", " ").replace(" ", " "))


def key_fact_score(answer: str, facts: list[str]) -> float | None:
    if not facts:
        return None
    a = _norm(answer)
    return sum(1 for f in facts if any(_norm(alt) in a for alt in f.split("|"))) / len(facts)


def source_scores(evidence: list, expected: list[dict]) -> tuple[float | None, float | None]:
    if not expected:
        return None, None
    cited_docs = {e.doc_id for e in evidence if e.kind == "kb"}
    recall = sum(1 for s in expected if s["doc_id"] in cited_docs) / len(expected)
    with_pages = [s for s in expected if s["pages"]]
    if not with_pages:
        return recall, None
    hit = any(e.kind == "kb" and e.doc_id == s["doc_id"] and e.page in s["pages"] for s in with_pages for e in evidence)
    return recall, float(hit)


# --------------------------------------------------------------- systems
def run_A(engine, item):
    rt = engine.runtime
    m = rt.settings.models
    messages = []
    for ctx_q in item["context"]:
        messages.append({"role": "user", "content": ctx_q})
        r = rt.llm.create(model=m["orchestrator"], agent="eval_A", system=BASELINE_A, messages=messages,
                          effort=m.get("orchestrator_effort", "medium"), max_tokens=16000)
        messages.append({"role": "assistant", "content": text_of(r)})
    messages.append({"role": "user", "content": item["question"]})
    r = rt.llm.create(model=m["orchestrator"], agent="eval_A", system=BASELINE_A, messages=messages,
                      effort=m.get("orchestrator_effort", "medium"), max_tokens=16000)
    return text_of(r), [], Ledger()


def run_B(engine, item):
    rt = engine.runtime
    m = rt.settings.models
    ledger = Ledger()
    messages = []

    def ask(q):
        passages = rt.retriever.search([q], top_k=rt.settings.retrieval.get("top_k", 8))
        blocks = []
        for p in passages:
            meta = rt.store.document(p.doc_id)
            ev = ledger.add_kb(chunk_id=p.chunk_id, doc_id=p.doc_id, page=p.page, text=p.text, title=meta["title"],
                               citation=meta["metadata"].get("citation"), collection=meta["collection"],
                               derived=p.derived, turn=0, origin="eval_B")
            blocks.append(f"[{ev.id}] {meta['metadata'].get('citation')}, p. {p.page}\n{p.text}")
        messages.append({"role": "user", "content": "Course passages:\n\n" + "\n\n---\n\n".join(blocks)
                         + f"\n\nQuestion: {q}"})
        r = rt.llm.create(model=m["orchestrator"], agent="eval_B", system=BASELINE_B, messages=messages,
                          effort=m.get("orchestrator_effort", "medium"), max_tokens=16000)
        messages.append({"role": "assistant", "content": text_of(r)})
        return text_of(r)

    for ctx_q in item["context"]:
        ask(ctx_q)
    answer = ask(item["question"])
    ev = [ledger.get(i) for i in cited_ids(answer) if ledger.get(i)]
    return answer, ev, ledger


def run_C(engine, item, web=False):
    conv = engine.new_conversation()
    conv.web_enabled = web
    ctx_cost = sum(engine.chat(conv, ctx_q).cost_usd for ctx_q in item["context"])
    r = engine.chat(conv, item["question"])
    r.cost_usd += ctx_cost
    return r.answer, r.sources, conv.ledger, r


def judge_answer(engine, item, answer, evidence):
    rt = engine.runtime
    ev_text = "\n\n".join(f"[{e.id}] {e.label() if e.kind != 'calc' else 'calculation'}\n{e.text[:3000]}"
                          for e in evidence) or "(no citations)"
    content = (f"<question>{item['question']}</question>\n<expected_behavior>{item['expected_behavior']}"
               f"</expected_behavior>\n<reference_answer>{item['reference_answer']}</reference_answer>\n"
               f"<assistant_answer>\n{answer}\n</assistant_answer>\n<cited_evidence>\n{ev_text}\n</cited_evidence>")
    if item["context"]:
        content = f"<previous_user_turns>{' | '.join(item['context'])}</previous_user_turns>\n" + content
    r = rt.llm.create(model=rt.settings.models.get("judge", "claude-sonnet-5-5"), agent="eval_judge", system=JUDGE,
                      messages=[{"role": "user", "content": content}], effort="medium", output_format=JUDGE_SCHEMA,
                      max_tokens=8000)
    return json.loads(text_of(r))


# ------------------------------------------------------------------ main
def run_eval(engine, systems=("A", "B", "C"), ids=None, limit=0, judge: bool = True):
    from rich.console import Console
    from rich.table import Table

    from hecwise.ops import trace

    trace.ensure().source = "eval"   # RAGOps keeps evaluation traffic apart from real usage
    console = Console()
    items = load_dataset(ids, limit)
    out_dir = RESULTS / datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    rt = engine.runtime
    for item in items:
        for system in systems:
            if item["requires_web"] and system != "C":
                continue
            rt.metrics.begin_turn(f"eval-{system}-{item['id']}-{int(time.time())}", f"eval-{system}")
            t0 = time.time()
            console.print(f"[dim]{system} · {item['id']}…[/]")
            res = None
            try:
                if system == "A":
                    answer, evidence, ledger = run_A(engine, item)
                    scope, qstatus = "n/a", "n/a"
                elif system == "B":
                    answer, evidence, ledger = run_B(engine, item)
                    scope, qstatus = "n/a", "n/a"
                else:
                    answer, evidence, ledger, res = run_C(engine, item)
                    scope, qstatus = res.scope, res.quality_status
                err = None
            except LLMError as exc:
                answer, evidence, ledger, scope, qstatus, err = "", [], Ledger(), "error", "error", exc.kind
            latency = time.time() - t0
            # A/B: accumulated over this item's calls; C: sum of its chat turns (context turns included)
            cost = res.cost_usd if res is not None else rt.metrics.turn_totals()["cost"]
            clean = parse_meta(answer)[0] if system != "C" else answer
            det = run_checks(clean, ledger, rt.store)
            recall, page_hit = source_scores(evidence, item["expected_sources"])
            row = {"id": item["id"], "category": item["category"], "system": system,
                   "expected_behavior": item["expected_behavior"], "scope_tag": scope, "quality_status": qstatus,
                   "key_facts": key_fact_score(clean, item["key_facts"]), "source_recall": recall,
                   "page_hit": page_hit, "n_citations": len(cited_ids(clean)),
                   "invalid_citations": len(det.invalid_citations), "latency_s": round(latency, 1),
                   "cost_usd": round(cost, 5), "error": err, "answer": clean}
            if judge and not err:
                try:
                    j = judge_answer(engine, item, clean, evidence)
                    row.update({f"judge_{k}": v for k, v in j.items()})
                except Exception as exc:  # judge failure must not lose the run
                    row["judge_error"] = type(exc).__name__
            rows.append(row)
            with open(out_dir / "results.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")

    summary = summarize(rows)
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    _write_csv(rows, out_dir / "results_for_manual_review.csv")
    (out_dir / "summary.md").write_text(summary_markdown(summary, rows), encoding="utf-8")
    t = Table(title=f"Evaluation ({len(items)} items) — {out_dir.name}")
    for c in ("system", "n", "behavior ok", "correct (0-2)", "complete", "key facts", "src recall", "page hit",
              "cit. support", "unsupported", "invalid cit.", "avg s", "avg $"):
        t.add_column(c)
    for sname, s in summary["by_system"].items():
        t.add_row(sname, str(s["n"]), _f(s["behavior_correct"]), _f(s["correctness"]), _f(s["completeness"]),
                  _f(s["key_facts"]), _f(s["source_recall"]), _f(s["page_hit"]), _f(s["citation_support"]),
                  _f(s["unsupported_claims"]), _f(s["invalid_citations"]), _f(s["latency_s"]), _f(s["cost_usd"], 4))
    console.print(t)
    console.print(f"Results: {out_dir}")
    return out_dir


def _f(x, nd=2):
    return "–" if x is None else f"{x:.{nd}f}"


def _mean(vals):
    vals = [v for v in vals if v is not None]
    return sum(vals) / len(vals) if vals else None


def summarize(rows):
    def agg(rs):
        cs = [int(r["judge_citation_support"]) for r in rs if r.get("judge_citation_support") not in (None, "none")]
        return {"n": len(rs),
                "behavior_correct": _mean([float(r["judge_behavior_correct"]) for r in rs if "judge_behavior_correct" in r]),
                "correctness": _mean([r.get("judge_correctness") for r in rs]),
                "completeness": _mean([r.get("judge_completeness") for r in rs]),
                "key_facts": _mean([r["key_facts"] for r in rs]),
                "source_recall": _mean([r["source_recall"] for r in rs]),
                "page_hit": _mean([r["page_hit"] for r in rs]),
                "citation_support": _mean(cs),
                "unsupported_claims": _mean([r.get("judge_unsupported_claims") for r in rs]),
                "invalid_citations": _mean([r["invalid_citations"] for r in rs]),
                "latency_s": _mean([r["latency_s"] for r in rs]),
                "cost_usd": _mean([r["cost_usd"] for r in rs]),
                "errors": sum(1 for r in rs if r["error"])}
    systems = sorted({r["system"] for r in rows})
    cats = sorted({r["category"] for r in rows})
    return {"by_system": {s: agg([r for r in rows if r["system"] == s]) for s in systems},
            "by_category": {c: {s: agg([r for r in rows if r["system"] == s and r["category"] == c])
                                for s in systems} for c in cats},
            "total_cost_usd": sum(r["cost_usd"] for r in rows)}


def summary_markdown(summary, rows) -> str:
    lines = ["# HECwise evaluation results", "",
             "Real API runs. Judge = LLM (not human). Fill the manual review columns of the CSV to obtain "
             "human-validated results.", "",
             "| system | n | behaviour ok | correctness | completeness | key facts | source recall | page hit | "
             "citation support | unsupported claims | invalid citations | avg latency s | avg cost $ |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for s, a in summary["by_system"].items():
        lines.append(f"| {s} | {a['n']} | {_f(a['behavior_correct'])} | {_f(a['correctness'])} | "
                     f"{_f(a['completeness'])} | {_f(a['key_facts'])} | {_f(a['source_recall'])} | "
                     f"{_f(a['page_hit'])} | {_f(a['citation_support'])} | {_f(a['unsupported_claims'])} | "
                     f"{_f(a['invalid_citations'])} | {_f(a['latency_s'])} | {_f(a['cost_usd'], 4)} |")
    lines += ["", f"Total estimated cost of this run: ${summary['total_cost_usd']:.2f}", "", "## By category", ""]
    for c, per in summary["by_category"].items():
        cells = "; ".join(f"{s}: behaviour {_f(a['behavior_correct'])}, correct {_f(a['correctness'])}"
                          for s, a in per.items() if a["n"])
        lines.append(f"- **{c}** — {cells}")
    return "\n".join(lines) + "\n"


def _write_csv(rows, path: Path):
    cols = ["id", "category", "system", "expected_behavior", "scope_tag", "quality_status", "key_facts",
            "source_recall", "page_hit", "n_citations", "invalid_citations", "judge_behavior", "judge_behavior_correct",
            "judge_correctness", "judge_completeness", "judge_citation_support", "judge_unsupported_claims",
            "latency_s", "cost_usd", "answer", "human_correct_0_2", "human_citations_ok_y_n",
            "human_unsupported_claims", "human_notes"]
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
