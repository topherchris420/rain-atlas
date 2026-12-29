"""Isolated policy, manifest and parsing checks. SYNTHETIC only.

Every case starts from a bundle that verifies. One thing changes, then every run and comparison
statement is signed again to match it, so the refusal must come from the check under test.
"""

import base64
import copy
import json
import os
import unittest

from test_linkage import CLEAR, Case

from rain_atlas.blackglass.signing import ed25519_ref as ed25519
from rain_atlas.canonical import canonical_bytes, sha256_bytes
from rain_atlas.review import contract, linkage
from rain_atlas.review.linkage import SIDES, LinkageError
from rain_atlas.review.linkage_example import AGENT, FIRMWARE, UNTESTED

AGENT_RUNNER, BENCH_RUNNER, COMPARER = (
    "synthetic-agent-runner",
    "synthetic-bench-runner",
    "synthetic-comparer",
)
MANIFEST = "candidate.release.json"
ORIGIN_REASON = "unsupported origin; this experiment is synthetic only"
SOURCE_REASON = (
    "evidence source requires exactly these fields: "
    "run_tool run_mode runner compare_tool compare_mode comparer reference"
)


class Isolated(Case):
    def setUp(self):
        super().setUp()
        self.accepted()

    def settle(self):
        """Sign fresh statements, and confirm every comparison binds exactly the current evidence."""
        self.fx.rebind()
        for role in self.fx.policy["evidence"]:
            self.assertEqual(self.fx.body(f"{role}/comparison.json")["inputs"], self.fx.inputs(role))

    def accepted(self):
        self.settle()
        self.assertEqual(self.verify()["status"], CLEAR)

    def refuse_exactly(self, message, **kwargs):
        with self.assertRaises(LinkageError) as caught:
            self.verify(**kwargs)
        self.assertEqual(str(caught.exception), message)


