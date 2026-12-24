"""Paired evaluator comparisons on independent blind judgments."""

import fcntl
import json
from pathlib import Path
import secrets

from phase1 import judge_protocol as protocol, profile
from phase1.judge_protocol import digest, read_utf8
from phase1.profile import validator
from phase2.executions import canonical, stimulus_sha256
from phase2.refine import save_once, verify


def add_commands(sub):
    parser = sub.add_parser("benchmark", help="compare evaluators against independent blind human labels")
    parser.add_argument("--step", required=True, choices=("prepare", "compare", "select", "test"))
    parser.add_argument("--run-dir", required=True, type=Path)
    for key in ("profile", "dimension", "dev", "test", "candidates"):
        parser.add_argument("--" + key, help="required at prepare")
    parser.add_argument("--exclude", action="append", default=[], help="prior diagnosis label file at prepare")
    parser.add_argument("--candidate", help="name chosen at select")
    parser.add_argument("--reference", help="optional fixed comparator at select")
    parser.set_defaults(handler=_run)


def _json(path):
    return json.loads(read_utf8(path), object_pairs_hook=protocol.unique_fields)


def _keys(row):
    """Block reused documents and changed outputs for an exported execution."""
    text = row["text"]
    keys = {protocol.document_key(text)}
    try:
        obj = json.loads(text, object_pairs_hook=protocol.unique_fields)
    except json.JSONDecodeError:
        return keys
    if isinstance(obj, dict) and "input" in obj:
        if set(obj) - {"input", "context", "output"}:
            raise ValueError("Use blind execution exports without extra fields")
        keys.add(stimulus_sha256(obj))
    return keys


def _candidates(path, frozen, dimension):
    rows = _json(path)
    if not isinstance(rows, list) or len(rows) < 2:
        raise ValueError("Supply a JSON array of at least two evaluator candidates")
    candidates, identities = {}, set()
    for row in rows:
        if not isinstance(row, dict) or not all(
            isinstance(s, str) and s.isprintable() and s and s == s.strip()
            for s in (row.get("name"), row.get("evaluator"))
        ):
            raise ValueError("Declare candidate name and evaluator version with settings")
        name, evaluator = row["name"], row["evaluator"]
        if set(row) == {"name", "evaluator", "profile"} and row["profile"] is True:
            if not frozen or frozen.evaluator != evaluator:
                raise ValueError("Use the frozen profile's exact evaluator and settings")
            body = frozen._prompts[dimension]
        elif set(row) == {"name", "evaluator", "prompt"}:
            body = validator.get_body(path.parent / row["prompt"])
        else:
            raise ValueError("Specify exactly one of profile=true or prompt path per candidate")
        identity = (evaluator, digest(body))
        if name in candidates or identity in identities:
            raise ValueError("Duplicate name or evaluator/prompt combination")
        candidates[name] = dict(evaluator=evaluator, body=body, prompt_sha256=digest(body))
        identities.add(identity)
    return candidates


def _inputs(state):
    directory, dim = Path(state["profile"]), state["dimension"]
    policy = profile._policy(directory)
    frozen_path = directory / "profile.json"
    frozen = profile.load_profile(directory, _json(frozen_path)["evaluator"]) if frozen_path.exists() else None
    criteria = profile.criteria_digest(directory, dim)
    candidates = _candidates(Path(state["candidates"]), frozen, dim)
    material = [policy, protocol.load_dimension_definition(directory / "dimensions.md", dim)]
    material.extend(c["body"] for c in candidates.values())
    surfaces = [protocol.normalized_document(text) for text in material]
    excluded = set()
    calibration = directory / "labels.jsonl"
    for path in ([calibration] if calibration.exists() else []) + list(map(Path, state["exclude"])):
        for row in profile.labels(path, directory, audit=True):
            excluded.update(_keys(row))

    labels, keys = {}, {}
    for part in ("dev", "test"):
        rows = profile.labels(Path(state[part]), directory, audit=True)
        labels[part] = [r for r in rows if r["dimension"] == dim]
        if {r["human_label"] for r in labels[part]} != {"PASS", "FAIL"}:
            raise ValueError(f"Need both human PASS and FAIL for {dim} in {part}")
        keys[part] = set()
        for row in labels[part]:
            current = _keys(row)
            if current & excluded or (frozen and frozen.seen(row["text"])):
                raise ValueError("Repeated task or document across calibration, exclusions, dev or test")
            excerpt = validator.excerpt_pattern(protocol.normalized_document(row["text"]))
            if any(excerpt.search(surface) for surface in surfaces):
                raise ValueError("A benchmark example appears in the policy, criterion or a candidate prompt")
            excluded.update(current)
            keys[part].update(current)
    if {r["id"] for r in labels["dev"]} & {r["id"] for r in labels["test"]}:
        raise ValueError("Use disjoint label IDs across dev and test")
    paths = [state["candidates"], state["dev"], state["test"], *state["exclude"]]
    basis = dict(profile_id=frozen.id if frozen else None, criteria_sha256=criteria,
                 files=[protocol.file_digest(Path(p)) for p in paths],
                 prompts={k: v["prompt_sha256"] for k, v in candidates.items()})
    return basis, labels, keys, candidates, policy


