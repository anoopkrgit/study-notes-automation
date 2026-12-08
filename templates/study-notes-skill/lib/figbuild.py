#!/usr/bin/env python3
"""figbuild.py - render figures.json into PNGs via figlib's geometry solver.

    python3 lib/figbuild.py figures.json --out figs/

Every point is DECLARED BY CONSTRUCTION, never by typed coordinate:

    "points": {
      "O": [0, 0],
      "A": {"on": "c", "deg": 200},
      "B": {"on": "c", "deg": -20},
      "M": {"foot": ["O", "A", "B"]},
      "T": {"tangent": ["P", "c"], "pick": 0},
      "X": {"secant": ["P", "Q", "c"], "pick": 1}
    }

That is what makes 'the secant endpoints are not actually collinear' and 'geometry
constructed by eye' impossible rather than merely discouraged.

Labels are auto-placed and collision-checked; a figure that would ship with
overprinted text fails the build instead.

ESCAPE HATCH: genuinely bespoke figures (concept maps, multi-panel cheat-sheet
grids) should stay as hand-written Python that imports figlib directly. Declare
them with {"id": ..., "script": "figs_custom.py"} and figbuild will run that file
instead. A schema you cannot escape is worse than one you occasionally bypass.
"""
import argparse
import hashlib
import json
import multiprocessing
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import figlib as F                                                   # noqa: E402

# Windows consoles and pipes default to cp1252; every tool prints chemistry and
# maths symbols, so force UTF-8 on the standard streams.
for _st in (sys.stdout, sys.stderr):
    if hasattr(_st, 'reconfigure'):
        _st.reconfigure(encoding='utf-8')
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), 'tools'))
try:
    from _log import log
except ImportError:
    def log(*a, **k):
        pass


def resolve_points(spec, circles):
    """Resolve every declared point, honouring dependencies between them."""
    raw = dict(spec)
    out = {}
    pending = set(raw)
    for _ in range(len(raw) + 2):
        if not pending:
            break
        for name in list(pending):
            d = raw[name]
            try:
                out[name] = _resolve_one(name, d, out, circles)
                pending.discard(name)
            except KeyError:
                continue          # depends on a point not yet resolved
    if pending:
        raise ValueError('cannot resolve point(s) %s - check for a typo or a cycle'
                         % ', '.join(sorted(pending)))
    return out


def _c(circles, cid):
    if cid not in circles:
        raise ValueError('unknown circle %r (declared: %s)' % (cid, ', '.join(circles)))
    return circles[cid]


def _resolve_one(name, d, pts, circles):
    if isinstance(d, (list, tuple)):
        return (float(d[0]), float(d[1]))
    if not isinstance(d, dict):
        raise ValueError('point %r: expected [x,y] or an object' % name)

    if 'at' in d:
        return (float(d['at'][0]), float(d['at'][1]))
    if 'on' in d:
        c = _c(circles, d['on'])
        return F.pt(float(d['deg']), c['r'], c['at'])
    if 'foot' in d:
        p, a, b = (pts[k] for k in d['foot'])
        return F.foot(p, a, b)
    if 'mid' in d:
        a, b = (pts[k] for k in d['mid'])
        return F.midpoint(a, b)
    if 'along' in d:
        a, b = (pts[k] for k in d['along'][:2])
        return F.along(a, b, float(d.get('t', d['along'][2] if len(d['along']) > 2 else 0.5)))
    if 'inter' in d:
        a, b, c, e = (pts[k] for k in d['inter'])
        r = F.line_inter(a, b, c, e)
        if r is None:
            raise ValueError('point %r: lines are parallel' % name)
        return r
    if 'reflect' in d:
        p, a, b = (pts[k] for k in d['reflect'])
        return F.reflect(p, a, b)
    if 'tangent' in d:
        p = pts[d['tangent'][0]]
        c = _c(circles, d['tangent'][1])
        return F.tangent_pts(p, c['at'], c['r'])[int(d.get('pick', 0))]
    if 'secant' in d:
        a, b = pts[d['secant'][0]], pts[d['secant'][1]]
        c = _c(circles, d['secant'][2])
        hits = F.ray_circle(a, b, c['at'], c['r'])
        if not hits:
            raise ValueError('point %r: the line misses the circle' % name)
        return hits[int(d.get('pick', 0))]
    if 'circum' in d:
        a, b, c = (pts[k] for k in d['circum'])
        return F.circumcenter(a, b, c)
    if 'incenter' in d:
        a, b, c = (pts[k] for k in d['incenter'])
        return F.incenter(a, b, c)
    if 'offset' in d:
        return F.offset(pts[d['offset']], float(d.get('dx', 0)), float(d.get('dy', 0)))
    raise ValueError('point %r: no known constructor in %s' % (name, sorted(d)))


TRUTH = []          # (kind, payload) accumulated per figure, checked after drawing


