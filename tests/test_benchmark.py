"""Offline regression tests with scripted reference judgments and model responses."""

from contextlib import chdir, redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import benchmark_demo as demo
from phase1.profile import validator
from phase2 import benchmark
from phase2.executions import stimulus_sha256


def write(path, rows):
    path.write_text(validator.json_lines(rows))


class BenchmarkTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(redirect_stderr(StringIO()))
        demo.setup()
        self.dev = Path("dev.jsonl")
        self.test = Path("test.jsonl")
        self.responses = demo.RUN / "dev_responses.jsonl"

    def reject(self, *args):
        with self.assertRaises(SystemExit) as error:
            demo.step(*args)
        self.assertEqual(error.exception.code, 2)

    def prepare(self):
        demo.step("prepare", *demo.PREPARE)
        requests = demo.RUN / "dev_requests.jsonl"
        demo.respond(requests, self.responses)
        return validator.read_rows(requests)

    def test_blind_paired_comparison_and_locked_selection(self):
        requests = self.prepare()
        self.assertEqual(len({r["id"] for r in requests}), 6)
        for request in requests:
            self.assertEqual(set(request), {"evaluator", "id", "prompt"})
            self.assertNotIn("human_label", request["prompt"])
            self.assertNotIn("linked list", request["prompt"])
            if "Generic check" in request["prompt"]:
                self.assertNotIn("Calibration examples", request["prompt"])
        self.reject("select", "--candidate", "generic")
        demo.step("compare")
        dev = benchmark.verified(demo.RUN)["comparison"]
        self.assertEqual(dev["generic"]["false_passes"], 1)
        self.assertEqual(dev["small"]["abstentions"], 2)
        self.assertEqual(dev["small"]["by_class"]["PASS"]["rate"], 0)
        self.assertLess(dev["calibrated"]["by_class"]["FAIL"]["ci95"][0], .5)
        self.assertEqual(dev["calibrated"]["agreements"], 2)
        self.assertEqual(len({tuple(p["id"] for p in c["pairs"]) for c in dev.values()}), 1)
        self.reject("test")
        self.reject("select", "--candidate", "new")
        self.assertFalse((demo.RUN / "test_requests.jsonl").exists())
        demo.step("select", "--candidate", "calibrated", "--reference", "generic")
        self.reject("select", "--candidate", "small")
        responses = demo.RUN / "test_responses.jsonl"
        demo.respond(demo.RUN / "test_requests.jsonl", responses)
        demo.step("test")
        self.assertEqual(set(benchmark.verified(demo.RUN)["final"]), {"calibrated", "generic"})
        self.reject("test")
        responses.write_text(responses.read_text() + "\n")
        with self.assertRaises(ValueError):
            benchmark.verified(demo.RUN)

    def test_missing_duplicate_foreign_or_modified_verdicts(self):
        self.prepare()
        rows = validator.read_rows(self.responses)
        for invalid in [rows[:-1], rows + [rows[0]], rows[1:] + [dict(rows[0], id="unknown")],
                        rows[1:] + [dict(rows[0], evaluator="different settings")],
                        rows[1:] + [dict(rows[0], verdict="PASS")],
                        rows[1:] + [dict(verdict="PASS: yes", evaluator=demo.MODEL)]]:
            write(self.responses, invalid)
            self.reject("compare")
        write(self.responses, [dict(r, verdict="FAIL: fixture") for r in rows])
        demo.step("compare")
        self.assertEqual(benchmark.verified(demo.RUN)["comparison"]["small"]["false_alarms"], 1)
        write(self.responses, rows)
        self.reject("select", "--candidate", "generic")

    def test_reject_changed_answer_for_same_task(self):
        original = validator.read_rows(self.test)
        for path in [demo.STANDARD / "labels.jsonl", self.dev, self.test]:
            obj = json.loads(validator.read_rows(path)[0]["text"])
            obj["output"]["text"] = "Different result."
            write(self.test, [original[0], dict(original[1], text=json.dumps(obj))])
            self.reject("prepare", *demo.PREPARE)
        write(self.test, original)
        self.reject("prepare", *demo.PREPARE, "--exclude", str(self.dev))
        write(self.test, [dict(original[0], label_provenance="model"), original[1]])
        self.reject("prepare", *demo.PREPARE)

    def test_prior_evidence_and_repeat_enrollment(self):
        ledger = demo.STANDARD / ".registry-inputs.jsonl"
        task = stimulus_sha256(json.loads(validator.read_rows(self.test)[0]["text"]))
        write(ledger, [[task]])
        self.reject("prepare", *demo.PREPARE)
        ledger.unlink()
        self.prepare()
        self.assertIn(task, benchmark.reserved(demo.STANDARD))
        demo.RUN.rename("first-trial")
        self.reject("prepare", *demo.PREPARE)

    def test_enrollment_protects_inputs_and_requests(self):
        self.prepare()
        for path in (Path("generic.md"), demo.RUN / "dev_requests.jsonl", self.test,
                     demo.STANDARD / "policy.md", Path("candidates.json")):
            original = path.read_text()
            path.write_text(original + "\n")
            self.reject("compare")
            path.write_text(original)
        demo.step("compare")
        demo.step("select", "--candidate", "small")
        self.assertEqual(len(validator.read_rows(demo.RUN / "test_requests.jsonl")), 2)


if __name__ == "__main__":
    unittest.main()
