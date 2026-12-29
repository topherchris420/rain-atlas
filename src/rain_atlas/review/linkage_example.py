"""SYNTHETIC evidence for the experimental linkage check.

Nothing here ran a model, firmware, EAIV or a real runner. The signers are made up. Their
seeds live only in this process: they are never written, printed or reused.
"""

from __future__ import annotations

import base64
import copy
import json
import os
from pathlib import Path
from typing import Any

from ..blackglass.signing import ed25519_ref as ed25519
from ..canonical import canonical_bytes, sha256_bytes
from . import actions
from .linkage import (
    ATLAS_PAIR,
    COMPARISON,
    EXPECTATION,
    ORIGIN,
    POLICY,
    RELEASE,
    RUN,
    SIDES,
    LinkageError,
    signed_bytes,
)
from .paired import movements

AGENT, FIRMWARE, UNTESTED = "agent_model", "firmware", "bootloader"


class Synthetic:
    """A complete, valid bundle. Tests edit it, then sign again only when they mean to."""

    def __init__(self):
        names = ("synthetic-agent-runner", "synthetic-bench-runner", "synthetic-comparer")
        self._seeds = {name: os.urandom(32) for name in names}
        self.session = 1
        self.key, before, _ = actions.examples()
        self.files = {f"{AGENT}/reference": self.key}
        self.policy: dict[str, Any] = {
            "schema": POLICY,
            "origin": ORIGIN,
            "distinct_releases": False,
            "roles": [AGENT, FIRMWARE, UNTESTED],
            "signers": {name: ed25519.public_key(seed).hex() for name, seed in self._seeds.items()},
            "evidence": {
                AGENT: {
                    "run_tool": "synthetic.agent-runner/v1",
                    "run_mode": "scripted",
                    "runner": names[0],
                    "compare_tool": ATLAS_PAIR,
                    "compare_mode": "exact-match",
                    "comparer": names[2],
                    "reference": sha256_bytes(self.key),
                },
                FIRMWARE: {
                    "run_tool": "synthetic.eaiv-stand-in/v1",
                    "run_mode": "simulated",
                    "runner": names[1],
                    "compare_tool": "synthetic.eaiv-compare-stand-in/v1",
                    "compare_mode": "simulated",
                    "comparer": names[2],
                    "reference": None,
                },
            },
        }
        firmware, loader = sha256_bytes(b"synthetic firmware"), sha256_bytes(b"synthetic bootloader")
        answers = {"baseline": before, "candidate": actions.sample_update()}
        for number, side in enumerate(SIDES, 16):
            model = sha256_bytes(f"synthetic model {side}".encode())
            self.release(side, f"release-{number}", {AGENT: model, FIRMWARE: firmware, UNTESTED: loader})
            self.report(AGENT, side, answers[side])
            self.report(FIRMWARE, side, f"SYNTHETIC PLACEHOLDER, not an EAIV report: {side}\n".encode())
        self.compare(AGENT, movements(self.key, answers["baseline"], answers["candidate"])[1])
        self.compare(FIRMWARE, b"SYNTHETIC PLACEHOLDER, not an EAIV comparison\n")

    @property
    def pins(self) -> list[str]:
        return [sha256_bytes(self.files[f"{side}.release.json"]) for side in SIDES]

    def release(self, side: str, name: str, components: dict) -> None:
        body = {"schema": RELEASE, "origin": ORIGIN, "release": name, "components": components}
        self.files[f"{side}.release.json"] = canonical_bytes(body) + b"\n"

    def body(self, path: str) -> dict:
        return json.loads(self.files[path])["body"]

    def sign(self, path: str, body: dict, *, signer: str | None = None, seed: bytes | None = None) -> None:
        """Sign as the named (or stated) synthetic signer, or with an outsider's seed."""
        seed = seed or self._seeds[signer or body["signer"]]
        envelope = {
            "body": body,
            "sha256": sha256_bytes(canonical_bytes(body)),
            "key": sha256_bytes(ed25519.public_key(seed)),
            "signature": base64.b64encode(ed25519.sign(seed, signed_bytes(body))).decode("ascii"),
        }
        self.files[path] = canonical_bytes(envelope) + b"\n"

    def resign(self, path: str, **changes) -> None:
        self.sign(path, {**self.body(path), **changes})

    def report(self, role: str, side: str, data: bytes, *, run: str | None = None) -> None:
        """Store a report and the statement its synthetic runner would sign for it."""
        source = self.policy["evidence"][role]
        manifest = json.loads(self.files[f"{side}.release.json"])
        self.files[f"{role}/{side}.report"] = data
        body = {
            "schema": RUN,
            "origin": ORIGIN,
            "signer": source["runner"],
            "run": run or f"{role}.{side}.{self.session}",
            "tool": source["run_tool"],
            "mode": source["run_mode"],
            "release": sha256_bytes(self.files[f"{side}.release.json"]),
            "role": role,
            "component": manifest["components"][role],
            "output": sha256_bytes(data),
        }
        self.sign(f"{role}/{side}.run.json", body)

    def inputs(self, role: str) -> list[dict]:
        return [
            {
                "release": sha256_bytes(self.files[f"{side}.release.json"]),
                "run": sha256_bytes(self.files[f"{role}/{side}.run.json"]),
                "report": sha256_bytes(self.files[f"{role}/{side}.report"]),
            }
            for side in SIDES
        ]

    def compare(self, role: str, output: bytes, *, comparison: str | None = None) -> None:
        source = self.policy["evidence"][role]
        self.files[f"{role}/comparison.out"] = output
        body = {
            "schema": COMPARISON,
            "origin": ORIGIN,
            "signer": source["comparer"],
            "comparison": comparison or f"{role}.comparison.{self.session}",
            "tool": source["compare_tool"],
            "mode": source["compare_mode"],
            "role": role,
            "inputs": self.inputs(role),
            "reference": source["reference"],
            "output": sha256_bytes(output),
        }
        self.sign(f"{role}/comparison.json", body)

    def rebind(self) -> None:
        """Sign every statement again over the current policy, manifests, reports and session."""
        for role in self.policy["evidence"]:
            for side in SIDES:
                self.report(role, side, self.files[f"{role}/{side}.report"])
            self.compare(role, self.files[f"{role}/comparison.out"])

    def later(self) -> Synthetic:
        """A second session with the same signers, releases and reports. Only the signed IDs differ."""
        other = copy.copy(self)
        other.files, other.session = dict(self.files), self.session + 1
        other.rebind()
        return other

    @property
    def expectation(self) -> dict:
        """The IDs a caller would have issued for this session, not values read back from the bundle."""
        steps = (*SIDES, "comparison")
        expected = {r: {s: f"{r}.{s}.{self.session}" for s in steps} for r in self.policy["evidence"]}
        return {"schema": EXPECTATION, "origin": ORIGIN, "expected": expected}

    def write(self, out: Path) -> None:
        """New directory only: two sessions, with everything a caller must trust kept outside them."""
        out.mkdir(mode=0o700, parents=True, exist_ok=False)
        later = self.later()
        items = {f"bundle/{name}": data for name, data in self.files.items()}
        items |= {f"later-bundle/{name}": data for name, data in later.files.items()}
        for name, value in (
            ("policy", self.policy),
            ("expectation", self.expectation),
            ("later-expectation", later.expectation),
        ):
            items[f"trust/{name}.json"] = json.dumps(value, indent=2).encode() + b"\n"
        for name, data in items.items():
            path = out / name
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(data)


def write_example(out: Path) -> dict:
    """Write a new example folder and return the pins a caller would have saved separately."""
    example = Synthetic()
    try:
        example.write(out)
    except OSError as exc:
        raise LinkageError(f"cannot create the example ({type(exc).__name__})") from exc
    return {"origin": ORIGIN, **dict(zip(("baseline_pin", "candidate_pin"), example.pins, strict=True))}