def _angle_at(v, p1, p2):
    """Non-reflex angle in degrees at vertex v between rays to p1 and p2."""
    import numpy as np
    a = np.array(p1) - np.array(v)
    b = np.array(p2) - np.array(v)
    cosv = np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b))
    return float(np.degrees(np.arccos(max(-1.0, min(1.0, cosv)))))


def check_truth(figid):
    """The diagram must not lie.

    A collision check catches a diagram that is unreadable; this catches one that is
    readable and WRONG - an angle labelled 80 deg that measures 55, tick marks
    claiming two unequal segments are equal, a right-angle mark on an 85 deg corner.
    A false diagram mis-teaches with total confidence, which makes it worse than an
    ugly one.
    """
    import re as _re
    problems = []
    for kind, d in TRUTH:
        if kind == 'angle':
            m = _re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*\u00b0\s*', d['text'] or '')
            if not m:
                continue                       # symbolic labels (x, 2x, ?) not checkable
            claimed = float(m.group(1))
            actual = _angle_at(d['v'], d['p1'], d['p2'])
            # reflex annotations state the >180 value; arcmark measures the non-reflex side
            if claimed > 180:
                actual = 360.0 - actual
            if abs(actual - claimed) > 1.5:
                problems.append('angle at %s labelled %s but the drawn geometry '
                                'measures %.1f deg' % (d.get('at', '?'), d['text'].strip(), actual))
        elif kind == 'right':
            actual = _angle_at(d['v'], d['p1'], d['p2'])
            if abs(actual - 90.0) > 1.0:
                problems.append('right-angle mark at %s on an angle that measures '
                                '%.1f deg' % (d.get('at', '?'), actual))
        elif kind == 'tickgroup':
            lens = d['lens']
            if max(lens) - min(lens) > 0.01 * max(lens):
                problems.append('segments share tick mark n=%d but have unequal '
                                'lengths %s - equal marks on unequal segments'
                                % (d['n'], ['%.3f' % x for x in lens]))
    if problems:
        raise ValueError('figure %r fails diagram-truth:\n  - %s'
                         % (figid, '\n  - '.join(problems)))


def draw_item(ax, it, pts, circles):
    """Render one entry of the figure's "draw" list."""
    g = lambda k: pts[k] if isinstance(k, str) else tuple(k)          # noqa: E731

    if 'seg' in it:
        a, b = (g(k) for k in it['seg'])
        F.seg(ax, a, b, color=it.get('color', 'red'), lw=it.get('lw', 1.8),
              ls=it.get('ls', '-'))
    elif 'ray' in it:
        a, b = (g(k) for k in it['ray'])
        F.ray(ax, a, b, extend=it.get('extend', 0.35), color=it.get('color', 'grey'),
              lw=it.get('lw', 1.4), ls=it.get('ls', '-'))
    elif 'poly' in it:
        vs = [g(k) for k in it['poly']]
        for i in range(len(vs)):
            F.seg(ax, vs[i], vs[(i + 1) % len(vs)], color=it.get('color', 'navy'),
                  lw=it.get('lw', 1.8), ls=it.get('ls', '-'))
    elif 'right' in it:
        v, a, b = (g(k) for k in it['right'])
        F.rightangle(ax, v, a, b, size=it.get('size', 0.09), color=it.get('color', 'green'))
        TRUTH.append(('right', {'v': v, 'p1': a, 'p2': b,
                                'at': it['right'][0] if isinstance(it['right'][0], str) else 'point'}))
    elif 'tick' in it:
        a, b = (g(k) for k in it['tick'])
        F.tick(ax, a, b, n=it.get('n', 1), color=it.get('color', 'red'))
        TRUTH.append(('tick', {'n': it.get('n', 1), 'len': F.dist(a, b)}))
    elif 'angle' in it:
        a = it['angle']
        F.arcmark(ax, g(a['at']), g(a['from']), g(a['to']), r=a.get('r', 0.22),
                  color=a.get('color', 'orange'), text=a.get('text'),
                  tr=a.get('tr'), tsize=a.get('size', 10), nticks=a.get('n', 1),
                  reflex=bool(a.get('reflex')))
        TRUTH.append(('angle', {'v': g(a['at']), 'p1': g(a['from']), 'p2': g(a['to']),
                                'text': a.get('text'), 'at': a['at'] if isinstance(a['at'], str) else 'point'}))
    elif 'arcband' in it:
        a = it['arcband']
        c = _c(circles, a['c']) if isinstance(a['c'], str) and a['c'] in circles else None
        centre = c['at'] if c else g(a['c'])
        F.arcband(ax, centre, a.get('r', c['r'] if c else 1.0), a['from'], a['to'],
                  color=a.get('color', 'green'), lw=a.get('lw', 4.0),
                  alpha=a.get('alpha', 0.9))
    elif 'wedge' in it:
        a = it['wedge']
        c = _c(circles, a['c']) if isinstance(a['c'], str) and a['c'] in circles else None
        centre = c['at'] if c else g(a['c'])
        F.wedge(ax, centre, a.get('r', c['r'] if c else 1.0), a['from'], a['to'],
                color=a.get('color', '#FFD9D9'))
    elif 'arrow' in it:
        a, b = (g(k) for k in it['arrow'])
        F.arrow(ax, a, b, color=it.get('color', 'grey'), lw=it.get('lw', 1.3))
    elif 'circle' in it:
        a = it['circle']
        F.circle(ax, g(a['at']), a.get('r', 1.0), color=a.get('color', 'navy'),
                 lw=a.get('lw', 2.0), ls=a.get('ls', '-'))
    else:
        raise ValueError('unknown draw item: %s' % sorted(it))


