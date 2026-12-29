"""Exploratory controlled comparison of fast memory and contextual replay."""

from __future__ import annotations

import itertools
import json
import random
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..canonical import sha256_json
from ..fileio import atomic_write
from ..ledger.store import Ledger
from ..memory.consolidation import (
    LEARNING_RATE,
    MIN_CONTEXTS,
    MIN_PRIOR,
    PRIOR_CAP,
    REPLAY_STEPS,
    REPLAY_WINDOW,
    ComplementaryMemory,
    Episode,
)
from ..research.stats import PairedBootstrap, three_valued
from ..simulation import Scenario, ServiceTwin
from .experiment import (
    BUDGET_PER_MISSION,
    CONFIRMATION_NATS,
    DECISION_NATS,
    GRID,
    OBSERVATION_SIGMA,
    REPLICATES,
    VERIFIED,
    _decision,
    _model_for,
    _seed,
)
from .models import DAMPED, LINEAR, CandidateModels, Observation
from .policies import AdaptiveSelector

PROTOCOL = "rain-complementary-memory/pilot-v1"
SEED = 20261223
PROGRAMS = 60
REGIMES = ("stationary", "shifted", "unstructured")
ARMS = ("verified-memory", "complementary", "focused-only", "no-memory")
MISSIONS = 32


@dataclass(frozen=True)
class Task:
    context: tuple[int, ...]
    truth: str
    seed: int
    novel: bool


def make_tasks(regime: str, program: int, seed: int) -> list[Task]:
    """Hidden context law drawn per program, shared across all arms."""
    if regime not in REGIMES:
        raise ValueError("unknown regime")
    rng = random.Random(_seed(seed, regime, program, "world"))
    contexts = list(itertools.product((-1, 1), repeat=4))
    rng.shuffle(contexts)
    train, novel = contexts[:8], contexts[8:]
    feature = rng.randrange(4)
    polarity = rng.choice((-1, 1))
    random_law = {x: rng.choice((-1, 1)) for x in contexts}
    order = train + train + list(itertools.chain.from_iterable(zip(novel, train, strict=True)))
    tasks = []
    seen = set()
    for i, context in enumerate(order):
        sign = random_law[context] if regime == "unstructured" else polarity * context[feature]
        if regime == "shifted" and i >= 16:
            sign = -sign
        tasks.append(
            Task(
                context,
                LINEAR if sign > 0 else DAMPED,
                _seed(seed, regime, program, i),
                i >= 16 and context not in seen,
            )
        )
        seen.add(context)
    return tasks


def run_program(tasks: list[Task], arm: str) -> list[dict]:
    if arm not in ARMS:
        raise ValueError("unknown arm")
    memory = ComplementaryMemory(4, replay=arm != "focused-only")
    models = CandidateModels(
        observation_sigma=OBSERVATION_SIGMA, replicates=REPLICATES, decision_log_bayes=DECISION_NATS
    )
    rows = []
    for mission, task in enumerate(tasks):
        fast = memory.fast(task.context) if arm != "no-memory" else ()
        # Same pooled raw-evidence rule as central v2 for an exact context.
        prior = models.log_bayes_factor([o for e in fast for o in e.observations])
        source = "fast" if fast else "none"
        if not fast and arm in ("complementary", "focused-only"):
            prior = memory.prior(task.context)
            source = "slow" if prior else "none"
        initial_prior = prior
        weights_before = memory.weights
        twin = ServiceTwin(Scenario(task.seed, task.truth, {"observation_sigma": OBSERVATION_SIGMA}))
        selector = AdaptiveSelector(models)
        fresh = []
        contradicted = False
        while True:
            log_fresh = models.log_bayes_factor(fresh)
            if (
                source != "none"
                and prior
                and abs(log_fresh) >= CONFIRMATION_NATS
                and (_model_for(log_fresh) != _model_for(prior))
            ):
                prior = 0.0
                contradicted = True
            decided, preferred = _decision(VERIFIED, log_fresh, prior, bool(prior))
            if decided or len(fresh) >= BUDGET_PER_MISSION:
                break
            condition = selector.next_condition(GRID, fresh)
            if condition is None:
                break
            response = twin.run_experiment(condition, replicates=REPLICATES)
            fresh.append(Observation(condition, response["coherence"], REPLICATES))
        episode = Episode(mission, task.context, tuple(fresh), log_fresh, contradicted)
        memory.record(episode, consolidate=arm in ("complementary", "focused-only"))
        rows.append(
            {
                **episode.to_dict(),
                "episode_digest": episode.digest,
                "novel": task.novel,
                "truth": task.truth,
                "seed": task.seed,
                "experiments": len(fresh),
                "decided": decided,
                "preferred": preferred if decided else None,
                "false": decided and preferred != task.truth,
                "prior_source": source,
                "prior": initial_prior,
                "prior_after_check": prior,
                "weights_before": list(weights_before),
                "weights_after": list(memory.weights),
                "replayed": list(memory.replay_ids),
            }
        )
    return rows


