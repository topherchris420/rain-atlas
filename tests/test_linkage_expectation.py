"""Caller-supplied expected IDs. A match is a comparison result, never a claim that evidence is fresh."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_linkage import AMBIGUOUS, CLEAR, Case

from rain_atlas.canonical import sha256_bytes
from rain_atlas.review import linkage
from rain_atlas.review.linkage import SIDES, LinkageError
from rain_atlas.review.linkage_example import AGENT, FIRMWARE, UNTESTED

HERE = Path(__file__).resolve().parent
RUN_REASON = "is not the run this caller expected"
COMPARISON_REASON = "is not the comparison this caller expected"


class ExpectationCase(Case):
    def refuse_exactly(self, message, **kwargs):
        with self.assertRaises(LinkageError) as caught:
            self.verify(**kwargs)
        self.assertEqual(str(caught.exception), message)


class ResultTests(ExpectationCase):
    def test_missing_expectation_stays_explicitly_unchecked(self):
        result = self.verify()
        self.assertEqual((result["caller_expectation"], result["expectation_sha256"]), ("NOT_CHECKED", None))
        self.assertEqual(result["freshness"], "NOT_CHECKED")

    def test_match_is_reported_only_as_a_match(self):
        raw = json.dumps(self.fx.expectation).encode()
        unchecked, matched = self.verify(), self.verify(expectation=raw)
        self.assertEqual(matched["caller_expectation"], "MATCHED")
        self.assertEqual(matched["expectation_sha256"], sha256_bytes(raw))
        self.assertEqual(matched["freshness"], "NOT_CHECKED")
        changed = {name for name in matched if matched[name] != unchecked[name]}
        self.assertEqual(changed, {"caller_expectation", "expectation_sha256"})


class ReplayTests(ExpectationCase):
    """Old and new sessions share signers, releases, components and report bytes."""

    def setUp(self):
        super().setUp()
        self.old, self.new = self.fx, self.fx.later()
        self.assertEqual(self.old.pins, self.new.pins)
        for name in self.old.files:
            signed = name.endswith((".run.json", "comparison.json"))
            self.assertEqual(self.old.files[name] != self.new.files[name], signed, name)

    def test_complete_old_bundle_is_refused_against_a_new_expectation(self):
        for session in (self.old, self.new):
            result = self.verify(files=session.files, expectation=session.expectation)
            self.assertEqual((result["status"], result["caller_expectation"]), (CLEAR, "MATCHED"))
        self.refuse_exactly(
            f"agent_model baseline run: {RUN_REASON}",
            files=self.old.files,
            expectation=self.new.expectation,
        )

    def test_limit_reusing_the_old_expectation_accepts_the_old_bundle_again(self):
        """The check keeps no history. Issuing each ID once is the caller's job."""
        for _ in range(2):
            result = self.verify(files=self.old.files, expectation=self.old.expectation)
            self.assertEqual((result["caller_expectation"], result["freshness"]), ("MATCHED", "NOT_CHECKED"))

    def test_limit_different_evidence_signed_under_reused_ids_also_matches(self):
        self.fx.report(FIRMWARE, "candidate", b"SYNTHETIC: another report under the same run ID\n")
        self.fx.compare(FIRMWARE, b"SYNTHETIC: another comparison under the same ID\n")
        self.assertEqual(self.verify(expectation=self.fx.expectation)["caller_expectation"], "MATCHED")

    def test_one_roles_complete_old_evidence_is_refused(self):
        old = {name: data for name, data in self.old.files.items() if name.startswith("firmware/")}
        mixed = {**self.new.files, **old}
        self.assertEqual(self.verify(files=mixed)["status"], CLEAR)
        self.refuse_exactly(
            f"firmware baseline run: {RUN_REASON}", files=mixed, expectation=self.new.expectation
        )

    def test_old_comparison_of_the_expected_runs_is_refused(self):
        self.fx.compare(
            FIRMWARE, self.fx.files["firmware/comparison.out"], comparison="firmware.comparison.0"
        )
        self.assertEqual(self.verify()["status"], CLEAR)
        self.refuse_exactly(f"firmware comparison: {COMPARISON_REASON}", expectation=self.fx.expectation)

    def test_caller_may_expect_an_earlier_baseline_run(self):
        """Reusing a baseline is legitimate, so nothing here requires one session for every run."""
        self.fx = self.new
        report = self.fx.files["firmware/baseline.report"]
        self.fx.report(FIRMWARE, "baseline", report, run="firmware.baseline.1")
        self.fx.compare(FIRMWARE, self.fx.files["firmware/comparison.out"])
        expectation = self.fx.expectation
        self.refuse_exactly(f"firmware baseline run: {RUN_REASON}", expectation=expectation)
        expectation["expected"][FIRMWARE]["baseline"] = "firmware.baseline.1"
        self.assertEqual(self.verify(expectation=expectation)["caller_expectation"], "MATCHED")


