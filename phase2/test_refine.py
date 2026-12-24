"""Exercise the public CLI with scripted inputs in disposable projects."""
from contextlib import chdir, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phase1 import validate
from phase2 import run
from phase2.checks import evaluate


def scores(a='PASS: desk stated', b='PASS: location preserved'):
    return '\n'.join(json.dumps(dict(dimension=k, verdict=v))
                     for k, v in [('detail', b), ('clarity', a)])


class Refinement(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(chdir(temp.name))
        Path('examples').mkdir()
        Path('judge_prompts').mkdir()
        self.doc = Path('guide.md')
        self.original = 'Ask for a copy.\r\n## Terms\r\n### Fees\r\nNo charge.\r\n'
        self.good = self.original.replace('a copy.', 'a copy at desk 4.')
        self.doc.write_bytes(self.original.encode())
        Path('improve.md').write_text(
            '## What is being improved\nA visitor guide.\n## What "good" looks like\n'
            'Point to the desk.\n## Hard constraints\n- "## Terms"\n'
            '## End-to-end question\nCan a new visitor get a copy?\n')
        Path('context.md').write_text('Copies at desk 4.')
        self.dims = Path('examples/dimensions.md')
        self.dims.write_text('## LLM Judge Dimensions\n### clarity\n### detail\n'
                             '## Cheap Checks\n### desk\n- Rule: search for "desk"\n')
        for name in ('clarity', 'detail'):
            Path(f'judge_prompts/{name}.md').write_text(
                f'---\ndimension: {name}\ntest_tpr: 1\ntest_tnr: 1\n---\nCheck {name}\n{{TEXT}}')
        self.log = Path('runs/refine/log.jsonl')
        self.approved = self.log.parent / 'approved.md'
        self.args = ['refine', '--artifact', 'guide.md', '--context', 'context.md']

    def tearDown(self):
        self.assertEqual(self.doc.read_bytes(), self.original.encode())

    def cli(self, *args):
        output = io.StringIO()
        with patch.object(sys, 'argv', ['run.py', *args]), redirect_stdout(output):
            run.main()
        self.state = json.loads(output.getvalue().splitlines()[-1])
        self.assertEqual(self.state['mode'], getattr(self, 'mode', 'PILOT_UNVALIDATED'))
        return self.state['stage']

    def start(self, *extra):
        self.assertEqual(self.cli(*self.args, '--pilot', *extra), 'rewrite')

    def respond(self, content):
        path = Path(self.state['response'])
        path.write_bytes(content.encode())
        return self.cli('advance', '--run-dir', str(path.parent))

    def request(self):
        return Path(self.state['request']).read_text()

    def compare(self, choice='new'):
        self.assertEqual(self.respond(self.good), 'judge')
        self.assertEqual(self.respond(scores()), 'compare')
        request = json.loads(self.request())
        self.assertNotIn('candidate_side', request)
        self.assertEqual({request['A'], request['B']}, {self.original, self.good})
        new = 'A' if request['A'] == self.good else 'B'
        winner = {'new': new, 'old': 'B' if new == 'A' else 'A', 'tie': 'TIE'}[choice]
        return self.respond(json.dumps(dict(winner=winner, reason='scripted test')))

    def human(self, *answers):
        with patch.object(sys.stdin, 'isatty', return_value=True), patch('builtins.input', side_effect=answers):
            return self.cli('review')

    def calibrate_fixture(self):
        # Synthetic stand-ins for blind labels in a disposable fixture.
        self.mode = 'CALIBRATED'
        self.dims.write_text('## LLM Judge Dimensions\n### clarity\n- Definition: Names a desk.\n')
        Path('judge_prompts/detail.md').unlink()
        base = Path('judge_prompts')
        rows = [dict(dimension='clarity', source='real', label_provenance='human_blind',
                     human_label=label, text=f"Example {i}: {text}")
                for i in range(12) for label, text in [('PASS', 'desk 4'), ('FAIL', 'unspecified')]]
        Path('examples/real_excerpts.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))

        def calibrate(mode, *options):
            args = ['validate', '--dimension', 'clarity', '--mode', mode, *options]
            with patch.object(sys, 'argv', args), redirect_stdout(io.StringIO()):
                validate()

        calibrate('split', '--context', 'context.md')
        for split in ('dev', 'test'):
            if split == 'test':
                calibrate('prepare', '--split', 'test')
            batch = (base / f'clarity_{split}_batch.jsonl').read_text().splitlines()
            results = [dict(id=r['id'], verdict='PASS: named' if 'desk' in r['text'] else 'FAIL: absent')
                       for r in map(json.loads, reversed(batch))]
            (base / f'clarity_{split}_results.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in results))
            calibrate('score', '--split', split)
        return base

    def test_definition_bound_to_runtime_calibration(self):
        self.calibrate_fixture()
        saved = self.dims.read_text()
        alternate = Path('different-dimensions.md')
        alternate.write_text(saved.replace('Names a desk.', 'Names a building.'))
        with self.assertRaises(SystemExit):
            self.cli(*self.args, '--dimensions', str(alternate))
        self.assertFalse(self.log.exists())
        self.dims.write_text(alternate.read_text())
        with self.assertRaises(SystemExit):
            self.cli(*self.args)
        alternate.write_text(saved)
        self.assertEqual(self.cli(*self.args, '--dimensions', str(alternate)), 'rewrite')
        self.assertEqual(self.respond(self.good), 'judge')

    def test_calibrated_round_trip(self):
        base = self.calibrate_fixture()
        self.assertEqual(self.cli(*self.args), 'rewrite')
        self.assertEqual(self.respond(self.good), 'judge')
        prompt = json.loads(self.request())['prompt']
        self.assertEqual(prompt.count(self.good), 1)
        self.assertNotIn('{TEXT}', prompt)
        self.assertEqual(self.respond(scores().splitlines()[1]), 'compare')
        (base / 'clarity_test_results.jsonl').write_text('')
        with self.assertRaises(SystemExit):
            self.cli('advance')

    def test_manual_metrics_do_not_unlock_calibrated_mode(self):
        with self.assertRaises(SystemExit):
            self.cli(*self.args)
        self.assertFalse(self.log.exists())

    def test_resume_and_review_exact_snapshot(self):
        self.start()
        self.assertEqual(self.cli('advance'), 'rewrite')
        self.assertEqual(self.compare(), 'review')
        self.assertFalse(self.approved.exists())
        prior = self.log.read_bytes()
        with patch.object(sys.stdin, 'isatty', return_value=False), self.assertRaises(SystemExit):
            self.cli('review')
        self.assertEqual(self.human('d'), 'review')
        self.assertEqual(self.log.read_bytes(), prior)
        self.assertEqual(self.human('b', 'y'), 'approved')
        self.assertTrue(self.log.read_bytes().startswith(prior))
        self.assertEqual(self.approved.read_bytes(), self.good.encode())
        with self.assertRaises(SystemExit):
            self.human('b', 'y')

    def test_review_negative_purpose(self):
        self.start()
        self.assertEqual(self.compare(), 'review')
        self.assertEqual(self.human('b', 'n'), 'stopped')
        self.assertFalse(self.approved.exists())

    def test_changed_review_snapshot(self):
        self.start()
        self.assertEqual(self.compare(), 'review')
        Path(self.state['candidate']).write_text('different')
        with self.assertRaises(SystemExit):
            self.human('b', 'y')
        self.assertFalse(self.approved.exists())

    def test_tie_retains_original(self):
        self.start()
        self.assertEqual(self.compare('tie'), 'stopped')
        self.assertFalse(self.approved.exists())

    def test_loss_retains_original(self):
        self.start()
        self.assertEqual(self.compare('old'), 'stopped')
        self.assertFalse(self.approved.exists())

    def test_targeted_repairs_and_no_retired_failures(self):
        self.start()
        self.assertEqual(self.respond(self.good.replace('desk', 'counter')), 'repair')
        self.assertEqual(self.state['failures'], {'desk': 'search for "desk"'})
        self.assertEqual(self.respond(self.good.replace('desk 4', 'the desk')), 'judge')
        self.assertNotIn('failures', self.state)
        self.assertEqual(self.respond(scores('FAIL: desk number absent')), 'repair')
        self.assertEqual(self.state['failures'], {'clarity': 'FAIL: desk number absent'})
        self.assertEqual(self.respond(self.good), 'judge')
        self.assertNotIn('verdicts', self.state)
        self.assertEqual({json.loads(row)['dimension'] for row in self.request().splitlines()},
                         {'detail', 'clarity'})
        self.assertEqual(self.respond(scores()), 'compare')
        self.assertNotIn('failures', self.state)

    def test_budget(self):
        self.start('--max-repairs', '0')
        self.assertEqual(self.respond(self.good), 'judge')
        self.assertEqual(self.respond(scores('FAIL: first line unclear')), 'stopped')

    def test_regression_on_repair_stops(self):
        self.start()
        self.assertEqual(self.respond(self.good), 'judge')
        self.assertEqual(self.respond(scores('FAIL: desk in wrong place')), 'repair')
        self.assertEqual(self.respond('New line.\n' + self.good), 'judge')
        self.assertEqual(self.respond(scores(b='FAIL: lost location')), 'stopped')

    def test_repeating_failure_stops(self):
        self.start()
        self.assertEqual(self.respond('New. ' + self.original), 'repair')
        self.assertEqual(self.respond('Again. ' + self.original), 'stopped')

    def test_missing_facts(self):
        self.start()
        self.assertEqual(self.respond(self.good), 'judge')
        self.assertEqual(self.respond(scores('FAIL: MISSING: opening hours')), 'needs_human')
        self.assertIsNone(self.state['request'])

    def test_missing_facts_whitespace(self):
        self.start()
        self.assertEqual(self.respond(self.good), 'judge')
        self.assertEqual(self.respond(scores('FAIL:  \tMISSING: opening hours')), 'needs_human')
        self.assertEqual(self.state['verdicts']['clarity'], 'MISSING: opening hours')
        self.assertIsNone(self.state['request'])

    def test_documented_placeholder_literal(self):
        example = 'Use `[PLACEHOLDER: ...]` to flag unknown claims.\n'
        self.original = example + self.original
        self.doc.write_bytes(self.original.encode())
        self.start()
        self.assertEqual(self.respond(example + self.good), 'judge')

    def test_placeholder_location_after_frontmatter(self):
        self.start()
        frontmatter = '---\nname: guide\n---\n' + 'Text.\n' * 100
        marker = 'Cost is [PLACEHOLDER: price].'
        self.assertEqual(self.respond(frontmatter + marker + '\n' + self.good), 'needs_human')
        self.assertEqual(self.state['details'], 'Line 104: ' + marker)

    def test_new_markers_still_block(self):
        example = '`[PLACEHOLDER: ...]`'
        self.original = example + '\n' + self.original
        self.doc.write_bytes(self.original.encode())
        for i, marker in enumerate((example, '`[PLACEHOLDER: fees]`', '[PLACEHOLDER: ...]')):
            self.start('--run-dir', f'runs/test-{i}')
            self.assertEqual(self.respond(example + '\n' + marker + '\n' + self.good), 'needs_human')
            self.assertEqual(self.state['details'], 'Line 2: ' + marker)

    def test_placeholder(self):
        self.start()
        self.assertEqual(self.respond('[PLACEHOLDER: desk]'), 'needs_human')

    def test_unchanged(self):
        self.start()
        self.assertEqual(self.respond(self.original), 'stopped')

    def test_repeated_draft(self):
        self.start()
        self.assertEqual(self.respond(self.good), 'judge')
        self.assertEqual(self.respond(scores('FAIL: ambiguity in first line')), 'repair')
        self.assertEqual(self.respond(self.good), 'stopped')
        self.assertIn('repeated', self.state['reason'])

    def test_nested_frozen_section(self):
        self.start()
        self.assertEqual(self.respond(self.good.replace('No charge', 'Fee')), 'stopped')
        self.assertIsNone(self.state['request'])

    def test_malformed_can_retry(self):
        self.start()
        for invalid in ('', self.good + '## Terms\nDuplicate'):
            with self.assertRaises(SystemExit):
                self.respond(invalid)
        self.assertEqual(self.respond(self.good), 'judge')
        for invalid in ('', '[]', scores().splitlines()[0], scores() + '\n' + scores(),
                        scores('FAIL:  MISSING:   '), scores('FAIL:\nMISSING: hours'),
                        scores().replace('"verdict":', '"verdict":"PASS: invalid","verdict":'),
                        scores('PASSED: invalid'), scores('PASS: '), scores().replace('detail', 'other')):
            with self.assertRaises(SystemExit):
                self.respond(invalid)
        self.assertEqual(self.respond(scores()), 'compare')
        with self.assertRaises(SystemExit):
            self.respond('{"winner":"A"}')
        self.assertEqual(self.respond('{"winner":"TIE","reason":"no gain"}'), 'stopped')

    def test_changed_inputs_and_request_fail_closed(self):
        self.start()
        for file in (Path('context.md'), Path('judge_prompts/detail.md'), Path('improve.md'),
                     self.dims, self.doc, Path(self.state['request']), Path(self.state['original'])):
            saved = file.read_bytes()
            file.write_bytes(saved + b'\n')
            with self.assertRaises(SystemExit):
                self.cli('advance')
            file.write_bytes(saved)
        consumed = Path(self.state['response'])
        self.assertEqual(self.respond(self.good), 'judge')
        consumed.write_text('edited')
        with self.assertRaises(SystemExit):
            self.cli('advance')

    def test_invalid_cheap_check_stops_before_rewrite(self):
        self.dims.write_text(self.dims.read_text().replace('search for "desk"', 'is persuasive'))
        with self.assertRaises(SystemExit):
            self.start()

    def test_section_and_table_checks(self):
        text = '~~term~~\n```\n## Test\n```\n## Other\n| A |\n|---|\n| row |\n'
        self.assertFalse(evaluate(text, "section '## Test' exists"))
        self.assertTrue(evaluate(text, 'count rows in "Other" >= 1'))
        self.assertFalse(evaluate(text, 'count rows in "Test" >= 1'))


if __name__ == '__main__':
    unittest.main()