def _render_panel(ax, spec):
    """Render one panel's circles/points/draw/labels/callouts/notes into ax."""
    circles = {c['id']: {'at': tuple(c.get('at', [0, 0])), 'r': float(c.get('r', 1.0)),
                         'color': c.get('color', 'navy'), 'ls': c.get('ls', '-'),
                         'lw': c.get('lw', 2.0)}
               for c in spec.get('circles', [])}
    pts = resolve_points(spec.get('points', {}), circles)

    for c in circles.values():
        F.circle(ax, c['at'], c['r'], color=c['color'], lw=c['lw'], ls=c['ls'])
    for it in spec.get('draw', []):
        draw_item(ax, it, pts, circles)

    labels = spec.get('labels', 'auto')
    if labels == 'auto':
        labels = {k: {} for k in pts}
    for name, o in (labels or {}).items():
        o = o or {}
        if o.get('hide'):
            continue
        if o.get('dot', True):
            F.dot(ax, pts[name], color=o.get('color', 'navy'))
        F.alabel(ax, pts[name], o.get('text', name), color=o.get('color', 'black'),
                 size=o.get('size', 11), r=o.get('r', 0.15), prefer=o.get('prefer'))

    for c in spec.get('callouts', []):
        tip = pts[c['tip']] if isinstance(c['tip'], str) else tuple(c['tip'])
        F.callout(ax, tip, tuple(c['at']), c['text'], color=c.get('color', 'grey'),
                  size=c.get('size', 9.5), boxc=c.get('fill', '#FFF8E1'))
    for n in spec.get('notes', []):
        ax.text(n['at'][0], n['at'][1], n['text'], color=F.col(n.get('color', 'navy')),
                fontsize=n.get('size', 9.5), ha=n.get('ha', 'center'),
                va=n.get('va', 'center'), zorder=8, clip_on=False,
                fontweight='bold' if n.get('bold') else 'normal')
    if spec.get('subtitle'):
        y0 = ax.get_ylim()[0]
        ax.text(sum(ax.get_xlim()) / 2, y0 - 0.16, spec['subtitle'],
                color=F.col(spec.get('subtitle_color', 'navy')), fontsize=9,
                ha='center', va='top', zorder=8, clip_on=False)


def build_figure(spec, outdir, strict=True):
    del TRUTH[:]
    F.OUTDIR = outdir
    w, h = spec.get('size', [6.0, 4.2])

    if spec.get('panels'):
        # Parallel cases belong side by side in ONE figure - the reference document
        # taught the doubling rule with a 3-panel Case 1/2/3 figure, and a renderer
        # without panels silently downgrades that design to a single case.
        panels = spec['panels']
        fig, axs = F.newgrid(1, len(panels), w=w, h=h)
        for ax, ps in zip(axs, panels):
            ax.set_xlim(*ps.get('xlim', spec.get('xlim', [-1.6, 1.6])))
            ax.set_ylim(*ps.get('ylim', spec.get('ylim', [-1.6, 1.6])))
            _render_panel(ax, ps)
        if spec.get('title'):
            F.suptitle(fig, spec['title'], y=1.00)
    else:
        xlim = spec.get('xlim', [-1.8, 1.8])
        ylim = spec.get('ylim', [-1.6, 1.6])
        fig, ax = F.newax(w, h, tuple(xlim), tuple(ylim))
        _render_panel(ax, spec)
        if spec.get('title'):
            F.title(ax, spec['title'])

    # group equal-tick claims: same n => segments must be equal
    import collections
    groups = collections.defaultdict(list)
    for kind, d in [t for t in TRUTH if t[0] == 'tick']:
        groups[d['n']].append(d['len'])
    TRUTH[:] = [t for t in TRUTH if t[0] != 'tick']
    for n, lens in groups.items():
        if len(lens) > 1:
            TRUTH.append(('tickgroup', {'n': n, 'lens': lens}))
    check_truth(spec['id'])

    return F.save(fig, spec['id'], strict=strict)


