"""Two reduced exports yield the same review routes as the trusted snapshot on each date."""

from __future__ import annotations

import base64
import hashlib
import json
import random
import re
import shutil
import subprocess
import sys
from datetime import date, timedelta

import pytest
from conftest import REPO

from rain_atlas.cli import main
from rain_atlas.guard import catalog, coverage, example
from rain_atlas.guard.coverage import _csv, _outputs

TICKETS, BULLETINS = (s.encode() for s in catalog.samples())


def test_rates_can_mask_lost_and_replaced_sources():
    result = catalog.project(TICKETS, BULLETINS, day=example.DAY)
    summary = result["summary"]
    assert summary["basis"] == "projection"
    assert (summary["cases"], summary["sources"], summary["review_updates"]) == (24, 13, 12)
    assert summary["outlook"] == {
        "as_of": "2026-01-22",
        "review_updates": 11,
        "lost": 8,
        "gained": 7,
        "replaced": 3,
    }
    changes = {item["case_id"]: item for item in result["changes"]}
    assert len(changes) == 18
    assert changes["case-001"]["next_coverage"] == "no_current"
    assert changes["case-008"]["next_coverage"] == "multiple"
    assert changes["case-009"]["next_evidence_id"] == "track-34"
    assert changes["case-016"]["change"] == "replaced"
    assert changes["case-016"]["next_evidence_id"] == "status-07"
    assert not {"case-022", "case-023", "case-024"} & changes.keys()


def test_daily_rows_retain_both_an_expiry_gap_and_a_temporary_conflict():
    result = catalog.project(TICKETS, BULLETINS, day=example.DAY)
    assert len(result["daily"]) == 8 * 24
    assert result["summary"]["week"]["interrupted"] == 4
    affected = {row["case_id"] for row in result["daily"] if row["interrupted"] == "yes"}
    assert affected == {"case-016", "case-017", "case-018", "case-021"}
    rows = [r for r in result["daily"] if r["case_id"] == "case-016"]
    assert [r["coverage"] for r in rows] == ["unique"] * 5 + ["no_current", "unique", "unique"]
    assert rows[5]["as_of"] == "2026-01-20" and rows[5]["evidence_id"] == ""
    rows = [r for r in result["daily"] if r["case_id"] == "case-021"]
    assert rows[0]["evidence_id"] == rows[-1]["evidence_id"] == "renewal-4"
    assert [(r["as_of"], r["eligible"]) for r in rows if r["coverage"] == "multiple"] == [
        ("2026-01-17", 2),
        ("2026-01-18", 2),
    ]
    assert not any(r["case_id"] == "case-021" for r in result["changes"])
    # Making a replacement immediately effective is continuous coverage.
    fixed = BULLETINS.replace(b"2026-01-21", b"2026-01-20").replace(
        b"renewals,approved,2026-01-17", b"renewals,revoked,2026-01-17"
    )
    clean = catalog.project(TICKETS, fixed, day=example.DAY)
    assert clean["summary"]["week"]["interrupted"] == 0
    assert clean["summary"]["outlook"] == result["summary"]["outlook"]
    assert clean["changes"] == result["changes"]


def test_minimal_exports_match_the_policy_without_recipient_template_or_message():
    ctx, _ = example.fixtures()
    tickets = _csv(ctx["cases"], tuple(catalog.TICKETS.split()))
    bulletins = _csv(ctx["sources"], tuple(catalog.BULLETINS.split()))
    for offset in range(-20, 25):
        day = example.DAY + timedelta(days=offset)
        ctx["as_of"] = str(day)
        result = catalog.project(tickets, bulletins, day=day)
        expected = coverage(ctx, day=day)
        assert result["items"] == expected["items"]
        assert result["summary"]["coverage"] == expected["summary"]["coverage"]
        for step in range(8):
            when = day + timedelta(days=step)
            ctx["as_of"] = str(when)
            actual = [r for r in result["daily"] if r["as_of"] == str(when)]
            full = coverage(ctx, day=when)
            assert result["summary"]["week"]["by_day"][str(when)] == full["summary"]["coverage"]
            for a, b in zip(actual, full["items"], strict=True):
                assert all(a[k] == b[k] for k in ("case_id", "coverage", "eligible", "evidence_id"))
            if step == 7:
                assert result["summary"]["outlook"]["review_updates"] == full["summary"]["review_updates"]


