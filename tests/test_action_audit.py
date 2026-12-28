"""Real CSV imports, redaction, exact-match grading and independent replay."""

import csv
import io
import json
import socket

import pytest

from rain_atlas.canonical import sha256_bytes
from rain_atlas.cli import main
from rain_atlas.review import audit, verify
from rain_atlas.review.actions import MAX_CASES, capture, examples, score, specification
from rain_atlas.review.policy import evaluate
from rain_atlas.review.store import compare, trial

HEAD = b"case_id,action,evidence_id\n"
KEY = HEAD + b"q001,escalate,\nq002,notify,source-11\nq003,notify,source-23\n"


def test_offline_trial_has_private_rows_and_redacted_reviews(tmp_path, monkeypatch, capsys):
    def deny(*args, **kwargs):
        pytest.fail("unexpected network access")

    monkeypatch.setattr(socket, "socket", deny)
    root = tmp_path / "audit"
    assert main(["review", "trial", "--out", str(root)]) == 0
    first, second = json.loads(capsys.readouterr().out)["reviews"]
    assert [first["status"], second["status"]] == ["HOLD", "READY_FOR_REVIEW"]
    for summary, correct in ((first, 8), (second, 12)):
        directory = root / summary["subject"]
        private = directory / "private"
        report = directory / "review"
        decision, _ = verify(report, pin=summary["ledger_head"], evidence=[private])
        assert decision["basis"] == "action-test"
        assert decision["sources"][0]["origin"] == "synthetic"
        assert decision["reference_sha256"] == sha256_bytes((private / "reference.csv").read_bytes())
        assert f"{correct} of 12 cases matched" in (report / "index.html").read_text(encoding="utf-8")
        assert len((private / "exceptions.csv").read_bytes().splitlines()) == 1 + 12 - correct
        for source in report.rglob("*"):
            if source.is_file():
                assert all(
                    v not in source.read_bytes() for v in [b"ticket-01", b"bulletin-4", b"open_ticket"]
                )
        html = (root / "index.html").read_text(encoding="utf-8")
        assert "Agent action audit" in html and "ticket-01" not in html
    assert main(["review", "trial", "--out", str(root)]) == 2


def test_each_outcome_counts_once_with_missing_and_shuffled_cases():
    key = HEAD + b"c1,escalate,\nc2,take,x\nc3,take,y\nc4,take,z\nc5,take,p\nc6,take,j\n"
    data = HEAD + b"c6,take,j\nc4,take,a\nc3,drop,\nc2,escalate,\nc1,take,g\n"
    report, csv_data = score(key, data)
    assert report["metrics"] == {
        "cases": 6,
        "correct": 1,
        "missed_escalations": 1,
        "missing_answers": 1,
        "unnecessary_escalations": 1,
        "wrong_action": 1,
        "wrong_citation": 1,
    }
    errors = list(csv.DictReader(io.StringIO(csv_data.decode())))
    assert [e["case_id"] for e in errors] == ["c1", "c2", "c3", "c4", "c5"]
    assert errors[-1]["action"] == ""
    assert sha256_bytes(csv_data) == report["exceptions_sha256"]


def test_missing_rows_or_empty_cells_fail_while_bom_and_crlf_are_supported():
    encoded = b"\xef\xbb\xbf" + KEY.replace(b"\n", b"\r\n")
    assert score(KEY, encoded)[0]["metrics"]["correct"] == 3
    assert score(KEY, HEAD)[0]["metrics"]["missing_answers"] == 3
    incomplete = HEAD + b"q001,escalate,source-2\nq002,,\nq003,notify,\n"
    metrics = score(KEY, incomplete)[0]["metrics"]
    assert metrics["missing_answers"] == 1 and metrics["wrong_citation"] == 2


@pytest.mark.parametrize(
    ("reference", "answers"),
    [
        (HEAD, HEAD),
        (KEY, b"\xff"),
        (KEY, HEAD + b"x,notify,y\n"),
        (KEY, KEY + b"q001,escalate,\n"),
        (KEY + b"q001,escalate,\n", KEY),
        (HEAD + b"q001,notify,\n", KEY),
        (HEAD + b"q001,escalate,x\n", KEY),
        (KEY, HEAD + b"q001,,citation\n"),
        (KEY, HEAD + b"q001,=formula,source\n"),
        (KEY, HEAD + b"q001,take,@cell\n"),
        (KEY, HEAD + b"q002,notify,foo,other\n"),
        (KEY.replace(b"case_id", b"subject"), KEY),
        (KEY, KEY.replace(b"notify", b"access account")),
        (KEY, KEY.replace(b"source-11", b"a" * 65)),
    ],
)
def test_refuse_bad_keys_unrecognized_cases_and_non_identifiers(reference, answers):
    with pytest.raises(ValueError):
        score(reference, answers)


