"""Entry point: python -m hecwise [chat|ingest|kb|stats|eval|web|users]"""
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
    pw = sub.add_parser("web", help="start the web application (local)")
    pw.add_argument("--host", default="127.0.0.1", help="bind address (default: localhost only)")
    pw.add_argument("--port", type=int, default=8000)
    pw.add_argument("--public-url", help="public address of the site, e.g. https://hecwise.example.org, used in "
                                         "link previews, canonical URL and sitemap (default: HECWISE_PUBLIC_URL)")
    pu = sub.add_parser("users", help="web accounts: init demo accounts, list, create, reset passwords")
    pu.add_argument("action", choices=["init", "list", "create", "reset-password"])
    pu.add_argument("username", nargs="?")
    pu.add_argument("--role", choices=["student", "admin"], default="student")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    from hecwise.cli.app import _setup_console, console, run_chat, show_docs, show_stats

    _setup_console()
    if args.cmd == "web":
        return run_web(args.host, args.port, args.public_url)
    if args.cmd == "users":
        return manage_users(args, console)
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


def run_web(host: str, port: int, public_url: str | None = None):
    import uvicorn

    from hecwise.config import load_env, load_settings
    from hecwise.web.appdb import AppDB
    from hecwise.web.bootstrap import bootstrap_accounts
    from hecwise.web.server import create_app, resolve_public_url

    load_env()
    try:
        public_url = resolve_public_url(public_url)
    except ValueError as exc:
        print(f"ERROR: {exc}")
        return 2
    # first start: create the initial accounts from HECWISE_INIT_*_PASSWORD (no manual `users init`)
    for note in bootstrap_accounts(AppDB(load_settings().data_dir / "app.sqlite")):
        print(f"Accounts: {note}")
    if host not in ("127.0.0.1", "localhost", "::1"):
        print(f"WARNING: binding to {host} exposes HECwise on your network. Use only in a controlled setting.")
        if not public_url:
            print("NOTE: no public URL set (HECWISE_PUBLIC_URL or --public-url): link previews and the sitemap "
                  "will have no absolute URLs.")
    print(f"HECwise web application: http://{'127.0.0.1' if host in ('0.0.0.0', '::') else host}:{port}")
    if public_url:
        print(f"Public URL: {public_url}")
    uvicorn.run(create_app(public_url=public_url), host=host, port=port, log_level="warning", access_log=False)


def manage_users(args, console):
    """Accounts are created locally from the command line: no default passwords exist in the code.
    Passwords come from environment variables (e.g. in .env) or are generated and shown once."""
    import os

    from hecwise.config import load_settings
    from hecwise.web.appdb import AppDB
    from hecwise.web.passwords import generate_password, password_problem

    db = AppDB(load_settings().data_dir / "app.sqlite")
    if args.action == "list":
        for u in db.list_users():
            console.print(f"{u['username']:20} {u['role']:8} {'active' if u['active'] else 'disabled':9} "
                          f"conversations={u['n_conversations']}")
        return
    if args.action == "init":
        from hecwise.web.bootstrap import INITIAL_ACCOUNTS

        for username, role, display, env in INITIAL_ACCOUNTS:
            if db.get_user_by_username(username):
                console.print(f"[dim]{username}: already exists (unchanged)[/]")
                continue
            pwd = os.environ.get(env) or generate_password()
            problem = password_problem(pwd, username)
            if problem:
                console.print(f"[red]{env}: {problem}[/]")
                return 1
            db.create_user(username, pwd, role, display)
            db.audit(None, "user_created", username, {"role": role, "via": "cli init"})
            if os.environ.get(env):
                console.print(f"[green]created[/] {username} ({role})  password: [dim](taken from {env}, not displayed)[/]")
            else:
                console.print(f"[green]created[/] {username} ({role})  password: [bold]{pwd}[/]  [dim](generated — shown once, store it safely)[/]")
        return
    if not args.username:
        console.print("[red]username required[/]")
        return 1
    if args.action == "create":
        if db.get_user_by_username(args.username):
            console.print("[red]username already exists[/]")
            return 1
        pwd = generate_password()
        db.create_user(args.username, pwd, args.role, args.username)
        db.audit(None, "user_created", args.username, {"role": args.role, "via": "cli"})
        console.print(f"[green]created[/] {args.username} ({args.role})  password: [bold]{pwd}[/]  (shown once)")
    elif args.action == "reset-password":
        u = db.get_user_by_username(args.username)
        if not u:
            console.print("[red]unknown user[/]")
            return 1
        pwd = generate_password()
        db.set_password(u["id"], pwd)
        db.audit(None, "password_reset", args.username, {"via": "cli"})
        console.print(f"new password for {args.username}: [bold]{pwd}[/]  (shown once)")


if __name__ == "__main__":
    sys.exit(main())