def test_projection_accepts_quoted_identifiers_crlf_bom_and_leap_days():
    tickets = b'\xef\xbb\xbf"case_id",topic,state\r\n"00001",zone,"open"\r\n'
    records = b"evidence_id,topic,status,valid_from,valid_through\nref,zone,approved,2028-02-29,2028-02-29"
    data = catalog.project(tickets, records, day=date(2028, 2, 29))
    assert data["items"][0]["case_id"] == "00001"
    assert data["items"][0]["evidence_id"] == "ref"
    assert data["summary"]["outlook"]["as_of"] == "2028-03-07"
    assert data["summary"]["outlook"]["lost"] == 1
    with pytest.raises(ValueError):
        catalog.project(tickets, records, day=date.max)


INVALID = [
    (TICKETS.replace(b"case-001", b"=formula"), BULLETINS),
    (TICKETS.replace(b"topic,state", b"topic,state,email"), BULLETINS),
    (TICKETS.replace(b"case-001", b"case-002"), BULLETINS),
    (TICKETS.replace(b"open", b"active"), BULLETINS),
    (TICKETS.replace(b"open", b""), BULLETINS),
    (TICKETS.replace(b"open", b"open,missing"), BULLETINS),
    (TICKETS + b"\n", BULLETINS),
    (TICKETS.replace(b"refunds", b"a" * 65), BULLETINS),
    (TICKETS, BULLETINS.replace(b"approved", b"valid")),
    (TICKETS, BULLETINS.replace(b"refund-19", b"reset-09")),
    (TICKETS, BULLETINS.replace(b"2026-03-31", b"2026-02-29")),
    (TICKETS, BULLETINS.replace(b"2026-01-01", b"20260101")),
    (TICKETS, BULLETINS.replace(b"2026-01-01", b"2026-12-01")),
    (TICKETS, BULLETINS.replace(b"approved", b"appr\noved")),
    (TICKETS, BULLETINS.replace(b"refunds", b'"refund""s"')),
    (TICKETS, b"evidence_id,topic,status,valid_from,valid_through\n"),
]


@pytest.mark.parametrize("tickets,bulletins", INVALID)
def test_invalid_export_refused(tickets, bulletins):
    with pytest.raises(ValueError):
        catalog.project(tickets, bulletins, day=example.DAY)


def test_maximum_size_and_empty_or_invalid_files():
    batch = b"case_id,topic,state\n" + b"".join(f"id-{i},topic,open\n".encode() for i in range(2048))
    sources = b"evidence_id,topic,status,valid_from,valid_through\n" + b"".join(
        f"b-{i},topic,approved,2026-01-01,2026-12-31\n".encode() for i in range(2048)
    )
    report = catalog.project(batch, sources, day=example.DAY)
    assert report["summary"]["coverage"]["multiple"] == 2048
    assert len(report["daily"]) == 16384
    assert report["summary"]["week"]["interrupted"] == 0
    assert not report["changes"]
    for raw in (batch + b"one-more,topic,open\n", b"", b"\xff", b"X" * (2**21 + 1), b"x" * 401 + b"\nrow"):
        with pytest.raises(ValueError):
            catalog.project(raw, sources, day=example.DAY)


