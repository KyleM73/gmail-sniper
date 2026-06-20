"""Command-line interface for gmail_sniper.

Examples:
  python main.py auth
  python main.py senders "category:promotions" --limit 1000
  python main.py count "from:promo@example.com"
  python main.py trash "from:promo@example.com"        # dry-run
  python main.py trash "from:promo@example.com" --yes  # execute
  python main.py unsubscribe "from:newsletter@example.com" --execute
  python main.py filter --from "deals@store.example" --action trash
"""
from __future__ import annotations

import argparse
import sys

from . import auth, client


def _print_progress(done: int, total: int) -> None:
    print(f"\r  trashing… {done}/{total}", end="", file=sys.stderr, flush=True)


def cmd_auth(args) -> None:
    auth.get_service()
    print("✓ Authenticated. Token saved to token.json")


def cmd_count(args) -> None:
    svc = auth.get_service()
    print(client.count(svc, args.query))


def cmd_senders(args) -> None:
    svc = auth.get_service()
    ranked, scanned = client.sender_histogram(svc, args.query, limit=args.limit)
    print(f"Scanned {scanned} messages matching: {args.query}\n")
    print(f"{'count':>6} {'unread':>6}  unsub  sender")
    print("-" * 70)
    for s in ranked[: args.top]:
        flag = "  ✉  " if s.has_unsubscribe else "     "
        print(f"{s.total:>6} {s.unread:>6} {flag}  {s.address}")


def cmd_trash(args) -> None:
    svc = auth.get_service()
    ids = client.list_message_ids(svc, args.query)
    if not ids:
        print("Nothing matches that query.")
        return
    if not args.yes:
        print(f"DRY-RUN: {len(ids)} messages match: {args.query}")
        print("Re-run with --yes to move them to Trash (recoverable 30 days).")
        return
    done, errors = client.trash_ids(svc, ids, progress=_print_progress)
    print(f"\n✓ Trashed {done}/{len(ids)} messages.", file=sys.stderr)
    if errors:
        print(f"⚠ {len(errors)} errors (first: {errors[0][1]})", file=sys.stderr)


def cmd_unsubscribe(args) -> None:
    svc = auth.get_service()
    info = client.get_unsubscribe(svc, args.query)
    if not info:
        print("No List-Unsubscribe header found for that query.")
        return
    print(f"Sender:   {info['from']}")
    print(f"https:    {info['https']}")
    print(f"mailto:   {info['mailto']}")
    print(f"one-click:{info['one_click']}")
    if args.execute and info["one_click"] and info["https"]:
        try:
            status = client.one_click_unsubscribe(info["https"])
            print(f"✓ One-click unsubscribe POSTed → HTTP {status}")
        except Exception as e:  # noqa: BLE001
            print(f"⚠ One-click POST failed ({e}); open the link manually: {info['https']}")
    elif args.execute:
        print("No safe one-click endpoint; open the https/mailto link manually.")


def _action_labels(args) -> tuple[list[str], list[str]]:
    add: list[str] = []
    remove: list[str] = []
    if getattr(args, "label", None):
        add.append(args.label)
    if args.action == "trash":
        add.append("TRASH")
    elif args.action == "archive":
        remove.append("INBOX")
    if getattr(args, "mark_read", False):
        remove.append("UNREAD")
    return add, remove


def cmd_mklabel(args) -> None:
    svc = auth.get_service()
    lid = client.ensure_label(svc, args.name)
    print(f"✓ Label '{args.name}' → {lid}")


def cmd_apply(args) -> None:
    """Backfill: apply a label / archive / mark-read to existing matching mail."""
    svc = auth.get_service()
    add, remove = _action_labels(args)
    if not args.yes:
        n = client.count(svc, args.query)
        print(f"DRY-RUN: {n} messages match: {args.query}")
        print(f"Would add={add or '-'} remove={remove or '-'}. Re-run with --yes.")
        return
    done, matched, errors = client.modify_query(
        svc, args.query, add_labels=add or None, remove_labels=remove or None,
        progress=_print_progress,
    )
    print(f"\n✓ Updated {done}/{matched} messages.", file=sys.stderr)
    if errors:
        print(f"⚠ {len(errors)} errors (first: {errors[0][1]})", file=sys.stderr)


def cmd_filter(args) -> None:
    svc = auth.get_service()
    add, remove = _action_labels(args)
    result = client.create_filter(
        svc,
        from_addr=args.from_addr,
        query=args.query,
        negated_query=args.negated_query,
        add_labels=add or None,
        remove_labels=remove or None,
    )
    crit = args.from_addr or args.query
    print(f"✓ Filter {result.get('id')}: {crit} → add={add or '-'} remove={remove or '-'}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gmail_sniper")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("auth", help="run OAuth and cache a token").set_defaults(func=cmd_auth)

    c = sub.add_parser("count", help="exact count of messages matching a query")
    c.add_argument("query")
    c.set_defaults(func=cmd_count)

    s = sub.add_parser("senders", help="top senders for a query (count/unread/unsub)")
    s.add_argument("query")
    s.add_argument("--limit", type=int, default=None, help="cap messages scanned")
    s.add_argument("--top", type=int, default=40, help="rows to show")
    s.set_defaults(func=cmd_senders)

    t = sub.add_parser("trash", help="move matching messages to Trash (dry-run by default)")
    t.add_argument("query")
    t.add_argument("--yes", action="store_true", help="actually execute")
    t.set_defaults(func=cmd_trash)

    u = sub.add_parser("unsubscribe", help="show/execute List-Unsubscribe for a query")
    u.add_argument("query")
    u.add_argument("--execute", action="store_true", help="fire one-click unsubscribe")
    u.set_defaults(func=cmd_unsubscribe)

    f = sub.add_parser("filter", help="create a Gmail filter to auto-handle mail")
    f.add_argument("--from", dest="from_addr", help="sender criterion")
    f.add_argument("--query", help="Gmail query criterion (e.g. 'category:promotions')")
    f.add_argument("--negated-query", dest="negated_query", help="exclude matches of this query")
    f.add_argument("--label", help="label ID to apply (a folder)")
    f.add_argument("--action", choices=["trash", "archive", "none"], default="none")
    f.add_argument("--mark-read", action="store_true", help="also mark matching mail read")
    f.set_defaults(func=cmd_filter)

    ml = sub.add_parser("mklabel", help="create a label (folder) if missing; print its id")
    ml.add_argument("name")
    ml.set_defaults(func=cmd_mklabel)

    ap = sub.add_parser("apply", help="backfill: label/archive/mark-read existing matching mail")
    ap.add_argument("query")
    ap.add_argument("--label", help="label ID to apply")
    ap.add_argument("--action", choices=["trash", "archive", "none"], default="none")
    ap.add_argument("--mark-read", action="store_true")
    ap.add_argument("--yes", action="store_true", help="actually execute")
    ap.set_defaults(func=cmd_apply)

    return p


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
