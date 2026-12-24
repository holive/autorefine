"""Reusable document evaluators with a frozen policy and private calibration evidence."""

import argparse
import fcntl
import json
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path

from phase1 import judge_protocol as protocol
from phase2.checks import parse_dimensions_md

validator = import_module("phase1.4_validate_judge")
DEFAULT_MIN_PER_CLASS = 5


def _policy(directory: Path) -> str:
    path = directory / "policy.md"
    return protocol.read_utf8(path) if path.exists() else ""


def criteria_digest(directory: Path, dimension: str) -> str:
    """Keep the basis of a blind judgment with it, even before calibration."""
    definition = protocol.load_dimension_definition(Path(directory) / "dimensions.md", dimension)
    return protocol.digest(json.dumps([_policy(Path(directory)), definition]))


def responses(path: Path, ids: list[str], evaluator: str) -> list[dict]:
    """Join blind judgments by request id, independently of file order."""
    return validator.ordered_results(validator.read_rows(path), ids, evaluator)


def labels(path: Path, directory: Path, *, audit: bool = False) -> list[dict]:
    """Accept blind full-document judgments tied to the current policy and criterion."""
    dimensions = parse_dimensions_md(directory / "dimensions.md")["dimensions"]
    criteria = {name: criteria_digest(directory, name) for name in dimensions}
    rows = validator.read_rows(path)
    if not rows:
        raise ValueError("Collect blind human labels before calibrating")
    ids, documents = set(), set()
    for row in rows:
        name = row.get("dimension")
        doc_id = row.get("id")
        if not (isinstance(name, str) and name in criteria and
                isinstance(doc_id, str) and doc_id.strip() and doc_id.strip() == doc_id and doc_id.isprintable() and
                row.get("criteria_sha256") == criteria[name] and
                row.get("source") in ("real", "synthetic") and
                row.get("label_provenance") == "human_blind" and
                row.get("human_label") in ("PASS", "FAIL")):
            raise ValueError("Expected blind human labels with ids for the current policy and criterion")
        protocol.document_input(row.get("text"), row.get("facts", ""))
        key = protocol.document_key(row["text"])
        if audit:
            key = (key, protocol.fact_key(row.get("facts", "")))
        if (name, doc_id) in ids or (name, key) in documents:
            detail = "text and facts" if audit else "text, even with different facts"
            raise ValueError(f"Duplicate document or id in {name}. Supply unique {detail} per criterion.")
        documents.add((name, key))
        ids.add((name, doc_id))
    return rows


def _label_hash(rows, dimension):
    # A different criterion can be labeled after this one has passed.
    return protocol.digest(validator.json_lines(r for r in rows if r["dimension"] == dimension))


@dataclass(frozen=True)
class Profile:
    id: str
    evaluator: str
    dimensions: list[str]
    cheap_checks: list[dict]
    metrics: dict[str, dict]
    min_per_class: int
    warnings: list[str]
    _policy: str = field(repr=False)
    _prompts: dict[str, str] = field(repr=False)
    _documents: set[str] = field(repr=False)

    def render(self, dimension: str, text: str, facts: str = "") -> str:
        data = protocol.document_input(text, facts)
        return protocol.render_prompt(self._prompts[dimension], data, self._policy)

    def seen(self, text: str) -> bool:
        """Exclude calibration documents from a fresh audit."""
        return protocol.document_key(text) in self._documents


def _inputs(directory: Path, evaluator: str) -> dict:
    if not evaluator.strip() or evaluator != evaluator.strip() or len(evaluator.splitlines()) != 1:
        raise ValueError("Declare an evaluator identifier including model version and settings")
    dimensions = parse_dimensions_md(directory / "dimensions.md")
    if not dimensions["dimensions"]:
        raise ValueError("Define at least one judge in dimensions.md")
    return dimensions


def _prompt(directory: Path, dim: str) -> Path:
    return directory / "judge_prompts" / f"{dim}.md"


def _calibrate(args):
    directory = args.profile
    if args.dimension not in _inputs(directory, args.evaluator)["dimensions"]:
        raise ValueError(f"No such dimension in dimensions.md: {args.dimension}")
    prompt = _prompt(directory, args.dimension)
    labels_file = directory / "labels.jsonl"
    rows = labels(labels_file, directory)
    policy = directory / "policy.md"
    calibration = argparse.Namespace(
        output_dir=prompt.parent, dimension=args.dimension, evaluator=args.evaluator,
        dimensions=directory / "dimensions.md", context=policy if policy.exists() else None,
        labels_sha256=_label_hash(rows, args.dimension), split="dev",
    )
    if args.step == "split":
        examples = [
            validator.LabeledExample(r["text"], r["dimension"], r["human_label"] == "PASS",
                                     r["source"], r["label_provenance"], r.get("facts", ""), r["id"])
            for r in rows if r["dimension"] == args.dimension
        ]
        protocol.calibration_path(prompt).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        validator.split_mode(calibration, documents=examples)
        test = validator.load_state(prompt, args.evaluator)["examples"]["test"]
        positive = sum(row["label"] for row in test)
        negative = len(test) - positive
        if min(positive, negative) < DEFAULT_MIN_PER_CLASS:
            print(f"Warning: held out {positive} PASS and {negative} FAIL. Freezing requires "
                  f"{DEFAULT_MIN_PER_CLASS} per class by default. Collect more examples before "
                  "opening this test, or explicitly set --min-per-class when freezing.")
        return

    state = validator.load_state(prompt, args.evaluator)
    if state["labels_sha256"] != calibration.labels_sha256:
        raise ValueError("Calibration labels changed. Split again before scoring.")
    if args.step == "prepare-dev":
        validator.prepare_mode(calibration)
    elif args.step == "dev":
        validator.score_mode(calibration)
        calibration.split = "test"
        validator.prepare_mode(calibration)
    else:
        calibration.split = "test"
        validator.score_mode(calibration)


