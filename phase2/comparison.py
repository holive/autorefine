"""Paired comparisons of complete, scored runs."""

import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean

from phase2 import executions, registry
from phase2.review import cell


def _pairs(rows, baseline):
    variants = defaultdict(dict)
    cases, prompts = {}, {}
    rounds = set()
    for row in rows:
        variant, case, number = row['variant'], row['case_id'], row['round']
        key = case, number
        if key in variants[variant]:
            raise ValueError(f'Duplicate execution for {variant} at {key}')
        if prompts.setdefault(variant, row.get('prompt_sha256')) != row.get('prompt_sha256'):
            raise ValueError(f'Mixed prompts in {variant}')
        signature = row['case_sha256'], set(row['checks'])
        if cases.setdefault(case, signature) != signature:
            raise ValueError(f'Case inputs or criteria differ for {case}')
        variants[variant][key] = row
        rounds.add(number)
    if baseline not in variants or len(variants) < 2:
        raise ValueError('Include the named baseline and at least one candidate')
    if len({row['split'] for row in rows}) != 1:
        raise ValueError('Compare one split at a time')
    if min(rounds) != 1 or len(rounds) != max(rounds):
        raise ValueError('Rounds must start at 1 without gaps')
    for variant, samples in variants.items():
        if len(samples) != len(cases) * len(rounds):
            raise ValueError(f'Incomplete paired observations for {variant}')
    return variants


def _counts(statuses):
    counts = Counter(statuses)
    total = sum(counts.values())
    return dict(total=total, passed=counts['PASS'], failed=counts['FAIL'],
                needs_human=counts['NEEDS_HUMAN'], pass_rate=counts['PASS']/total)


def _summary(rows):
    by_case, checks = defaultdict(set), defaultdict(list)
    outputs = defaultdict(set)
    for row in rows:
        case = row['case_id']
        by_case[case].add(tuple(sorted(row['checks'].items())))
        outputs[case].add(json.dumps(row['output'], sort_keys=True))
        for name, value in row['checks'].items():
            checks[name].append(value)
    result = _counts(row['status'] for row in rows)
    result['errors'] = sum(row['output']['kind'] == 'error' for row in rows)
    result['criteria'] = {name: _counts(entries) for name, entries in sorted(checks.items())}
    result['repeated_cases'] = len(by_case) if len(rows) > len(by_case) else 0
    result['unstable_cases'] = sorted(k for k, values in by_case.items() if len(values) > 1)
    result['different_outputs'] = sorted(k for k, values in outputs.items() if len(values) > 1)
    result['prompt_sha256'] = next(iter(rows)).get('prompt_sha256')
    for field in ('latency_ms', 'tokens', 'cost_usd'):
        values = sorted(row[field] for row in rows if row.get(field) is not None)
        result[field] = dict(reported=len(values), mean=mean(values) if values else None,
                             total=sum(values) if values else None)
        if field == 'latency_ms':
            result[field]['p95'] = values[math.ceil(len(values) * .95)-1] if values else None
    return result


def _changes(control, candidate):
    changes = dict(gains=[], regressions=[], criterion_gains=[], criterion_regressions=[])
    for case, number in sorted(control):
        before, after = control[case, number], candidate[case, number]
        item = dict(case_id=case, round=number)

        def record(a, b, prefix='', **metadata):
            if (a, b) in (('PASS', 'FAIL'), ('FAIL', 'PASS')):
                kind = 'gains' if b == 'PASS' else 'regressions'
                changes[prefix + kind].append(dict(item, **metadata))
        record(before['status'], after['status'])
        for criterion, prior in sorted(before['checks'].items()):
            record(prior, after['checks'][criterion], 'criterion_', criterion=criterion)
    return changes


def compare(data, baseline, *, max_regressions=0, min_pass_rate=0.0, max_latency_ms=None,
            max_tokens=None, max_cost_usd=None, registry_dir=None, prior=None):
    """Compare verified executions. A regression budget counts distinct case-round pairs."""
    limits = dict(latency_ms=max_latency_ms, tokens=max_tokens, cost_usd=max_cost_usd)
    if (type(max_regressions) is not int or max_regressions < 0 or not 0 <= min_pass_rate <= 1 or
            any(v is not None and (not math.isfinite(v) or v < 0) for v in limits.values())):
        raise ValueError('Use a nonnegative integer regression budget, nonnegative means and a pass rate between 0 and 1')
    receipt = registry.assess(data, registry_dir, prior=prior)
    groups = _pairs(data['rows'], baseline)
    summaries = {name: _summary(group.values()) for name, group in sorted(groups.items())}
    comparisons = {}
    for name, summary in summaries.items():
        if name == baseline:
            continue
        change = _changes(groups[baseline], groups[name])
        violations = list(receipt['blockers']) if receipt else []
        failures = {(item['case_id'], item['round']) for item in change['criterion_regressions']}
        if len(failures) > max_regressions:
            violations.append(f'{len(failures)} case-rounds lost a criterion pass (limit {max_regressions})')
        if summary['needs_human'] or summaries[baseline]['needs_human']:
            violations.append('Unresolved evidence in candidate or baseline')
        if summary['errors'] or summaries[baseline]['errors']:
            violations.append('Execution errors in candidate or baseline')
        if summary['pass_rate'] < min_pass_rate:
            violations.append(f'Pass rate below {min_pass_rate:.1%}')
        for field, limit in limits.items():
            if limit is None:
                continue
            stats = summary[field]
            if stats['reported'] != summary['total']:
                violations.append(f'Missing {field} measurements')
            elif stats['mean'] > limit:
                violations.append(f'Mean {field} exceeds {limit}')
        comparisons[name] = dict(**change, violations=violations)
    result = dict(version=1, baseline=baseline, split=data['rows'][0]['split'],
                profile_id=data['profile_id'], evaluation_sha256=data['sha256'], variants=summaries, comparisons=comparisons,
                limits=dict(max_regressions=max_regressions, min_pass_rate=min_pass_rate,
                            maximum_means=limits),
                ok=not any(x['violations'] for x in comparisons.values()))

    if receipt:
        result['registry'] = receipt
    return result


