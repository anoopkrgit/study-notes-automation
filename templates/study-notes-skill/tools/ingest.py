#!/usr/bin/env python3
"""ingest.py - turn source PDFs into cheap, reusable inputs.

    python3 tools/ingest.py sources/*.pdf --out sources/ [--dpi 90]
    python3 tools/ingest.py transcript.pdf --calibrate      # find the dpi floor

Two paths, chosen automatically per file:

  TEXT LAYER PRESENT (textbook chapters, printed notes)
      pdftotext -layout. Costs ~1 token per 4 characters. Nothing else needed.

  NO TEXT LAYER (whiteboard captures, photographed boards, scans)
      Rasterise -> autocrop to the ink bounding box -> write a page manifest.
      These pages MUST be read by a vision model; do NOT try to OCR them.

Why not OCR the handwritten boards: they are cursive on a dark ground, mixed with
hand-drawn geometry and notation (angle ABC, surds, subscripts). OCR fails on the
handwriting, fails worse on the maths, and returns nothing at all for the diagrams -
which carry roughly half the information. Worse, it fails *confidently*, and a
corrupted transcript yields a polished, wrong, 56-page document.

The saving comes from three places instead:
  1. autocrop        - measured ~31% area reduction on real whiteboard captures
  2. dpi floor       - 110dpi was ~2x more than the handwriting needed; --calibrate
  3. READ IN A SUBAGENT and keep only the JSON it returns (the big one)

(3) matters most because context is re-billed every turn: 27 page images read in the
main thread at turn 6 are still being paid for at turn 45. Spawn a subagent, have it
read `pages/` and return transcript.json, and the main thread never holds an image.
The protocol is in SKILL.md.
"""
import argparse
import glob
import hashlib
import json
import os
import shutil
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _log import log
import tempfile

# Windows consoles and pipes default to cp1252; every tool prints chemistry and
# maths symbols, so force UTF-8 on the standard streams.
for _st in (sys.stdout, sys.stderr):
    if hasattr(_st, 'reconfigure'):
        _st.reconfigure(encoding='utf-8')

MIN_TEXT_BYTES = 512

# A vision model reads a pen stroke reliably at roughly 2.5-3 px wide; below ~2 px
# thin strokes break up and digits start to be guessed. 2.8 is a deliberately safe
# target. Measured on real whiteboard captures: 4.0 px at 110 dpi, i.e. those pages
# were rendered about 40% finer than they needed to be.
TARGET_STROKE_PX = float(os.environ.get('INGEST_TARGET_STROKE', '2.8'))
PROBE_DPI = 100
DPI_MIN, DPI_MAX = 70, 150

# Some whiteboard apps export a whole lecture as ONE very tall page (measured: a
# ~17,000 pt page, ~13x taller than wide). Read as one image it is downscaled to
# 1568px on its long edge, so the writing shrinks to an unreadable sliver. Pages
# taller than TALL_RATIO x their width are cut into overlapping tiles instead;
# the overlap means a line of writing cut by one tile edge is whole in the next.
TALL_RATIO = 2.0
TILE_PX = 1400
TILE_OVERLAP_PX = 120

# Pillow warns above ~89M pixels and refuses above ~179M (decompression-bomb guard).
# A tall page at the chosen dpi measured 109M pixels. These images are ingest's own
# renders, so raise the guard to a fixed bound instead of switching it off.
MAX_RENDER_PIXELS = 500_000_000


def _Image():
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = MAX_RENDER_PIXELS
    return Image


def expand_inputs(patterns):
    """Input paths, in order, without duplicates.

    A path that names an existing file is taken literally. Passing it through
    glob() would read '[...]' in a real filename (e.g. 'Lec7-[1785510730898].pdf',
    which some exports produce) as a character class, match nothing, and silently
    drop the file. Only arguments that are not existing files are globbed.
    """
    out = []
    for pat in patterns:
        hits = [pat] if os.path.isfile(pat) else sorted(glob.glob(pat))
        out += [h for h in hits if h not in out]
    return out


def _rendered(prefix, suffix='*.png'):
    """Files pdftoppm wrote for `prefix`, with any glob characters in it escaped."""
    return sorted(glob.glob(glob.escape(prefix) + suffix))


