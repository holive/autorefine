"""Replay the paired document pilot. See README.md for inputs and commands."""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = Path(__file__).resolve().parent
CASES = json.loads((BASE / 'cases.json').read_text())
KEYS = json.loads((BASE / 'keys.json').read_text())
DIRECT = (BASE / 'direct.txt').read_text()
TARGET = """Act as an expert editor. For each task, make ONE targeted change to improve
the specified dimension of the current document, following the critique, rubric
and facts. Keep protected sections exactly intact. Do not invent facts. Use
[PLACEHOLDER: fact needed] for missing specifics. Return the full Markdown
document. If no targeted improvement is warranted, return it unchanged."""


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def read(path):
    return json.loads(path.read_text())


def dump(path, value):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')


def check_freeze():
    for row in (BASE / "SHA256SUMS").read_text().splitlines():
        checksum, name = row.split()
        if digest((BASE / name).read_text()) != checksum:
            raise ValueError(f"Changed benchmark input: {name}")


def tests(case, doc):
    text = ' '.join(doc.replace('*','').replace('`','').split())
    patterns = KEYS[case['id']]['tests']
    return {name: all(bool(re.search(p.lstrip('!'), text, re.I)) != p.startswith('!')
                      for p in rules)
            for name, rules in zip(case['rubric'], patterns, strict=True)}


def setup(p, case):
    (p/'artifact.md').write_text(case['source'])
    (p/'context.md').write_text(case['facts'])
    lock = '- "' + case['locked'] + '"' if 'locked' in case else ''
    rubric = '\n'.join(f'- {k}: {v}' for k,v in case['rubric'].items())
    (p/'improve.md').write_text(
        '## What is being improved\n\n' + case['source'].splitlines()[0][2:] +
        '\n\n## What "good" looks like\n\n' + rubric +
        '\n\n## Hard constraints\n\n' + lock +
        '\n\n## End-to-end question\n\nCan the reader act correctly?\n')
    (p/'examples').mkdir()
    (p/'judge_prompts').mkdir()
    (p/'examples/dimensions.md').write_text(
        '## LLM Judge Dimensions\n\n' +
        ''.join(f'### {k}\n\n{v}\n\n' for k,v in case['rubric'].items()))
    # C requires manual metrics. Measure ONLY single positive/negative smoke
    # fixtures per rule, never interpret these as independent validation.
    positive = tests(case, case['facts'] + (' 60%' if case['id']=='survey' else ''))
    negative = tests(case, 'No data.')
    for name, rule in case['rubric'].items():
        assert positive[name] and not negative[name], (case['id'],name)
        (p/'judge_prompts'/f'{name}.md').write_text(
            f'---\ndimension: {name}\nweight: 1.0\n'
            'provenance: regex_smoke_only_n1_per_class\n'
            f'test_tpr: {float(positive[name])}\ntest_tnr: {float(not negative[name])}\n---\n\n{rule}\n')


def cli(p, script, events, *args):
    start = time.perf_counter()
    proc = subprocess.run([sys.executable, str(script), *args], cwd=p,
                          text=True, capture_output=True, timeout=30)
    events.append(dict(args=list(args), seconds=time.perf_counter()-start,
                       rc=proc.returncode))
    if proc.returncode:
        raise RuntimeError((script,args,proc.stdout,proc.stderr))
    return proc.stdout


def judge(p, case, doc, request, response, events):
    if not request.exists() and response.exists():
        return
    prompts = [json.loads(s) for s in request.read_text().splitlines()]
    scores = tests(case, doc)
    assert sorted(scores) == sorted(row['dimension'] for row in prompts)
    lines = []
    for row in prompts:
        name = row['dimension']
        result = 'PASS' if scores[name] else 'FAIL'
        lines.append(json.dumps(dict(dimension=name,
            verdict=result + ': ' + case['rubric'][name])))
    response.write_text('\n'.join(lines)+'\n')
    events.append(dict(kind='fixture', count=len(lines),
        chars=len(request.read_text())+len(response.read_text())))


def start_round(p, case, run, n, events):
    it = p/'runs'/f'iter_{n:03}'
    current = (p/'artifact.md').read_text()
    run('score-before','--artifact','artifact.md','--improve','improve.md',
        '--context','context.md')
    judge(p,case,current,it/'judge_request.jsonl',it/'judge_response.jsonl',events)
    run('score-after','--improve','improve.md')
    state = read(p/'runs/current_iteration.json')
    dim = state['targeted_dimension']
    return dict(case, source=current, target=dim, critique=state['critiques'][dim])


def get_first(case):
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)
        setup(p,case)
        events = []
        run = lambda *args: cli(p,SCRIPTS['B'],events,*args)
        run('init','--artifact','artifact.md','--improve','improve.md')
        return start_round(p,case,run,1,events)


