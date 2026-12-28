"""Regenerate the six controls from trusted, locally installed producer checkouts.

This developer integration test executes code from the specified directory.
The "atlas review" commands never execute producer code.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from rain_atlas.review.store import demo, verify

SOURCES = {
    "circle": ("circle", ["tools/check_clock.py"], ["drift", "steady"]),
    "drr": ("dynamic-resonance-rooting", ["-m", "drr_framework.delay_review"], ["slip", "steady"]),
    "twin": (
        "lop-nur-twin",
        ["scripts/run-ts.mjs", "scripts/evidence-challenge.ts"],
        ["overclaim", "careful"],
    ),
}


def generate(repos: Path, out: Path) -> None:
    """Launch fixed commands, passing no paths or arguments from data."""
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    captures = out / "captures"
    for index, subject in enumerate(("bench-01", "bench-02")):
        for name, (checkout, command, modes) in SOURCES.items():
            repo = repos / checkout
            if not repo.is_dir() or repo.is_symlink():
                raise ValueError(f"expected trusted directory {repo}")
            executable = "node"
            if name != "twin":
                interpreter = "Scripts/python.exe" if sys.platform == "win32" else "bin/python"
                executable = str(repo / ".venv" / interpreter)
            env = {**os.environ, "PYTHONNOUSERSITE": "1", "OPENBLAS_NUM_THREADS": "1"}
            env.pop("PYTHONPATH", None)
            limits = {
                "circle": ["--max-drift-ppm", "500", "--max-missing-ticks", "0"],
                "drr": ["--max-delay-us", "3000"],
                "twin": [],
            }
            invocation = [executable, *command, "--demo", modes[index], "--subject", subject, *limits[name]]
            for target in ("--out", "--verify"):
                result = subprocess.run(
                    [*invocation, target, str(captures / subject / name)],
                    cwd=repo,
                    env=env,
                    timeout=120,
                )
                # Each producer must hold the failing control on both passes.
                if result.returncode != int(index == 0):
                    raise ValueError(f"unexpected {name} {target} exit {result.returncode} on {subject}")

    reviews = out / "reviews"
    results = demo(reviews, captures=captures)
    if [row["status"] for row, _ in results] != ["HOLD", "READY_FOR_REVIEW"]:
        raise ValueError("unexpected control verdicts")
    for decision, head in results:
        subject = decision["subject"]
        evidence = [captures / subject / name for name in SOURCES]
        verify(reviews / subject, pin=head, evidence=evidence)
        print(subject, decision["status"], head)
    print(reviews / "index.html")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repos", type=Path, required=True, help="parent of the three trusted checkouts")
    parser.add_argument("--out", type=Path, required=True, help="new private directory")
    args = parser.parse_args()
    generate(args.repos.resolve(), args.out.absolute())