class PolicyGuardTests(Isolated):
    def refused(self, reason, *, settle=True):
        if settle:
            self.settle()
        self.refuse_exactly(f"policy: {reason}")

    def source(self, role=FIRMWARE):
        return self.fx.policy["evidence"][role]

    def use_roles(self, roles):
        """List these roles in the policy and in both manifests."""
        self.fx.policy["roles"] = roles
        for number, side in enumerate(SIDES, 16):
            known = json.loads(self.fx.files[f"{side}.release.json"])["components"]
            parts = {role: known.get(role, sha256_bytes(role.encode())) for role in roles}
            self.fx.release(side, f"release-{number}", parts)

    def rename_signer(self, old, new):
        self.fx._seeds[new] = self.fx._seeds[old]
        self.fx.policy["signers"][new] = self.fx.policy["signers"].pop(old)
        for source in self.fx.policy["evidence"].values():
            for part in ("runner", "comparer"):
                source[part] = new if source[part] == old else source[part]

    def test_extra_field(self):
        self.fx.policy["note"] = "x"
        self.refused(
            "document requires exactly these fields: schema origin distinct_releases roles evidence signers"
        )

    def test_schema(self):
        self.fx.policy["schema"] = linkage.EXPECTATION
        self.refused("unsupported schema")

    def test_origin(self):
        self.fx.policy["origin"] = "provided"
        self.refused(ORIGIN_REASON)

    def test_distinct_releases_must_be_explicit(self):
        for value in ("no", 0, 1, None):
            with self.subTest(value=value):
                self.fx.policy["distinct_releases"] = value
                self.refused("distinct_releases must be true or false")

    def test_role_list_type(self):
        self.fx.policy["roles"] = dict.fromkeys(self.fx.policy["roles"], 1)
        self.refused("invalid role list")

    def test_role_list_limit(self):
        most = [AGENT, FIRMWARE, *(f"part_{n}" for n in range(contract.MAX_PRODUCERS - 2))]
        self.use_roles(most)
        self.accepted()
        self.use_roles([*most, "one_more"])
        self.refused("invalid role list")

    def test_role_name(self):
        for name in ("../up", "Boot", "boot loader", ""):
            with self.subTest(name=name):
                self.use_roles([AGENT, FIRMWARE, name])
                self.refused("invalid role")

    def test_repeated_role(self):
        self.fx.policy["roles"].append(UNTESTED)
        self.refused("repeated role")

    def test_signers_type(self):
        self.fx.policy["signers"] = []
        self.refused("invalid signers", settle=False)

    def test_signer_name(self):
        self.rename_signer(COMPARER, "synthetic-comparer two")
        self.refused("invalid signer name")

    def test_signer_not_labelled_synthetic(self):
        self.rename_signer(COMPARER, "synthetic-other")
        self.accepted()
        self.rename_signer("synthetic-other", "release-ci")
        self.refused("only a clearly named synthetic- signer is supported")

    def test_second_spelling_of_a_key(self):
        self.fx.policy["signers"][COMPARER] = self.fx.policy["signers"][COMPARER].upper()
        self.refused("invalid public key")

    def test_unusable_key_even_if_unused(self):
        self.fx.policy["signers"]["synthetic-spare"] = ed25519.public_key(os.urandom(32)).hex()
        self.accepted()
        off_curve = next(
            key
            for key in (bytes([n]) + bytes(31) for n in range(2, 99))
            if not ed25519._point_decompress(key)
        )
        self.fx.policy["signers"]["synthetic-spare"] = off_curve.hex()
        self.refused("invalid public key")

    def test_small_order_key_that_anyone_could_sign_for(self):
        """One fixed signature verifies every message under this key, with no private key at all."""
        weak = b"\x01" + bytes(31)
        anyone = base64.b64encode(weak + bytes(32)).decode()
        self.fx.policy["signers"][BENCH_RUNNER] = weak.hex()
        for side in SIDES:
            path = f"firmware/{side}.run.json"
            forged = {**json.loads(self.fx.files[path]), "key": sha256_bytes(weak), "signature": anyone}
            self.fx.files[path] = canonical_bytes(forged) + b"\n"
        self.fx.compare(FIRMWARE, self.fx.files["firmware/comparison.out"])
        self.refused("invalid public key", settle=False)

    def test_one_key_under_two_names(self):
        self.fx._seeds[BENCH_RUNNER] = self.fx._seeds[COMPARER]
        self.fx.policy["signers"][BENCH_RUNNER] = self.fx.policy["signers"][COMPARER]
        self.refused("each signer needs a distinct key")

    def test_no_tested_role(self):
        self.fx.policy["evidence"] = {}
        self.fx.files = {name: data for name, data in self.fx.files.items() if "/" not in name}
        self.refused("evidence names no tested role")

    def test_evidence_type(self):
        self.fx.policy["evidence"] = [AGENT, FIRMWARE]
        self.refused("evidence names no tested role", settle=False)

    def test_evidence_for_an_unlisted_role(self):
        self.fx.policy["roles"].remove(FIRMWARE)
        self.refused("evidence names an unlisted role")

    def test_source_extra_field(self):
        self.source()["note"] = "x"
        self.refused(SOURCE_REASON)

    def test_tool_names(self):
        for field in ("run_tool", "compare_tool"):
            for value in ("EAIV", "synthetic.tool", "synthetic.tool/v0"):
                with self.subTest(field=field, value=value):
                    saved, self.source()[field] = self.source()[field], value
                    self.refused(f"invalid {field}")
                    self.source()[field] = saved

    def test_mode_names(self):
        for field in ("run_mode", "compare_mode"):
            for value in ("", "two words", "-flag"):
                with self.subTest(field=field, value=value):
                    saved, self.source()[field] = self.source()[field], value
                    self.refused(f"invalid {field}")
                    self.source()[field] = saved

    def test_signer_reference_type(self):
        for field in ("runner", "comparer"):
            with self.subTest(field=field):
                saved, self.source()[field] = self.source()[field], [BENCH_RUNNER]
                self.refused(f"invalid {field}", settle=False)
                self.source()[field] = saved

    def test_unknown_signer(self):
        for field in ("runner", "comparer"):
            with self.subTest(field=field):
                saved, self.source()[field] = self.source()[field], "synthetic-unlisted"
                self.refused("evidence names an unknown signer", settle=False)
                self.source()[field] = saved

    def test_atlas_comparison_needs_a_reference(self):
        for value in (None, "reference.csv", self.source(AGENT)["reference"].upper()):
            with self.subTest(value=value):
                self.source(AGENT)["reference"] = value
                self.refused("invalid reference digest")

    def test_reference_that_nothing_would_check(self):
        self.source()["reference"] = sha256_bytes(self.fx.key)
        self.refused("a reference is only supported for the ATLAS comparison")

    def test_document_size(self):
        raw = json.dumps(self.fx.policy).encode()
        full = raw + b" " * (contract.MAX_JSON - len(raw))
        self.assertEqual(self.verify(policy=full)["status"], CLEAR)
        self.refuse_exactly("policy: JSON document is too large", policy=full + b" ")


