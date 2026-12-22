# Release evidence replay

Revisit the exact revisions of [R.A.I.N. ATLAS PR #30](https://github.com/topherchris420/rain-atlas/pull/30):
the first pin update was blocked by stale generated ledgers, then the corrected revision passed all nine
declared CI jobs. Six Lop Nur claims remain uncheckable. The generated board is local and read-only.

```sh
uv sync --locked
uv run atlas observatory release-board docs/demonstration/release-board/pr-30.json --out atlas-data/release-board
```

Open `atlas-data/release-board/index.html` in a browser. Switch **Recorded revision** to replay the
failure. `release-board.json` contains the same projected checks and verdicts as the HTML. For an existing
research ledger, use `atlas observatory export <ledger> --out <new-directory> --release-evidence <file>`
to add the same board as an Observatory tab.

## What the input means

`pr-30.json` is a curated, versioned capture of the two historical GitHub Actions runs, not a signed
receipt. It records the PR head and base for each run, the declared check checklist, the job results and
IDs, both evidence pins, and the uncheckable claims from the final committed portfolio ledger. It does
not include logs, account credentials, raw research records, or live requests. Source links on the
board are explicit and only open when clicked.

The Python backend compares full revisions against the recorded PR workflow. A required job failure
blocks the release; a missing, stale, unfinished, duplicate, or skipped check cannot establish a pass.
Only the declared checks are evaluated. The output is not a GitHub branch-protection decision, current
approval, biological validation, or a substitute for independently verifying the source capture.
