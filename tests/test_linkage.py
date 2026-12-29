"""Adversarial tests for the experimental linkage check. SYNTHETIC only: no real tool or runner."""

import base64
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from rain_atlas.blackglass.signing import ed25519_ref as ed25519
from rain_atlas.canonical import canonical_bytes, sha256_bytes
from rain_atlas.cli import main
from rain_atlas.review import contract, linkage
from rain_atlas.review.linkage import SIDES, LinkageError
from rain_atlas.review.linkage_example import AGENT, FIRMWARE, UNTESTED, Synthetic
from rain_atlas.review.paired import movements

WORKSHOP = Path(__file__).resolve().parents[1] / "audit/integrations/workshop/fixtures"
EAIV_SHAPED = {
    "passed": False,
    "baseline": "synthetic-a",
    "current": "synthetic-b",
    "regressions": ["case-1"],
}
BUNDLE_REASON = "cannot read every bundle entry as a regular file in a non-empty folder"
CLEAR = "AUTHENTICATED_ASSERTIONS_ONLY"
AMBIGUOUS = "AUTHENTICATED_ASSERTIONS_WITH_AMBIGUITY"


class Case(unittest.TestCase):
    def setUp(self):
        self.fx = Synthetic()

    def verify(self, *, files=None, pins=None, policy=None, expectation=None):
        baseline, candidate = pins or self.fx.pins
        raw = json.dumps(self.fx.policy).encode() if policy is None else policy
        if isinstance(expectation, dict):
            expectation = json.dumps(expectation).encode()
        return linkage.verify(
            files or self.fx.files,
            raw,
            baseline_pin=baseline,
            candidate_pin=candidate,
            expectation_raw=expectation,
        )

    def refuse(self, reason, **kwargs):
        with self.assertRaisesRegex(LinkageError, reason):
            self.verify(**kwargs)

    def swap(self, *names):
        for name in names:
            a, b = (f"{side}.{name}" if "/" not in name else name.replace("/", f"/{side}.") for side in SIDES)
            self.fx.files[a], self.fx.files[b] = self.fx.files[b], self.fx.files[a]

    def identical_firmware_reports(self):
        for side in SIDES:
            self.fx.report(FIRMWARE, side, b"SYNTHETIC identical report\n")
        self.fx.compare(FIRMWARE, b"SYNTHETIC comparison\n")

    def rerun(self, *, identical=False):
        self.fx.files["candidate.release.json"] = self.fx.files["baseline.release.json"]
        for role in (AGENT, FIRMWARE):
            side = "baseline" if identical else "candidate"
            self.fx.report(role, "candidate", self.fx.files[f"{role}/{side}.report"])
        answers = [self.fx.files[f"{AGENT}/{side}.report"] for side in SIDES]
        self.fx.compare(AGENT, movements(self.fx.key, *answers)[1])
        self.fx.compare(FIRMWARE, b"SYNTHETIC rerun comparison\n")


class AcceptedTests(Case):
    def test_different_components_with_unchanged_firmware(self):
        result = self.verify()
        self.assertEqual(result["status"], CLEAR)
        self.assertEqual(result["ambiguities"], [])
        self.assertEqual([r["pin"] for r in result["releases"]], self.fx.pins)
        self.assertEqual(result["release_relation"], "DISTINCT_RELEASES")
        parts = result["components"]
        self.assertEqual((parts[AGENT]["changed"], parts[FIRMWARE]["changed"]), (True, False))
        self.assertEqual(parts[AGENT]["comparison"], "RECOMPUTED")
        self.assertEqual(parts[FIRMWARE]["comparison"], "ASSERTED_ONLY")
        self.assertEqual(parts[UNTESTED]["comparison"], "NOT_TESTED")

    def test_result_denies_proof_and_release_authority(self):
        result = self.verify()
        self.assertEqual(result["origin"], "synthetic")
        self.assertIs(result["proves_execution"], False)
        self.assertIs(result["approves_release"], False)
        self.assertIn("loaded or tested", " ".join(result["not_established"]))

    def test_two_roles_may_share_one_component_digest(self):
        same = sha256_bytes(b"one shared file")
        for side in SIDES:
            self.fx.release(side, f"shared-{side}", {AGENT: same, FIRMWARE: same, UNTESTED: same})
            for role in (AGENT, FIRMWARE):
                self.fx.report(role, side, self.fx.files[f"{role}/{side}.report"])
        for role in (AGENT, FIRMWARE):
            self.fx.compare(role, self.fx.files[f"{role}/comparison.out"])
        result = self.verify()
        self.assertEqual(result["status"], AMBIGUOUS)
        self.assertIn("every listed component is unchanged", " ".join(result["ambiguities"]))


