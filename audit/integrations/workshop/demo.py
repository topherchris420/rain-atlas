"""Render the bundled unrelated synthetic fixtures into a new local preview."""
import argparse
from pathlib import Path
import preview

parser = argparse.ArgumentParser(description="Render the bundled synthetic review demo")
parser.add_argument("output", help="New HTML file; must not exist")
args = parser.parse_args()
fixtures = Path(__file__).resolve().parent / "fixtures"
raise SystemExit(preview.main(["--synthetic-demo", "--", str(fixtures / "atlas-synthetic-paired.csv"), str(fixtures / "eaiv-synthetic-comparison.json"), args.output]))