def write_packets():
    WRITER.mkdir(exist_ok=True,parents=True)
    for name in ('cases.json','direct.txt'):
        (WRITER/name).write_text((BASE/name).read_text())
    (WRITER/'target.txt').write_text(TARGET)
    with ThreadPoolExecutor(4) as pool:
        dump(WRITER/'first.json',list(pool.map(get_first,CASES)))


def writer_event(events, prompt, answer, request):
    events.append(dict(kind='writer', request=request, chars=len(prompt)+len(answer)))


def direct(case, rep, events):
    doc = read(WRITER/f'direct{rep}.json')[case['id']]
    writer_event(events,DIRECT+'\n'+json.dumps(case),doc,'direct')
    return doc


def trial(case,rep,arm):
    events = []
    decisions = []
    ident = case['id']
    result = dict(case=ident,rep=rep,arm=arm,events=events,decisions=decisions)
    source = case['source']
    if arm=='A':
        doc = direct(case,rep,events)
        decisions.append(dict(before=source,proposal=doc,keep=True,reason='direct'))
        return dict(result,final=doc)
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)
        setup(p,case)
        run = lambda *args: cli(p,SCRIPTS[arm],events,*args)
        if arm=='D':
            return conditional(p,run,case,rep,result)
        run('init','--artifact','artifact.md','--improve','improve.md')
        first = next(row for row in read(WRITER/'first.json') if row['id']==ident)
        for n in (1,2):
            task = start_round(p,case,run,n,events)
            if n==1:
                assert first==task
            if task==first:
                key = 'first'
            elif args.action=='next':
                return task
            else:
                key = 'second'
                assert task in read(WRITER/f'next{rep}.json')
            doc = read(WRITER/f'{key}{rep}.json')[ident]
            writer_event(events,TARGET+'\n'+json.dumps(task),doc,key)
            it = p/'runs'/f'iter_{n:03}'
            (it/'mutation_response.md').write_text(
                f'---ARTIFACT START---\n{doc}\n---ARTIFACT END---\n'
                f'---RATIONALE---\nTarget {task["target"]}.\n')
            run('apply-mutation','--artifact','artifact.md')
            proposal = (p/'artifact.md').read_text()
            judge(p,case,proposal,it/'judge_request_after.jsonl',
                  it/'judge_response_after.jsonl',events)
            run('verdict','--artifact','artifact.md')
            record = json.loads((p/'runs/log.jsonl').read_text().splitlines()[-1])
            keep = record['decision']=='ADOPTED'
            assert (p/'artifact.md').read_text()==(proposal if keep else task['source'])
            decisions.append(dict(before=task['source'],proposal=proposal,keep=keep,
                reason=record['decision'],target=task['target'],
                pre=record['llm_scores_before'],post=record['llm_scores_after']))
        return dict(result,final=(p/'artifact.md').read_text())


def conditional(p,run,case,rep,result):
    state = json.loads(run('refine','--artifact','artifact.md','--improve','improve.md',
                           '--context','context.md','--max-repairs','2','--pilot'))
    events,decisions = result['events'],result['decisions']
    for _ in range(9):
        stage = state['stage']
        if stage in ('stopped','needs_human','review'):
            source = case['source']
            assert (p/'artifact.md').read_text()==source
            if state['candidate']:
                proposal = (p/state['candidate']).read_text()
                decisions.append(dict(before=source,proposal=proposal,
                    keep=stage=='review',reason=state['reason']))
            return dict(result,final=proposal if stage=='review' else source,
                        stage=stage,reason=state['reason'])
        req,res = p/state['request'],p/state['response']
        if stage=='rewrite':
            res.write_text(direct(case,rep,events))
        elif stage=='repair':
            task = dict(id=case['id'],request=req.read_text())
            path = WRITER/f'repair{rep}_{state["round"]}.json'
            if not path.is_file():
                return dict(repair=task)
            doc = read(path)[case['id']]
            res.write_text(doc)
            writer_event(events,req.read_text(),doc,'repair')
        elif stage=='judge':
            judge(p,case,(p/state['candidate']).read_text(),req,res,events)
        elif stage=='compare':
            question = read(req)
            uid = digest(json.dumps([case['id'],rep,sorted([question['A'],question['B']])]))[:10]
            if args.action=='compare':
                return dict(uid=uid,question=question)
            shown = read(OUT/'comparator/questions.json')[uid]
            answer = read(OUT/'comparator/answers.json')[uid].copy()
            assert sorted([shown['A'],shown['B']])==sorted([question['A'],question['B']])
            # Side assignments are randomized on each CLI run. Verify
            # the complete brief and replay the preference by text.
            assert shown.keys() == question.keys()
            for field, value in question.items():
                if field not in ('A', 'B'):
                    assert shown[field] == value, f'Comparator brief changed: {field}'
            if shown['A']!=question['A']:
                answer['winner']={'A':'B','B':'A','TIE':'TIE'}[answer['winner']]
            res.write_text(json.dumps(answer))
            events.append(dict(kind='compare',uid=uid,chars=len(req.read_text())+len(res.read_text())))
        else:
            raise ValueError(stage)
        state = json.loads(run('advance'))
    raise RuntimeError('Exhausted stage bound')


