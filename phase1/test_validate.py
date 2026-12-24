"""Offline regression tests for the calibration handoff."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from . import judge_protocol
else:
    import judge_protocol


VALIDATOR = Path(__file__).with_name("4_validate_judge.py").resolve()


class CalibrationTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.project = Path(self.temporary.name)
        self.judges = self.project / "judge_prompts"
        self.prompt = self.judges / "clarity.md"
        self.labels = self.project / "labels.jsonl"
        self.dimensions = self.project / "dimensions.md"
        self.context = "Ground truth for fixture\r\nsecond line\r\n"
        (self.project / "context.md").write_bytes(self.context.encode())
        self.dimensions.write_text(
            "## LLM Judge Dimensions\n\n### clarity_extra\n- Definition: irrelevant\n\n"
            "### clarity\n- Definition: Can the reader find the desk?\n"
        )
        self.write_rows(self.labels, self.dataset())

    @staticmethod
    def dataset(prefix="Initial", provenance="human_blind"):
        return [dict(text=f"{prefix} fixture {number} {label}", dimension="clarity",
                     source="real", label_provenance=provenance, human_label=label)
                for number in range(10) for label in ("PASS", "FAIL")]

    @staticmethod
    def write_rows(path, rows):
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))

    def invoke(self, mode, split="dev", expect_success=True, answers=""):
        result = subprocess.run(
            [sys.executable, "-B", str(VALIDATOR), "--mode", mode, "--split", split,
             "--dimension", "clarity", "--labels", str(self.labels), "--dimensions", "dimensions.md",
             *(["--context", "context.md"] if mode == "split" else [])],
            cwd=self.project, input=answers, text=True, capture_output=True, timeout=15,
            env={**os.environ, "NO_COLOR": "1", "COLUMNS": "180"},
        )
        if expect_success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def batch_path(self, split):
        return self.judges / f"clarity_{split}_batch.jsonl"

    def rows(self, split):
        return [json.loads(line) for line in self.batch_path(split).read_text().splitlines()]

    def respond(self, split, invert=False):
        rows = []
        for row in self.rows(split):
            passed = row["text"].endswith("PASS") != invert
            rows.append({"id": row["id"], "verdict": f"{'PASS' if passed else 'FAIL'}: fixture"})
        self.write_rows(self.judges / f"clarity_{split}_results.jsonl", rows)
        return rows

    def get_state(self):
        return json.loads(judge_protocol.calibration_path(self.prompt).read_text())

    def test_open_test_only_for_current_passing_dev_prompt(self):
        self.invoke("split")
        self.assertFalse(self.batch_path("test").exists())
        self.invoke("prepare", "test", expect_success=False)
        old_results = self.respond("dev")
        self.invoke("score")
        old_prompt = self.prompt.read_bytes()
        self.prompt.write_bytes(old_prompt + b"\nUse the exact desk number.\n")
        self.invoke("prepare", "test", expect_success=False)
        self.assertFalse(self.batch_path("test").exists())
        self.invoke("prepare")
        current_results = self.judges / "clarity_dev_results.jsonl"
        self.write_rows(current_results, old_results)
        result = self.invoke("score", expect_success=False)
        self.assertIn("Unknown or duplicate verdict ID", result.stderr)
        self.respond("dev")
        self.invoke("score")
        self.invoke("prepare", "test")
        self.assertEqual(set(self.rows("test")[0]), {"id", "text", "dimension", "prompt"})
        self.assertIn(self.context, self.rows("test")[0]["prompt"])
        self.assertNotIn("irrelevant", self.rows("test")[0]["prompt"])
        self.prompt.write_bytes(old_prompt)
        self.invoke("prepare", expect_success=False)
        self.invoke("score", "test", expect_success=False)
        self.assertFalse(judge_protocol.receipt_path(self.prompt).exists())

    def test_receipt_binds_prompt_context_and_evidence(self):
        self.invoke("split")
        self.respond("dev")
        self.invoke("score")
        self.invoke("prepare", "test")
        test_results = self.respond("test")
        self.invoke("score", "test")
        body, receipt = judge_protocol.load_validated_prompt(self.prompt, self.context, self.dimensions)
        self.assertEqual((receipt["test_tpr"], receipt["test_tnr"]), (1.0, 1.0))
        self.assertIn("{TEXT}", body)
        with self.assertRaises(SystemExit):
            judge_protocol.load_validated_prompt(self.prompt, self.context.replace("\r\n", "\n"), self.dimensions)
        definitions = self.dimensions.read_text()
        self.dimensions.write_text(definitions.replace("irrelevant", "unrelated changed definition"))
        judge_protocol.load_validated_prompt(self.prompt, self.context, self.dimensions)
        self.dimensions.write_text(definitions.replace("find the desk", "find two desks"))
        with self.assertRaises(SystemExit):
            judge_protocol.load_validated_prompt(self.prompt, self.context, self.dimensions)
        self.dimensions.write_text(definitions)
        self.prompt.write_bytes(self.prompt.read_bytes() + b"\nNew rule\n")
        with self.assertRaises(SystemExit):
            judge_protocol.load_validated_prompt(self.prompt, self.context, self.dimensions)
        self.prompt.write_bytes(self.prompt.read_bytes().removesuffix(b"\nNew rule\n"))
        self.write_rows(self.judges / "clarity_test_results.jsonl", test_results[:-1])
        with self.assertRaises(SystemExit):
            judge_protocol.load_validated_prompt(self.prompt, self.context, self.dimensions)
        self.invoke("score", "test", expect_success=False)
        self.assertFalse(judge_protocol.receipt_path(self.prompt).exists())

    def test_retest_reserves_new_material_and_retires_old_holdout(self):
        self.invoke("split")
        self.respond("dev")
        self.invoke("score")
        self.invoke("prepare", "test")
        old = self.get_state()["examples"]
        self.respond("test", invert=True)
        self.invoke("score", "test", expect_success=False)
        self.invoke("split", expect_success=False)
        self.write_rows(self.labels, self.dataset() + self.dataset("Fresh"))
        self.invoke("split")
        current = self.get_state()["examples"]
        self.assertTrue(all(row["text"].startswith("Fresh") for row in current["test"]))
        retired = {row["text"] for row in old["test"]}
        self.assertTrue(retired.isdisjoint(row["text"] for bucket in current.values() for row in bucket))
        self.assertFalse(self.batch_path("test").exists())

    def test_old_assisted_and_batch_claims_cannot_form_test(self):
        for provenance in ("human", "human_adjudicated", "human_assisted_override", "batch_unverified"):
            with self.subTest(provenance=provenance):
                self.write_rows(self.labels, self.dataset(provenance=provenance))
                self.invoke("split", expect_success=False)
                self.assertFalse(self.batch_path("test").exists())
        missing_human_labels = self.dataset()
        for row in missing_human_labels:
            row["label"] = row.pop("human_label")
        self.write_rows(self.labels, missing_human_labels)
        self.invoke("split", expect_success=False)

    def test_dev_adjudication_preserves_test_and_source_references(self):
        self.invoke("split")
        initial = self.get_state()["examples"]
        labels_before = self.labels.read_bytes()
        self.respond("dev", invert=True)
        self.invoke("adjudicate", answers="p\nNew dev rationale\nq\n")
        state = self.get_state()
        self.assertEqual(self.labels.read_bytes(), labels_before)
        self.assertEqual(state["examples"]["test"], initial["test"])
        self.assertEqual(len(state["dev_adjudications"]), 1)
        self.assertEqual(state["examples"]["dev"][0]["provenance"], "dev_adjudicated")
        self.assertFalse(self.batch_path("test").exists())

    def test_holdout_excludes_quoted_rule_examples_and_context_content(self):
        self.dimensions.write_text(
            '## LLM Judge Dimensions\n\n### clarity\n- Definition: Help the visitor\n'
            '- PASS example: "Use the window at noon"\n'
        )
        (self.project / "context.md").write_text("Tokens identify each office. Visit a closed lobby.")
        blind = [dict(text=text, dimension="clarity", source="real", label_provenance="human_blind",
                      human_label=label) for text, label in [
            ("Use the window at noon", "PASS"), ("Visit a closed lobby", "FAIL"),
            ("ok", "PASS"), ("No service at the corner kiosk", "FAIL"),
        ]]
        self.write_rows(self.labels, self.dataset(provenance="batch_unverified") + blind)
        self.invoke("split")
        holdout = {row["text"] for row in self.get_state()["examples"]["test"]}
        self.assertEqual(holdout, {"ok", "No service at the corner kiosk"})

    def test_holdout_references_cannot_be_copied_into_an_edited_prompt(self):
        self.invoke("split")
        holdout = self.get_state()["examples"]["test"]
        text = holdout[0]["text"]
        self.respond("dev")
        self.invoke("score")
        self.prompt.write_bytes(self.prompt.read_bytes() + f'\nWorked example: "{text}".\n'.encode())
        rejected = self.invoke("prepare", expect_success=False)
        self.assertIn("A held-out excerpt appears", rejected.stderr)
        self.invoke("prepare", "test", expect_success=False)
        self.assertFalse(self.batch_path("test").exists())


if __name__ == "__main__":
    unittest.main()
