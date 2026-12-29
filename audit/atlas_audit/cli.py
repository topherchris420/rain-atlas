"""ATLAS Audit installation, inspection, release gates and offline seller tools."""

import argparse
import json
import os
import sys
from pathlib import Path

from . import __version__, billing, client, config, proofs, rules
from .engine.review import contract


def parser():
    root = argparse.ArgumentParser(
        prog="atlas-audit", description="ATLAS Audit · self-hosted agent assurance"
    )
    root.add_argument("--version", action="version", version=__version__)
    sub = root.add_subparsers(dest="command", required=True)

    def tool(name, help_text):
        return sub.add_parser(name, help=help_text, description=help_text)

    def user(p):
        p.add_argument("--username", required=True)
        p.add_argument(
            "--password-file", help="Read a protected file or - for stdin. Default prompts privately."
        )
        p.add_argument(
            "--sso-only",
            action="store_true",
            help="Create without local password. Bind an SSO subject separately.",
        )

    init = tool("init", "Initialize empty storage and an operator. Never rotate existing keys.")
    init.add_argument(
        "--example", action="store_true", help="Include a separate, non-releasing practice workspace."
    )
    user(init)
    tool("migrate", "Apply pending database migrations with existing keys.")
    server = tool("serve", "Run the WSGI server on loopback.")
    server.add_argument(
        "--container",
        action="store_true",
        help="Bind all internal interfaces. Publish only on loopback behind a trusted proxy.",
    )
    server.add_argument("--port", type=int, default=8765)
    check = tool("doctor", "Verify migrations, keys, signed history, encrypted inputs and replay.")
    check.add_argument("--quick", action="store_true", help="Check readiness and workspace heads only.")
    check.add_argument(
        "--for-start", action="store_true", help="Enforce runtime configuration and recovery policy."
    )
    tool("production-check", "Produce a signed report of the runtime deployment checks.")
    seal = tool("lock-production", "Pin the settings after a recent signed runtime check on stdin.")
    seal.add_argument("--ticket", required=True)
    seal.add_argument("--replace", help="Current policy digest for an approved change")
    checkpoint = tool("checkpoint", "Save a signed restore point from the primary installation.")
    checkpoint.add_argument("--snapshot", action="store_true", help=argparse.SUPPRESS)
    accept = tool(
        "accept-restore", "Validate the independent checkpoint on stdin and quarantine prior permissions."
    )
    accept.add_argument("--ticket", required=True)
    users = tool("account", "Manage installation accounts. Owners assign workspace roles in the console.")
    jobs = users.add_subparsers(dest="operation", required=True)
    add = jobs.add_parser("add")
    user(add)
    add.add_argument("--operator", action="store_true", help="Can create workspaces.")
    for name in ("password", "disable", "bind"):
        p = jobs.add_parser(name)
        p.add_argument("--username", required=True)
        if name == "password":
            p.add_argument("--password-file")
        if name == "bind":
            p.add_argument("--subject", required=True)
    prune = tool("prune", "Preview removal of expired private data for one workspace.")
    prune.add_argument("--workspace", required=True, help="Workspace slug")
    prune.add_argument(
        "--apply", action="store_true", help="Remove the expired records and sign each removal."
    )
    tool("cleanup", "Remove expired sessions and request counters.")
    tool("public-key", "Print the installation verification key in PEM format.")
    offline = tool("verifier", "Write the standalone offline packet verifier to a new HTML file.")
    offline.add_argument("--out", type=Path, required=True)
    schema = tool("schema", "Write the machine API as an OpenAPI 3.1 document without starting a server.")
    schema.add_argument("--out", type=Path, required=True)
    art = tool("digest", "Calculate a build artifact digest.")
    art.add_argument("path", type=Path)
    intake = tool("intake-key", "Generate a dedicated, private case preparation key offline.")
    intake.add_argument("--out", type=Path, required=True, help="New private file on the intake workstation.")
    prep = tool("prepare", "Convert a private CSV or JSONL export to pseudonymous action rows offline.")
    prep.add_argument("--source", type=Path, required=True, help="Local .csv or .jsonl file.")
    prep.add_argument(
        "--profile", type=Path, required=True, help="Reviewed intake v1 JSON field and action map."
    )
    prep.add_argument("--key-file", type=Path, required=True, help="Dedicated key from intake-key.")
    prep.add_argument("--kind", choices=["reference", "answers"], required=True)
    prep.add_argument(
        "--against", type=Path, help="Preview answers against a prepared reference CSV locally."
    )
    target = prep.add_mutually_exclusive_group(required=True)
    target.add_argument("--out", type=Path, help="New action CSV file.")
    target.add_argument("--locate", help="Find a prepared case ID in this export without writing a file.")

    def trusted(p):
        p.add_argument(
            "--public-key", type=Path, required=True, help="Independently pinned Ed25519 PEM file."
        )

    verify = tool("verify", "Verify an exported run or monthly usage statement offline.")
    trusted(verify)
    verify.add_argument("file", type=Path)
    verify.add_argument(
        "--report", type=Path, help="For ZIP packets, save the verified, printable report to a new HTML file."
    )
    chain = tool("verify-history", "Verify a JSONL history using an independently retained checkpoint.")
    trusted(chain)
    chain.add_argument("file", type=Path)
    chain.add_argument("--head", required=True)
    chain.add_argument("--workspace", required=True, help="Workspace UUID")
    chain.add_argument("--report-id", help="Rebuild a monthly report using its signed export record.")
    chain.add_argument("--report", type=Path, help="Save a reconstructed monthly report to a new HTML file.")

    def segment(p):
        p.add_argument("--workspace", required=True, help="Workspace UUID")
        p.add_argument("--since", type=Path, help="Prior independently retained checkpoint.json")

    retained = tool("verify-archive", "Verify a complete archive segment against its checkpoints offline.")
    trusted(retained)
    segment(retained)
    retained.add_argument("directory", type=Path)
    for name, purpose in [
        ("archive", "Save an independently verified JSONL history segment and signed checkpoint."),
        ("submit", "Submit a build. Returns 1 on hold or 3 for independent review."),
        ("gate", "Exit 0 only with fresh authorization of this exact build."),
        ("screen", "Check support proposals. No dispatch."),
        ("drafts", "Recheck signed draft references after a separate human review."),
    ]:
        p = tool(name, purpose)
        p.add_argument("--origin", required=True, help="HTTPS installation origin or local loopback")
        p.add_argument("--ca-file", type=Path)
        p.add_argument(
            "--token-file", type=Path, help="Private credential file. Defaults to ATLAS_AUDIT_TOKEN."
        )
        trusted(p)
        if name == "archive":
            segment(p)
            p.add_argument("--out", type=Path, required=True, help="A new folder on trusted storage.")
        elif name in ("submit", "gate"):
            p.add_argument("--suite-pin", required=True)
            p.add_argument("--build", required=True)
            group = p.add_mutually_exclusive_group(required=True)
            group.add_argument("--artifact", type=Path)
            group.add_argument("--artifact-digest")
        if name in ("screen", "drafts"):
            p.add_argument("--catalog-pin", required=True)
        if name in ("submit", "screen"):
            p.add_argument("--idempotency-key", required=True)
        if name == "submit":
            p.add_argument("--suite-id", required=True)
            p.add_argument("--model", required=True)
            p.add_argument("--answers", type=Path, required=True)
        if name == "gate":
            p.add_argument("--run-id", required=True)
        if name == "screen":
            p.add_argument("--proposals", type=Path, required=True)
        if name == "drafts":
            p.add_argument("--screening-id", required=True)
    merchant = tool("seller-init", "Generate an offline seller identity in a new private directory.")
    merchant.add_argument("--directory", required=True, type=Path)
    trust = tool("trust-seller", "Pin the separately verified seller public key from stdin.")
    trust.add_argument("--fingerprint", required=True)
    offer = tool("offer", "Sign a fixed-fee monthly service order for one customer installation.")
    trusted(offer)
    offer.add_argument("--order", type=Path, required=True)
    offer.add_argument("--notice-key", type=Path, required=True)
    offer.add_argument("--out", type=Path, required=True)
    offer.add_argument("--live", action="store_true", help="Require a live order. Default is test.")
    for name in ("invoice", "stripe-draft", "stripe-notice", "stripe-reconcile"):
        p = tool(
            name,
            "Calculate a seller-side subtotal."
            if name == "invoice"
            else (
                "Create an unsent Stripe draft for a verified order."
                if name == "stripe-draft"
                else "Match a pending register entry to an existing complete draft using read-only Stripe access."
                if name == "stripe-reconcile"
                else "Save a signed payment notice for a manually finalized Stripe invoice."
            ),
        )
        trusted(p)
        p.add_argument("--order", type=Path, required=True)
        source = p.add_mutually_exclusive_group(required=True)
        source.add_argument("--usage", type=Path, help="Signed metered usage statement.")
        source.add_argument("--request", type=Path, help="Signed fixed-fee invoice request.")
        if name == "invoice":
            p.add_argument(
                "--preview",
                action="store_true",
                help="Allow an in-progress or practice month for estimates only.",
            )
        else:
            p.add_argument("--secret-file", type=Path, required=True)
            p.add_argument(
                "--register",
                type=Path,
                required=True,
                help="Persistent, private, seller-side invoice register.",
            )
            p.add_argument(
                "--live",
                action="store_true",
                help="Use the live Stripe account. Default is test.",
            )
            if name == "stripe-reconcile":
                p.add_argument("--invoice-id", required=True)
                p.add_argument("--confirm", help="Exact match digest printed by the preview.")
                p.add_argument("--ticket", help="Independent review ticket required with --confirm.")
            if name == "stripe-notice":
                p.add_argument("--notice-key", type=Path, required=True)
                p.add_argument("--out", type=Path, required=True)
            else:
                p.add_argument(
                    "--seller-key", type=Path, help="Seller public PEM required for fixed-fee orders."
                )
    return root


