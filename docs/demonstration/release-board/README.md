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
The release policy explicitly models that acceptance follows the four matrix tests. A passing downstream
check is insufficient when a prerequisite is not confirmed; cycles, undeclared dependencies and repeated
prerequisites are rejected. The board does not infer missing inputs, propose physical work or apply changes.
Only the declared checks are evaluated. Its JSON always records authorization as not evaluated. The output is not a GitHub branch-protection decision, current
approval, biological validation, or a substitute for independently verifying the source capture.

## Public-description study

This uses [REA](https://github.com/morluto/rea) as a behavior-first research method,
not as a probe against NOS. The public sources describe intended capabilities, not
implementation details or independently verified performance.

| Public description | Lab interpretation | What the pilot verifies |
| --- | --- | --- |
| [One record across teams](https://www.thenuclearcompany.com/company) | Link each check to the work and revision it applies to | A run from a different head or base cannot supply a pass |
| [Surface constraints before work proceeds](https://www.thenuclearcompany.com/posts/palantir-and-the-nuclear-company-partner-to-launch-platform-to-rapidly-scale-nuclear-deployment) | Show unmet prerequisites and preserve unknowns | Acceptance cannot substitute for a missing matrix job; invalid dependency graphs are rejected |
| [Carry lessons across builds](https://www.thenuclearcompany.com/operate) | Pair a computed before/after check delta with a curated lesson | The replay shows which six check states changed and the handoff rule for regenerated evidence |

The supplied sketch motivated the use of an immutable check rule and the separation of evidence
evaluation from authorization. No private software was inspected, and nothing here is designed for
physical operations or regulatory sign-off.

## Work-package planner

The planning adaptation keeps the supplied sketch's work packages, evidence gates, alternatives,
and change requests, but scopes them to lab releases:

```sh
uv run atlas observatory release-plan docs/demonstration/release-board/pr-30.json --snapshot 1
uv run atlas observatory release-plan docs/demonstration/release-board/pr-30.json --snapshot 2
```

The commands print local work packages and their advisory state; no candidate is started.
The second snapshot reports green CI but leaves the separate manual review unknown.
For Python callers, `ReleasePlanner` can apply a local replacement only from the current plan
revision and with independent reviewers attesting to the same exact proposal. Reviewer identity
is a trusted host input, not authenticated by the example. Rejected changes leave the plan
unchanged. Successful changes invalidate old completion receipts. The in-memory audit links
each decision to its predecessor; it is neither a durable store nor proof of an author's identity.
