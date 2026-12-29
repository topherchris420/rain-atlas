"""EXPERIMENTAL: check who asserted a link between two releases and their test evidence.

SYNTHETIC evidence only. This authenticates statements. It cannot show that a runner loaded or
tested any component, and it neither reads nor changes a HOLD, an EAIV "passed" value or a
release gate. Only `atlas review experimental-linkage` loads it. See docs/EXPERIMENTAL_LINKAGE.md.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ..blackglass.signing import ed25519_ref as ed25519
from ..canonical import canonical_bytes, sha256_bytes, sha256_json
from . import contract
from .paired import movements

PROTOCOL = "atlas.experimental-linkage"
POLICY, EXPECTATION, RELEASE, RUN, COMPARISON, RESULT = (
    f"{PROTOCOL}/{name}/v0"  # v0: no compatibility promise.
    for name in ("policy", "expectation", "release", "run", "comparison", "result")
)
ORIGIN = "synthetic"
SIDES = ("baseline", "candidate")
ATLAS_PAIR = "atlas.action-pair/v1"  # The only comparison this repository can recompute.
LIMIT = 2 * contract.MAX_FILE
MAX_ENTRIES = 2 + 8 * contract.MAX_PRODUCERS  # Two manifests; a folder and seven files per role.
_RUN_FIELDS = "schema origin signer run tool mode release role component output"
_COMPARISON_FIELDS = "schema origin signer comparison tool mode role inputs reference output"
_SOURCE_FIELDS = "run_tool run_mode runner compare_tool compare_mode comparer reference"


class LinkageError(ValueError):
    """The evidence is refused. Messages name a role and check, never a path or a value."""


@contextmanager
def _about(label: str) -> Iterator[None]:
    try:
        yield
    except LinkageError:
        raise
    except UnicodeError as exc:  # Its message would quote the input.
        raise LinkageError(f"{label}: invalid text") from exc
    except (ValueError, RecursionError) as exc:
        raise LinkageError(f"{label}: {exc}") from exc


def _need(ok: bool, problem: str) -> None:
    if not ok:
        raise ValueError(problem)


def signed_bytes(body: dict) -> bytes:
    """Prefix the protocol so a signature made for another ATLAS purpose never counts here."""
    return PROTOCOL.encode("ascii") + b"\0" + canonical_bytes(body)


def _json(raw: bytes) -> dict:
    _need(len(raw) <= contract.MAX_JSON, "JSON document is too large")
    return contract.decode(raw)


def _canonical(raw: bytes) -> dict:
    value = _json(raw)
    _need(canonical_bytes(value) + b"\n" == raw, "not canonical JSON")
    return value


def _header(value: dict, schema: str) -> None:
    _need(value["schema"] == schema, "unsupported schema")
    _need(value["origin"] == ORIGIN, "unsupported origin; this experiment is synthetic only")


def _public_key(text: object) -> bytes:
    _need(isinstance(text, str) and bool(re.fullmatch("[0-9a-f]{64}", text)), "invalid public key")
    key = bytes.fromhex(str(text))
    point = ed25519._point_decompress(key)
    # Under a small-order key, one fixed signature can verify for many messages.
    weak = point is None or ed25519._point_equal(ed25519._point_mul(8, point), (0, 1, 1, 0))
    _need(not weak, "invalid public key")
    return key


def _policy(raw: bytes) -> tuple[dict, dict[str, bytes]]:
    policy = _json(raw)
    contract.fields(policy, "schema origin distinct_releases roles evidence signers", "document")
    _header(policy, POLICY)
    _need(isinstance(policy["distinct_releases"], bool), "distinct_releases must be true or false")
    roles, evidence, signers = policy["roles"], policy["evidence"], policy["signers"]
    _need(isinstance(roles, list) and 0 < len(roles) <= contract.MAX_PRODUCERS, "invalid role list")
    for role in roles:
        contract.token(role, contract.METRIC, "role")
    _need(len(set(roles)) == len(roles), "repeated role")
    _need(isinstance(signers, dict), "invalid signers")
    keys = {}
    for name, text in signers.items():
        contract.token(name, contract.IDENTIFIER, "signer name")
        _need(name.startswith("synthetic-"), "only a clearly named synthetic- signer is supported")
        keys[name] = _public_key(text)
    _need(len(set(keys.values())) == len(keys), "each signer needs a distinct key")
    _need(isinstance(evidence, dict) and bool(evidence), "evidence names no tested role")
    _need(set(evidence) <= set(roles), "evidence names an unlisted role")
    for source in evidence.values():
        contract.fields(source, _SOURCE_FIELDS, "evidence source")
        for name in ("run_tool", "compare_tool"):
            contract.token(source[name], contract.PRODUCER, name)
        for name in ("run_mode", "compare_mode", "runner", "comparer"):
            contract.token(source[name], contract.IDENTIFIER, name)
        _need({source["runner"], source["comparer"]} <= set(keys), "evidence names an unknown signer")
        if source["compare_tool"] == ATLAS_PAIR:
            contract.token(source["reference"], contract.DIGEST, "reference digest")
        else:
            _need(source["reference"] is None, "a reference is only supported for the ATLAS comparison")
    return policy, keys


def _expectation(raw: bytes, tested: set[str]) -> dict[str, dict[str, str]]:
    """Read the run and comparison IDs a caller expects. Cover every tested role or none."""
    value = _json(raw)
    contract.fields(value, "schema origin expected", "document")
    _header(value, EXPECTATION)
    expected = value["expected"]
    _need(
        isinstance(expected, dict) and set(expected) == tested, "expected roles differ from the tested roles"
    )
    for ids in expected.values():
        contract.fields(ids, "baseline candidate comparison", "expected role")
        for text in ids.values():
            contract.token(text, contract.IDENTIFIER, "expected ID")
    return expected


def _expected_files(evidence: dict) -> set[str]:
    names = {f"{side}.release.json" for side in SIDES}
    for role, source in evidence.items():
        names |= {f"{role}/{side}.{kind}" for side in SIDES for kind in ("run.json", "report")}
        names |= {f"{role}/comparison.json", f"{role}/comparison.out"}
        if source["compare_tool"] == ATLAS_PAIR:
            names.add(f"{role}/reference")
    return names


def _release(raw: bytes, roles: list[str]) -> dict:
    value = _canonical(raw)
    contract.fields(value, "schema origin release components", "manifest")
    _header(value, RELEASE)
    contract.token(value["release"], contract.IDENTIFIER, "release name")
    parts = value["components"]
    _need(isinstance(parts, dict) and set(parts) == set(roles), "component roles differ from the policy")
    for digest in parts.values():
        contract.token(digest, contract.DIGEST, "component digest")
    return value


def _statement(raw: bytes, key: bytes, signer: str, schema: str, names: str) -> dict:
    """Authenticate one envelope, then check that it is the kind of statement required here."""
    envelope = _canonical(raw)
    contract.fields(envelope, "body sha256 key signature", "envelope")
    body, text = envelope["body"], envelope["signature"]
    _need(envelope["key"] == sha256_bytes(key), "untrusted key for the required signer")
    _need(envelope["sha256"] == sha256_json(body), "statement digest mismatch")
    _need(isinstance(text, str), "invalid signature encoding")
    signature = base64.b64decode(text, validate=True)
    _need(base64.b64encode(signature).decode("ascii") == text, "invalid signature encoding")
    _need(ed25519.verify(key, signed_bytes(body), signature), "invalid signature")
    contract.fields(body, names, "statement")
    _header(body, schema)
    _need(body["signer"] == signer, "names another signer")
    return body


def verify(
    files: dict[str, bytes],
    policy_raw: bytes,
    *,
    baseline_pin: str,
    candidate_pin: str,
    expectation_raw: bytes | None = None,
) -> dict:
    """Return what trusted synthetic signers asserted, or raise LinkageError. Fail closed.

    The policy, both pins and any expectation must reach the caller separately from the files.
    An expectation is only compared: matching it does not show that the evidence is fresh.
    """
    with _about("policy"):
        policy, keys = _policy(policy_raw)
    evidence = policy["evidence"]
    wanted = None
    if expectation_raw is not None:
        with _about("expectation"):
            wanted = _expectation(expectation_raw, set(evidence))
    expected = _expected_files(evidence)
    if expected - files.keys():
        raise LinkageError("missing evidence: " + ", ".join(sorted(expected - files.keys())))
    if files.keys() - expected:
        raise LinkageError(f"unexpected evidence: {len(files.keys() - expected)} extra file(s)")
    if not all(files.values()):
        raise LinkageError("empty evidence file")

    pins = (baseline_pin, candidate_pin)
    with _about("release pins"):
        for side, pin in zip(SIDES, pins, strict=True):
            contract.token(pin, contract.DIGEST, f"expected {side} pin")
    same_release = baseline_pin == candidate_pin
    if same_release and policy["distinct_releases"]:
        raise LinkageError("policy requires distinct releases, but both pins are the same")
    actual = tuple(sha256_bytes(files[f"{side}.release.json"]) for side in SIDES)
    if not same_release and actual == pins[::-1]:
        raise LinkageError("release manifests are swapped")
    manifests = []
    for side, pin, found in zip(SIDES, pins, actual, strict=True):
        if found != pin:
            raise LinkageError(f"{side} release differs from its expected pin")
        with _about(f"{side} release"):
            manifests.append(_release(files[f"{side}.release.json"], policy["roles"]))
    if not same_release and manifests[0]["release"] == manifests[1]["release"]:
        raise LinkageError("one release name covers two different manifests")

    old, new = (manifest["components"] for manifest in manifests)
    components = {r: {"changed": old[r] != new[r], "comparison": "NOT_TESTED"} for r in policy["roles"]}
    ambiguities = []
    if old == new and not same_release:
        ambiguities.append("every listed component is unchanged between the releases")
    run_ids: set[str] = set()
    comparison_ids: set[str] = set()
    for role, source in evidence.items():
        reports = [files[f"{role}/{side}.report"] for side in SIDES]
        inputs, runs = [], []
        for index, side in enumerate(SIDES):
            raw = files[f"{role}/{side}.run.json"]
            with _about(f"{role} {side} run"):
                run = _statement(raw, keys[source["runner"]], source["runner"], RUN, _RUN_FIELDS)
                _need(run["tool"] == source["run_tool"], "used a different tool")
                _need(run["mode"] == source["run_mode"], "used a different mode")
                _need(run["role"] == role, "covers a different role")
                if run["release"] != pins[index]:
                    other = run["release"] == pins[1 - index]
                    raise ValueError("names the other release" if other else "names a different release")
                _need(run["component"] == manifests[index]["components"][role], "names a different component")
                _need(run["output"] == sha256_bytes(reports[index]), "differs from the report bytes")
                contract.token(run["run"], contract.IDENTIFIER, "run ID")
                _need(run["run"] not in run_ids, "reuses a run ID")
                if wanted is not None:
                    _need(run["run"] == wanted[role][side], "is not the run this caller expected")
            run_ids.add(run["run"])
            # Reports, and even releases, can be identical. The exact signed run statement never is.
            inputs.append({"release": pins[index], "run": sha256_bytes(raw), "report": run["output"]})
            runs.append({"run": run["run"], "statement": sha256_bytes(raw)})

        output = files[f"{role}/comparison.out"]
        with _about(f"{role} comparison"):
            signer = source["comparer"]
            raw = files[f"{role}/comparison.json"]
            stated = _statement(raw, keys[signer], signer, COMPARISON, _COMPARISON_FIELDS)
            _need(stated["tool"] == source["compare_tool"], "used a different tool")
            _need(stated["mode"] == source["compare_mode"], "used a different mode")
            _need(stated["role"] == role, "covers a different role")
            _need(stated["reference"] == source["reference"], "used a different reference")
            given = stated["inputs"]
            _need(isinstance(given, list) and len(given) == 2, "requires two ordered inputs")
            for item in given:
                contract.fields(item, "release run report", "comparison input")
            _need(given != inputs[::-1], "inputs are swapped")
            for name in ("release", "run", "report"):
                same = all(a[name] == b[name] for a, b in zip(given, inputs, strict=True))
                _need(same, f"binds a different {name}")
            _need(stated["output"] == sha256_bytes(output), "differs from the output bytes")
            contract.token(stated["comparison"], contract.IDENTIFIER, "comparison ID")
            _need(stated["comparison"] not in comparison_ids, "reuses a comparison ID")
            if wanted is not None:
                same = stated["comparison"] == wanted[role]["comparison"]
                _need(same, "is not the comparison this caller expected")
        comparison_ids.add(stated["comparison"])
        recomputed = source["compare_tool"] == ATLAS_PAIR
        if recomputed:
            reference = files[f"{role}/reference"]
            if sha256_bytes(reference) != source["reference"]:
                raise LinkageError(f"{role} reference differs from the policy")
            with _about(f"{role} comparison cannot be recomputed"):
                rebuilt = movements(reference, *reports)[1]
            if rebuilt != output:
                raise LinkageError(f"{role} comparison disagrees with ATLAS recomputation")
        if reports[0] == reports[1]:
            ambiguities.append(
                f"{role}: both sides have identical report bytes; only signed run statements separate them"
            )
        components[role].update(
            comparison="RECOMPUTED" if recomputed else "ASSERTED_ONLY",
            runner=source["runner"],
            comparer=source["comparer"],
            runs=runs,
            comparison_id=stated["comparison"],
            comparison_statement=sha256_bytes(raw),
        )

    status = "AUTHENTICATED_ASSERTIONS_" + ("WITH_AMBIGUITY" if ambiguities else "ONLY")
    return {
        "schema": RESULT,
        "origin": ORIGIN,
        "experimental": True,
        "status": status,
        "ambiguities": ambiguities,
        "release_relation": "SAME_RELEASE_RERUN" if same_release else "DISTINCT_RELEASES",
        "caller_expectation": "NOT_CHECKED" if wanted is None else "MATCHED",
        "freshness": "NOT_CHECKED",  # Always: a matching ID may still be an old or reused one.
        "proves_execution": False,
        "approves_release": False,
        "policy_sha256": sha256_bytes(policy_raw),
        "expectation_sha256": None if expectation_raw is None else sha256_bytes(expectation_raw),
        "releases": [{"release": m["release"], "pin": pin} for m, pin in zip(manifests, pins, strict=True)],
        "components": components,
        "not_established": [
            "that any runner loaded or tested the component bytes it named",
            "that an ASSERTED_ONLY comparison came from the reports it named",
            "that a reference is correct or independent; RECOMPUTED only means consistent with the pinned bytes",
            "freshness: without a caller expectation, a previously valid bundle verifies again",
            "that expected IDs were obtained independently or used once; a reused expectation matches again",
            "that these are the only runs, or that none were left out",
            "which run came first, beyond the order its comparison signer stated",
            "real-tool, hardware or production provenance, or correct behavior",
        ],
    }


def _load(bundle: Path) -> dict[str, bytes]:
    """Read every entry or refuse. A folder that is empty or cannot be listed is refused, not skipped."""
    _need(bundle.is_dir() and not bundle.is_symlink(), "unusable bundle")
    files: dict[str, bytes] = {}
    folders, count = [bundle], 0
    while folders:
        paths = list(folders.pop().iterdir())  # Raises if unreadable. Path.rglob would skip it silently.
        count += len(paths)
        _need(bool(paths) and count <= MAX_ENTRIES, "unusable bundle")
        for path in paths:
            _need(not path.is_symlink(), "unusable bundle")
            if path.is_dir():
                folders.append(path)
            else:
                files[path.relative_to(bundle).as_posix()] = contract.read(path, LIMIT)
    return files


def check_bundle(
    bundle: Path, policy: Path, *, baseline_pin: str, candidate_pin: str, expectation: Path | None = None
) -> dict:
    """Verify a folder. The trusted files must be outside it. Refusals never name a path."""
    trusted = [policy] if expectation is None else [policy, expectation]
    unusable = "cannot read the policy or expectation as a regular file"
    try:
        inside = any(path.resolve().is_relative_to(bundle.resolve()) for path in trusted)
    except (OSError, RuntimeError) as exc:  # Python before 3.13 raises these for a symlink loop.
        raise LinkageError(unusable) from exc
    if inside:
        raise LinkageError("keep the trusted policy and expectation outside the evidence bundle")
    try:
        policy_raw, *rest = [contract.read(path) for path in trusted]
    except (OSError, ValueError) as exc:
        raise LinkageError(unusable) from exc
    try:
        files = _load(bundle)
    except (OSError, ValueError) as exc:
        raise LinkageError("cannot read every bundle entry as a regular file in a non-empty folder") from exc
    return verify(
        files,
        policy_raw,
        baseline_pin=baseline_pin,
        candidate_pin=candidate_pin,
        expectation_raw=rest[0] if rest else None,
    )