def _read(path, limit=contract.MAX_JSON):
    return contract.decode(contract.read(path, limit))


def _lines(path):
    with path.open("rb") as stream:
        while raw := stream.readline(contract.MAX_JSON + 1):
            rules.require(len(raw) <= contract.MAX_JSON, "An event exceeds its size limit.")
            yield contract.decode(raw)


def _remote(args, trusted):
    token = (
        config.secret_file(args.token_file).decode("ascii").strip()
        if args.token_file
        else config.option("TOKEN")
    )
    service = client.Client(args.origin, token, trusted, cafile=args.ca_file)
    command = args.command
    if command == "archive":
        from . import archive

        return archive.pull(service, args.out, workspace=args.workspace, since=args.since), 0
    if command in ("gate", "submit"):
        artifact = client.artifact_digest(args.artifact) if args.artifact else args.artifact_digest
        common = dict(build=args.build, suite_pin=args.suite_pin, artifact=artifact)
        if command == "submit":
            receipt = service.submit(
                **common,
                suite_id=args.suite_id,
                model=args.model,
                answers_csv=contract.read(args.answers, contract.MAX_FILE).decode("utf-8"),
                idempotency=args.idempotency_key,
            )
            return receipt, 1 if receipt["body"]["data"]["result"]["status"] == "HOLD" else 3
        receipt = service.gate(**common, run_id=args.run_id)
        allowed = receipt["body"]["allowed"]
        return receipt, 0 if allowed else 1
    if command == "screen":
        response = service.screen(
            catalog_pin=args.catalog_pin,
            proposals=_read(args.proposals, 8 * 1024 * 1024),
            idempotency=args.idempotency_key,
        )
        return response, 1 if response["receipt"]["body"]["data"]["result"]["blocked"] else 3
    response = service.drafts(catalog_pin=args.catalog_pin, screening_id=args.screening_id)
    return response, 0 if response["body"]["references"] else 1