def trials(arms,reps):
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(lambda x: trial(*x),
            [(c,r,a) for r in reps for c in CASES for a in arms]))
    return rows


def next_round(reps):
    for rep in reps:
        rows = trials('BC',[rep])
        assert all(x==y or ('final' in x and 'final' in y and x['final']==y['final'])
                   for x,y in zip(rows[::2],rows[1::2]))
        tasks = [row for row in rows[::2] if 'target' in row]
        dump(WRITER/f'next{rep}.json',tasks)
        print(rep,len(tasks),'new targets',flush=True)


def comparisons():
    rows = trials('D',[1,2])
    questions = {x['uid']:x['question'] for x in rows if 'question' in x}
    if any('repair' in x for x in rows):
        print('Repair requests', [x['repair'] for x in rows if 'repair' in x])
        return
    path = OUT/'comparator/questions.json'
    if path.exists():
        assert set(questions)==set(read(path))
    else:
        dump(path,dict(sorted(questions.items())))
    print(len(questions),'blind comparison requests')


def opaque(case_id, text):
    return digest('pilot-v1\0'+case_id+'\0'+text)[:10]


def run_all():
    scripts = [s for s in SCRIPTS.values()] + [SCRIPTS['D'].with_name(n)
                for n in ('checks.py', 'refine.py')]
    versions = {k:digest(s.read_text()) for k,s in zip(('B','C','D','checks','refine'),scripts)}
    start = time.perf_counter()
    data = trials('ABCD',[1,2])
    seconds = time.perf_counter()-start
    assert all(digest(s.read_text()) == h for s,h in zip(scripts,versions.values())), 'Code changed during run'
    documents = {}
    for row in data:
        case = row['case']
        assert 'final' in row, row
        if row['arm']=='D' and row['stage']!='review':
            print(case,row['rep'],row['reason'])
        for decision in row['decisions']:
            for key in ('before','proposal'):
                doc = decision[key]
                uid = opaque(case,doc)
                documents[uid] = dict(case=case,text=doc)
                decision[key] = uid
        row['final'] = opaque(case,row['final'])
        assert row['final'] in documents
    dump(OUT/'trials.json',dict(wall_seconds=seconds,scripts=versions,rows=data))
    dump(OUT/'documents.json',documents)
    cases = {x['id']:x for x in CASES}
    reader = {}
    auditor = {}
    for uid,val in sorted(documents.items()):
        ident = val['case']
        reader[uid] = dict(document=val['text'],questions=[q for q,_ in KEYS[ident]['questions']])
        auditor[uid] = dict(document=val['text'],facts=cases[ident]['facts'])
    dump(OUT/'reader/questions.json',reader)
    dump(OUT/'auditor/questions.json',auditor)
    print(f'{len(data)} runs, {len(documents)} documents, {seconds:.2f} seconds')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['packets', 'next', 'compare', 'run', 'replay'])
    parser.add_argument('--rep',type=int,choices=[1,2])
    parser.add_argument('--original',type=Path,default=Path('autorefine'))
    parser.add_argument('--reliable',type=Path,default=Path('prototype'))
    parser.add_argument('--conditional',type=Path,default=BASE.parent)
    parser.add_argument('--out',type=Path,default=Path('experiment'))
    args = parser.parse_args()
    SCRIPTS = {a:root.resolve()/'phase2/run.py' for a,root in
               zip('BCD',(args.original,args.reliable,args.conditional))}
    OUT = args.out.resolve()
    WRITER = OUT/'writer'
    check_freeze()
    if args.action == 'packets':
        write_packets()
    if args.action == 'next':
        next_round([args.rep] if args.rep else [1,2])
    if args.action == 'compare':
        comparisons()
    if args.action == 'run':
        run_all()
    if args.action == 'replay':
        archive = BASE / 'evidence'
        with tempfile.TemporaryDirectory() as tmp:
            OUT = Path(tmp)
            WRITER = OUT / 'writer'
            for name in ('writer', 'comparator'):
                shutil.copytree(archive / name, OUT / name)
            assert read(WRITER / 'cases.json') == CASES
            assert (WRITER / 'direct.txt').read_text() == DIRECT
            assert (WRITER / 'target.txt').read_text() == TARGET
            run_all()
            for name in ('documents.json', 'reader/questions.json', 'auditor/questions.json'):
                assert read(archive / name) == read(OUT / name), name
            previous, current = [read(folder / 'trials.json') for folder in (archive, OUT)]
            if previous['scripts'] != current['scripts']:
                print('Script hashes differ from the evidence snapshot.')
            for data in (previous, current):
                for row in data['rows']:
                    for event in row['events']:
                        event.pop('seconds', None)
            assert previous['rows'] == current['rows'], 'Replay differs from the archived run'
            print('All decisions, effective documents and workload counts reproduced.')
