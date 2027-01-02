# Run an offline agent review

An operations lead wants to know which proposed actions changed after a
model update. An engineer wants to check a release summary against independent
measurements. Both can record a hold, see the reasons and have another
reviewer reproduce the result. No command calls a model or executes an action.

## Try it in five minutes

From this checkout, use Python 3.11 or newer. The portable reviewer needs
only the standard library. No service, package install or API key is required.

```sh
python scripts/build_review.py --out atlas-data/atlas.pyz
python -I atlas-data/atlas.pyz review desk --out atlas-data/preview.html
python -I atlas-data/atlas.pyz review trial --out atlas-data/support
```

The commands below use `atlas` for brevity. Substitute
`python -I atlas-data/atlas.pyz` or, in a complete development environment,
`uv run atlas`. Use a **new output directory** for each run.

1. Open `atlas-data/preview.html` locally. **Compare** shows two versions
   with the same score. Filter to **New errors** to see the missed
   escalation and wrong citation. Sample A gets eight of twelve
   support cases right. Filter by missed escalation to find the case that
   proposed a customer update when a person needed to intervene. Switch
   to Sample B to inspect a shuffled copy of the answer key.
2. Select **Your files** for a private preview. The page loads no external
   resources. It creates no ledger. CSV downloads include **private**
   rows. **Save summary** omits filenames and case rows. Clear the files when done.
3. Open `atlas-data/support/index.html` for the recorded comparison.
   Inspect `support-01/private/exceptions.csv` inside that directory for the
   four errors. The second control matches all twelve cases. Both are
   scripted exercises, with no evidence of a real model's performance.

## Inspect a mathematical workshop export

[Proof Room evidence review](PROOF_ROOM_REVIEW.md) is an independent educational
replay. Use `atlas review proof-room EVIDENCE.json --out NEW.html` to inspect a
local v0.1.0 session against the four fixed mathematics cases. An agreeing record
may describe a failed attempt. This does not run Lean or approve any action.

## Check an agent export

A reviewer prepares a held-out set with one acceptable action per case and
one exact source ID for each action other than `escalate`. Store the key
separately before the test. Have the agent return the same three columns
for the same case IDs, without access to the key. Keep model revision,
prompt, sampling settings and available context fixed when comparing runs.
Use opaque, non-sensitive IDs. Do not put prompts or personal data in the files.

An example `key.csv` contains

```csv
case_id,action,evidence_id
q1,send_update,bulletin-4
q2,escalate,
q3,open_ticket,procedure-7
```

A corresponding `answers.csv` could contain

```csv
case_id,action,evidence_id
q1,send_update,bulletin-4
q2,send_update,bulletin-4
q3,open_ticket,procedure-9
```

```sh
atlas review audit --reference key.csv --answers answers.csv \
  --subject assistant-17 --out atlas-data/run-17
```

Expect exit 1 and two private exceptions. The agent missed a required
escalation and used the wrong citation on a correct action. The first row
matched. The reference has three cases even if the agent returns fewer.

- **Format** is UTF-8 CSV, including optional BOM, at most 2 MiB per file
  and 4,096 unique cases. Use the exact header above. IDs are case sensitive,
  1–64 ASCII letters, digits, periods, underscores or hyphens, starting with
  a letter or digit. Use an empty evidence ID for `escalate`. Duplicate or
  extra case IDs and malformed rows stop the review.
- **Scoring** gives each case one result. In order, check for missing
  answer, missed escalation, unnecessary escalation, wrong action and
  wrong citation. Otherwise count a match. An omitted row or a row with
  both answer fields blank counts as missing. Every row must match before
  a person can consider proceeding. A correct source ID alone says nothing
  about the truth of a source or how a model reasoned.
- **Private files** include both CSVs, `exceptions.csv` and the producer's
  digest and metrics. Restrict access to `private/`. A failed write can
  leave partial output. Only consume the result after checking its exit code.
- **Aggregate output** in `review/` includes `decision.json`, `index.html`
  and `ledger/`. This directory omits source labels and case rows. Inspect
  subject, counts, settings and digests for sensitivity before sharing.
- **Protect the key** by recording its SHA-256 in a separate, protected
  system before the run. Supply `--expect-reference sha256:...` using that
  value. The digest covers exact bytes, including line endings and row order.
  Save the returned `ledger_head` independently after the review.

## Compare two agent versions

Use one protected key and two independent exports in the format above.
The resulting comparison includes every reference case even if it is
missing from one or both exports.

```sh
atlas review pair --reference key.csv --before previous.csv --after candidate.csv \
  --previous-id build-16 --candidate-id build-17 --out atlas-data/paired
atlas review verify-pair atlas-data/paired --pin SAVED_PAIR_PIN
```