class ManifestGuardTests(Isolated):
    """Pins follow the edited manifest, and trusted signers name it, unless a test says otherwise."""

    def setUp(self):
        super().setUp()
        self.value = json.loads(self.fx.files[MANIFEST])

    def store(self, raw=None):
        self.fx.files[MANIFEST] = raw or canonical_bytes(self.value) + b"\n"
        self.settle()

    def refused(self, reason):
        self.store()
        self.refuse_exactly(f"candidate release: {reason}")

    def test_extra_field(self):
        self.value["note"] = "x"
        self.refused("manifest requires exactly these fields: schema origin release components")

    def test_schema(self):
        self.value["schema"] = linkage.RUN
        self.refused("unsupported schema")

    def test_origin(self):
        self.value["origin"] = "provided"
        self.refused(ORIGIN_REASON)

    def test_release_name(self):
        for name in ("release 17", "", "../17", "-17"):
            with self.subTest(name=name):
                self.value["release"] = name
                self.refused("invalid release name")

    def test_component_role_the_policy_does_not_list(self):
        self.value["components"]["extra"] = sha256_bytes(b"extra")
        self.refused("component roles differ from the policy")

    def test_missing_untested_component_role(self):
        del self.value["components"][UNTESTED]
        self.refused("component roles differ from the policy")

    def test_components_type(self):
        self.value["components"] = list(self.value["components"])
        self.fx.files[MANIFEST] = canonical_bytes(self.value) + b"\n"
        self.refuse_exactly("candidate release: component roles differ from the policy")

    def test_component_must_be_a_digest_even_if_untested(self):
        for digest in ("hosted-model-name", "", "sha256:" + "A" * 64, "0" * 64):
            with self.subTest(digest=digest):
                self.value["components"][UNTESTED] = digest
                self.refused("invalid component digest")

    def test_one_canonical_spelling(self):
        good = canonical_bytes(self.value) + b"\n"
        backwards = dict(reversed(self.value.items()))
        for label, raw in {
            "no final newline": good[:-1],
            "two final newlines": good + b"\n",
            "Windows newline": good[:-1] + b"\r\n",
            "indented": json.dumps(self.value, indent=1, sort_keys=True).encode() + b"\n",
            "other field order": json.dumps(backwards, separators=(",", ":")).encode() + b"\n",
            "escaped letter": good.replace(b"release-17", b"\\u0072elease-17"),
        }.items():
            with self.subTest(label):
                self.assertEqual(json.loads(raw), self.value)
                self.assertNotEqual(raw, good)
                self.store(raw)
                self.refuse_exactly("candidate release: not canonical JSON")

    def test_one_name_for_two_manifests(self):
        self.value["release"] = json.loads(self.fx.files["baseline.release.json"])["release"]
        self.store()
        self.refuse_exactly("one release name covers two different manifests")

    def test_manifest_changed_after_it_was_pinned(self):
        """Every statement still names the pinned release and its tested components."""
        pins = self.fx.pins
        for label, change in (
            ("relabelled", {"release": "release-99"}),
            ("untested part", {"components": {**self.value["components"], UNTESTED: sha256_bytes(b"other")}}),
        ):
            with self.subTest(label):
                self.fx.files[MANIFEST] = canonical_bytes({**self.value, **change}) + b"\n"
                self.refuse_exactly("candidate release differs from its expected pin", pins=pins)


