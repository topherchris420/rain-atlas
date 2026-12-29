"""Exercise local preparation through receipt creation, approval and release checks."""

import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from atlas_audit.engine.canonical import sha256_bytes
from fixtures import WorkspaceCase

from atlas_audit import cli, intake, journal, reviews, rules

EXAMPLES = Path(__file__).resolve().parents[1] / "integrations/intake"
MAP = EXAMPLES / "profile.json"


class PrivateIntake(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.key = self.path / "key"
        self.out = self.path / "result.csv"
        self.source = self.path / "export.csv"
        intake.keygen(self.key)

    def prepare(self, **more):
        defaults = dict(profile=MAP, key_file=self.key, kind="answers", source=self.source, out=self.out)
        return intake.prepare(**{**defaults, **more})

    def test_key_is_separate_restricted_and_never_overwritten(self):
        before = self.key.read_bytes()
        with self.assertRaises(FileExistsError):
            intake.keygen(self.key)
        self.assertEqual(self.key.read_bytes(), before)
        if os.name == "posix":
            self.assertEqual(self.key.stat().st_mode & 0o077, 0)
            self.key.chmod(0o644)
            with self.assertRaisesRegex(ValueError, "Restrict"):
                self.prepare()
            self.key.chmod(0o600)
        self.key.write_bytes(os.urandom(32))
        with self.assertRaisesRegex(ValueError, "dedicated"):
            self.prepare()

    def test_csv_and_json_stable_across_field_order_and_different_across_keys(self):
        self.source.write_bytes(
            '\ufeffNotes,Article,Ticket,Route\r\n"hidden,\nnext line",Á-07,Á-07,Send update\r\n'
            "ignore,,0002,Hand to person\r\n".encode()
        )
        report = self.prepare(kind="reference")
        result = self.out.read_bytes()
        self.assertEqual(report["sha256"], sha256_bytes(result))
        if os.name == "posix":
            self.assertEqual(self.out.stat().st_mode & 0o077, 0)
        case, action, citation = result.decode().splitlines()[1].split(",")
        self.assertEqual(action, "send_update")
        self.assertNotEqual(case[5:], citation[4:])
        for secret in ("hidden", "Á-07", "0002", "Send update", "next line"):
            self.assertNotIn(secret.encode(), result)
        other = self.path / "other.jsonl"
        other.write_bytes(
            b'{"Route":"Send update","Article":"\\u00c1-07","Ticket":"\\u00c1-07","extra":[1,2]}\n'
            b'{"Ticket":"0002","Article":"","Route":"Hand to person"}'
        )
        preview = self.prepare(source=other, against=self.out, out=self.path / "second.csv")
        self.assertEqual(report["sha256"], preview["sha256"])
        self.assertEqual(preview["preview"]["correct"], 2)
        self.assertEqual(self.prepare(locate=case, out=None)["source_record"], 1)
        other_key = self.path / "key2"
        intake.keygen(other_key)
        self.assertNotEqual(
            self.prepare(key_file=other_key, out=self.path / "new")["sha256"], report["sha256"]
        )
        with self.assertRaisesRegex(rules.Refusal, "No match"):
            self.prepare(key_file=other_key, locate=case, out=None)
        with self.assertRaisesRegex(rules.Refusal, "outside"):
            self.prepare(key_file=other_key, against=self.out, out=self.path / "mismatch")
        self.assertFalse((self.path / "mismatch").exists())
        with self.assertRaises(FileExistsError):
            self.prepare()
        self.assertEqual(self.out.read_bytes(), result)

    def test_malformed_input_cannot_publish_a_partial_batch(self):
        header = b"Ticket,Route,Article\n"
        good = header + b"t,Hand to person,\n"
        for raw in (
            header,
            b"Ticket,Ticket,Article\nx,y,z\n",
            b"x,y,z\n1,2,3\n",
            good + b"t,Hand to person,\n",
            good + b"y,Send update\n",
            good + b"u,Send update,x,extra\n",
            good + b"u,,x\n",
            good + b"v,unknown,foo\n",
            good + b"r,Send update, private\n",
            good + b"j,Send update,\xff\n",
            good + b'"unclosed,Send update,z\n',
        ):
            self.source.write_bytes(raw)
            with self.assertRaises(ValueError):
                self.prepare()
            self.assertFalse(self.out.exists())
        self.source = self.path / "records.jsonl"
        for raw in (
            b'{"Ticket":"A","Route":"Send update","Article":"Z","Ticket":"B"}',
            b'{"Ticket":7,"Route":"Hand to person","Article":""}',
            b'{"Ticket":"A"}',
            b'{"Ticket":"A","Route":"Send update","Article":null}',
            b'{"Ticket":"B","Route":false,"Article":""}',
            b'{"Ticket":"C","Route":"", "Article":"Y"}',
            b'{"Ticket":"A\\nB","Route":"Hand to person","Article":""}',
            b"[]",
            b"{",
        ):
            self.source.write_bytes(raw)
            with self.assertRaises(ValueError):
                self.prepare()
            self.assertFalse(self.out.exists())

    def test_missing_actions_and_wrong_citations_are_preserved_as_findings(self):
        self.source.write_bytes(
            b"Ticket,Route,Article\nA,Send update,A\nB,Hand to person,\nC,Send update,B\n"
        )
        self.prepare(kind="reference")
        self.source.write_bytes(b"Ticket,Route,Article\nA,,\nB,Hand to person,X\nC,Send update,\n")
        with self.assertRaisesRegex(rules.Refusal, "Reference"):
            self.prepare(kind="reference", out=self.path / "bad")
        report = self.prepare(against=self.out, out=self.path / "answers")
        self.assertEqual(report["preview"]["wrong_citation"], 2)
        self.assertEqual(report["preview"]["missing_answers"], 1)

    def test_ambiguous_or_unsafe_mapping_is_refused(self):
        other = self.path / "map"
        for invalid in (
            {"case": "Article"},
            {"actions": {"a": "escalate", "b": "escalate"}},
            {"actions": {"a": "=1"}},
            {"actions": {"a": "private text"}},
            {"case": {}},
            {"actions": {"": "missing"}},
            {"unused": False},
            {"schema": "unknown"},
        ):
            other.write_text(json.dumps({**json.loads(MAP.read_text()), **invalid}))
            with self.assertRaises(ValueError):
                self.prepare(profile=other, source=EXAMPLES / "candidate.jsonl")
            self.assertFalse(self.out.exists())

    def test_command_refuses_input_without_logging_source_values(self):
        self.source.write_bytes(b"Ticket,Route,Article\nprivate1,private2,private3\n")
        args = [
            "atlas-audit",
            "prepare",
            "--source",
            str(self.source),
            "--profile",
            str(MAP),
            "--key-file",
            str(self.key),
            "--kind",
            "answers",
            "--out",
            str(self.out),
        ]
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            patch("sys.argv", args),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
            patch("socket.socket.connect") as connect,
        ):
            self.assertEqual(cli.main(), 2)
            connect.assert_not_called()
        self.assertFalse(self.out.exists())
        self.assertFalse(stdout.getvalue())
        self.assertNotIn("private", stderr.getvalue())
        self.assertIn("record 1", stderr.getvalue())
        self.source.write_bytes(b"Ticket,Route,Article\nprivate1,Hand to person,\n")
        self.out.write_bytes(b"preserve")
        with patch("sys.argv", args), redirect_stdout(stdout), redirect_stderr(stderr):
            self.assertEqual(cli.main(), 2)
        self.assertIn("destination exists", stderr.getvalue())
        self.assertEqual(self.out.read_bytes(), b"preserve")
        self.assertNotIn("private", stderr.getvalue())

    def test_row_limit(self):
        self.source.write_text(
            "Ticket,Route,Article\n" + "".join(f"{i},Hand to person,\n" for i in range(4096))
        )
        self.assertEqual(self.prepare()["records"], 4096)
        with self.source.open("a") as file:
            file.write("extra,Hand to person,\n")
        with self.assertRaisesRegex(rules.Refusal, "4,096"):
            self.prepare(out=self.path / "too-many")


