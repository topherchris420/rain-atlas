"""Offline, review-only bridge between EAIV comparison and ATLAS paired exports."""
import argparse
import csv
import hashlib
import io
import json
import math
import sys

LIMIT = 2_000_000
HEADER = ["case_id", "expected_action", "expected_evidence", "previous_action",
          "previous_evidence", "previous_finding", "candidate_action",
          "candidate_evidence", "candidate_finding", "change"]
MOVEMENTS = {"regression", "fixed", "persistent", "stable"}

def read_bounded(path):
    with open(path, "rb") as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError("input exceeds 2 MB")
    return data

def digest(data):
    return hashlib.sha256(data).hexdigest()

def short_string(value, label):
    if not isinstance(value, str) or not value or len(value) > 256:
        raise ValueError(f"invalid {label}")
    if any(ord(char) < 32 for char in value):
        raise ValueError(f"invalid {label}")
    return value

def atlas_rows(raw):
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    if reader.fieldnames != HEADER:
        raise ValueError("unexpected ATLAS paired header")
    rows, seen = [], set()
    for row in reader:
        if len(seen) >= 4096 or None in row or None in row.values():
            raise ValueError("malformed or oversized paired export")
        case = short_string(row["case_id"], "case_id")
        if case in seen or row["change"] not in MOVEMENTS:
            raise ValueError("duplicate case or unknown change")
        seen.add(case)
        rows.append(row)
    if not rows:
        raise ValueError("empty ATLAS paired export")
    return rows

def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result

def reject_constant(value):
    raise ValueError("non-finite JSON number")

def finite_float(value):
    number = float(value)
    mantissa = value.lower().split("e", 1)[0]
    if not math.isfinite(number) or (number == 0.0 and any(c in "123456789" for c in mantissa)):
        raise ValueError("JSON number out of range")
    return number

def eaiv_summary(raw):
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_pairs, parse_constant=reject_constant, parse_float=finite_float)
    if not isinstance(data, dict) or not isinstance(data.get("compatibility"), dict):
        raise ValueError("invalid EAIV comparison")
    if not isinstance(data.get("passed"), bool) or not isinstance(data.get("changes"), list):
        raise ValueError("invalid EAIV passed or changes")
    if not isinstance(data.get("issues"), list) or not all(k in data for k in ("baseline", "current")):
        raise ValueError("missing EAIV comparison fields")

    level = data["compatibility"].get("level")
    if level not in ("comparable", "caveated", "incomparable"):
        raise ValueError("unknown compatibility level")
    return data, level

def workshop(atlas_raw, eaiv_raw):
    try:
        rows = atlas_rows(atlas_raw)
    except (ValueError, csv.Error, RecursionError) as exc:
        raise ValueError(f"ATLAS paired CSV: {exc}") from exc
    try:
        data, level = eaiv_summary(eaiv_raw)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"EAIV comparison JSON: {exc}") from exc

    counts = {m: sum(r["change"] == m for r in rows) for m in sorted(MOVEMENTS)}
    return {
        "format": "review-workshop-v0",
        "scope": "Review only. No approval, gate change or release decision.",
        "binding": "Build relationship between these files is unverified.",
        "integrity": "Hashes identify bytes; they do not authenticate inputs.",
        "sha256": {"atlas_paired": digest(atlas_raw), "eaiv_comparison": digest(eaiv_raw)},
        "witness": {"atlas_counts": counts, "atlas_cases": rows, "eaiv": data},
        "skeptic": [
            f"Reported EAIV comparability: {level}. What evidence could challenge it?",
            f"Reported ATLAS regressions: {counts['regression']}. Inspect affected cases.",
            "Who verified the sources? What remains simulated or missing?",
        ],
        "inventor": [
            "What small repeatable experiment could resolve a disagreement?",
            "What fallback could be tested without relaxing the gate?",
        ],
    }

def main():
    parser = argparse.ArgumentParser(description="Offline review workshop")
    parser.add_argument("paired", help="ATLAS paired CSV")
    parser.add_argument("comparison", help="EAIV comparison JSON")
    args = parser.parse_args()
    try:
        report = workshop(read_bounded(args.paired), read_bounded(args.comparison))
        print(json.dumps(report, indent=2, ensure_ascii=True, allow_nan=False))
    except (OSError, ValueError, csv.Error, RecursionError) as exc:
        print(f"workshop: {exc}", file=sys.stderr)
        return 2
    return 0

if __name__ == "__main__":
    sys.exit(main())