class IdenticalReportTests(Case):
    """Report hashes alone cannot separate releases; the signed run statements must."""

    def setUp(self):
        super().setUp()
        self.identical_firmware_reports()

    def test_identical_reports_are_marked_ambiguous_not_silently_linked(self):
        result = self.verify()
        self.assertEqual(result["status"], AMBIGUOUS)
        self.assertEqual(len(result["ambiguities"]), 1)
        self.assertIn("firmware: both sides have identical report bytes", result["ambiguities"][0])

    def test_swapped_run_statements(self):
        self.swap("firmware/run.json")
        self.refuse("firmware baseline run.*other release")

    def test_swapped_run_statements_with_a_freshly_signed_comparison(self):
        self.swap("firmware/run.json")
        self.fx.compare(FIRMWARE, b"SYNTHETIC comparison\n")
        self.refuse("firmware baseline run.*other release")

    def test_baseline_statement_replayed_as_candidate(self):
        self.fx.files["firmware/candidate.run.json"] = self.fx.files["firmware/baseline.run.json"]
        self.fx.compare(FIRMWARE, b"SYNTHETIC comparison\n")
        self.refuse("firmware candidate run.*other release")

    def test_comparison_signed_over_swapped_runs(self):
        first, second = self.fx.inputs(FIRMWARE)
        first["run"], second["run"] = second["run"], first["run"]
        self.fx.resign("firmware/comparison.json", inputs=[first, second])
        self.refuse("firmware comparison.*different run")

    def test_another_authentic_run_of_the_same_release_with_the_same_report(self):
        self.fx.report(FIRMWARE, "candidate", b"SYNTHETIC identical report\n", run="firmware.candidate.2")
        self.refuse("firmware comparison.*different run")

    def test_comparison_that_omits_run_statements(self):
        inputs = [{k: v for k, v in item.items() if k != "run"} for item in self.fx.inputs(FIRMWARE)]
        self.fx.resign("firmware/comparison.json", inputs=inputs)
        self.refuse("comparison input requires exactly")

    def test_comparison_replayed_from_another_release_pair(self):
        old = self.fx.files["firmware/comparison.json"]
        manifest = json.loads(self.fx.files["candidate.release.json"])
        self.fx.release("candidate", "release-18", manifest["components"])
        for role in (AGENT, FIRMWARE):
            self.fx.report(role, "candidate", self.fx.files[f"{role}/candidate.report"])
        self.fx.compare(AGENT, self.fx.files[f"{AGENT}/comparison.out"])
        self.fx.files["firmware/comparison.json"] = old
        self.refuse("firmware comparison.*different release")


class SameReleaseTests(Case):
    """Two separately identified runs may compare one pinned release. Run statements carry the order."""

    def test_valid_rerun_is_accepted_and_named_as_a_rerun(self):
        self.rerun()
        self.assertEqual(self.fx.pins[0], self.fx.pins[1])
        result = self.verify()
        self.assertEqual((result["status"], result["ambiguities"]), (CLEAR, []))
        self.assertEqual(result["release_relation"], "SAME_RELEASE_RERUN")
        self.assertFalse(any(part["changed"] for part in result["components"].values()))
        runs = result["components"][FIRMWARE]["runs"]
        self.assertEqual([r["run"] for r in runs], ["firmware.baseline.1", "firmware.candidate.1"])
        self.assertEqual([r["statement"] for r in runs], [i["run"] for i in self.fx.inputs(FIRMWARE)])

    def test_valid_rerun_with_identical_reports_is_marked(self):
        self.rerun(identical=True)
        result = self.verify()
        self.assertEqual(result["status"], AMBIGUOUS)
        self.assertEqual(len(result["ambiguities"]), 2)
        self.assertTrue(all("identical report bytes" in note for note in result["ambiguities"]))

    def test_identical_reports_with_run_statements_swapped_and_comparison_not_resigned(self):
        """Release, component and report bytes all match, so only the bound run order can refuse this."""
        self.rerun(identical=True)
        signed = self.fx.files["firmware/comparison.json"]
        runs = [self.fx.body(f"firmware/{side}.run.json") for side in SIDES]
        self.assertNotEqual(runs[0]["run"], runs[1]["run"])
        for name in ("release", "role", "component", "output"):
            self.assertEqual(runs[0][name], runs[1][name])
        self.verify()
        self.swap("firmware/run.json")
        self.assertEqual(self.fx.files["firmware/comparison.json"], signed)
        self.refuse("firmware comparison: inputs are swapped")

    def test_different_reports_swapped_with_their_run_statements(self):
        self.rerun()
        self.swap("firmware/run.json", "firmware/report")
        self.refuse("firmware comparison: inputs are swapped")

    def test_one_run_statement_replayed_as_both_sides(self):
        """The comparison is freshly signed over the duplicate, so only the run ID check can refuse it."""
        self.rerun(identical=True)
        self.fx.files["firmware/candidate.run.json"] = self.fx.files["firmware/baseline.run.json"]
        self.fx.compare(FIRMWARE, b"SYNTHETIC rerun comparison\n")
        self.refuse("firmware candidate run: reuses a run ID")

    def test_two_different_statements_with_one_run_id(self):
        self.rerun()
        report = self.fx.files["firmware/candidate.report"]
        self.fx.report(FIRMWARE, "candidate", report, run="firmware.baseline.1")
        self.assertNotEqual(*(self.fx.files[f"firmware/{side}.run.json"] for side in SIDES))
        self.fx.compare(FIRMWARE, b"SYNTHETIC rerun comparison\n")
        self.refuse("firmware candidate run: reuses a run ID")

    def test_another_authentic_run_substituted(self):
        self.rerun(identical=True)
        report = self.fx.files["firmware/candidate.report"]
        self.fx.report(FIRMWARE, "candidate", report, run="firmware.candidate.2")
        self.refuse("firmware comparison.*different run")

    def test_policy_may_require_distinct_releases(self):
        self.fx.policy["distinct_releases"] = True
        self.assertEqual(self.verify()["release_relation"], "DISTINCT_RELEASES")
        self.rerun()
        self.refuse("policy requires distinct releases")