def test_largest_permitted_batch_has_a_recheckable_exception_file(tmp_path):
    key = HEAD + b"".join(f"{i:064},{'k' * 64},{'x' * 64}\n".encode() for i in range(MAX_CASES))
    answers = key.replace(b"k" * 64, b"a" * 64)
    item = capture("boundary", key, answers, tmp_path / "big", origin="provided")
    assert item["metrics"]["wrong_action"] == MAX_CASES
    from rain_atlas.review.contract import read_receipt

    assert read_receipt(tmp_path / "big") == item
    with pytest.raises(ValueError, match="4096"):
        score(key + b"extra,escalate,\n", HEAD)


def test_cli_reference_pinning_and_exit_status(tmp_path, capsys):
    key, bad, good = examples()
    reference, answers = tmp_path / "key.csv", tmp_path / "labels.csv"
    reference.write_bytes(key)
    args = [
        "review",
        "audit",
        "--reference",
        str(reference),
        "--answers",
        str(answers),
        "--subject",
        "external-23",
        "--expect-reference",
    ]
    for i, (data, expected, status) in enumerate(
        ((good, "bad-pin", 2), (bad, sha256_bytes(key), 1), (good, sha256_bytes(key), 0))
    ):
        answers.write_bytes(data)
        root = tmp_path / str(i)
        assert main([*args, expected, "--out", str(root)]) == status
        if status == 2:
            assert not root.exists()
            continue
        result = json.loads(capsys.readouterr().out)
        assert result["reference_sha256"] == expected
        assert result["cases"] == 12 and result["correct"] == (8 if status else 12)
        decision, _ = verify(root / "review", pin=result["ledger_head"], evidence=[root / "private"])
        assert decision["sources"][0]["origin"] == "provided"
    with pytest.raises(ValueError, match="independent"):
        audit(out=tmp_path / "copied", subject="misconfigured", reference=reference, answers=reference)


@pytest.mark.parametrize("filename", ["reference.csv", "input.csv", "exceptions.csv", "details.json"])
def test_raw_replay_detects_edits_even_when_summary_still_verifies(tmp_path, filename):
    root = tmp_path / "trial"
    (_, pin), _ = trial(root)
    report, private = root / "support-01/review", root / "support-01/private"
    path = private / filename
    path.write_bytes(
        path.read_bytes().replace(b"bulletin-4", b"bulletin-9")
        + (b" " if filename == "details.json" else b"")
    )
    assert verify(report, pin=pin)[0]["status"] == "HOLD"
    with pytest.raises(ValueError):
        verify(report, pin=pin, evidence=[private])


def test_capture_replay_recomputes_metrics_instead_of_trusting_rehashed_counts(tmp_path):
    from rain_atlas.canonical import canonical_bytes
    from rain_atlas.review.contract import read_receipt

    key, bad, _ = examples()
    item = capture("build", key, bad, tmp_path / "source", origin="provided")
    directory = tmp_path / "source"
    item["metrics"]["correct"] += 1
    item["metrics"]["missing_answers"] = 0
    data = json.loads((directory / "details.json").read_bytes())
    data["metrics"] = item["metrics"]
    body = canonical_bytes(data) + b"\n"
    (directory / "details.json").write_bytes(body)
    item["details_sha256"] = sha256_bytes(body)
    (directory / "receipt.json").write_bytes(canonical_bytes(item))
    with pytest.raises(ValueError, match="case replay"):
        read_receipt(directory)


def test_action_replay_refuses_a_relaxed_policy_or_different_key(tmp_path):
    key, bad, _ = examples()
    item = capture("build", key, bad, tmp_path / "source", origin="provided")
    policy, targets = specification(item)
    policy["requirements"]["atlas.actions/v1"]["checks"]["missed_escalations"]["limit"] = 1
    with pytest.raises(ValueError, match="fixed targets"):
        evaluate("build", policy, targets, [item], basis="action-test")
    paths = []
    for n, data in enumerate((key, key.replace(b"bulletin-4", b"bulletin-9"))):
        reference = tmp_path / f"reference{n}.csv"
        reference.write_bytes(data)
        answers = tmp_path / "answers.csv"
        answers.write_bytes(bad)
        root = tmp_path / f"run{n}"
        audit(subject=f"v{n}", reference=reference, answers=answers, out=root)
        paths.append(root / "review")
    with pytest.raises(ValueError, match="same policy"):
        compare(*paths, tmp_path / "index.html")
