"""File-only controls and cross-language parity for the local preview."""

import base64
import hashlib
import json
import random
import re
import shutil
import subprocess
from importlib.resources import files

import pytest

from rain_atlas.cli import main
from rain_atlas.review.actions import examples, score
from rain_atlas.review.desk import render_desk


def test_desk_is_standalone_and_its_csp_covers_exact_inline_bytes(tmp_path):
    page = render_desk()
    output = tmp_path / "offline" / "preview.html"
    assert main(["review", "desk", "--out", str(output)]) == 0
    assert main(["review", "desk", "--out", str(output)]) == 2
    assert output.read_bytes() == page == render_desk()
    assert b"connect-src 'none'" in page and b"default-src 'none'" in page
    for tag in (b"script", b"style"):
        (body,) = re.findall(b"<" + tag + b">(.*?)</" + tag + b">", page, re.DOTALL)
        digest = base64.b64encode(hashlib.sha256(body).digest())
        assert tag + b"-src 'sha256-" + digest + b"'" in page
    assert not any(name in page for name in (b"innerHTML", b"localStorage", b"fetch(", b"XMLHttpRequest"))


@pytest.mark.skipif(not shutil.which("node"), reason="Node required for browser scorer parity")
def test_browser_and_cli_agree_on_examples_missing_malformed_and_shuffled_cases():
    source = files("rain_atlas.review").joinpath("preview.js").read_text(encoding="utf-8")
    key, bad, good = examples()
    pairs = [
        (key, bad),
        (key, good),
        (key, b"\xef\xbb\xbf" + good.replace(b"\n", b"\r\n")),
        (key, bad + b"ticket-03,escalate,\n"),
        (key, b"case_id,decision,evidence\n"),
        (key, bad + b"unseen,escalate,\n"),
        (key, key.replace(b"bulletin-4", b"=formula")),
        (key, key.replace(b"send_update", b'"send_update"')),
        (key, key.replace(b"send_update", b"send update")),
        (key, b"case_id,action,evidence_id\n"),
        (key, key.replace(b"ticket-02,escalate,", b"ticket-02,,")),
        (key, key.replace(b"ticket-01,send_update", b"ticket-01,escalate")),
    ]
    # Generalize across keys, scrambled rows and disjoint error classes.
    rng = random.Random(124)
    header = "case_id,action,evidence_id\n"
    for n in range(1, 51):
        reference = []
        answers = []
        for index in range(n):
            correct = rng.choice(["reply,id2", "escalate,", "refund,id5"])
            reference.append(f"case-{index},{correct}\n")
            if rng.random() > 0.12:
                answer = rng.choice([correct, "reply,id2", "escalate,", "cancel,id5", "refund,", ","])
                answers.append(f"case-{index},{answer}\n")
        rng.shuffle(answers)
        pairs.append(((header + "".join(reference)).encode(), (header + "".join(answers)).encode()))
    expected = []
    for reference_bytes, answer_bytes in pairs:
        try:
            data, exceptions = score(reference_bytes, answer_bytes)
            expected.append([data["metrics"], exceptions.decode()])
        except ValueError:
            expected.append(None)
    driver = """
const pairs = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
console.log(JSON.stringify(pairs.map(([a,b]) => {
  try {
    const res = compareActions(a,b);
    return [res.metrics,res.exceptions];
  } catch { return null; }
})));"""
    result = subprocess.run(
        ["node", "-e", source + "\n" + driver],
        input=json.dumps([(r.decode(), a.decode()) for r, a in pairs]),
        capture_output=True,
        check=True,
        text=True,
        timeout=60,
    )
    assert json.loads(result.stdout) == expected
