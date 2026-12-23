"""Opt-in, local complementary memory for contextual scientific missions.

Fast memory retains immutable episodes including inconclusive results and
contradictions. Slow memory is a small, bounded linear predictor trained
between missions on fresh observations, never on the system's own verdict.
It is a proposal for *where to look*, not independently sufficient evidence.
This is an engineering analogy to complementary learning systems, not a brain model.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from ..canonical import sha256_json
from ..rain.models import Observation

CONFIRM_NATS = 3.0
PRIOR_CAP = 4.0
MIN_PRIOR = 0.5
REPLAY_WINDOW = 16
REPLAY_STEPS = 8
LEARNING_RATE = 0.12
MIN_CONTEXTS = 3


@dataclass(frozen=True)
class Episode:
    """A completed mission's observed record, never a hidden world label."""

    mission: int
    context: tuple[int, ...]
    observations: tuple[Observation, ...]
    fresh_log_bayes: float
    contradicted: bool

    def __post_init__(self) -> None:
        if type(self.mission) is not int or self.mission < 0:
            raise ValueError("mission must be a nonnegative integer")
        if not self.context or any(type(x) is not int or x not in (-1, 1) for x in self.context):
            raise ValueError("context must contain -1 or +1 integer features")
        if not math.isfinite(self.fresh_log_bayes):
            raise ValueError("fresh evidence must be finite")
        if not self.observations and self.fresh_log_bayes != 0:
            raise ValueError("evidence without observations")
        for obs in self.observations:
            if not (math.isfinite(obs.coupling) and math.isfinite(obs.coherence)) or obs.replicates < 1:
                raise ValueError("invalid observation")

    @property
    def digest(self) -> str:
        return sha256_json(self.to_dict())

    def to_dict(self) -> dict:
        return {
            "mission": self.mission,
            "context": list(self.context),
            "observations": [o.to_dict() for o in self.observations],
            "fresh_log_bayes": self.fresh_log_bayes,
            "contradicted": self.contradicted,
        }


@dataclass
class ComplementaryMemory:
    """Scoped, append-only episode history with an optional slow replay model.

    The caller must compute fresh log Bayes factors from the actual recorded
    measurements. On a contradiction, only the active fast view is invalidated.
    Replay never accesses hidden labels or future episodes. The same number of
    gradient steps are used by the replay and latest-only ablation.
    """

    dimensions: int
    replay: bool = True
    _episodes: list[Episode] = field(default_factory=list, init=False, repr=False)
    _quarantined_at: dict[tuple[int, ...], int] = field(default_factory=dict, init=False)
    _weights: list[float] = field(init=False)
    _replay_ids: tuple[str, ...] = field(default=(), init=False)

    def __post_init__(self) -> None:
        if type(self.dimensions) is not int or self.dimensions < 1:
            raise ValueError("dimensions must be positive")
        self._weights = [0.0] * (self.dimensions + 1)

    @property
    def episodes(self) -> tuple[Episode, ...]:
        return tuple(self._episodes)

    @property
    def weights(self) -> tuple[float, ...]:
        return tuple(self._weights)

    @property
    def replay_ids(self) -> tuple[str, ...]:
        return self._replay_ids

    def _validate_context(self, context: tuple[int, ...]) -> None:
        if len(context) != self.dimensions or any(type(x) is not int or x not in (-1, 1) for x in context):
            raise ValueError("invalid context")

    def fast(self, context: tuple[int, ...]) -> tuple[Episode, ...]:
        self._validate_context(context)
        cutoff = self._quarantined_at.get(context, -1)
        return tuple(e for e in self._episodes if e.context == context and e.mission >= cutoff)

    def _eligible(self) -> list[Episode]:
        return [
            e
            for e in self._episodes[-REPLAY_WINDOW:]
            if abs(e.fresh_log_bayes) >= CONFIRM_NATS and e.mission >= self._quarantined_at.get(e.context, -1)
        ]

    def prior(self, context: tuple[int, ...]) -> float:
        """Bounded transfer prior; require independently observed contexts."""
        self._validate_context(context)
        if len({e.context for e in self._eligible()}) < MIN_CONTEXTS:
            return 0.0
        score = sum(w * x for w, x in zip(self._weights, (1, *context), strict=True))
        return max(-PRIOR_CAP, min(PRIOR_CAP, score)) if abs(score) >= MIN_PRIOR else 0.0

    def record(self, episode: Episode, *, consolidate: bool = True) -> None:
        self._validate_context(episode.context)
        if self._episodes and episode.mission <= self._episodes[-1].mission:
            raise ValueError("episodes must be appended exactly once in mission order")
        self._episodes.append(episode)
        if episode.contradicted:
            self._quarantined_at[episode.context] = episode.mission
        self._replay_ids = ()
        if not consolidate or abs(episode.fresh_log_bayes) < CONFIRM_NATS:
            return
        eligible = self._eligible()
        # Interleave distinct contexts, most recent episode per context. Repeat
        # the latest only in the matched-compute control.
        unique = {}
        for e in eligible:
            unique[e.context] = e
        batch = sorted(unique.values(), key=lambda e: e.mission, reverse=True) if self.replay else [episode]
        examples = [batch[i % len(batch)] for i in range(REPLAY_STEPS)]
        self._replay_ids = tuple(e.digest for e in examples)
        for e in examples:
            x = (1, *e.context)
            target = math.copysign(CONFIRM_NATS, e.fresh_log_bayes)
            prediction = sum(w * v for w, v in zip(self._weights, x, strict=True))
            error = target - prediction
            for i, v in enumerate(x):
                self._weights[i] += LEARNING_RATE * error * v / len(x)
