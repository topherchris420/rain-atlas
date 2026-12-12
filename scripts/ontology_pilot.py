"""Build an optional offline index of the published ATLAS synchronization demo."""

import argparse
import csv
import hashlib
import io
import json
import math
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "docs/demonstration/summary.json"
SOURCE_REV = "52fe5331352abf543d966f392deb53374f5754b0"
SOURCE_SHA256 = "596f8f187b56005d201295a31f8f971e8a77a36d46a755039e1862360dc1ab82"
ENGINE_REV = "e4c69a7e466f44643c89ba9fac4d21e98277798a"
SCHEMA = ROOT / "docs/ontology-pilot/synchronization.schema.json"
STUDY = "atlas.synchronization/v1"
COUNTS = {"supported": 5, "unresolved": 10, "contradicted": 15}
AXES = ("coupling", "diffusion", "phase_lag")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def project(source: bytes) -> tuple[str, dict, dict]:
    data = json.loads(source)
    if data["protocol"] != STUDY:
        raise ValueError("unexpected demonstration protocol")
    table = io.StringIO()
    writer = csv.writer(table, lineterminator="\n")
    writer.writerow(("name", "verdict", *AXES, "study"))
    expected, locations = {}, {}
    for i, row in enumerate(data["findings"]):
        key = row["claim"]
        axes = {axis: row["condition"][axis] for axis in AXES}
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", key) or key in expected:
            raise ValueError("invalid or duplicate source claim ID")
        if row["verdict"] not in COUNTS or any(not math.isfinite(num) for num in axes.values()):
            raise ValueError("unknown verdict or non-finite condition value")
        props = {"name": key, "verdict": row["verdict"], **axes}
        expected[key] = props
        locations[key] = {"json_pointer": f"/findings/{i}", "verdict_record": row["verdict_record"]}
        writer.writerow((*props.values(), STUDY))
    if Counter(row["verdict"] for row in expected.values()) != COUNTS:
        raise ValueError("published verdict totals changed")
    return table.getvalue(), expected, locations


def check_provenance(item: dict, table: str, *markers: str, row_quote: bool = False) -> None:
    for entry in item.get("provenance", []):
        start, end = entry.get("char_start"), entry.get("char_end")
        if (
            type(start) is int
            and type(end) is int
            and 0 <= start < end <= len(table)
            and entry.get("verified") is True
        ):
            evidence = entry.get("evidence")
            if not isinstance(evidence, str) or not all(marker in evidence for marker in markers):
                continue
            # Upstream v0.1 anchors condition entities to the name cell but
            # attaches a longer, same-row quote. Check both against the CSV.
            span_end = start + len(evidence)
            if evidence == table[start:end] or (
                row_quote
                and table[start:end] == markers[0]
                and evidence == table[start:span_end]
                and "\n" not in evidence
            ):
                return
    raise ValueError("missing or invalid projected-CSV provenance")


def checked_facts(graph: dict, table: str, expected: dict, locations: dict) -> list[dict]:
    meta = graph["meta"]
    if (
        meta["schema_mode"] != "strict"
        or meta.get("ai_calls") != 0
        or meta.get("partial")
        or meta.get("warnings")
        or graph.get("held")
        or graph.get("proposed_extensions")
    ):
        raise ValueError("expected a complete strict extraction with zero model calls or warnings")
    ids, facts, study_id = {}, {}, None
    for item in graph["entities"]:
        props = item["properties"]
        key, ident = props["name"], item["id"]
        if ident in ids:
            raise ValueError("duplicate graph ID")
        ids[ident] = key
        check_provenance(item, table, key, row_quote=item["type"] == "SimulatedCondition")
        if item["type"] == "Study":
            if study_id is not None or props != {"name": STUDY}:
                raise ValueError("unexpected Study entity")
            study_id = ident
        elif item["type"] == "SimulatedCondition" and key in expected and key not in facts:
            ref = expected[key]
            if props != ref:
                raise ValueError(f"extracted fields differ from the published summary: {key}")
            facts[key] = {**props, **locations[key]}
        else:
            raise ValueError("unexpected entity or duplicate condition")
    if set(facts) != set(expected) or study_id is None:
        raise ValueError("missing published conditions or Study")
    linked = set()
    for relation in graph["relations"]:
        key = ids.get(relation["source_id"])
        if (
            relation["type"] != "RECORDED_IN"
            or relation["target_id"] != study_id
            or key not in facts
            or key in linked
        ):
            raise ValueError("unexpected, missing, or duplicate relationship")
        check_provenance(relation, table, key, STUDY)
        linked.add(key)
    if linked != set(expected):
        raise ValueError("not every condition is linked to the study")
    return [facts[key] for key in sorted(facts)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--engine", type=Path, required=True, help="absolute path to a trusted, pinned binary"
    )
    args = parser.parse_args()
    engine = args.engine.resolve(strict=True)
    source = (ROOT / SOURCE).read_bytes()
    if digest(source) != SOURCE_SHA256:
        raise ValueError("public source does not match the pinned snapshot")
    table, expected, locations = project(source)
    schema = SCHEMA.read_bytes()
    with tempfile.TemporaryDirectory(prefix="atlas-ontology-") as tmp:
        path = Path(tmp) / "recorded-conditions.csv"
        path.write_bytes(table.encode())
        run = subprocess.run(
            [str(engine), "extract", str(path), "--offline", "--mode", "strict", "--schema", str(SCHEMA)],
            cwd=tmp,
            env={"HOME": tmp, "USERPROFILE": tmp, "PATH": str(engine.parent)},
            capture_output=True,
            timeout=30,
            check=True,
            encoding="utf-8",
        )
    graph = json.loads(run.stdout)
    facts = checked_facts(graph, table, expected, locations)
    record = {
        "schema": "atlas.ontology-index-pilot/v1",
        "scope": "Recorded synthetic experiment; extracted labels, not independent scientific evidence.",
        "source": {
            "url": f"https://github.com/topherchris420/rain-atlas/blob/{SOURCE_REV}/{SOURCE}",
            "sha256": digest(source),
        },
        "engine": {"tested_source_revision": ENGINE_REV, "binary_sha256": digest(engine.read_bytes())},
        "schema_sha256": digest(schema),
        "projected_csv_sha256": digest(table.encode()),
        "model_calls": graph["meta"]["ai_calls"],
        "study": STUDY,
        "verdict_counts": COUNTS,
        "relation": "RECORDED_IN",
        "conditions": facts,
    }
    print(json.dumps(record, indent=2, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as error:
        print(f"ontology pilot withheld output: {error}", file=sys.stderr)
        raise SystemExit(1) from None
