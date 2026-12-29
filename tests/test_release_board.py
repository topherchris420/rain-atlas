import json
import re
from pathlib import Path

import pytest

from rain_atlas.cli import main
from rain_atlas.observatory.releases import release_board

FIXTURE = Path(__file__).resolve().parents[1] / "docs/demonstration/release-board/pr-30.json"


def test_real_pr_replay():
    result = release_board(FIXTURE)
    before, after = result["snapshots"]
    assert [before["verdict"], after["verdict"]] == ["blocked", "ready"]
    assert next(c for c in before["checks"] if c["name"] == "portfolio-claims")["state"] == "failed"
    assert all(c["state"] == "passed" for c in after["checks"])
    assert len(after["checks"]) == 9
    assert len(after["changes"]) == 6
    assert {"name": "acceptance", "before": "unknown", "after": "passed"} in after["changes"]
    assert "regenerate" in result["lesson"]
    assert len(result["portfolio"]["uncheckable"]) == 6
    assert result["portfolio"]["source_url"].endswith("/portfolio/LEDGER.md")


@pytest.mark.parametrize(
    "case",
    ["stale_head", "stale_base", "missing", "skipped", "duplicate", "running", "wrong_event"],
)
def test_only_matching_completed_success_can_pass(tmp_path, case):
    sample = json.loads(FIXTURE.read_text(encoding="utf-8"))
    run = sample["snapshots"][1]["run"]
    if case == "stale_head":
        run["head"] = sample["snapshots"][0]["head"]
    elif case == "stale_base":
        run["base"] = sample["pin_before"]
    elif case == "missing":
        run["jobs"].pop()
    elif case == "skipped":
        run["jobs"][0]["conclusion"] = "skipped"
    elif case == "duplicate":
        run["jobs"].append(run["jobs"][0])
    elif case == "wrong_event":
        run["event"] = "push"
    else:
        run["jobs"][0]["status"] = "in_progress"
    source = tmp_path / "record.json"
    source.write_text(json.dumps(sample), encoding="utf-8")
    assert release_board(source)["snapshots"][1]["verdict"] == "unknown"


def test_missing_check_never_masks_known_failure(tmp_path):
    sample = json.loads(FIXTURE.read_text(encoding="utf-8"))
    sample["snapshots"][0]["run"]["jobs"].pop(0)
    source = tmp_path / "record.json"
    source.write_text(json.dumps(sample), encoding="utf-8")
    assert release_board(source)["snapshots"][0]["verdict"] == "blocked"


def test_empty_gate_config_is_rejected(tmp_path):
    sample = json.loads(FIXTURE.read_text(encoding="utf-8"))
    sample["required_checks"] = []
    source = tmp_path / "record.json"
    source.write_text(json.dumps(sample), encoding="utf-8")
    with pytest.raises(ValueError, match="nonempty"):
        release_board(source)


def test_cli_html_json_parity_and_no_overwrite(tmp_path):
    out = tmp_path / "board"
    args = ["observatory", "release-board", str(FIXTURE), "--out", str(out)]
    assert main(args) == 0
    html = (out / "index.html").read_text(encoding="utf-8")
    embedded = re.search(r'id="atlas-data" type="application/json">(.*?)</script>', html)
    assert embedded is not None
    assert json.loads(embedded[1])["release_board"] == json.loads(
        (out / "release-board.json").read_text(encoding="utf-8")
    )
    assert "connect-src 'none'" in html
    assert main(args) != 0


def test_notes_are_not_markup_and_input_urls_are_not_copied(tmp_path):
    sample = json.loads(FIXTURE.read_text(encoding="utf-8"))
    sample["snapshots"][0]["note"] = "</script><img src=x onerror=alert(1)>{{JS}}"
    sample["snapshots"][0]["run"]["url"] = "https://untrusted.example/"
    source = tmp_path / "record.json"
    source.write_text(json.dumps(sample), encoding="utf-8")
    out = tmp_path / "board"
    assert main(["observatory", "release-board", str(source), "--out", str(out)]) == 0
    html = (out / "index.html").read_text(encoding="utf-8")
    assert "</script><img" not in html
    assert "untrusted.example" not in html


def test_release_can_be_attached_to_a_research_export(tmp_path):
    from test_ledger import prereg

    from rain_atlas.ledger.store import Ledger
    from rain_atlas.observatory.export import export

    ledger = Ledger(tmp_path / "ledger")
    prereg(ledger)
    out = tmp_path / "view"
    export(ledger.root, out, release_evidence=FIXTURE)
    payload = json.loads((out / "review-data.json").read_text(encoding="utf-8"))
    assert payload["records"]
    assert "initial_view" not in payload
    assert payload["release_board"]["snapshots"][-1]["verdict"] == "ready"


def test_passed_downstream_job_cannot_substitute_for_missing_prerequisite(tmp_path):
    sample = json.loads(FIXTURE.read_text(encoding="utf-8"))
    run = sample["snapshots"][1]["run"]
    missing = sample["dependencies"]["acceptance"][0]
    run["jobs"] = [job for job in run["jobs"] if job["name"] != missing]
    source = tmp_path / "record.json"
    source.write_text(json.dumps(sample), encoding="utf-8")
    result = release_board(source)
    check = next(c for c in result["snapshots"][-1]["checks"] if c["name"] == "acceptance")
    assert check["state"] == "unknown"
    assert missing in check["reason"]
    assert result["authorization"] == "not evaluated"


@pytest.mark.parametrize("invalid", ["self", "cycle", "undeclared", "duplicate"])
def test_rejects_invalid_dependency_policy(tmp_path, invalid):
    sample = json.loads(FIXTURE.read_text(encoding="utf-8"))
    if invalid == "self":
        sample["dependencies"]["acceptance"] = ["acceptance"]
    elif invalid == "cycle":
        name = sample["dependencies"]["acceptance"][0]
        sample["dependencies"][name] = ["acceptance"]
    elif invalid == "undeclared":
        sample["dependencies"]["acceptance"] = ["absent"]
    else:
        name = sample["dependencies"]["acceptance"][0]
        sample["dependencies"]["acceptance"] = [name, name]
    source = tmp_path / "record.json"
    source.write_text(json.dumps(sample), encoding="utf-8")
    with pytest.raises(ValueError, match="dependency|dependencies"):
        release_board(source)
