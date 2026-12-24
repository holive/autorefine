"""Shared Markdown checks and judge inputs. All CLI paths validate rule syntax."""
import json
import math
import re
import sys
from pathlib import Path

from phase1.judge_protocol import (
    calibration_path, digest, load_validated_prompt, prompt_body,
    read_utf8, receipt_path, render_prompt,
)


def read(path):
    return read_utf8(Path(path))


def headings(text):
    """Yield ATX heading, level and start offset outside backtick/tilde fences."""
    fence = ''
    for match in re.finditer(r'^(.*)$', text, re.M):
        line = match[1].rstrip('\r')
        if fence:
            if re.fullmatch(r' {0,3}' + fence[0] + '{' + str(len(fence)) + r',}\s*', line):
                fence = ''
            continue
        start = re.match(r' {0,3}(`{3,}|~{3,})', line)
        if start:
            fence = start[1]
            continue
        heading = re.match(r' {0,3}(#{1,6})[ \t]+', line)
        if heading:
            yield re.sub(r'\s+#+$', '', line.strip()), len(heading[1]), match.start()


def sections(text):
    entries = list(headings(text))
    for i, (name, level, start) in enumerate(entries):
        end = next((pos for _, n, pos in entries[i+1:] if n <= level), len(text))
        yield name, text[start:end]


def extract_constrained_sections(artifact_text, constraint_headings, *, exact=False):
    """Protect nested subsections and fail closed on absent or ambiguous headings."""
    found = {}
    for heading, body in sections(artifact_text):
        if heading in constraint_headings:
            if heading in found:
                raise ValueError(f'Duplicate frozen heading: {heading}')
            found[heading] = body if exact else body.strip()
    return found


def hash_sections(sections):
    return {h: digest(c) for h, c in sections.items()}


def parse_improve_md(improve_path):
    text = re.sub(r'<!--.*?-->', '', read(improve_path), flags=re.S)
    fields = {}
    for name, block in sections(text):
        if name.startswith('## '):
            if name in fields:
                raise ValueError(f'Duplicate project field: {name}')
            fields[name] = block.partition('\n')[2].strip()
    frozen = []
    for line in fields.get('## Hard constraints', '').splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"""-\s+(["']?)(#{1,6} .+?)\1""", line.strip())
        if not match or match[2] in frozen:
            raise ValueError(f'Expected a unique frozen heading like - "## Legal": {line}')
        frozen.append(match[2])
    return {
        'what_is_being_improved': fields.get('## What is being improved', ''),
        'what_good_looks_like': fields.get('## What "good" looks like', ''),
        'hard_constraints': frozen,
        'end_to_end_question': fields.get('## End-to-end question', ''),
        'adversarial_persona': fields.get('## Adversarial persona', fields.get('## Adversarial persona (optional)', '')),
    }


def parse_dimensions_md(dimensions_path):
    config = {'cheap_checks': [], 'dimensions': []}
    if not dimensions_path.is_file():
        return config
    seen = set()
    group = None
    for heading, block in sections(read(dimensions_path)):
        if heading.startswith(('## ', '# ')):
            group = heading
        if not heading.startswith('### '):
            continue
        name = heading[4:].strip()
        if not re.fullmatch(r'\w+', name) or name in seen:
            raise ValueError(f'Invalid or duplicate check name: {name}')
        seen.add(name)
        if group == '## LLM Judge Dimensions':
            config['dimensions'].append(name)
        elif group == '## Cheap Checks':
            if re.search(r'^- Rule:[^\n]*\n(?!- Implementation:|\s*$).+', block, re.M):
                raise ValueError(f'Expected a single-line rule for {name}')
            rules = re.findall(r'^- Rule:[ \t]*(.+)$', block, re.M)
            if len(rules) != 1:
                raise ValueError(f'Expected one - Rule: line for {name}')
            rule = rules[0].strip()
            evaluate('', rule)  # Never treat an unknown CLI check as a pass.
            config['cheap_checks'].append({'name': name, 'rule': rule})
        else:
            raise ValueError(f'Unknown dimensions group: {group}')
    return config


def table_rows(section):
    lines = [line.strip() for line in section.splitlines()]
    for i, line in enumerate(lines):
        if i and lines[i-1].startswith('|') and re.fullmatch(r'\|(?:\s*:?-+:?\s*\|)+', line):
            count = 0
            for row in lines[i+1:]:
                if not row.startswith('|') or row.count('|') != line.count('|'):
                    break
                count += 1
            return count
    return 0


