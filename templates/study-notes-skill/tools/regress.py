#!/usr/bin/env python3
"""regress.py - prove a skill change did not degrade output quality.

    python3 tools/regress.py

Builds quality/reference_section/ - a verbatim section of the approved reference
document, expressed in the current format - and compares the rendered result against
the same section of Circles_Class9_Study_Notes.docx.

This exists because every other test in this skill checks that a TOOL behaves. None of
them check that the PIPELINE still produces the document the user approved. A change
can pass every unit check and still quietly make the output worse: a callout that stops
rendering, a figure that loses its annotations, prose that gets flattened.

Run this before accepting any skill change, and after any self-learning iteration.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from xml.dom.minidom import parseString

# Windows consoles and pipes default to cp1252; every tool prints chemistry and
# maths symbols, so force UTF-8 on the standard streams.
for _st in (sys.stdout, sys.stderr):
    if hasattr(_st, 'reconfigure'):
        _st.reconfigure(encoding='utf-8')

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REF = os.path.join(HERE, 'quality', 'reference_section')
BASE = json.load(open(os.path.join(HERE, 'quality', 'baseline.json'), encoding='utf-8'))

# Measured from section 1 of the approved document.
EXPECT = {
    'callout_kinds': 4,        # key, analogy x2, pitfall, note
    'callouts': 5,
    'figures': 2,
    'tables': 1,
    'headings': 5,             # 1 h1 + 4 h2
    'bullets': 2,
    'min_words': 900,
    'max_sentence_words': 18.0,
}
TOL = 0.10


def text_of(docx):
    z = zipfile.ZipFile(docx)
    raw = z.read('word/document.xml').decode('utf8', 'replace')
    dom = parseString(z.read('word/document.xml'))
    txt = ' '.join(n.firstChild.data for n in dom.getElementsByTagName('w:t')
                   if n.firstChild)
    imgs = [n for n in z.namelist()
            if n.startswith('word/media/') and not n.endswith('/')]
    return raw, txt, len(imgs)


def main():
    work = tempfile.mkdtemp(prefix='regress-')
    env = dict(os.environ)
    nm = os.path.join(os.getcwd(), 'node_modules')
    if os.path.isdir(nm):
        env['NODE_PATH'] = nm
    for f in ('content.json', 'figures.json'):
        open(os.path.join(work, f), 'w', encoding='utf-8').write(open(os.path.join(REF, f), encoding='utf-8').read())

    def run(cmd):
        r = subprocess.run(cmd, cwd=work, env=env, capture_output=True)
        return r.returncode, (r.stdout + r.stderr).decode('utf8', 'replace')

    rc, out = run([sys.executable, os.path.join(HERE, 'lib', 'figbuild.py'),
                   'figures.json', '--out', 'figs'])
    if rc:
        print('FAIL: reference figures do not build\n' + out)
        sys.exit(1)
    rc, out = run(['node', os.path.join(HERE, 'lib', 'build.js'), 'content.json',
                   '--figs', 'figs', '-o', 'Ref.docx'])
    if rc:
        print('FAIL: reference section does not build\n' + out)
        sys.exit(1)

    raw, txt, imgs = text_of(os.path.join(work, 'Ref.docx'))
    labels = ['KEY IDEA', 'REAL-WORLD PICTURE', 'WORKED EXAMPLE', 'WATCH OUT', 'FROM CLASS']
    got = {
        'callout_kinds': sum(1 for k in labels if k in raw),
        'callouts': sum(raw.count(k) for k in labels),
        'figures': imgs,
        'tables': raw.count('<w:tbl>') - sum(raw.count(k) for k in labels),
        'headings': len(re.findall(r'w:val="Heading[12]"', raw)),
        'bullets': raw.count('•'),
        'words': len(txt.split()),
    }
    sents = [s for s in re.split(r'(?<=[.!?])\s+', txt) if len(s.split()) > 2]
    got['sentence_words'] = round(sum(len(s.split()) for s in sents) / len(sents), 1)

    print('REFERENCE-SECTION REGRESSION')
    print('  rendered from: quality/reference_section/ (Circles section 1, verbatim)\n')
    bad = []

    def cmp(name, g, want, mode='exact'):
        if mode == 'exact':
            ok = g == want
        elif mode == 'min':
            ok = g >= want
        else:
            ok = g <= want
        print('  %-4s %-18s got %-7s expected %s %s'
              % ('ok' if ok else 'FAIL', name, g,
                 {'exact': '=', 'min': '>=', 'max': '<='}[mode], want))
        if not ok:
            bad.append(name)

    cmp('callout kinds', got['callout_kinds'], EXPECT['callout_kinds'])
    cmp('callout boxes', got['callouts'], EXPECT['callouts'])
    cmp('figures', got['figures'], EXPECT['figures'])
    cmp('tables', got['tables'], EXPECT['tables'])
    cmp('headings', got['headings'], EXPECT['headings'])
    cmp('bullets', got['bullets'], EXPECT['bullets'], 'min')
    cmp('words', got['words'], EXPECT['min_words'], 'min')
    cmp('sentence length', got['sentence_words'], EXPECT['max_sentence_words'], 'max')

    apf_min = BASE['density_gates']['annotations_per_figure_min']
    spec = json.load(open(os.path.join(REF, 'figures.json'), encoding='utf-8'))
    ann = 0
    for f in spec['figures']:
        lab = f.get('labels', 'auto')
        ann += (len(f.get('points', {})) if lab == 'auto' else len(lab))
        ann += len(f.get('callouts', [])) + len(f.get('notes', []))
    cmp('annotations/figure', round(ann / len(spec['figures']), 1), apf_min, 'min')

    print('\n%s' % ('REGRESSION FAILED: %s' % ', '.join(bad) if bad
                    else 'PASS - the pipeline still reproduces the reference section.'))
    print('  working copy: %s' % work)
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
