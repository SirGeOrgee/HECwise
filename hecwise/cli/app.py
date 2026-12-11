"""HECwise command-line interface (presentation only; all logic is in hecwise.engine)."""
from __future__ import annotations

import json
import re
import sys
import time
from datetime import datetime

from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

from hecwise import __version__
from hecwise.agents.evidence import CITE_RX

console = Console()

STATUS_STYLE = {
    "verified": ("✔", "green"), "verified_after_correction": ("✔", "green"),
    "corrected_not_rechecked": ("◐", "yellow"), "partially_verified": ("!", "yellow"),
    "not_verified": ("?", "yellow"), "deterministic_only": ("·", "cyan"),
    "general_knowledge": ("○", "magenta"), "no_claims": ("·", "dim"), "error": ("✖", "red"),
}

HELP = """
**Just type your question** (French or English). HECwise keeps the conversation context.

| Command | What it does |
|---|---|
| `/new` | start a new conversation |
| `/web on` · `/web off` | enable / disable external web research (off by default) |
| `/docs [collection]` | list the documents in the knowledge base |
| `/skills` | list the available skills (methodologies) |
| `/sources` | show the full evidence behind the last answer |
| `/verify` | independent verification of the last answer |
| `/assume key=value` · `/assume list` · `/assume clear` | set the assumptions HECwise must use |
| `/feedback good [note]` · `/feedback bad [note]` | record your judgment of the last answer |
| `/export [name]` | save the last answer with its sources to outputs/ |
| `/history` · `/resume <id>` | list / reopen saved conversations |
| `/stats` | RAGOps metrics (real executions only) |
| `/config` | current models and parameters (no secrets) |
| `/help` · `/quit` | help · exit |

Collections: course_materials, academic_readings, methodologies, practical_examples, case_materials.
"""


def _setup_console():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def _reader():
    if sys.stdin.isatty():
        try:
            from prompt_toolkit import PromptSession
            from prompt_toolkit.history import InMemoryHistory

            session = PromptSession(history=InMemoryHistory())
            return lambda prompt: session.prompt(prompt)
        except Exception:
            pass
    return lambda prompt: input(prompt)


def render_answer(result):
    text = result.answer
    # make citations readable: [E3] stays, but is visually distinct
    text = CITE_RX.sub(lambda m: f"**[{m.group(1)}]**", text)
    console.print()
    console.print(Markdown(text))
    if result.sources:
        t = Table(show_header=False, box=None, padding=(0, 1))
        for ev in result.sources:
            kind = {"kb": "course", "web": "web", "calc": "calc"}[ev.kind]
            t.add_row(f"[bold]{ev.id}[/]", f"[dim]{kind}[/]", ev.label() if ev.kind != "calc" else ev.text)
        console.print(Panel(t, title="Sources", title_align="left", border_style="dim"))
    icon, style = STATUS_STYLE.get(result.quality_status, ("·", "dim"))
    v = result.verification or {}
    vtxt = ""
    if v.get("rounds"):
        vtxt = f" · claims checked {v.get('checked', 0)}, flagged {v.get('flagged_initial', 0)}, " \
               f"corrected {v.get('corrected', 0)}, unresolved {v.get('unresolved', 0)}"
    console.print(f"[{style}]{icon} {result.status_text}[/]{vtxt}")
    agents = "+".join(result.agents) or "-"
    skills = ", ".join(result.skills) or "-"
    tools = ", ".join(f"{k}×{v}" for k, v in result.tools.items()) or "-"
    console.print(f"[dim]scope: {result.scope} · agents: {agents} · skills: {skills} · tools: {tools} · "
                  f"{result.latency_s:.1f}s · ~${result.cost_usd:.4f}[/]")
    for w in result.warnings:
        console.print(f"[yellow]⚠ {w}[/]")
    for a in result.artifacts:
        console.print(f"[green]artifact saved: {a}[/]")


def show_docs(engine, collection=None):
    docs = engine.documents(collection)
    t = Table(title=f"Knowledge base ({len(docs)} documents)", show_lines=False)
    for col in ("doc_id", "collection", "title", "authors / year", "pages"):
        t.add_column(col, overflow="fold")
    for d in docs:
        m = d["metadata"]
        authors = ", ".join((m.get("authors") or [])[:2]) + (" et al." if len(m.get("authors") or []) > 2 else "")
        t.add_row(d["doc_id"], d["collection"], d["title"], f"{authors} ({m.get('year')})", str(d["page_count"]))
    console.print(t)
    missing = engine.not_indexed()
    if missing:
        console.print("[dim]Not indexed (policy): " + "; ".join(f"{i} — {r}" for i, _, r in missing) + "[/]")


