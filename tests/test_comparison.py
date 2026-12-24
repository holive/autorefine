"""Pairing, thresholds and Cue monitor ingestion with synthetic records."""

from argparse import Namespace
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phase2 import comparison, cue, executions


def rows():
    return [dict(case_id=case, variant=name, round=n, input=case,
                 expected=dict(kind='action', action='reply'),
                 output=dict(kind='action', action='reply' if good else 'wait'),
                 prompt_sha256=name.lower()*64, latency_ms=10*n, cost_usd=0.1, tokens=5)
            for n in (1, 2) for case in ('one', 'two') for name, good in (
                ('A', case == 'one'), ('B', case == 'two'), ('C', case == 'one' or n == 2))]


def monitor():
    task = {'schema': {'properties': {'decision': {'enum': ['respond_solLow', 'invite_solLow', 'hold']}}}}
    sample = dict(id='same', expected='ask', lang='pt', context=dict(control=dict(holding=True)))
    run = dict(samples=[sample], rounds=1, monitorModel='sample', lunaEffort='high',
               prompts=[[v, task, task] for v in 'AB'])
    first = dict(variant='A', round=1, id='same', lang='pt', expected='ask', held=True,
                 decision='invite_solLow', generated=False, holding=True, outcome='FN',
                 stateError=True, directMiss=True, ms=2500, tokens=None)
    second = dict(first, variant='B', decision='respond_solLow', generated=True, holding=False,
                  outcome='TP', stateError=False, directMiss=False, tokens=70)
    return run, [first, second]


