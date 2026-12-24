"""Import an existing Cue Solo monitor export without invoking Cue or any model."""

import json
from pathlib import Path

from phase1.judge_protocol import digest, unique_fields
from phase2 import executions


def _indexed(items, key):
    result = {}
    for item in items:
        name = key(item)
        if name in result:
            raise ValueError(f'Duplicate Cue entry {name}')
        result[name] = item
    if not result:
        raise ValueError('Empty Cue run')
    return result


def encode_prompt(bundle):
    """Stable serialization also used to hash candidate prompts in a trial."""
    return json.dumps(bundle, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + '\n'


def _snapshots(run):
    return {
        variant: encode_prompt(dict(monitorModel=run['monitorModel'], lunaEffort=run['lunaEffort'],
                                    normal=normal, held=held))
        for variant, normal, held in run['prompts']
    }


def convert(run, results, split):
    """Match the generation gate, hold transition and direct request handling in monitor-lab.mjs."""
    samples = _indexed(run['samples'], lambda s: (s['lang'], s['id']))
    prompts = _indexed(run['prompts'], lambda p: p[0])
    rounds = run['rounds']
    if type(rounds) is not int or rounds < 1 or len(prompts) < 2:
        raise ValueError('Invalid Cue variant or round count')
    signatures = {v: digest(snapshot) for v, snapshot in _snapshots(run).items()}
    seen = set()
    rows = []
    for record in results:
        key = (record['lang'], record['id'])
        sample = samples[key]
        variant, number = record['variant'], record['round']
        pair = key, variant, number
        if type(number) is not int or not 1 <= number <= rounds or pair in seen:
            raise ValueError(f'Duplicate or invalid Cue round {pair}')
        seen.add(pair)
        expected, context = sample['expected'], sample['context']
        held = context['control'].get('holding', False)
        decision = record['decision']
        allowed = prompts[variant][2 if held else 1]['schema']['properties']['decision']['enum']
        if decision not in allowed or expected not in ('ask', 'hold', 'quiet'):
            raise ValueError(f'Invalid Cue decision or expectation for {pair}')
        action = decision.split('_')[0]
        holding = action == 'hold' or (held and action != 'respond')
        generated = not holding and action in ('respond', 'invite')
        ask = expected == 'ask'
        outcome = ('TP' if generated else 'FN') if ask else ('FP' if generated else 'TN')
        derived = dict(held=held, expected=expected, generated=generated, holding=holding,
                       outcome=outcome, stateError=holding != (expected == 'hold'),
                       directMiss=ask and action != 'respond')
        if any(record[k] != v for k, v in derived.items()):
            raise ValueError(f'Inconsistent Cue results for {pair}')
        target = dict(kind='action' if ask else 'silence', holding=expected == 'hold')
        if ask:
            target['action'] = 'respond'
        output = dict(kind='action' if generated else 'silence', decision=decision, holding=holding)
        if generated:
            output['action'] = action
        row = dict(case_id='/'.join(key), variant=variant, round=number, split=split,
                   input=context, expected=target, output=output, latency_ms=record['ms'],
                   prompt_sha256=signatures[variant])
        if record['tokens'] is not None:
            row['tokens'] = record['tokens']
        rows.append(row)
    if len(rows) != rounds * len(prompts) * len(samples):
        raise ValueError('Incomplete Cue run. Supply all variants, cases and rounds.')
    return executions.validate(rows)


def run(args):
    def decode(text):
        return json.loads(text, object_pairs_hook=unique_fields)
    try:
        metadata = decode((args.input / 'run.json').read_text(encoding='utf-8'))
        with (args.input / 'results.jsonl').open(encoding='utf-8') as stream:
            rows = convert(metadata, (decode(line) for line in stream if line.strip()), args.split)
    except (IndexError, KeyError, AttributeError, TypeError) as error:
        raise ValueError(f'Invalid Cue run or results field {error}') from error
    encoded = ''.join(json.dumps(row, allow_nan=False) + '\n' for row in rows)
    if args.prompts_dir:
        if args.out.exists():
            raise FileExistsError(f'Output already exists: {args.out}')
        directory = args.prompts_dir
        directory.mkdir(mode=0o700, parents=True)
        (directory / '.gitignore').write_text('*\n')
        index = {}
        for i, (v, snapshot) in enumerate(_snapshots(metadata).items(), 1):
            index[v] = f'prompt-{i}.json'
            (directory / index[v]).write_bytes(snapshot.encode('utf-8'))
        (directory / 'index.json').write_text(json.dumps(index, indent=2) + '\n')
    with args.out.open('x', encoding='utf-8') as stream:
        stream.write(encoded)
    print(f'Imported {len(rows)} monitor decisions. Keep {args.out} private.')


def add_commands(sub):
    parser = sub.add_parser('cue-import', help='convert a complete Cue monitor export to execution JSONL')
    parser.add_argument('--input', type=Path, required=True, help='directory containing run.json and results.jsonl')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--prompts-dir', type=Path, help='new directory for exact prompt snapshots')
    parser.add_argument('--split', choices=['dev', 'test'], default='dev')
    parser.set_defaults(handler=run)
