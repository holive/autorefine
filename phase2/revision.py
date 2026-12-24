"""Stage a judge prompt change from verified disagreements. Never modify a profile."""

from argparse import Namespace
import json
from pathlib import Path

from phase1 import judge_protocol as protocol, profile
from phase2 import benchmark, registry
from phase2.refine import save_once
from phase2.review import serialized


ADVICE = {
    'false_passes': (
        'Before passing, check each requirement against the entire response. '
        'Look for a later statement that breaks the rule even if the opening complies. '
        'Identify the specific violation if you find one.'
    ),
    'false_alarms': (
        'Before failing, identify the exact passage or required element missing under '
        'this rule. Allow equivalent wording. Do not penalize a style preference '
        'or impose a requirement the rule does not contain.'
    ),
}


def add_commands(sub):
    cmd = sub.add_parser('revise', help='test a judge prompt change against new blind labels')
    steps = cmd.add_subparsers(dest='step', required=True)
    for action, help_text in (
        ('draft', 'inspect verified disagreements and stage a prompt'),
        ('prepare', 'freeze the prompt pair and prepare a fresh benchmark'),
        ('review', 'check paired results for targeted gains and regressions'),
        ('decide', 'record a human decision without changing the profile'),
    ):
        step = steps.add_parser(action, help=help_text)
        step.add_argument('--run-dir', required=True, type=Path)
        step.set_defaults(handler=handle)
        if action == 'draft':
            step.add_argument('--registry', required=True, type=Path)
            step.add_argument('--dimension', required=True)
            step.add_argument('--target', required=True, choices=ADVICE)
        elif action == 'prepare':
            for split in ('dev', 'test'):
                step.add_argument('--' + split, required=True, type=Path, help='fresh blind labels')
        elif action == 'decide':
            step.add_argument('--decision', required=True, choices=('accept', 'reject'))


def diagnose(directory, dimension, target):
    record = registry.read_registry(directory)
    if dimension not in record['criteria'] or target not in ADVICE:
        raise ValueError('Choose a registered criterion and a supported error type')
    # Registry replay checks stimulus independence within and across batches.
    errors = {name: [] for name in ADVICE}
    for entry in record['history']:
        folder = Path(entry['run_dir'])
        report = json.loads(protocol.read_utf8(folder / 'report.json'))
        reasons = {doc['id']: doc['checks'][dimension]['reason'] for doc in report['documents']}
        for pair in entry['observed'][dimension]['pairs']:
            if pair['outcome'] in errors:
                errors[pair['outcome']].append(dict(
                    run_dir=entry['run_dir'], labels=entry['labels'], id=pair['id'],
                    judge_reason=reasons[pair['id']], source=pair['source']))
    counts = {name: len(rows) for name, rows in errors.items()}
    if counts[target] < 2:
        raise ValueError(f'Need two distinct {target} for {dimension}. Observed {counts}')
    return dict(registry=str(directory.resolve()), profile=record['profile'],
                profile_id=record['profile_id'], scope=record['scope'], evaluator=record['evaluator'],
                dimension=dimension, target=target, errors=errors, counts=counts,
                history_sha256=record['evidence_sha256'],
                exclude=[entry['labels'] for entry in record['history']])


def candidates(info):
    return [dict(name='original', evaluator=info['evaluator'], profile=True),
            dict(name='proposed', evaluator=info['evaluator'], prompt='proposed.md')]


def draft(args):
    info = diagnose(args.registry, args.dimension, args.target)
    prompt = Path(info['profile']) / 'judge_prompts' / f'{args.dimension}.md'
    body = profile.validator.get_body(prompt)
    proposal = f"## Check for {args.dimension}\n\n{ADVICE[args.target]}\n\n{body}"
    folder = args.run_dir
    folder.mkdir(mode=0o700, parents=True)
    save_once(folder / '.gitignore', '*\n')
    save_once(folder / 'diagnosis.json', serialized(info))
    save_once(folder / 'candidates.json', serialized(candidates(info)))
    save_once(folder / 'proposed.md', proposal)
    print(f"{args.dimension} {info['counts']}. Inspect diagnosis.json and edit {folder / 'proposed.md'}.")


