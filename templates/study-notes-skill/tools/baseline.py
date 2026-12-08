#!/usr/bin/env python3
"""baseline.py - quality regression gate against the approved reference build.

    python3 tools/baseline.py Notes.docx --content content.json --figures figures.json

The reference is Circles_Class9_Study_Notes.docx: the build approved for accuracy,
diagram clarity, content organisation, presentation and worked-example quality. Every
threshold in quality/baseline.json was measured from that artifact.

This exists because token optimisation and self-learning both push in the direction
of less: fewer figures, shorter prose, fewer checks. Each of those individually looks
like an efficiency win and collectively they are how a document gets worse. This gate
makes quality non-negotiable - it must pass before a build ships, and before any
self-learning change to the skill is accepted.

Ratios are checked always. Absolute floors apply once the document is full-chapter
length, so a deliberately short chapter is not failed for being short.
"""
import argparse
import json
import os
import re
import sys
import zipfile
from xml.dom.minidom import parseString

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _log import log                                                  # noqa: E402
from _topics import missing as topics_missing, section_texts           # noqa: E402
from invariants import all_text                                       # noqa: E402

# Windows consoles and pipes default to cp1252; every tool prints chemistry and
# maths symbols, so force UTF-8 on the standard streams.
for _st in (sys.stdout, sys.stderr):
    if hasattr(_st, 'reconfigure'):
        _st.reconfigure(encoding='utf-8')

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NORMALIZED = os.path.join('.study-notes', 'content.normalized.json')
SLASH_OK = re.compile(r'(and/or|https?://|km/h|m/s|Minor / major)')
OK, BAD, WARN = [], [], []


def gate(cond, msg):
    (OK if cond else BAD).append(msg)


def load_content(path):
    d = json.load(open(path, encoding='utf-8'))
    if any(isinstance(b, list) for b in d.get('blocks', [])):
        if not os.path.exists(NORMALIZED):
            print('terse block form: run build.js first', file=sys.stderr)
            sys.exit(2)
        return json.load(open(NORMALIZED, encoding='utf-8'))
    return d


def flat(blocks, out=None):
    out = [] if out is None else out
    for b in blocks or []:
        if isinstance(b, dict):
            out.append(b)
            flat(b.get('blocks'), out)
    return out


