# Complementary scientific memory (exploratory pilot)

Inspired by McClelland, McNaughton and O'Reilly, *Why There Are Complementary
Learning Systems in the Hippocampus and Neocortex* (1995),
[paper](https://stanford.edu/~jlmcc/papers/McCMcNaughtonOReilly95.pdf).

A rapid record of individual events and a slowly updated representation of
shared structure have different jobs. We test the engineering analogy, not
a model of the human brain. The existing ScientificMemory, central v1/v2
results, autonomous-research policy and evidence archive remain unchanged.

## Try it

```sh
uv run atlas rain consolidation --root atlas-data/consolidation
uv run atlas ledger verify atlas-data/consolidation/ledger
```

Use a new output directory for each run. The JSON report summarizes all arms;
the ledger retains a content-addressed dataset per regime/arm with every
mission's observations, prior, model weights, replay digest list, contradiction,
decision and hidden simulator label (for scoring only). The learner itself
never receives the label. Nothing calls a model API, sends data, or changes
production research policy. This is an opt-in synthetic pilot.

## Protocol, fixed before the full local run

The same oscillator surrogate and fresh evidence thresholds as central v2 are
used. Each of 60 independent programs per regime contains 32 missions: eight
randomly selected four-bit contexts presented twice, then eight genuinely
unseen contexts alternating with old contexts. A hidden random feature and
polarity determine the simulated model in stationary worlds. Shifted worlds
reverse polarity at mission 16. Unstructured worlds assign independent random
labels to contexts, a negative control for transferable structure. Each arm
gets the same task sequence and noise seeds.

- **Verified memory** uses exact-context prior observations and the existing
  v2 fresh confirmation/quarantine rule. Single-context parity is tested.
- **Complementary memory** preserves the same fast store and adds a small
  linear predictor. Only when an exact-context memory is absent can it suggest
  a bounded transfer prior. Fresh, concordant evidence is still required.
- **Focused-only** uses the same architecture and number of gradient updates
  but trains on the latest eligible episode rather than interleaving older
  distinct contexts.
- **No-memory** decides only from current observations.

Each episode is recorded immediately, including inconclusive and contradicted
ones. After a mission, the slow learner takes eight normalized gradient steps
at rate 0.12 on the most recent eligible distinct contexts within the last 16
episodes (latest-only control repeats the latest). Training targets are clipped
signed fresh log Bayes factors, not pooled conclusions. A prior requires at
least three distinct eligible contexts; predictions smaller than 0.5 are
withheld and others capped at ±4 nats. Fresh evidence ≥3 nats against an active
prior invalidates it for that mission and removes older exact-context episodes
from active recall/replay, but leaves their records intact. Fresh evidence
≥5 nats can decide independently. Slow model weights may still retain stale
information: confirmation is essential.

The design and hash are written first to the ledger. This is a locally fixed,
exploratory protocol, not an externally registered confirmatory experiment.
The four comparisons are in the report, using paired resampling over programs,
not missions; false/undecided rates also use a conservative bounded-difference
interval so zero errors cannot imply zero risk. Unresolved stays unresolved.
Success on the easy synthetic rule is not evidence for performance on real
apparatus, arbitrary experiments, or LLM training. The slow predictor has no
calibrated probabilistic interpretation; adding its bounded score to fresh
evidence is a tested heuristic. Future work needs a separately sealed holdout
with more complex and recurring changes, noise misspecification, and checks
against genuinely simpler transfer baselines.
