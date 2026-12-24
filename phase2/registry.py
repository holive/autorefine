"""Local, scope-specific validation of a frozen evaluator against fresh blind labels."""

from argparse import Namespace
import fcntl
import json
from pathlib import Path
import secrets

from phase1 import profile
from phase1.judge_protocol import digest, document_key, read_utf8, unique_fields
from phase2 import benchmark, executions, review
from phase2.refine import save_once, verify


EXPERIMENTAL = 'Experimental'
VALIDATED = 'Validated for scope'
RECHECK = 'Needs revalidation'
CONFIG = '.autorefine-registry.json'


def _read(path):
    value = json.loads(read_utf8(path), object_pairs_hook=unique_fields)
    if not isinstance(value, dict):
        raise ValueError(f'Expected a JSON object in {path}')
    return value


def _hash(value):
    return digest(executions.canonical(value))


def stimulus(doc):
    """Ignore output, variant, ID and round. Repeated prose also counts only once."""
    try:
        row = json.loads(doc['text'], object_pairs_hook=unique_fields)
    except ValueError:
        row = None
    if isinstance(row, dict) and {'input', 'output'} <= row.keys():
        return executions.stimulus_sha256(row)
    return document_key(doc['text'])


def verify_audit(run_dir, labels, evaluator):
    batch = review.restore(Namespace(run_dir=run_dir, evaluator=evaluator))
    report = executions.verified_report(batch, run_dir)
    audit = review.audit_data(batch, report, labels)
    verify(run_dir / 'audit.json', digest(review.serialized(audit)))
    verify(run_dir / 'audit.md', digest('\n'.join(review.audit_lines(audit)) + '\n'))
    return batch, report, audit


def _issues(audit, policy):
    if audit['summary']['available'] != audit['summary']['labeled']:
        yield 'Incomplete blind labels'
    for name, group in audit['observed'].items():
        if any(p['source'] != 'real' for p in group['pairs']):
            yield f'{name} includes synthetic examples'
        if group['abstentions']:
            yield f'{name} has abstentions'
        m = group['metrics']
        for label, rate, count in (('PASS', 'tpr', m['tp'] + m['fn']),
                                   ('FAIL', 'tnr', m['tn'] + m['fp'])):
            if count < policy['min_per_class']:
                yield f'{name} has insufficient human {label} support ({count})'
            elif m[rate] < policy['min_agreement'] or m[rate + '_ci'][0] < policy['min_lower_bound']:
                yield f'{name} falls below the {label} agreement or confidence threshold'


def _event(state, action, run_dir, labels):
    batch, _, audit = verify_audit(run_dir, labels, state['evaluator'])
    if audit['profile_id'] != state['profile_id']:
        raise ValueError('Audit belongs to another frozen profile')
    stimuli = [stimulus(d) for d in batch.documents]
    if len(set(stimuli)) != len(stimuli) or state['_seen'].intersection(stimuli) or audit['summary']['calibration_overlap']:
        raise ValueError('Repeated stimulus or overlap with calibration or earlier evidence')
    if state['agent']:
        # Require the same blind export format as scoring. Prose cannot certify an agent.
        for doc in batch.documents:
            row = json.loads(doc['text'], object_pairs_hook=unique_fields)
            if (not isinstance(row, dict) or set(row) != {'input', 'context', 'output'}
                    or doc['facts'] or executions.canonical(row) != doc['text']
                    or doc['id'] != digest(doc['text']) or row['input'] is None):
                raise ValueError('Use blind agent exports for this evaluator')
            executions._output(row['output'])
    reasons = list(_issues(audit, state['policy']))
    status = state['status']
    if action not in ('audit', 'validate'):
        raise ValueError('Unknown validation action')
    if reasons and status == VALIDATED:
        status = RECHECK
    elif not reasons and action == 'validate':
        status = VALIDATED
    return dict(action=action, run_dir=str(run_dir), labels=str(labels), audit_sha256=_hash(audit),
                previous=state['evidence_sha256'], stimuli=stimuli, observed=audit['observed'],
                summary=audit['summary'], issues=reasons, status=status)


