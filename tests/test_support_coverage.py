"""The catalog baseline has no model, answer key, proposal or draft dependency."""

from __future__ import annotations

import csv
import json
import subprocess
import sys
from datetime import timedelta

import pytest
from conftest import REPO

from rain_atlas.canonical import sha256_bytes
from rain_atlas.cli import main
from rain_atlas.guard import coverage, example, files, screen
from rain_atlas.review import actions


def mixed():
    ctx, _ = example.fixtures()
    first = ctx["sources"][0]
    ctx["sources"].extend(
        [
            {**first, "evidence_id": "second", "topic": "billing"},
            {
                **first,
                "evidence_id": "inactive",
                "topic": "unavailable",
                "status": "revoked",
                "valid_through": "2026-01-14",
            },
            {**first, "evidence_id": "pending", "topic": "unavailable", "valid_from": "2026-01-16"},
        ]
    )
    ctx["cases"][2]["topic"] = "absent"
    ctx["cases"][3]["topic"] = "unavailable"
    ctx["cases"][4]["state"] = "closed"
    return ctx


def test_one_source_required_with_overlapping_source_reasons_and_ticket_precedence():
    ctx = mixed()
    first = coverage(ctx, day=example.DAY)
    assert first["summary"]["coverage"] == {
        "unique": 3,
        "multiple": 1,
        "no_topic": 1,
        "no_current": 1,
        "closed": 1,
        "escalation": 1,
    }
    items = first["items"]
    assert items[1]["eligible"] == 2 and items[1]["coverage"] == "escalation"
    assert items[2]["sources"] == 0
    assert (items[3]["sources"], items[3]["early"], items[3]["expired"], items[3]["revoked"]) == (2, 1, 1, 1)
    assert items[4]["eligible"] == 1 and items[4]["coverage"] == "closed"
    assert items[-1]["coverage"] == "multiple"
    assert all(
        (row["action"], row["evidence_id"]) == ("escalate", "")
        for row in items
        if row["coverage"] != "unique"
    )
    ctx["cases"].reverse()
    ctx["sources"].reverse()
    assert coverage(ctx, day=example.DAY) == first


@pytest.mark.parametrize(
    "update",
    [
        {"valid_from": "2026-01-15", "valid_through": "2026-01-15"},
        {"status": "revoked"},
        {"valid_from": "2026-01-16"},
        {"valid_through": "2026-01-14"},
        {"topic": "elsewhere"},
    ],
)
def test_coverage_and_real_proposal_screen_agree_without_seeing_the_proposal(update):
    ctx, requests = example.fixtures()
    ctx["sources"][0].update(update)
    row = coverage(ctx, day=example.DAY)["items"][0]
    proposed = screen(ctx, requests, day=example.DAY)["items"][0]
    assert (row["action"] == "review_update") == (proposed["status"] == "IN_REVIEW")
    assert row["evidence_id"] == ("status-42" if proposed["status"] == "IN_REVIEW" else "")


def test_current_context_required_no_partial_output_and_no_private_values_in_summary(
    tmp_path, monkeypatch, capsys
):
    data = mixed()
    root = tmp_path / "output"
    path = tmp_path / "context"
    path.write_bytes(json.dumps(data).encode())
    args = ["guard", "coverage", "--context", str(path), "--out", str(root)]
    monkeypatch.setattr(files, "_today", lambda: example.DAY + timedelta(days=1))
    assert main(args) == 2 and not root.exists()
    monkeypatch.setattr(files, "_today", lambda: example.DAY)
    assert main(args) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["cases"] == 8 and info["review_updates"] == 3 and info["escalations"] == 5
    assert {x.name for x in root.iterdir()} == {"cases.csv", "coverage.json", "routes.csv"}
    for filename, digest in info["files"].items():
        raw = (root / filename).read_bytes()
        assert sha256_bytes(raw) == digest and b"customer-" not in raw and b"Service has recovered" not in raw
        if filename == "coverage.json":
            assert b"ticket-" not in raw and b"status-42" not in raw and b"support-east" not in raw
    with (root / "cases.csv").open(newline="", encoding="ascii") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 8 and rows[-1]["coverage"] == "multiple"
    key = b"case_id,action,evidence_id\n" + b"".join(
        f"ticket-{i:02},escalate,\n".encode() for i in range(1, 9)
    )
    assert actions.score(key, (root / "routes.csv").read_bytes())[0]["metrics"]["correct"] == 5
    assert main(args) == 2


def test_full_catalog_does_not_pick_the_first_of_many_similar_sources():
    ctx, _ = example.fixtures()
    s, c = ctx["sources"][0], ctx["cases"][0]
    ctx["sources"] = [{**s, "evidence_id": f"source-{i}"} for i in range(2048)]
    ctx["cases"] = [{**c, "case_id": f"topic-{i}"} for i in range(2048)]
    result = coverage(ctx, day=example.DAY)
    assert result["summary"]["coverage"]["multiple"] == 2048
    assert result["items"][0]["eligible"] == 2048
    assert not any(r["evidence_id"] for r in result["items"])
    ctx["sources"][1]["evidence_id"] = ctx["sources"][0]["evidence_id"]
    with pytest.raises(ValueError, match="duplicate"):
        coverage(ctx, day=example.DAY)


def test_isolated_portable_catalog(tmp_path):
    subprocess.run(
        [sys.executable, "-IS", str(REPO / "scripts/build_review.py"), "--out", str(tmp_path / "app.pyz")],
        check=True,
    )
    summary = json.loads(
        subprocess.check_output(
            [sys.executable, "-IS", "app.pyz", "guard", "coverage", "--demo", "--out", "example"],
            cwd=tmp_path,
        )
    )
    assert summary["basis"] == "synthetic" and summary["review_updates"] == 7
    assert summary["coverage"]["escalation"] == 1
