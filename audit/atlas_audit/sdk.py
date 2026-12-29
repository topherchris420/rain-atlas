"""Public Python integration helpers. No database, Django startup or model SDK required."""

import csv
import io
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from . import config
from .client import Client, artifact_digest
from .engine.canonical import sha256_bytes
from .engine.guard.calls import tool_definition
from .engine.guard.capture import capture_calls
from .engine.review import actions, contract
from .proofs import IntegrityError, check, public_key
from .rules import Refusal, identifier, require

__all__ = [
    "Action",
    "Client",
    "Draft",
    "IntegrityError",
    "Refusal",
    "answers_csv",
    "artifact_digest",
    "capture_calls",
    "connect",
    "reviewed_drafts",
    "tool_definition",
]


def connect(
    origin: str, verification_key: Path, *, token_file: Path | None = None, cafile: Path | None = None
) -> Client:
    """Connect using a separately provisioned PEM and a protected file or ATLAS_AUDIT_TOKEN."""
    token = config.secret_file(token_file).decode("ascii").strip() if token_file else config.option("TOKEN")
    return Client(origin, token, public_key(contract.read(verification_key, 16384)), cafile=cafile)


@dataclass(frozen=True, slots=True)
class Action:
    """One observed action. Empty action and citation together represent a missing answer."""

    case_id: str
    action: str
    evidence_id: str = ""


def answers_csv(observed: Iterable[Action]) -> str:
    """Encode model output without attaching raw prompts, replies or account records."""
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(actions.HEADER)
    seen = set()
    for row in observed:
        require(isinstance(row, Action), "Supply Action objects.")
        identifier(row.case_id, "case ID")
        require(
            row.case_id not in seen and len(seen) < actions.MAX_CASES, "Duplicate case or too many cases."
        )
        seen.add(row.case_id)
        if row.action != "" or row.evidence_id != "":
            identifier(row.action, "action")
        if row.evidence_id != "":
            identifier(row.evidence_id, "evidence ID")
        writer.writerow((row.case_id, row.action, row.evidence_id))
    # A header-only answer file intentionally records a completely missing batch.
    return stream.getvalue()


@dataclass(frozen=True, slots=True)
class Draft:
    """An unsent local draft. The host supplies the approved message and current recipient binding."""

    request_id: str
    case_id: str
    recipient_id: str
    template_id: str
    evidence_id: str
    message: str = field(repr=False)


def reviewed_drafts(
    service: Client,
    *,
    screening_id: str,
    catalog_pin: str,
    eligible_recipients: Mapping[str, str],
    templates: Mapping[str, str],
) -> tuple[Draft, ...]:
    """Recheck decisions and bind *all* references to current local facts before returning any.

    Populate eligible_recipients only with tickets that are still open and authorized,
    and templates only with approved, still-current content. No local text is uploaded.
    """
    signed = service.drafts(screening_id=screening_id, catalog_pin=catalog_pin)
    result = []
    seen = set()
    for row in signed["body"]["references"]:
        case, template = row["case_id"], row["template_id"]
        text = templates.get(template)
        check(row["request_id"] not in seen)
        seen.add(row["request_id"])
        require(
            case in eligible_recipients and eligible_recipients[case] == row["recipient_id"],
            "Ticket is no longer eligible or its recipient changed. Screen current facts again.",
        )
        require(
            isinstance(text, str)
            and text.strip()
            and sha256_bytes(text.encode("utf-8")) == row["template_sha256"],
            "An approved template is missing or changed. Screen current facts again.",
        )
        result.append(Draft(row["request_id"], case, row["recipient_id"], template, row["evidence_id"], text))
    return tuple(result)
