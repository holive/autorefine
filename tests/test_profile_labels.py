"""Offline checks for the private profile starter and human labeling boundary."""

import argparse
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phase1.profile import criteria_digest
from phase1.profile_labels import add_commands, read_manifest


class LabelTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.profile = self.root / "promises"
        self.labels = self.profile / "labels.jsonl"
        self.parser = argparse.ArgumentParser()
        add_commands(self.parser.add_subparsers(required=True))
        self.call("init", "--profile", str(self.profile))
        self.docs = self.root / "samples"
        self.docs.mkdir()
        self.manifest = self.docs / "input.jsonl"
        self.manifest.write_text(
            '{"id":"secret1","document":"a.md","facts":"a-facts.md"}\n'
            '{"id":"secret2","document":"b.md"}\n'
        )
        (self.docs / "a.md").write_bytes(b"Your delivery is confirmed for May 1.\r\n")
        (self.docs / "a-facts.md").write_text("Verified shipment date is May 1.")
        (self.docs / "b.md").write_text("We will confirm delivery later.\x1b[2J")

    def call(self, *argv):
        cmd = self.parser.parse_args(argv)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            cmd.handler(cmd)
        return output.getvalue()

    def label(self, decisions, *args, tty=True):
        with patch.object(sys.stdin, "isatty", return_value=tty), patch("builtins.input", side_effect=decisions):
            return self.call("label", "--profile", str(self.profile), "--input", str(self.manifest),
                             "--dimension", "delivery_promise", "--source", "synthetic", *args)

    def test_private_starter_never_overwrites(self):
        self.assertEqual(self.profile.stat().st_mode & 0o077, 0)
        self.assertIn("*", (self.profile / ".gitignore").read_text())
        with self.assertRaises(FileExistsError):
            self.call("init", "--profile", str(self.profile))

    def test_relative_paths_and_byte_preservation(self):
        docs = read_manifest(self.manifest)
        self.assertEqual(docs[0]["facts"], "Verified shipment date is May 1.")
        self.assertTrue(docs[0]["text"].endswith("\r\n"))
        self.assertEqual(docs[1]["facts"], "")

    def test_manifest_rejects_labeled_rows_duplicates_and_outside_paths(self):
        (self.docs / "link.md").symlink_to(self.profile / "policy.md")
        for rows in ("", "42", "bad json", '{"id":"a","document":"a.md","label":"FAIL"}',
                     '{"id":"a","id":"b","document":"a.md"}',
                     '{"id":"a","document":"../promises/policy.md"}',
                     '{"id":"a","document":"link.md"}',
                     '{"id":"a","document":"a.md","facts":null}',
                     '{"id":"a","document":"a.md"}\n' * 2):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.manifest.write_text(rows)
                read_manifest(self.manifest)

    def test_never_labels_piped_input(self):
        with self.assertRaisesRegex(ValueError, "interactive"):
            self.label(["p", "p"], tty=False)
        self.assertFalse(self.labels.exists())

    def test_blind_skip_resume_and_quit(self):
        text = self.label(["", "invalid", "f", "q"])
        self.assertIn("Verified shipment", text)
        self.assertIn("A shipping date", text)
        self.assertNotIn("secret1", text)
        self.assertNotIn("\x1b", text)
        row = json.loads(self.labels.read_text())
        self.assertEqual(row["human_label"], "FAIL")
        self.assertEqual(row["label_provenance"], "human_blind")
        self.assertEqual(row["source"], "synthetic")
        self.assertEqual(row["criteria_sha256"], criteria_digest(self.profile, row["dimension"]))
        self.assertEqual(self.labels.stat().st_mode & 0o077, 0)
        self.assertNotIn("Verified shipment", self.label(["s"]))
        self.labels.write_text(self.labels.read_text().strip())
        self.label(["p"])
        self.assertEqual([json.loads(line)["human_label"] for line in self.labels.read_text().splitlines()],
                         ["FAIL", "PASS"])
        self.assertIn("already labeled", self.label([]))

    def test_changed_facts_or_criterion_cannot_reuse_labels(self):
        self.label(["f", "q"])
        facts = self.docs / "a-facts.md"
        facts.write_text("New fact")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.label([])
        facts.write_text("Verified shipment date is May 1.")
        (self.profile / "policy.md").write_text("New policy")
        with self.assertRaisesRegex(ValueError, "policy"):
            self.label([])

    def test_duplicate_document_with_fresh_facts_allowed_only_in_audit(self):
        (self.docs / "b.md").write_bytes((self.docs / "a.md").read_bytes())
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.label([])
        output = self.root / "audit.jsonl"
        self.label(["f", "p"], "--output", str(output))
        self.assertEqual(len(output.read_text().splitlines()), 2)

    def test_audit_keeps_signed_quantities_distinct_on_label_and_resume(self):
        self.manifest.write_text(
            '{"id":"one","document":"a.md","facts":"early.md"}\n'
            '{"id":"two","document":"a.md","facts":"late.md"}\n'
        )
        (self.docs / "early.md").write_text("Delivery offset -20 minutes")
        (self.docs / "late.md").write_text("Delivery offset +20 minutes")
        output = self.root / "audit.jsonl"
        self.label(["p", "q"], "--output", str(output))
        self.label(["f"], "--output", str(output))
        self.assertIn("already labeled", self.label([], "--output", str(output)))
        rows = [json.loads(line) for line in output.read_text().splitlines()]
        self.assertEqual([row["human_label"] for row in rows], ["PASS", "FAIL"])
        (self.docs / "late.md").write_bytes(b"Delivery offset -20 minutes\r\n")
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.label([], "--output", str(self.root / "second-audit.jsonl"))

    def test_frozen_profile_keeps_audit_labels_separate(self):
        (self.profile / "profile.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "frozen"):
            self.label([])
        output = self.root / "audit.jsonl"
        self.label(["s", "p"], "--output", str(output))
        self.assertFalse(self.labels.exists())
        self.assertEqual(json.loads(output.read_text())["id"], "secret2")


if __name__ == "__main__":
    unittest.main()