class StatementGuardTests(Isolated):
    """The remaining envelope and run checks, each with a comparison signed over the edited run."""

    PATH = "firmware/candidate.run.json"

    def refused(self, reason):
        self.fx.compare(FIRMWARE, self.fx.files["firmware/comparison.out"])
        bound = self.fx.body("firmware/comparison.json")["inputs"][1]["run"]
        self.assertEqual(bound, sha256_bytes(self.fx.files[self.PATH]))
        self.refuse_exactly(f"firmware candidate run: {reason}")

    def envelope(self, **change):
        value = {**json.loads(self.fx.files[self.PATH]), **change}
        self.fx.files[self.PATH] = canonical_bytes(value) + b"\n"

    def test_envelope_extra_field(self):
        self.envelope(note="x")
        self.refused("envelope requires exactly these fields: body sha256 key signature")

    def test_envelope_names_another_key(self):
        self.envelope(key=sha256_bytes(b"another key"))
        self.refused("untrusted key for the required signer")

    def test_envelope_digest(self):
        self.envelope(sha256=sha256_bytes(b"another body"))
        self.refused("statement digest mismatch")

    def test_second_spelling_of_a_signature(self):
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
        good = json.loads(self.fx.files[self.PATH])["signature"]
        other = good[:-3] + alphabet[alphabet.index(good[-3]) + 1] + "=="
        self.assertEqual(base64.b64decode(other), base64.b64decode(good))
        self.envelope(signature=other)
        self.refused("invalid signature encoding")

    def test_statement_extra_field(self):
        self.fx.resign(self.PATH, note="x")
        self.refused(
            "statement requires exactly these fields: "
            "schema origin signer run tool mode release role component output"
        )

    def test_statement_of_another_kind(self):
        self.fx.resign(self.PATH, schema=linkage.COMPARISON)
        self.refused("unsupported schema")


class EvidenceGuardTests(Isolated):
    """Trusted signers vouch for exactly these bytes and fields, so no signature or digest check can object."""

    def test_empty_report_is_refused_even_when_signed_and_compared(self):
        self.fx.files["firmware/baseline.report"] = b""
        self.settle()
        empty = sha256_bytes(b"")
        self.assertEqual(self.fx.body("firmware/baseline.run.json")["output"], empty)
        self.assertEqual(self.fx.body("firmware/comparison.json")["inputs"][0]["report"], empty)
        self.refuse_exactly("empty evidence file")

    def test_extra_field_in_a_signed_comparison_input(self):
        path = "firmware/comparison.json"
        good = self.fx.inputs(FIRMWARE)
        self.fx.resign(path, inputs=good)
        self.assertEqual(self.verify()["status"], CLEAR)
        for index, side in enumerate(SIDES):
            with self.subTest(side=side):
                inputs = copy.deepcopy(good)
                inputs[index]["note"] = "x"
                self.fx.resign(path, inputs=inputs)
                self.refuse_exactly(
                    "firmware comparison: comparison input requires exactly these fields: release run report"
                )