def markdown(result):
    lines = ['# Agent comparison', '', f"Baseline **{cell(result['baseline'])}** · {result['split']} split",
             '', 'Each observation is one case in one round. Metrics show means and coverage. '
             'Unstable cases changed at least one verdict across rounds.', '',
             '| Variant | Passed | Needs review | Unstable | Mean ms | p95 ms | Tokens | USD |',
             '|---|---|---|---|---|---|---|---|']
    criteria = ['', '| Variant | Criterion | Passed | Failed | Needs review |', '|---|---|---|---|---|']
    for name, stats in result['variants'].items():
        def measure(field, metric='mean'):
            values = stats[field]
            if values[metric] is None:
                return '—'
            return f"{values[metric]:.6g} ({values['reported']}/{stats['total']})"
        unstable = (f"{len(stats['unstable_cases'])}/{stats['repeated_cases']}"
                    if stats['repeated_cases'] else '—')
        lines.append(f"| {cell(name)} | {stats['passed']}/{stats['total']} | {stats['needs_human']} | "
                     f"{unstable} | {measure('latency_ms')} | {measure('latency_ms','p95')} | "
                     f"{measure('tokens')} | {measure('cost_usd')} |")
        for criterion, c in stats['criteria'].items():
            criteria.append(f"| {cell(name)} | {cell(criterion)} | {c['passed']}/{c['total']} | "
                            f"{c['failed']} | {c['needs_human']} |")
    lines.extend(criteria)
    if 'registry' in result:
        receipt = result['registry']
        lines.extend(['', 'Evaluator · ' + receipt['status'] + ' · ' +
                      ' / '.join(cell(v) for v in receipt['pin']['scope'].values())])
    for name, changes in result['comparisons'].items():
        lines.extend(['', f'## {cell(name)}', '',
                      f"{len(changes['gains'])} overall gains · {len(changes['regressions'])} overall regressions", ''])
        lines.extend(['- ' + reason for reason in changes['violations']] or ['All configured thresholds passed.'])
        for key, label in [('criterion_regressions', 'Regression'), ('criterion_gains', 'Gain')]:
            for row in changes[key]:
                lines.append(f"- {label} · {cell(row['case_id'])} · round {row['round']} · {cell(row['criterion'])}")
    return '\n'.join(lines) + '\n'


def run(args):
    result = compare(executions.load_evaluation(args.input), args.baseline,
                     max_regressions=args.max_regressions, min_pass_rate=args.min_pass_rate,
                     max_latency_ms=args.max_latency_ms, max_tokens=args.max_tokens,
                     max_cost_usd=args.max_cost_usd, registry_dir=getattr(args, 'registry', None))
    folder = args.run_dir
    folder.mkdir(mode=0o700, parents=True)
    (folder / '.gitignore').write_text('*\n')
    (folder / 'comparison.json').write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    (folder / 'comparison.md').write_text(markdown(result), encoding='utf-8')
    print(f"Thresholds {'passed' if result['ok'] else 'failed'}. See {folder / 'comparison.md'}.")
    return int(not result['ok'])


def add_commands(sub):
    parser = sub.add_parser('compare', help='compare variants on the same cases and rounds')
    parser.add_argument('--input', type=Path, required=True, help='scored evaluation JSON')
    parser.add_argument('--baseline', required=True)
    parser.add_argument('--run-dir', type=Path, required=True)
    parser.add_argument('--max-regressions', type=int, default=0, help='pairs losing any criterion pass')
    parser.add_argument('--min-pass-rate', type=float, default=0.0)
    for metric in ('latency-ms', 'tokens', 'cost-usd'):
        parser.add_argument('--max-' + metric, type=float, help='maximum candidate mean, requires full coverage')
    registry.option(parser)
    parser.set_defaults(handler=run)
