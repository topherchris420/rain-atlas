"""Assemble the optional offline producers from trusted sibling checkouts.

Only the files named here are copied. This builder never runs checkout code.
The resulting tools execute code from all three projects. Review those
revisions independently, then verify the package before running any command.
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

CLOCK = (
    "LICENSE",
    "tools/check_clock.py",
    "models/acquisition/__init__.py",
    "models/acquisition/clock.py",
    "models/acquisition/clock_review.py",
    "models/acquisition/clock_report.py",
    "models/acquisition/clock_report.html",
)
DELAY = (
    "LICENSE",
    "src/drr_framework/_spectral.py",
    "src/drr_framework/circular_surrogates.py",
    "src/drr_framework/whitening.py",
    "src/drr_framework/rooting.py",
    "src/drr_framework/modules.py",
    "src/drr_framework/delay_review.py",
    "src/drr_framework/delay_report.py",
    "src/drr_framework/delay_report.html",
)
EVIDENCE = (
    "LICENSE",
    "NOTICE",
    "scripts/ts-hooks.mjs",
    "scripts/evidence-challenge.ts",
    "scripts/challenge/bench.ts",
    "scripts/challenge/read.ts",
    "scripts/challenge/report.ts",
    "scripts/challenge/report.html",
    "scripts/challenge/screen.ts",
    "src/lib/canonicalJson.ts",
    "src/lib/evidence.ts",
    "src/lib/evidenceAvailability.ts",
    "src/lib/evidenceValidation.ts",
    "src/lib/layout.ts",
    "src/lib/siteData.ts",
    "src/lib/uncertainty.ts",
)
SOURCES = {
    "circle": CLOCK,
    "dynamic-resonance-rooting": DELAY,
    "lop-nur-twin": EVIDENCE,
}

TIMING = '''"""Use Python 3.11+ with NumPy. Run with python -IB timing.py clock|delay --help."""
from pathlib import Path
import sys

root = Path(__file__).resolve().parent
if sys.argv[1:2] == ["clock"]:
    sys.path.insert(0, str(root / "circle"))
    from tools.check_clock import main
elif sys.argv[1:2] == ["delay"]:
    sys.path.insert(0, str(root / "dynamic-resonance-rooting/src"))
    from drr_framework.delay_review import main
else:
    print("Expected clock or delay followed by measurement options.", file=sys.stderr)
    raise SystemExit(2)

raise SystemExit(main(sys.argv[2:]))
'''
TWIN = """// Node 22.18+ or Bun, no dependencies or build step.
import "./lop-nur-twin/scripts/ts-hooks.mjs";
await import("./lop-nur-twin/scripts/evidence-challenge.ts");
"""


def collect(repos: Path) -> dict[str, bytes]:
    repos = repos.resolve(strict=True)
    result = {
        "timing.py": TIMING.encode(),
        "evidence.mjs": TWIN.encode(),
        "lop-nur-twin/package.json": b'{"private":true,"type":"module"}\n',
        "circle/models/__init__.py": b"",
        "circle/tools/__init__.py": b"",
        # Bypass the research package initializer and its extra optional modules.
        "dynamic-resonance-rooting/src/drr_framework/__init__.py": b"",
    }
    for project, names in SOURCES.items():
        for name in names:
            path = repos / project / name
            if path.resolve(strict=True) != path or not path.is_file():
                raise ValueError(f"expected a regular checkout file at {path}")
            result[f"{project}/{name}"] = path.read_bytes()
    return result


def package(repos: Path, out: Path) -> str:
    contents = collect(repos)
    manifest = "".join(
        f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in sorted(contents.items())
    ).encode()
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name, data in [*contents.items(), ("FILES.sha256", manifest)]:
        dest = out / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("xb") as stream:
            stream.write(data)
    return "sha256:" + hashlib.sha256(manifest).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repos", type=Path, required=True, help="parent of three trusted checkouts")
    parser.add_argument("--out", type=Path, required=True, help="new private output directory")
    args = parser.parse_args()
    try:
        print(package(args.repos, args.out))
    except (ValueError, OSError) as exc:
        parser.exit(2, f"Packaging failed. {exc}\n")