class StrictJsonTests(Isolated):
    """Policy, manifest, both statements and expectation go through the same strict reader."""

    def setUp(self):
        super().setUp()
        self.documents = {
            "policy": json.dumps(self.fx.policy).encode(),
            "expectation": json.dumps(self.fx.expectation).encode(),
            "candidate release": self.fx.files[MANIFEST],
            "firmware candidate run": self.fx.files["firmware/candidate.run.json"],
            "firmware comparison": self.fx.files["firmware/comparison.json"],
        }

    def verify_with(self, label, raw):
        path = {
            "candidate release": MANIFEST,
            "firmware candidate run": "firmware/candidate.run.json",
            "firmware comparison": "firmware/comparison.json",
        }.get(label)
        if path is None:
            return self.verify(**{label: raw})
        files = {**self.fx.files, path: raw}
        pins = [sha256_bytes(files[f"{side}.release.json"]) for side in SIDES]
        return self.verify(files=files, pins=pins)

    def test_ambiguous_or_malformed_text(self):
        for label, good in self.documents.items():
            self.assertEqual(self.verify_with(label, good)["status"], CLEAR)
            for problem, raw in {
                "byte order mark": b"\xef\xbb\xbf" + good,
                "second document": good + b"{}",
                "not UTF-8": good.replace(b'"synthetic"', b'"synthetic\xff"', 1),
                "lone surrogate": good.replace(b'"synthetic"', b'"\\ud83d"', 1),
                "repeated field": good.replace(b'"origin":', b'"origin":"synthetic","origin":', 1),
                "not a number": good.replace(b'"synthetic"', b"NaN", 1),
                "infinite number": good.replace(b'"synthetic"', b"1e999", 1),
                "huge integer": good.replace(b'"synthetic"', b"9" * 5000, 1),
                "deep nesting": good.replace(b'"synthetic"', b"[" * 30000 + b"]" * 30000, 1),
                "list": b"[" + good + b"]",
                "too large": good + b" " * contract.MAX_JSON,
            }.items():
                with self.subTest(document=label, problem=problem):
                    self.assertNotEqual(raw, good)
                    with self.assertRaises(LinkageError) as caught:
                        self.verify_with(label, raw)
                    message = str(caught.exception)
                    self.assertTrue(message.startswith(f"{label}: "), message)
                    self.assertNotRegex(message, r"ud83d|\ud83d|9999")

    def test_wrong_type_anywhere_is_refused_without_crashing(self):
        """Replace every value in every document. Statements are signed again by the right signer."""

        def paths(value, at=()):
            yield at
            if isinstance(value, (dict, list)):
                for key in value if isinstance(value, dict) else range(len(value)):
                    yield from paths(value[key], (*at, key))

        def replaced(value, path, new):
            if not path:
                return new
            value = copy.deepcopy(value)
            place = value
            for key in path[:-1]:
                place = place[key]
            place[path[-1]] = new
            return value

        clean, tried = self.fx.files, 0
        for label, raw in self.documents.items():
            good = json.loads(raw)
            for path in paths(good):
                old = good
                for key in path:
                    old = old[key]
                for new in (None, True, 7, 1.5, [], {}, "\n"):
                    if new is old or path == ("distinct_releases",) and new is True:
                        continue
                    self.fx.files = dict(clean)
                    changed = replaced(good, path, new)
                    with self.subTest(document=label, path=path, new=new):
                        tried += 1
                        with self.assertRaises(LinkageError):
                            if path[:1] == ("body",):
                                self.verify_signed_again(label, changed["body"])
                            else:
                                self.verify_with(label, canonical_bytes(changed) + b"\n")
        self.assertGreater(tried, 500)

    def verify_signed_again(self, label, body):
        if label == "firmware comparison":
            self.fx.sign("firmware/comparison.json", body, signer=COMPARER)
            return self.verify()
        self.fx.sign("firmware/candidate.run.json", body, signer=BENCH_RUNNER)
        self.fx.compare(FIRMWARE, self.fx.files["firmware/comparison.out"])
        return self.verify()


if __name__ == "__main__":
    unittest.main()
