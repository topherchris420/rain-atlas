"""Local operator commands. No credential storage or external actions."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from .calls import FORMATS, tool_definition
from .catalog import export_projection, render_catalog
from .coverage import export as export_coverage
from .files import create, finish, verify
from .register import admit, initialize, receipt


def register(sub: argparse._SubParsersAction) -> None:
    group = sub.add_parser("guard", help="screen support updates and collect reviewer choices offline")
    group.set_defaults(func=_run)
    commands = group.add_subparsers(dest="command", required=True)
    tool = commands.add_parser("tool", help="print a proposal-only function definition as JSON")
    tool.add_argument("--format", choices=FORMATS, required=True)
    browser = commands.add_parser("catalog", help="build a local coverage preview for two CSV exports")
    browser.add_argument("--out", type=Path, required=True, help="new self-contained HTML file")
    report = commands.add_parser("project", help="check daily coverage through the next seven days")
    report.add_argument("--tickets", type=Path, required=True, help="CSV with case_id,topic,state")
    report.add_argument("--bulletins", type=Path, required=True, help="CSV of bulletin metadata")
    report.add_argument("--as-of", required=True, help="first date as YYYY-MM-DD")
    report.add_argument("--out", type=Path, required=True, help="new private output directory")
    lookup = commands.add_parser(
        "coverage", help="find missing and ambiguous bulletin coverage without an agent"
    )
    source = lookup.add_mutually_exclusive_group(required=True)
    source.add_argument("--context", type=Path, help="today's trusted catalog and tickets")
    source.add_argument("--demo", action="store_true", help="use the eight fictional tickets")
    lookup.add_argument("--out", type=Path, required=True, help="new private output directory")
    init = commands.add_parser("init-register", help="create a private register for reviewer-signed choices")
    init.add_argument("--out", type=Path, required=True, help="new register directory")
    init.add_argument("--signers", type=Path, required=True, help="operator's OpenSSH public key list")
    scope = init.add_mutually_exclusive_group(required=True)
    scope.add_argument("--workspace", help="bind the register to one workspace")
    scope.add_argument("--demo", action="store_true", help="accept fictional queues only")
    for name, helper in (
        ("demo", "create a fictional queue with three eligible and five blocked updates"),
        ("screen", "check a batch of proposed updates against today's trusted snapshot"),
        ("finalize", "recheck current facts and export only accepted, eligible drafts"),
        ("verify", "replay an archived queue and optionally its reviewed drafts"),
        ("admit", "verify signed choices and record the batch and unique draft IDs once"),
        ("receipt", "replay a signed decision and optionally export its historical drafts"),
    ):
        cmd = commands.add_parser(name, help=helper)
        if name == "demo":
            cmd.add_argument("--format", choices=FORMATS, help="use sample tool calls instead of requests")
        if name in ("finalize", "verify", "admit", "receipt"):
            cmd.add_argument("queue", type=Path)
            cmd.add_argument("--pin", required=True, help="batch_pin saved independently")
        if name in ("finalize", "screen", "admit"):
            cmd.add_argument(
                "--context", type=Path, required=True, help="current operator-controlled snapshot"
            )
        if name == "screen":
            inputs = cmd.add_mutually_exclusive_group(required=True)
            inputs.add_argument("--requests", type=Path, help="agent requests JSON")
            inputs.add_argument("--calls", type=Path, help="host-bound, completed tool calls JSON")
        if name in ("finalize", "admit"):
            cmd.add_argument("--choices", type=Path, required=True, help="trusted operator choices JSON")
        if name in ("admit", "receipt"):
            cmd.add_argument("--register", type=Path, required=True, help="existing private register")
        if name == "admit":
            cmd.add_argument("--signature", type=Path, required=True, help="OpenSSH signature over choices")
            cmd.add_argument("--reviewer", required=True, help="principal in the register's allowed_signers")
        elif name == "receipt":
            cmd.add_argument("--receipt-pin", help="receipt pin saved independently at admission")
            cmd.add_argument("--out", type=Path, help="export with --receipt-pin to a new directory")
        elif name == "verify":
            cmd.add_argument("--result", type=Path, help="finalized drafts directory")
            cmd.add_argument("--result-pin", help="result_pin saved independently")
        else:
            cmd.add_argument("--out", type=Path, required=True, help="new private directory")


def _run(args: argparse.Namespace) -> int:
    try:
        if args.command == "tool":
            print(json.dumps(tool_definition(args.format), indent=2))
            return 0
        if args.command in ("screen", "demo"):
            info = (
                create(args.out, demo=True, style=args.format)
                if args.command == "demo"
                else create(args.out, context=args.context, requests=args.requests, calls=args.calls)
            )
            info["queue"] = str(args.out / "queue.html")
        elif args.command == "catalog":
            page = render_catalog()
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with args.out.open("xb") as handle:
                handle.write(page)
            info = {"catalog": str(args.out)}
        elif args.command == "project":
            info = export_projection(args.out, args.tickets, args.bulletins, args.as_of)
        elif args.command == "coverage":
            info = export_coverage(args.out, context=args.context, demo=args.demo)
        elif args.command == "init-register":
            info = initialize(args.out, args.signers, args.workspace)
        elif args.command == "admit":
            info = admit(
                args.queue,
                store=args.register,
                pin=args.pin,
                reviewer=args.reviewer,
                choices=args.choices,
                signature=args.signature,
                context=args.context,
            )
        elif args.command == "receipt":
            info = receipt(
                args.queue, store=args.register, pin=args.pin, receipt_pin=args.receipt_pin, out=args.out
            )
        elif args.command == "finalize":
            info = finish(args.queue, pin=args.pin, context=args.context, choices=args.choices, out=args.out)
            info["drafts"] = str(args.out / "drafts.json")
        else:
            info = verify(args.queue, pin=args.pin, result=args.result, result_pin=args.result_pin)
        print(json.dumps(info, indent=2))
        return 1 if args.command == "screen" and info["blocked"] else 0
    except (ValueError, OSError, RecursionError, sqlite3.Error) as exc:
        print(f"guard refused: {exc}", file=sys.stderr)
        return 2