def annotations(figspec):
    """Annotation count per figure - what made the reference diagrams readable."""
    if not figspec:
        return None
    tot = n = 0
    for f in figspec.get('figures', []):
        if f.get('script'):
            continue                     # bespoke figure, cannot be counted
        n += 1
        labels = f.get('labels', 'auto')
        tot += len(f.get('points', {})) if labels == 'auto' else len(labels or {})
        tot += len(f.get('callouts', [])) + len(f.get('notes', []))
        tot += sum(1 for d in f.get('draw', [])
                   if any(k in d for k in ('right', 'tick', 'angle')))
    return (tot / n) if n else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('docx')
    ap.add_argument('--content', required=True)
    ap.add_argument('--figures')
    ap.add_argument('--transcript')
    ap.add_argument('--baseline', default=os.path.join(HERE, 'quality', 'baseline.json'))
    a = ap.parse_args()

    B = json.load(open(a.baseline, encoding='utf-8'))
    G = B['density_gates']
    COV = B['coverage_gates']
    REQ = B['brief_requirements']
    ref = B['reference']
    doc = load_content(a.content)
    fragment = bool(doc.get('meta', {}).get('fragment'))

    def scope_gate(cond, msg):
        """Scope-dependent gates (how much of a chapter is here).

        Density gates stay hard even for a fragment - a fragment with thin diagrams
        or unreadable prose is still bad. But a fragment cannot be judged for scope,
        so those are reported and not failed.
        """
        if cond:
            OK.append(msg)
        elif fragment:
            WARN.append(msg + '  [fragment: not failed]')
        else:
            BAD.append(msg)
    figspec = json.load(open(a.figures, encoding='utf-8')) if a.figures and os.path.exists(a.figures) else None

    z = zipfile.ZipFile(a.docx)
    rawxml = z.read('word/document.xml').decode('utf8', 'replace')
    dom = parseString(z.read('word/document.xml'))
    txt = ' '.join(n.firstChild.data for n in dom.getElementsByTagName('w:t')
                   if n.firstChild)
    words = len(txt.split())
    blocks = flat(doc.get('blocks'))
    figs = [b for b in blocks if b['t'] == 'figure']
    qs = [b for b in blocks if b['t'] == 'question']
    checks = doc.get('checks', [])
    wex = rawxml.count('WORKED EXAMPLE')
    kinds = {b.get('kind') for b in blocks if b['t'] == 'callout'}
    if any(b['t'] == 'wex' for b in blocks):
        kinds.add('example')          # wex renders through the example callout

    secs = [b for b in blocks if b['t'] == 'h1']
    sents = [s for s in re.split(r'(?<=[.!?])\s+', txt) if len(s.split()) > 2]
    avg_sent = (sum(len(s.split()) for s in sents) / len(sents)) if sents else 0

    # ---------------- ratio gates (always) ----------------
    if figs:
        wpf = words / len(figs)
        gate(wpf <= G['words_per_figure_max'],
             'visual density: %.0f words per figure (reference %.0f, limit %d)'
             % (wpf, ref['words_per_figure'], G['words_per_figure_max']))
    else:
        BAD.append('no figures at all; the reference build had %d' % ref['figures'])

    if secs:
        fps = len(figs) / len(secs)
        scope_gate(fps >= G['figures_per_section_min'],
             'figure coverage: %.2f figures per section over %d sections '
             '(reference %.2f, floor %.2f)'
             % (fps, len(secs), ref['figures_per_section'], G['figures_per_section_min']))

    apf = annotations(figspec)
    if apf is not None:
        gate(apf >= G['annotations_per_figure_min'],
             'diagram annotation: %.1f per figure (reference %.1f, floor %.1f)'
             % (apf, ref['figure_annotations_per_figure'], G['annotations_per_figure_min']))
    elif figspec is None:
        WARN.append('no figures.json given - diagram annotation density unchecked')

    gate(avg_sent <= G['avg_sentence_words_max'],
         'readability: %.1f words per sentence (reference %.1f, limit %.0f)'
         % (avg_sent, ref['avg_sentence_words'], G['avg_sentence_words_max']))

    gate(len(kinds) >= G['callout_kinds_min'],
         'teaching devices: %d of 5 callout kinds used (reference 5, floor %d)%s'
         % (len(kinds), G['callout_kinds_min'],
            '' if len(kinds) >= 5 else ' - missing: %s'
            % ', '.join(sorted({'analogy', 'key', 'example', 'pitfall', 'note'} - kinds))))

    answers = len(qs) + wex
    if answers:
        gate(len(checks) / answers >= G['checks_per_numeric_answer_min'],
             'verification: %d checks for %d numeric answers (reference %d for %d)'
             % (len(checks), answers, ref['verification_checks'],
                ref['practice_questions'] + ref['notes_worked_examples']))

    # A division is written tight ("L/2"); a separator is spaced ("Minor / major
    # arc"). Requiring non-space on BOTH sides removes a whole false-positive class -
    # w:t runs split text, so a spaced separator otherwise arrives as a lone "/".
    slashes = [m.group(0) for m in re.finditer(r'\S{0,12}(?<=\S)/(?=\S)\S{0,12}', txt)
               if not SLASH_OK.search(m.group(0))]
    gate(len(slashes) <= G['inline_slashes_max'],
         'stacked fractions: %d inline-slash divisions%s'
         % (len(slashes), '' if not slashes else ' -> ' + ', '.join(slashes[:5])))
    gate(rawxml.count('<m:f>') >= G['omml_fractions_min'],
         'OMML fractions present: %d (reference %d)'
         % (rawxml.count('<m:f>'), ref['omml_fractions']))

    # -------- coverage: the SOURCE sets the scope, not a fixed target --------
    tpath = a.transcript or os.path.join('sources', 'transcript.json')
    if os.path.exists(tpath):
        tr = json.load(open(tpath, encoding='utf-8'))
        pages = tr.get('pages', [])
        topics = {t.strip().lower() for pg in pages for t in pg.get('topics', []) if t.strip()}
        miss = set(topics_missing(topics, txt, section_texts(
            [b for b in doc.get('blocks', []) if isinstance(b, dict)], all_text)))
        covered = [t for t in topics if t not in miss]
        if topics:
            frac = len(covered) / len(topics)
            gate(frac >= COV['source_topics_covered_min'],
                 'source coverage: %d of %d transcript topics present%s'
                 % (len(covered), len(topics), '' if frac >= 1 else ' - MISSING: %s'
                    % '; '.join(sorted(set(topics) - set(covered))[:6])))
        src_we = sum(len(pg.get('worked_examples', [])) for pg in pages)
        if src_we:
            scope_gate(wex >= src_we,
                 'worked examples: %d in the notes for %d in the source (reference '
                 'reproduced %.2fx)' % (wex, src_we, ref['worked_example_ratio']))
    else:
        WARN.append('no sources/transcript.json - source-coverage gates skipped. '
                    'Scope cannot be judged without knowing what the source covered.')

    scope_gate(len(qs) >= REQ['practice_questions_min'],
         'practice problems: %d (the brief requires %d or more)'
         % (len(qs), REQ['practice_questions_min']))

    if fragment:
        WARN.insert(0, 'meta.fragment is set: this is a block-type demo, not a whole '
                       'chapter. Density gates still apply; scope gates do not.')
    for m in OK:
        print('  ok   ' + m)
    for m in WARN:
        print('  warn ' + m)
    for m in BAD:
        print('  FAIL ' + m)
    print('\nBASELINE: %d gates, %d failed, %d warnings  (reference: %s)'
          % (len(OK) + len(BAD), len(BAD), len(WARN), ref['document']))
    if BAD:
        print('This build is BELOW the approved reference quality. Do not ship it, and '
              'do not accept any skill change that produced it.')
    log('baseline', 'result', passed=len(OK), failed=len(BAD),
        warnings=len(WARN), detail=BAD[:15], words=words, figures=len(figs))
    sys.exit(1 if BAD else 0)


if __name__ == '__main__':
    main()