class OrderedIdentityTests(ExpectationCase):
    def test_each_expected_identity_is_compared(self):
        self.verify(expectation=self.fx.expectation)
        for role in (AGENT, FIRMWARE):
            for step in (*SIDES, "comparison"):
                with self.subTest(role=role, step=step):
                    expectation = self.fx.expectation
                    expectation["expected"][role][step] = "issued-for-something-else"
                    message = f"{role} {step} run: {RUN_REASON}"
                    if step == "comparison":
                        message = f"{role} comparison: {COMPARISON_REASON}"
                    self.refuse_exactly(message, expectation=expectation)

    def test_same_release_rerun_with_identical_reports_follows_the_expected_order(self):
        self.rerun(identical=True)
        self.assertEqual(*self.fx.pins)
        output = self.fx.files["firmware/comparison.out"]
        result = self.verify(expectation=self.fx.expectation)
        self.assertEqual((result["status"], result["caller_expectation"]), (AMBIGUOUS, "MATCHED"))
        self.assertEqual(result["release_relation"], "SAME_RELEASE_RERUN")
        # A trusted comparer signs the opposite order. Only the caller's ordered IDs can object.
        self.swap("firmware/run.json")
        self.fx.compare(FIRMWARE, output)
        self.assertEqual(self.verify()["status"], AMBIGUOUS)
        self.refuse_exactly(f"firmware baseline run: {RUN_REASON}", expectation=self.fx.expectation)

    def test_comparison_id_cannot_be_reused_across_roles(self):
        self.fx.compare(
            FIRMWARE, self.fx.files["firmware/comparison.out"], comparison="agent_model.comparison.1"
        )
        self.refuse_exactly("firmware comparison: reuses a comparison ID")

    def test_comparison_id_format(self):
        self.fx.compare(FIRMWARE, self.fx.files["firmware/comparison.out"], comparison="not an id")
        self.refuse_exactly("firmware comparison: invalid comparison ID")


class ExpectationGuardTests(ExpectationCase):
    """The bundle is valid and matches; only the expectation document is wrong."""

    def setUp(self):
        super().setUp()
        self.value = self.fx.expectation
        self.assertEqual(self.verify(expectation=self.value)["caller_expectation"], "MATCHED")

    def refused(self, reason):
        self.refuse_exactly(f"expectation: {reason}", expectation=self.value)

    def test_extra_field(self):
        self.value["note"] = "x"
        self.refused("document requires exactly these fields: schema origin expected")

    def test_schema(self):
        self.value["schema"] = linkage.POLICY
        self.refused("unsupported schema")

    def test_origin(self):
        self.value["origin"] = "provided"
        self.refused("unsupported origin; this experiment is synthetic only")

    def test_missing_role_is_not_a_partial_check(self):
        del self.value["expected"][FIRMWARE]
        self.refused("expected roles differ from the tested roles")

    def test_role_without_evidence(self):
        self.value["expected"][UNTESTED] = dict(self.value["expected"][FIRMWARE])
        self.refused("expected roles differ from the tested roles")

    def test_missing_identity(self):
        del self.value["expected"][FIRMWARE]["comparison"]
        self.refused("expected role requires exactly these fields: baseline candidate comparison")

    def test_extra_identity(self):
        self.value["expected"][FIRMWARE]["note"] = "x"
        self.refused("expected role requires exactly these fields: baseline candidate comparison")

    def test_malformed_identity(self):
        self.value["expected"][FIRMWARE]["candidate"] = "not an id"
        self.refused("invalid expected ID")

    def test_empty_or_blank_document_never_means_unchecked(self):
        for raw in (b"", b" ", b"null", b"{}"):
            with self.subTest(raw=raw), self.assertRaisesRegex(LinkageError, "^expectation: "):
                self.verify(expectation=raw)


