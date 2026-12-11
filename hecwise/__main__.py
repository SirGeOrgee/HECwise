"""Entry point: python -m hecwise [chat|ingest|kb|stats|eval]"""
from __future__ import annotations

import argparse
import logging
import sys


def main(argv=None):
    p = argparse.ArgumentParser(prog="hecwise", description="HECwise — Learn. Analyze. Apply.")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("chat", help="interactive assistant (default)")
    pi = sub.add_parser("ingest", help="index eligible documents (incremental)")
    pi.add_argument("--force", action="store_true", help="re-parse and re-embed everything")
    pi.add_argument("--no-vision", action="store_true", help="skip model descriptions of image-only pages")
    pk = sub.add_parser("kb", help="knowledge-base inspection")
    pk.add_argument("action", choices=["status", "scan", "policy"])
    sub.add_parser("stats", help="RAGOps metrics")
    pe = sub.add_parser("eval", help="run the evaluation (costs API credits)")
    pe.add_argument("--systems", default="A,B,C", help="comma list of A (no RAG), B (basic RAG), C (HECwise)")
    pe.add_argument("--ids", default="", help="comma list of item ids (default: all)")
    pe.add_argument("--limit", type=int, default=0)
    pe.add_argument("--no-judge", action="store_true", help="skip the LLM judge")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    from hecwise.cli.app import _setup_console, console, run_chat, show_docs, show_stats

    _setup_console()
    if args.cmd in (None, "chat"):
        run_chat()
        return
    from hecwise.engine import HECwise

    engine = HECwise()
    if args.cmd == "ingest":
        rep = engine.ingest(use_vision=not args.no_vision, force=args.force,
                            progress=lambda m: console.print(f"[dim]{m}[/]"))
        console.print(f"[green]indexed:[/] {rep.indexed or '-'}")
        console.print(f"unchanged: {len(rep.unchanged)} · metadata updated: {rep.metadata_updated or '-'} · purged: {rep.purged or '-'} · duplicates: "
                      f"{rep.duplicates or '-'}")
        for doc_id, reason in rep.skipped:
            console.print(f"[dim]not ingested: {doc_id} — {reason}[/]")
        for doc_id, err in rep.errors:
            console.print(f"[red]error: {doc_id} — {err}[/]")
        if rep.vision_pages:
            console.print(f"visual pages described by the utility model: {', '.join(rep.vision_pages)}")
        if rep.unregistered:
            console.print("[yellow]Unregistered files (NOT indexed until added to config/documents.yaml):[/]")
            for f in rep.unregistered:
                console.print(f"  {f}")
        console.print(engine.runtime.store.stats())
    elif args.cmd == "kb":
        if args.action == "status":
            show_docs(engine)
            console.print(engine.runtime.store.stats())
        elif args.action == "scan":
            files = engine.runtime.manifest.scan_unregistered()
            console.print("\n".join(map(str, files)) or "No unregistered files in knowledge_base/.")
        elif args.action == "policy":
            from hecwise.security.policy import evaluate

            for d in engine.runtime.manifest.documents.values():
                dec = evaluate(d)
                console.print(f"{'[green]ELIGIBLE[/]' if dec.eligible else '[red]EXCLUDED[/]'} {d.id:28} "
                              f"access={d.access:10} external_ai={d.external_ai_processing:22} {dec.reason}")
    elif args.cmd == "stats":
        show_stats(engine)
    elif args.cmd == "eval":
        from hecwise.eval.runner import run_eval

        run_eval(engine, systems=[s.strip().upper() for s in args.systems.split(",") if s.strip()],
                 ids=[i for i in args.ids.split(",") if i], limit=args.limit, judge=not args.no_judge)


if __name__ == "__main__":
    sys.exit(main())