def design(programs: int, seed: int) -> dict:
    return {
        "protocol": PROTOCOL,
        "status": "exploratory simulation",
        "source": "https://stanford.edu/~jlmcc/papers/McCMcNaughtonOReilly95.pdf",
        "programs_per_regime": programs,
        "seed": seed,
        "missions": MISSIONS,
        "regimes": list(REGIMES),
        "arms": list(ARMS),
        "fresh_confirmation_nats": CONFIRMATION_NATS,
        "decision_nats": DECISION_NATS,
        "budget": BUDGET_PER_MISSION,
        "slow_model": {
            "prior_cap": PRIOR_CAP,
            "min_prior": MIN_PRIOR,
            "replay_window": REPLAY_WINDOW,
            "updates_per_episode": REPLAY_STEPS,
            "learning_rate": LEARNING_RATE,
            "minimum_contexts": MIN_CONTEXTS,
        },
        "context_design": "16 binary four-feature contexts per program; first 8 twice, "
        "then novel and old alternated; one random relevant feature and polarity; "
        "shifted flips polarity at mission 16; unstructured independent random mapping",
        "hypotheses": {
            "H1": "stationary novel contexts: complementary saves >=0.25 experiments vs verified-memory",
            "H2": "shifted missions: complementary excess false decisions <=2 percentage points vs verified-memory",
            "H3": "stationary novel contexts: replay saves >=0.1 experiments vs focused-only",
            "H4": "stationary novel contexts: complementary excess undecided <=2 percentage points vs verified-memory",
        },
        "analysis": "paired program means; 2000 bootstrap resamples; alpha .05/4; "
        "bounded-rate intervals also include Hoeffding bounds for paired program differences",
    }


def compare(
    runs: dict,
    *,
    seed: int,
    regime: str,
    comparator: str,
    metric: str,
    novel: bool,
    post_shift: bool = False,
    threshold: float,
) -> dict:
    def value(rows):
        chosen = [r for r in rows if (not novel or r["novel"]) and (not post_shift or r["mission"] >= 16)]
        return np.mean(
            [float(not r["decided"]) if metric == "undecided" else float(r[metric]) for r in chosen]
        )

    left = runs[regime]["complementary"]
    right = runs[regime][comparator]
    paired = np.array([value(a) - value(b) for a, b in zip(left, right, strict=True)])
    alpha = 0.05 / 4
    boot = PairedBootstrap([regime] * len(paired), seed=seed, resamples=2000)
    lo, hi = boot.interval(paired, alpha)
    mean = float(paired.mean())
    if metric in ("false", "undecided"):
        # Program means, not individual missions, are the independent units.
        radius = float(np.sqrt(2 * np.log(2 / alpha) / len(paired)))
        lo, hi = max(-1.0, min(lo, mean - radius)), min(1.0, max(hi, mean + radius))
    return {
        "difference": mean,
        "interval": [lo, hi],
        "threshold_max": threshold,
        "verdict": three_valued((lo, hi), lambda x: x <= threshold),
    }