def _batch(nonce, part, rows, candidates, policy, names):
    requests, index = [], {}
    for name in names:
        c = candidates[name]
        index[name] = []
        for row in rows:
            prompt = protocol.render_prompt(c["body"], protocol.document_input(
                row["text"], row.get("facts", "")), policy)
            key = digest(canonical([nonce, part, name, row["id"], c["evaluator"], prompt]))
            requests.append(dict(id=key, evaluator=c["evaluator"], prompt=prompt))
            index[name].append(key)
    # Shuffle opaque keys so class order and pairings are not exposed.
    return validator.json_lines(sorted(requests, key=lambda r: r["id"])), index


def _score(rows, ids, candidate, answers):
    results = validator.ordered_results([answers[k] for k in ids], ids, candidate["evaluator"])
    pairs = [dict(id=r["id"], source=r["source"], human=r["human_label"],
                  judge=a["verdict"].partition(":")[0]) for r, a in zip(rows, results)]
    by_class = {}
    for label in ("PASS", "FAIL"):
        judgments = [p["judge"] for p in pairs if p["human"] == label]
        correct, n = judgments.count(label), len(judgments)
        by_class[label] = dict(total=n, agreements=correct, abstentions=judgments.count("MISSING"),
                               rate=correct/n, ci95=list(validator.wilson_ci(correct/n, n)))
    return dict(evaluator=candidate["evaluator"], prompt_sha256=candidate["prompt_sha256"],
                total=len(pairs), agreements=sum(p["human"] == p["judge"] for p in pairs),
                false_passes=sum(p["human"] == "FAIL" and p["judge"] == "PASS" for p in pairs),
                false_alarms=sum(p["human"] == "PASS" and p["judge"] == "FAIL" for p in pairs),
                abstentions=sum(p["judge"] == "MISSING" for p in pairs), by_class=by_class, pairs=pairs)


def _scores(folder, part, batch, rows, candidates, *, publish=False):
    requests, index = batch
    verify(folder / f"{part}_requests.jsonl", digest(requests))
    source = folder / f"{part}_responses.jsonl"
    raw = read_utf8(source)
    responses = validator.parse_rows(raw, source)
    if any(not isinstance(r.get("id"), str) for r in responses):
        raise ValueError("Every verdict requires its original request ID")
    answers = {r["id"]: r for r in responses}
    if len(answers) != len(responses) or set(answers) != {k for ids in index.values() for k in ids}:
        raise ValueError("Missing, duplicate or unexpected verdict IDs")
    scores = {name: _score(rows, ids, candidates[name], answers) for name, ids in index.items()}
    output = folder / f"{part}.json"
    report = json.dumps(scores, ensure_ascii=False, indent=2) + "\n"
    if publish:
        save_once(output, report)
    else:
        verify(output, digest(report))
    return scores, digest(raw)


def _show(scores):
    for name, score in scores.items():
        print(f'{name}   {score["agreements"]}/{score["total"]} agreements, '
              f'{score["false_passes"]} false passes, {score["false_alarms"]} false alarms, '
              f'{score["abstentions"]} abstentions')
        for label, m in score["by_class"].items():
            lo, hi = m["ci95"]
            print(f'  Human {label}: {m["agreements"]}/{m["total"]} (95% Wilson {lo:.1%}–{hi:.1%})')


def _send(folder, part, batch):
    path = folder / f"{part}_requests.jsonl"
    save_once(path, batch[0])
    print(f"Send each prompt in {path} separately. Save results to {folder / (part + '_responses.jsonl')}.")


def reserved(directory):
    """All benchmark stimuli, including sealed tests and unfinished runs."""
    path = directory / ".benchmarks.json"
    if not path.exists():
        return set()
    return {key for entry in _json(path).values() for part in ("dev", "test") for key in entry[part]}


