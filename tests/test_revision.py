"""End-to-end scripted fixtures. No people or models are evaluated."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from phase1 import judge_protocol as protocol
from phase2.test_review import MODEL, command, fixture, frozen, read, write
from phase2.revision import changes
from test_registry import document_audit, initialize


class RevisionTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.profile = self.root / 'profile'
        self.registry = self.root / 'registry'
        self.run = self.root / 'revision'
        self.bench = self.run / 'benchmark'
        frozen(self.profile)
        initialize(self.registry, self.profile)
        self.flags = ('--run-dir', self.run)
        self.draft = ('revise', 'draft', *self.flags, '--registry', self.registry,
                      '--dimension', 'promise', '--target', 'false_passes')
        self.prepare = ('revise', 'prepare', *self.flags, '--dev', self.root / 'dev.jsonl',
                        '--test', self.root / 'test.jsonl')
        self.review = ('revise', 'review', *self.flags)
        self.decision = ('revise', 'decide', *self.flags, '--decision')
        for part in ('dev', 'test'):
            write(self.root / (part + '.jsonl'), [
                fixture(dict(id=f'{part}-{n}', text=f'New reply {part} item {n}'), self.profile,
                        'promise', 'FAIL' if n < 2 else 'PASS') for n in range(4)])

    def invalid(self, *args):
        with self.assertRaises(SystemExit) as stopped:
            command(*args)
        self.assertEqual(stopped.exception.code, 2)

    def start(self):
        document_audit(self.registry, self.profile)
        command(*self.draft)
        command(*self.prepare)

    def respond(self, part, new=('FAIL', 'FAIL', 'PASS', 'PASS')):
        answers = []
        for request in read(self.bench / f'{part}_requests.jsonl'):
            prompt = request['prompt']
            n = next(i for i in range(4) if f'New reply {part} item {i}' in prompt)
            choices = new if 'Before passing' in prompt else ('PASS', 'FAIL', 'PASS', 'PASS')
            answers.append(dict(id=request['id'], evaluator=MODEL, verdict=choices[n] + ': fixture'))
        write(self.bench / f'{part}_responses.jsonl', answers)
        flags = ('benchmark', '--run-dir', self.bench, '--step')
        if part == 'dev':
            command(*flags, 'compare')
            command(*flags, 'select', '--candidate', 'proposed', '--reference', 'original')
        else:
            command(*flags, 'test')

    def test_review_and_record_without_mutating_frozen_prompt(self):
        prompt = self.profile / 'judge_prompts' / 'promise.md'
        before = prompt.read_bytes()
        document_audit(self.registry, self.profile)
        command(*self.draft)
        proposal = self.run / 'proposed.md'
        diagnosis = json.loads((self.run / 'diagnosis.json').read_text())
        self.assertEqual(diagnosis['errors']['false_passes'][0]['judge_reason'], 'fixture')
        self.assertNotIn('Example bad', proposal.read_text())
        self.assertNotIn('wording', proposal.read_text())
        proposal.write_text('Check implicit dates too.\n' + proposal.read_text())
        command(*self.prepare)
        self.respond('dev')
        self.invalid(*self.review)
        self.respond('test')
        self.invalid(*self.decision, 'accept')
        self.assertEqual(command(*self.review), 0)
        command(*self.decision, 'accept')
        decision = json.loads((self.run / 'decision.json').read_text())
        self.assertEqual(decision['decision'], 'accept')
        self.assertEqual(decision['prompt_sha256'], protocol.file_digest(proposal))
        self.assertEqual(decision['test']['targeted_fixes'], ['test-0'])
        self.assertEqual(decision['test']['regressions'], [])
        self.assertEqual(prompt.read_bytes(), before)
        self.invalid(*self.decision, 'reject')
        proposal.write_text('Changed after scoring.\n' + proposal.read_text())
        self.invalid(*self.review)

    def test_new_audit_requires_a_new_trial(self):
        self.start()
        self.respond('dev')
        self.respond('test')
        command(*self.review)
        document_audit(self.registry, self.profile, name='later', action='audit')
        self.invalid(*self.decision, 'accept')

    def test_reject_edited_candidates_and_edited_diagnosis(self):
        document_audit(self.registry, self.profile)
        command(*self.draft)
        path = self.run / 'candidates.json'
        before = path.read_text()
        path.write_text(before.replace('proposed', 'different'))
        self.invalid(*self.prepare)
        path.write_text(before)
        path = self.run / 'diagnosis.json'
        path.write_text(path.read_text().replace('fixture', 'edited'))
        self.invalid(*self.prepare)

    def test_no_credit_for_swapping_errors(self):
        self.start()
        self.respond('dev')
        self.respond('test', ('FAIL', 'PASS', 'PASS', 'PASS'))
        self.assertEqual(command(*self.review), 1)
        result = json.loads((self.run / 'review.json').read_text())
        self.assertEqual(result['test']['regressions'], ['test-1'])
        self.invalid(*self.decision, 'accept')
        command(*self.decision, 'reject')

    def test_abstention_blocks_even_when_fixing_target(self):
        self.start()
        self.respond('dev', ('MISSING', 'FAIL', 'PASS', 'PASS'))
        self.respond('test')
        self.assertEqual(command(*self.review), 1)

    def test_development_gain_alone_is_insufficient(self):
        self.start()
        self.respond('dev')
        self.respond('test', ('PASS', 'FAIL', 'PASS', 'PASS'))
        self.assertEqual(command(*self.review), 1)
        answers = self.bench / 'test_responses.jsonl'
        answers.write_text(answers.read_text().replace('fixture', 'changed'))
        self.invalid(*self.review)

    def test_require_two_disagreements_and_exclude_previous_stimuli(self):
        document_audit(self.registry, self.profile, errors=1)
        self.invalid(*self.draft)
        document_audit(self.registry, self.profile, name='another', errors=1, action='audit')
        self.invalid(*self.draft[:-1], 'false_alarms')
        command(*self.draft)
        test = self.root / 'test.jsonl'
        rows = read(test)
        rows[0]['text'] = 'Example BAD number 0!'
        write(test, rows)
        self.invalid(*self.prepare)

    def test_false_alarms_only_credit_repairs_on_human_pass(self):
        def scores(judge):
            return dict(abstentions=0, pairs=[dict(id='sample', human='PASS', judge=judge)])
        pair = dict(original=scores('FAIL'), proposed=scores('PASS'))
        self.assertEqual(changes(pair, 'false_alarms')['targeted_fixes'], ['sample'])
        self.assertFalse(changes(pair, 'false_passes')['targeted_fixes'])


if __name__ == '__main__':
    unittest.main()
