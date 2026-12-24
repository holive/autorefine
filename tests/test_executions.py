"""Agent workflow tests with simulated calibration and model answers, entirely offline."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phase1.profile_labels import read_manifest
from phase2.executions import evaluate, load_evaluation, read_rows, validate
from phase2.test_review import MODEL, command, fixture, read, write


def entry(**kwargs):
    base = dict(case_id='later', variant='agent-v1', input='Wait until I finish',
                expected={'kind': 'silence'}, output={'kind': 'silence'})
    return dict(base, **kwargs)


class ExecutionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dataset = self.root / 'cases.jsonl'
        self.out = self.root / 'scores.json'

    def test_cli_silence_is_not_an_error(self):
        write(self.dataset, [entry(), entry(variant='broken', output={'kind': 'error', 'message': 'timeout'})])
        command('evaluate', '--input', self.dataset, '--out', self.out)
        scores = load_evaluation(self.out)
        self.assertEqual([r['status'] for r in scores['rows']], ['PASS', 'FAIL'])
        self.assertEqual(scores['rows'][1]['reasons']['execution_ok'], 'timeout')
        self.assertEqual(scores['rows'][0]['case_sha256'], scores['rows'][1]['case_sha256'])
        scores['rows'][1]['output'] = {'kind': 'silence'}
        self.out.write_text(json.dumps(scores))
        with self.assertRaises(ValueError):
            load_evaluation(self.out)

    def test_strict_fields(self):
        good = dict(kind='json', value={'array': [True, 1]}, ok=None)
        for bad in (dict(good, value={'array': [1, 1]}), dict(kind='json', value=good['value'])):
            checks = evaluate([entry(expected=good, output=bad)])['rows'][0]['checks']
            self.assertEqual(list(checks.values()).count('FAIL'), 1)
        for data in [dict(kind='text', text='Answer'), dict(kind='action', action='ask'), good]:
            self.assertEqual(evaluate([entry(output=data, expected=data)])['rows'][0]['status'], 'PASS')

    def test_malformed_rows(self):
        for bad in [dict(tokens=-1), dict(cost_usd=float('nan')), dict(tokens=True),
                    dict(round=0), dict(latency_ms='1'), dict(extra='unexpected'),
                    dict(prompt_sha256='changed'), dict(output={}), dict(output={'kind': 'text', 'text': ''}),
                    dict(output={'kind': 'silence', 'error': 'timeout'}), dict(output={'kind': []}),
                    dict(output={'kind': 'silence', 'text': 'hi'}), dict(expected={}), dict(input=None)]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate([entry(**bad)])
        self.dataset.write_text('{"case_id":"X","case_id":"Y"}')
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            read_rows(self.dataset)

    def test_duplicates_drift_and_split_overlap(self):
        for other in (entry(), entry(variant='b', context='different'),
                      entry(variant='b', expected={'kind': 'text'}),
                      entry(case_id='hidden', split='test', input=' WAIT  until I finish '),
                      entry(variant='B', input=' Wait until I finish'), entry(round=2, prompt_sha256='0'*64)):
            with self.assertRaises(ValueError):
                evaluate([entry(), other])

    def export(self, rows, name, *flags):
        write(self.dataset, rows)
        path = self.root / name
        command('export', '--input', self.dataset, '--run-dir', path, *flags)
        return path / 'manifest.jsonl'

    def test_blind_manifest(self):
        original = [entry(), entry(variant='hidden', output={'kind': 'text', 'text': 'I interrupt'}),
                    entry(round=2)]
        manifest = self.export(original, 'blind')
        docs = read_manifest(manifest)
        self.assertEqual(len(docs), 2)
        for row in docs:
            self.assertEqual(set(json.loads(row['text'])), {'context', 'input', 'output'})
        for rows in (original, [entry(split='test')]):
            with self.assertRaises(SystemExit):
                self.export(rows, 'bad', '--calibration')

    def test_verified_profile_end_to_end(self):
        # Synthetic labels stand in for private blind human evidence, never used for a live profile.
        profile = self.root / 'standard'
        dimension = 'respects_request'
        command('init', '--agent', '--profile', profile)
        training = [entry(case_id=str(i), input=f'Wait for item {i}',
                          output={'kind': 'text', 'text': 'interruption'} if i % 2 else {'kind': 'silence'})
                    for i in range(24)]
        manifest = self.export(training, 'train', '--calibration')
        write(profile / 'labels.jsonl',
              [fixture(doc, profile, dimension, 'FAIL' if 'interruption' in doc['text'] else 'PASS')
               for doc in read_manifest(manifest)])
        options = ('--profile', profile, '--evaluator', MODEL)
        args = ('calibrate', *options, '--dimension', dimension, '--step')
        command(*args, 'split')
        for split in ('dev', 'test'):
            judges = profile / 'judge_prompts'
            rows = read(judges / f'{dimension}_{split}_batch.jsonl')
            write(judges / f'{dimension}_{split}_results.jsonl', [
                dict(id=r['id'], evaluator=MODEL, verdict='FAIL: interrupted'
                     if 'interruption' in r['prompt'].rsplit('### Text to evaluate', 1)[1] else 'PASS: waited')
                for r in rows])
            command(*args, split)
        command('freeze', *options)
        def reviewed(dataset, name):
            manifest = self.export(dataset, name)
            folder = self.root / (name + '-run')
            command('check', *options, '--input', manifest, '--run-dir', folder)
            docs = read(folder / 'requests.jsonl')
            self.assertEqual(len(docs), 1)
            write(folder / 'responses.jsonl', [dict(id=docs[0]['id'], evaluator=MODEL, verdict='FAIL: fixture')])
            command('report', '--run-dir', folder, '--evaluator', MODEL)
            return folder
        dataset = [entry(), entry(variant='second')]
        folder = reviewed(dataset, 'fresh')
        scores = evaluate(dataset, folder, MODEL)
        self.assertTrue(scores['profile_id'])
        self.assertTrue(all(r['checks']['profile.' + dimension] == 'FAIL' for r in scores['rows']))
        self.out.write_text(json.dumps(scores))
        self.assertEqual(load_evaluation(self.out), scores)
        with self.assertRaisesRegex(ValueError, 'does not match'):
            evaluate([entry(context='modified')], folder, MODEL)
        (folder / 'report.json').write_text('{}')
        with self.assertRaises(ValueError):
            load_evaluation(self.out)
        repeated = [entry(input=training[0]['input'], output={'kind': 'action', 'action': 'reply'})]
        with self.assertRaisesRegex(ValueError, 'overlap'):
            evaluate(repeated, reviewed(repeated, 'leaked'), MODEL)


if __name__ == '__main__':
    unittest.main()
