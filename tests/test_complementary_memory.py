from pathlib import Path

import pytest

from rain_atlas.ledger.store import Ledger
from rain_atlas.memory import ScientificMemory
from rain_atlas.memory.consolidation import (
    CONFIRM_NATS,
    PRIOR_CAP,
    REPLAY_STEPS,
    ComplementaryMemory,
    Episode,
)
from rain_atlas.rain.consolidation import ARMS, Task, make_tasks, run, run_program
from rain_atlas.rain.experiment import (
    BUDGET_PER_MISSION,
    DECISION_NATS,
    OBSERVATION_SIGMA,
    REPLICATES,
    VERIFIED,
    Program,
    run_mission,
)
from rain_atlas.rain.models import DAMPED, LINEAR, CandidateModels, Observation


def example(i, context, sign=1, contradicted=False, evidence=3.1):
    return Episode(i, context, (Observation(0.9, 0.9, 4),), sign * evidence, contradicted)


def test_fast_history_preserved_and_stale_records_removed_from_active_view():
    memory = ComplementaryMemory(2)
    a, b = (1, 1), (-1, 1)
    e0 = example(0, a)
    e1 = example(1, b)
    e2 = example(2, a, sign=-1, contradicted=True)
    for e in (e0, e1, e2):
        memory.record(e)
    assert memory.episodes == (e0, e1, e2)
    assert memory.fast(a) == (e2,)
    assert memory.fast(b) == (e1,)
    assert e0.digest not in memory.replay_ids
    with pytest.raises(ValueError, match="mission order"):
        memory.record(e2)


def test_replay_is_bounded_scoped_and_never_uses_inconclusive_episode():
    memory = ComplementaryMemory(2)
    focused = ComplementaryMemory(2, replay=False)
    samples = [
        example(0, (1, 1)),
        example(1, (-1, 1), -1),
        example(2, (1, -1)),
        example(3, (-1, -1), -1, evidence=0.2),
    ]
    for e in samples[:3]:
        memory.record(e)
        focused.record(e)
    assert len(memory.replay_ids) == REPLAY_STEPS == len(focused.replay_ids)
    assert len(set(memory.replay_ids)) == 3
    assert len(set(focused.replay_ids)) == 1
    assert abs(memory.prior((-1, -1))) <= PRIOR_CAP
    before = memory.weights
    memory.record(samples[3])
    assert memory.weights == before
    assert memory.replay_ids == ()
    assert ComplementaryMemory(2).prior((-1, -1)) == 0
    with pytest.raises(ValueError):
        memory.prior((1, 0))
    with pytest.raises(ValueError):
        example(4, (1, 1), evidence=float("nan"))


def test_same_context_verified_baseline_matches_existing_v2():
    program = Program("shifting", 0, (LINEAR, LINEAR, DAMPED, DAMPED), 2, (11, 12, 13, 14))
    tasks = [
        Task((1, 1, 1, 1), truth, seed, False)
        for truth, seed in zip(program.models, program.seeds, strict=True)
    ]
    previous = ScientificMemory(None, clock=lambda: 0)
    models = CandidateModels(
        observation_sigma=OBSERVATION_SIGMA, replicates=REPLICATES, decision_log_bayes=DECISION_NATS
    )
    expected = [
        run_mission(
            VERIFIED, program, i, models=models, budget=BUDGET_PER_MISSION, base_seed=1, memory=previous
        )
        for i in range(4)
    ]
    new = run_program(tasks, "verified-memory")
    for a, b in zip(expected, new, strict=True):
        assert (a.experiments, a.decided, a.false_conclusion, a.quarantined) == (
            b["experiments"],
            b["decided"],
            b["false"],
            b["contradicted"],
        )


@pytest.mark.parametrize("arm", ARMS)
def test_no_verdict_without_fresh_evidence_and_replay_has_only_past_ids(arm):
    tasks = make_tasks("shifted", 0, 101)
    assert sum(t.novel for t in tasks) == 8
    rows = run_program(tasks, arm)
    assert rows == run_program(tasks, arm)
    seen = set()
    for row in rows:
        assert row["experiments"] >= 1
        if row["decided"]:
            assert abs(row["fresh_log_bayes"]) >= CONFIRM_NATS
        if row["contradicted"]:
            assert row["prior_after_check"] == 0
        if row["prior_source"] == "slow":
            assert abs(row["prior"]) <= PRIOR_CAP
        seen.add(row["episode_digest"])
        assert set(row["replayed"]) <= seen
    if arm in ("verified-memory", "no-memory"):
        assert not any(r["prior_source"] == "slow" for r in rows)


def test_pilot_ledger_and_report(tmp_path: Path):
    result = run(tmp_path / "pilot", programs=2, seed=10)
    ledger = Ledger(tmp_path / "pilot" / "ledger")
    assert result["ledger_verified"]
    assert not ledger.verify()
    entries = list(ledger.entries())
    assert entries[0].kind == "preregistration"
    assert len(list(ledger.entries("dataset"))) == 12
    assert set(result["hypotheses"]) == {"H1", "H2", "H3", "H4"}
    assert result["summaries"]["stationary"]["verified-memory"]["novel_missions"] == 16
    with pytest.raises(ValueError, match="fresh"):
        run(tmp_path / "pilot", programs=2, seed=10)
