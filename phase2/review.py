"""Batch checks on unchanged documents, with an optional blind human audit."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from html import escape
import json
from pathlib import Path
import re
import secrets

from phase1 import profile
from phase1.profile_labels import read_manifest
from phase2.checks import digest, read, run_cheap_checks
from phase2.refine import save_once, unique_fields, verify


def add_commands(sub):
    for name, handler, description in (
        ('check', check, 'prepare independent checks on one or more documents'),
        ('report', report, 'verify responses and report each document’s results'),
        ('audit', audit, 'compare completed checks with fresh blind human labels'),
    ):
        command = sub.add_parser(name, help=description)
        command.add_argument('--run-dir', required=True, type=Path)
        command.add_argument('--evaluator', required=True, help='same model and settings as calibration')
        if name == 'check':
            command.add_argument('--profile', required=True, type=Path)
            command.add_argument('--input', required=True, type=Path, help='document manifest in JSONL')
        if name == 'audit':
            command.add_argument('--labels', required=True, type=Path, help='fresh blind human labels')
        command.set_defaults(handler=handler)


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


@dataclass
class Batch:
    state: dict
    standard: profile.Profile
    documents: list[dict]
    requests: str
    index: dict[str, tuple[str, str]]


def prepare(directory: Path, manifest: Path, evaluator: str, nonce: str) -> Batch:
    standard = profile.load_profile(directory, evaluator)
    rows = read_manifest(manifest)
    # Bind both the file list and the actual text and evidence behind each entry.
    state = dict(version=1, profile=str(directory), profile_id=standard.id, evaluator=evaluator,
                 manifest=str(manifest), inputs_sha256=digest(encode([digest(read(manifest)), rows])),
                 nonce=nonce)
    key = digest(encode(state))
    requests, index = [], {}
    for row in rows:
        for dimension in standard.dimensions:
            prompt = standard.render(dimension, row['text'], row['facts'])
            request_id = digest(encode([key, row['id'], dimension, prompt]))
            index[request_id] = (row['id'], dimension)
            requests.append(encode(dict(id=request_id, dimension=dimension, prompt=prompt,
                                        evaluator=evaluator)) + '\n')
    content = ''.join(requests)
    state['requests_sha256'] = digest(content)
    return Batch(state, standard, rows, content, index)


def check(args):
    batch = prepare(args.profile.absolute(), args.input.absolute(), args.evaluator, secrets.token_hex(16))
    folder = args.run_dir
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    save_once(folder / '.gitignore', '# Private document checks and reviewer decisions\n*\n')
    save_once(folder / 'requests.jsonl', batch.requests)
    save_once(folder / 'run.json', encode(batch.state) + '\n')
    print(f'Prepared {len(batch.index)} checks for {len(batch.documents)} documents. '
          f'Send each prompt in {folder / "requests.jsonl"} separately. '
          f'Save id, evaluator and verdict for each in {folder / "responses.jsonl"}.')


def restore(args) -> Batch:
    state = json.loads(read(args.run_dir / 'run.json'), object_pairs_hook=unique_fields)
    if not isinstance(state, dict) or not all(isinstance(state.get(k), str) for k in
                                              ('profile', 'manifest', 'nonce', 'evaluator')):
        raise ValueError('Invalid batch metadata')
    if args.evaluator != state['evaluator']:
        raise ValueError('The declared evaluator differs from the batch')
    batch = prepare(Path(state['profile']), Path(state['manifest']), args.evaluator, state['nonce'])
    if state != batch.state:
        raise ValueError('Profile, documents or requests changed. Start a new batch.')
    verify(args.run_dir / 'requests.jsonl', state['requests_sha256'])
    return batch


def results(batch: Batch, folder: Path) -> dict:
    checks = {}
    for doc in batch.documents:
        rules = batch.standard.cheap_checks
        outcomes = run_cheap_checks(doc['text'], rules, strict=True)
        checks[doc['id']] = {
            rule['name']: dict(kind='rule', status=outcomes[rule['name']], reason=rule['rule'])
            for rule in rules
        }
    path = folder / 'responses.jsonl'
    fingerprint = digest(read(path))
    rows = profile.responses(path, list(batch.index), batch.standard.evaluator)
    verify(path, fingerprint)
    for row in rows:
        name, dimension = batch.index[row['id']]
        status, reason = row['verdict'].split(':', 1)
        checks[name][dimension] = dict(kind='judge', status='NEEDS_HUMAN' if status == 'MISSING' else status,
                                       reason=reason.strip())

    documents = []
    totals = dict(total=len(batch.documents), PASS=0, FAIL=0, NEEDS_HUMAN=0)
    for doc in batch.documents:
        details = checks[doc['id']]
        statuses = {value['status'] for value in details.values()}
        status = next(s for s in ('NEEDS_HUMAN', 'FAIL', 'PASS') if s in statuses)
        totals[status] += 1
        documents.append(dict(id=doc['id'], status=status, checks=details,
                              text_sha256=digest(doc['text']), facts_sha256=digest(doc['facts'])))
    return dict(version=1, profile_id=batch.standard.id, evaluator=batch.standard.evaluator,
                inputs_sha256=batch.state['inputs_sha256'], requests_sha256=batch.state['requests_sha256'],
                responses_sha256=fingerprint, calibration=batch.standard.metrics,
                min_per_class=batch.standard.min_per_class, warnings=batch.standard.warnings,
                summary=totals, documents=documents)


def cell(value: str) -> str:
    """Keep model explanations and document names inert inside Markdown tables."""
    return re.sub(r'([\\`|*_\[\]~])', r'\\\1', escape(' '.join(value.split()), quote=False))


def rate(metrics: dict, kind: str) -> str:
    hits, misses = ('tp', 'fn') if kind == 'tpr' else ('tn', 'fp')
    total = metrics[hits] + metrics[misses]
    if not total:
        return 'No scored examples'
    low, high = metrics[kind + '_ci']
    return f'{metrics[hits]}/{total} ({metrics[kind]:.1%}, {low:.1%}–{high:.1%})'


def calibration(data):
    lines = [
        '## Performance on held-out examples', '',
        'Each rate shows agreement with blind human labels and a 95% Wilson interval. '
        'These estimates describe the sample used in calibration.', '',
        '| Criterion | Human PASS | Human FAIL | False passes | False alarms |',
        '| --- | --- | --- | --- | --- |',
    ]
    for name, m in data['calibration'].items():
        lines.append(f'| {cell(name)} | {rate(m, "tpr")} | {rate(m, "tnr")} | {m["fp"]} | {m["fn"]} |')
    lines.extend(['', f'Declared evaluator **{cell(data["evaluator"])}** · Profile `{data["profile_id"]}`'])
    lines.extend(f'\n{cell(message)}' for message in data['warnings'])
    return lines


def report_lines(data):
    s = data['summary']
    lines = [
        f'{s["total"]} documents · {s["PASS"]} passed · {s["FAIL"]} failed · '
        f'{s["NEEDS_HUMAN"]} need human input', '',
        'Resolve missing facts first, then review failed checks. '
        'These results leave the documents unchanged and do not grant approval.', '',
        '| Document | Overall | Check | Result | Rule or explanation |',
        '| --- | --- | --- | --- | --- |',
    ]
    for doc in sorted(data['documents'], key=lambda d: d['status'] == 'PASS'):
        for name, result in sorted(doc['checks'].items(), key=lambda pair: pair[1]['status'] == 'PASS'):
            lines.append(f'| {cell(doc["id"])} | {doc["status"]} | {cell(name)} | '
                         f'{result["status"]} | {cell(result["reason"])} |')
    return lines + [''] + calibration(data)


def serialized(data):
    return json.dumps(data, ensure_ascii=False, indent=2) + '\n'


def write_reports(folder, name, data, lines):
    save_once(folder / f'{name}.json', serialized(data))
    save_once(folder / f'{name}.md', '\n'.join(lines) + '\n')
    print(f'{lines[0]}. See {folder / (name + ".md")} and {folder / (name + ".json")}.')


def report(args):
    data = results(restore(args), args.run_dir)
    write_reports(args.run_dir, 'report', data, report_lines(data))
    return int(data['summary']['PASS'] != data['summary']['total'])


def audit_data(batch, report, label_file):
    """Compare only fresh, independently labeled pairs against the exact reviewed inputs."""
    docs = {row['id']: row for row in batch.documents}
    reviewed = {row['id']: row['checks'] for row in report['documents']}
    groups = {name: [] for name in batch.standard.dimensions}
    labels_hash = digest(read(label_file))
    labels = profile.labels(label_file, Path(batch.state['profile']), audit=True)
    verify(label_file, labels_hash)
    counts = Counter()
    for row in labels:
        key, name, expected = row['id'], row['dimension'], row['human_label']
        if name not in groups or key not in docs or any(
            row.get(field, '') != docs[key][field] for field in ('text', 'facts')
        ):
            raise ValueError(f'Label does not match the reviewed input for {key!r} and {name!r}')
        actual = reviewed[key][name]['status']
        if batch.standard.seen(row['text']):
            outcome = 'calibration_overlap'
        elif actual == 'NEEDS_HUMAN':
            outcome = 'abstentions'
        elif actual == expected:
            outcome = 'agreements'
        else:
            outcome = 'false_passes' if actual == 'PASS' else 'false_alarms'
        counts[outcome] += 1
        groups[name].append(dict(id=key, human=expected, judge=actual, outcome=outcome,
                                 source=row['source']))

    observed = {}
    for name, pairs in groups.items():
        scored = [p for p in pairs if p['outcome'] not in ('abstentions', 'calibration_overlap')]
        metrics = asdict(profile.validator.compute_metrics(
            [{'label': p['human'] == 'PASS'} for p in scored],
            [{'verdict': p['judge'] + ':'} for p in scored]))
        # An absent class gives no rate estimate. Never display it as zero agreement.
        for rate_name, support in [('tpr', metrics['tp'] + metrics['fn']),
                                   ('tnr', metrics['tn'] + metrics['fp'])]:
            if not support:
                metrics[rate_name] = metrics[rate_name + '_ci'] = None
        observed[name] = dict(metrics=metrics, pairs=pairs,
                              abstentions=sum(p['outcome'] == 'abstentions' for p in pairs),
                              calibration_overlap=sum(p['outcome'] == 'calibration_overlap' for p in pairs))
    summary = {key: counts[key] for key in ('agreements', 'false_passes', 'false_alarms',
                                           'abstentions', 'calibration_overlap')}
    summary.update(available=len(batch.index), labeled=len(labels),
                   compared=counts['agreements'] + counts['false_passes'] + counts['false_alarms'])
    return dict(version=1, profile_id=batch.standard.id, evaluator=batch.standard.evaluator,
                report_sha256=digest(serialized(report)), labels_sha256=labels_hash, summary=summary,
                observed=observed, calibration=batch.standard.metrics, warnings=batch.standard.warnings)


def audit_lines(data):
    s = data['summary']
    matches = (f'{s["agreements"]}/{s["compared"]} agreements' if s['compared']
               else 'No scored comparisons')
    lines = [
        f'{matches} · {s["false_passes"]} false passes · '
        f'{s["false_alarms"]} false alarms · {s["abstentions"]} abstentions · '
        f'{s["calibration_overlap"]} overlaps with calibration', '',
        f'Human reviewers labeled {s["labeled"]} of {s["available"]} checks. '
        'Rates exclude abstentions and documents seen during calibration. '
        'Review disagreements and differences in the document sample before drawing conclusions. '
        'This audit leaves the evaluator unchanged.', '',
        '## New examples', '',
        '| Criterion | Human PASS | Human FAIL | False passes | False alarms | Abstentions | Overlaps |',
        '| --- | --- | --- | --- | --- | --- | --- |',
    ]
    issues = []
    for name, group in data['observed'].items():
        m = group['metrics']
        lines.append(f'| {cell(name)} | {rate(m, "tpr")} | {rate(m, "tnr")} | {m["fp"]} | {m["fn"]} | '
                     f'{group["abstentions"]} | {group["calibration_overlap"]} |')
        for pair in group['pairs']:
            if pair['outcome'] != 'agreements':
                issues.append(f'| {cell(pair["id"])} | {cell(name)} | {pair["human"]} | '
                              f'{pair["judge"]} | {pair["outcome"].replace("_", " ")} |')
    if issues:
        lines.extend(['', '## Inspect these checks in the document report', '',
                      '| Document | Criterion | Human | Evaluator | Outcome |',
                      '| --- | --- | --- | --- | --- |', *issues])
    return lines + [''] + calibration(data)


def audit(args):
    batch = restore(args)
    prior = results(batch, args.run_dir)
    verify(args.run_dir / 'report.json', digest(serialized(prior)))
    verify(args.run_dir / 'report.md', digest('\n'.join(report_lines(prior)) + '\n'))
    data = audit_data(batch, prior, args.labels)
    write_reports(args.run_dir, 'audit', data, audit_lines(data))
    return int(data['summary']['agreements'] != data['summary']['labeled'])
