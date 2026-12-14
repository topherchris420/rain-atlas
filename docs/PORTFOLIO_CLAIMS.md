# Portfolio claims check

Each Vers3Dynamics repository publishes numbers in its README and research
notes. Some repositories already bind those numbers to their own archived
evidence and check the binding in CI. Nothing checked them across the lab: a
reader had to trust each repository's own checker, and a repository with no
checker had nothing at all. `atlas claims verify` is that cross-check.

```sh
# Check every repository at its pinned commit and compare with the committed ledger
uv run atlas claims verify --fetch ~/.cache/atlas-portfolio --check

# Use clones you already have (one directory per repository name)
uv run atlas claims verify --checkouts ~/src --check

# See what moving every pin to the current default branch would change
uv run atlas claims verify --fetch ~/.cache/atlas-portfolio --heads
```

`--write` regenerates [`portfolio/LEDGER.md`](../portfolio/LEDGER.md) and
`portfolio/ledger.json`. The command exits non-zero when any claim is drifted
or broken, when a pinned commit cannot be read, or, with `--check`, when the
committed ledger is stale.

## What it reads

[`portfolio/manifest.json`](../portfolio/manifest.json) lists each repository
with a full 40-character commit pin. ATLAS reads files only with
`git show <commit>:<path>`, so it sees the stored bytes of that commit, never a
working tree, and it runs none of the repository's code.

| Repository | Claims ATLAS reads | What ATLAS can establish |
|---|---|---|
| TRIAD | `docs/claims-ledger.json` | Recomputes each number from the cited artifact with an independent port of TRIAD's display rules, and requires the README to quote it |
| Quantum Noise Profiler | [`portfolio/claims/quantum-noise-profiler.json`](../portfolio/claims/quantum-noise-profiler.json), kept by ATLAS | Verifies the `ibm_fez` pilot record against QNP's own `results/MANIFEST.sha256`, recounts each README number from the raw per-series results, cross-checks the totals the record stores, and requires the README to say it |
| lop-nur-twin | `docs/claims/bindings.json` | Requires each bound sentence to be present, hashes every cited record and checks the evidence digest; the numbers themselves come from the twin's TypeScript, which ATLAS does not run |
| Nocturne | none | Abstains: its evidence ladder is prose with no bindings to records |
| dynamic-resonance-rooting | none | Abstains: its README claims are guarded by its own tests, which ATLAS does not run |

## Verdicts

- **RECOMPUTED:** ATLAS recomputed the number from the archived record and
  found it, as displayed, in the prose.
- **ANCHORED:** the sentence is present and every record it cites matches its
  recorded hash, but the number was computed by the repository's own code.
  This is weaker than recomputed: it shows the sentence still points at
  untouched evidence, not that the number follows from it.
- **DRIFTED:** the evidence and the prose disagree. Either the number no
  longer follows from the record, a stored total no longer matches ATLAS's
  recount, or the prose no longer says it.
- **BROKEN:** a cited record is missing, unreadable or does not match its
  recorded hash.
- **UNCHECKABLE:** ATLAS abstains and records why, for example a twin value
  derived from a source file rather than an archived record.

## First result

At the pins in the manifest (December 2026), ATLAS finds 175 claims: 55
recomputed (49 in TRIAD, 6 in QNP), 115 anchored and 5 uncheckable in
lop-nur-twin, and none drifted or broken. TRIAD's own checker also reports 49
recomputed claims, so two independent implementations agree.

## The QNP claims file

QNP has no claims file of its own, so ATLAS keeps one. It is written in a small
format, `vers3dynamics-claims-1`, that any repository could adopt:

- `records` names archived records, optionally selected from a JSON Lines file
  and verified against the repository's own hash manifest;
- each claim gives the sentence as a template, the values that fill it (a JSON
  pointer, a count of items meeting conditions, a size, or a single distinct
  field), and stored totals the recount must `agree` with;
- the rendered sentence must appear in the named document after whitespace is
  collapsed.

The 0.01 thresholds in the QNP file are the preregistered alphas written in
the pilot record's own criteria. The word "Five" is an explicit mapping from 5,
not a guess.

## What it does not do

- It checks transcription and provenance, not science. A correctly quoted
  number can still come from a flawed or underpowered study.
- It cannot see claims nobody bound. A sentence with a number and no binding is
  invisible to it; so are claims in images, notebooks and web pages.
- ANCHORED twin claims rest on the twin's own computation. ATLAS would need to
  run TypeScript to recompute them, and it does not.
- The QNP claims were written by ATLAS against the README as it stands, so
  they pass by construction today. Their value is in catching later drift:
  a changed record, a changed README sentence or a changed stored total.
- Pins make CI reproducible but also mean drift appears only when someone runs
  `--heads` or moves a pin. There is no scheduled heads check yet.
- ATLAS does not yet check its own README claims, and the open QNP and TRIAD
  pull requests that add hardware drift forecasts and their refused
  certification are not covered until they merge and the pins move.
- Reading by `git show` trusts the git object store; a fetched commit is
  identified by its hash, which is SHA-1 in today's GitHub repositories.