class ReleaseTests(Case):
    def test_missing_evidence(self):
        for name in self.fx.files:
            with self.subTest(name=name):
                self.refuse("missing evidence", files={k: v for k, v in self.fx.files.items() if k != name})

    def test_unexpected_evidence_is_ambiguous_and_not_echoed(self):
        files = {**self.fx.files, "firmware/PRIVATE_CANARY.run.json": b"{}"}
        with self.assertRaisesRegex(LinkageError, "unexpected evidence") as caught:
            self.verify(files=files)
        self.assertNotIn("PRIVATE_CANARY", str(caught.exception))

    def test_empty_evidence(self):
        self.fx.files["firmware/baseline.report"] = b""
        self.refuse("empty evidence")

    def test_wrong_pin(self):
        self.refuse(
            "candidate release differs from its expected pin", pins=[self.fx.pins[0], sha256_bytes(b"x")]
        )

    def test_malformed_pin(self):
        good = self.fx.pins[0]
        for bad in ("", good[7:], good.upper(), None):
            with self.subTest(bad=bad):
                self.refuse("invalid expected candidate pin", pins=[good, bad])

    def test_same_pin_does_not_excuse_a_different_manifest(self):
        self.refuse("candidate release differs from its expected pin", pins=[self.fx.pins[0]] * 2)

    def test_swapped_manifests(self):
        pins = self.fx.pins
        self.swap("release.json")
        self.refuse("release manifests are swapped", pins=pins)

    def test_everything_swapped_consistently(self):
        pins = self.fx.pins
        self.swap(
            "release.json",
            "firmware/run.json",
            "firmware/report",
            "agent_model/run.json",
            "agent_model/report",
        )
        self.refuse("release manifests are swapped", pins=pins)

    def test_relabelled_release(self):
        pins = self.fx.pins
        raw = self.fx.files["candidate.release.json"].replace(b"release-17", b"release-99")
        self.fx.files["candidate.release.json"] = raw
        self.refuse("candidate release differs from its expected pin", pins=pins)

    def test_bad_manifests(self):
        parts = json.loads(self.fx.files["candidate.release.json"])["components"]
        cases = {
            "missing role": (
                "release-17",
                {k: v for k, v in parts.items() if k != FIRMWARE},
                "component roles",
            ),
            "extra role": ("release-17", {**parts, "extra": parts[AGENT]}, "component roles"),
            "unhashed reference": ("release-17", {**parts, AGENT: "hosted-model-name"}, "component digest"),
            "one name, two manifests": (
                "release-16",
                parts,
                "one release name covers two different manifests",
            ),
        }
        for label, (name, components, reason) in cases.items():
            with self.subTest(label):
                self.fx.release("candidate", name, components)
                self.refuse(reason)

    def test_manifest_shape(self):
        path = "candidate.release.json"
        good = json.loads(self.fx.files[path])
        for change, reason in (
            ({"note": "x"}, "manifest requires exactly"),
            ({"schema": linkage.RUN}, "unsupported schema"),
            ({"origin": "provided"}, "unsupported origin"),
            ({"release": "not a name"}, "invalid release name"),
        ):
            with self.subTest(change=change):
                self.fx.files[path] = canonical_bytes({**good, **change}) + b"\n"
                self.refuse(f"candidate release: {reason}")

    def test_ambiguous_json(self):
        path = "candidate.release.json"
        raw = self.fx.files[path]
        for label, edited, reason in (
            (
                "duplicate key",
                raw.replace(b'"release":', b'"release":"release-0","release":'),
                "candidate release",
            ),
            ("reformatted", json.dumps(json.loads(raw), indent=1).encode(), "canonical"),
        ):
            with self.subTest(label):
                self.fx.files[path] = edited
                self.refuse(reason)