def evaluate(text, rule):
    rule = rule.casefold()
    if m := re.fullmatch(r'word count\s*(>=|<=)\s*(\d+)', rule):
        return len(text.split()) >= int(m[2]) if m[1] == '>=' else len(text.split()) <= int(m[2])
    if re.fullmatch(r'(?:search for|must mention) "[^"]+"(?: or "[^"]+")*', rule):
        return any(term in text.casefold() for term in re.findall(r'"([^"]+)"', rule))
    heading = re.fullmatch(r"""(?:section heading|section|heading) (["'])(.+)\1(?: exists)?""", rule)
    rows = re.fullmatch(r"""count rows in (["'])(.+)\1\s*>=\s*(\d+)""", rule)
    if heading or rows:
        name = (heading or rows)[2]
        matches = [block for title, block in sections(text)
                   if name in (title.casefold(), title.lstrip('#').strip().casefold())]
        return len(matches) == 1 and (bool(heading) or table_rows(matches[0]) >= int(rows[3]))
    raise ValueError(f'Unsupported cheap check: {rule}')


def run_cheap_checks(artifact_text, cheap_checks, *, strict=False):
    results = {}
    for check in cheap_checks:
        rule = check.get('rule', check.get('description', ''))
        try:
            passed = evaluate(artifact_text, rule)
        except ValueError:
            if strict:
                raise
            passed = True  # Compatibility for old direct callers only.
        results[check['name']] = 'PASS' if passed else 'FAIL'
    return results


def parse_judge_frontmatter(judge_path):
    content = read(judge_path)
    meta = {'dimension': judge_path.stem, 'tpr': 0.95, 'tnr': 0.95, 'weight': 1.0}
    if content.splitlines()[:1] != ['---']:
        return meta
    seen = set()
    for line in content.splitlines()[1:]:
        if line.strip() == '---':
            return meta
        key, _, value = line.partition(':')
        key = key.strip().removeprefix('test_')
        if key in meta:
            if key in seen:
                raise ValueError(f'Duplicate metadata: {key}')
            seen.add(key)
            meta[key] = value.strip() if key == 'dimension' else float(value)
    raise ValueError(f'Unterminated frontmatter: {judge_path}')


def judge_inputs(judge_dir, dims_config, context_path, *, dimensions_path, mode='legacy'):
    """Only the legacy CLI accepts manually specified validation rates."""
    context = read(context_path) if context_path else ''
    judges = {}
    inputs = []
    for path in sorted(judge_dir.glob('*.md')):
        meta = parse_judge_frontmatter(path)
        dim = path.stem
        if meta['dimension'] != dim or not math.isfinite(meta['weight']) or meta['weight'] <= 0:
            raise ValueError(f'Invalid dimension or weight: {path}')
        prompt = prompt_body(read(path))
        receipt = receipt_path(path)
        managed = (receipt.exists() or calibration_path(path).exists() or (judge_dir / f'{dim}_split_meta.json').exists()
                   or prompt.startswith('# Judge:'))
        if mode == 'strict' or (managed and mode == 'legacy'):
            prompt, _ = load_validated_prompt(path, context, dimensions_path)
        elif mode == 'legacy':
            header = read(path).split('---', 2)
            if len(header) < 3 or not all(
                re.search(rf'^test_{k}:', header[1], re.M) and 0.8 <= meta[k] <= 1
                for k in ('tpr', 'tnr')
            ):
                raise ValueError(f'No validation record for {dim}')
            print(f'Legacy manual metrics for {dim} are unverified.', file=sys.stderr)
        if not prompt.strip() or prompt.count('{TEXT}') > 1:
            raise ValueError(f'Invalid judge prompt: {path}')
        judges[dim] = (prompt, meta['weight'])
        inputs.append([read(path), read(receipt) if receipt.is_file() else None])
    if not judges or sorted(judges) != sorted(dims_config['dimensions']):
        raise ValueError('Provide one judge file per configured dimension')
    fingerprint = digest(json.dumps([judges, inputs, context, dims_config], sort_keys=True))
    return judges, context, fingerprint


def build_requests(judges, context, artifact):
    return [{'dimension': dim, 'prompt': render_prompt(body, artifact, context)}
            for dim, (body, _) in judges.items()]
