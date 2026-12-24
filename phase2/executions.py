"""Evaluate recorded agent executions and optionally join verified blind reviews."""

from argparse import Namespace
from collections import Counter
import json
import math
from pathlib import Path
import re

from phase1.judge_protocol import digest, read_utf8, unique_fields, calibration_path
from phase2 import review
from phase2.refine import save_once, verify


REQUIRED = {'case_id', 'variant', 'input', 'output', 'expected'}
METRICS = {'latency_ms', 'tokens', 'cost_usd'}
FIELDS = REQUIRED | METRICS | {'round', 'context', 'split', 'prompt_sha256'}
KINDS = {'text': 'text', 'json': 'value', 'action': 'action', 'silence': None, 'error': 'message'}


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def _normalize(value):
    if isinstance(value, str):
        return ' '.join(value.casefold().split())
    if isinstance(value, list):
        return [_normalize(item) for item in value]
    if isinstance(value, dict):
        return {k: _normalize(v) for k, v in value.items()}
    return value


def stimulus_sha256(row):
    # Conservative split isolation. Case pairing still uses exact inputs.
    return digest(canonical(_normalize([row['input'], row.get('context')])))


def case_sha256(row):
    return digest(canonical([row['case_id'], row['input'], row.get('context'), row['expected']]))


def _name(value):
    return isinstance(value, str) and value.isprintable() and value and value == value.strip()


def _output(data):
    if not isinstance(data, dict) or not isinstance(data.get('kind'), str) or data['kind'] not in KINDS:
        raise ValueError('Output requires kind text, json, action, silence or error')
    kind = data['kind']
    key = KINDS[kind]
    if key and (key not in data or (kind != 'json' and
                                   (not isinstance(data[key], str) or not data[key].strip()))):
        raise ValueError(f'{kind} output requires {key}')
    if kind != 'error' and 'error' in data:
        raise ValueError('Record execution errors using kind error')
    if kind == 'silence' and {'text', 'action', 'message', 'value'} & data.keys():
        raise ValueError('Silence cannot contain a response or error')


def validate(rows):
    """Normalize records and check the identity of each case across variants."""
    normalized, ids, cases, splits, prompts = [], set(), {}, {}, {}
    for number, raw in enumerate(rows, 1):
        if not isinstance(raw, dict) or not REQUIRED <= raw.keys() <= FIELDS:
            raise ValueError(f'Row {number} needs {sorted(REQUIRED)} and only known optional fields')
        canonical(raw).encode('utf-8')  # refuse nonfinite JSON and invalid Unicode
        row = {'round': 1, 'context': None, 'split': 'dev', **raw}
        case, variant, attempt = row['case_id'], row['variant'], row['round']
        if not _name(case) or not _name(variant) or type(attempt) is not int or attempt < 1:
            raise ValueError(f'Row {number} needs nonempty case_id, variant and a positive integer round')
        if (case, variant, attempt) in ids:
            raise ValueError(f'Duplicate execution for {case}, {variant}, round {attempt}')
        ids.add((case, variant, attempt))
        if row['input'] is None or (isinstance(row['input'], str) and not row['input'].strip()):
            raise ValueError('An execution requires its original input')
        split = row['split']
        if split not in ('dev', 'test') or splits.setdefault(stimulus_sha256(row), split) != split:
            raise ValueError('Use dev or test and keep input/context pairs in one split')
        expected = row['expected']
        if not isinstance(expected, dict) or not expected or not all(_name(k) for k in expected):
            raise ValueError('Expected must name one or more exact output fields')
        if 'kind' in expected and (not isinstance(expected['kind'], str) or expected['kind'] not in KINDS):
            raise ValueError('Unknown expected output kind')
        if 'execution_ok' in expected or any(k.startswith('profile.') for k in expected):
            raise ValueError('execution_ok and profile.* are reserved')
        _output(row['output'])
        fingerprint = (case_sha256(row), split)
        if cases.setdefault(case, fingerprint) != fingerprint:
            raise ValueError(f'Case {case} changed input, context, expectations or split')
        prompt = row.get('prompt_sha256')
        if 'prompt_sha256' in row and not (isinstance(prompt, str) and re.fullmatch('[a-f0-9]{64}', prompt)):
            raise ValueError('Expected a lowercase SHA-256 prompt digest')
        if prompts.setdefault(variant, prompt) != prompt:
            raise ValueError(f'Inconsistent prompt digest for {variant}')
        for metric in METRICS & row.keys():
            value = row[metric]
            if (type(value) not in (int, float) or value < 0 or value > 1e308 or
                    not math.isfinite(value) or (metric == 'tokens' and type(value) is not int)):
                raise ValueError(f'Invalid {metric} for {case}')
        normalized.append(row)
    if not normalized:
        raise ValueError('Empty execution dataset')
    return normalized