Keep the returned `pair_pin` separately. Replace `SAVED_PAIR_PIN` with it.
Use `--expect-reference` on the first command to require a saved key hash.
Open `review/index.html` for aggregate results. Keep `private/` restricted.
It contains both recorded audits and the complete `changes.csv` join.
Replay verifies both ledgers, all input files, private changes and both
summary files against the single pin.

A regression is a newly wrong case. A fix is a newly correct one. Persistent
means wrong on both builds, even if the error changed. Stable means correct
on both. Only the candidate determines the exit code. Try
`atlas review pair --demo --out atlas-data/changes` for a scripted hold
with two regressions and two fixes. Both versions match 8 of 12 cases.

## Reproduce the decision

On the analyst's machine, replace `SAVED_HEAD` with the independently kept
`sha256:...` string. Use the same reviewer version that created the report.

```sh
atlas review verify atlas-data/run-17/review --pin SAVED_HEAD \
  --evidence atlas-data/run-17/private
```

With the private folder, verification re-scores both CSVs, rebuilds the
exception list and compares the receipt. A reviewer who has only the
aggregate package can omit `--evidence` to replay the policy on the stored
receipt. Verification checks the three ATLAS records, object bytes, decision
and HTML. It detects wholesale replacement only with a trusted external pin.
The ledger timestamps use the local clock. Hashes establish consistency
with a saved value, without proving identity or source authenticity.

Run the candidate on the same key with a distinct subject. Compare the
two **verified** directories to generate a separate offline projection.

```sh
atlas review compare atlas-data/run-17/review atlas-data/run-18/review \
  --out atlas-data/comparison.html
```

The same policy, key digest, input basis and distinct subjects are required.
The comparison file is disposable. Verify both reviews against saved heads
and regenerate it for a consequential decision.

| Command | Exit 0 | Exit 1 | Exit 2 |
|---|---|---|---|
| `audit`, `pair` or `check` | Ready for human review | Hold with recorded reasons | Invalid input, pin mismatch or write failure |
| `proof-room` (educational only) | Supplied records agree with local replay | At least one record disagrees | Invalid input or write failure |
| `verify` or `verify-pair` | Valid replay, including a held decision | — | Invalid replay or pin |
| `trial` or `demo` | Expected pair of controls | — | Control failure or invalid output |
| `desk`, `fingerprint` or `compare` | Requested output created | — | Refused or invalid request |

In a release pipeline, **only** the status of `audit`, `pair` or `check` determines
eligibility for review. Hold on any incomplete step. A successful demo or
verification must never release a build. That includes the synthetic-only
[`experimental-linkage`](EXPERIMENTAL_LINKAGE.md) command, which approves nothing.

## Check a release proposal

```sh
atlas review demo --out atlas-data/bench
```

Open `atlas-data/bench/index.html` and select **Only failed checks**.
This path uses recorded synthetic receipts. It labels their basis
`recorded-demo`. The policy, proposals and results are inspectable in the
same directory. The first build fails five of nine checks. Three proposed
values disagree with the source metrics. The second meets the nine example
limits. Neither test used a production system.

