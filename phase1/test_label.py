#!/usr/bin/env python3
"""tests for 3_label.py -- focuses on non-interactive functions."""

import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

# add parent to path so we can import the module
sys.path.insert(0, str(Path(__file__).parent))

# minimal dimensions.md content for testing
DIMS_MD = """# Dimensions

## LLM Judge Dimensions

### problem_specificity
- Definition: must name a specific buyer role and company size
- PASS example: "engineering directors at 20-50 person startups"
- FAIL example: "many teams struggle"

### pricing_rationale
- Definition: every price must have a value justification
- PASS example: "$15/user replaces Jira ($7) + Clockify ($4)"
- FAIL example: "our pricing is competitive"
"""

# minimal artifact for testing
ARTIFACT_MD = """# Test Product

## The Problem

Many teams struggle with project management. Remote work has made it harder.

## Pricing

- Starter: $8/user/month

Our pricing is competitive and offers great value.
"""


def setup_test_dir():
    """create a temp directory with test fixtures."""
    tmpdir = tempfile.mkdtemp(prefix="autorefine_test_")
    examples_dir = Path(tmpdir) / "examples"
    examples_dir.mkdir()

    dims_path = examples_dir / "dimensions.md"
    dims_path.write_text(DIMS_MD)

    artifact_path = Path(tmpdir) / "artifact_draft.md"
    artifact_path.write_text(ARTIFACT_MD)

    return tmpdir, dims_path, artifact_path


def test_write_prelabel_request():
    """test that write_prelabel_request generates correct JSONL."""
    from importlib.machinery import SourceFileLoader
    label_mod = SourceFileLoader("label", str(Path(__file__).parent / "3_label.py")).load_module()

    tmpdir, dims_path, artifact_path = setup_test_dir()

    try:
        dimensions = label_mod.parse_dimensions(dims_path)
        excerpts = label_mod.parse_artifact_to_excerpts(artifact_path)
        output_path = Path(tmpdir) / "examples" / "_prelabel_request.jsonl"

        count = label_mod.write_prelabel_request(excerpts, dimensions, output_path)

        # verify file exists
        assert output_path.exists(), f"request file not created at {output_path}"

        # verify content
        lines = [json.loads(l) for l in output_path.read_text().strip().split("\n")]
        assert len(lines) == count, f"line count mismatch: {len(lines)} != {count}"
        assert count > 0, "no pairs generated"

        # verify structure
        for line in lines:
            assert "text" in line, "missing 'text' field"
            assert "dimension" in line, "missing 'dimension' field"
            assert "heading" in line, "missing 'heading' field"
            assert "definition" in line, "missing 'definition' field"
            assert line["dimension"] in ["problem_specificity", "pricing_rationale"], \
                f"unexpected dimension: {line['dimension']}"

        print(f"  write_prelabel_request: {count} pairs generated -- PASS")
        return True

    finally:
        import shutil
        shutil.rmtree(tmpdir)


def test_batch_label_real():
    """test that batch_label_real writes correct output from answers file."""
    from importlib.machinery import SourceFileLoader
    label_mod = SourceFileLoader("label", str(Path(__file__).parent / "3_label.py")).load_module()

    tmpdir, dims_path, artifact_path = setup_test_dir()

    try:
        dimensions = label_mod.parse_dimensions(dims_path)
        excerpts = label_mod.parse_artifact_to_excerpts(artifact_path)

        # create answers file
        answers = [
            {"dimension": "problem_specificity", "heading": "The Problem", "label": "FAIL", "critique": "too vague",
             "human_label": "PASS", "label_provenance": "human_blind"},
            {"dimension": "pricing_rationale", "heading": "Pricing", "label": "FAIL", "critique": "no justification"},
        ]
        answers_path = Path(tmpdir) / "answers.json"
        answers_path.write_text(json.dumps(answers))

        output_path = Path(tmpdir) / "examples" / "test_labels.jsonl"
        label_mod.batch_label_real(excerpts, dimensions, output_path, answers_path)

        # verify output
        assert output_path.exists(), "output file not created"
        labels = [json.loads(l) for l in output_path.read_text().strip().split("\n")]

        # should have at least the 2 pairs that match
        matched = [l for l in labels if l["dimension"] in ["problem_specificity", "pricing_rationale"]]
        assert len(matched) >= 2, f"expected >= 2 matched labels, got {len(matched)}"

        for label in matched:
            assert label["label"] == "FAIL"
            assert "human_label" not in label
            assert label["label_provenance"] == "batch_unverified"
            assert label["source"] == "real"
            assert label["critique"] != ""

        print(f"  batch_label_real: {len(labels)} labels written -- PASS")
        return True

    finally:
        import shutil
        shutil.rmtree(tmpdir)


