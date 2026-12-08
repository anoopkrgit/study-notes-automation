#!/usr/bin/env python3
"""qa.py - text-only quality report for a built study-notes .docx.

    python3 tools/qa.py Notes.docx --content content.json --figs figs/ [--pdf]

Replaces the contact-sheet review loop. In the first production run, QA was done by
rendering all 56 pages plus 4 figure grids to PNG and reading them as images: ~31,000
tokens to discover two defects. Every check below produces text.

--pdf adds rendered checks (page count, margin overflow, widowed headings). The PDF is
made by Microsoft Word when it is installed, else LibreOffice (tools/docx2pdf.py).
With LibreOffice, trust those for LAYOUT only: it drops OMML math and substitutes
Carlito for Calibri, so its render lies about fractions and glyph metrics. Math
correctness is checked against the OOXML directly, which is the authority.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _log import log
import tempfile
import zipfile
from xml.dom.minidom import parseString

# Windows consoles and pipes default to cp1252; every tool prints chemistry and
# maths symbols, so force UTF-8 on the standard streams.
for _st in (sys.stdout, sys.stderr):
    if hasattr(_st, 'reconfigure'):
        _st.reconfigure(encoding='utf-8')

OK, BAD = [], []
NORMALIZED = os.path.join('.study-notes', 'content.normalized.json')


def load_content(path):
    """Prefer the normalised document build.js writes.

    content.json may use the terse positional form (["p", "..."]). Rather than
    reimplement that mapping here and let the two drift apart, read the normalised
    copy build.js emits. Run build.js first.
    """
    d = json.load(open(path, encoding='utf-8'))
    if any(isinstance(b, list) for b in d.get('blocks', [])):
        if not os.path.exists(NORMALIZED):
            print('this content file uses the terse block form; run build.js first so '
                  '%s exists (qa.py reads the normalised copy rather than duplicating '
                  'the mapping)' % NORMALIZED, file=sys.stderr)
            sys.exit(2)
        return json.load(open(NORMALIZED, encoding='utf-8'))
    return d


def ok(m):
    OK.append(m)


def bad(m):
    BAD.append(m)


def visible_text(z):
    doc = parseString(z.read('word/document.xml'))
    return ' '.join(n.firstChild.data for n in doc.getElementsByTagName('w:t')
                    if n.firstChild)


SLASH_OK = re.compile(r'(and/or|https?://|km/h|m/s|Minor / major|/\s*$)')


def check_package(path):
    if not os.path.exists(path):
        bad('document does not exist: %s' % path)
        return None
    z = zipfile.ZipFile(path)
    if z.testzip() is not None:
        bad('corrupt zip member: %s' % z.testzip())
    names = z.namelist()
    if 'word/document.xml' not in names:
        bad('no word/document.xml in package')
        return z
    n_bad = 0
    for n in names:
        if n.endswith('.xml') or n.endswith('.rels'):
            try:
                parseString(z.read(n))
            except Exception as e:
                n_bad += 1
                bad('malformed XML part %s: %s' % (n, e))
    if not n_bad:
        ok('OOXML integrity: %d parts, all XML well-formed' % len(names))
    return z


def check_math(z):
    d = z.read('word/document.xml').decode('utf8', 'replace')
    n_math, n_frac, n_rad = d.count('<m:oMath>'), d.count('<m:f>'), d.count('<m:rad>')
    ok('math: %d OMML expressions, %d stacked fractions, %d radicals'
       % (n_math, n_frac, n_rad))
    # String.prototype leak: a bare string hitting a .bold mapper serialises
    # 'function bold' or literal <b> into the XML and silently corrupts it.
    if 'function bold' in d or '<b>' in d:
        bad('String.prototype leak in document.xml (a raw string hit a rich-text mapper)')
    else:
        ok('no String.prototype leak')
    if 'Cambria Math' in d:
        bad('formula runs use "Cambria Math" - its radicals drop below the baseline; '
            'use "Cambria"')
    else:
        ok('formula font is Cambria, not Cambria Math')
    return n_frac


def check_cantsplit(z, content):
    """Defect #12 guard, asserted structurally rather than observed in a render.

    Every callout / question / solution box is a one-row table. If that row can
    split, its heading widows at a page foot. Rather than render and look, assert
    the property directly: every single-row table in the document must carry
    <w:cantSplit/>.
    """
    d = z.read('word/document.xml').decode('utf8', 'replace')
    rows = d.count('<w:tr>') + d.count('<w:tr ')
    guards = d.count('<w:cantSplit/>') + d.count('<w:cantSplit ')
    boxes = 0
    if content:
        def walk(bs):
            nonlocal boxes
            for b in bs or []:
                if b.get('t') in ('callout', 'question', 'solution'):
                    boxes += 1
                walk(b.get('blocks'))
        walk(content.get('blocks'))
    if boxes and guards < boxes:
        bad('only %d of %d callout/question/solution rows carry cantSplit - the rest '
            'can widow at a page foot (defect #12)' % (guards, boxes))
    else:
        ok('page-break safety: %d of %d table rows are cantSplit (%d boxes declared)'
           % (guards, rows, boxes))


def check_slashes(z):
    txt = visible_text(z)
    hits = []
    for m in re.finditer(r'\S{0,12}(?<=\S)/(?=\S)\S{0,12}', txt):
        s = m.group(0)
        if not SLASH_OK.search(s):
            hits.append(s)
    if hits:
        bad('inline "/" in visible text (%d) - these should be stacked fractions: %s'
            % (len(hits), ', '.join(repr(h) for h in hits[:8])))
    else:
        ok('no inline-slash divisions in visible text')
    return len(txt.split())


def check_figures(z, content, figsdir):
    embedded = [n for n in z.namelist()
                if n.startswith('word/media/') and not n.endswith('/')
                and z.getinfo(n).file_size > 0]
    if not content:
        ok('%d images embedded (no content.json given, manifest not cross-checked)'
           % len(embedded))
        return
    wanted = []

    def walk(bs):
        for b in bs or []:
            if b.get('t') == 'figure':
                wanted.append(b)
            walk(b.get('blocks'))
    walk(content.get('blocks'))

    missing = [b['id'] for b in wanted
               if not os.path.exists(os.path.join(figsdir, b['id'] + '.png'))]
    if missing:
        bad('figures declared but not generated: %s' % ', '.join(missing))
    nocap = [b['id'] for b in wanted if not b.get('caption')]
    if nocap:
        bad('figures without a caption: %s' % ', '.join(nocap))
    if len(embedded) != len(wanted):
        bad('%d figures declared but %d images embedded'
            % (len(wanted), len(embedded)))
    bogus = [n for n in embedded if n.endswith('.undefined')]
    if bogus:
        bad('%d image(s) embedded without a declared type (word/media/*.undefined) - '
            'ImageRun needs type: "png"' % len(bogus))
    if not missing and not nocap and not bogus and len(embedded) == len(wanted):
        ok('figures: %d declared, %d embedded, all captioned and present'
           % (len(wanted), len(embedded)))

    rep = os.path.join(figsdir, '_figreport.json')
    if os.path.exists(rep):
        r = json.load(open(rep, encoding='utf-8'))
        flawed = [x for x in r if x.get('problems')]
        if flawed:
            for x in flawed:
                bad('figure %s layout: %s' % (x['id'], '; '.join(x['problems'])))
        else:
            ok('figure layout: %d figures, no label collisions' % len(r))


def headings_of(content):
    out = []

    def walk(bs):
        for b in bs or []:
            if b.get('t') in ('h1', 'h2', 'h3') and b.get('text'):
                out.append(b['text'].strip())
            if b.get('t') == 'question':
                out.append('Question %s' % b.get('n'))
            if b.get('t') == 'solution':
                out.append('Solution %s' % b.get('n'))
            walk(b.get('blocks'))
    walk(content.get('blocks'))
    return out


def check_pdf(docx, content):
    import docx2pdf
    tmp = tempfile.mkdtemp()
    try:
        pdf, engine = docx2pdf.convert(docx, tmp)
    except (RuntimeError, subprocess.TimeoutExpired) as e:
        bad('--pdf: %s' % e)
        return
    info = subprocess.run(['pdfinfo', pdf], capture_output=True).stdout.decode()
    pages = int(re.search(r'Pages:\s+(\d+)', info).group(1))
    ok('renders to %d pages, %s (via %s)' % (
        pages, re.search(r'Page size:\s+(.*)', info).group(1).strip(), engine))

    # widowed headings: a heading as the last text on a page
    heads = set(headings_of(content)) if content else set()
    if heads:
        widows = []
        for pg in range(1, pages + 1):
            t = subprocess.run(['pdftotext', '-f', str(pg), '-l', str(pg), '-layout',
                                pdf, '-'], capture_output=True).stdout.decode(
                                    'utf8', 'replace')
            lines = [x.strip() for x in t.splitlines() if x.strip()]
            # a widow is the LAST line on the page; allow -2 too, since a heading
            # followed by a single orphaned line is the same defect
            for k in (-1, -2):
                if len(lines) >= abs(k) and lines[k] in heads:
                    widows.append('p%d: %r' % (pg, lines[k]))
                    break
        if widows:
            bad('widowed heading at page foot: %s' % '; '.join(widows))
        else:
            ok('no widowed headings across %d pages' % pages)

    # margin overflow
    try:
        from PIL import Image
        import numpy as np
        d = tempfile.mkdtemp()
        subprocess.run(['pdftoppm', '-r', '50', '-png', pdf,
                        os.path.join(d, 'p')], check=True)
        over = []
        for f in sorted(os.listdir(d)):
            a = np.asarray(Image.open(os.path.join(d, f)).convert('L'))
            h, w = a.shape
            # The running header sits 0.4in from the top and the footer 0.4in from the
            # bottom - both legitimately inside the margin. Excise those bands before
            # measuring, or every page reports a false overflow.
            band = int(0.70 / 11.69 * h)
            body = a[band:h - band, :]
            ys, xs = np.where(body < 230)
            if not len(ys):
                continue
            # Guard at 0.45in, not 0.75in. A full-width table plus its cell margins
            # legitimately overhangs the text column by ~0.09in (measured: worst
            # legitimate page = 0.659in). A genuine overflow is nothing like that
            # marginal - an oversized figure measured 0.020in. 0.45in sits in the gap.
            gx = 0.45 / 8.27 * w
            gy = 0.45 / 11.69 * h - band
            bh = body.shape[0]
            worst = min(xs.min() / w * 8.27, (w - xs.max()) / w * 8.27)
            if xs.min() < gx or xs.max() > w - gx or ys.min() < gy or ys.max() > bh - gy:
                over.append('%s (%.2fin)'
                            % (f.split('-')[-1].split('.')[0], worst))
        if over:
            bad('content overflows the 0.75in margin on page(s): %s' % ', '.join(over[:12]))
        else:
            ok('all pages respect the page margin')
    except ImportError:
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('docx')
    ap.add_argument('--content')
    ap.add_argument('--figs', default='figs')
    ap.add_argument('--pdf', action='store_true')
    a = ap.parse_args()

    content = load_content(a.content) if a.content else None
    z = check_package(a.docx)
    words = 0
    if z:
        check_math(z)
        check_cantsplit(z, content)
        words = check_slashes(z)
        check_figures(z, content, a.figs)
        ok('%s words' % f'{words:,}')
    if a.pdf:
        check_pdf(a.docx, content)

    print('\n'.join('  ok   ' + m for m in OK))
    if BAD:
        print('\n'.join('  FAIL ' + m for m in BAD))
    log('qa', 'result', passed=len(OK), failed=len(BAD), words=words, detail=BAD[:15])
    print('\n%d checks, %d failed' % (len(OK) + len(BAD), len(BAD)))
    sys.exit(1 if BAD else 0)


if __name__ == '__main__':
    main()
