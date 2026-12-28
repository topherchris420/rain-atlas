"""Portable, redacted review packet with a detached, verifiable manifest."""

from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile
from zlib import error as CompressionError

from django.template import Context, Engine

from . import proofs, rules
from .engine.canonical import canonical_bytes, sha256_bytes
from .engine.review.contract import decode
from .proofs import IntegrityError, check

SCHEMA = "atlas.audit/packet/v1"
LIMITS = {"review.html": 256 * 1024, "manifest.json": 16384, "evidence.json": 512 * 1024}
STATUS = {
    "HOLD": "On hold",
    "PENDING": "Awaiting independent review",
    "APPROVED": "Approved",
    "REJECTED": "Rejected",
    "REVOKED": "Approval revoked",
    "EXPIRED": "Approval expired",
    "PURGED": "Private evidence removed",
    "RETIRED": "Suite retired",
}


def _report(snapshot):
    bundle = snapshot["evidence"]
    submission = bundle["run"]["body"]
    result = submission["data"]["result"]
    spec = bundle["suite"]["body"]["data"]["spec"]
    metrics = result["metrics"]
    summary = snapshot["receipt"]["body"]
    state = summary["data"]["state"]
    decisions = [e["body"] for e in (bundle["decision"], bundle["revocation"]) if e]
    names = {**rules.FINDINGS, "regression": "New errors"}
    details = {
        "record": submission,
        "spec": spec,
        "result": result,
        "summary": summary,
        "key_id": snapshot["receipt"]["key"],
        "state": state,
        "title": STATUS[state],
        "example": spec["basis"] == "example",
        "decisions": decisions,
        "percent": f"{100 * metrics['correct'] / metrics['cases']:.1f}",
        "findings": [
            (v, metrics[k], spec["baseline"][k] if spec["baseline"] else None)
            for k, v in rules.FINDINGS.items()
        ],
        "failures": [names[k] for k in result["failed"]],
        "run_digest": bundle["run"]["sha256"],
        "snapshot_digest": snapshot["receipt"]["sha256"],
    }
    template = (Path(__file__).parent / "templates" / "report.html").read_text(encoding="utf8")
    return (
        Engine().from_string(template).render(Context(details, use_l10n=False, use_tz=False)).encode("utf8")
    )


def create(snapshot, signer):
    verified = proofs.verify_export(snapshot, signer.public_key())
    check(not verified["replayed"])
    files = {"review.html": _report(snapshot), "evidence.json": canonical_bytes(snapshot) + b"\n"}
    manifest = proofs.seal(
        {
            "schema": SCHEMA,
            "snapshot": snapshot["receipt"]["sha256"],
            "run": verified["run"],
            "files": {name: sha256_bytes(raw) for name, raw in files.items()},
        },
        signer,
    )
    files["manifest.json"] = canonical_bytes(manifest) + b"\n"
    stream = BytesIO()
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
        for name, raw in files.items():
            check(0 < len(raw) <= LIMITS[name])
            archive.writestr(name, raw)
    return stream.getvalue()


def verify(raw, trusted):
    """Inspect bounded members in memory. Never extract an untrusted path or render HTML."""
    check(0 < len(raw) <= 2 * 1024 * 1024)
    try:
        with ZipFile(BytesIO(raw)) as archive:
            entries = archive.infolist()
            check(len(entries) == len(LIMITS) and set(archive.namelist()) == set(LIMITS))
            for item in entries:
                check(item.filename == item.orig_filename and 0 < item.file_size <= LIMITS[item.filename])
                check(item.compress_type == ZIP_DEFLATED and item.flag_bits == 0 and not item.is_dir())
            signed = decode(archive.read("manifest.json"))
            manifest = proofs.unseal(signed, trusted, SCHEMA)
            data = archive.read("evidence.json")
            report = archive.read("review.html")
            check(
                manifest["files"]
                == {"evidence.json": sha256_bytes(data), "review.html": sha256_bytes(report)}
            )
            snapshot = decode(data)
            result = proofs.verify_export(snapshot, trusted)
            check(manifest["snapshot"] == snapshot["receipt"]["sha256"])
            check(not result["replayed"] and manifest["run"] == result["run"])
            return {**result, "report_verified": True}, report
    except (
        BadZipFile,
        CompressionError,
        ValueError,
        KeyError,
        TypeError,
        EOFError,
        RuntimeError,
        RecursionError,
    ) as exc:
        raise IntegrityError("Invalid review packet.") from exc
