"""Build the Python 3.11+ offline reviewer with no installed packages.

Run from a trusted checkout. The explicit allowlist omits plugins, models, working
data and the general ATLAS command dispatcher. Invoke as python atlas.pyz review ...
"""

from __future__ import annotations

import argparse
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    "__init__.py",
    "blackglass/__init__.py",
    "blackglass/signing/__init__.py",
    "blackglass/signing/ed25519_ref.py",
    "canonical.py",
    "guard/__init__.py",
    "guard/calls.py",
    "guard/capture.py",
    "guard/catalog.py",
    "guard/catalog.html",
    "guard/catalog.css",
    "guard/catalog.js",
    "guard/projection.js",
    "guard/cli.py",
    "guard/coverage.py",
    "guard/example.py",
    "guard/files.py",
    "guard/policy.py",
    "guard/register.py",
    "guard/queue.css",
    "guard/queue.html",
    "guard/queue.js",
    "ledger/__init__.py",
    "ledger/records.py",
    "ledger/store.py",
    "review/__init__.py",
    "review/actions.py",
    "review/cli.py",
    "review/contract.py",
    "review/desk.css",
    "review/desk.html",
    "review/desk.js",
    "review/desk.py",
    "review/linkage.py",
    "review/linkage_example.py",
    "review/paired.py",
    "review/pilot.json",
    "review/policy.py",
    "review/preview.js",
    "review/proof_room.py",
    "review/report.py",
    "review/report.css",
    "review/store.py",
)
ENTRY = b"""import argparse
from rain_atlas.guard.cli import register as register_guard
from rain_atlas.review.cli import register

parser = argparse.ArgumentParser(prog="atlas")
sub = parser.add_subparsers(required=True)
register(sub)
register_guard(sub)
args = parser.parse_args()
raise SystemExit(args.func(args))
"""


def build(output: Path) -> None:
    items = {"__main__.py": ENTRY, "LICENSE": (ROOT / "LICENSE").read_bytes()}
    for name in FILES:
        path = ROOT / "src" / "rain_atlas" / name
        if path.is_symlink():
            raise ValueError(f"unexpected link at {name}")
        items[f"rain_atlas/{name}"] = path.read_bytes()
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "x") as archive:
        for path, data in sorted(items.items()):
            # Fixed metadata and stored bytes keep the package reproducible.
            info = zipfile.ZipInfo(path)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="new .pyz file")
    build(parser.parse_args().out)