def show_skills(engine):
    t = Table(title="Skills (reusable course methodologies)")
    t.add_column("name")
    t.add_column("used by")
    t.add_column("description", overflow="fold")
    for s in engine.skills.skills.values():
        t.add_row(s.name, ", ".join(s.agents), s.description)
    console.print(t)


def show_stats(engine):
    s = engine.runtime.metrics.summary()
    console.print(Panel.fit(
        f"turns: {s['turns']} · conversations: {s['conversations']} · avg latency: "
        f"{(s['avg_latency_s'] or 0):.1f}s · p95: {(s['p95_latency_s'] or 0):.1f}s · est. cost: ${s['est_cost_usd']:.4f}\n"
        f"tokens in/out: {s['input_tokens']:,} / {s['output_tokens']:,} · errors: {s['errors']} · "
        f"degraded turns: {s['degraded_turns']}\n"
        f"claims checked: {s['claims_checked']} · supported: {s['claims_supported']} · corrected: "
        f"{s['claims_corrected']} · unresolved (caveated): {s['claims_unresolved']}",
        title="RAGOps — real executions recorded on this machine"))
    t = Table(title="Model usage (incl. ingestion and embeddings)")
    for c in ("model", "agent", "calls", "input tok", "output tok", "cache read", "est. $", "avg s", "web searches"):
        t.add_column(c)
    for m in s["models"]:
        t.add_row(m["model"], m["agent"], str(m["calls"]), f"{m['input_tokens'] or 0:,}", f"{m['output_tokens'] or 0:,}",
                  f"{m['cache_read'] or 0:,}", f"{m['cost_usd'] or 0:.4f}", f"{m['avg_latency_s'] or 0:.1f}",
                  str(m["web_searches"] or 0))
    console.print(t)

    def kv(title, d):
        if d:
            console.print(f"[bold]{title}:[/] " + ", ".join(f"{k} {v}" for k, v in d.items()))
    kv("Scope decisions", s["scopes"])
    kv("Quality status", s["quality"])
    kv("Agents", s["agents"])
    kv("Skills", s["skills"])
    kv("Tool calls", s["tools"])
    kv("Most cited documents", s["documents"])
    kv("Events (refusals, denials, interventions, fallbacks...)", s["events"])


def export_last(engine, conv, result, name=None):
    if not result:
        console.print("[yellow]Nothing to export yet.[/]")
        return
    out_dir = engine.runtime.settings.output_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name or f"hecwise_{datetime.now():%Y%m%d_%H%M%S}")
    path = out_dir / (name if name.endswith(".md") else name + ".md")
    lines = [f"# HECwise answer", "", f"*Question:* {conv.turns[-1].user if conv.turns else ''}", "",
             result.answer, "", "## Sources", ""]
    for ev in result.sources:
        lines.append(f"- **{ev.id}** — {ev.label() if ev.kind != 'calc' else ev.text}")
    lines += ["", f"*Quality status:* {result.status_text}",
              "", "*Generated by HECwise (AI assistant). The student remains responsible for checking sources.*"]
    path.write_text("\n".join(lines), encoding="utf-8")
    console.print(f"[green]Saved {path}[/]")


def show_sources(conv, result):
    if not result or not result.sources:
        console.print("[dim]The last answer cited no sources.[/]")
        return
    for ev in result.sources:
        body = ev.text if len(ev.text) < 2500 else ev.text[:2500] + " […]"
        console.print(Panel(body, title=f"{ev.id} — {ev.label() if ev.kind != 'calc' else 'calculation'}",
                            title_align="left", border_style="cyan"))


def show_verification(res):
    if res is None:
        console.print("[yellow]Nothing to verify yet.[/]")
        return
    report = res["report"]
    if report is None:
        console.print("[yellow]Independent verification is unavailable right now (API error).[/]")
        return
    t = Table(title="Independent verification of the last answer")
    for c in ("verdict", "claim", "cited", "issue"):
        t.add_column(c, overflow="fold")
    colors = {"supported": "green", "partially_supported": "yellow", "unsupported": "red", "contradicted": "red",
              "not_checkable": "dim"}
    for c in report.get("claims", []):
        t.add_row(f"[{colors.get(c['verdict'], 'white')}]{c['verdict']}[/]", c["claim"],
                  ", ".join(c.get("citations", [])), c.get("issue", ""))
    console.print(t)
    for u in report.get("uncited_material_claims", []):
        console.print(f"[yellow]uncited material claim:[/] {u}")
    for o in report.get("omissions", []):
        console.print(f"[yellow]possible omission:[/] {o}")
    det = res["deterministic"]
    if det.blocking:
        console.print("[red]Deterministic checks:[/] " + "; ".join(det.blocking))
    console.print(f"[dim]{report.get('overall', '')}[/]")
    console.print("[dim]Ask HECwise to correct the answer if needed (e.g. 'please correct it').[/]")


