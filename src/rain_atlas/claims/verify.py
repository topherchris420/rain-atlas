"""Check every repository in a portfolio manifest and render the result."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..canonical import sha256_json
from .formats import (
    ANCHORED,
    BROKEN,
    DRIFTED,
    RECOMPUTED,
    UNCHECKABLE,
    ClaimResult,
    FormatError,
    check_atlas_claims,
    check_bindings,
    check_triad,
)
from .sources import PinnedRepo, SourceError, fetch_pinned, remote_head

MANIFEST_SCHEMA = "rain-atlas-portfolio-1"
LEDGER_SCHEMA = "rain-atlas-portfolio-ledger-1"
VERDICTS = (RECOMPUTED, ANCHORED, DRIFTED, BROKEN, UNCHECKABLE)
FAILING = (DRIFTED, BROKEN)

CHECKED = "checked"
NO_CLAIMS = "no claims file"
UNREADABLE = "claims file unreadable"
UNAVAILABLE = "commit unavailable"

READERS: dict[str, Callable[[PinnedRepo, str], list[ClaimResult]]] = {
    "triad-claims-ledger-1": check_triad,
    "claim-bindings/v1": check_bindings,
}


def load_manifest(path: Path) -> dict[str, Any]:
    manifest = json.loads(Path(path).read_text(encoding="utf-8"))
    if manifest.get("schema") != MANIFEST_SCHEMA:
        raise ValueError(f"{path}: expected schema {MANIFEST_SCHEMA!r}")
    names = [repo["name"] for repo in manifest["repositories"]]
    if len(names) != len(set(names)):
        raise ValueError(f"{path}: repository names must be unique")
    return manifest


def _check_repo(entry: dict[str, Any], repo: PinnedRepo, base: Path) -> dict[str, Any]:
    claims = entry.get("claims")
    out: dict[str, Any] = {}
    if claims is None:
        out.update(status=NO_CLAIMS, detail=str(entry.get("why_no_claims", "no machine-readable claims")))
        return out
    try:
        if "atlas_file" in claims:
            out.update(claims_source="atlas", claims_path=claims["atlas_file"])
            spec = json.loads((base / claims["atlas_file"]).read_text(encoding="utf-8"))
            results = check_atlas_claims(repo, spec)
        else:
            out.update(claims_source="repository", claims_path=claims["path"])
            reader = READERS.get(claims["format"])
            if reader is None:
                raise FormatError(f"ATLAS has no reader for {claims['format']!r}")
            results = reader(repo, claims["path"])
    except (FormatError, OSError, ValueError, KeyError) as exc:
        out.update(status=UNREADABLE, detail=str(exc))
        return out
    out["status"] = CHECKED
    out["claims"] = [result.as_dict() for result in results]
    return out


def verify_portfolio(
    manifest_path: Path,
    *,
    checkouts: Path | None = None,
    fetch: Path | None = None,
    heads: bool = False,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Check each repository in the manifest; returns the ledger as a JSON-ready dict.

    Exactly one of ``checkouts`` (existing clones named after each repository)
    or ``fetch`` (a cache directory ATLAS may fetch into) must be given.
    ``heads`` checks each repository's current default branch instead of its
    pin, to see what bumping the pins would change.
    """

    if (checkouts is None) == (fetch is None):
        raise ValueError("give exactly one of checkouts or fetch")
    if heads and fetch is None:
        raise ValueError("checking current heads needs fetch")
    manifest_path = Path(manifest_path)
    manifest = load_manifest(manifest_path)
    base = manifest_path.parent
    atlas_files = {}
    entries = []
    for entry in manifest["repositories"]:
        name, pin = entry["name"], entry["commit"]
        if progress:
            progress(name)
        row: dict[str, Any] = {"name": name, "url": entry["url"], "role": entry.get("role", "")}
        claims = entry.get("claims") or {}
        if "atlas_file" in claims:
            atlas_files[claims["atlas_file"]] = sha256_json(
                json.loads((base / claims["atlas_file"]).read_text(encoding="utf-8"))
            )
        try:
            commit = remote_head(entry["url"]) if heads else pin
            row["commit"] = commit
            if heads:
                row["pinned_commit"] = pin
            if fetch is not None:
                git_dir = fetch_pinned(entry["url"], commit, Path(fetch) / name)
            else:
                git_dir = Path(str(checkouts)) / name
            repo = PinnedRepo(git_dir, commit)
            if not repo.available():
                raise SourceError(f"{commit} is not in {git_dir}")
        except SourceError as exc:
            row.setdefault("commit", pin)
            row.update(status=UNAVAILABLE, detail=str(exc))
            entries.append(row)
            continue
        row.update(_check_repo(entry, repo, base))
        entries.append(row)
    for row in entries:
        counts = Counter(claim["verdict"] for claim in row.get("claims", []))
        row["counts"] = {verdict: counts.get(verdict, 0) for verdict in VERDICTS}
    totals: Counter[str] = Counter()
    for row in entries:
        totals.update(row["counts"])
    return {
        "schema": LEDGER_SCHEMA,
        "manifest": manifest_path.name,
        "manifest_sha256": sha256_json(manifest),
        "atlas_claims_sha256": dict(sorted(atlas_files.items())),
        "mode": "current heads" if heads else "pinned commits",
        "repositories": entries,
        "totals": {verdict: totals.get(verdict, 0) for verdict in VERDICTS},
        "failing": sum(totals.get(v, 0) for v in FAILING)
        + sum(row["status"] in (UNREADABLE, UNAVAILABLE) for row in entries),
    }


