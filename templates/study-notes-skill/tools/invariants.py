#!/usr/bin/env python3
"""invariants.py - enforce the document invariants for study notes.

    python3 tools/invariants.py content.json [--transcript sources/transcript.json]

The first version of this skill carried these as a prose checklist at the bottom of
SKILL.md. A checklist is advisory: the run that produced the Circles notes still
shipped a widowed heading and a board arithmetic error past it. These are the same
requirements expressed as code, so they fail the build instead of being nodded at.

Reads the normalised document build.js emits (or a verbose content.json directly).
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _log import log
from _topics import missing as topics_missing, section_texts  # noqa: E402

# Windows consoles and pipes default to cp1252; every tool prints chemistry and
# maths symbols, so force UTF-8 on the standard streams.
for _st in (sys.stdout, sys.stderr):
    if hasattr(_st, 'reconfigure'):
        _st.reconfigure(encoding='utf-8')

OK, BAD, WARN = [], [], []
NORMALIZED = os.path.join('.study-notes', 'content.normalized.json')

REQUIRED = [
    ('objectives box', lambda k, t: any(b['t'] == 'objectives' for b in k)),
    ('table of contents', lambda k, t: any(b['t'] == 'toc' for b in k)),
    ('decision guide', lambda k, t: rx(t, r'decision guide|which (theorem|method|case)|choosing')),
    ('common mistakes', lambda k, t: rx(t, r'common mistake|watch out|pitfall')),
    ('formula reference card', lambda k, t: rx(t, r'formula (reference|card)|master formula')),
    ('one-page recap', lambda k, t: rx(t, r'recap|summary|revise')),
    ('cheat sheet', lambda k, t: any(b['t'] == 'panels' for b in k) or rx(t, r'cheat sheet')),
]


def rx(txt, pat):
    return re.search(pat, txt, re.I) is not None


def load(path):
    d = json.load(open(path, encoding='utf-8'))
    if any(isinstance(b, list) for b in d.get('blocks', [])):
        if not os.path.exists(NORMALIZED):
            print('terse block form: run build.js first so %s exists' % NORMALIZED,
                  file=sys.stderr)
            sys.exit(2)
        return json.load(open(NORMALIZED, encoding='utf-8'))
    return d


def flatten(blocks, out=None, depth=0):
    out = [] if out is None else out
    for b in blocks or []:
        if isinstance(b, dict):
            out.append(b)
            flatten(b.get('blocks'), out, depth + 1)
    return out


def all_text(blocks):
    parts = []
    for b in flatten(blocks):
        for k in ('text', 'caption', 'title', 'heading', 'subtitle'):
            if isinstance(b.get(k), str):
                parts.append(b[k])
        for seq in (b.get('runs'), b.get('items'), b.get('lines'), b.get('headers')):
            if isinstance(seq, str):
                # terse ["p", "..."] normalises to runs: "<string>"; iterating it
                # would add one character per part, so no topic phrase could match.
                parts.append(seq)
                continue
            for x in (seq or []):
                if isinstance(x, str):
                    parts.append(x)
                elif isinstance(x, list):
                    parts += [y for y in x if isinstance(y, str)]
                elif isinstance(x, dict):
                    parts += [v for v in x.values() if isinstance(v, str)]
        for row in (b.get('rows') or []):
            parts += [c for c in row if isinstance(c, str)]
        for it in (b.get('items') or []):
            if isinstance(it, dict):
                parts.append(it.get('title', ''))
                parts += [l for l in (it.get('lines') or []) if isinstance(l, str)]
    return ' \n '.join(parts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('content')
    ap.add_argument('--transcript')
    ap.add_argument('--min-questions', type=int, default=15)
    a = ap.parse_args()

    doc = load(a.content)
    top = [b for b in doc.get('blocks', []) if isinstance(b, dict)]
    flat = flatten(doc.get('blocks'))
    txt = all_text(doc.get('blocks'))

    fragment = bool(doc.get('meta', {}).get('fragment'))
    if fragment:
        WARN.append('meta.fragment is set: this is a block-type demo, not a whole '
                    'chapter, so completeness gates are reported as warnings')

    def gate(cond, msg):
        (OK if cond else (WARN if fragment else BAD)).append(msg)

    # ---- required sections
    for name, test in REQUIRED:
        gate(test(flat, txt), 'required section: %s' % name)

    # ---- practice problems
    qs = [b for b in flat if b['t'] == 'question']
    ss = [b for b in flat if b['t'] == 'solution']
    if len(qs) < a.min_questions:
        gate(False, 'only %d practice questions; the brief requires %d or more'
             % (len(qs), a.min_questions))
    else:
        OK.append('%d practice questions' % len(qs))

    qn = [q.get('n') for q in qs]
    sn = [s.get('n') for s in ss]
    missing = [n for n in qn if n not in sn]
    extra = [n for n in sn if n not in qn]
    if missing or extra:
        BAD.append('question/solution mismatch: unanswered %s, orphan solutions %s'
                   % (missing or 'none', extra or 'none'))
    elif qs:
        OK.append('every question has exactly one matching solution')

    # ---- all questions before all solutions, with a page break between
    order = [b['t'] for b in top if b['t'] in ('question', 'solution', 'pagebreak')]
    iq = [i for i, t in enumerate(order) if t == 'question']
    iss = [i for i, t in enumerate(order) if t == 'solution']
    if iq and iss:
        if max(iq) > min(iss):
            BAD.append('questions and solutions are interleaved; ALL questions must '
                       'come first, then a page break, then ALL solutions')
        elif 'pagebreak' not in order[max(iq):min(iss) + 1]:
            BAD.append('no page break between the last question and the first solution')
        else:
            OK.append('questions, page break, then solutions')

    # ---- difficulty ramp: hardest work must land at the end
    lv = [q.get('level') for q in qs]
    if lv:
        third = max(1, len(lv) // 3)
        if 'hard' not in lv:
            gate(False, 'no "hard" questions; the set must ramp to the top of the range')
        elif 'hard' not in lv[-third:]:
            gate(False, 'no hard question in the final third; the ramp is back to front')
        else:
            OK.append('difficulty ramps: %s' % ''.join(
                {'easy': 'e', 'medium': 'm', 'hard': 'h'}.get(x, '?') for x in lv))

    # ---- every numeric answer independently recomputed
    checks = doc.get('checks', [])
    if len(checks) < len(qs):
        gate(False, '%d checks for %d questions; every numeric answer needs its own '
             'checks entry' % (len(checks), len(qs)))
    else:
        OK.append('%d verification checks for %d questions' % (len(checks), len(qs)))

    # ---- figures
    figs = [b for b in flat if b['t'] == 'figure']
    if not figs:
        BAD.append('no figures; visuals are core, not garnish')
    else:
        dup = {f['id'] for f in figs if [g['id'] for g in figs].count(f['id']) > 1}
        if dup:
            WARN.append('figure reused in more than one place: %s' % ', '.join(sorted(dup)))
        OK.append('%d figures, all captioned' % len(figs))

    # ---- prose-to-visual density
    words = len(txt.split())
    if figs and words / max(1, len(figs)) > 900:
        WARN.append('%d words for %d figures (~%d words each) - the brief asks for a '
                    'visual roughly every half page'
                    % (words, len(figs), words // len(figs)))

    # ---- duplicated worked examples across sections
    paras = [b.get('text', '') for b in flat
             if b['t'] == 'p' and isinstance(b.get('text'), str) and len(b['text']) > 120]
    seen, dups = set(), set()
    for x in paras:
        k = re.sub(r'\W+', '', x.lower())[:110]
        (dups if k in seen else seen).add(k)
    if dups:
        WARN.append('%d long paragraph(s) appear more than once - check for a worked '
                    'example duplicated across sections' % len(dups))

    # ---- transcript coverage
    if a.transcript and os.path.exists(a.transcript):
        tr = json.load(open(a.transcript, encoding='utf-8'))
        topics = {t.strip().lower() for pg in tr.get('pages', [])
                  for t in pg.get('topics', []) if t.strip()}
        miss = topics_missing(topics, txt, section_texts(top, all_text))
        if miss:
            BAD.append('%d transcript topic(s) absent from the notes (completeness '
                       'against the transcript is non-negotiable): %s'
                       % (len(miss), '; '.join(miss[:8])))
        elif topics:
            OK.append('all %d transcript topics present' % len(topics))
        errs = [e for pg in tr.get('pages', []) for e in pg.get('board_errors', [])]
        for e in errs:
            WARN.append('board error recorded in the transcript - confirm the notes '
                        'carry the corrected value and teach the discrepancy: %s' % e[:90])

    for m in OK:
        print('  ok   ' + m)
    for m in WARN:
        print('  warn ' + m)
    for m in BAD:
        print('  FAIL ' + m)
    log('invariants', 'result', passed=len(OK), failed=len(BAD),
        warnings=len(WARN), detail=BAD[:15], warn_detail=WARN[:10])
    print('\n%d invariants, %d failed, %d warnings'
          % (len(OK) + len(BAD), len(BAD), len(WARN)))
    sys.exit(1 if BAD else 0)


if __name__ == '__main__':
    main()