class ComparisonTest(unittest.TestCase):
    def test_pairs(self):
        report = comparison.compare(executions.evaluate(rows()[::-1]), 'A')
        b = report['comparisons']['B']
        self.assertEqual([x['case_id'] for x in b['gains']], ['two', 'two'])
        self.assertEqual([x['case_id'] for x in b['regressions']], ['one', 'one'])
        self.assertFalse(report['ok'])
        self.assertEqual(report['variants']['C']['unstable_cases'], ['two'])
        self.assertEqual(report['variants']['C']['criteria']['action']['pass_rate'], .75)
        self.assertEqual(report['variants']['C']['latency_ms']['p95'], 20)
        self.assertEqual(report['variants']['A']['tokens']['total'], 20)
        self.assertIn('2 overall gains · 2 overall regressions', comparison.markdown(report))

    def test_hidden_regression_and_unknown(self):
        data = executions.evaluate(rows())
        for row in data['rows']:
            row['checks']['quality'] = row['status'] = 'FAIL'
        b = comparison.compare(data, 'A')['comparisons']['B']
        self.assertFalse(b['regressions'])
        self.assertTrue(b['violations'])
        data['rows'][0]['status'] = 'NEEDS_HUMAN'
        self.assertFalse(comparison.compare(data, 'A', max_regressions=10)['ok'])

    def test_incomplete_unpaired_or_mixed_runs(self):
        data = executions.evaluate(rows())
        for field, value in [('case_sha256','wrong'), ('split','test'), ('prompt_sha256','stale'),
                             ('checks',{}), ('round',3)]:
            altered = deepcopy(data)
            altered['rows'][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                comparison.compare(altered, 'A')
        for samples in [rows()[:-1], rows()[6:], [r for r in rows() if r['variant']=='A']]:
            with self.assertRaises(ValueError):
                comparison.compare(executions.evaluate(samples), 'A')
        with self.assertRaises(ValueError):
            comparison.compare(data, 'Z')

    def test_repeated_execution_errors_block_even_on_tie(self):
        records = rows()
        for row in records:
            row['output'] = dict(kind='error', message='timeout')
        result = comparison.compare(executions.evaluate(records), 'A')
        self.assertFalse(result['ok'])
        self.assertEqual(result['variants']['B']['errors'], 4)

    def test_limits_and_missing_data(self):
        raw = rows()
        del raw[1]['tokens']
        data = executions.evaluate(raw)
        self.assertTrue(comparison.compare(data, 'A', max_regressions=2)['ok'])
        for field, value in [('max_latency_ms',14), ('max_tokens',5), ('max_cost_usd',0.01),
                             ('min_pass_rate',.6)]:
            result = comparison.compare(data, 'A', max_regressions=2, **{field:value})
            self.assertFalse(result['ok'])
        with self.assertRaises(ValueError):
            comparison.compare(data, 'A', max_tokens=float('nan'))

    def test_limit_boundaries(self):
        raw = rows()
        for row in raw:
            row.update(tokens=0, cost_usd=0, latency_ms=0.25)
        data = executions.evaluate(raw)
        self.assertTrue(comparison.compare(data, 'A', max_regressions=2, min_pass_rate=.5,
                                           max_tokens=0, max_cost_usd=0, max_latency_ms=.25)['ok'])
        self.assertFalse(comparison.compare(data, 'A', max_regressions=2, max_latency_ms=0)['ok'])
        for field, value in [('max_regressions', .5), ('max_regressions', -1),
                             ('max_latency_ms', -.1), ('max_cost_usd', -1), ('max_tokens', -1),
                             ('min_pass_rate', -.01), ('min_pass_rate', 1.01)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                comparison.compare(data, 'A', **{field: value})

    def test_export_round_trip_and_no_overwrite(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            run, records = monitor()
            (folder/'run.json').write_text(json.dumps(run))
            (folder/'results.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in records))
            args = Namespace(input=folder, out=folder/'rows', split='dev', prompts_dir=folder/'prompts')
            cue.run(args)
            with self.assertRaises(FileExistsError):
                cue.run(args)
            index = json.loads((args.prompts_dir / 'index.json').read_text())
            for row in executions.read_rows(args.out):
                snapshot = (args.prompts_dir / index[row['variant']]).read_bytes()
                self.assertEqual(hashlib.sha256(snapshot).hexdigest(), row['prompt_sha256'])
                self.assertEqual(cue.encode_prompt(json.loads(snapshot)).encode(), snapshot)
            report = executions.evaluate(executions.read_rows(args.out))
            scored = folder/'scored'
            scored.write_text(json.dumps(report))
            cmd = Namespace(input=scored, run_dir=folder/'out', baseline='A', max_regressions=0,
                            min_pass_rate=1, max_tokens=None, max_cost_usd=None, max_latency_ms=None)
            self.assertEqual(comparison.run(cmd), 0)
            self.assertTrue((cmd.run_dir/'comparison.md').is_file())
            stats = json.loads((cmd.run_dir/'comparison.json').read_text())['variants']
            self.assertEqual(stats['A']['tokens']['reported'], 0)
            self.assertEqual(stats['B']['passed'], 1)
            with self.assertRaises(FileExistsError):
                comparison.run(cmd)

    def test_cue_gate(self):
        run, records = monitor()
        result = cue.convert(run, records, 'dev')
        self.assertEqual(result[0]['output']['kind'], 'silence')
        self.assertEqual(result[1]['output']['action'], 'respond')
        self.assertEqual(result[0]['case_id'], 'pt/same')
        # Invite when unpaused can generate a response but misses the direct request.
        run['samples'][0]['context']['control']['holding'] = False
        for record in records:
            record.update(held=False, generated=True, holding=False, outcome='TP', stateError=False)
        first = executions.evaluate(cue.convert(run, records,'test'))['rows'][0]
        self.assertEqual(first['checks']['kind'], 'PASS')
        self.assertEqual(first['checks']['action'], 'FAIL')

    def test_bad_exports(self):
        run, records = monitor()
        for samples in [records[:1], records*2, [dict(records[0], generated=True),records[1]],
                        [dict(records[0], decision='unknown'),records[1]]]:
            with self.assertRaises(ValueError):
                cue.convert(run, samples, 'dev')


if __name__ == '__main__':
    unittest.main()
