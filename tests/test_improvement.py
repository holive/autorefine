"""Offline prompt experiment with scripted outputs. No agent calls or real model scores."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phase1.judge_protocol import file_digest
from phase2.cli import main


def run(*args):
    with redirect_stdout(StringIO()):
        return main(list(map(str, args))) or 0


def write(path, rows):
    path.write_text(''.join(json.dumps(r) + '\n' for r in rows))


def case(key, sentence, kind='silence'):
    return dict(case_id=key, input=sentence, expected=dict(kind=kind))


def output(kind):
    return {'kind': 'silence'} if kind == 'silence' else {'kind': 'text', 'text': 'Here is a suggestion.'}


class PromptTrial(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = self.root = Path(tmp.name)
        self.prompt = root / 'original.md'
        self.prompt.write_text('Offer a useful tip when appropriate.')
        self.folder = root / 'trial'
        self.candidate = self.folder / 'candidate.md'
        self.dev = root / 'dev.json'
        self.test = root / 'test.json'
        self.holdout = root / 'reserved.jsonl'
        self.baseline_rows = [
            dict(row, split='dev', variant='A', output=output('text'),
                 prompt_sha256=file_digest(self.prompt)) for row in
            [case('one', 'Please wait.'), case('two', 'Still reading.')]]
        self.cases = [case('three', 'Just a moment.'), case('four', 'Can you help?', 'text')]
        write(self.holdout, self.cases)

    def evaluate(self, path, rows):
        recordings = path.with_suffix('.jsonl')
        write(recordings, rows)
        run('evaluate', '--input', recordings, '--out', path)

    def propose(self):
        self.evaluate(self.dev, self.baseline_rows)
        run('propose', '--baseline', 'A', '--prompt', self.prompt,
            '--input', self.dev, '--run-dir', self.folder)

    def trial(self, *extra):
        run('trial', '--holdout', self.holdout, '--candidate', 'B', '--run-dir', self.folder, *extra)

    def recordings(self):
        return [dict(row, variant=variant, split='test', prompt_sha256=file_digest(prompt),
                     output=output('text' if variant == 'A' else row['expected']['kind']))
                for row in self.cases for variant, prompt in [('A', self.prompt), ('B', self.candidate)]]

    def recommend(self):
        return run('recommend', '--run-dir', self.folder, '--input', self.test)

    def reject(self, fn, *extra):
        with self.assertRaises(SystemExit) as exc, unittest.mock.patch('sys.stderr', StringIO()):
            fn(*extra)
        self.assertEqual(exc.exception.code, 2)

    def test_offline_experiment(self):
        self.propose()
        self.assertNotIn('Just a moment', (self.folder / 'request.json').read_text())
        self.assertNotIn('Please wait', self.candidate.read_text())
        self.assertIn('silent', self.candidate.read_text())
        self.trial()
        for row in (self.folder / 'inputs.jsonl').read_text().splitlines():
            self.assertEqual(set(json.loads(row)), {'case_id', 'context', 'input'})
        self.evaluate(self.test, self.recordings())
        self.assertEqual(run('compare', '--input', self.test, '--baseline', 'A',
                             '--run-dir', self.root / 'scores'), 0)
        for _ in range(2):
            self.assertEqual(self.recommend(), 0)
        report = json.loads((self.folder / 'recommendation.json').read_text())
        self.assertEqual(report['decision'], 'REVIEW_FOR_ADOPTION')
        self.assertEqual(self.prompt.read_text(), 'Offer a useful tip when appropriate.')
        self.assertFalse((self.folder / 'approved.md').exists())
        self.test = self.root / 'other.json'
        changed = self.recordings()
        changed[1]['output'] = output('text')
        self.evaluate(self.test, changed)
        self.reject(self.recommend)

    def test_repeated_round_alone_is_not_recurrence(self):
        self.baseline_rows[1] = {**self.baseline_rows[0], 'round': 2}
        self.reject(self.propose)

    def test_inverse_gain_is_not_targeted(self):
        self.propose()
        self.cases = self.cases[1:]
        write(self.holdout, self.cases)
        self.trial()
        rows = self.recordings()
        rows[0]['output'] = output('silence')
        self.evaluate(self.test, rows)
        self.assertEqual(self.recommend(), 1)
        receipt = json.loads((self.folder / 'recommendation.json').read_text())
        self.assertIn('No improvement on the targeted failures', receipt['blockers'])

    def test_opposite_failures_do_not_count_as_recurrence(self):
        for name, values in [('kind', ('silence', 'text')), ('action', ('allow', 'deny')),
                             ('reply', (True, False))]:
            with self.subTest(field=name):
                for row, value in zip(self.baseline_rows, values):
                    row['expected'] = {name: value}
                    row['output'] = output('silence' if value == 'text' else 'text')
                self.reject(self.propose)

    def test_wrong_baseline(self):
        self.prompt.write_text('Different prompt')
        self.reject(self.propose)

    def test_no_testing_on_development_data(self):
        self.propose()
        for bad in [case('one', 'new'), case('renamed', 'Please wait.'), self.cases[1]]:
            write(self.holdout, [bad, self.cases[1]])
            self.reject(self.trial)

    def test_test_data_never_used_to_tune(self):
        for row in self.baseline_rows:
            row['split'] = 'test'
        self.reject(self.propose)

    def test_no_holdout_reuse(self):
        self.propose()
        self.trial()
        self.reject(self.trial)
        self.folder = self.root / 'new-trial'
        self.dev = self.root / 'again.json'
        self.propose()
        self.reject(self.trial)

    def test_previous_holdout_cannot_be_relabeled_as_dev(self):
        self.propose()
        self.trial()
        self.folder = self.root / 'second'
        self.dev = self.root / 'relabeled.json'
        self.baseline_rows[0]['input'] = 'JUST a moment.'
        self.reject(self.propose)
        self.assertFalse((self.folder / 'request.json').exists())

    def test_round_coverage(self):
        self.propose()
        self.trial('--rounds', '2')
        self.evaluate(self.test, self.recordings())
        self.reject(self.recommend)

    def test_frozen_evidence(self):
        self.propose()
        self.trial()
        rows = self.recordings()
        self.evaluate(self.test, rows)
        for path in (self.candidate, self.folder / 'baseline.md', self.folder / 'inputs.jsonl',
                     self.folder / 'request.json', self.folder / 'development.json'):
            old = path.read_bytes()
            path.write_bytes(old + b'x')
            self.reject(self.recommend)
            path.write_bytes(old)
        self.test = self.root / 'wrong-prompt.json'
        for row in rows:
            row['prompt_sha256'] = '0' * 64
        self.evaluate(self.test, rows)
        self.reject(self.recommend)

    def test_cue_snapshot_revision(self):
        from phase2.cue import encode_prompt
        task = dict(instructions='Classify this turn.', schema={'field': 'decision'})
        bundle = dict(monitorModel='monitor', lunaEffort='high', normal=task, held=task)
        self.prompt.write_text(encode_prompt(bundle))
        for row in self.baseline_rows:
            row['prompt_sha256'] = file_digest(self.prompt)
        self.propose()
        candidate = json.loads(self.candidate.read_text())
        for mode in ('normal', 'held'):
            self.assertIn('silent', candidate[mode]['instructions'])
        self.candidate.write_text(encode_prompt(dict(candidate, lunaEffort='low')))
        self.reject(self.trial)
        self.candidate.write_text(encode_prompt(candidate))
        self.trial()

    def test_thresholds_and_malformed_holdouts(self):
        self.propose()
        for bad in [case('new', '  '), case('new', ' PLEASE  WAIT.'), case('new', 'hi', 'invalid')]:
            write(self.holdout, [bad])
            self.reject(self.trial)
        write(self.holdout, self.cases)
        self.reject(self.trial, '--max-tokens', 'nan')
        self.trial('--max-tokens', 300)
        self.evaluate(self.test, self.recordings())
        self.assertEqual(self.recommend(), 1)

    def test_manual_prompt(self):
        for row in self.baseline_rows:
            row['expected'] = {'action': 'request_details'}
        self.propose()
        self.assertFalse(self.candidate.exists())
        self.candidate.write_text('Ask for missing details first.')
        self.trial()
        path = self.folder / 'trial.json'
        state = json.loads(path.read_text())
        state['rounds'] = 99
        path.write_text(json.dumps(state))
        self.reject(self.recommend)

    def test_tie(self):
        self.propose()
        self.trial()
        rows = self.recordings()
        rows[1]['output'] = output('text')
        self.evaluate(self.test, rows)
        self.assertEqual(self.recommend(), 1)

    def test_regression(self):
        self.propose()
        self.trial()
        rows = self.recordings()
        rows[-1]['output'] = output('silence')
        self.evaluate(self.test, rows)
        self.assertEqual(self.recommend(), 1)


if __name__ == '__main__':
    unittest.main()
