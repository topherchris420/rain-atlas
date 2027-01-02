# Proof Room · ATLAS evidence review

Proof Room lets a visitor explore two deductions and two counterexamples.
ATLAS can independently recheck a session export against those **four fixed
educational exercises**, preserving the difference between a wrong attempt and
an inaccurate report about that attempt. This is a small part of the offline
reviewer, not ATLAS Audit, the scientific workbench, or any deployment pipeline.

## Try the reviewer

Use this source checkout and Python 3.11+ (standard library only):

```sh
python scripts/build_review.py --out atlas-data/atlas.pyz
python -I atlas-data/atlas.pyz review proof-room docs/proof-room-example.json --out atlas-data/proof-review.html
```

Open the resulting HTML from your device. The fictional example covers all
11 answer choices (including wrong ones), so some checks fail while every
record agrees. This is an example of the original workshop's export format,
not a user session or an educational assessment. The example does not require
an installed scientific runtime or an account.

For your own session, use **Export evidence (JSON)** in Proof Room and substitute
its downloaded filename. Choose a new output file every time. This command uses
the exact bytes of your local file and makes no network requests. The static
HTML contains only fixed exercise text, known selections, reported Booleans,
locally derived traces and discrepancy fields. Imported free text, arbitrary
paths and timestamps are not included. Retain the original privately if needed;
review the report before sharing. This is not an encrypted archive.

## What the comparison means

A row records the selected option, whether the browser claimed the check passed,
and the result recalculated by ATLAS. The local implementation independently
reorders fixed terms, applies implication, evaluates Boolean implication or
checks a finite witness. It also compares the reported claim, trace and
interpretation against the fixed exercise's expected result. It does not execute
supplied formulas or traces. A correct *report* of a failed check is agreement,
not a proven theorem or a successful attempt.

The record digest identifies the exact bytes inspected. It cannot prove who
created them, the source application version, time, completeness, originality
or integrity before the review. Save it separately if another reviewer should
check the same bytes. The report is not signed and does not create a ledger or
an approval. This command **does not evaluate Lean proofs**, OpenAI manuscripts,
physical measurements or any scientific conclusion. It does not connect to
ATLAS Audit RC2 or any release gate.

The only recognized format is `proof-room-0.1.0` (original source commit
`d8b995dfedcc0ff7801019dc9f6d3eb41751a679`, with the compatible contract maintained
here). Files are limited to 128 KiB of UTF-8 JSON and 128 attempts; exact field
sets, valid ISO UTC timestamp strings and known choices are required. Duplicate
fields, malformed JSON, other exercise identifiers or formats, symlinks and
nonregular files are refused. An imported timestamp is checked only for shape,
not trust or chronology. Extra rows cannot become a release claim.

- Exit **0**: all supplied records agree with fixed local replay, even when some
  attempts failed.
- Exit **1**: one or more records disagree; the private HTML records the issue.
- Exit **2**: malformed or unsupported evidence, or a failed file operation;
  do not use the report if creation did not finish.

Never use this return code or report as a release gate, authentication decision,
scientific validation, or an educational score. It is for human interpretation.
