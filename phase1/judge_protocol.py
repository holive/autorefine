"""Shared prompt rendering and calibration receipt verification."""

import hashlib
import json
import re
from pathlib import Path


VERSION = 1
TEXT_SLOT = re.compile(r"(?m)^\{TEXT\}(?=\r?$)")
FRONTMATTER = re.compile(r"\A---\r?\n.*?^---\r?\n(?:\r?\n)*", re.M | re.S)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_utf8(path: Path) -> str:
    return path.read_bytes().decode("utf-8")


def prompt_body(text: str) -> str:
    return FRONTMATTER.sub("", text, count=1)


def load_dimension_definition(dimensions_path: Path, dimension: str) -> str:
    """Return the exact configured section for one named judge."""
    in_judges = False
    definition = []
    for line in read_utf8(dimensions_path).splitlines():
        heading = line.strip()
        if heading.startswith("## "):
            if in_judges:
                break
            in_judges = heading == "## LLM Judge Dimensions"
        if not in_judges:
            continue
        if heading.startswith("### "):
            if definition:
                break
            if heading[4:].strip() == dimension:
                definition.append(line)
        elif definition:
            definition.append(line)
    if len(definition) < 2 or not any(line.strip() for line in definition[1:]):
        raise ValueError(f"No definition for {dimension} in {dimensions_path}")
    return "\n".join(definition).strip()


def render_prompt(body: str, text: str, context: str = "") -> str:
    """Render the same request for calibration and production use."""
    prefix = ""
    if context:
        prefix = f"GROUND TRUTH (verified facts)\n\n{context}\n\n---\n\n"
    if TEXT_SLOT.search(body):
        return prefix + TEXT_SLOT.sub(lambda _: text, body, count=1)
    if body.count("{TEXT}") == 1:
        return prefix + body.replace("{TEXT}", text, 1)
    return f"{prefix}{body}\n\n---\n\nARTIFACT TO EVALUATE:\n\n{text}"


def calibration_path(prompt_path: Path) -> Path:
    return prompt_path.parent / ".calibration" / f"{prompt_path.stem}.json"


def receipt_path(prompt_path: Path) -> Path:
    return prompt_path.with_name(f"{prompt_path.stem}_validation.json")


def validation_evidence(prompt_path: Path) -> dict[str, Path]:
    directory, dim = prompt_path.parent, prompt_path.stem
    return {
        "calibration": calibration_path(prompt_path),
        "dev_batch": directory / f"{dim}_dev_batch.jsonl",
        "dev_results": directory / f"{dim}_dev_results.jsonl",
        "test_batch": directory / f"{dim}_test_batch.jsonl",
        "test_results": directory / f"{dim}_test_results.jsonl",
    }


def recorded_evidence(state: dict, calibration_hash: str) -> dict[str, str]:
    return {
        "calibration": calibration_hash,
        "dev_batch": state["requests"]["dev"]["batch_sha256"],
        "dev_results": state["dev_pass"]["results_sha256"],
        "test_batch": state["requests"]["test"]["batch_sha256"],
        "test_results": state["test_attempt"]["results_sha256"],
    }


def load_validated_prompt(
    prompt_path: Path, context: str = "", dimensions_path: Path = Path("examples/dimensions.md"),
) -> tuple[str, dict]:
    """Load a judge only when its approval still matches its calibration run."""
    try:
        receipt = json.loads(read_utf8(receipt_path(prompt_path)))
        body = prompt_body(read_utf8(prompt_path))
        paths = validation_evidence(prompt_path)
        state_text = read_utf8(paths.pop("calibration"))
        state = json.loads(state_text)
        attempt = state["test_attempt"]
        metrics = attempt["metrics"]
        body_hash = digest(body)
        definition_hash = digest(load_dimension_definition(dimensions_path, prompt_path.stem))
        evidence = recorded_evidence(state, digest(state_text))
        if not (
            receipt["version"] == state["version"] == VERSION
            and receipt["dimension"] == state["dimension"] == prompt_path.stem
            and receipt["prompt_sha256"] == state["dev_pass"]["prompt_sha256"] == body_hash
            and all(state["requests"][part]["prompt_sha256"] == body_hash for part in ("dev", "test"))
            and receipt["definition_sha256"] == state["definition_sha256"] == definition_hash
            and state["context"] == context
            and receipt["context_sha256"] == digest(context)
            and receipt["evidence"] == evidence
            and all(file_digest(path) == evidence[name] for name, path in paths.items())
            and attempt["passed"] is True
            and 0.8 <= receipt["test_tpr"] == metrics["tpr"] <= 1
            and 0.8 <= receipt["test_tnr"] == metrics["tnr"] <= 1
            and len(TEXT_SLOT.findall(body)) == 1
        ):
            raise ValueError("approval does not match the prompt, definition, context, or evidence")
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise SystemExit(f"Validate the current judge on dev and test before use: {prompt_path.stem} ({error})") from error
    return body, receipt