class StatementTests(Case):
    def test_substituted_bytes(self):
        for role in (AGENT, FIRMWARE):
            for name in ("baseline.report", "candidate.report", "comparison.out"):
                with self.subTest(role=role, name=name):
                    path = f"{role}/{name}"
                    self.refuse(
                        "differs? from.*bytes", files={**self.fx.files, path: self.fx.files[path] + b" "}
                    )

    def test_edited_statement_without_a_new_signature(self):
        path = "firmware/candidate.run.json"
        envelope = json.loads(self.fx.files[path])
        envelope["body"]["run"] = "firmware.candidate.9"
        for label, digest in (("stale digest", envelope["sha256"]), ("fresh digest", None)):
            with self.subTest(label):
                envelope["sha256"] = digest or sha256_bytes(canonical_bytes(envelope["body"]))
                self.fx.files[path] = canonical_bytes(envelope) + b"\n"
                self.refuse("firmware candidate run.*(digest|signature)")

    def test_outsider_using_a_trusted_name(self):
        path = "firmware/candidate.run.json"
        self.fx.sign(path, self.fx.body(path), seed=os.urandom(32))
        self.refuse("firmware candidate run.*untrusted key")

    def test_outsider_claiming_a_trusted_key(self):
        path = "firmware/candidate.run.json"
        trusted = json.loads(self.fx.files[path])["key"]
        self.fx.sign(path, self.fx.body(path), seed=os.urandom(32))
        envelope = json.loads(self.fx.files[path])
        envelope["key"] = trusted
        self.fx.files[path] = canonical_bytes(envelope) + b"\n"
        self.refuse("firmware candidate run.*signature")

    def test_one_runner_cannot_speak_for_another(self):
        path = "firmware/candidate.run.json"
        body = self.fx.body(path)
        agent, bench = "synthetic-agent-runner", "synthetic-bench-runner"
        for claimed, actual, reason in (
            (agent, agent, "untrusted key"),
            (bench, agent, "untrusted key"),
            (agent, bench, "names another signer"),
        ):
            with self.subTest(claimed=claimed, actual=actual):
                self.fx.sign(path, {**body, "signer": claimed}, signer=actual)
                self.refuse(f"firmware candidate run.*{reason}")

    def test_signature_made_without_this_protocol_prefix(self):
        path = "firmware/candidate.run.json"
        envelope = json.loads(self.fx.files[path])
        raw = ed25519.sign(self.fx._seeds["synthetic-bench-runner"], canonical_bytes(envelope["body"]))
        envelope["signature"] = base64.b64encode(raw).decode()
        self.fx.files[path] = canonical_bytes(envelope) + b"\n"
        self.refuse("firmware candidate run.*signature")

    def test_envelope_digest_must_match_even_under_a_valid_signature(self):
        path = "firmware/candidate.run.json"
        envelope = {**json.loads(self.fx.files[path]), "sha256": sha256_bytes(b"other")}
        self.fx.files[path] = canonical_bytes(envelope) + b"\n"
        self.refuse("firmware candidate run: statement digest mismatch")

    def test_authentic_statement_that_is_not_an_object(self):
        path = "firmware/candidate.run.json"
        self.fx.sign(path, [], signer="synthetic-bench-runner")
        self.refuse("firmware candidate run: statement requires exactly")

    def test_malformed_envelopes(self):
        path = "firmware/candidate.run.json"
        good = json.loads(self.fx.files[path])
        for label, bad in {
            "extra field": {**good, "note": "x"},
            "no signature": {k: v for k, v in good.items() if k != "signature"},
            "body not an object": {**good, "body": []},
            "signature not text": {**good, "signature": 7},
            "signature not base64": {**good, "signature": "%%%"},
            "short signature": {**good, "signature": "AAAA"},
            # Both decode to the same 64 bytes. Accept one spelling only.
            "second signature spelling": {**good, "signature": good["signature"][:-3] + "%s=="},
        }.items():
            if label == "second signature spelling":
                alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
                other = alphabet[alphabet.index(good["signature"][-3]) + 1]
                bad["signature"] = bad["signature"] % other
                self.assertEqual(base64.b64decode(bad["signature"]), base64.b64decode(good["signature"]))
            with self.subTest(label):
                self.fx.files[path] = canonical_bytes(bad) + b"\n"
                self.refuse("firmware candidate run")

    def test_trusted_runner_statement_about_something_else(self):
        """Authentic signatures over claims that do not fit this release, role, tool or mode."""
        parts = json.loads(self.fx.files["candidate.release.json"])["components"]
        for change, reason in (
            ({"release": self.fx.pins[0]}, "other release"),
            ({"release": sha256_bytes(b"unknown")}, "different release"),
            ({"role": AGENT}, "role"),
            ({"component": parts[AGENT]}, "different component"),
            ({"component": sha256_bytes(b"other firmware")}, "different component"),
            ({"tool": "synthetic.other/v1"}, "tool"),
            ({"mode": "hardware"}, "mode"),
            ({"origin": "provided"}, "origin"),
            ({"schema": linkage.COMPARISON}, "schema"),
            ({"run": "not an id"}, "run ID"),
            ({"note": "x"}, "requires exactly"),
        ):
            with self.subTest(change=change):
                saved = self.fx.files["firmware/candidate.run.json"]
                self.fx.resign("firmware/candidate.run.json", **change)
                self.refuse(f"firmware candidate run.*{reason}")
                self.fx.files["firmware/candidate.run.json"] = saved

    def test_run_id_reused_across_roles(self):
        report = self.fx.files["firmware/baseline.report"]
        self.fx.report(FIRMWARE, "baseline", report, run="agent_model.baseline.1")
        self.fx.compare(FIRMWARE, b"SYNTHETIC comparison\n")
        self.refuse("firmware baseline run: reuses a run ID")