def _offline(args):
    trusted = proofs.public_key(contract.read(args.public_key, 16384))
    if args.command == "offer":
        from .engine.canonical import canonical_bytes

        signer = proofs.private_key(config.secret_file(args.notice_key))
        offer = billing.sign_offer(_read(args.order), trusted, signer, live=args.live)
        config.store_secret(args.out, canonical_bytes(offer) + b"\n")
        return {"saved": str(args.out), "sha256": offer["sha256"], "live": args.live}, 0
    if args.command == "verify-archive":
        from . import archive

        return archive.verify(args.directory, trusted, workspace=args.workspace, since=args.since), 0
    if args.command == "verify":
        raw = contract.read(args.file, proofs.MAX_EXPORT)
        if raw.startswith(b"PK\x03\x04"):
            from . import packet

            result, report = packet.verify(raw, trusted)
            if args.report:
                config.store_secret(args.report, report)
            return result, 0
        rules.require(not args.report, "A review packet in ZIP format is required to save a report.")
        payload = contract.decode(raw)
        if payload.get("schema") == "atlas.audit/evidence/v1":
            return proofs.verify_export(payload, trusted), 0
        if isinstance(payload.get("body"), dict) and payload["body"].get("schema") == billing.REQUEST:
            return billing.verify_request(payload, trusted), 0
        if isinstance(payload.get("body"), dict):
            schema = payload["body"].get("schema")
            if schema in (
                "atlas.audit/production-check/v1",
                "atlas.audit/restore-point/v1",
                "atlas.audit/production-policy/v1",
            ):
                return proofs.unseal(payload, trusted, schema), 0
        return billing.verify_usage(payload, trusted), 0
    if args.command == "verify-history":
        if args.report or args.report_id is not None:
            from . import monthly

            rules.require(args.report and args.report_id, "Supply both --report-id and --report.")
            result, raw = monthly.reproduce(
                lambda: _lines(args.file),
                trusted,
                workspace=args.workspace,
                head=rules.digest(args.head),
                report_id=args.report_id,
            )
            config.store_secret(args.report, raw)
            return result, 0
        n = proofs.verify_history(
            _lines(args.file), trusted, workspace=args.workspace, expected_head=rules.digest(args.head)
        )
        return {"verified_events": n, "head": args.head, "workspace": args.workspace}, 0
    if args.command in ("invoice", "stripe-draft", "stripe-notice", "stripe-reconcile"):
        order = _read(args.order)
        rules.require(
            (order.get("schema") == billing.SERVICE) == bool(args.request),
            "Use --request for a service order or --usage for a metered order.",
        )
        invoice = billing.invoice(
            order, _read(args.request or args.usage), trusted, preview=getattr(args, "preview", False)
        )
        if args.command == "invoice":
            return invoice, 0
        from .payments import stripe_draft, stripe_notice

        if args.command == "stripe-notice":
            from .engine.canonical import canonical_bytes

            signer = proofs.private_key(config.secret_file(args.notice_key))
            rules.require(
                proofs.fingerprint(signer.public_key()) != proofs.fingerprint(trusted),
                "Use a separate seller signing key.",
            )
            notice = stripe_notice(invoice, args.secret_file, args.register, signer, live=args.live)
            config.store_secret(args.out, canonical_bytes(notice) + b"\n")
            return {
                "saved": str(args.out),
                "live": args.live,
                "status": notice["body"]["status"],
                "sha256": notice["sha256"],
            }, 0

        if args.request:
            rules.require(args.seller_key, "Supply the seller public key for this service order.")
            seller = proofs.public_key(contract.read(args.seller_key, 16384))
            rules.require(proofs.fingerprint(seller) == invoice["seller"], "Different seller identity.")
        if args.command == "stripe-reconcile":
            from .payments import stripe_reconcile

            return stripe_reconcile(
                invoice,
                args.secret_file,
                args.register,
                args.invoice_id,
                live=args.live,
                confirm=args.confirm,
                ticket=args.ticket,
            ), 0
        return stripe_draft(invoice, args.secret_file, args.register, live=args.live), 0
    return _remote(args, trusted)