def _tile_tops(h, th, overlap):
    """Top edges of full-height tiles covering 0..h, each overlapping the next by at
    least `overlap`; the last tile ends exactly at h (no thin sliver at the end)."""
    if h <= th:
        return [0]
    n = -(-(h - overlap) // (th - overlap))          # ceil division
    return [min(i * (th - overlap), h - th) for i in range(n)]


def _tiled_tokens(wh, tile_px=TILE_PX, overlap=TILE_OVERLAP_PX, ratio=TALL_RATIO):
    """Token cost of reading an image of size wh the way ingest serves it."""
    w, h = wh
    if h <= ratio * w:
        return img_tokens(wh)
    th = max(tile_px, w)
    return img_tokens((w, th)) * len(_tile_tops(h, th, overlap))


def tile_tall(path, tile_px=TILE_PX, overlap=TILE_OVERLAP_PX, ratio=TALL_RATIO):
    """Split a page image taller than `ratio` x its width into overlapping tiles.

    Returns the list of image paths to read, in reading order: [path] unchanged for
    a normal page, else '<stem>_t01.png', '<stem>_t02.png', ... (the original is
    removed so the pages folder holds only what should be read).
    """
    Image = _Image()
    im = Image.open(path)
    w, h = im.size
    if h <= ratio * w:
        im.close()
        return [path]
    th = max(tile_px, w)
    stem = os.path.splitext(path)[0]
    tops = _tile_tops(h, th, overlap)
    out = []
    for i, top in enumerate(tops, 1):
        p = '%s_t%02d.png' % (stem, i)
        im.crop((0, top, w, min(h, top + th))).save(p)
        out.append(p)
    im.close()
    os.remove(path)
    return out


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()[:16]


def has_text_layer(pdf):
    with tempfile.NamedTemporaryFile(suffix='.txt', delete=False) as t:
        tmp = t.name
    subprocess.run(['pdftotext', '-layout', pdf, tmp], capture_output=True)
    n = os.path.getsize(tmp) if os.path.exists(tmp) else 0
    txt = open(tmp, encoding='utf8', errors='replace').read() if n else ''
    os.unlink(tmp)
    return n >= MIN_TEXT_BYTES, txt


def page_size_in(pdf):
    """Page size in inches, from pdfinfo points."""
    out = subprocess.run(['pdfinfo', pdf], capture_output=True).stdout.decode()
    m = re.search(r'Page size:\s+([\d.]+) x ([\d.]+) pts', out)
    if not m:
        return (8.27, 11.69)
    return (float(m.group(1)) / 72.0, float(m.group(2)) / 72.0)


def ceiling_dpi(pdf):
    """The dpi past which extra resolution is thrown away.

    Images are downscaled to 1568px on the long edge before they are ever read, so
    rendering finer than 1568 / (longest page edge in inches) costs render time and
    buys exactly nothing. A letter page tops out at ~142 dpi, a 16:9 capture at ~88.
    A page tall enough to be tiled (see tile_tall) is read tile by tile, so only its
    width is bound by that limit.
    """
    w, h = page_size_in(pdf)
    edge = w if h > TALL_RATIO * w else max(w, h)
    return max(DPI_MIN, int(1568.0 / edge))


def page_count(pdf):
    out = subprocess.run(['pdfinfo', pdf], capture_output=True).stdout.decode()
    for line in out.splitlines():
        if line.startswith('Pages:'):
            return int(line.split()[1])
    return 0


def stroke_width(path):
    """Median ink stroke thickness in pixels (horizontal + vertical runs).

    Layout-independent, unlike a projection profile: it does not care that text and
    diagrams sit side by side on a whiteboard, which is exactly where row-gap
    methods fail.
    """
    Image = _Image()
    import numpy as np
    a = np.asarray(Image.open(path).convert('L')).astype(int)
    bg = int(np.median(np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])))
    ink = np.abs(a - bg) > 40
    runs = []
    for arr in (ink[::2], ink.T[::2]):
        for row in arr:
            d = np.diff(np.concatenate([[0], row.astype(np.int8), [0]]))
            st, en = np.where(d == 1)[0], np.where(d == -1)[0]
            runs += [x for x in (en - st) if 1 <= x <= 20]
    return float(np.median(runs)) if runs else 0.0