class IsolatedRunCheckTests(Case):
    """A freshly signed comparison matches each forged run, so only the named run check can refuse it."""

    PATH = "firmware/candidate.run.json"
    RUNNER = "synthetic-bench-runner"

    def compare_afresh(self):
        self.fx.compare(FIRMWARE, self.fx.files["firmware/comparison.out"])
        bound = self.fx.body("firmware/comparison.json")["inputs"]
        self.assertEqual(bound[1]["run"], sha256_bytes(self.fx.files[self.PATH]))

    def control(self):
        """The same steps with nothing changed must verify, or the refusal below would mean nothing."""
        body = self.fx.body(self.PATH)
        self.fx.sign(self.PATH, body, signer=self.RUNNER)
        self.compare_afresh()
        self.assertEqual(self.verify()["status"], CLEAR)
        return body

    def refuse_exactly(self, reason):
        self.compare_afresh()
        with self.assertRaises(LinkageError) as caught:
            self.verify()
        self.assertEqual(str(caught.exception), f"firmware candidate run: {reason}")

    def forge(self, field, value, reason):
        body = self.control()
        self.assertNotEqual(body[field], value)
        self.fx.sign(self.PATH, {**body, field: value}, signer=self.RUNNER)
        self.refuse_exactly(reason)

    def test_signature(self):
        body = self.control()
        good = json.loads(self.fx.files[self.PATH])
        self.fx.sign(self.PATH, body, seed=os.urandom(32))
        forged = {**good, "signature": json.loads(self.fx.files[self.PATH])["signature"]}
        self.assertNotEqual(forged, good)
        self.fx.files[self.PATH] = canonical_bytes(forged) + b"\n"
        self.refuse_exactly("invalid signature")

    def test_signer(self):
        self.forge("signer", "synthetic-agent-runner", "names another signer")

    def test_tool(self):
        self.forge("tool", "synthetic.other/v1", "used a different tool")

    def test_mode(self):
        self.forge("mode", "hardware", "used a different mode")

    def test_role(self):
        self.forge("role", AGENT, "covers a different role")

    def test_component(self):
        self.forge("component", sha256_bytes(b"other firmware"), "names a different component")

    def test_run_id(self):
        self.forge("run", "not an id", "invalid run ID")

    def test_origin(self):
        reason = "unsupported origin; this experiment is synthetic only"
        self.forge("origin", "provided", reason)


class ComparisonTests(Case):
    def test_trusted_comparer_statement_that_does_not_fit(self):
        path = "firmware/comparison.json"
        one, two = self.fx.inputs(FIRMWARE)
        other = sha256_bytes(b"unrelated")
        for change, reason in (
            ({"inputs": [two, one]}, "swapped"),
            ({"inputs": [one, one]}, "different release"),
            ({"inputs": [one, {**two, "report": other}]}, "different report"),
            ({"inputs": [one, {**two, "run": other}]}, "different run"),
            ({"inputs": [one]}, "two ordered inputs"),
            ({"inputs": [one, two, two]}, "two ordered inputs"),
            ({"inputs": {}}, "two ordered inputs"),
            ({"role": AGENT}, "role"),
            ({"tool": linkage.ATLAS_PAIR}, "tool"),
            ({"mode": "hardware"}, "mode"),
            ({"reference": other}, "reference"),
        ):
            with self.subTest(change=reason):
                saved = self.fx.files[path]
                self.fx.resign(path, **change)
                self.refuse(f"firmware comparison.*{reason}")
                self.fx.files[path] = saved

    def test_atlas_comparison_is_recomputed_even_when_the_comparer_is_trusted(self):
        flipped = self.fx.files[f"{AGENT}/comparison.out"].replace(b'"regression"', b'"stable"')
        self.fx.compare(AGENT, flipped)
        self.refuse("agent_model comparison disagrees with ATLAS recomputation")

    def test_reference_substitution(self):
        self.fx.files[f"{AGENT}/reference"] += b"ticket-13,escalate,\n"
        self.refuse("agent_model reference differs from the policy")

    def test_unusable_answers_are_a_refusal(self):
        self.fx.report(AGENT, "candidate", b"not,an,export\n")
        self.fx.compare(AGENT, b"anything")
        self.refuse("agent_model comparison cannot be recomputed")