def _apply(state, event):
    state['history'].append(event)
    state['status'] = event['status']
    state['evidence_sha256'] = _hash(event)
    state['_seen'].update(event['stimuli'])


def read_registry(directory):
    """Rebuild every decision from the private profile, reports, audit files and labels."""
    directory = Path(directory).resolve()
    spec = _read(directory / 'registry.json')
    identity = _hash(spec)
    standard = profile.load_profile(Path(spec['profile']), spec['evaluator'])
    if standard.id != spec['profile_id'] or standard.dimensions != spec['criteria']:
        raise ValueError('Registry requires the original frozen profile')
    training = profile.labels(Path(spec['profile']) / 'labels.jsonl', Path(spec['profile']))
    state = dict(spec, directory=str(directory), identity=identity, evidence_sha256=identity,
                 status=EXPERIMENTAL, history=[], _seen={stimulus(d) for d in training})
    for line in read_utf8(directory / 'history.jsonl').splitlines():
        saved = json.loads(line, object_pairs_hook=unique_fields)
        event = _event(state, saved['action'], Path(saved['run_dir']), Path(saved['labels']))
        if _hash(event) != _hash(saved):
            raise ValueError('Changed registry history')
        verify(Path(event['run_dir']) / 'registry.sha256', digest(_hash(event) + '\n'))
        _apply(state, event)
    verify(directory / 'head', digest(state['evidence_sha256'] + '\n'))
    return state


def _initialize(args):
    standard = profile.load_profile(args.profile, args.evaluator)
    scope = dict(project=args.project, task=args.task, language=args.language)
    policy = dict(min_per_class=args.min_per_class, min_agreement=args.min_agreement,
                  min_lower_bound=args.min_lower_bound)
    if any(not v or v != v.strip() or not v.isprintable() for v in scope.values()):
        raise ValueError('Use a nonempty project, task and language')
    if args.min_per_class < 1 or not 0 < args.min_lower_bound <= args.min_agreement <= 1:
        raise ValueError('Use positive support and 0 < lower bound <= agreement <= 1')
    training = profile.labels(args.profile / 'labels.jsonl', args.profile)
    agent = any(stimulus(d) != document_key(d['text']) for d in training)
    spec = dict(version=1, nonce=secrets.token_hex(16), scope=scope, policy=policy, agent=agent,
                profile=str(args.profile.resolve()), profile_id=standard.id,
                evaluator=standard.evaluator, criteria=standard.dimensions)
    folder = args.registry
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    save_once(folder / '.gitignore', '*\n')
    save_once(folder / 'registry.json', review.serialized(spec))
    save_once(folder / 'head', _hash(spec) + '\n')
    save_once(folder / 'history.jsonl', '')


def _pin(state):
    return {k: state[k] for k in ('directory', 'identity', 'profile_id', 'scope', 'criteria')}


def _reserved(standard):
    reserved = benchmark.reserved(standard)
    path = standard / '.registry-inputs.jsonl'
    if path.exists():
        for line in read_utf8(path).splitlines():
            reserved.update(json.loads(line))
    return reserved