_MEANING = {
    RECOMPUTED: "ATLAS recomputed the number from the archived record and found it, as shown, in the prose.",
    ANCHORED: "The sentence is present and every record it cites matches its recorded hash; "
    "the number itself came from the repository's own code, which ATLAS does not run.",
    DRIFTED: "The evidence and the prose no longer agree.",
    BROKEN: "Evidence is missing, unreadable or no longer matches its recorded hash.",
    UNCHECKABLE: "ATLAS abstains, and says why.",
}


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _short(text: str, limit: int = 140) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "\u2026"


def render_markdown(ledger: dict[str, Any]) -> str:
    """The human-readable ledger, rendered only from the JSON ledger."""

    lines = [
        "# Portfolio claims check",
        "",
        "<!-- Generated by `atlas claims verify --write` from portfolio/manifest.json. Do not edit. -->",
        "",
        f"Mode: **{ledger['mode']}**. Every repository is read at the commit shown, never from a working tree.",
        "",
        "| Repository | Commit | Claims | Recomputed | Anchored | Drifted | Broken | Uncheckable |",
        "|---|---|--:|--:|--:|--:|--:|--:|",
    ]
    for row in ledger["repositories"]:
        commit = f"[`{row['commit'][:7]}`]({row['url']}/tree/{row['commit']})"
        if row.get("pinned_commit", row["commit"]) != row["commit"]:
            commit += f" (pinned `{row['pinned_commit'][:7]}`)"
        if row["status"] != CHECKED:
            lines.append(f"| {row['name']} | {commit} | {row['status']} | | | | | |")
            continue
        counts = row["counts"]
        cells = [str(counts[v]) for v in VERDICTS]
        source = " (claims kept by ATLAS)" if row.get("claims_source") == "atlas" else ""
        lines.append(
            f"| {row['name']}{source} | {commit} | {len(row['claims'])} | " + " | ".join(cells) + " |"
        )
    totals = ledger["totals"]
    lines += [
        "",
        f"**{sum(totals.values())} claims:** "
        + ", ".join(f"{totals[v]} {v.lower()}" for v in VERDICTS)
        + ".",
        "",
        "## What the verdicts mean",
        "",
    ]
    lines += [f"- **{verdict}:** {meaning}" for verdict, meaning in _MEANING.items()]
    lines += ["", "## Needs attention", ""]
    failing = [
        (row["name"], claim)
        for row in ledger["repositories"]
        for claim in row.get("claims", [])
        if claim["verdict"] in FAILING
    ]
    stopped = [row for row in ledger["repositories"] if row["status"] in (UNREADABLE, UNAVAILABLE)]
    if not failing and not stopped:
        lines.append("Nothing at these commits.")
    for row in stopped:
        lines.append(f"- **{row['name']}:** {row['status']}: {_cell(row.get('detail', ''))}")
    for name, claim in failing:
        lines.append(
            f"- **{name} `{claim['id']}`** ({claim['verdict']}): {_cell(claim.get('detail', ''))}. "
            f"Claim: \u201c{_cell(_short(claim['claim']))}\u201d"
        )
    lines += ["", "## Where ATLAS abstains", ""]
    abstained = False
    for row in ledger["repositories"]:
        if row["status"] == NO_CLAIMS:
            abstained = True
            lines.append(f"- **{row['name']}:** {_cell(row.get('detail', 'no claims file'))}")
        for claim in row.get("claims", []):
            if claim["verdict"] == UNCHECKABLE:
                abstained = True
                lines.append(f"- **{row['name']} `{claim['id']}`:** {_cell(claim.get('detail', ''))}")
    if not abstained:
        lines.append("Nowhere.")
    lines += [
        "",
        "The per-claim record, with each claim's text and what was checked, is in `ledger.json`.",
        "",
    ]
    return "\n".join(lines)


def ledger_json(ledger: dict[str, Any]) -> str:
    return json.dumps(ledger, indent=2, ensure_ascii=False) + "\n"