class PolicyTests(Case):
    def test_policy_must_be_unambiguous(self):
        def change(**kw):
            return {**self.fx.policy, **kw}

        signers, evidence = self.fx.policy["signers"], self.fx.policy["evidence"]
        first = signers["synthetic-agent-runner"]
        firmware = evidence[FIRMWARE]
        for label, policy, reason in (
            ("shared key", change(signers={**signers, "synthetic-bench-runner": first}), "distinct key"),
            ("real-looking signer", change(signers={**signers, "acme-ci": "00" * 32}), "synthetic- signer"),
            ("bad key", change(signers={**signers, "synthetic-comparer": "zz"}), "public key"),
            ("origin", change(origin="provided"), "origin"),
            ("schema", change(schema="other"), "schema"),
            ("no evidence", change(evidence={}), "evidence"),
            ("unknown role", change(evidence={**evidence, "other": firmware}), "role"),
            ("role list shape", change(roles={r: 1 for r in self.fx.policy["roles"]}), "invalid role list"),
            ("role name", change(roles=[*self.fx.policy["roles"], "../up"]), "invalid role"),
            ("signer list shape", change(signers=[]), "invalid signers"),
            ("signer name", change(signers={**signers, "synthetic-a b": "00" * 32}), "invalid signer name"),
            (
                "source field",
                change(evidence={**evidence, FIRMWARE: {**firmware, "note": "x"}}),
                "source requires exactly",
            ),
            (
                "tool name",
                change(evidence={**evidence, FIRMWARE: {**firmware, "run_tool": "EAIV"}}),
                "invalid run_tool",
            ),
            (
                "mode name",
                change(evidence={**evidence, FIRMWARE: {**firmware, "run_mode": ""}}),
                "invalid run_mode",
            ),
            ("repeated role", change(roles=[AGENT, FIRMWARE, FIRMWARE]), "role"),
            (
                "unknown runner",
                change(evidence={**evidence, FIRMWARE: {**firmware, "runner": "synthetic-x"}}),
                "signer",
            ),
            (
                "unusable replay key",
                change(evidence={**evidence, FIRMWARE: {**firmware, "reference": "sha256:" + "0" * 64}}),
                "reference",
            ),
            (
                "missing replay key",
                change(evidence={**evidence, AGENT: {**evidence[AGENT], "reference": None}}),
                "reference",
            ),
            ("extra field", change(note="x"), "requires exactly"),
            (
                "unstated release rule",
                {k: v for k, v in self.fx.policy.items() if k != "distinct_releases"},
                "exactly",
            ),
            ("vague release rule", change(distinct_releases="no"), "distinct_releases"),
        ):
            with self.subTest(label):
                self.refuse(f"policy.*{reason}", policy=json.dumps(policy).encode())

    def test_policy_that_is_not_json(self):
        self.refuse("policy", policy=b"\xff")

    def test_small_order_key_would_let_anyone_sign(self):
        identity = b"\x01" + bytes(31)
        self.assertTrue(ed25519.verify(identity, b"anything at all", identity + bytes(32)))
        self.fx.policy["signers"]["synthetic-bench-runner"] = identity.hex()
        self.refuse("policy.*public key")


class KnownLimitTests(Case):
    """These are accepted on purpose. A valid signature is not evidence that a test happened."""

    def test_trusted_runner_can_sign_an_unrelated_report(self):
        self.fx.report(FIRMWARE, "candidate", b"SYNTHETIC: nobody loaded this firmware\n")
        self.fx.compare(FIRMWARE, b"SYNTHETIC: unrelated\n")
        result = self.verify()
        self.assertEqual(result["status"], CLEAR)
        self.assertIs(result["proves_execution"], False)

    def opaque(self, original):
        """Signed EAIV-shaped output is not read: only the exact statement digest may follow an edit."""
        self.assertIs(original["passed"], False)
        first, digests = None, set()
        for label, change in (
            ("as emitted", {}),
            ("verdict flipped", {"passed": True}),
            ("labels as paths", {"baseline": "runs/a/report.json", "current": "runs/b/report.json"}),
            ("labels swapped", {"baseline": original["current"], "current": original["baseline"]}),
        ):
            with self.subTest(change=label):
                output = json.dumps({**original, **change}).encode()
                if digests:
                    self.refuse(
                        "differs from the output bytes",
                        files={**self.fx.files, "firmware/comparison.out": output},
                    )
                self.fx.compare(FIRMWARE, output)
                result = self.verify()
                digest = result["components"][FIRMWARE].pop("comparison_statement")
                self.assertEqual(digest, sha256_bytes(self.fx.files["firmware/comparison.json"]))
                self.assertNotIn(digest, digests)
                digests.add(digest)
                first = first or result
                self.assertEqual(result, first)
                self.assertNotRegex(json.dumps(result), "passed|HOLD|READY|report.json")

    def test_eaiv_shaped_verdicts_and_labels_are_uninterpreted_but_still_bound(self):
        self.opaque(EAIV_SHAPED)

    @unittest.skipUnless(WORKSHOP.is_dir(), "needs the Review Workshop fixtures")
    def test_workshop_eaiv_fixtures_are_uninterpreted_but_still_bound(self):
        for name in ("synthetic-comparison", "export-e378223", "statuses-e378223", "emitted-mixed-synthetic"):
            with self.subTest(name=name):
                self.opaque(json.loads((WORKSHOP / f"eaiv-{name}.json").read_bytes()))

    def test_recomputing_uses_the_bundles_reference_and_cannot_show_that_it_is_right(self):
        """The policy pins the reference bytes. It says nothing about their truth or independence."""
        self.assertIn(f"{AGENT}/reference", self.fx.files)
        answers = [self.fx.files[f"{AGENT}/{side}.report"] for side in SIDES]
        self.assertIn(b'"regression"', self.fx.files[f"{AGENT}/comparison.out"])
        # A key copied from the candidate's own answers marks every one of them correct.
        self.fx.files[f"{AGENT}/reference"] = answers[1]
        self.fx.compare(AGENT, movements(answers[1], *answers)[1])
        self.assertNotIn(b'"regression"', self.fx.files[f"{AGENT}/comparison.out"])
        self.refuse("agent_model reference differs from the policy")
        self.fx.policy["evidence"][AGENT]["reference"] = sha256_bytes(answers[1])
        self.fx.compare(AGENT, self.fx.files[f"{AGENT}/comparison.out"])
        result = self.verify()
        self.assertEqual(result["components"][AGENT]["comparison"], "RECOMPUTED")
        self.assertIn(
            "that a reference is correct or independent; RECOMPUTED only means consistent with the pinned bytes",
            result["not_established"],
        )

    def test_run_order_within_one_release_is_only_the_comparers_word(self):
        """With one pin on both sides, no other trusted input says which run is the baseline."""
        self.rerun()
        output = self.fx.files["firmware/comparison.out"]
        order = [r["run"] for r in self.verify()["components"][FIRMWARE]["runs"]]
        self.swap("firmware/run.json", "firmware/report")
        self.fx.compare(FIRMWARE, output)
        self.assertEqual([r["run"] for r in self.verify()["components"][FIRMWARE]["runs"]], order[::-1])


