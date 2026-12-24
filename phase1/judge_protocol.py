"""Shared prompt rendering and calibration receipt verification."""

import hashlib
import json
import re
from pathlib import Path


VERSION = 1
DOCUMENT_VERSION = 2
TEXT_SLOT = re.compile(r"(?m)^\{TEXT\}(?=\r?$)")
FRONTMATTER = re.compile(r"\A---\r?\n.*?^---\r?\n(?:\r?\n)*", re.M | re.S)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_utf8(path: Path) -> str:
    return path.read_bytes().decode("utf-8")


def unique_fields(pairs: list) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return result


def document_input(text: str, facts: str) -> str:
    """Use the exact same data boundary for demonstration, validation and reuse."""
    if not isinstance(text, str) or not text.strip() or not isinstance(facts, str):
        raise ValueError("Supply non-empty document text and string facts")
    return json.dumps({"facts": facts, "text": text}, ensure_ascii=False)


def normalized_document(text: str) -> str:
    """Ignore ordinary Markdown formatting when checking for repeated examples."""
    return " ".join(re.findall(r"[^\W_]+", text.casefold())) or text.strip()


def document_key(text: str) -> str:
    return digest(normalized_document(text))


def fact_key(text: str) -> str:
    """Deduplicate equivalent fact files without conflating signs, units or case."""
    return digest(text.replace("\r\n", "\n").strip())


def prompt_body(text: str) -> str:
    return FRONTMATTER.sub("", text, count=1)


def headings(text):
    """Yield ATX heading, level and start offset outside backtick/tilde fences."""
    fence = ''
    for match in re.finditer(r'^(.*)$', text, re.M):
        line = match[1].rstrip('\r')
        if fence:
            if re.fullmatch(r' {0,3}' + fence[0] + '{' + str(len(fence)) + r',}\s*', line):
                fence = ''
            continue
        start = re.match(r' {0,3}(`{3,}|~{3,})', line)
        if start:
            fence = start[1]
            continue
        heading = re.match(r' {0,3}(#{1,6})[ \t]+', line)
        if heading:
            yield re.sub(r'\s+#+$', '', line.strip()), len(heading[1]), match.start()


def sections(text):
    entries = list(headings(text))
    for i, (name, level, start) in enumerate(entries):
        end = next((pos for _, n, pos in entries[i+1:] if n <= level), len(text))
        yield name, text[start:end]


def load_dimension_definition(dimensions_path: Path, dimension: str) -> str:
    """Read complete judge definitions using the same fenced sections as CLI checks."""
    group = None
    for heading, block in sections(read_utf8(dimensions_path)):
        if heading.startswith(("## ", "# ")):
            group = heading
        if group == "## LLM Judge Dimensions" and heading.startswith("### ") and heading[4:].strip() == dimension:
            # Preserve the line ending normalization used by previous receipts.
            lines = block.splitlines()
            if any(line.strip() for line in lines[1:]):
                return "\n".join(lines).strip()
            break
    raise ValueError(f"No definition for {dimension} in {dimensions_path}")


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
    *, evaluator: str | None = None,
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
            receipt["version"] == state["version"] == (VERSION if evaluator is None else DOCUMENT_VERSION)
            and receipt.get("evaluator") == state.get("evaluator") == evaluator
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