def _verify(directory: Path, evaluator: str, minimum: int) -> tuple[Profile, dict]:
    """Rebuild the manifest from the actual inputs on freeze and on each use."""
    if type(minimum) is not int or minimum < 1:
        raise ValueError("Minimum per class must be a positive integer")
    dimensions = _inputs(directory, evaluator)
    policy = _policy(directory)
    definitions = directory / "dimensions.md"
    rows = labels(directory / "labels.jsonl", directory)
    basis = {
        "version": protocol.DOCUMENT_VERSION, "evaluator": evaluator, "min_per_class": minimum,
        "policy_sha256": protocol.digest(policy), "dimensions_sha256": protocol.file_digest(definitions),
        "labels_sha256": protocol.file_digest(directory / "labels.jsonl"), "judges": {},
    }
    prompts, metrics, warnings, documents = {}, {}, [], set()
    for name in dimensions["dimensions"]:
        prompt = _prompt(directory, name)
        try:
            body, _ = protocol.load_validated_prompt(prompt, policy, definitions, evaluator=evaluator)
        except SystemExit as error:
            raise ValueError(str(error)) from error
        state = validator.load_state(prompt, evaluator)
        if state["labels_sha256"] != _label_hash(rows, name):
            raise ValueError(f"Labels changed since calibration of {name}")
        docs = state["examples"]
        documents.update(state["retired_tests"])
        documents.update(state["seen_in_development"])
        for group in docs.values():
            documents.update(protocol.document_key(row["text"]) for row in group)

        result = state["test_attempt"]["metrics"]
        passed = result["tp"] + result["fn"]
        failed = result["tn"] + result["fp"]
        if min(passed, failed) < minimum:
            raise ValueError(f"{name} held out {passed} PASS and {failed} FAIL. Require {minimum} "
                             "per class. Collect more independent labels before recalibrating.")
        if min(result["tpr_ci"][0], result["tnr_ci"][0]) < 0.8:
            warnings.append(f"{name} has {passed} PASS and {failed} FAIL test examples. "
                            "At least one 95% Wilson interval extends below 80%.")
        basis["judges"][name] = {
            "prompt_file_sha256": protocol.file_digest(prompt),
            "receipt_sha256": protocol.file_digest(protocol.receipt_path(prompt)),
        }
        prompts[name] = body
        metrics[name] = result
    profile_id = protocol.digest(json.dumps(basis, sort_keys=True))
    profile = Profile(profile_id, evaluator, dimensions["dimensions"], dimensions["cheap_checks"],
                      metrics, minimum, warnings, policy, prompts, documents)
    return profile, {"id": profile_id, **basis}


def load_profile(directory: Path, evaluator: str) -> Profile:
    """Accept only the exact version of a frozen profile and its declared evaluator."""
    directory = Path(directory)
    path = directory / "profile.json"
    if not path.is_file():
        raise ValueError("Calibrate and freeze this profile before use")
    stored = json.loads(protocol.read_utf8(path), object_pairs_hook=protocol.unique_fields)
    if not isinstance(stored, dict) or stored.get("evaluator") != evaluator:
        raise ValueError("Evaluator mismatch. Validate this model and its settings before use.")
    profile, manifest = _verify(directory, evaluator, stored.get("min_per_class"))
    if stored != manifest:
        raise ValueError("Profile changed after freezing. Restore it or calibrate a new version.")
    return profile


def _summary(profile: Profile):
    print(json.dumps({"id": profile.id, "evaluator": profile.evaluator,
                      "min_per_class": profile.min_per_class, "metrics": profile.metrics,
                      "cheap_checks": profile.cheap_checks, "warnings": profile.warnings}))


def _handle(args):
    if args.command == "status":
        _summary(load_profile(args.profile, args.evaluator))
        return
    with (args.profile / ".profile.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = args.profile / "profile.json"
        if path.exists():
            raise ValueError("This profile is frozen. Use a separate directory for a new version.")
        if args.command == "calibrate":
            return _calibrate(args)
        profile, manifest = _verify(args.profile, args.evaluator, args.min_per_class)
        validator.write_atomic(path, json.dumps(manifest, indent=2) + "\n")
        _summary(profile)


def add_commands(sub):
    for command, help_text in [
        ("calibrate", "test one document criterion against blind human judgments"),
        ("freeze", "pin approved criteria and their evaluation evidence for reuse"),
        ("status", "verify a frozen profile and display held-out metrics and uncertainty"),
    ]:
        parser = sub.add_parser(command, help=help_text)
        parser.set_defaults(handler=_handle)
        parser.add_argument("--profile", type=Path, required=True)
        parser.add_argument("--evaluator", required=True, help="declared model, version and settings")
        if command == "calibrate":
            parser.add_argument("--dimension", required=True)
            parser.add_argument("--step", choices=("split", "prepare-dev", "dev", "test"), default="split",
                                help="split, optionally revise dev, score dev and open test, or score test")
        elif command == "freeze":
            parser.add_argument("--min-per-class", type=int, default=DEFAULT_MIN_PER_CLASS,
                                help="minimum independent test labels per class for each criterion (default %(default)s)")