def run_chat(engine=None):
    _setup_console()
    from hecwise.engine import HECwise

    engine = engine or HECwise()
    conv = engine.new_conversation()
    stats = engine.runtime.store.stats()
    console.print(Panel.fit(
        f"[bold]HECwise[/] {__version__} — Learn. Analyze. Apply.\n"
        f"AI assistant for “AI in Accounting, Control and Finance” · HEC Lausanne\n"
        f"Knowledge base: {stats['documents']} documents, {stats['chunks']} passages · web access: "
        f"{'on' if conv.web_enabled else 'off'} · /help for commands", border_style="blue"))
    if stats["documents"] == 0:
        console.print("[yellow]The knowledge base is empty. Run: python -m hecwise ingest[/]")
    read = _reader()
    last = None
    while True:
        try:
            line = read("\nyou › ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]bye[/]")
            break
        if not line:
            continue
        if line.startswith("/"):
            cmd, _, arg = line[1:].partition(" ")
            cmd, arg = cmd.lower(), arg.strip()
            if cmd in ("quit", "exit", "q"):
                break
            elif cmd == "help":
                console.print(Markdown(HELP))
            elif cmd == "new":
                conv = engine.new_conversation()
                last = None
                console.print("[green]New conversation started.[/]")
            elif cmd == "web":
                if arg.lower() in ("on", "off"):
                    engine.set_web(conv, arg.lower() == "on")
                console.print(f"Web access: [bold]{'on' if conv.web_enabled else 'off'}[/]"
                              + (" — external sources will be labelled W#." if conv.web_enabled else ""))
            elif cmd == "docs":
                show_docs(engine, arg or None)
            elif cmd == "skills":
                show_skills(engine)
            elif cmd == "sources":
                show_sources(conv, last)
            elif cmd == "verify":
                with console.status("[cyan]independent verification…[/]"):
                    res = engine.verify_last(conv)
                show_verification(res)
            elif cmd == "assume":
                if arg in ("", "list"):
                    console.print(conv.assumptions or "[dim]no assumptions set[/]")
                elif arg == "clear":
                    engine.clear_assumptions(conv)
                    console.print("[green]Assumptions cleared.[/]")
                elif "=" in arg:
                    k, v = (x.strip() for x in arg.split("=", 1))
                    engine.set_assumption(conv, k, v)
                    console.print(f"[green]Assumption set:[/] {k} = {v} (used from the next answer)")
                else:
                    console.print("Usage: /assume key=value | /assume list | /assume clear")
            elif cmd == "feedback":
                rating, _, note = arg.partition(" ")
                if rating in ("good", "bad"):
                    engine.feedback(conv, rating, note)
                    console.print("[green]Thanks — feedback recorded.[/]")
                else:
                    console.print("Usage: /feedback good|bad [note]")
            elif cmd == "export":
                export_last(engine, conv, last, arg or None)
            elif cmd == "history":
                for cid, title, n in engine.list_conversations():
                    console.print(f"{cid}  [dim]{n} turns[/]  {title}")
            elif cmd == "resume":
                try:
                    conv = engine.load_conversation(arg)
                    last = None
                    console.print(f"[green]Resumed {conv.id} ({len(conv.turns)} turns).[/]")
                except Exception:
                    console.print("[red]Conversation not found.[/] Use /history.")
            elif cmd == "stats":
                show_stats(engine)
            elif cmd == "config":
                console.print_json(json.dumps(engine.runtime.settings.public_view(), default=str))
            else:
                console.print("[yellow]Unknown command.[/] /help")
            continue

        t0 = time.time()
        with console.status("[cyan]thinking…[/]") as st:
            def status(msg):
                st.update(f"[cyan]{msg}…[/] [dim]({time.time() - t0:.0f}s)[/]")
            try:
                result = engine.chat(conv, line, status=status)
            except KeyboardInterrupt:
                console.print("[yellow]Interrupted.[/]")
                continue
            except Exception as exc:  # last-resort guard: the CLI must not crash
                engine.runtime.metrics.record_error("cli", f"{type(exc).__name__}: {exc}")
                console.print(f"[red]Unexpected error: {type(exc).__name__}. The conversation is preserved; "
                              f"please retry.[/]")
                continue
        last = result
        render_answer(result)