def auto_dpi(pdf, workdir):
    """Pick the lowest dpi that still renders strokes thick enough to read.

    Image cost scales with area, so this is quadratic: dropping 110 -> 80 dpi is a
    47% saving on every page, every run. Guessing the dpi is how the first version
    paid for roughly twice the resolution it needed.
    """
    os.makedirs(workdir, exist_ok=True)
    n = page_count(pdf)
    pg = max(1, n // 2)
    tag = os.path.join(workdir, 'probe')
    subprocess.run(['pdftoppm', '-r', str(PROBE_DPI), '-png', '-f', str(pg),
                    '-l', str(pg), pdf, tag], check=True)
    hits = _rendered(tag)
    if not hits:
        return PROBE_DPI, 'probe render failed; falling back to %d dpi' % PROBE_DPI
    sw = stroke_width(hits[0])
    if sw <= 0:
        return PROBE_DPI, 'no ink detected on the probe page; using %d dpi' % PROBE_DPI
    want = PROBE_DPI * TARGET_STROKE_PX / sw
    cap = min(DPI_MAX, ceiling_dpi(pdf))
    dpi = int(max(DPI_MIN, min(cap, round(want / 5.0) * 5)))
    got = sw * dpi / float(PROBE_DPI)
    why = ('probe page %d: stroke %.1f px at %d dpi -> %d dpi (cap %d, set by the '
           '1568px long-edge limit) gives ~%.1f px strokes'
           % (pg, sw, PROBE_DPI, dpi, cap, got))
    if got < 2.0:
        why += ('\n  WARNING: even at the cap the strokes are only %.1f px. Fine print '
                'or thin ruled lines can drag this measure down, so it may still be '
                'readable - but check one page before trusting the transcription.' % got)
    return dpi, why


def autocrop(path, pad=8):
    """Crop to the ink bounding box.

    Works in RGB, not luminance, and against the TWO most common colours rather
    than one. Both matter on a real whiteboard capture, which is a dark board on
    white page padding written in yellow/green ink:

      * one background  -> the white strip counts as ink and survives the crop
      * luminance only  -> yellow ink and white padding are indistinguishable

    Requiring a pixel to be far from both dominant colours in RGB handles that, and
    still covers plain dark-on-light scans.
    """
    Image = _Image()
    import numpy as np
    im = Image.open(path).convert('RGB')
    a = np.asarray(im).astype(int)
    h, w, _ = a.shape
    # dominant colours from a coarse 32-level quantisation
    q = (a // 32).reshape(-1, 3)
    keys, counts = np.unique(q, axis=0, return_counts=True)
    order = np.argsort(counts)[::-1]
    bgs = []
    for i in order:
        if counts[i] < 0.01 * h * w:
            break
        c = keys[i] * 32 + 16
        if all(np.linalg.norm(c - b) > 60 for b in bgs):
            bgs.append(c.astype(float))
        if len(bgs) == 2:
            break
    if not bgs:
        bgs = [np.array([255.0, 255.0, 255.0])]
    ink = np.ones((h, w), dtype=bool)
    for b in bgs:
        ink &= np.linalg.norm(a - b, axis=2) > 70
    ys, xs = np.where(ink)
    if not len(ys):
        return im.size, im.size
    box = (max(0, xs.min() - pad), max(0, ys.min() - pad),
           min(w, xs.max() + pad), min(h, ys.max() + pad))
    im.crop(box).save(path)
    return (w, h), (box[2] - box[0], box[3] - box[1])


def img_tokens(wh):
    w, h = wh
    s = min(1.0, 1568 / max(w, h))
    return int(w * s * h * s / 750)


def rasterise(pdf, outdir, dpi, tag):
    Image = _Image()
    os.makedirs(outdir, exist_ok=True)
    subprocess.run(['pdftoppm', '-r', str(dpi), '-png', pdf,
                    os.path.join(outdir, tag)], check=True)
    pages, before, after = [], 0, 0
    for n, f in enumerate(_rendered(os.path.join(outdir, tag + '-')), 1):
        b, _ = autocrop(f)
        before += _tiled_tokens(b)
        tiles = tile_tall(f)
        for k, t in enumerate(tiles, 1):
            with Image.open(t) as im:
                c = im.size
            after += img_tokens(c)
            e = {'page': n, 'path': os.path.relpath(t, outdir), 'tokens': img_tokens(c)}
            if len(tiles) > 1:
                e['tile'] = k
                e['tiles'] = len(tiles)
            pages.append(e)
    return pages, before, after


def calibrate(pdf, out):
    """Render one representative page at several dpi so a human can pick the floor."""
    os.makedirs(out, exist_ok=True)
    n = page_count(pdf)
    pg = max(1, n // 2)
    print('calibration renders of page %d of %d:' % (pg, n))
    for dpi in (70, 85, 100, 110):
        tag = os.path.join(out, 'calib_%d' % dpi)
        subprocess.run(['pdftoppm', '-r', str(dpi), '-png', '-f', str(pg), '-l', str(pg),
                        pdf, tag], check=True)
        f = _rendered(tag)[0]
        _, c = autocrop(f)
        print('  %3d dpi -> %-42s  ~%4d tokens/page  (%d pages = %d)'
              % (dpi, os.path.relpath(f), img_tokens(c), n, n * img_tokens(c)))
    print('\nRead these four, pick the lowest that is comfortably legible, and pass it '
          'as --dpi. Do not guess: legibility depends on how large the writing is.')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('pdfs', nargs='+')
    ap.add_argument('--out', default='sources')
    ap.add_argument('--dpi', default='auto',
                    help='render resolution, or "auto" to measure the stroke width '
                         'and pick the lowest legible dpi (default)')
    ap.add_argument('--calibrate', action='store_true')
    ap.add_argument('--force', action='store_true', help='ignore the cache')
    a = ap.parse_args()

    files = expand_inputs(a.pdfs)
    if not files:
        print('no PDFs matched', file=sys.stderr)
        sys.exit(1)
    os.makedirs(a.out, exist_ok=True)

    if a.calibrate:
        calibrate(files[0], os.path.join(a.out, '_calib'))
        return

    manifest = {'dpi': a.dpi, 'sources': []}
    dpi_cache = {}
    for pdf in files:
        h = sha256(pdf)
        base = os.path.splitext(os.path.basename(pdf))[0]
        cache = os.path.join(a.out, '%s.%s.json' % (base, h))
        entry = {'file': os.path.basename(pdf), 'sha': h, 'pages': page_count(pdf)}

        if os.path.exists(cache) and not a.force:
            entry.update(json.load(open(cache, encoding='utf-8')))
            entry['cached'] = True
            manifest['sources'].append(entry)
            print('%-42s CACHED (%s) - 0 tokens' % (entry['file'], entry['kind']))
            continue

        textual, txt = has_text_layer(pdf)
        if textual:
            tpath = os.path.join(a.out, base + '.txt')
            open(tpath, 'w', encoding='utf8').write(txt)
            entry.update({'kind': 'text', 'text': os.path.basename(tpath),
                          'chars': len(txt), 'est_tokens': len(txt) // 4})
            print('%-42s TEXT   %d pages, %d chars (~%d tokens)'
                  % (entry['file'], entry['pages'], len(txt), len(txt) // 4))
        else:
            if str(a.dpi).lower() == 'auto':
                if pdf not in dpi_cache:
                    d, why = auto_dpi(pdf, os.path.join(a.out, '_probe'))
                    dpi_cache[pdf] = d
                    print('  auto-dpi: %s' % why)
                dpi = dpi_cache[pdf]
            else:
                dpi = int(a.dpi)
            pdir = os.path.join(a.out, base + '_pages')
            shutil.rmtree(pdir, ignore_errors=True)
            pages, before, after = rasterise(pdf, pdir, dpi, 'p')
            entry['dpi'] = dpi
            entry.update({'kind': 'images', 'dir': os.path.basename(pdir),
                          'page_files': pages, 'est_tokens': after,
                          'tokens_before_crop': before})
            ntiled = sum(1 for p in pages if p.get('tile') == 1)
            shape = ('%d pages' % entry['pages'] if not ntiled else
                     '%d pages (%d tall, cut into tiles: %d images)'
                     % (entry['pages'], ntiled, len(pages)))
            print('%-42s IMAGES %s @ %ddpi, autocropped '
                  '%d -> %d tokens (%+d%%)  ** read these in a SUBAGENT **'
                  % (entry['file'], shape, dpi, before, after,
                     round(100 * after / max(1, before) - 100)))
        json.dump({k: v for k, v in entry.items() if k != 'cached'},
                  open(cache, 'w', encoding='utf-8'), indent=1)
        manifest['sources'].append(entry)

    mp = os.path.join(a.out, 'manifest.json')
    json.dump(manifest, open(mp, 'w', encoding='utf-8'), indent=1)
    tot = sum(s.get('est_tokens', 0) for s in manifest['sources'])
    img = sum(s.get('est_tokens', 0) for s in manifest['sources']
              if s.get('kind') == 'images')
    log('ingest', 'result',
        sources=[{'file': x['file'], 'kind': x.get('kind'), 'dpi': x.get('dpi'),
                  'pages': x.get('pages'), 'tokens': x.get('est_tokens'),
                  'cached': x.get('cached', False)} for x in manifest['sources']])
    print('\nmanifest: %s' % mp)
    print('total ~%d tokens, of which %d are images.' % (tot, img))
    if img:
        print('Read the image pages in a SUBAGENT and keep only its transcript.json; '
              'holding %d image tokens in the main thread costs that much again on '
              'every subsequent turn.' % img)


if __name__ == '__main__':
    main()