def _record(state, event, ledger):
    # Share input reservations with other scopes and benchmarks on the same profile.
    standard = Path(state['profile'])
    with (standard / '.profile.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = standard / '.registry-inputs.jsonl'
        if _reserved(standard).intersection(event['stimuli']):
            raise ValueError('Evidence already reserved for benchmarking or another registry')
        save_once(Path(event['run_dir']) / 'registry.sha256', _hash(event) + '\n')
        with path.open('a', encoding='utf-8') as inputs:
            inputs.write(executions.canonical(event['stimuli']) + '\n')
        ledger.seek(0, 2)
        ledger.write(executions.canonical(event) + '\n')
        ledger.flush()
        _apply(state, event)
        profile.validator.write_atomic(Path(state['directory']) / 'head', _hash(event) + '\n')


def _command(args):
    directory = args.registry.resolve()
    if args.action == 'init':
        _initialize(args)
    if args.action in ('validate', 'audit'):
        with (directory / 'history.jsonl').open('r+', encoding='utf-8') as ledger:
            fcntl.flock(ledger, fcntl.LOCK_EX)
            state = read_registry(directory)
            event = _event(state, args.action, args.run_dir.resolve(), args.labels.resolve())
            _record(state, event, ledger)
    else:
        state = read_registry(directory)
    if args.action == 'require':
        save_once(Path(CONFIG), review.serialized(_pin(state)))
    if getattr(args, 'json', False):
        print(review.serialized({k: v for k, v in state.items() if k != '_seen'}))
    else:
        print(state['status'], '·', ' / '.join(state['scope'].values()), '·', state['evaluator'])
        print('Profile', state['profile_id'], '·', ', '.join(state['criteria']))
        p = state['policy']
        print(f"Require {p['min_per_class']} per class, {p['min_agreement']:.1%} agreement, "
              f"{p['min_lower_bound']:.1%} lower 95% Wilson bound")
        for number, event in enumerate(state['history'], 1):
            print(number, event['action'], '·', event['status'])
            for name, group in event['observed'].items():
                m = group['metrics']
                print(f"  {name} · PASS {review.rate(m, 'tpr')} · FAIL {review.rate(m, 'tnr')} · "
                      f"{group['abstentions']} abstentions")
            for issue in event['issues']:
                print(' ', issue)
    return int(args.action in ('validate', 'audit') and state['status'] != VALIDATED)


def add_commands(sub):
    commands = sub.add_parser('registry', help='validate a frozen evaluator for one project scope')
    actions = commands.add_subparsers(dest='action', required=True)
    for name, help_text in (
        ('init', 'register a frozen profile as experimental'),
        ('validate', 'validate or revalidate with fresh blind evidence'),
        ('audit', 'record a fresh audit that can revoke validation'),
        ('status', 'recheck evidence and show history'),
        ('require', 'require this registry in the current project'),
    ):
        parser = actions.add_parser(name, help=help_text)
        parser.add_argument('--registry', type=Path, required=True)
        parser.set_defaults(handler=_command)
        if name == 'init':
            parser.add_argument('--profile', type=Path, required=True)
            for key in ('evaluator', 'project', 'task', 'language'):
                parser.add_argument('--' + key, required=True)
            parser.add_argument('--min-per-class', type=int, default=10)
            parser.add_argument('--min-agreement', type=float, default=.8)
            parser.add_argument('--min-lower-bound', type=float, default=.6)
        elif name in ('validate', 'audit'):
            parser.add_argument('--run-dir', type=Path, required=True)
            parser.add_argument('--labels', type=Path, required=True)
        elif name == 'status':
            parser.add_argument('--json', action='store_true')


def option(parser):
    parser.add_argument('--registry', type=Path, help='require this scoped evaluator for acceptance')


def assess(data, directory=None, *, prior=None):
    """Resolve policy independently of the scores, then check every supplied receipt."""
    config = next((p / CONFIG for p in (Path.cwd(), *Path.cwd().parents)
                   if (p / CONFIG).exists() or (p / CONFIG).is_symlink()), None)
    required = _read(config) if config else None
    receipts = [v for v in (data.get('registry'), prior) if v is not None]
    if directory is None and required is None and not receipts:
        return None
    if directory is None:
        directory = (required if required is not None else receipts[0]['pin'])['directory']
    state = read_registry(directory)
    pin = _pin(state)
    if (required is not None and required != pin) or any(r['pin'] != pin for r in receipts):
        raise ValueError('Registry differs from the pinned project, scope or evaluator')
    blockers = []
    if state['status'] != VALIDATED:
        blockers.append(state['status'])
    if 'sha256' in data and 'registry' not in data:
        blockers.append('Re-evaluate under the required registry')
    if data['profile_id'] != state['profile_id'] or not data.get('review_dir'):
        blockers.append('Missing or mismatched evaluator review')
    reserved = state['_seen'] | _reserved(Path(state['profile']))
    if any(executions.stimulus_sha256(r) in reserved for r in data['rows']):
        blockers.append('Scored input overlaps evaluator evidence')
    if any(r['evidence_sha256'] != state['evidence_sha256'] for r in receipts):
        blockers.append('Registry evidence changed since scoring. Re-evaluate with current evidence.')
    return dict(pin=pin, evidence_sha256=state['evidence_sha256'], status=state['status'],
                blockers=blockers)