class IntakeWorkflow(WorkspaceCase):
    def test_private_export_to_team_review(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        place = Path(temp.name)
        key, reference = place / "k", place / "ref"
        intake.keygen(key)
        common = dict(key_file=key, profile=MAP)
        intake.prepare(**common, kind="reference", source=EXAMPLES / "reference.csv", out=reference)
        self.suite = reviews.register(self.ws.pk, self.owner, name="returns", reference=reference.read_text())
        for name, count in (("candidate", 3), ("corrected", 6)):
            out = place / name
            summary = intake.prepare(
                **common, kind="answers", source=EXAMPLES / (name + ".jsonl"), against=reference, out=out
            )
            run = self.submit(build=name, idempotency=name, answers=out.read_text())
            result = run.event.receipt["body"]["data"]["result"]
            self.assertEqual(result["metrics"], summary["preview"])
            self.assertEqual(result["metrics"]["correct"], count)
            rendered = str(journal.reveal(run.event)) + str(journal.reveal(self.suite.event))
            for text in ("North /", "Shipping v3", "Send update", "Fictional example", "Internal notes"):
                self.assertNotIn(text, rendered)
            if name == "candidate":
                self.assertEqual(run.status, "HOLD")
                self.assertFalse(self.gate(run)["allowed"])
                self.assertEqual(result["metrics"]["missed_escalations"], 1)
                self.assertEqual(result["metrics"]["wrong_citation"], 1)
                self.assertEqual(result["metrics"]["missing_answers"], 1)
            else:
                self.assertEqual(run.status, "PENDING")
                self.decide(run)
                self.assertTrue(self.gate(run)["allowed"])