def read_rows(path):
    return validate(json.loads(line, object_pairs_hook=unique_fields)
                    for line in read_utf8(path).splitlines() if line.strip())


def _document(row):
    # Do not reveal variant, expected answers, scores or usage to the judge.
    return canonical({key: row[key] for key in ('input', 'context', 'output')})


def _documents(rows):
    return {digest(text): text for text in map(_document, rows)}


def export(args):
    rows = read_rows(args.input)
    if args.calibration:
        if any(row['split'] != 'dev' for row in rows):
            raise ValueError('Reserve test cases for evaluation')
        if len({stimulus_sha256(r) for r in rows}) != len(rows):
            raise ValueError('Use one calibration example per distinct input and context')
    documents = _documents(rows)
    folder = args.run_dir
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    save_once(folder / '.gitignore', '*\n')
    manifest = []
    for key, text in sorted(documents.items()):
        name = key + '.json'
        save_once(folder / name, text)
        manifest.append(canonical({'id': key, 'document': name}) + '\n')
    save_once(folder / 'manifest.jsonl', ''.join(manifest))
    print(f'Exported {len(documents)} distinct blind examples to {folder / "manifest.jsonl"}')


def verified_report(batch, folder):
    data = review.results(batch, folder)
    verify(folder / 'report.json', digest(review.serialized(data)))
    verify(folder / 'report.md', digest('\n'.join(review.report_lines(data)) + '\n'))
    return data


def _verified_reviews(rows, folder, evaluator):
    batch = review.restore(Namespace(run_dir=folder, evaluator=evaluator))
    data = verified_report(batch, folder)
    documents = _documents(rows)
    if len(batch.documents) != len(documents) or any(
        d['facts'] or documents.get(d['id']) != d['text'] for d in batch.documents
    ):
        raise ValueError('Blind review does not match the executions')
    # A model must not be evaluated on a task seen during judge calibration,
    # even when the new agent gave a different answer to the same question.
    tasks = {stimulus_sha256(r) for r in rows}
    for dim in batch.standard.dimensions:
        prompt = Path(batch.state['profile']) / 'judge_prompts' / (dim + '.md')
        state = json.loads(read_utf8(calibration_path(prompt)))
        enrolled = set()
        for group in state['examples'].values():
            for item in group:
                obj = json.loads(item['text'], object_pairs_hook=unique_fields)
                if not isinstance(obj, dict) or set(obj) != {'input', 'context', 'output'} or item.get('facts'):
                    raise ValueError('Use an agent profile calibrated on exported executions')
                stimulus = stimulus_sha256(obj)
                if stimulus in enrolled:
                    raise ValueError('Agent calibration requires distinct input/context pairs')
                enrolled.add(stimulus)
                if stimulus in tasks:
                    raise ValueError('Execution input overlaps with evaluator calibration')
    return data