def restore(folder):
    stored = json.loads(protocol.read_utf8(folder / 'diagnosis.json'), object_pairs_hook=protocol.unique_fields)
    if not isinstance(stored, dict):
        raise ValueError('Invalid diagnosis')
    info = diagnose(Path(stored['registry']), stored['dimension'], stored['target'])
    if stored != info or protocol.read_utf8(folder / 'candidates.json') != serialized(candidates(info)):
        raise ValueError('Diagnosis, registry or candidates changed. Start a fresh revision.')
    return info


def changes(scores, target):
    original, proposed = scores['original'], scores['proposed']
    repairs, regressions = [], []
    mistake = 'PASS' if target == 'false_passes' else 'FAIL'
    for old, new in zip(original['pairs'], proposed['pairs'], strict=True):
        if old['id'] != new['id'] or old['human'] != new['human']:
            raise ValueError('Unpaired benchmark')
        if old['judge'] == old['human'] and new['judge'] != old['human']:
            regressions.append(old['id'])
        if old['judge'] == mistake != old['human'] and new['judge'] == old['human']:
            repairs.append(old['id'])
    return dict(targeted_fixes=repairs, regressions=regressions,
                abstentions=original['abstentions'] + proposed['abstentions'],
                cases=len(original['pairs']))


def review(folder, info):
    evidence = benchmark.verified(folder / 'benchmark')
    if protocol.read_utf8(folder / 'enrollment.json') != enrollment(folder, info):
        raise ValueError('Benchmark or revision target changed after enrollment')
    if (any(evidence[k] != info[k] for k in ('profile', 'profile_id', 'dimension', 'exclude'))
            or evidence['candidates'] != str(folder / 'candidates.json')
            or evidence['selected'] != 'proposed' or evidence['reference'] != 'original'
            or not evidence['final']):
        raise ValueError('Complete the revision benchmark with proposed selected and original as reference')
    dev = changes(evidence['comparison'], info['target'])
    test = changes(evidence['final'], info['target'])
    eligible = bool(test['targeted_fixes']) and not any(
        split['regressions'] or split['abstentions'] for split in (dev, test))
    return dict(profile_id=info['profile_id'], dimension=info['dimension'], scope=info['scope'],
                evaluator=info['evaluator'], target=info['target'], dev=dev, test=test,
                prompt_sha256=evidence['final']['proposed']['prompt_sha256'],
                evidence_sha256=protocol.digest(serialized(evidence)),
                recommendation='REVIEW_FOR_ADOPTION' if eligible else 'KEEP_BASELINE')


def enrollment(folder, info):
    return serialized(dict(diagnosis_sha256=protocol.digest(serialized(info)),
                           run_sha256=protocol.file_digest(folder / 'benchmark' / 'run.json')))


def handle(args):
    if args.step == 'draft':
        return draft(args)
    folder = args.run_dir.resolve()
    info = restore(folder)
    if args.step == 'prepare':
        benchmark.prepare(Namespace(
            profile=Path(info['profile']), dimension=info['dimension'], dev=args.dev, test=args.test,
            candidates=folder / 'candidates.json', exclude=list(map(Path, info['exclude'])),
            run_dir=folder / 'benchmark'))
        save_once(folder / 'enrollment.json', enrollment(folder, info))
        return
    result = review(folder, info)
    blocked = result['recommendation'] == 'KEEP_BASELINE'
    report = folder / 'review.json'
    if args.step == 'review':
        save_once(report, serialized(result))
        print(serialized(result))
        return int(blocked)
    if protocol.read_utf8(report) != serialized(result):
        raise ValueError('Review changed. Verify the benchmark before deciding.')
    if args.decision == 'accept' and blocked:
        raise ValueError('Cannot accept a blocked proposal')
    save_once(folder / 'decision.json', serialized(dict(result, decision=args.decision)))
    print('Decision recorded. The current profile is unchanged.')