def _sig(f):
    """Stable hash of one figure spec, plus figlib itself."""
    h = hashlib.sha256(json.dumps(f, sort_keys=True).encode()).hexdigest()[:12]
    lib = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'figlib.py')
    with open(lib, 'rb') as fh:
        h += hashlib.sha256(fh.read()).hexdigest()[:8]
    return h


def _worker(args):
    """Render one figure in a child process. Returns (id, err_or_None, problems)."""
    f, outdir, strict = args
    try:
        build_figure(f, outdir, strict=strict)
        rep = F._REPORT[-1] if F._REPORT else {}
        return (f['id'], None, rep.get('problems', []))
    except F.CollisionError as e:
        return (f['id'], ('collision', str(e)), None)
    except Exception as e:
        return (f['id'], (type(e).__name__, '%s: %s: %s' % (f['id'], type(e).__name__, e)), None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('spec')
    ap.add_argument('--out', default='figs')
    ap.add_argument('--only', help='build just this figure id')
    ap.add_argument('--loose', action='store_true',
                    help='downgrade collision errors to warnings (debugging only)')
    ap.add_argument('--all', action='store_true',
                    help='rebuild every figure, ignoring the cache')
    ap.add_argument('-j', '--jobs', type=int, default=0,
                    help='parallel workers (default: one per core)')
    a = ap.parse_args()

    spec = json.load(open(a.spec, encoding='utf-8'))
    outdir = a.out or spec.get('outdir', 'figs')
    os.makedirs(outdir, exist_ok=True)

    # ---- incremental: skip figures whose spec and figlib are unchanged.
    # During iteration only a handful of figures change, but a naive build re-renders
    # all of them. On a 40-figure chapter that is ~34s per correction round wasted.
    cachef = os.path.join(outdir, '_figcache.json')
    cache = {}
    if os.path.exists(cachef) and not a.all:
        try:
            cache = json.load(open(cachef, encoding='utf-8'))
        except ValueError:
            cache = {}

    todo, skipped, customs = [], [], []
    for f in spec['figures']:
        if a.only and f['id'] != a.only:
            continue
        if f.get('script'):
            customs.append(f)
            continue
        png = os.path.join(outdir, f['id'] + '.png')
        if cache.get(f['id']) == _sig(f) and os.path.exists(png):
            skipped.append(f['id'])
        else:
            todo.append(f)

    failures, problems = [], {}
    for f in customs:
        print('  -> %s (custom: %s)' % (f['id'], f['script']))
        r = subprocess.run([sys.executable, f['script']],
                           env=dict(os.environ, FIGLIB_OUT=outdir))
        if r.returncode:
            failures.append('%s: custom script exited %d' % (f['id'], r.returncode))

    jobs = a.jobs or min(len(todo), multiprocessing.cpu_count()) or 1
    strict = not a.loose
    if todo and jobs > 1:
        with multiprocessing.Pool(jobs) as pool:
            results = pool.map(_worker, [(f, outdir, strict) for f in todo])
    else:
        results = [_worker((f, outdir, strict)) for f in todo]

    for fid, err, probs in results:
        if err is None:
            problems[fid] = probs or []
            cache[fid] = _sig(next(x for x in todo if x['id'] == fid))
            print('  -> %s' % fid)
        else:
            kind, msg = err
            failures.append(msg)
            cache.pop(fid, None)
            if kind == 'collision':
                log('figbuild', 'collision', figure=fid,
                    detail=[l.strip(' -') for l in msg.splitlines()[1:-1]])
            else:
                log('figbuild', 'error', figure=fid, kind=kind, detail=msg)

    json.dump(cache, open(cachef, 'w', encoding='utf-8'))
    rep = [{'id': k, 'path': os.path.join(outdir, k + '.png'), 'problems': v}
           for k, v in problems.items()]
    if os.path.exists(os.path.join(outdir, '_figreport.json')) and skipped:
        try:
            old = json.load(open(os.path.join(outdir, '_figreport.json'), encoding='utf-8'))
            rep += [x for x in old if x['id'] in skipped]
        except ValueError:
            pass
    json.dump(rep, open(os.path.join(outdir, '_figreport.json'), 'w', encoding='utf-8'), indent=1)

    print('figures: %d rendered, %d unchanged and skipped, %d failed (%d workers)'
          % (len(todo) - len(failures) + len(customs), len(skipped),
             len(failures), jobs))
    log('figbuild', 'result', figures=len(todo), skipped=len(skipped),
        failed=len(failures), jobs=jobs)
    if failures:
        print('\nFIGURE BUILD FAILED - %d figure(s):' % len(failures), file=sys.stderr)
        for f in failures:
            print('  * ' + f, file=sys.stderr)
        sys.exit(1)
    print('all figures OK')


if __name__ == '__main__':
    main()