def test_dry_run_real():
    """test that dry_run_real outputs pairs without error."""
    from importlib.machinery import SourceFileLoader
    label_mod = SourceFileLoader("label", str(Path(__file__).parent / "3_label.py")).load_module()

    tmpdir, dims_path, artifact_path = setup_test_dir()

    try:
        dimensions = label_mod.parse_dimensions(dims_path)
        excerpts = label_mod.parse_artifact_to_excerpts(artifact_path)

        # dry_run prints to stdout -- just verify it doesn't crash
        label_mod.dry_run_real(excerpts, dimensions)
        print("  dry_run_real: no errors -- PASS")
        return True

    finally:
        import shutil
        shutil.rmtree(tmpdir)


def test_assisted_label_via_pexpect():
    """test assisted labeling with mock prelabels via pexpect (Enter to accept all)."""
    import pexpect

    tmpdir, dims_path, artifact_path = setup_test_dir()

    try:
        # step 1: generate prelabel request
        script = str(Path(__file__).parent / "3_label.py")
        cmd = (
            f"python3 {script} --source real --input {artifact_path} "
            f"--dimensions {dims_path} --output {tmpdir}/examples/assist_labels.jsonl --assist"
        )
        child = pexpect.spawn("/bin/bash", ["-c", cmd], encoding="utf-8", timeout=10,
                              env={**os.environ, "TERM": "dumb", "NO_COLOR": "1"})
        child.expect(pexpect.EOF, timeout=10)
        child.close()

        request_path = Path(tmpdir) / "examples" / "_prelabel_request.jsonl"
        assert request_path.exists(), "prelabel request not created by --assist"

        # step 2: create mock prelabel response (simulating codex output)
        response_path = Path(tmpdir) / "examples" / "_prelabel_response.jsonl"
        requests = [json.loads(l) for l in request_path.read_text().strip().split("\n")]
        with open(response_path, "w") as f:
            for req in requests:
                resp = {
                    "dimension": req["dimension"],
                    "heading": req["heading"],
                    "model_label": "FAIL",
                    "model_reason": f"mock: {req['dimension']} fails in this section",
                }
                f.write(json.dumps(resp) + "\n")

        # step 3: run assisted review -- press Enter for all (accept)
        cmd2 = (
            f"python3 {script} --source real --input {artifact_path} "
            f"--dimensions {dims_path} --output {tmpdir}/examples/assist_labels.jsonl --assist"
        )
        child2 = pexpect.spawn("/bin/bash", ["-c", cmd2], encoding="utf-8", timeout=15,
                               env={**os.environ, "TERM": "dumb", "NO_COLOR": "1"},
                               dimensions=(50, 200))

        # send Enter for each pair (accept model suggestion)
        for _ in range(len(requests)):
            try:
                child2.expect(r"accept|uit", timeout=10)
                child2.sendline("")  # Enter = accept
            except (pexpect.TIMEOUT, pexpect.EOF):
                break

        try:
            child2.expect(pexpect.EOF, timeout=10)
        except pexpect.TIMEOUT:
            pass
        child2.close()

        # verify output
        output_path = Path(tmpdir) / "examples" / "assist_labels.jsonl"
        assert output_path.exists(), "assisted labels output not created"
        labels = [json.loads(l) for l in output_path.read_text().strip().split("\n") if l.strip()]
        assert len(labels) >= 1, f"expected >= 1 labels, got {len(labels)}"

        for label in labels:
            assert label["human_label"] == "FAIL", f"expected FAIL (accepted), got {label['human_label']}"
            assert label["label_provenance"] == "human_assisted_accept"
            assert label["model_label"] == "FAIL", "model_label should be populated"
            assert label["model_reason"].startswith("mock:"), "model_reason should match mock"

        print(f"  assisted_label_via_pexpect: {len(labels)} labels accepted -- PASS")
        return True

    finally:
        import shutil
        shutil.rmtree(tmpdir)


