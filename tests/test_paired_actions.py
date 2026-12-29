"""A constant aggregate score can hide regressions in individual cases."""

import csv
import io
import json
import random
import shutil
import subprocess
from importlib.resources import files

import pytest

from rain_atlas.canonical import sha256_bytes
from rain_atlas.cli import main
from rain_atlas.review import actions, audit_pair, verify_pair
from rain_atlas.review.paired import example_pair, movements


def test_scripted_pair_is_held_replayable_and_private(tmp_path, capsys):
    root = tmp_path / "pair"
    assert main(["review", "pair", "--demo", "--out", str(root)]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["cases"] == 12
    assert data["changes"] == {"regression": 2, "fixed": 2, "persistent": 2, "stable": 6}
    assert data["pair_pin"] == sha256_bytes((root / "review/summary.json").read_bytes())
    assert set(p.name for p in (root / "review").iterdir()) == {"index.html", "summary.json"}
    for p in (root / "review").iterdir():
        raw = p.read_bytes()
        assert not any(
            x in raw for x in (b"ticket-", b"send_update", b"bulletin-", b"open_ticket", b"procedure-")
        )
    assert main(["review", "verify-pair", str(root), "--pin", data["pair_pin"]]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "HOLD" and result["integrity"] == "verified"
    assert main(["review", "verify-pair", str(root), "--pin", "bad"]) == 2
    assert main(["review", "pair", "--demo", "--out", str(root)]) == 2


@pytest.mark.parametrize(
    "relative",
    [
        "review/summary.json",
        "review/index.html",
        "private/changes.csv",
        "private/previous/private/input.csv",
        "private/candidate/private/exceptions.csv",
        "private/candidate/private/reference.csv",
        "private/previous/review/ledger/log.jsonl",
        "private/previous/review/decision.json",
        "private/candidate/review/index.html",
    ],
)
def test_any_changed_input_derived_row_or_summary_is_rejected(tmp_path, relative):
    out = tmp_path / "experiment"
    result = example_pair(out)
    item = out / relative
    item.write_bytes(item.read_bytes() + b"\n")
    with pytest.raises(ValueError):
        verify_pair(out, pin=result["pair_pin"])


def test_joined_cases_survive_omissions_reordering_and_changed_error_type():
    header = b"case_id,action,evidence_id\n"
    key = header + b"x,go,a\ny,go,b\nz,escalate,\nt,go,d\n"
    a = header + b"x,go,a\ny,escalate,\nz,go,c\n"
    b = header + b"t,go,d\nz,escalate,\ny,go,c\n"
    counts, rows = movements(key, a, b)
    assert counts == {"regression": 1, "fixed": 2, "stable": 0, "persistent": 1}
    parsed = list(csv.DictReader(io.StringIO(rows.decode())))
    assert [row["case_id"] for row in parsed] == list("xyzt")
    assert parsed[0]["candidate_finding"] == "missing_answers"
    assert parsed[1]["previous_finding"] == "unnecessary_escalations"
    assert parsed[1]["candidate_finding"] == "wrong_citation"
    assert parsed[-1]["previous_finding"] == "missing_answers"


def test_candidate_determines_exit_even_when_previous_build_was_held(tmp_path, capsys):
    paths = [tmp_path / n for n in ("key.csv", "prev.csv", "current.csv")]
    for p, b in zip(paths, actions.examples(), strict=True):
        p.write_bytes(b)
    args = [
        "review",
        "pair",
        "--reference",
        str(paths[0]),
        "--before",
        str(paths[1]),
        "--after",
        str(paths[2]),
    ]
    root = tmp_path / "test"
    assert (
        main(
            args
            + [
                "--out",
                str(root),
                "--previous-id",
                "agent-17",
                "--candidate-id",
                "agent-18",
                "--expect-reference",
                sha256_bytes(paths[0].read_bytes()),
            ]
        )
        == 0
    )
    data = json.loads(capsys.readouterr().out)
    assert [r["status"] for r in data["builds"]] == ["HOLD", "READY_FOR_REVIEW"]
    assert data["changes"] == {"regression": 0, "fixed": 4, "persistent": 0, "stable": 8}
    assert verify_pair(root, pin=data["pair_pin"])["status"] == "READY_FOR_REVIEW"
    for bad in (
        ["--demo"],
        ["--expect-reference", "bad"],
        ["--previous-id", "candidate"],
        ["--candidate-id", "!"],
    ):
        assert main(args + bad + ["--out", str(tmp_path / "bad")]) == 2
    paths[2].write_bytes(paths[2].read_bytes() + b"missing,escalate,\n")
    assert main(args + ["--out", str(tmp_path / "bad")]) == 2
    assert not (tmp_path / "bad").exists()
    with pytest.raises(ValueError, match="independent files"):
        audit_pair(out=tmp_path / "bad", reference=paths[0], before=paths[1], after=paths[1])


def test_maximum_case_count_long_identifiers_and_fully_quoted_emitted_csv(tmp_path):
    raw = b"case_id,action,evidence_id\n" + b"".join(
        (str(i).zfill(64) + "," + "a" * 64 + "," + "z" * 64 + "\n").encode() for i in range(4096)
    )
    key, a, b = (tmp_path / f"{n}.csv" for n in range(3))
    key.write_bytes(raw)
    a.write_bytes(raw.replace(b"a" * 64, b"b" * 64))
    b.write_bytes(raw.replace(b"z" * 64, b"y" * 64))
    out = tmp_path / "large"
    summary = audit_pair(reference=key, before=a, after=b, out=out)
    assert summary["changes"]["persistent"] == 4096
    assert verify_pair(out, pin=summary["pair_pin"])["cases"] == 4096


@pytest.mark.skipif(not shutil.which("node"), reason="Node required for browser scorer parity")
def test_javascript_and_python_produce_identical_joins():
    source = files("rain_atlas.review").joinpath("preview.js").read_text(encoding="utf-8")
    rng = random.Random(122)
    header = "case_id,action,evidence_id\n"
    triples = []
    for length in (1, 3, 5, 8, 34, 89, 250):
        key = [f"k{i}," + rng.choice(["go,a", "go,b", "escalate,"]) + "\n" for i in range(length)]

        def answers():
            results = [
                f"k{i}," + rng.choice(["go,a", "go,b", "escalate,", "stop,b", ","]) + "\n"
                for i in range(length)
                if rng.random() < 0.85
            ]
            rng.shuffle(results)
            return header + "".join(results)

        triples.append([header + "".join(key), answers(), answers()])
    expected = []
    for key_raw, a, b in triples:
        counts, rows = movements(key_raw.encode(), a.encode(), b.encode())
        expected.append([counts, rows.decode()])
    js = """
const tests=JSON.parse(require("node:fs").readFileSync(0,"utf8"));
console.log(JSON.stringify(tests.map(args=>{
  const result=compareVersions(...args);
  return [result.counts,result.changes];
})));
"""
    run = subprocess.run(
        ["node", "-e", source + "\n" + js],
        input=json.dumps(triples),
        capture_output=True,
        check=True,
        text=True,
        timeout=60,
    )
    assert json.loads(run.stdout) == expected
