"""Command-line boundary for offline release reviews."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ..ledger.store import LedgerError
from .desk import render_desk
from .paired import audit_pair, example_pair, verify_pair
from .policy import fingerprint
from .store import audit, check, compare, demo, load_inputs, trial, verify


def register(sub: argparse._SubParsersAction) -> None:
    group = sub.add_parser("review", help="check a proposed action against independent local evidence")
    group.set_defaults(func=_run)
    commands = group.add_subparsers(dest="command", required=True)
    desk = commands.add_parser("desk", help="write an offline, browser-only preview for local CSV files")
    desk.add_argument("--out", type=Path, required=True, help="new .html file")
    proof_room = commands.add_parser(
        "proof-room", help="recheck a bounded educational export offline; never authorizes an action"
    )
    proof_room.add_argument("evidence", type=Path, help="untrusted Proof Room 0.1.0 JSON export")
    proof_room.add_argument("--out", type=Path, required=True, help="new private .html file")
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
    both = commands.add_parser("pair", help="record new and fixed errors across two agent exports")
    both.add_argument("--reference", type=Path, help="trusted operator CSV")
    both.add_argument("--before", type=Path, help="previous agent CSV")
    both.add_argument("--after", type=Path, help="candidate agent CSV")
    both.add_argument("--previous-id", help="opaque ID for the previous build")
    both.add_argument("--candidate-id", help="opaque ID for the candidate build")
    both.add_argument("--expect-reference", help="require this trusted reference digest")
    both.add_argument(
        "--demo", action="store_true", help="scripted equal scores with two new errors (exit 1)"
    )
    both.add_argument("--out", type=Path, required=True, help="new directory with private/ and review/")
    paired_replay = commands.add_parser("verify-pair", help="recheck a paired audit including all case rows")
    paired_replay.add_argument("directory", type=Path)
    paired_replay.add_argument("--pin", required=True, help="pair_pin saved separately at comparison time")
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
    linkage = commands.add_parser(
        "experimental-linkage",
        help="EXPERIMENTAL, synthetic only: check signed linkage; never a release gate",
    )
    steps = linkage.add_subparsers(dest="linkage_command", required=True)
    make = steps.add_parser("demo", help="write a synthetic example signed with throwaway keys")
    make.add_argument("--out", type=Path, required=True, help="new directory")
    match = steps.add_parser("verify", help="authenticate synthetic statements; exit 0 approves nothing")
    match.add_argument("bundle", type=Path, help="untrusted evidence directory")
    match.add_argument("--policy", type=Path, required=True, help="trusted policy kept outside the bundle")
    match.add_argument(
        "--expectation", type=Path, help="IDs you issued for this review, kept outside the bundle"
    )
    for side in ("baseline", "candidate"):
        match.add_argument(
            f"--{side}-pin", required=True, help=f"separately saved {side} manifest sha256:..."
        )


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


def _pair(args: argparse.Namespace) -> int:
    if args.demo:
        if any(
            v is not None
            for v in (
                args.reference,
                args.before,
                args.after,
                args.previous_id,
                args.candidate_id,
                args.expect_reference,
            )
        ):
            raise ValueError("--demo cannot be combined with file inputs or build IDs")
        summary = example_pair(args.out)
    else:
        if not (args.reference and args.before and args.after):
            raise ValueError("provide --reference, --before and --after, or use --demo")
        summary = audit_pair(
            out=args.out,
            reference=args.reference,
            before=args.before,
            after=args.after,
            previous_id="previous" if args.previous_id is None else args.previous_id,
            candidate_id="candidate" if args.candidate_id is None else args.candidate_id,
            expected=args.expect_reference,
        )
    print(
        json.dumps(
            {
                **summary,
                "report": str(args.out / "review/index.html"),
                "private_rows": str(args.out / "private/changes.csv"),
            },
            indent=2,
        )
    )
    return 0 if summary["status"] == "READY_FOR_REVIEW" else 1


def _linkage(args: argparse.Namespace) -> int:
    # Imported here so that no other command loads the experiment.
    if args.linkage_command == "demo":
        from .linkage_example import write_example

        result = write_example(args.out)
    else:
        from .linkage import check_bundle

        result = check_bundle(
            args.bundle,
            args.policy,
            baseline_pin=args.baseline_pin,
            candidate_pin=args.candidate_pin,
            expectation=args.expectation,
        )
    print(json.dumps(result, indent=2))
    return 0


def _run(args: argparse.Namespace) -> int:
    try:
        if args.command == "experimental-linkage":
            return _linkage(args)
        if args.command == "pair":
            return _pair(args)
        if args.command == "verify-pair":
            print(
                json.dumps({"integrity": "verified", **verify_pair(args.directory, pin=args.pin)}, indent=2)
            )
            return 0
        if args.command == "proof-room":
            from .proof_room import write_review

            summary = write_review(args.evidence, args.out)
            print(json.dumps({**summary, "report": str(args.out)}, indent=2))
            return 0 if summary["agreeing_records"] == summary["attempts"] else 1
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
