"""Portfolio claims check: each claim format against small git repositories built in tmp."""

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from rain_atlas.claims.formats import MINUS, triad_display
from rain_atlas.claims.sources import PinnedRepo, SourceError
from rain_atlas.claims.verify import load_manifest, render_markdown, verify_portfolio
from rain_atlas.cli import main

ROOT = Path(__file__).resolve().parents[1]
PORTFOLIO = ROOT / "portfolio"

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def git(repo: Path, *args: str) -> str:
    base = ["git", "-c", "core.autocrlf=false", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    proc = subprocess.run([*base, *args], cwd=repo, capture_output=True, check=True)
    return proc.stdout.decode().strip()


def commit(repo: Path, files: dict[str, str | bytes | None]) -> str:
    """Write ``files`` (None deletes) into ``repo`` and commit; returns the full commit hash."""

    if not (repo / ".git").exists():
        repo.mkdir(parents=True, exist_ok=True)
        git(repo, "init", "-q")
    for name, content in files.items():
        path = repo / name
        if content is None:
            path.unlink(missing_ok=True)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", "fixture")
    return git(repo, "rev-parse", "HEAD")


def sha(data: str | bytes) -> str:
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- TRIAD ----

TRIAD_LEDGER = {
    "schema_version": "triad-claims-ledger-1",
    "claims": {
        "n": {
            "artifact": "r.json",
            "pointer": "/n",
            "thousands": True,
            "display": "1,080",
            "quote": "**1,080** runs",
        },
        "bad": {
            "artifact": "e.json",
            "count_where": [["err", ">", 5]],
            "display": "2",
            "quote": "only 2 errors",
        },
        "rate": {
            "artifact": "r.json",
            "pointer": "/rate",
            "transform": "complement_percent",
            "decimals": 2,
            "suffix": "%",
            "display": "65.57%",
            "quote": "accuracy 65.57%",
        },
    },
    "findings": [],
}
TRIAD_FILES = {
    "docs/claims-ledger.json": json.dumps(TRIAD_LEDGER),
    "r.json": json.dumps({"n": 1080, "rate": 0.3443}),
    "e.json": json.dumps([{"err": 1}, {"err": 9}, {"err": 7}]),
    "README.md": "We ran **1,080** runs with accuracy 65.57%,\nand only 2 errors.\n",
}


def triad_results(tmp_path: Path, **changes) -> dict[str, str]:
    repo = tmp_path / "triad"
    head = commit(repo, {**TRIAD_FILES, **changes})
    from rain_atlas.claims.formats import check_triad

    return {r.id: r.verdict for r in check_triad(PinnedRepo(repo, head), "docs/claims-ledger.json")}


@needs_git
def test_triad_claims_are_recomputed(tmp_path):
    assert triad_results(tmp_path) == {"n": "RECOMPUTED", "bad": "RECOMPUTED", "rate": "RECOMPUTED"}


@needs_git
def test_triad_drift_in_evidence_or_prose_is_caught(tmp_path):
    verdicts = triad_results(tmp_path, **{"r.json": json.dumps({"n": 1081, "rate": 0.3443})})
    assert verdicts["n"] == "DRIFTED" and verdicts["rate"] == "RECOMPUTED"
    verdicts = triad_results(tmp_path, **{"README.md": "We ran 1,080 runs with accuracy 65.57%.\n"})
    assert verdicts["n"] == "DRIFTED" and verdicts["bad"] == "DRIFTED"


@needs_git
def test_triad_missing_artifact_is_broken(tmp_path):
    assert triad_results(tmp_path, **{"e.json": None})["bad"] == "BROKEN"


def test_triad_display_matches_the_readme_conventions():
    assert triad_display(0.0049, {"decimals": 4, "signed": True}) == "+0.0049"
    assert triad_display(-0.001, {"decimals": 3, "signed": True}) == MINUS + "0.001"
    assert triad_display(25000, {"thousands": True}) == "25,000"
    assert triad_display(0.98, {"transform": "percent", "decimals": 0}) == "98"
    assert triad_display(False, {"expect": False, "display": "not supported"}) == "not supported"
    with pytest.raises(ValueError):
        triad_display(2.5, {})


# ------------------------------------------------------- claim bindings ----


def bindings_files(record: str = "a,b\n1,2\n", statement: str = "the twin has 3 sites") -> dict[str, str]:
    records = {"data/x.csv": sha(record)}
    index = {
        "schema": "claim-bindings/v1",
        "records": records,
        "bindings": [
            {
                "id": "sites",
                "document": "docs/C.md",
                "statement": statement,
                "computed": ["3"],
                "records": ["data/x.csv"],
                "evidence_sha256": sha(f"data/x.csv {records['data/x.csv']}\n"),
            },
            {
                "id": "tests",
                "document": "docs/C.md",
                "statement": "13 tests",
                "computed": ["13"],
                "records": [],
                "evidence_sha256": None,
                "model": "src/t.test.ts",
            },
        ],
    }
    return {
        "docs/claims/bindings.json": json.dumps(index),
        "data/x.csv": record,
        "docs/C.md": "As built, the twin\nhas 3 sites and 13 tests.\n",
    }


def bindings_results(tmp_path: Path, files: dict) -> dict[str, str]:
    repo = tmp_path / "twin"
    head = commit(repo, files)
    from rain_atlas.claims.formats import check_bindings

    return {r.id: r.verdict for r in check_bindings(PinnedRepo(repo, head), "docs/claims/bindings.json")}


@needs_git
def test_bindings_are_anchored_and_model_values_abstain(tmp_path):
    assert bindings_results(tmp_path, bindings_files()) == {"sites": "ANCHORED", "tests": "UNCHECKABLE"}


@needs_git
def test_tampered_record_breaks_the_binding(tmp_path):
    files = bindings_files()
    files["data/x.csv"] = "a,b\n1,3\n"
    assert bindings_results(tmp_path, files)["sites"] == "BROKEN"


@needs_git
def test_rewritten_sentence_drifts(tmp_path):
    files = bindings_files()
    files["docs/C.md"] = "The twin has 4 sites and 13 tests.\n"
    assert bindings_results(tmp_path, files)["sites"] == "DRIFTED"


# ---------------------------------------------- ATLAS-kept claims files ----

RUN = {"run_id": "R1", "summary": {"probes": {"a": {"p": 0.001}, "b": {"p": 0.2}, "c": {"p": 0.004}}, "n": 2}}
OTHER = {"run_id": "R0", "summary": {}}


def qnp_files(
    run: dict = RUN, readme: str = "Result: 2/3 series reject.\n", manifest_run: dict | None = None
):
    line = json.dumps(run)
    listed = json.dumps(manifest_run or run)
    return {
        "results/runs.jsonl": json.dumps(OTHER) + "\n" + line + "\n",
        "results/MANIFEST.sha256": f"# hashes\n{sha(listed)}  run:R1\n",
        "README.md": readme,
    }


QNP_CLAIMS = {
    "schema": "vers3dynamics-claims-1",
    "records": {
        "run": {
            "artifact": "results/runs.jsonl",
            "select": {"run_id": "R1"},
            "manifest": {"path": "results/MANIFEST.sha256", "entry": "run:R1"},
        }
    },
    "claims": [
        {
            "id": "rejections",
            "document": "README.md",
            "text": "{k}/{n} series reject",
            "values": {
                "k": {"record": "run", "count": "/summary/probes", "where": [["p", "<", 0.01]]},
                "n": {"record": "run", "size": "/summary/probes"},
            },
            "agree": [["k", {"record": "run", "pointer": "/summary/n"}]],
        }
    ],
}


def qnp_results(tmp_path: Path, files: dict) -> dict:
    repo = tmp_path / "qnp"
    head = commit(repo, files)
    from rain_atlas.claims.formats import check_atlas_claims

    return {r.id: r for r in check_atlas_claims(PinnedRepo(repo, head), QNP_CLAIMS)}


@needs_git
def test_atlas_claims_recompute_and_cross_check(tmp_path):
    result = qnp_results(tmp_path, qnp_files())["rejections"]
    assert result.verdict == "RECOMPUTED" and result.claim == "2/3 series reject"


@needs_git
def test_stored_total_that_disagrees_with_the_recount_drifts(tmp_path):
    run = {**RUN, "summary": {**RUN["summary"], "n": 3}}
    result = qnp_results(tmp_path, qnp_files(run=run, readme="Result: 2/3 series reject.\n"))["rejections"]
    assert result.verdict == "DRIFTED" and "stores 3" in result.detail


@needs_git
def test_record_that_fails_its_own_manifest_is_broken(tmp_path):
    result = qnp_results(tmp_path, qnp_files(manifest_run={**RUN, "n": 9}))["rejections"]
    assert result.verdict == "BROKEN" and "MANIFEST" in result.detail


@needs_git
def test_prose_that_no_longer_says_it_drifts(tmp_path):
    assert qnp_results(tmp_path, qnp_files(readme="Two series reject.\n"))["rejections"].verdict == "DRIFTED"


# ----------------------------------------------------- whole portfolio ----


def portfolio(tmp_path: Path) -> Path:
    checkouts = tmp_path / "checkouts"
    pins = {
        "triad": commit(checkouts / "triad", TRIAD_FILES),
        "twin": commit(checkouts / "twin", bindings_files()),
        "qnp": commit(checkouts / "qnp", qnp_files()),
        "plain": commit(checkouts / "plain", {"README.md": "no claims here\n"}),
    }
    base = tmp_path / "portfolio"
    (base / "claims").mkdir(parents=True)
    (base / "claims" / "qnp.json").write_text(json.dumps(QNP_CLAIMS), encoding="utf-8")
    repos = [
        {"name": "triad", "claims": {"format": "triad-claims-ledger-1", "path": "docs/claims-ledger.json"}},
        {"name": "twin", "claims": {"format": "claim-bindings/v1", "path": "docs/claims/bindings.json"}},
        {"name": "qnp", "claims": {"format": "vers3dynamics-claims-1", "atlas_file": "claims/qnp.json"}},
        {"name": "plain", "claims": None, "why_no_claims": "prose only"},
    ]
    for repo in repos:
        repo.update(url=f"https://example.invalid/{repo['name']}", commit=pins[repo["name"]])
    manifest = base / "manifest.json"
    manifest.write_text(
        json.dumps({"schema": "rain-atlas-portfolio-1", "repositories": repos}), encoding="utf-8"
    )
    return manifest


@needs_git
def test_portfolio_ledger_totals_and_rendering(tmp_path):
    manifest = portfolio(tmp_path)
    ledger = verify_portfolio(manifest, checkouts=tmp_path / "checkouts")
    assert ledger["failing"] == 0
    assert ledger["totals"] == {"RECOMPUTED": 4, "ANCHORED": 1, "DRIFTED": 0, "BROKEN": 0, "UNCHECKABLE": 1}
    statuses = {row["name"]: row["status"] for row in ledger["repositories"]}
    assert statuses == {"triad": "checked", "twin": "checked", "qnp": "checked", "plain": "no claims file"}
    text = render_markdown(ledger)
    assert "Nothing at these commits." in text and "**plain:** prose only" in text


@needs_git
def test_unknown_commit_is_reported_not_skipped(tmp_path):
    manifest = portfolio(tmp_path)
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["repositories"][0]["commit"] = "0" * 40
    manifest.write_text(json.dumps(data), encoding="utf-8")
    ledger = verify_portfolio(manifest, checkouts=tmp_path / "checkouts")
    assert ledger["repositories"][0]["status"] == "commit unavailable" and ledger["failing"] == 1


@needs_git
def test_cli_write_then_check_then_catch_a_hand_edit(tmp_path, capsys):
    manifest = portfolio(tmp_path)
    args = ["claims", "verify", "--manifest", str(manifest), "--checkouts", str(tmp_path / "checkouts")]
    assert main([*args, "--write"]) == 0
    assert main([*args, "--check"]) == 0
    ledger = manifest.parent / "ledger.json"
    data = json.loads(ledger.read_text(encoding="utf-8"))
    data["totals"]["RECOMPUTED"] = 99
    ledger.write_text(json.dumps(data), encoding="utf-8")
    assert main([*args, "--check"]) == 1
    assert "STALE" in capsys.readouterr().err


def test_short_pins_are_refused(tmp_path):
    with pytest.raises(SourceError):
        PinnedRepo(tmp_path, "ea96679")


# ------------------------------------------- the committed portfolio ----


def test_committed_manifest_pins_full_commits():
    manifest = load_manifest(PORTFOLIO / "manifest.json")
    for repo in manifest["repositories"]:
        assert len(repo["commit"]) == 40 and repo["url"].startswith("https://github.com/topherchris420/")
        claims = repo["claims"]
        if claims is None:
            assert repo["why_no_claims"]
        elif "atlas_file" in claims:
            kept = json.loads((PORTFOLIO / claims["atlas_file"]).read_text(encoding="utf-8"))
            assert kept["schema"] == "vers3dynamics-claims-1"


def test_committed_ledger_is_the_rendering_of_its_json():
    ledger = json.loads((PORTFOLIO / "ledger.json").read_text(encoding="utf-8"))
    rendered = (PORTFOLIO / "LEDGER.md").read_text(encoding="utf-8").replace("\r\n", "\n")
    assert rendered == render_markdown(ledger)
    manifest = json.loads((PORTFOLIO / "manifest.json").read_text(encoding="utf-8"))
    from rain_atlas.canonical import sha256_json

    assert ledger["manifest_sha256"] == sha256_json(manifest), (
        "manifest changed; rerun atlas claims verify --write"
    )