def _score(rows, review_dir, evaluator):
    rows = validate(rows)
    if (review_dir is None) != (evaluator is None):
        raise ValueError('Supply both --review-dir and --evaluator for calibrated scoring')
    scored, judgments = [], {}
    result = {'version': 1, 'profile_id': None, 'rows': scored}
    if review_dir is not None:
        folder = Path(review_dir).resolve()
        data = _verified_reviews(rows, folder, evaluator)
        judgments = {doc['id']: doc['checks'] for doc in data['documents']}
        result.update(profile_id=data['profile_id'], evaluator=evaluator, review_dir=str(folder),
                      report_sha256=digest(review.serialized(data)))
    for row in rows:
        output = row['output']
        checks, reasons = {'execution_ok': 'PASS'}, {}
        for field, expected in row['expected'].items():
            if field not in output or canonical(output[field]) != canonical(expected):
                checks[field] = 'FAIL'
                reasons[field] = f'Expected {canonical(expected)}, received ' + (
                    canonical(output[field]) if field in output else 'no value')
            else:
                checks[field] = 'PASS'
        if output['kind'] == 'error':
            checks['execution_ok'] = 'FAIL'
            reasons['execution_ok'] = output['message']
        if judgments:
            for name, item in judgments[digest(_document(row))].items():
                criterion = 'profile.' + name
                if criterion in checks:
                    raise ValueError('Ambiguous profile criterion ' + name)
                checks[criterion] = item['status']
                reasons[criterion] = item['reason']
        status = next(s for s in ('NEEDS_HUMAN', 'FAIL', 'PASS') if s in checks.values())
        scored.append(dict(row, case_sha256=case_sha256(row), checks=checks, reasons=reasons, status=status))
    return result


def evaluate(rows, review_dir=None, evaluator=None, *, registry_dir=None):
    from phase2 import registry
    result = _score(rows, review_dir, evaluator)
    receipt = registry.assess(result, registry_dir)
    if receipt is not None:
        result['registry'] = receipt
    result['sha256'] = digest(canonical(result))
    return result


def load_evaluation(path):
    """Recompute checks and reverify any external report before downstream use."""
    data = json.loads(read_utf8(Path(path)), object_pairs_hook=unique_fields)
    if not isinstance(data, dict) or not isinstance(data.get('rows'), list):
        raise ValueError('Expected an evaluation file')
    rows = [{k: row[k] for k in FIELDS if k in row} for row in data['rows']]
    current = _score(rows, data.get('review_dir'), data.get('evaluator'))
    if 'registry' in data:
        current['registry'] = data['registry']
    current['sha256'] = digest(canonical(current))
    if canonical(data) != canonical(current):
        raise ValueError('Evaluation changed since scoring')
    return current


def _run(args):
    data = evaluate(read_rows(args.input), args.review_dir, args.evaluator, registry_dir=getattr(args, 'registry', None))
    with args.out.open('x', encoding='utf-8') as stream:
        stream.write(review.serialized(data))
    print(f'Wrote {args.out}', dict(Counter(r['status'] for r in data['rows'])))

    if data.get('registry', {}).get('blockers'):
        print('Advisory only.', *data['registry']['blockers'])
        return 1


def add_commands(sub):
    from phase2 import registry
    score = sub.add_parser('evaluate', help='score recorded agent executions against their expected behavior')
    score.add_argument('--input', type=Path, required=True, help='execution JSONL')
    score.add_argument('--out', type=Path, required=True, help='new evaluation JSON file')
    score.add_argument('--review-dir', type=Path, help='verified agent profile report directory')
    score.add_argument('--evaluator', help='declared evaluator used in the profile')
    registry.option(score)
    score.set_defaults(handler=_run)
    blind = sub.add_parser('export', help='prepare blind execution examples for labels or profile checks')
    blind.add_argument('--input', required=True, type=Path)
    blind.add_argument('--run-dir', required=True, type=Path)
    blind.add_argument('--calibration', action='store_true', help='require development-only, distinct inputs')
    blind.set_defaults(handler=export)