class EndToEndTests(unittest.TestCase):
    """The commands in docs/EXPERIMENTAL_LINKAGE.md, as separate processes over files."""

    def test_documented_walkthrough(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "example"
            made = self.command("demo", "--out", out)
            self.assertEqual(made.returncode, 0, made.stderr)
            pins = json.loads(made.stdout)

            def check(bundle, expectation=None):
                extra = ("--expectation", out / f"trust/{expectation}.json") if expectation else ()
                args = ("--policy", out / "trust/policy.json", "--baseline-pin", pins["baseline_pin"])
                args += ("--candidate-pin", pins["candidate_pin"], *extra)
                return self.command("verify", out / bundle, *args)

            for bundle, expectation, outcome in (
                ("bundle", None, "NOT_CHECKED"),
                ("later-bundle", "later-expectation", "MATCHED"),
                ("bundle", "expectation", "MATCHED"),
            ):
                with self.subTest(bundle=bundle, expectation=expectation):
                    done = check(bundle, expectation)
                    self.assertEqual((done.returncode, done.stderr), (0, ""))
                    result = json.loads(done.stdout)
                    self.assertEqual(result["caller_expectation"], outcome)
                    self.assertEqual(result["freshness"], "NOT_CHECKED")
                    self.assertIs(result["experimental"], True)
            replayed = check("bundle", "later-expectation")
            self.assertEqual((replayed.returncode, replayed.stdout), (2, ""))
            self.assertEqual(replayed.stderr, f"review refused: agent_model baseline run: {RUN_REASON}\n")

    def test_portable_reviewer_runs_the_example_without_site_packages(self):
        with tempfile.TemporaryDirectory() as temp:

            def run(*args):
                done = subprocess.run(
                    [sys.executable, "-IS", *map(str, args)],
                    cwd=temp,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                self.assertEqual((done.returncode, done.stderr), (0, ""))
                return done.stdout

            run(HERE.parent / "scripts/build_review.py", "--out", "atlas.pyz")
            tool = ("atlas.pyz", "review", "experimental-linkage")
            pins = json.loads(run(*tool, "demo", "--out", "example"))
            args = ("--policy", "example/trust/policy.json", "--baseline-pin", pins["baseline_pin"])
            result = json.loads(
                run(*tool, "verify", "example/bundle", *args, "--candidate-pin", pins["candidate_pin"])
            )
            self.assertEqual((result["status"], result["approves_release"]), (CLEAR, False))

    def test_other_commands_do_not_load_the_experiment(self):
        code = (
            "import sys; from rain_atlas.cli import main; import rain_atlas.review; "
            "main(['review', 'desk', '--out', sys.argv[1]]); "
            "print([m for m in sys.modules if 'linkage' in m or 'blackglass' in m])"
        )
        with tempfile.TemporaryDirectory() as temp:
            env = {**os.environ, "PYTHONPATH": str(HERE.parent / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
            done = subprocess.run(
                [sys.executable, "-c", code, str(Path(temp) / "desk.html")],
                capture_output=True,
                text=True,
                timeout=60,
                env=env,
            )
            self.assertEqual((done.returncode, done.stdout.splitlines()[-1]), (0, "[]"), done.stderr)

    def command(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "rain_atlas.cli", "review", "experimental-linkage", *map(str, args)],
            capture_output=True,
            text=True,
            timeout=60,
            env={**os.environ, "PYTHONPATH": str(HERE.parent / "src"), "PYTHONDONTWRITEBYTECODE": "1"},
        )


if __name__ == "__main__":
    unittest.main()
