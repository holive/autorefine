#!/usr/bin/env python3
"""Behavioral probes for holive/autorefine, first run against f13dc90.

Run from any directory with Python >=3.11 and rich installed
    python3 autorefine_audit.py /path/to/autorefine

Uses only temporary fixture projects. No network, model calls or user labels.
Every verdict is scripted, including deliberate bad responses. FAIL identifies
an unmet expectation. The review timing is a proposed diagnostic milestone.
This suite measures software behavior only.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

cli = argparse.ArgumentParser(description=__doc__)
cli.add_argument('repo', type=Path, nargs='?', default=Path(__file__).resolve().parents[1])
root = cli.parse_args().repo.resolve()
validator = root / 'phase1' / '4_validate_judge.py'
loop = root / 'phase2' / 'run.py'
if not validator.is_file() or not loop.is_file():
    cli.error('Supply a checkout containing phase1/4_validate_judge.py and phase2/run.py')
checks = []


def check(label, condition, detail):
    checks.append((label, bool(condition), str(detail)))
    print(f'{"PASS" if condition else "FAIL"}  {label}  [{detail}]', flush=True)


def invoke(script, *args, must_succeed=True, answers=""):
    proc = subprocess.run([sys.executable, '-B', str(script), *args], cwd=project,
                          env=dict(os.environ, NO_COLOR='1', COLUMNS='180'),
                          capture_output=True, text=True, input=answers, timeout=20)
    if must_succeed and proc.returncode:
        raise RuntimeError(f'{args}\n{proc.stdout}\n{proc.stderr}')
    return proc


def validate(mode, split='test', extra=(), **opts):
    return invoke(validator, '--mode', mode, '--dimension', 'clarity', '--split', split, *extra, **opts)


def write_rows(path, rows):
    path.write_text(''.join(json.dumps(record) + '\n' for record in rows))


def read_rows(path):
    return [json.loads(s) for s in path.read_text().splitlines() if s]


def setup(folder):
    global project, examples, judges, runs, doc
    project = folder
    examples, judges, runs = [project / f for f in ('examples', 'judge_prompts', 'runs')]
    examples.mkdir(parents=True)
    judges.mkdir()
    doc = project / 'artifact.md'
    doc.write_text('# Notes\n\nRequest a copy.\n\n## Frozen\n\nKeep this wording.')
    (project / 'improve.md').write_text(
        '## What "good" looks like\nExplain where to request a copy.\n'
        '## Hard constraints\n- "## Frozen"\n'
        '## End-to-end question\nCan a new user get a copy?\n')
    (project / 'context.md').write_text('Request a copy at desk 4.')
    (examples / 'dimensions.md').write_text(
        '## LLM Judge Dimensions\n\n### clarity\n- Definition: Can the reader find the desk?\n')
    # A deliberately simple prompt. Rates below are fixture metadata only.
    (judges / 'clarity.md').write_text(
        '---\ndimension: clarity\ntest_tpr: 1.0\ntest_tnr: 1.0\nvalidated: 2026-01-01\n---\n'
        'Does the guide say which desk to visit?')


def cmd(action, **opts):
    return invoke(loop, action, '--artifact', 'artifact.md',
                  *(['--improve', 'improve.md'] if action in ('init', 'score-before', 'adversarial') else []),
                  *(['--context', 'context.md'] if action == 'score-before' else []), **opts)


def state():
    return json.loads((runs / 'current_iteration.json').read_text())


def iteration():
    return runs / ('iter_%03d' % state()['iteration'])


def candidate(text, before='FAIL: missing desk'):
    cmd('score-before')
    write_rows(iteration() / 'judge_response.jsonl', [dict(dimension='clarity', verdict=before)])
    invoke(loop, 'score-after', '--improve', 'improve.md')
    (iteration() / 'mutation_response.md').write_text(
        f'---ARTIFACT START---\n{text}\n---ARTIFACT END---\n---RATIONALE---\nTrial edit.')
    return cmd('apply-mutation', must_succeed=False)


def verdict(after='PASS: desk stated'):
    rows = [] if after is None else [dict(dimension='clarity', verdict=after)]
    write_rows(iteration() / 'judge_response_after.jsonl', rows)
    return cmd('verdict', must_succeed=False)


def adopted():
    log = runs / 'log.jsonl'
    return log.exists() and any(r.get('decision') == 'ADOPTED' for r in read_rows(log))


def result_go(proc):
    return 'NO-GO' not in proc.stdout and bool(re.search(r'\bGO:', proc.stdout))


def calibration(base):
    setup(base / 'calibration')
    # Artificial stand-ins for balanced blind references, used only to exercise
    # the software. The scorer certification checks do not measure judge accuracy.
    dataset = [dict(text=f'Sample {i} {cat}', dimension='clarity', source='real',
                    human_label=cat, label_provenance='human_blind')
               for i in range(10) for cat in ('PASS', 'FAIL')]
    write_rows(examples / 'real_excerpts.jsonl', dataset)
    validate('split', 'dev', extra=('--context', 'context.md'))
    test_batch = judges / 'clarity_test_batch.jsonl'
    assert not test_batch.exists()
    assert validate('prepare', must_succeed=False).returncode != 0

    def fixture_rows(bucket):
        rows = read_rows(judges / f'clarity_{bucket}_batch.jsonl')
        return [dict(id=row['id'], verdict=row['text'].split()[-1] + ': fixture') for row in rows]

    dev = fixture_rows('dev')
    dev_results = judges / 'clarity_dev_results.jsonl'
    write_rows(dev_results, [
        dict(id=r['id'], verdict=('FAIL' if r['verdict'].startswith('PASS') else 'PASS') + ': fixture')
        for r in dev
    ])
    res = validate('adjudicate', 'dev', must_succeed=False, answers='q\n')
    check('Dev adjudication reaches a human prompt without a NameError',
          res.returncode == 0 and 'independent decision' in res.stdout.lower(),
          res.stderr.strip().splitlines()[-1] if res.stderr else f'exit={res.returncode}')
    write_rows(dev_results, list(reversed(dev)))
    assert result_go(validate('score', 'dev'))
    validate('prepare')
    batch = read_rows(test_batch)
    actual = fixture_rows('test')
    assert all(set(row) == {'id', 'text', 'dimension', 'prompt'} for row in batch)
    assert len({row['id'] for row in batch}) == len(batch)
    assert all(row['id'] not in {r['id'] for r in dev} for row in batch)
    positives = [r for r in actual if r['verdict'].startswith('PASS')]
    assert len(positives) * 2 == len(actual)

    opened = base / 'opened'
    shutil.copytree(project, opened)

    def branch(name):
        setup(base / name)
        shutil.copytree(opened, project, dirs_exist_ok=True)
        return judges / 'clarity_test_results.jsonl'

    # Each probe starts after a passing dev score and after opening the same
    # test. Bad complete results consume the holdout, so use independent copies.
    results = branch('order-only')
    guesses = [dict(id=row['id'], verdict=('PASS' if i < len(batch)//2 else 'FAIL')
                    + ': guessed by position') for i, row in enumerate(batch)]
    write_rows(results, guesses)
    res = validate('score', must_succeed=False)
    check('Batch order alone does not certify a judge', res.returncode != 0 and 'below minimum' in res.stdout,
          f'{len(batch)} rows, position-only GO={result_go(res)}')

    results = branch('constant')
    write_rows(results, [dict(id=r['id'], verdict='PASS: constant') for r in actual])
    res = validate('score', must_succeed=False)
    check('An all-PASS judge on mixed labels receives NO-GO',
          res.returncode != 0 and 'below minimum' in res.stdout,
          f'exit={res.returncode}')

    results = branch('verified')
    write_rows(results, positives * 2)
    res = validate('score', must_succeed=False)
    check('Duplicate IDs and missing negative IDs block certification',
          res.returncode != 0 and 'duplicate verdict ID' in res.stderr,
          f'{len(positives)} unique IDs / {len(actual)}, GO={result_go(res)}')
    # The malformed result never reached test metrics. A complete first score
    # in reverse order should still pass, exercising the actual ID join.
    write_rows(results, list(reversed(actual)))
    res = validate('score')
    check('Correct, complete results in reverse order pass', result_go(res), f'GO={result_go(res)}')
    cmd('init')
    cmd('score-before')
    live = runs / 'iter_001' / 'judge_prompt_clarity.md'
    check('The runtime prompt contains the artifact once and no unresolved excerpt slot',
          live.is_file() and '{TEXT}' not in live.read_text()
          and live.read_text().count(doc.read_text()) == 1, 'checked exact artifact and {TEXT}')

    write_rows(results, [dict(id=r['id'], verdict='PASS: constant') for r in actual])
    res = validate('score', must_succeed=False)
    assert res.returncode != 0 and 'has been scored' in res.stderr
    # The copied judge still has the old PASS metrics in its prompt header.
    previous_judges = judges
    setup(base / 'failed-judge')
    shutil.copytree(previous_judges, judges, dirs_exist_ok=True)
    cmd('init')
    attempt = cmd('score-before', must_succeed=False)
    live = runs / 'iter_001' / 'judge_prompt_clarity.md'
    check('A failed judge cannot silently enter a normal run',
          attempt.returncode != 0 and not live.exists(),
          f'live prompt after NO-GO={live.exists()}')

    setup(base / 'weak')
    write_rows(examples / 'synthetic_labels.jsonl',
               [dict(text=r['text'], dimension='clarity', label=r['human_label'],
                     label_provenance='model_auto') for r in dataset])
    res = validate('split', must_succeed=False)
    check('Automatic labels alone cannot generate a held-out test',
          res.returncode != 0 and not (judges/'clarity_test_batch.jsonl').exists(),
          f'exit={res.returncode}')


def decisions(base):
    setup(base / 'checks')
    with (examples / 'dimensions.md').open('a') as f:
        f.write('\n## Cheap Checks\n\n### length\n- Rule: word count >= 500\n'
                '- Implementation: word count\n')
    cmd('init')
    p = cmd('score-before', must_succeed=False)
    measured = state().get('cheap_results', {}).get('length')
    check('A short file cannot pass the documented minimum word count',
          p.returncode != 0 or measured == 'FAIL', f'{len(doc.read_text().split())} words, result={measured}')

    setup(base / 'frozen')
    cmd('init')
    original = doc.read_text()
    useful = original.replace('a copy.', 'a copy at desk 4.')
    violation = useful.replace('Keep this wording.', 'Changed without permission.')
    if candidate(violation).returncode == 0:
        verdict()
    best = runs / 'best.md'
    check('Protected content cannot reach best.md even for one iteration',
          not adopted() and best.read_text() == original, f'adopted={adopted()}')
    if adopted():
        cmd('score-before', must_succeed=False)
        print(f'      After the next start, working copy restored={doc.read_text()==original}, '
              f'best.md still changed={best.read_text()==violation}')

    setup(base / 'unchanged')
    cmd('init')
    before = doc.read_bytes()
    if candidate(doc.read_text()).returncode == 0:
        assert before == doc.read_bytes()
        verdict('PASS: changed my mind about the same text')
    check('An identical document is never recorded as an improvement',
          not adopted(), f'byte-identical, adopted={adopted()}')

    setup(base / 'regression')
    (judges / 'clarity.md').write_text((judges / 'clarity.md').read_text().replace(
        'test_tpr:', 'weight: 2\ntest_tpr:'))
    (judges / 'detail.md').write_text((judges / 'clarity.md').read_text()
        .replace('dimension: clarity', 'dimension: detail').replace('weight: 2','weight: 1'))
    with (examples / 'dimensions.md').open('a') as f:
        f.write('\n### detail\n- Definition: Are the original details retained?\n')
    cmd('init')
    cmd('score-before')
    write_rows(iteration()/'judge_response.jsonl',
               [dict(dimension='clarity', verdict='FAIL: desk missing'),
                dict(dimension='detail', verdict='PASS: details retained')])
    invoke(loop, 'score-after', '--improve', 'improve.md')
    (iteration()/'mutation_response.md').write_text(
        f'---ARTIFACT START---\n{useful}\n---ARTIFACT END---\n---RATIONALE---\nTrial edit.')
    cmd('apply-mutation')
    inc = verdict()
    check('An incomplete after-response blocks promotion',
          inc.returncode != 0 and not adopted() and (runs/'best.md').read_text()==original,
          f'exit={inc.returncode}, adopted={adopted()}')
    write_rows(iteration()/'judge_response_after.jsonl',
               [dict(dimension='clarity', verdict='PASS: desk included'),
                dict(dimension='detail', verdict='FAIL: detail lost')])
    cmd('verdict')
    check('A higher weighted score cannot offset a detected regression',
          not adopted() and doc.read_text()==original, f'adopted={adopted()}')

    setup(base / 'cache')
    cmd('init')
    assert candidate(useful).returncode == 0
    assert verdict().returncode == 0
    check('An actual fix with complete positive verdicts is adopted',
          adopted() and best_text() == useful, f'adopted={adopted()}')
    assert candidate(useful.replace('Request', 'Please request'), 'PASS: desk stated').returncode == 0
    print(f'      Reused unchanged baseline immediately after adoption={state().get("used_cache")}')
    assert verdict().returncode == 0
    check('A tie restores the previous version',
          state()['last_decision'] == 'DISCARDED' and doc.read_text() == useful,
          state()['last_decision'])
    (project / 'context.md').write_text('Desk 4 closed. Use desk 7 only.')
    cmd('score-before')
    cached = state().get('used_cache')
    check('Changed ground truth invalidates the baseline cache',
          not cached and (iteration()/'judge_prompt_clarity.md').exists(),
          f'desk changed 4 -> 7, used_cache={cached}')

    setup(base / 'signoff')
    cmd('init')
    for i in range(5):
        edit = useful if i == 0 else useful.replace('Request', f'Option {i}. Request')
        assert candidate(edit, 'FAIL: missing desk' if i == 0 else 'PASS: desk stated').returncode == 0
        assert verdict().returncode == 0
    cmd('adversarial')
    (iteration()/'adversarial_response.md').write_text(
        '### Objection 1\n- Gap type: data gap\n---SUMMARY---\nOpening times unknown.')
    invoke(loop, 'adversarial-process')
    pending = sum(r.get('event')=='CHECKPOINT' for r in read_rows(runs/'log.jsonl'))
    args = ('review-checkpoints', '--improve', 'improve.md')
    review = invoke(loop, *args, answers='d\n', must_succeed=False)
    print('      Review output:', review.stdout.strip().splitlines()[-1])
    check('A five-iteration run has a review queued after the first scheduled critique',
          pending > 0, f'{pending} checkpoint events in the log')
    # Exercise the entire review lifecycle only if a checkpoint was produced.
    # These are simulated keys on disposable fixtures, never a real sign-off.
    if pending:
        prior = runs / 'approved.md'
        assert prior.read_text() == original, 'Deferring changed the prior approval'
        saved = base / 'saved-for-negative-review'
        shutil.copytree(project, saved)
        queued = best_text()
        (runs / 'best.md').write_text('UNREVIEWED LATER DRAFT')
        invoke(loop, *args, answers='b\ny\n')
        assert prior.read_text()==queued, 'Approval followed the live file instead of the snapshot'
        again = invoke(loop, *args)
        assert 'no pending checkpoints' in again.stdout, 'Resolved review prompted twice'
        for answer in ('b\nn\n', 'w\ny\n', 's\ny\n'):
            variant = base / ('review-' + answer.replace('\n',''))
            shutil.copytree(saved, variant)
            res = subprocess.run([sys.executable, '-B', str(loop), *args], cwd=variant,
                                 input=answer, text=True, capture_output=True, timeout=20)
            assert res.returncode==0 and (variant/'runs/approved.md').read_text()==original
            assert (variant/'runs/best.md').read_text()==queued
        print('      Review lifecycle OK. Defer, snapshot identity, approval, rejection and repeat checked.')


def best_text():
    return (runs/'best.md').read_text()


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='autorefine-probes-') as tmp:
        calibration(Path(tmp))
        decisions(Path(tmp))
    failures = sum(not ok for _, ok, _ in checks)
    print(f'\n{len(checks)-failures} passed, {failures} failed. '
          'Each failure is a separate expectation, not a severity or effect estimate.')
    sys.exit(int(failures != 0))
