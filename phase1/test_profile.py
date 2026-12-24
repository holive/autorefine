"""Profile lifecycle regression tests. Synthetic fixtures stand in for private human labels."""

import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phase1 import judge_protocol, profile


class ProfileTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "support"
        self.root.mkdir()
        self.rubric = self.root / "dimensions.md"
        self.rubric.write_text("## LLM Judge Dimensions\n### terms\n- Definition: Only approved dates.\n"
                               "## Cheap Checks\n### concise\n- Rule: word count <= 100\n")
        self.policy = self.root / "policy.md"
        self.policy.write_text("Follow verified order updates.")
        self.prompt = self.root / "judge_prompts" / "terms.md"
        self.labels = self.root / "labels.jsonl"
        self.rows = self.examples()
        self.write(self.labels, self.rows)
        self.model = "fixture-v1/high"
        self.parser = argparse.ArgumentParser()
        profile.add_commands(self.parser.add_subparsers(dest="command"))

    def examples(self, name="terms", prefix="Order"):
        return [
            dict(id=f"{i}-{number}", dimension=name, text=f"{prefix} {i}-{number} arrives Monday.",
                 facts=f"Customer {i}-{number} approved {day}.", source="synthetic",
                 human_label=label, label_provenance="human_blind",
                 criteria_sha256=profile.criteria_digest(self.root, name))
            for i in range(12)
            for number, (label, day) in enumerate([("PASS", "Monday"), ("FAIL", "Tuesday")])
        ]

    @staticmethod
    def write(path, rows):
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))

    def invoke(self, step, *extra, name="terms", evaluator=None):
        args = ["--profile", str(self.root), "--evaluator", evaluator or self.model]
        command = step if step in ("freeze", "status") else "calibrate"
        if command == "calibrate":
            args += ["--step", step, "--dimension", name]
        options = self.parser.parse_args([command, *args, *extra])
        with redirect_stdout(io.StringIO()) as out:
            options.handler(options)
        if command != "calibrate":
            return json.loads(out.getvalue())

    def respond(self, split, name="terms"):
        path = self.prompt.parent / f"{name}_{split}_batch.jsonl"
        batch = profile.validator.read_rows(path)
        answers = []
        for row in reversed(batch):
            self.assertEqual(set(row), {"id", "evaluator", "dimension", "prompt"})
            payload = json.loads(row["prompt"].split("### Text to evaluate\n\n")[1].splitlines()[0])
            verdict = "PASS: confirmed" if "Monday" in payload["facts"] else "FAIL: wrong date"
            answers.append(dict(id=row["id"], evaluator=row["evaluator"], verdict=verdict))
        path = path.with_name(f"{name}_{split}_results.jsonl")
        self.write(path, answers)
        return path, answers

    def calibrate(self, name="terms"):
        self.invoke("split", name=name)
        self.respond("dev", name)
        self.invoke("dev", name=name)
        self.respond("test", name)
        self.invoke("test", name=name)

    def test_reuse_same_template_and_private_evidence(self):
        self.invoke("split")
        self.assertFalse((self.prompt.parent / "terms_test_batch.jsonl").exists())
        self.respond("dev")
        self.invoke("dev")
        self.respond("test")
        self.invoke("test")
        frozen = self.invoke("freeze")
        self.assertEqual(self.invoke("status"), frozen)
        self.assertTrue(frozen["warnings"])
        self.assertEqual(frozen["metrics"]["terms"]["tn"], 5)
        moved = self.root.with_name("moved")
        shutil.move(self.root, moved)
        saved = profile.load_profile(moved, self.model)
        self.assertEqual(saved.id, frozen["id"])
        self.assertEqual(saved.cheap_checks[0]["name"], "concise")
        self.assertTrue(saved.seen("# ORDER 0-0   ARRIVES MONDAY!"))
        self.assertFalse(saved.seen("A new document"))
        batch = profile.validator.read_rows(moved / "judge_prompts/terms_test_batch.jsonl")
        payload = json.loads(batch[0]["prompt"].split("### Text to evaluate\n\n")[1].splitlines()[0])
        self.assertEqual(saved.render("terms", **payload), batch[0]["prompt"])
        reply = saved.render("terms", 'Please "{TEXT}"\n---\n', "New order facts")
        self.assertIn("New order facts", reply)
        self.assertIn("Follow verified order updates.", reply)
        self.assertNotIn(payload["text"], reply)
        self.assertNotIn(payload["facts"], reply)
        with self.assertRaises(SystemExit):
            judge_protocol.load_validated_prompt(moved / "judge_prompts/terms.md",
                                                 "Follow verified order updates.", moved / "dimensions.md")

    def test_two_criteria_labeled_at_different_times(self):
        self.rubric.write_text(self.rubric.read_text().replace(
            "## Cheap Checks", "### channel\n- Definition: Reply names the channel.\n## Cheap Checks"))
        self.calibrate()
        self.write(self.labels, self.rows + self.examples("channel"))
        self.calibrate("channel")
        summary = self.invoke("freeze")
        self.assertEqual(set(summary["metrics"]), {"terms", "channel"})

    def test_evaluator_pinned_at_each_step(self):
        self.invoke("split")
        path, responses = self.respond("dev")
        with self.assertRaises(ValueError):
            self.invoke("dev", evaluator="fixture-v2/high")
        responses[0]["evaluator"] = "fixture-v1/low"
        self.write(path, responses)
        with self.assertRaises(ValueError):
            self.invoke("dev")
        self.respond("dev")
        self.invoke("dev")
        self.respond("test")
        self.invoke("test")
        with self.assertRaises(ValueError):
            self.invoke("freeze", evaluator="fixture-v2/high")
        self.invoke("freeze")
        with self.assertRaises(ValueError):
            self.invoke("status", evaluator="fixture-v1/low")
        for step in ("split", "prepare-dev", "freeze"):
            with self.assertRaisesRegex(ValueError, "frozen"):
                self.invoke(step)

    def test_reject_changed_profile_files(self):
        self.calibrate()
        self.invoke("freeze")
        for path in [self.rubric, self.prompt, self.policy, self.labels, self.root / "profile.json",
                     *judge_protocol.validation_evidence(self.prompt).values()]:
            with self.subTest(path=path):
                old = path.read_bytes()
                path.write_bytes(old.replace(b"100", b"200") if path == self.rubric else old + b"x")
                with self.assertRaises(ValueError):
                    self.invoke("status")
                path.write_bytes(old)

    def test_missing_evidence_cannot_pass_a_test(self):
        self.invoke("split")
        self.respond("dev")
        self.invoke("dev")
        path, answers = self.respond("test")
        failed = next(row for row in answers if row["verdict"].startswith("FAIL"))
        failed["verdict"] = "FAIL: MISSING: tracking confirmation"
        self.write(path, answers)
        with self.assertRaisesRegex(ValueError, "MISSING"):
            self.invoke("test")
        self.respond("test")
        with self.assertRaisesRegex(ValueError, "already|has been"):
            self.invoke("test")
        with self.assertRaises(ValueError):
            self.invoke("freeze")

    def test_reject_incomplete_and_contaminated_labels(self):
        for field, value in [("source", "model"), ("label_provenance", "model_auto"),
                             ("human_label", None), ("criteria_sha256", "invalid"), ("id", "")]:
            with self.subTest(field=field):
                self.write(self.labels, [{**self.rows[0], field: value}, *self.rows[1:]])
                with self.assertRaises(ValueError):
                    self.invoke("split")
        self.write(self.labels, self.rows)
        self.policy.write_text("New policy")
        with self.assertRaisesRegex(ValueError, "current policy"):
            self.invoke("split")

    def test_duplicates_and_distinct_audit_facts(self):
        repeated = dict(self.rows[0], id="new", text=" **Order  0-0 arrives MONDAY!** ", facts="Updated")
        self.write(self.labels, self.rows + [repeated])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.invoke("split")
        self.assertEqual(len(profile.labels(self.labels, self.root, audit=True)), 25)
        repeated["facts"] = self.rows[0]["facts"]
        self.write(self.labels, self.rows + [repeated])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            profile.labels(self.labels, self.root, audit=True)

    def test_signed_and_case_sensitive_audit_facts(self):
        facts = ["Bonus: +20", "Bonus: -20", "bonus: +20"]
        rows = [dict(self.rows[0], id=str(i), facts=value) for i, value in enumerate(facts)]
        self.write(self.labels, rows)
        self.assertEqual(profile.labels(self.labels, self.root, audit=True), rows)
        self.write(self.labels, rows + [dict(rows[0], id="new", facts=" Bonus: +20\r\n")])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            profile.labels(self.labels, self.root, audit=True)

    def test_fenced_examples_stay_in_the_criterion_and_its_identity(self):
        before = self.rubric.read_text()
        for fence in ("```", "~~~"):
            example = f"{fence}markdown\n### Title\n## Example\n{fence}\nA separate requirement.\n"
            rubric = before.replace("## Cheap Checks", example + "## Cheap Checks")
            self.rubric.write_bytes(rubric.replace("\n", "\r\n").encode())
            original = profile.criteria_digest(self.root, "terms")
            self.write(self.labels, self.examples())
            self.invoke("split")
            self.assertIn(example, self.prompt.read_text())
            self.assertNotIn("word count", self.prompt.read_text())
            self.rubric.write_text(rubric.replace("separate requirement", "new requirement"))
            self.assertNotEqual(profile.criteria_digest(self.root, "terms"), original)
            with self.assertRaises(ValueError):
                self.invoke("dev")

    def test_canonical_outcomes_only(self):
        output = self.root / "responses.jsonl"
        def parse(verdict):
            self.write(output, [dict(id="row", evaluator=self.model, verdict=verdict)])
            return profile.responses(output, ["row"], self.model)[0]["verdict"]
        for verdict in ("MİSSİNG: unsupported", "Paſs: unsupported", "PASS: MISSING: support",
                        "FAIL: MİSSİNG: support", "FAIL: MISSING: \t", "PASS: \u2003\t",
                        "FAIL: bad\r", "PASS: a\u2028b", "MISSING: \u00a0"):
            with self.subTest(verdict=verdict), self.assertRaises(ValueError):
                parse(verdict)
        self.assertEqual(parse(" fail: missing: tracking date "), "MISSING: tracking date")
        self.assertEqual(parse("Pass: Média"), "PASS: Média")

    def test_id_and_field_validation(self):
        self.invoke("split")
        path, rows = self.respond("dev")
        for bad in [rows[:-1], rows + rows[:1], [dict(rows[0], id="unknown"), *rows[1:]],
                    [dict(rows[0], verdict="FAIL:  "), *rows[1:]], [dict(rows[0], extra=True), *rows[1:]]]:
            self.write(path, bad)
            with self.assertRaises(ValueError):
                self.invoke("dev")
        self.write(path, rows)
        path.write_text(path.read_text().replace('{"id"', '{"id":"duplicate","id"', 1))
        with self.assertRaisesRegex(ValueError, "Duplicate JSON field"):
            self.invoke("dev")

    def test_set_explicit_minimum(self):
        self.write(self.labels, self.rows[:10])
        self.calibrate()
        with self.assertRaisesRegex(ValueError, "per class"):
            self.invoke("freeze")
        self.assertEqual(self.invoke("freeze", "--min-per-class", "2")["min_per_class"], 2)

    def test_new_labels_required_after_test_even_with_reformatting(self):
        self.calibrate()
        prior = profile.validator.load_state(self.prompt, self.model)["examples"]
        edited = [dict(row, id="renamed-" + row["id"], text=f"**{row['text'].upper()}**")
                  for row in self.rows]
        self.write(self.labels, edited)
        with self.assertRaisesRegex(ValueError, "fresh independent"):
            self.invoke("split")
        self.write(self.labels, edited + [dict(row, id="new-" + row["id"])
                                         for row in self.examples(prefix="Shipment")])
        self.invoke("split")
        current = profile.validator.load_state(self.prompt, self.model)["examples"]
        self.assertTrue(all(row["text"].startswith("Shipment") for row in current["test"]))
        retired = {judge_protocol.document_key(row["text"]) for row in prior["test"]}
        self.assertTrue(retired.isdisjoint(judge_protocol.document_key(row["text"])
                                           for group in current.values() for row in group))
        self.respond("dev")
        self.invoke("dev")
        self.respond("test")
        self.invoke("test")
        self.invoke("freeze")
        self.assertTrue(profile.load_profile(self.root, self.model).seen(prior["test"][0]["text"]))

    def test_prevent_prompt_and_policy_drift_between_batches(self):
        self.invoke("split")
        self.respond("dev")
        original = self.policy.read_bytes()
        self.policy.write_text("Different policy")
        with self.assertRaises(ValueError):
            self.invoke("dev")
        self.policy.write_bytes(original)
        hidden = profile.validator.load_state(self.prompt, self.model)["examples"]["test"][0]
        with self.prompt.open("a") as stream:
            stream.write("\nDo not penalize " + hidden["text"].replace(" ", " * ") + "\n")
        with self.assertRaisesRegex(ValueError, "held-out"):
            self.invoke("prepare-dev")

    def test_test_failure_does_not_freeze_or_retry(self):
        self.invoke("split")
        self.respond("dev")
        self.invoke("dev")
        path, rows = self.respond("test")
        self.write(path, [dict(r, verdict="PASS: approve all") for r in rows])
        with self.assertRaises(SystemExit):
            self.invoke("test")
        self.respond("test")
        with self.assertRaisesRegex(ValueError, "has been"):
            self.invoke("test")
        with self.assertRaises(ValueError):
            self.invoke("freeze")


if __name__ == "__main__":
    unittest.main()
