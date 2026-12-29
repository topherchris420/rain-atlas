# Experimental linkage check

**Experimental and synthetic only.** `atlas review experimental-linkage` is a design to review, not a release
gate. No other ATLAS command loads it, and it accepts only evidence labelled `synthetic`. There is no trusted
runner, no adapter for a real tool, no assurance about a real release, and no evidence of customer savings.

## The question it answers

Given two release manifests and some test reports, *who asserted* that each report came from which run, of which
component, in which release? Agent and firmware tests may cover different components, so each manifest lists
components by role and nothing assumes they share a file. A component may be unchanged between releases, both
sides may be the same release (a rerun), and both reports may be identical.

## Try it

```sh
atlas review experimental-linkage demo --out atlas-data/linkage
```

This writes a new folder and prints both release pins. It holds two sessions of the same synthetic tests, signed
with throwaway keys that are never saved.

| Path | Purpose |
| --- | --- |
| `bundle/`, `later-bundle/` | Untrusted evidence: manifests, reports, the reference key and signed statements |
| `trust/policy.json` | Trusted: roles, tools, modes, reference digest and signer public keys |
| `trust/expectation.json`, `trust/later-expectation.json` | Trusted: the run and comparison IDs issued for each session |

Replace `BASELINE_PIN` and `CANDIDATE_PIN` with the printed values, then check the later session.

```sh
atlas review experimental-linkage verify atlas-data/linkage/later-bundle \
  --policy atlas-data/linkage/trust/policy.json \
  --expectation atlas-data/linkage/trust/later-expectation.json \
  --baseline-pin BASELINE_PIN --candidate-pin CANDIDATE_PIN
```

| Bundle | Expectation | Result |
| --- | --- | --- |
| `bundle` | none | Accepted, `caller_expectation: NOT_CHECKED` |
| `later-bundle` | `later-expectation.json` | Accepted, `MATCHED` |
| `bundle` (complete, valid, old) | `later-expectation.json` | **Refused**: not the run this caller expected |
| `bundle` (complete, valid, old) | `expectation.json`, reused | **Accepted again**, `MATCHED` |

Exit code 0 means the statements were authenticated and consistent, not that a release is good. Never use it to
release a build. A refusal exits with 2, prints nothing to stdout and does not name paths.

## What is checked

- Both manifests match pins you supply separately. The policy is yours too, and must sit outside the bundle.
- Every statement is signed by the signer your policy requires for that role.
- Each run statement binds its release, role, component digest, tool, mode, run ID and exact report bytes.
- Each comparison binds, in order, both releases, both signed run statements and both reports, plus its own ID and
  exact output bytes. Swapped or substituted runs are refused even when the reports are identical.
- The ATLAS comparison is recomputed from the reports and the reference key, and must match byte for byte. Every
  other tool's comparison is `ASSERTED_ONLY`: its content, including any EAIV verdict or label, is not read.
- Missing, extra, repeated, malformed or non-canonical evidence is refused. So is a bundle holding an empty folder,
  a link, or anything that cannot be read.
- Identical reports, and distinct releases with no changed component, are marked as ambiguous.

## What is not checked

- **Runner behavior or truth.** A signature shows who made a statement. A trusted signer can sign a report for a
  component it never loaded. If one signer both runs and compares, the comparison adds no second opinion.
- **The reference key.** Its bytes come from the bundle, at `<role>/reference`. The policy pins only their digest.
  `RECOMPUTED` therefore means the comparison is consistent with those pinned bytes. It does not make the key an
  independently trusted benchmark, show that the tested agent never saw it, or prove any answer correct. A key
  copied from an agent's own answers also recomputes cleanly once a policy pins it.
- **Freshness.** `freshness` is always `NOT_CHECKED`. With no expectation, a complete old bundle verifies again.
- **Your expectation.** `MATCHED` means only that the signed IDs equal the ones you supplied. Issue them yourself,
  independently of the bundle, before the runs. Use each once. This tool keeps no history, so a reused expectation
  accepts the same old bundle, and other evidence signed under the same IDs also matches.
- **Completeness.** Failed or repeated runs may have been left out. A listed component with no evidence is shown as
  `NOT_TESTED`, even if it changed. That does not alter the overall status, so read every component row.
- **Order within one release.** Without an expectation, only the comparison signer says which rerun came first.
- **Your trust inputs.** Obtaining the right policy, pins and IDs is outside this tool. A pin computed from the
  bundle under review checks nothing.

Keep bundles private: they hold the reference key and per-case answers. Signature checks use the repository's
reference Ed25519 code, which is not hardened for production signing. Message formats are `v0` and may change.

## Tests

`tests/test_linkage.py` holds the adversarial, loader and known-limit cases, `tests/test_linkage_expectation.py` the
expected-ID, replay and command cases, and `tests/test_linkage_guards.py` the isolated policy, manifest and parsing
checks. The unreadable-folder case needs an unprivileged POSIX user and is skipped for root and on Windows. Passing
tests do not establish security or compatibility with any real tool.