def _prepare(args, directory, history):
    state = dict(version=1, nonce=secrets.token_hex(24), profile=str(directory), dimension=args.dimension,
                 exclude=[str(Path(p).absolute()) for p in args.exclude],
                 **{k: str(Path(getattr(args, k)).absolute()) for k in ("dev", "test", "candidates")})
    basis, labels, keys, candidates, policy = _inputs(state)
    state.update(basis)
    registry = directory / ".registry-inputs.jsonl"
    if registry.exists():
        for line in read_utf8(registry).splitlines():
            if (keys["dev"] | keys["test"]).intersection(json.loads(line)):
                raise ValueError("Benchmark task overlaps with prior registry evidence")
    # Reserve tests at enrollment, including runs abandoned before selection.
    for prior in history.values():
        if keys["test"].intersection(prior["dev"] + prior["test"]) or keys["dev"].intersection(prior["test"]):
            raise ValueError("Previously reserved test or development material. Collect fresh test cases.")
    folder = args.run_dir
    folder.mkdir(mode=0o700, parents=True)
    save_once(folder / ".gitignore", "*\n")
    save_once(folder / "run.json", canonical(state))
    history[state["nonce"]] = dict(state=digest(canonical(state)), dev=sorted(keys["dev"]),
                                   test=sorted(keys["test"]))
    validator.write_atomic(directory / ".benchmarks.json", canonical(history))
    _send(folder, "dev", _batch(state["nonce"], "dev", labels["dev"], candidates, policy, candidates))


def _advance(folder, state, history, step, candidate=None, reference=None):
    entry = history[state["nonce"]]
    verify(folder / "run.json", entry["state"])
    basis, labels, _, candidates, policy = _inputs(state)
    if any(state[k] != v for k, v in basis.items()):
        raise ValueError("Benchmark inputs changed. Restore the enrolled files.")
    path = Path(state["profile"]) / ".benchmarks.json"
    dev = _batch(state["nonce"], "dev", labels["dev"], candidates, policy, candidates)
    if step == "compare" and "comparison" in entry:
        raise ValueError("Development comparison already scored")
    if step != "compare" and "comparison" not in entry:
        raise ValueError("Compare the development batch first")
    comparison, checksum = _scores(folder, "dev", dev, labels["dev"], candidates, publish=step == "compare")
    if step == "compare":
        entry["comparison"] = checksum
        validator.write_atomic(path, canonical(history))
        return _show(comparison)
    if checksum != entry["comparison"]:
        raise ValueError("Development responses changed")
    if step == "select":
        if "selected" in entry:
            raise ValueError("Selection already locked")
        if candidate not in candidates or reference == candidate or (
                reference is not None and reference not in candidates):
            raise ValueError("Choose a candidate and optionally a distinct reference from the comparison")
        if any((folder / name).exists() for name in ("test_requests.jsonl", "test_responses.jsonl", "test.json")):
            raise ValueError("Unexpected test files before selection")
        entry.update(selected=candidate, reference=reference, test_nonce=secrets.token_hex(24))
        validator.write_atomic(path, canonical(history))
    selected, baseline = entry.get("selected"), entry.get("reference")
    final = None
    if selected:
        test = _batch(entry["test_nonce"], "test", labels["test"], candidates, policy,
                      [selected, baseline] if baseline else [selected])
        if step == "select":
            return _send(folder, "test", test)
        if step == "test" and "final" in entry:
            raise ValueError("Final test already scored")
        if step == "test" or "final" in entry:
            final, checksum = _scores(folder, "test", test, labels["test"], candidates, publish=step == "test")
            if step == "test":
                entry["final"] = checksum
                validator.write_atomic(path, canonical(history))
                return _show(final)
            if checksum != entry["final"]:
                raise ValueError("Test responses changed")
    elif step == "test":
        raise ValueError("Lock a selection before opening the final test")
    return dict(**state, comparison=comparison, selected=selected, reference=baseline, final=final)


def verified(run_dir: Path):
    """Recompute scored comparisons from their enrolled inputs and pinned response files."""
    state = _json(run_dir / "run.json")
    return _advance(run_dir, state, _json(Path(state["profile"]) / ".benchmarks.json"), "verify")


def _run(args):
    preparing = args.step == "prepare"
    inputs = [args.profile, args.dimension, args.dev, args.test, args.candidates]
    if (preparing and not all(inputs)) or (not preparing and (any(inputs) or args.exclude)):
        raise ValueError("Specify --profile, --dimension, --dev, --test and --candidates at prepare only")
    if args.step != "select" and (args.candidate or args.reference):
        raise ValueError("Supply --candidate and optional --reference at select only")
    state = None if preparing else _json(args.run_dir / "run.json")
    directory = Path(args.profile if preparing else state["profile"]).absolute()
    with (directory / ".profile.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = directory / ".benchmarks.json"
        history = _json(path) if path.exists() else {}
        if preparing:
            return _prepare(args, directory, history)
        return _advance(args.run_dir, state, history, args.step, args.candidate, args.reference)


def prepare(args):
    """Enroll a benchmark from a programmatic caller."""
    from argparse import Namespace
    return _run(Namespace(**{**vars(args), "step": "prepare", "candidate": None, "reference": None}))