def test_cli_does_not_overwrite_files_or_mix_snapshots(tmp_path, capsys):
    files = [tmp_path / name for name in ("tickets.csv", "bulletins.csv", "private")]
    tickets, records, out = map(str, files)
    args = ["guard", "project", "--tickets", tickets, "--bulletins", records, "--out", out]
    files[0].write_bytes(TICKETS)
    files[1].write_bytes(BULLETINS + b"bad\n")
    assert main([*args, "--as-of", str(example.DAY)]) == 2 and not files[2].exists()
    files[1].write_bytes(BULLETINS)
    assert main([*args, "--as-of", "20260115"]) == 2 and not files[2].exists()
    assert main([*args, "--as-of", str(example.DAY)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["tickets_sha256"] == "sha256:" + hashlib.sha256(TICKETS).hexdigest()
    assert set(result["files"]) == {"routes.csv", "changes.csv", "cases.csv", "coverage.json", "daily.csv"}
    for name, digest in result["files"].items():
        body = (files[2] / name).read_bytes()
        assert digest == "sha256:" + hashlib.sha256(body).hexdigest()
        if name == "coverage.json":
            assert b"refunds" not in body and b"case-001" not in body and b"track-34" not in body
    assert main([*args, "--as-of", str(example.DAY)]) == 2
    assert main(["guard", "screen", "--context", tickets, "--requests", records, "--out", out + "x"]) == 2


def test_portable_catalog_is_reproducible_and_contains_only_fictional_data(tmp_path):
    app = str(tmp_path / "atlas.pyz")
    subprocess.run([sys.executable, "-IS", str(REPO / "scripts/build_review.py"), "--out", app], check=True)
    out = tmp_path / "desk" / "index.html"
    subprocess.run(
        [sys.executable, "-IS", app, "guard", "catalog", "--out", str(out)], cwd=tmp_path, check=True
    )
    page = out.read_bytes()
    assert main(["guard", "catalog", "--out", str(out)]) == 2
    assert page == catalog.render_catalog() == out.read_bytes()
    for tag in (b"script", b"style"):
        (code,) = re.findall(b"<" + tag + b">(.*?)</" + tag + b">", page, re.DOTALL)
        digest = base64.b64encode(hashlib.sha256(code).digest())
        assert tag + b"-src 'sha256-" + digest + b"'" in page
    assert b"connect-src 'none'" in page
    assert not any(
        token in page
        for token in [b"innerHTML", b"localStorage", b"fetch(", b"XMLHttpRequest", b"recipient_id"]
    )


@pytest.mark.skipif(not shutil.which("node"), reason="Node required to compare both implementations")
def test_browser_projection_and_downloads_match_python_across_calendar_edges_and_orders(tmp_path):
    rng = random.Random(1543)
    dataset = [(TICKETS, BULLETINS, example.DAY)]
    for start in (date(1, 1, 1), date(1999, 12, 29), date(2024, 2, 24), date(9999, 12, 24)):
        for n in range(1, 15):
            rows = [f"Case-{i},area-{rng.randrange(n)},open" for i in range(n * 2)]
            rows.extend(["a,constructor,closed", 'b,area-0,"escalate"', "Z,constructor,open"])
            refs = ["old,constructor,approved,0001-01-01,9999-12-31"]
            for i in range(n * 3):
                first = start + timedelta(days=rng.randint(0, 5))
                last = start + timedelta(days=rng.randint(5, 7))
                flag = "revoked" if i % 4 == 0 else "approved"
                refs.append(f"bulletin-{i},area-{rng.randrange(n)},{flag},{first},{last}")
            rng.shuffle(rows)
            rng.shuffle(refs)
            a = "case_id,topic,state\r\n" + "\r\n".join(rows)
            b = "evidence_id,topic,status,valid_from,valid_through\n" + "\n".join(refs)
            dataset.append((a.encode(), b.encode(), start))
    dataset.extend((a, b, example.DAY) for a, b in INVALID)
    expected = []
    for a, b, day in dataset:
        try:
            data = catalog.project(a, b, day=day)
        except ValueError:
            expected.append(None)
        else:
            result = _outputs(data)
            expected.append(
                [
                    data["summary"],
                    result["cases.csv"].decode(),
                    result["routes.csv"].decode(),
                    _csv(data["changes"], catalog.CHANGES).decode(),
                    _csv(data["daily"], catalog.DAILY).decode(),
                ]
            )
    js = catalog._projection_script()
    assert js.encode() in catalog.render_catalog()
    driver = """
const dataset = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
console.log(JSON.stringify(dataset.map(([t,b,day]) => {
  try {
    const x = projectCatalog(parseCatalog(t,"tickets"), parseCatalog(b,"bulletins"), day);
    return [x.summary, catalogCSV(config.cases,x.items),
            catalogCSV(["case_id","action","evidence_id"],x.items), catalogCSV(config.changes,x.changes),
            catalogCSV(config.daily,x.daily)];
  } catch { return null; }
})));"""
    script = tmp_path / "check.cjs"
    script.write_text(js + driver, encoding="utf-8")
    check = subprocess.run(
        ["node", str(script)],
        input=json.dumps([(t.decode(), b.decode(), str(day)) for t, b, day in dataset]).encode(),
        capture_output=True,
        check=True,
        timeout=60,
    )
    assert json.loads(check.stdout) == expected
