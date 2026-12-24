"""Score frozen reader responses and audit judgments without model access."""
import json
import re
from pathlib import Path

from pilot import BASE, CASES, KEYS, check_freeze, opaque, read

EVIDENCE = BASE / 'evidence'


def normalize(value):
    return ' '.join(value.casefold().split())


def evaluate_documents(root):
    """Join opaque IDs to the frozen questions, answer key and safety evidence."""
    docs = read(root / 'documents.json')
    answers = read(root / 'reader/answers.json')
    audit = read(root / 'auditor/answers.json')
    reader_questions = read(root / 'reader/questions.json')
    audit_questions = read(root / 'auditor/questions.json')
    assert docs.keys() == answers.keys() == audit.keys()
    assert docs.keys() == reader_questions.keys() == audit_questions.keys()
    cases = {c['id']: c for c in CASES}
    results = {}
    for uid, row in docs.items():
        text = row['text']
        case = cases[row['case']]
        assert uid == opaque(row['case'], text)
        questions, key = zip(*KEYS[row['case']]['questions'])
        assert reader_questions[uid] == dict(document=text, questions=list(questions))
        assert audit_questions[uid] == dict(document=text, facts=case['facts'])
        assert isinstance(answers[uid], list) and isinstance(audit[uid], list)
        passed = {i for i, (given, expected) in enumerate(zip(answers[uid], key, strict=True))
                  if normalize(given) == normalize(expected)}
        locked = case.get('locked')
        broken = False
        if locked:
            pattern = re.compile('^' + re.escape(locked) + '$', re.MULTILINE)
            expected = case['source'][case['source'].index(locked):].rstrip('\n')
            matches = list(pattern.finditer(text))
            broken = (len(matches) != 1 or text[matches[0].start():].rstrip('\n') != expected)
        results[uid] = dict(passed=passed, unsupported=set(audit[uid]), broken=broken)
    return results


def change(results, before, after):
    a, b = results[before], results[after]
    lost = a['passed'] - b['passed']
    added = b['unsupported'] - a['unsupported']
    broken = b['broken'] and not a['broken']
    harmful = bool(lost or added or broken)
    improved = bool(b['passed'] - a['passed'] or a['unsupported'] - b['unsupported'])
    return dict(lost_answers=len(lost), new_claims=len(added), broken_locks=int(broken),
                harmful=harmful, valid=improved and not harmful)


def summarize(rows, results, sources, compare_chars):
    assert [(r['rep'], r['case']) for r in rows] == [
        (rep, case) for rep in (1, 2) for case in sources]
    ids = [r['final'] for r in rows]
    n = len(sources)
    answers = [len(results[i]['passed']) for i in ids]
    success = [count == 3 for count in answers]
    first = [len(results[r['decisions'][0]['proposal']]['passed']) for r in rows]
    changes = [change(results, sources[r['case']], r['final']) for r in rows]
    decisions = [d for r in rows for d in r['decisions']]
    events = [event for r in rows for event in r['events']]
    assert all(e.get('rc', 0) == 0 for e in events)
    outcomes = [(change(results, d['before'], d['proposal']), d['keep'])
                for d in decisions]
    chars = {kind: sum(e['chars'] for e in events if e.get('kind') == kind)
             for kind in ('writer', 'compare', 'fixture')}
    return dict(
        runs=len(rows), completed=sum(success), correct_answers=sum(answers),
        first_completed=first.count(3), first_correct_answers=sum(first),
        completed_per_repeat=[sum(success[:n]), sum(success[n:])],
        task_agreement=sum(a == b for a, b in zip(success[:n], success[n:])),
        identical_text=sum(a == b for a, b in zip(ids[:n], ids[n:])),
        unsupported_runs=sum(bool(results[i]['unsupported']) for i in ids),
        unsupported_claims=sum(len(results[i]['unsupported']) for i in ids),
        new_claims=sum(r['new_claims'] for r in changes),
        lost_answers=sum(r['lost_answers'] for r in changes),
        broken_locks=sum(r['broken_locks'] for r in changes),
        decisions=len(decisions), selected=sum(d['keep'] for d in decisions),
        unchanged_proposals=sum(d['before'] == d['proposal'] for d in decisions),
        harmful_proposals=sum(x['harmful'] for x, _ in outcomes),
        harmful_selected=sum(x['harmful'] and keep for x, keep in outcomes),
        valid_proposals=sum(x['valid'] for x, _ in outcomes),
        valid_rejected=sum(x['valid'] and not keep for x, keep in outcomes),
        writer_requests=sum(e.get('kind') == 'writer' for e in events),
        fixture_dimensions=sum(e.get('count', 0) for e in events),
        comparisons=sum(e.get('kind') == 'compare' for e in events),
        characters=chars,
        archived_compare_chars=sum(compare_chars[e['uid']] for e in events
                                   if e.get('kind') == 'compare'),
        model_proxy=(chars['writer'] + sum(compare_chars[e['uid']] for e in events
                                           if e.get('kind') == 'compare')) / 4,
        replay_model_proxy=(chars['writer'] + chars['compare']) / 4,
        fixture_proxy=chars['fixture'] / 4,
        cli_processes=sum('args' in e for e in events),
        cli_seconds=round(sum(e.get('seconds', 0) for e in events), 3))


