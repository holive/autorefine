"""Offline CLI regression tests. All labels and evaluator responses here are fixtures."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phase1 import profile
from phase1.profile_labels import read_manifest
from phase2.cli import main


MODEL = 'test-model-v1 high'


def command(*argv):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return main(list(map(str, argv))) or 0


def write(path, rows):
    path.write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf-8')


def read(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def fixture(doc, path, dim, label):
    return dict(doc, source='synthetic', dimension=dim, label_provenance='human_blind',
                criteria_sha256=profile.criteria_digest(path, dim), human_label=label)


def frozen(directory):
    command('init', '--profile', directory)
    (directory / 'dimensions.md').write_text(
        '## LLM Judge Dimensions\n### promise\n- Definition: No unsupported dates.\n'
        '### wording\n- Definition: Address the recipient.\n'
        '## Cheap Checks\n### length\n- Rule: word count <= 12\n')
    labels = []
    for dim in ('promise', 'wording'):
        for n in range(12):
            for word, label in [('suitable', 'PASS'), ('flawed', 'FAIL')]:
                doc = dict(id=f'{n}-{word}', text=f'Fixture {n} {dim} is {word}.', facts='Test evidence')
                labels.append(fixture(doc, directory, dim, label))
    write(directory / 'labels.jsonl', labels)
    judges = directory / 'judge_prompts'
    common = ('--profile', directory, '--evaluator', MODEL)
    for dim in ('promise', 'wording'):
        prefix = ('calibrate', *common, '--dimension', dim, '--step')
        command(*prefix, 'split')
        for split in ('dev', 'test'):
            batch = read(judges / f'{dim}_{split}_batch.jsonl')
            write(judges / f'{dim}_{split}_results.jsonl', [
                dict(id=row['id'], evaluator=MODEL, verdict='PASS: example'
                     if 'suitable' in row['prompt'].rsplit('### Text to evaluate', 1)[-1] else 'FAIL: example')
                for row in batch])
            command(*prefix, split)
    command('freeze', *common)


class ReviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.profile = cls.root / 'standard'
        frozen(cls.profile)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=self.root)
        self.addCleanup(tmp.cleanup)
        self.docs = Path(tmp.name)
        self.run = self.docs / 'run'
        self.manifest = self.docs / 'batch.jsonl'
        self.responses = self.run / 'responses.jsonl'
        self.audit = self.docs / 'audit.jsonl'
        self.report = self.run / 'report.json'
        self.flags = ('--run-dir', self.run, '--evaluator', MODEL)
        self.check = ('check', '--profile', self.profile, '--input', self.manifest)
        rows = []
        for n, (text, facts) in enumerate([
            ('You get this by Friday.', 'Confirmed delivery Friday'),
            ('You get this by Friday.', 'Confirmed shipping Friday'),
            ('You get this in three days.', 'Timing unknown'),
            ('We will call you back.', ''),
            ('Fixture 1 promise is suitable.', 'Test evidence'),
        ]):
            row = dict(id=f'case-{n}', document=f'{n}.md')
            (self.docs / row['document']).write_bytes((text + '\r\n').encode())
            if facts:
                row['facts'] = f'{n}.facts'
                (self.docs / row['facts']).write_text(facts)
            rows.append(row)
        write(self.manifest, rows)
        self.documents = read_manifest(self.manifest)
        command(*self.check, *self.flags)
        self.requests = read(self.run / 'requests.jsonl')
        self.pass_rows = [dict(id=row['id'], evaluator=MODEL, verdict='PASS: reason')
                          for row in self.requests]
        write(self.responses, reversed(self.pass_rows))

    def rejected(self, *args):
        with self.assertRaises(SystemExit) as stopped:
            command(*args)
        self.assertEqual(stopped.exception.code, 2)

    def mixed(self):
        rows = self.pass_rows
        rows[2]['verdict'] = 'FAIL: only shipping is confirmed | <b>date</b>'
        rows[4]['verdict'] = 'FAIL: MISSING: date'
        write(self.responses, reversed(rows))
        self.assertEqual(command('report', *self.flags), 1)

    def test_separate_prompts_and_checked_results(self):
        self.assertEqual(self.run.stat().st_mode & 0o077, 0)
        self.assertIn('*', (self.run / '.gitignore').read_text())
        self.assertEqual(len(self.requests), 10)
        self.assertEqual(set(self.requests[0]), {'id', 'prompt', 'evaluator', 'dimension'})
        self.assertNotIn('case-0', (self.run / 'requests.jsonl').read_text())
        self.assertIn('Confirmed delivery Friday', self.requests[0]['prompt'])
        self.assertNotIn('Confirmed shipping Friday', self.requests[0]['prompt'])
        self.assertIn('Confirmed shipping Friday', self.requests[2]['prompt'])
        self.assertEqual(command('report', *self.flags), 0)
        saved = self.report.read_bytes()
        self.assertEqual(command('report', *self.flags), 0)
        self.assertEqual(self.report.read_bytes(), saved)
        self.assertEqual(read_manifest(self.manifest), self.documents)
        self.assertIn('tpr_ci', json.loads(saved)['calibration']['promise'])
        self.assertFalse((self.run / 'approved.md').exists())
        self.rejected(*self.check, *self.flags)

    def test_reasons_and_unresolved_facts(self):
        self.mixed()
        data = json.loads(self.report.read_text())
        self.assertEqual(data['summary'], dict(total=5, PASS=3, FAIL=1, NEEDS_HUMAN=1))
        self.assertEqual(data['documents'][2]['checks']['promise']['reason'], 'date')
        self.assertIn(r'\| &lt;b&gt;', (self.run / 'report.md').read_text())
        self.assertIn('Wilson', (self.run / 'report.md').read_text())

    def test_deterministic_failure_even_when_all_judges_pass(self):
        (self.docs / '0.md').write_text('word ' * 13)
        folder = self.docs / 'another'
        flags = ('--run-dir', folder, '--evaluator', MODEL)
        command(*self.check, *flags)
        write(folder / 'responses.jsonl',
              [dict(id=r['id'], evaluator=MODEL, verdict='PASS: ok') for r in read(folder / 'requests.jsonl')])
        self.assertEqual(command('report', *flags), 1)
        doc = json.loads((folder / 'report.json').read_text())['documents'][0]
        self.assertEqual(doc['checks']['length']['status'], 'FAIL')
        self.assertEqual(doc['status'], 'FAIL')

    def test_changed_inputs_or_evaluator_rejected(self):
        for path in (self.manifest, self.docs / '0.md', self.docs / '0.facts', self.profile / 'policy.md',
                     self.run / 'requests.jsonl', self.profile / 'judge_prompts/promise_test_results.jsonl'):
            original = path.read_bytes()
            with self.subTest(path=path):
                try:
                    path.write_bytes(original + b'\n')
                    self.rejected('report', *self.flags)
                finally:
                    path.write_bytes(original)
        self.rejected('report', '--run-dir', self.run, '--evaluator', 'model2')
        self.assertFalse(self.report.exists())

    def test_reject_duplicate_partial_stale_or_malformed_responses(self):
        valid = self.pass_rows
        other = self.docs / 'other'
        command(*self.check, '--run-dir', other, '--evaluator', MODEL)
        stale = read(other / 'requests.jsonl')[0]['id']
        self.rejected('report', *self.flags[:-1], 'model2')
        for rows in (valid[:-1], valid + valid[:1], [dict(valid[0], id=stale)] + valid[1:],
                     [dict(valid[0], evaluator='model2')] + valid[1:],
                     [dict(valid[0], verdict='PASS:')] + valid[1:]):
            write(self.responses, rows)
            self.rejected('report', *self.flags)
        write(self.responses, valid)
        self.responses.write_text(self.responses.read_text().replace('{', '{"verdict":"PASS: x",', 1))
        self.rejected('report', *self.flags)
        self.assertFalse(self.report.exists())

    def test_audit_counts_and_calibration_overlap(self):
        self.mixed()
        # The same reply for the two different orders has different supporting facts.
        rows = [fixture(doc, self.profile, 'promise', result) for doc, result in
                zip(self.documents, ['FAIL', 'PASS', 'FAIL', 'PASS', 'PASS'])]
        write(self.audit, rows)
        for _ in range(2):
            self.assertEqual(command('audit', *self.flags, '--labels', self.audit), 1)
        data = json.loads((self.run / 'audit.json').read_text())
        self.assertEqual(data['summary'], dict(labeled=5, available=10, compared=3, agreements=1,
                         false_passes=1, false_alarms=1, abstentions=1, calibration_overlap=1))
        self.assertEqual(data['observed']['promise']['metrics']['tpr'], .5)
        self.assertEqual(data['observed']['promise']['metrics']['tnr'], 0)
        self.assertIsNone(data['observed']['wording']['metrics']['tpr'])

    def test_audit_unrepresented_class_has_no_estimate(self):
        command('report', *self.flags)
        write(self.audit, [fixture(self.documents[0], self.profile, 'promise', 'PASS')])
        self.assertEqual(command('audit', *self.flags, '--labels', self.audit), 0)
        m = json.loads((self.run / 'audit.json').read_text())['observed']['promise']['metrics']
        self.assertEqual(m['tpr'], 1)
        self.assertIsNone(m['tnr'])
        self.assertIsNone(m['tnr_ci'])

    def test_audit_refuses_ambiguous_labels_and_changed_evidence(self):
        row = fixture(self.documents[0], self.profile, 'promise', 'PASS')
        write(self.audit, [row])
        self.rejected('audit', *self.flags, '--labels', self.audit)
        command('report', *self.flags)
        for bad in ([], [row, row], [dict(row, id='other')], [dict(row, source='unverified')],
                    [dict(row, label_provenance='model_auto')], [dict(row, facts='changed')],
                    [dict(row, criteria_sha256='changed')], [dict(row, text='different')]):
            write(self.audit, bad)
            self.rejected('audit', *self.flags, '--labels', self.audit)
        write(self.audit, [row])
        for path in (self.report, self.responses, self.run / 'report.md'):
            original = path.read_bytes()
            path.write_bytes(original + b'\n')
            self.rejected('audit', *self.flags, '--labels', self.audit)
            path.write_bytes(original)
        self.assertFalse((self.run / 'audit.json').exists())


if __name__ == '__main__':
    unittest.main()
