#!/usr/bin/env python3
"""pedagogy.py - teaching-quality and conciseness gates.

    python3 tools/pedagogy.py content.json --figures figures.json

Every other checker asks "is the document well-formed?". This one asks the two
questions that actually matter for study notes and that syntax cannot answer:

  DOES IT TEACH?   reasons on every step, an analogy where concepts are introduced,
                   figures wired into the prose that discusses them, recall prompts,
                   no dangling cross-references.

  IS IT TIGHT?     study notes that sprawl defeat their purpose. Conciseness is
                   enforced as CEILINGS per section, so quality pressure (more
                   figures, more callouts) cannot quietly inflate the page count.
                   Quality gates set floors, these set ceilings; the document is
                   forced into the band between them. That is the optimisation.

What still cannot be gated: whether an analogy genuinely lands, whether a diagram
teaches the *right* idea (defect #8), whether prose is pleasant. Those stay with the
author; this file narrows the space in which they can silently fail.
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _log import log                                                  # noqa: E402

# Windows consoles and pipes default to cp1252; every tool prints chemistry and
# maths symbols, so force UTF-8 on the standard streams.
for _st in (sys.stdout, sys.stderr):
    if hasattr(_st, 'reconfigure'):
        _st.reconfigure(encoding='utf-8')

NORMALIZED = os.path.join('.study-notes', 'content.normalized.json')
OK, BAD, WARN = [], [], []

# ---- ceilings (conciseness) and floors (teaching), calibrated on the reference:
# reference sections average 934 words; the longest teaching section ~1,900.
WORDS_PER_SECTION_MAX = 2000
WORDS_PER_WEX_MAX = 420          # WE5.1, the longest reference example, is ~380
STEPS_PER_WEX_MAX = 8
ANALOGY_PER_SECTION_MIN = 0.4    # reference: 15 analogies / 18 sections = 0.83
RECALL_HOOK_EVERY = 3            # >=1 reader-action prompt per 3 teaching sections
FIG_LABELS_IN_TEXT_MIN = 2       # >=2 of a figure's labels must appear in caption/nearby prose

RECALL_PAT = re.compile(
    r'\b(redraw|draw it|try (it|this|one)|cover the|before (you )?read on|check for '
    r'yourself|pause|convince yourself|writ(?:e|ing) .{0,25}(?:down|wall)|five-second check|from memory)\b', re.I)


def load(path):
    d = json.load(open(path, encoding='utf-8'))
    if any(isinstance(b, list) for b in d.get('blocks', [])):
        if not os.path.exists(NORMALIZED):
            print('terse form: run build.js first so %s exists' % NORMALIZED,
                  file=sys.stderr)
            sys.exit(2)
        return json.load(open(NORMALIZED, encoding='utf-8'))
    return d


def text_of(b):
    """All human-readable text in one block, recursively."""
    parts = []

    def grab(x):
        if isinstance(x, str):
            parts.append(x)
        elif isinstance(x, list):
            for y in x:
                grab(y)
        elif isinstance(x, dict):
            for k in ('text', 'caption', 'heading', 'given', 'find', 'answer',
                      'title', 'subtitle'):
                if isinstance(x.get(k), str):
                    parts.append(x[k])
            for k in ('runs', 'items', 'lines', 'headers', 'steps', 'blocks'):
                if x.get(k) is not None:
                    grab(x[k])
            for row in (x.get('rows') or []):
                grab(row)
            for v in x.values():
                if isinstance(v, str) and v not in parts and len(v) > 1 and k not in ('t', 'kind', 'id'):
                    pass
    grab(b)
    return ' '.join(parts)


def sections_of(doc):
    """Split top-level blocks into (h1 heading, [blocks]) chunks."""
    secs, cur, head = [], [], None
    for b in doc.get('blocks', []):
        if not isinstance(b, dict):
            continue
        if b['t'] == 'h1':
            if head is not None:
                secs.append((head, cur))
            head, cur = b.get('text', ''), []
        elif head is not None:
            cur.append(b)
    if head is not None:
        secs.append((head, cur))
    return secs


def flat(blocks, out=None):
    out = [] if out is None else out
    for b in blocks or []:
        if isinstance(b, dict):
            out.append(b)
            flat(b.get('blocks'), out)
    return out


def is_teaching(head):
    """Practice/solution/cheat-sheet sections play by different rules."""
    return not re.search(r'practice|solution|cheat|recap|formula (card|reference)',
                         head, re.I)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('content')
    ap.add_argument('--figures')
    a = ap.parse_args()
    doc = load(a.content)
    figspec = (json.load(open(a.figures, encoding='utf-8'))
               if a.figures and os.path.exists(a.figures) else None)

    secs = sections_of(doc)
    teach = [(h, bs) for h, bs in secs if is_teaching(h)]
    full_txt = text_of({'blocks': doc.get('blocks', [])})

    # ---------- conciseness ceilings ----------
    over = []
    for h, bs in secs:
        w = len(text_of({'blocks': bs}).split())
        if w > WORDS_PER_SECTION_MAX:
            over.append('%r: %d words' % (h[:34], w))
    if over:
        BAD.append('section over the %d-word ceiling - split it or tighten it: %s'
                   % (WORDS_PER_SECTION_MAX, '; '.join(over)))
    else:
        sizes = sorted((len(text_of({'blocks': bs}).split()) for _, bs in secs),
                       reverse=True)
        OK.append('conciseness: all %d sections within the %d-word ceiling '
                  '(largest %s)' % (len(secs), WORDS_PER_SECTION_MAX, sizes[:3]))

    wexes = [b for b in flat(doc.get('blocks')) if b.get('t') == 'wex']
    fat = []
    for b in wexes:
        w = len(text_of(b).split())
        if w > WORDS_PER_WEX_MAX or len(b.get('steps', [])) > STEPS_PER_WEX_MAX:
            fat.append('WE%s: %d words, %d steps' % (b.get('n'), w, len(b.get('steps', []))))
    if fat:
        BAD.append('worked example over ceiling (%d words / %d steps) - a bloated '
                   'example hides its own idea: %s'
                   % (WORDS_PER_WEX_MAX, STEPS_PER_WEX_MAX, '; '.join(fat)))
    elif wexes:
        OK.append('%d structured worked examples, all within ceilings' % len(wexes))

    # ---------- teaching floors ----------
    if wexes:
        nowhy = sum(1 for b in wexes for st in b.get('steps', [])
                    if len(((st[1] if isinstance(st, list) else st.get('why')) or '')) < 12)
        if nowhy:
            BAD.append('%d worked-example steps without a reason' % nowhy)
        else:
            OK.append('every worked-example step carries a why')

    if teach:
        analogies = sum(1 for _, bs in teach for b in flat(bs)
                        if b.get('t') == 'callout' and b.get('kind') == 'analogy')
        ratio = analogies / len(teach)
        (OK if ratio >= ANALOGY_PER_SECTION_MIN else BAD).append(
            'analogies: %d across %d teaching sections (%.2f/section, floor %.1f)'
            % (analogies, len(teach), ratio, ANALOGY_PER_SECTION_MIN))

        hooks = len(RECALL_PAT.findall(full_txt))
        need = max(1, len(teach) // RECALL_HOOK_EVERY)
        (OK if hooks >= need else BAD).append(
            'recall prompts (redraw / try it / check for yourself): %d found, '
            '>=%d needed for %d teaching sections' % (hooks, need, len(teach)))

    # ---------- figure-text linkage ----------
    if figspec:
        by_id = {f['id']: f for f in figspec.get('figures', [])}
        blocks = doc.get('blocks', [])
        misses = []
        for i, b in enumerate(blocks):
            if not (isinstance(b, dict) and b.get('t') == 'figure'):
                continue
            f = by_id.get(b.get('id'))
            if not f or f.get('script'):
                continue
            labels = (list(f.get('points', {}).keys())
                      if f.get('labels', 'auto') == 'auto'
                      else [v.get('text', k) for k, v in (f.get('labels') or {}).items()
                            if not v.get('hide')])
            labels = [l for l in labels if l]
            if len(labels) < FIG_LABELS_IN_TEXT_MIN:
                continue
            near = ' '.join(text_of(x) for x in blocks[max(0, i - 2):i + 3])
            found = [l for l in labels
                     if re.search(r'(?<![A-Za-z])%s(?![a-z])' % re.escape(l), near)]
            if len(found) < FIG_LABELS_IN_TEXT_MIN:
                misses.append('%s (labels %s, mentioned: %s)'
                              % (b['id'], ','.join(labels[:6]), ','.join(found) or 'none'))
        if misses:
            BAD.append('figure not wired into its prose - the text around a figure '
                       'must actually discuss its labelled points: %s' % '; '.join(misses))
        else:
            OK.append('every figure is discussed by the prose around it '
                      '(>=%d labels mentioned)' % FIG_LABELS_IN_TEXT_MIN)

    # ---------- cross-reference validity ----------
    have = {m.group(1) for m in re.finditer(r'(\d+)\.\s', ' '.join(
        h for h, _ in secs))} | {h.split('.')[0].strip() for h, _ in secs if '.' in h}
    dangling = sorted({m.group(1) for m in re.finditer(r'Section (\d+)', full_txt)
                       if m.group(1) not in have})
    if dangling:
        WARN.append('cross-references to sections not in this document: %s '
                    '(fine for a single-section build, a defect in a full chapter)'
                    % ', '.join(dangling))
    else:
        OK.append('all section cross-references resolve')

    for m in OK:
        print('  ok   ' + m)
    for m in WARN:
        print('  warn ' + m)
    for m in BAD:
        print('  FAIL ' + m)
    print('\nPEDAGOGY: %d gates, %d failed, %d warnings'
          % (len(OK) + len(BAD), len(BAD), len(WARN)))
    log('pedagogy', 'result', passed=len(OK), failed=len(BAD), detail=BAD[:12])
    sys.exit(1 if BAD else 0)


if __name__ == '__main__':
    main()