class FreshnessTests(Case):
    """Without a caller expectation, presenting old valid evidence again is NOT detected."""

    def newer_session(self):
        self.fx = self.fx.later()

    def test_result_never_claims_freshness(self):
        result = self.verify()
        self.assertEqual(result["freshness"], "NOT_CHECKED")
        self.assertIn("previously valid bundle", " ".join(result["not_established"]))

    def test_whole_earlier_bundle_still_verifies(self):
        old = dict(self.fx.files)
        self.newer_session()
        self.assertNotEqual(old, self.fx.files)
        for files in (old, self.fx.files):
            self.assertEqual(self.verify(files=files)["freshness"], "NOT_CHECKED")

    def test_one_tools_whole_earlier_evidence_set_can_be_mixed_in(self):
        old = {k: v for k, v in self.fx.files.items() if k.startswith("firmware/")}
        self.newer_session()
        result = self.verify(files={**self.fx.files, **old})
        ids = {role: result["components"][role]["runs"][0]["run"] for role in (AGENT, FIRMWARE)}
        self.assertEqual(ids, {AGENT: "agent_model.baseline.2", FIRMWARE: "firmware.baseline.1"})

    def test_single_earlier_statement_mixed_in_is_refused(self):
        old = dict(self.fx.files)
        self.newer_session()
        for name in ("baseline.run.json", "candidate.run.json", "comparison.json"):
            with self.subTest(name):
                path = f"firmware/{name}"
                self.refuse("firmware comparison.*different run", files={**self.fx.files, path: old[path]})


class CommandCase(Case):
    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory(prefix="PRIVATE_CANARY_")
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name) / "example"

    def command(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["review", "experimental-linkage", *map(str, args)])
        self.assertNotIn("PRIVATE_CANARY", out.getvalue() + err.getvalue())
        return code, out.getvalue(), err.getvalue()

    def check(self, *, bundle="bundle", policy=None, expectation=None):
        baseline, candidate = self.fx.pins
        policy = policy or self.out / "trust/policy.json"
        extra = ("--expectation", expectation) if expectation else ()
        args = (
            "verify",
            self.out / bundle,
            "--policy",
            policy,
            "--baseline-pin",
            baseline,
            "--candidate-pin",
            candidate,
            *extra,
        )
        return self.command(*args)

    def refused(self, reason, **kwargs):
        code, out, err = self.check(**kwargs)
        self.assertEqual((code, out), (2, ""))
        self.assertRegex(err, f"^review refused: .*{reason}")


class LoaderTests(CommandCase):
    """Nothing in a bundle is skipped. Each case starts and ends with the same folder verifying."""

    def setUp(self):
        super().setUp()
        self.fx.write(self.out)
        self.accepted()
        self.addCleanup(self.accepted)  # Runs before the folder is removed.

    def accepted(self):
        code, out, err = self.check()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["status"], CLEAR)

    def refuse_exactly(self, reason):
        self.assertEqual(self.check(), (2, "", f"review refused: {reason}\n"))

    def test_extra_empty_folder(self):
        for top, deepest in (("extra", "."), ("firmware/extra", "."), ("extra", "deeper")):
            with self.subTest(top=top, deepest=deepest):
                folder = self.out / "bundle" / top
                (folder / deepest).mkdir(parents=True)
                try:
                    self.refuse_exactly(BUNDLE_REASON)
                finally:
                    shutil.rmtree(folder)

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, "root and Windows ignore folder permissions")
    def test_extra_folder_that_cannot_be_read(self):
        folder = self.out / "bundle/extra"
        folder.mkdir()
        (folder / "candidate.run.json").write_bytes(b"{}")
        self.refuse_exactly("unexpected evidence: 1 extra file(s)")
        for mode in (0o000, 0o100, 0o400):
            with self.subTest(mode=oct(mode)):
                folder.chmod(mode)
                try:
                    self.refuse_exactly(BUNDLE_REASON)
                finally:
                    folder.chmod(0o700)
        (folder / "candidate.run.json").unlink()
        folder.rmdir()