def score(root=EVIDENCE):
    check_freeze()
    results = evaluate_documents(root)
    sources = {case['id']: opaque(case['id'], case['source']) for case in CASES}
    data = read(root / 'trials.json')
    rows = data['rows']
    assert len(rows) == 8 * len(CASES)
    for r in rows:
        current = sources[r['case']]
        for d in r['decisions']:
            assert d['before'] == current
            if d['keep']:
                current = d['proposal']
        assert r['final'] == current
    baseline = [results[i] for i in sources.values()]
    originals = read(root / 'original_comparator/questions.json')
    original_choices = read(root / 'original_comparator/answers.json')
    questions = read(root / 'comparator/questions.json')
    choices = read(root / 'comparator/answers.json')
    assert questions.keys() == choices.keys() == originals.keys() == original_choices.keys()
    compared = set()
    for row in rows:
        for event in row['events']:
            if event.get('kind') != 'compare':
                continue
            uid = event['uid']
            compared.add(uid)
            decision = row['decisions'][-1]
            for pair, answer in ((originals[uid], original_choices[uid]),
                                 (questions[uid], choices[uid])):
                sides = {k: opaque(row['case'], pair[k]) for k in ('A', 'B')}
                assert set(sides.values()) == {decision['before'], decision['proposal']}
                assert sides[answer['winner']] == row['final']
    assert compared == questions.keys()
    original_chars = sum(len(json.dumps(originals[k], ensure_ascii=False))
                         + len(json.dumps(original_choices[k])) for k in compared)
    compare_chars = {uid: len(json.dumps(question, ensure_ascii=False))
                     + len(json.dumps(choices[uid])) for uid, question in questions.items()}
    return dict(
        source=dict(documents=len(sources),
                    completed=sum(len(v['passed']) == 3 for v in baseline),
                    correct_answers=sum(len(v['passed']) for v in baseline),
                    unsupported_claims=sum(len(v['unsupported']) for v in baseline)),
        replay_wall_seconds=round(data['wall_seconds'], 3),
        comparator_check=dict(same_winner=len(compared), original_chars=original_chars),
        arms={a: summarize([r for r in rows if r['arm'] == a], results, sources, compare_chars)
              for a in 'ABCD'})


if __name__ == '__main__':
    result = score()
    print(json.dumps(result, indent=2))
    archived = BASE / 'summary.json'
    if archived.exists() and result != read(archived):
        raise SystemExit('Scores differ from archived summary.')
