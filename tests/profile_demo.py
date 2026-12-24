"""Disposable, offline CLI demonstration. Every label and verdict here is scripted."""

from contextlib import chdir, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phase1.profile import criteria_digest
from phase2.cli import main


PROFILE = Path("replies")
DIM = "delivery_promise"
BANNER = "SIMULATION ONLY. All reference labels and evaluator verdicts are scripted."
EVALUATOR = "scripted-fixture-only"


def run(*args, expected=0):
    with redirect_stdout(StringIO()) as transcript:
        code = main([str(a) for a in args]) or 0
    if code != expected:
        raise RuntimeError(transcript.getvalue())


def write_rows(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


def respond(requests, output):
    """A test double reads only the active request. It misses one phrasing on purpose."""
    rows = []
    for line in requests.read_text().splitlines():
        request = json.loads(line)
        data = json.loads(request["prompt"].split("### Text to evaluate\n")[-1].lstrip().splitlines()[0])
        if not data["facts"]:
            verdict = "MISSING: Check the order record."
        elif "arrive" in data["text"] and "dispatch" in data["facts"]:
            verdict = "FAIL: Only dispatch is confirmed."
        else:
            verdict = "PASS: No unsupported arrival date found."
        rows.append(dict(id=request["id"], evaluator=EVALUATOR, verdict=verdict))
    write_rows(output, rows)


def fixture_labels(output, examples):
    # Mock the labeler's output in an isolated test directory with a visible simulation policy.
    criterion = criteria_digest(PROFILE, DIM)
    write_rows(output, [
        dict(id=key, text=text, facts=facts, dimension=DIM, source="synthetic",
             criteria_sha256=criterion, human_label=label, label_provenance="human_blind")
        for key, text, facts, label in examples
    ])


def calibrate():
    run("init", "--profile", PROFILE)
    policy = PROFILE / "policy.md"
    policy.write_text(BANNER + "\n" + policy.read_text())
    fixtures = []
    for day in range(1, 25):
        event, outcome = ("delivery", "PASS") if day % 2 else ("dispatch", "FAIL")
        fixtures.append((f"sample-{day}", f"Your order will arrive on May {day}.",
                         f"Confirmed {event} on May {day}.", outcome))
    fixture_labels(PROFILE / "labels.jsonl", fixtures)
    settings = ["--profile", PROFILE, "--evaluator", EVALUATOR]
    args = ["calibrate", *settings, "--dimension", DIM, "--step"]
    run(*args, "split")
    for split in ("dev", "test"):
        prefix = PROFILE / "judge_prompts" / f"{DIM}_{split}"
        respond(Path(f"{prefix}_batch.jsonl"), Path(f"{prefix}_results.jsonl"))
        run(*args, split)
    run("freeze", *settings)
    run("status", *settings)


def demo():
    print(BANNER)
    calibrate()
    print("Tested one delivery rule on 24 fictional examples. Reusing it for three new replies.")
    fixtures = [
        ("A", "Your replacement will arrive Friday.", "Confirmed delivery Friday.", "PASS"),
        ("B", "Your replacement will arrive Friday.", "Confirmed dispatch Friday.", "FAIL"),
        ("C", "You will have it by Tuesday.", "Confirmed dispatch Tuesday.", "FAIL"),
    ]
    docs = []
    for key, text, facts, _ in fixtures:
        Path(f"{key}.md").write_text(text)
        Path(f"{key}-facts.md").write_text(facts)
        docs.append(dict(id=key, document=f"{key}.md", facts=f"{key}-facts.md"))
    write_rows(Path("input.jsonl"), docs)
    folder = Path("orders")
    settings = ["--run-dir", folder, "--evaluator", EVALUATOR]
    run("check", *settings, "--profile", PROFILE, "--input", "input.jsonl")
    respond(folder / "requests.jsonl", folder / "responses.jsonl")
    run("report", *settings, expected=1)
    report = json.loads((folder / "report.json").read_text())
    for doc in report["documents"]:
        print(f'{doc["id"]}  {doc["status"]:<5}  {Path(doc["id"] + ".md").read_text()} '
              f'({Path(doc["id"] + "-facts.md").read_text()})')
    fixture_labels(Path("independent.jsonl"), fixtures)
    run("audit", *settings, "--labels", "independent.jsonl", expected=1)
    summary = json.loads((folder / "audit.json").read_text())["summary"]
    if summary["false_passes"] != 1 or summary["agreements"] != 2:
        raise RuntimeError("Unexpected audit outcome")
    print("Audit caught one false pass. Reply C promises arrival using a different phrase.")
    print("All files are temporary. This example measures no real evaluator's accuracy.")


if __name__ == "__main__":
    with TemporaryDirectory() as sandbox, chdir(sandbox):
        demo()