def _server(args):
    import django

    os.environ["DJANGO_SETTINGS_MODULE"] = "atlas_audit.settings"
    cmd = args.command
    if cmd == "init":
        pending = config.home() / "setup.pending"
        if not pending.exists():
            config.initialize_keys(config.home())
            config.store_secret(pending, b"initializing\n")
        else:
            config.load_keys(config.home())
    django.setup()
    from django.conf import settings

    from . import administration as admin
    from . import operations
    from .models import Workspace

    if cmd == "init":
        result = {**admin.initialize(args), "key": proofs.fingerprint(settings.PUBLIC_KEY)}
        pending.unlink()
        return result
    if cmd in ("checkpoint", "accept-restore", "production-check", "lock-production"):
        from . import deployment

        if cmd == "checkpoint":
            return deployment.checkpoint(snapshot=args.snapshot)
        if cmd == "production-check":
            return deployment.production_check()
        line = sys.stdin.buffer.read(2**21 + 1)
        rules.require(0 < len(line) <= 2**21, "Use a signed JSON record up to 2 MiB on stdin.")
        payload = contract.decode(line)
        if cmd == "accept-restore":
            return deployment.accept_restore(payload, args.ticket)
        return deployment.activate(payload, args.ticket, args.replace)
    if cmd == "migrate":
        admin.migrate()
        return {"migrated": True}
    if cmd == "serve":
        return admin.serve(args)
    if cmd == "public-key":
        return proofs.public_pem(settings.PUBLIC_KEY).decode()
    if cmd == "trust-seller":
        seller = proofs.public_key(sys.stdin.buffer.read(16385))
        rules.require(
            proofs.fingerprint(seller) == rules.digest(args.fingerprint)
            and args.fingerprint != proofs.fingerprint(settings.PUBLIC_KEY),
            "Check the seller fingerprint independently.",
        )
        config.store_secret(settings.BASE_DIR / "seller-public.pem", proofs.public_pem(seller))
        return {"trusted": args.fingerprint}
    if cmd == "doctor":
        result = admin.doctor(quick=args.quick)
        if args.for_start:
            from .deployment import enforce

            enforce(startup=True)
        return result
    if cmd == "account":
        from .models import Installation

        rules.require(
            not Installation.objects.get(pk=1).recovering, "Accept the restore before changing accounts."
        )
        return admin.account(args)
    if cmd == "cleanup":
        return operations.clear_expired()
    if args.apply:
        from .deployment import enforce

        enforce()
    ws = Workspace.objects.filter(slug=args.workspace).first()
    rules.require(ws is not None, "Unknown workspace.")
    return operations.prune(ws.pk, apply=args.apply)


