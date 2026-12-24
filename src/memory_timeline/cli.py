"""Agent memory that knows when a fact stopped being true."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .evaluate import live, live_report, offline_report
from .render import context
from .server import build_server
from .store import InvalidMemory, Memory


def cmd_demo(args: argparse.Namespace) -> None:
    memory = Memory()
    city = memory.remember("ana", "city", "Paris", since="2024-03-01")
    memory.remember(
        "ana", "commute", "25 minutes", since="2024-03-02", source="inferred", depends_on=[city]
    )
    memory.remember("ana", "city", "Berlin", since="2026-05-10")
    memory.remember("ana", "allergy", "peanuts", since="2020-01-01", many=True)
    memory.remember("ana", "city", "Madrid", since="2026-06-01", source="tool")
    print(context(memory, "ana", at="2026-12-01"))
    print("\nOn 2025-01-01:", memory.recall("ana", "city", at="2025-01-01")[0].value)
    print("History of city:")
    for start, end, value in memory.history("ana", "city"):
        print(f"  {start[:10]} to {end[:10] if end else 'now'}: {value}")


def cmd_show(args: argparse.Namespace) -> None:
    print(context(Memory(args.db), args.subject, at=args.at))


def cmd_forget(args: argparse.Namespace) -> None:
    print(f"Erased {Memory(args.db).forget(args.subject)} claim(s).")


def cmd_serve(args: argparse.Namespace) -> None:
    build_server(Memory(args.db)).run()


def cmd_eval(args: argparse.Namespace) -> None:
    if args.live:
        live(args.live, args.log)
    text = live_report(args.log) if args.live or args.from_log else offline_report()
    print(text)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="memory-timeline", description=__doc__)
    commands = parser.add_subparsers(required=True)

    commands.add_parser("demo", help="show the idea in ten lines").set_defaults(handler=cmd_demo)
    for name, handler, text in (
        ("serve", cmd_serve, "run the MCP server over stdio"),
        ("show", cmd_show, "print what is known about a subject"),
        ("forget", cmd_forget, "erase a subject and everything derived from it"),
    ):
        sub = commands.add_parser(name, help=text)
        sub.add_argument("--db", type=Path, default=Path("memory.db"))
        sub.set_defaults(handler=handler)
        if name != "serve":
            sub.add_argument("subject")
        if name == "show":
            sub.add_argument("--at", help="ISO date, default now")

    sub = commands.add_parser("eval", help="run the benchmarks")
    sub.add_argument("--live", nargs="+", metavar="MODEL", help="ask these Ollama models")
    sub.add_argument("--from-log", action="store_true", help="only rebuild the live table")
    sub.add_argument("--log", type=Path, default=Path("results/live.jsonl"))
    sub.add_argument("--out", type=Path)
    sub.set_defaults(handler=cmd_eval)

    args = parser.parse_args(argv)
    try:
        args.handler(args)
    except InvalidMemory as exc:
        print(f"memory-timeline: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