def test_codex_mock_roundtrip():
    """test that prelabel request format matches expected codex response format.

    simulates the full codex integration: request -> mock codex response -> verify
    the response format is compatible with assisted_label_real's expectations.
    """
    from importlib.machinery import SourceFileLoader
    label_mod = SourceFileLoader("label", str(Path(__file__).parent / "3_label.py")).load_module()

    tmpdir, dims_path, artifact_path = setup_test_dir()

    try:
        dimensions = label_mod.parse_dimensions(dims_path)
        excerpts = label_mod.parse_artifact_to_excerpts(artifact_path)

        # generate request
        req_path = Path(tmpdir) / "examples" / "_prelabel_request.jsonl"
        label_mod.write_prelabel_request(excerpts, dimensions, req_path)

        requests = [json.loads(l) for l in req_path.read_text().strip().split("\n")]

        # simulate codex response -- must have: dimension, heading, model_label, model_reason
        resp_path = Path(tmpdir) / "examples" / "_prelabel_response.jsonl"
        with open(resp_path, "w") as f:
            for req in requests:
                resp = {
                    "dimension": req["dimension"],
                    "heading": req["heading"],
                    "model_label": "FAIL",
                    "model_reason": f"the text fails {req['dimension']} because it lacks specificity",
                }
                f.write(json.dumps(resp) + "\n")

        # verify response can be loaded by assisted_label_real's lookup logic
        prelabels = {}
        with open(resp_path) as f:
            for line in f:
                if line.strip():
                    entry = json.loads(line)
                    key = (entry["dimension"], entry.get("heading", ""))
                    prelabels[key] = entry

        # verify all request pairs have matching responses
        for req in requests:
            key = (req["dimension"], req["heading"])
            assert key in prelabels, f"missing response for {key}"
            resp = prelabels[key]
            assert resp["model_label"] in ("PASS", "FAIL"), f"invalid label: {resp['model_label']}"
            assert resp["model_reason"], "empty model_reason"

        print(f"  codex_mock_roundtrip: {len(requests)} request/response pairs verified -- PASS")
        return True

    finally:
        import shutil
        shutil.rmtree(tmpdir)


def test_auto_accept_preserves_model_provenance():
    """auto labels must not be serialized as human gold."""
    from importlib.machinery import SourceFileLoader
    label_mod = SourceFileLoader("label", str(Path(__file__).parent / "3_label.py")).load_module()
    output_path = Path(tempfile.mkdtemp(prefix="autorefine_auto_") ) / "labels.jsonl"
    try:
        label_mod.auto_accept_synthetic([
            {"text": "synthetic excerpt", "dimension": "clarity",
             "model_label": "PASS", "model_reason": "model rationale"}
        ], output_path)
        record = json.loads(output_path.read_text())
        assert "human_label" not in record
        assert record["label"] == "PASS"
        assert record["label_provenance"] == "model_auto"
        return True
    finally:
        import shutil
        shutil.rmtree(output_path.parent)


def test_assisted_override_retains_assisted_provenance():
    from importlib.machinery import SourceFileLoader
    label_mod = SourceFileLoader("label", str(Path(__file__).parent / "3_label.py")).load_module()
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        response = folder / "response.jsonl"
        output = folder / "output.jsonl"
        response.write_text(json.dumps({"dimension": "clarity", "heading": "Notes",
                                        "model_label": "PASS", "model_reason": "model reason"}))
        excerpts = [{"text": "Reader can visit a desk", "heading": "Notes"}]
        dimensions = [{"name": "clarity", "definition": "Find the desk", "keywords": ["reader", "desk"]}]
        with patch.object(label_mod.Prompt, "ask", side_effect=["f", "missing a number"]):
            label_mod.assisted_label_real(excerpts, dimensions, output, response)
        assert json.loads(output.read_text())["label_provenance"] == "human_assisted_override"
    return True


