"""Command-line boundary for offline release reviews."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ..ledger.store import LedgerError
from .desk import render_desk
from .policy import fingerprint
from .store import audit, check, compare, demo, load_inputs, trial, verify


def register(sub: argparse._SubParsersAction) -> None:
    group = sub.add_parser("review", help="check a proposed action against independent local evidence")
    group.set_defaults(func=_run)
    commands = group.add_subparsers(dest="command", required=True)
    desk = commands.add_parser("desk", help="write an offline, browser-only preview for local CSV files")
    desk.add_argument("--out", type=Path, required=True, help="new .html file")
    sample = commands.add_parser("trial", help="try a synthetic support agent audit with two CSV examples")
    sample.add_argument("--out", type=Path, required=True, help="new directory")
    audit_cmd = commands.add_parser(
        "audit", help="score agent actions and citations against a private case key"
    )
    audit_cmd.add_argument("--subject", required=True, help="non-sensitive model or build ID")
    audit_cmd.add_argument("--reference", type=Path, required=True, help="trusted operator CSV")
    audit_cmd.add_argument("--answers", type=Path, required=True, help="agent output CSV")
    audit_cmd.add_argument("--expect-reference", help="require this trusted sha256:... reference digest")
    audit_cmd.add_argument("--out", type=Path, required=True, help="new directory with private/ and review/")
    example = commands.add_parser("demo", help="replay two recorded synthetic builds offline")
    example.add_argument("--out", type=Path, required=True, help="new directory")
    example.add_argument("--captures", type=Path, help="check matching raw control directories as well")
    for name, help_text in (
        ("fingerprint", "pin the trusted subject, policy and measurements before review"),
        ("check", "check proposal and source files, preserving holds as well as passes"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--subject", required=True, help="build ID supplied by the operator")
        command.add_argument("--policy", required=True, type=Path, help="operator-controlled policy JSON")
        command.add_argument(
            "--evidence",
            action="append",
            type=Path,
            default=[],
            metavar="DIR",
            help="repeat for each producer directory with input, details and receipt",
        )
        if name == "check":
            command.add_argument("--proposal", type=Path, required=True, help="untrusted proposal JSON")
            command.add_argument("--expect", help="reject a mismatch against a trusted input fingerprint")
            command.add_argument("--out", type=Path, required=True, help="new private directory")
    replay = commands.add_parser("verify", help="verify integrity and replay policy, including held reviews")
    replay.add_argument("directory", type=Path)
    replay.add_argument("--pin", help="trusted ledger head saved independently at review time")
    replay.add_argument(
        "--evidence", action="append", type=Path, metavar="DIR", help="also recheck all original files"
    )
    pair = commands.add_parser("compare", help="check two ledgers and compare builds under one policy")
    pair.add_argument("before", type=Path)
    pair.add_argument("after", type=Path)
    pair.add_argument("--out", type=Path, required=True, help="new .html file")


def _summary(result: tuple[dict, str]) -> dict:
    decision, pin = result
    return {
        "subject": decision["subject"],
        "status": decision["status"],
        "basis": decision["basis"],
        "failed_checks": sum(bool(r["problems"]) for r in decision["checks"]),
        "scope_issues": decision["issues"],
        "inputs_sha256": decision["inputs_sha256"],
        "ledger_head": pin,
    }


def _run(args: argparse.Namespace) -> int:
    try:
        if args.command == "desk":
            page = render_desk()
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with args.out.open("xb") as handle:
                handle.write(page)
            print(args.out)
            return 0
        if args.command in ("demo", "trial"):
            results = trial(args.out) if args.command == "trial" else demo(args.out, captures=args.captures)
            controls = [_summary(result) for result in results]
            print(json.dumps({"reviews": controls, "report": str(args.out / "index.html")}, indent=2))
            return 0 if [item["status"] for item in controls] == ["HOLD", "READY_FOR_REVIEW"] else 2
        if args.command == "audit":
            result = audit(
                subject=args.subject,
                reference=args.reference,
                answers=args.answers,
                out=args.out,
                expected=args.expect_reference,
            )
            totals = {row["metric"]: row["measured"] for row in result[0]["checks"]}
            print(
                json.dumps(
                    {
                        **_summary(result),
                        "cases": totals["cases"],
                        "correct": totals["correct"],
                        "reference_sha256": result[0]["reference_sha256"],
                        "report": str(args.out / "review/index.html"),
                        "exceptions": str(args.out / "private/exceptions.csv"),
                    },
                    indent=2,
                )
            )
            return 0 if result[0]["status"] == "READY_FOR_REVIEW" else 1
        if args.command == "verify":
            result = verify(args.directory, pin=args.pin, evidence=args.evidence)
            print(
                json.dumps(
                    {
                        "integrity": "verified",
                        "pinned": args.pin is not None,
                        "files_rechecked": args.evidence is not None,
                        **_summary(result),
                    },
                    indent=2,
                )
            )
            return 0
        if args.command == "compare":
            compare(args.before, args.after, args.out)
            print(args.out)
            return 0
        if args.command == "fingerprint":
            print(fingerprint(**load_inputs(args.subject, args.policy, args.evidence)))
            return 0
        result = check(
            subject=args.subject,
            policy=args.policy,
            proposal=args.proposal,
            evidence=args.evidence,
            expected=args.expect,
            out=args.out,
        )
        print(json.dumps({**_summary(result), "report": str(args.out / "index.html")}, indent=2))
        return 0 if result[0]["status"] == "READY_FOR_REVIEW" else 1
    except (ValueError, OSError, LedgerError, RecursionError) as exc:
        print(f"review refused: {exc}", file=sys.stderr)
        return 2