class CommandTests(CommandCase):
    def test_written_example_verifies(self):
        self.fx.write(self.out)
        code, out, err = self.check()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["status"], CLEAR)

    def test_example_command_prints_usable_pins_and_never_overwrites(self):
        code, out, _ = self.command("demo", "--out", self.out)
        self.assertEqual(code, 0)
        pins = json.loads(out)
        before = {p: p.read_bytes() for p in self.out.rglob("*") if p.is_file()}
        manifest = (self.out / "bundle/baseline.release.json").read_bytes()
        self.assertEqual(pins["baseline_pin"], sha256_bytes(manifest))
        code, out, err = self.command("demo", "--out", self.out)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("cannot create", err)
        self.assertEqual({p: p.read_bytes() for p in self.out.rglob("*") if p.is_file()}, before)

    def test_no_signing_seed_is_written(self):
        self.fx.write(self.out)
        written = b"".join(p.read_bytes() for p in self.out.rglob("*") if p.is_file())
        for seed in self.fx._seeds.values():
            for form in (seed, seed.hex().encode(), base64.b64encode(seed)):
                self.assertNotIn(form, written)

    def test_policy_inside_the_bundle_is_refused(self):
        self.fx.write(self.out)
        inside = self.out / "bundle/policy.json"
        inside.write_bytes((self.out / "trust/policy.json").read_bytes())
        self.refused("outside the evidence bundle", policy=inside)

    def test_policy_hidden_in_an_opaque_bundle_file_is_refused(self):
        self.fx.write(self.out)
        inside = self.out / "bundle/firmware/comparison.out"
        inside.write_bytes((self.out / "trust/policy.json").read_bytes())
        self.refused("outside the evidence bundle", policy=inside)

    def test_expectation_inside_the_bundle_is_refused(self):
        self.fx.write(self.out)
        inside = self.out / "bundle/firmware/comparison.out"
        inside.write_bytes((self.out / "trust/expectation.json").read_bytes())
        self.refused("outside the evidence bundle", expectation=inside)

    def test_unusable_expectation_is_a_refusal_not_an_unchecked_result(self):
        self.fx.write(self.out)
        self.refused("cannot read", expectation=self.out / "absent.json")
        empty = self.out / "empty.json"
        empty.touch()
        self.refused("cannot read", expectation=empty)

    def test_files_in_a_cache_folder_are_not_silently_skipped(self):
        self.fx.write(self.out)
        hidden = self.out / "bundle/__pycache__"
        hidden.mkdir()
        (hidden / "candidate.run.json").write_bytes(b"{}")
        self.refused("unexpected evidence: 1 extra")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs named pipes")
    def test_special_file_is_not_silently_skipped(self):
        self.fx.write(self.out)
        os.mkfifo(self.out / "bundle/pipe")
        self.refused("cannot read")

    @unittest.skipIf(os.name == "nt", "symlinks need privileges on Windows")
    def test_symlinked_bundle_folder_is_refused(self):
        self.fx.write(self.out)
        (self.out / "bundle").rename(self.out / "elsewhere")
        (self.out / "bundle").symlink_to(self.out / "elsewhere", target_is_directory=True)
        self.refused("cannot read")

    def test_unreadable_inputs(self):
        self.refused("cannot read")
        self.fx.write(self.out)
        (self.out / "bundle").rename(self.out / "moved")
        self.refused("cannot read")
        (self.out / "moved").rename(self.out / "bundle")
        self.refused("cannot read", policy=self.out / "absent.json")

    def test_entry_limit_fits_the_largest_policy(self):
        roles = {f"part_{n}": {"compare_tool": linkage.ATLAS_PAIR} for n in range(contract.MAX_PRODUCERS)}
        self.assertEqual(len(linkage._expected_files(roles)) + len(roles), linkage.MAX_ENTRIES)

    @unittest.skipIf(os.name == "nt", "symlinks need privileges on Windows")
    def test_symlink_loop_is_a_refusal(self):
        self.fx.write(self.out)
        loop = self.out / "loop.json"
        loop.symlink_to(loop)
        self.refused("cannot read", policy=loop)
        self.refused("cannot read", expectation=loop)

    def test_oversized_bundle_is_not_read(self):
        self.fx.write(self.out)
        for number in range(linkage.MAX_ENTRIES):
            (self.out / f"bundle/{number}").write_bytes(b"x")
        self.refused("cannot read")

    @unittest.skipIf(os.name == "nt", "symlinks need privileges on Windows")
    def test_symlinked_evidence_is_refused(self):
        self.fx.write(self.out)
        report = self.out / "bundle/firmware/baseline.report"
        report.rename(self.out / "elsewhere")
        report.symlink_to(self.out / "elsewhere")
        self.refused("cannot read")


if __name__ == "__main__":
    unittest.main()