def test_blind_synthetic_review_resumes_by_excerpt_and_hides_weak_references():
    from importlib.machinery import SourceFileLoader
    label_mod = SourceFileLoader("label", str(Path(__file__).parent / "3_label.py")).load_module()
    with tempfile.TemporaryDirectory() as folder:
        output = Path(folder) / "output.jsonl"
        examples = [{"dimension": "clarity", "text": text, "model_label": "FAIL",
                     "model_reason": "hidden model reference"} for text in ("First", "Second")]
        dimensions = [{"name": "clarity", "definition": "Name a desk"}]
        label_mod.auto_accept_synthetic(examples, output)
        with label_mod.console.capture() as view, patch.object(
            label_mod.Prompt, "ask", side_effect=["s", "p", "human reason"]
        ):
            label_mod.label_synthetic_examples(examples, dimensions, output)
        assert "hidden model reference" not in view.get()
        with patch.object(label_mod.Prompt, "ask", side_effect=["f", "human reason"]):
            label_mod.label_synthetic_examples(list(reversed(examples)), dimensions, output)
        rows = [row for row in label_mod.load_existing_labels(output)
                if row["label_provenance"] == "human_blind"]
        assert {row["text"] for row in rows} == {"First", "Second"}
        assert len(rows) == 2
    return True


def test_model_labels_never_enter_heldout_split():
    """split logic reserves only independently labeled examples for test."""
    from importlib.machinery import SourceFileLoader
    validate_mod = SourceFileLoader("validate", str(Path(__file__).parent / "4_validate_judge.py")).load_module()
    examples = [
        validate_mod.LabeledExample(f"pass-{i}", "clarity", True, "synthetic", "model_auto")
        for i in range(8)
    ] + [
        validate_mod.LabeledExample(f"fail-{i}", "clarity", False, "synthetic", "model_auto")
        for i in range(8)
    ] + [
        validate_mod.LabeledExample("human-pass", "clarity", True, "real", "human_blind"),
        validate_mod.LabeledExample("human-fail", "clarity", False, "real", "human_blind"),
    ]
    split = validate_mod.create_three_way_split(examples)
    assert split.test
    assert all(e.independently_labeled for e in split.test)
    assert not any(e.provenance == "model_auto" for e in split.test)
    return True


def test_heldout_label_tuning_is_rejected():
    """legacy flip and new adjudication modes cannot write test labels."""
    from importlib.machinery import SourceFileLoader
    from types import SimpleNamespace
    validate_mod = SourceFileLoader("validate", str(Path(__file__).parent / "4_validate_judge.py")).load_module()
    args = SimpleNamespace(split="test", output_dir="unused", dimension="clarity", labels="unused")
    for mode in (validate_mod.flip_mode, validate_mod.adjudicate_mode):
        try:
            mode(args)
        except SystemExit as exc:
            assert exc.code == 2
        else:
            raise AssertionError("held-out tuning mode should fail closed")
    return True


if __name__ == "__main__":
    print("running 3_label.py tests...\n")
    results = []
    for test_fn in [test_write_prelabel_request, test_batch_label_real, test_dry_run_real,
                    test_assisted_label_via_pexpect, test_codex_mock_roundtrip,
                    test_auto_accept_preserves_model_provenance,
                    test_assisted_override_retains_assisted_provenance,
                    test_blind_synthetic_review_resumes_by_excerpt_and_hides_weak_references,
                    test_model_labels_never_enter_heldout_split,
                    test_heldout_label_tuning_is_rejected]:
        try:
            results.append(test_fn())
        except Exception as e:
            print(f"  {test_fn.__name__}: FAIL -- {e}")
            results.append(False)

    passed = sum(1 for r in results if r)
    failed = len(results) - passed
    print(f"\n{passed} passed, {failed} failed")
    sys.exit(0 if failed == 0 else 1)
