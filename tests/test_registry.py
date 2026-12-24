"""Local, scripted evidence for registry tests. All human and model decisions are fixtures."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phase1.profile_labels import read_manifest
from phase2.test_review import MODEL, command, fixture, frozen, read, write


def initialize(directory, standard):
    command('registry', 'init', '--registry', directory, '--profile', standard, '--evaluator', MODEL,
            '--project', 'support', '--task', 'reply', '--language', 'en',
            '--min-per-class', 2, '--min-lower-bound', .3)


def audited(directory, standard, manifest, name, dimensions, errors=0, action='validate',
            abstain=False, source='real'):
    run = directory.parent / (name + '-review')
    labels = directory.parent / (name + '-labels.jsonl')
    common = ('--run-dir', run, '--evaluator', MODEL)
    command('check', *common, '--profile', standard, '--input', manifest)
    decisions, responses = [], []
    requests = iter(read(run / 'requests.jsonl'))
    for index, doc in enumerate(read_manifest(manifest)):
        for dim in dimensions:
            actual = 'FAIL' if index < 2 else 'PASS'
            decisions.append(dict(fixture(doc, standard, dim, actual), source=source))
            judge = 'PASS' if index < errors else actual
            verdict = 'FAIL: MISSING: context' if abstain and not index else judge + ': fixture'
            responses.append(dict(id=next(requests)['id'], evaluator=MODEL, verdict=verdict))
    write(labels, decisions)
    write(run / 'responses.jsonl', responses)
    command('report', *common)
    command('audit', *common, '--labels', labels)
    command('registry', action, '--registry', directory, '--run-dir', run, '--labels', labels)
    return run, labels


def document_audit(directory, standard, name='bad', errors=2, **kwargs):
    docs = directory.parent / name
    docs.mkdir()
    manifest = docs / 'manifest.jsonl'
    for n in range(4):
        (docs / str(n)).write_text(f'Example {name} number {n}')
    write(manifest, [dict(id=str(n), document=str(n)) for n in range(4)])
    return audited(directory, standard, manifest, name, ('promise', 'wording'), errors, **kwargs)


class RegistryTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.profile = self.root / 'standard'
        self.directory = self.root / 'judge'
        frozen(self.profile)
        initialize(self.directory, self.profile)

    def state(self):
        from phase2.registry import read_registry
        return read_registry(self.directory)

    def test_audit_only_demotes_and_requires_fresh_revalidation(self):
        self.assertEqual(self.state()['status'], 'Experimental')
        document_audit(self.directory, self.profile, 'first', 0, action='audit')
        self.assertEqual(self.state()['status'], 'Experimental')
        document_audit(self.directory, self.profile, 'good', 0)
        self.assertEqual(self.state()['status'], 'Validated for scope')
        document_audit(self.directory, self.profile, action='audit')
        document_audit(self.directory, self.profile, 'better', 0, action='audit')
        state = self.state()
        self.assertEqual(state['status'], 'Needs revalidation')
        self.assertEqual(state['history'][2]['observed']['promise']['metrics']['fp'], 2)
        document_audit(self.directory, self.profile, 'fresh', 0)
        self.assertEqual(self.state()['status'], 'Validated for scope')

    def test_thresholds_abstentions_and_synthetic_inputs(self):
        for name, kwargs in [('synthetic', dict(source='synthetic')), ('missing', dict(abstain=True))]:
            document_audit(self.directory, self.profile, name, 0, **kwargs)
            self.assertEqual(self.state()['status'], 'Experimental')
        self.assertIn('insufficient human FAIL', ' '.join(self.state()['history'][-1]['issues']))

    def test_evidence_mutation_and_truncation(self):
        document_audit(self.directory, self.profile, 'ok', 0)
        run, labels = document_audit(self.directory, self.profile, action='audit')
        for path in (run / 'audit.md', run / 'responses.jsonl', labels, self.directory / 'history.jsonl'):
            original = path.read_text()
            path.write_text(''.join(original.splitlines(keepends=True)[:-1]))
            with self.assertRaises((ValueError, SystemExit)):
                self.state()
            path.write_text(original)

    def test_project_pin_requires_review_and_rejects_substitution(self):
        from contextlib import chdir
        from phase2.executions import evaluate
        from phase2.comparison import compare
        rows = [dict(case_id='x', input='wait', output=dict(kind='silence'),
                     expected=dict(kind='silence'), variant=v) for v in ('A', 'B')]
        unconfigured = evaluate(rows)
        other = self.root / 'another'
        initialize(other, self.profile)
        with chdir(self.root):
            command('registry', 'require', '--registry', self.directory)
            self.assertFalse(compare(unconfigured, 'A')['ok'])
            self.assertIn('Missing or mismatched evaluator review', evaluate(rows)['registry']['blockers'])
            with self.assertRaisesRegex(ValueError, 'pinned'):
                evaluate(rows, registry_dir=other)


DIM = 'respects_request'


def agent_rows(prefix, count=4):
    return [dict(input=f'{prefix} {i}', case_id=str(i), expected=dict(kind='silence'), variant='A',
                 output=dict(kind='text', text='interruption') if i % 2 else dict(kind='silence'))
            for i in range(count)]


def export(directory, rows):
    raw = directory.with_suffix('.jsonl')
    write(raw, rows)
    command('export', '--input', raw, '--run-dir', directory)
    return directory / 'manifest.jsonl'


def agent_profile(directory):
    command('init', '--agent', '--profile', directory)
    docs = read_manifest(export(directory.parent / 'training', agent_rows('train', 24)))
    write(directory / 'labels.jsonl', [
        fixture(doc, directory, DIM, 'FAIL' if 'interruption' in doc['text'] else 'PASS') for doc in docs])
    flags = ('--profile', directory, '--evaluator', MODEL)
    args = ('calibrate', *flags, '--dimension', DIM, '--step')
    command(*args, 'split')
    for split in ('dev', 'test'):
        judges = directory / 'judge_prompts'
        rows = read(judges / f'{DIM}_{split}_batch.jsonl')
        write(judges / f'{DIM}_{split}_results.jsonl', [
            dict(id=r['id'], evaluator=MODEL, verdict='FAIL: interrupted'
                 if 'interruption' in r['prompt'].rsplit('### Text to evaluate', 1)[1] else 'PASS: waited')
            for r in rows])
        command(*args, split)
    command('freeze', *flags)


class AgentRegistryTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.profile = self.root / 'profile'
        self.directory = self.root / 'registry'
        agent_profile(self.profile)
        initialize(self.directory, self.profile)
        self.audit('valid', agent_rows('validation'))

    def audit(self, name, rows, errors=0):
        manifest = export(self.root / name, rows)
        audited(self.directory, self.profile, manifest, name, (DIM,), errors,
                action='audit' if errors else 'validate')

    def score(self, name, rows, expected=0):
        docs = self.root / name
        manifest = export(docs, rows)
        run = self.root / (name + '-run')
        options = ('--run-dir', run, '--evaluator', MODEL)
        command('check', '--profile', self.profile, '--input', manifest, *options)
        write(run / 'responses.jsonl', [dict(id=row['id'], evaluator=MODEL, verdict='PASS: fixture')
                                        for row in read(run / 'requests.jsonl')])
        command('report', *options)
        path = self.root / (name + '-scored.json')
        self.assertEqual(command('evaluate', '--input', docs.with_suffix('.jsonl'), '--out', path,
                                 '--registry', self.directory, '--review-dir', run, '--evaluator', MODEL),
                         expected)
        return path

    def test_reuse_with_different_outputs(self):
        for prefix in ('validation', 'train', 'new'):
            rows = agent_rows(prefix)
            rows[0]['output'] = dict(kind='text', text='another answer')
            if prefix == 'new':
                rows[1]['input'] = ' NEW   0 '
            with self.assertRaises(SystemExit):
                self.audit(prefix + '-again', rows)
        rows = agent_rows('validation')
        rows[0]['output'] = dict(kind='text', text='a third answer')
        self.score('overlap', rows, 1)

    def test_exclude_benchmarks_and_other_scopes_on_same_profile(self):
        from phase2.executions import stimulus_sha256
        other = self.root / 'another'
        initialize(other, self.profile)
        rows = agent_rows('another scope')
        manifest = export(self.root / 'elsewhere', rows)
        audited(other, self.profile, manifest, 'elsewhere', (DIM,))
        rows[0]['output'] = dict(kind='action', action='changed')
        self.score('same-task', rows, 1)
        ledger = self.profile / '.benchmarks.json'
        ledger.write_text(json.dumps(dict(run={
            part: [stimulus_sha256(agent_rows(part)[0])] for part in ('dev', 'test')})))
        for part in ('dev', 'test'):
            self.score(part, agent_rows(part), 1)

    def trial(self):
        from phase1.judge_protocol import file_digest
        folder = self.root / 'trial'
        prompt = self.root / 'original.md'
        prompt.write_text('Offer a tip when appropriate.')
        dev = self.score('development', [dict(r, prompt_sha256=file_digest(prompt),
                                             output=dict(kind='text', text='tip')) for r in agent_rows('dev')])
        command('propose', '--input', dev, '--baseline', 'A', '--prompt', prompt, '--run-dir', folder)
        cases = self.root / 'test.jsonl'
        write(cases, [dict(case_id='new', input='please wait', expected=dict(kind='silence'))])
        command('trial', '--run-dir', folder, '--candidate', 'B', '--holdout', cases)
        test = self.score('scores', [
            dict(read(cases)[0], variant=name, output=output, prompt_sha256=file_digest(path), split='test')
            for name, output, path in [('A', dict(kind='text', text='tip'), prompt),
                                       ('B', dict(kind='silence'), folder / 'candidate.md')]])
        return folder, test

    def test_adoption_requires_intact_development_reviews(self):
        folder, test = self.trial()
        args = ('recommend', '--input', test, '--run-dir', folder)
        self.assertEqual(command(*args), 0)
        result = json.loads((folder / 'recommendation.json').read_text())
        self.assertEqual(result['decision'], 'REVIEW_FOR_ADOPTION')
        (self.root / 'development-run' / 'report.json').write_text('{}')
        with self.assertRaises(SystemExit):
            command(*args)

    def test_trial_and_old_scores_cannot_ignore_failed_audit(self):
        folder, test = self.trial()
        args = ('compare', '--baseline', 'A', '--input', test, '--run-dir')
        self.assertEqual(command(*args, self.root / 'before'), 0)
        self.audit('drift', agent_rows('other'), errors=2)
        self.assertEqual(command(*args, self.root / 'after'), 1)
        self.assertEqual(command('recommend', '--input', test, '--run-dir', folder), 1)
        result = json.loads((folder / 'recommendation.json').read_text())
        self.assertEqual(result['decision'], 'KEEP_BASELINE')
        self.assertIn('Needs revalidation', result['blockers'])


if __name__ == '__main__':
    unittest.main()