def main():
    args = parser().parse_args()
    os.umask(0o077)
    try:
        if args.command in ("verifier", "schema"):
            from .openapi import export
            from .portable import verifier

            config.store_secret(args.out, verifier() if args.command == "verifier" else export())
            result, code = {"saved": str(args.out)}, 0
        elif args.command == "digest":
            result, code = client.artifact_digest(args.path), 0
        elif args.command in ("intake-key", "prepare"):
            from . import intake

            code = 0
            if args.command == "intake-key":
                result = intake.keygen(args.out)
            else:
                result = intake.prepare(
                    source=args.source,
                    profile=args.profile,
                    key_file=args.key_file,
                    kind=args.kind,
                    out=args.out,
                    locate=args.locate,
                    against=args.against,
                )
        elif args.command == "seller-init":
            result, code = config.seller_keys(args.directory), 0
        elif hasattr(args, "public_key"):
            result, code = _offline(args)
        else:
            result, code = _server(args), 0
            if args.command == "production-check" and not (
                result["body"]["eligible"] and result["body"]["settings_match"]
            ):
                code = 1
        if result is not None:
            if isinstance(result, str):
                print(result.rstrip())
            else:
                print(json.dumps(result, sort_keys=True, ensure_ascii=True))
        return code
    except rules.Refusal as exc:
        print(f"ATLAS Audit · {exc}", file=sys.stderr)
    except FileExistsError:
        print("ATLAS Audit · The destination exists. Check it before choosing a new path.", file=sys.stderr)
    except (ValueError, FileNotFoundError) as exc:
        # Decoding errors may include characters from a sensitive input.
        if isinstance(exc, UnicodeError):
            print("ATLAS Audit · Invalid text encoding.", file=sys.stderr)
        else:
            print(f"ATLAS Audit · {exc}", file=sys.stderr)
    except proofs.IntegrityError:
        print("ATLAS Audit · Evidence verification failed. Operation refused.", file=sys.stderr)
    except Exception as exc:
        print(
            f"ATLAS Audit · {type(exc).__name__}. Check inputs, storage, permissions and installation keys.",
            file=sys.stderr,
        )
    return 2


if __name__ == "__main__":
    sys.exit(main())