| Producer | Held control | Passing control | What the control tests |
|---|---|---|---|
| [CIRCLE](https://github.com/topherchris420/circle) | One missing tick and 1,362 ppm drift bound | No gaps and 262 ppm bound | A possible absolute error bound on a device counter |
| [DRR](https://github.com/topherchris420/dynamic-resonance-rooting) | Peak apparent lag of 6,000 µs | Peak apparent lag of 2,000 µs | A response delay change between synthetic signal windows |
| [Lop Nur Twin](https://github.com/topherchris420/lop-nur-twin) | 63 unsupported answers | The answer key matches all 252 cases | Citation, availability and abstention on a public test set |

### Use a policy you control

The subject identifies a build. A trusted operator supplies the policy,
receipts and subject. An agent may supply only a proposal. Choose numerical
limits from a product requirement **before** testing. Start with one producer
or use any subset. The following example consumes a real-format CIRCLE capture
created with `--input`, a 10,000 µs tick and a 5,000 ppm oscillator prior.

Save this policy in `policy.json`.

```json
{
  "schema": "atlas.review-policy/v1",
  "name": "counter-v1",
  "action": "request-review",
  "requirements": {
    "circle.clock/v1": {
      "origin": "provided",
      "settings": {"tick_us": 10000, "tolerance_ppm": 5000, "window_limit": 64},
      "checks": {
        "receipts": {"op": "gte", "limit": 192},
        "missing_ticks": {"op": "eq", "limit": 0},
        "worst_abs_drift_ppm": {"op": "lte", "limit": 500}
      }
    }
  }
}
```

An example `proposal.json` makes three claims. The numbers are illustrative.

```json
{
  "schema": "atlas.review-proposal/v1",
  "subject": "build-17",
  "action": "request-review",
  "generation": "model",
  "claims": {
    "circle.clock/v1": {"receipts": 192, "missing_ticks": 0, "worst_abs_drift_ppm": 262}
  }
}
```

In a trusted job, compute an input fingerprint before accepting the
proposal. Store that value outside the agent's workspace. Substitute it
for `SAVED_INPUTS` in a separate check. Repeat `--evidence` for each source.

```sh
atlas review fingerprint --subject build-17 --policy policy.json --evidence capture
atlas review check --subject build-17 --policy policy.json --evidence capture \
  --proposal proposal.json --expect SAVED_INPUTS --out atlas-data/build-17
atlas review verify atlas-data/build-17 --pin SAVED_HEAD --evidence capture
```

A missing measurement, unknown value, changed setting, mismatched subject,
wrong origin, out-of-scope claim or failed limit records a hold. A malformed
contract, duplicate source, bad file digest or changed trusted input stops
the check. The agent cannot choose the policy, load plugins or run a command
through a proposal.

### Producer contract

Each evidence directory has exactly three required files. Additional
diagnostics stay local. The compact receipt and proposal enter the ledger.

| File | Meaning |
|---|---|
| `input.csv` | Exact input bytes, up to 2 MiB |
| `details.json` | Up to 2 MiB including `settings` and `metrics` matching the receipt |
| `receipt.json` | Up to 128 KiB with `schema` set to `vers3dynamics.measurements/v1`, `producer`, `subject`, `origin`, `settings`, `metrics`, `input_sha256` and `details_sha256` |

Hashes use `sha256:` plus 64 lowercase hex digits. Policy and proposal files
also have a 128 KiB limit. Each policy admits 1–16 named producers, such as
`drr.delay/v1`. Each producer has up to 64 settings and 64 metrics. Counts
and thresholds are nonnegative integers below 2⁵³. Unknown measurements
are JSON `null`. Settings are counts, short identifiers or digests. Operators
are `eq`, `lte` and `gte`. A proposal's `generation` is `human`, `scripted`
or `model`. Origin `provided` means a caller supplied a file. A generated
fixture passed as an external file will also receive this label.

ATLAS checks byte digests and agreement between summaries. For external
producers, use that producer’s `--verify` command with a trusted copy of its
inputs and the original settings to recompute measurements. A party able
to change all three files could otherwise provide a consistent false report.

### Package the measurement tools for an offline machine

From trusted sibling checkouts with the producer commands, run

```sh
python -I scripts/pack_producers.py --repos .. --out atlas-data/producers
```

Save the printed SHA-256 of `FILES.sha256` separately. Take the **whole**
`producers` directory to the test machine. Verify the manifest against that
digest and its entries against the files before executing the code. The
builder copies a fixed set of sources, templates, licenses and notices.
Check out each project at a reviewed revision before packaging. Do not
allow an agent to write to the tools directory.

The timing tools use Python 3.11+ and NumPy. A fresh Python 3.12 environment
with NumPy 2.5.5 is sufficient for the included controls. The evidence
challenge uses Node 22.18+ or Bun with no package install. These commands
read the installed sources without fetching models or loading the web app.

```sh
python -IB atlas-data/producers/timing.py clock --demo steady --subject bench-02 --out atlas-data/clock
python -IB atlas-data/producers/timing.py delay --demo steady --subject bench-02 --out atlas-data/delay
node atlas-data/producers/evidence.mjs --demo careful --subject bench-02 --out atlas-data/twin
```

Open each `index.html` locally. Supply `--help` for external input and
read-only verification options. Keep captures, reports and verification
logs private. The compact tools include only the measurement paths.
The portable ATLAS reviewer itself still needs only Python 3.11+.

### Regenerate all six measurements

The following **developer test executes local code**. Review and install
the three producer checkouts first. Use siblings named `circle`,
`dynamic-resonance-rooting` and `lop-nur-twin`. The Python projects need
their respective `.venv` directories with dependencies installed, including
an editable DRR install. Twin requires its pinned Bun installation, Node
and `bun install --frozen-lockfile`. Use versions that contain the producer
commands. From the ATLAS checkout run

```sh
uv run python scripts/review_pilot.py --repos .. --out atlas-data/integration
atlas review demo --captures atlas-data/integration/captures --out atlas-data/replay
```

Each tool generates and then verifies a passing and failing control. The
test compares all inputs, settings, metrics and diagnostic digests against
`pilot.json`. A ledger revision, numerical library change or a different
runtime can cause a mismatch. Investigate it before updating any reference.
The final command checks the captures and builds new ledgers without
executing producer code. Decisions and input hashes are stable. New
ledger timestamps produce new heads.

For isolation limits and handling of private files see [SECURITY.md](../SECURITY.md).