def run(root: Path, *, programs: int = PROGRAMS, seed: int = SEED) -> dict:
    if type(programs) is not int or programs < 2:
        raise ValueError("need at least two independent programs per regime")
    root = Path(root)
    ledger = Ledger(root / "ledger")
    if ledger.log_path.exists() or (root / "report.json").exists():
        raise ValueError("use a fresh experiment root")
    plan = design(programs, seed)
    registration = ledger.append(
        "preregistration",
        {
            "title": "Complementary memory exploratory pilot",
            "question": "Does replay support transfer to unseen contexts without more false conclusions?",
            "hypothesis": "Bounded, freshly confirmed transfer saves experiments relative to context-only recall.",
            "null_hypothesis": "Replay does not improve transfer or safety.",
            "acceptance": list(plan["hypotheses"].values()),
            "created_by": {"role": "computational-scientist", "generation": "scripted"},
            "design": plan,
            "design_digest": sha256_json(plan),
        },
    ).object
    runs = {r: {a: [] for a in ARMS} for r in REGIMES}
    for regime in REGIMES:
        for program in range(programs):
            tasks = make_tasks(regime, program, seed)
            for arm in ARMS:
                runs[regime][arm].append(run_program(tasks, arm))
    summaries = {}
    run_refs = {}
    for regime, arms in runs.items():
        summaries[regime] = {}
        for arm, histories in arms.items():
            rows = [r for hist in histories for r in hist]
            novel = [r for r in rows if r["novel"]]
            summaries[regime][arm] = {
                "missions": len(rows),
                "experiments_per_mission": float(np.mean([r["experiments"] for r in rows])),
                "false": sum(r["false"] for r in rows),
                "undecided": sum(not r["decided"] for r in rows),
                "novel_missions": len(novel),
                "novel_experiments": float(np.mean([r["experiments"] for r in novel])),
                "novel_false": sum(r["false"] for r in novel),
                "novel_undecided": sum(not r["decided"] for r in novel),
                "slow_priors": sum(r["prior_source"] == "slow" for r in rows),
                "contradictions": sum(r["contradicted"] for r in rows),
            }
            dataset = ledger.append(
                "dataset",
                {
                    "experiment": registration,
                    "name": f"{regime}-{arm}",
                    "origin": "synthetic",
                    "media_type": "application/json",
                    "object": ledger.put_json({"programs": histories}),
                    "provenance": {"protocol": PROTOCOL, "seed": seed, "regime": regime, "arm": arm},
                },
            ).object
            run_refs[regime, arm] = ledger.append(
                "run",
                {
                    "run_id": f"{regime}-{arm}",
                    "skill": PROTOCOL,
                    "status": "ok",
                    "seed": seed,
                    "inputs_hash": sha256_json(plan),
                    "experiment": registration,
                    "role": "computational-scientist",
                    "metrics": summaries[regime][arm],
                    "dataset": dataset,
                },
            ).object
    hypotheses = {
        "H1": compare(
            runs,
            seed=seed,
            regime="stationary",
            comparator="verified-memory",
            metric="experiments",
            novel=True,
            threshold=-0.25,
        ),
        "H2": compare(
            runs,
            seed=seed,
            regime="shifted",
            comparator="verified-memory",
            metric="false",
            novel=False,
            post_shift=True,
            threshold=0.02,
        ),
        "H3": compare(
            runs,
            seed=seed,
            regime="stationary",
            comparator="focused-only",
            metric="experiments",
            novel=True,
            threshold=-0.1,
        ),
        "H4": compare(
            runs,
            seed=seed,
            regime="stationary",
            comparator="verified-memory",
            metric="undecided",
            novel=True,
            threshold=0.02,
        ),
    }
    report = {"design": plan, "registration": registration, "summaries": summaries, "hypotheses": hypotheses}
    comparisons = {
        "H1": ("stationary", "verified-memory"),
        "H2": ("shifted", "verified-memory"),
        "H3": ("stationary", "focused-only"),
        "H4": ("stationary", "verified-memory"),
    }
    findings = []
    author = {"role": "computational-scientist", "generation": "scripted"}
    for key, result in hypotheses.items():
        regime, comparator = comparisons[key]
        claim = ledger.append(
            "claim",
            {
                "experiment": registration,
                "category": "COMPUTED",
                "statement": f"{key}: {plan['hypotheses'][key]}: {result}",
                "evidence": [run_refs[regime, "complementary"], run_refs[regime, comparator]],
                "author": author,
            },
        ).object
        findings.append({"verdict": result["verdict"], "claims": [claim], "statement": key})
    ledger.append(
        "report",
        {
            "experiment": registration,
            "findings": findings,
            "limitations": [
                "Synthetic linear context law deliberately favors representable transfer.",
                "Local exploratory protocol; no remote preregistration or empirical data.",
                "No claim of biological fidelity, calibrated posterior, or production safety.",
            ],
            "reproduction": f"atlas rain consolidation --programs {programs} --seed {seed} --root FRESH_DIR",
            "author": author,
            "pilot": report,
        },
    )
    report["ledger_verified"] = not ledger.verify()
    atomic_write(root / "report.json", (json.dumps(report, indent=2, sort_keys=True) + "\n").encode())
    return report
