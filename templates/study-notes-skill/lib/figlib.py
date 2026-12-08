"""figlib - geometry-aware drawing primitives for study-notes figures.

Three layers:

  1. primitives   circle, seg, dot, lab, arcmark, rightangle, tick, arrow, callout,
                  arcband, title - unchanged signatures, safe for hand-written figures.
  2. geometry     pt, foot, line_inter, ray_circle, tangent_pts, midpoint,
                  circumcenter, incenter, reflect, perp_bisector, poly
                  - points are SOLVED, never eyeballed.
  3. auto-layout  alabel() queues a label; save(strict=True) places every queued label
                  in the least-colliding slot and RAISES CollisionError if any label
                  still overlaps geometry or another label.

Layer 3 is the point of this library. Hand-tuned dx/dy label offsets caused 4 of the
13 defects in the first production run, each costing a render plus a contact-sheet read.
With alabel() those become build-time errors carrying exact diagnostics.

Usage:
    from figlib import *
    fig, ax = newax(6.4, 4.2, (-2.0, 2.0), (-1.8, 1.8))
    O = (0, 0); A = pt(200); B = pt(-20); M = foot(O, A, B)
    circle(ax, O, 1.0); seg(ax, A, B, GREEN); seg(ax, O, M, RED, ls='--')
    rightangle(ax, M, O, A)
    for p, t in [(O,'O'), (A,'A'), (B,'B'), (M,'M')]:
        dot(ax, p); alabel(ax, p, t)
    save(fig, 'f05_perpchord')
"""

import json
import sys
import os
import warnings

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import (Arc, FancyArrowPatch, Circle as MCircle, Polygon,
                                Wedge, Rectangle)

# Windows consoles and pipes default to cp1252; every tool prints chemistry and
# maths symbols, so force UTF-8 on the standard streams.
for _st in (sys.stdout, sys.stderr):
    if hasattr(_st, 'reconfigure'):
        _st.reconfigure(encoding='utf-8')

# ---------------------------------------------------------------- palette
NAVY = '#1F4E79'
BLUE = '#2E75B6'
RED = '#C00000'
GREEN = '#1B7F3B'
ORANGE = '#E07B00'
GREY = '#666666'
PURPLE = '#7030A0'

COLORS = {'navy': NAVY, 'blue': BLUE, 'red': RED, 'green': GREEN,
          'orange': ORANGE, 'grey': GREY, 'gray': GREY, 'purple': PURPLE,
          'black': 'black'}

plt.rcParams.update({
    'font.family': 'DejaVu Sans',
    'font.size': 11,
    'savefig.dpi': 200,
    'figure.facecolor': 'white',
    'savefig.facecolor': 'white',
})

OUTDIR = os.environ.get('FIGLIB_OUT', 'figs')

# Tolerance knobs - tuned so "label sits near a line" passes but genuine
# overprinting fails. Override via env if a chapter needs it.
TXT_OVERLAP_MAX = float(os.environ.get('FIGLIB_TXT_OVERLAP', '0.12'))
# Geometry must not pass through the CORE of a text box. Absolute hit counts are
# useless here: a one-letter label like 'P' is only ~3 samples wide, so any fixed
# threshold either misses it or spams false positives on long labels. We instead
# shrink each bbox to its core and forbid any geometry inside.
GEO_CORE = float(os.environ.get('FIGLIB_GEO_CORE', '0.55'))
GEO_HITS_MAX = int(os.environ.get('FIGLIB_GEO_HITS', '0'))


class CollisionError(RuntimeError):
    """Raised by save(strict=True) when labels overprint geometry or each other."""


def col(c):
    """Accept 'red' or '#C00000' interchangeably."""
    if c is None:
        return None
    return COLORS.get(c, c)


# ---------------------------------------------------------------- canvas
def newax(w=6.0, h=4.0, xlim=(-1.4, 1.4), ylim=(-1.3, 1.3)):
    fig, ax = plt.subplots(figsize=(w, h))
    ax.set_aspect('equal')
    ax.set_xlim(*xlim)
    ax.set_ylim(*ylim)
    ax.axis('off')
    fig._figlib_labels = []
    return fig, ax


def newgrid(nrows, ncols, w=7.2, h=3.6, xlim=(-1.5, 1.5), ylim=(-1.5, 1.5)):
    """Multi-panel figure. Returns (fig, [ax, ...]) with all panels equal-aspect."""
    fig, axs = plt.subplots(nrows, ncols, figsize=(w, h))
    axs = np.atleast_1d(axs).ravel()
    for ax in axs:
        ax.set_aspect('equal')
        ax.axis('off')
        ax.set_xlim(*xlim)
        ax.set_ylim(*ylim)
    fig._figlib_labels = []
    return fig, list(axs)


# ------------------------------------------- geometry (solved, not eyeballed)
def pt(theta_deg, r=1.0, c=(0, 0)):
    """Point on a circle at theta degrees."""
    t = np.radians(theta_deg)
    return (c[0] + r * np.cos(t), c[1] + r * np.sin(t))


P = pt  # backwards-compatible alias


def _v(p):
    return np.asarray(p, dtype=float)


def midpoint(a, b):
    return tuple((_v(a) + _v(b)) / 2)


def dist(a, b):
    return float(np.linalg.norm(_v(b) - _v(a)))


def ang(a, b):
    """Angle in degrees of the vector a->b."""
    d = _v(b) - _v(a)
    return float(np.degrees(np.arctan2(d[1], d[0])) % 360)


def foot(p, a, b):
    """Foot of the perpendicular from p onto the infinite line ab."""
    a, b, p = _v(a), _v(b), _v(p)
    d = b - a
    t = np.dot(p - a, d) / np.dot(d, d)
    return tuple(a + t * d)


def reflect(p, a, b):
    """Mirror p across line ab."""
    f = _v(foot(p, a, b))
    return tuple(2 * f - _v(p))


def line_inter(a, b, c, d):
    """Intersection of infinite lines ab and cd. None if parallel."""
    a, b, c, d = _v(a), _v(b), _v(c), _v(d)
    r, s = b - a, d - c
    den = r[0] * s[1] - r[1] * s[0]
    if abs(den) < 1e-12:
        return None
    t = ((c - a)[0] * s[1] - (c - a)[1] * s[0]) / den
    return tuple(a + t * r)


def perp_bisector(a, b, half=2.0):
    """Two points spanning the perpendicular bisector of segment ab."""
    m = _v(midpoint(a, b))
    d = _v(b) - _v(a)
    n = np.array([-d[1], d[0]])
    n = n / np.linalg.norm(n)
    return tuple(m - n * half), tuple(m + n * half)


def ray_circle(a, b, c=(0, 0), r=1.0):
    """Intersections of the infinite line a->b with circle (c, r), ordered along a->b.

    This is the solver that fixes 'secant endpoints are not actually collinear'.
    Returns [] when the line misses the circle.
    """
    a, b, c = _v(a), _v(b), _v(c)
    d = b - a
    f = a - c
    A = np.dot(d, d)
    B = 2 * np.dot(f, d)
    C = np.dot(f, f) - r * r
    disc = B * B - 4 * A * C
    if disc < 0:
        return []
    sq = np.sqrt(disc)
    ts = sorted([(-B - sq) / (2 * A), (-B + sq) / (2 * A)])
    return [tuple(a + t * d) for t in ts]


def circle_circle(c1, r1, c2, r2):
    """Intersections of two circles, or [] if none."""
    c1, c2 = _v(c1), _v(c2)
    d = np.linalg.norm(c2 - c1)
    if d < 1e-12 or d > r1 + r2 or d < abs(r1 - r2):
        return []
    a = (r1 * r1 - r2 * r2 + d * d) / (2 * d)
    h2 = r1 * r1 - a * a
    if h2 < 0:
        return []
    h = np.sqrt(h2)
    m = c1 + a * (c2 - c1) / d
    perp = np.array([-(c2 - c1)[1], (c2 - c1)[0]]) / d
    return [tuple(m + h * perp), tuple(m - h * perp)]


def tangent_pts(p, c=(0, 0), r=1.0):
    """The two points where tangents from external point p touch circle (c, r)."""
    p, c = _v(p), _v(c)
    d = np.linalg.norm(p - c)
    if d <= r + 1e-12:
        raise ValueError('tangent_pts: point is not outside the circle (d=%.4f, r=%.4f)' % (d, r))
    return circle_circle(c, r, tuple(midpoint(p, c)), d / 2)


def tangent_len(p, c=(0, 0), r=1.0):
    return float(np.sqrt(dist(p, c) ** 2 - r * r))


def circumcenter(a, b, c):
    p1, p2 = perp_bisector(a, b)
    q1, q2 = perp_bisector(b, c)
    o = line_inter(p1, p2, q1, q2)
    if o is None:
        raise ValueError('circumcenter: points are collinear')
    return o


def incenter(a, b, c):
    A, B, C = _v(a), _v(b), _v(c)
    la, lb, lc = dist(B, C), dist(A, C), dist(A, B)
    return tuple((la * A + lb * B + lc * C) / (la + lb + lc))


def poly(n, r=1.0, start=90.0, c=(0, 0)):
    """Vertices of a regular n-gon inscribed in circle (c, r)."""
    return [pt(start + k * 360.0 / n, r, c) for k in range(n)]


def along(a, b, t):
    """Point a fraction t of the way from a to b."""
    return tuple(_v(a) + t * (_v(b) - _v(a)))


def offset(p, dx=0.0, dy=0.0):
    return (p[0] + dx, p[1] + dy)


# ---------------------------------------------------------------- primitives
def circle(ax, c=(0, 0), r=1.0, color=NAVY, lw=2.0, ls='-', zorder=2):
    ax.add_patch(MCircle(c, r, fill=False, ec=col(color), lw=lw, ls=ls, zorder=zorder))


def seg(ax, a, b, color=RED, lw=1.8, ls='-', zorder=3):
    ax.plot([a[0], b[0]], [a[1], b[1]], color=col(color), lw=lw, ls=ls,
            zorder=zorder, solid_capstyle='round')


def ray(ax, a, b, extend=0.35, color=GREY, lw=1.4, ls='-', zorder=3):
    """Segment a-b extended past b by `extend` of its own length."""
    d = _v(b) - _v(a)
    e = _v(b) + d * extend
    seg(ax, a, tuple(e), color=color, lw=lw, ls=ls, zorder=zorder)


def dot(ax, p, color=NAVY, s=26, zorder=6):
    ax.scatter([p[0]], [p[1]], s=s, color=col(color), zorder=zorder)


def lab(ax, p, txt, dx=0.0, dy=0.0, color='black', size=11, weight='bold',
        ha='center', va='center'):
    """Manually positioned label. Prefer alabel() - this one you have to tune."""
    return ax.text(p[0] + dx, p[1] + dy, txt, color=col(color), fontsize=size,
                   fontweight=weight, ha=ha, va=va, zorder=8)


def arcmark(ax, v, p1, p2, r=0.22, color=ORANGE, lw=1.6, text=None, tr=None,
            tsize=10, tcolor=None, nticks=1, gap=0.035, reflex=False):
    """Angle arc at vertex v between rays v->p1 and v->p2.

    reflex=True draws the >180-degree arc and puts the text at ITS midpoint -
    needed when the reflex central angle is the one being taught.
    """
    a1, a2 = ang(v, p1), ang(v, p2)
    big = (a2 - a1) % 360 > 180
    if big != reflex:
        a1, a2 = a2, a1
    for k in range(nticks):
        rr = r + k * gap
        ax.add_patch(Arc(v, 2 * rr, 2 * rr, theta1=a1, theta2=a2,
                         color=col(color), lw=lw, zorder=5))
    if text:
        mid = np.radians(a1 + ((a2 - a1) % 360) / 2.0)
        rr = tr if tr else r + 0.17
        ax.text(v[0] + rr * np.cos(mid), v[1] + rr * np.sin(mid), text,
                color=col(tcolor or color), fontsize=tsize, ha='center', va='center',
                zorder=8, fontweight='bold')


def rightangle(ax, v, p1, p2, size=0.09, color=GREEN, lw=1.5):
    u1 = _v(p1) - _v(v)
    u1 = u1 / np.linalg.norm(u1)
    u2 = _v(p2) - _v(v)
    u2 = u2 / np.linalg.norm(u2)
    a = _v(v) + u1 * size
    b = _v(v) + u2 * size
    c = a + u2 * size
    ax.plot([a[0], c[0], b[0]], [a[1], c[1], b[1]], color=col(color), lw=lw, zorder=5)


def tick(ax, a, b, n=1, color=RED, size=0.06, gap=0.045):
    """Congruence tick marks on segment a-b."""
    a, b = _v(a), _v(b)
    d = b - a
    L = np.linalg.norm(d)
    u = d / L
    nrm = np.array([-u[1], u[0]])
    mid = (a + b) / 2
    for k in range(n):
        off = (k - (n - 1) / 2.0) * gap
        cpt = mid + u * off
        ax.plot([cpt[0] - nrm[0] * size, cpt[0] + nrm[0] * size],
                [cpt[1] - nrm[1] * size, cpt[1] + nrm[1] * size],
                color=col(color), lw=1.5, zorder=6)


def arrow(ax, a, b, color=GREY, lw=1.3, style='-|>', ms=10, ls='-'):
    ax.add_patch(FancyArrowPatch(a, b, arrowstyle=style, mutation_scale=ms,
                                 color=col(color), lw=lw, linestyle=ls,
                                 shrinkA=0, shrinkB=0, zorder=7))


def callout(ax, tip, textpos, txt, color=GREY, size=9.5, ha='center', boxc='#FFF8E1',
            edge=None, va='center'):
    """Leader-line callout: arrow from textpos to tip, boxed text."""
    arrow(ax, textpos, tip, color=col(color), lw=1.0, ms=8)
    return ax.text(textpos[0], textpos[1], txt, fontsize=size, ha=ha, va=va,
                   color=col(color), zorder=9,
                   bbox=dict(boxstyle='round,pad=0.28', fc=boxc,
                             ec=col(edge) or col(color), lw=0.8))


def arcband(ax, c, r, t1, t2, color=GREEN, lw=4.0, alpha=0.9):
    ax.add_patch(Arc(c, 2 * r, 2 * r, theta1=t1, theta2=t2, color=col(color),
                     lw=lw, alpha=alpha, zorder=4))


def wedge(ax, c, r, t1, t2, color='#FFD9D9', zorder=1):
    ax.add_patch(Wedge(c, r, t1, t2, color=color, zorder=zorder))


def title(ax, txt, size=11.5, pad=10):
    ax.set_title(txt, color=NAVY, fontsize=size, fontweight='bold', pad=pad)


def suptitle(fig, txt, size=11.5, y=1.02):
    fig.suptitle(txt, color=NAVY, fontsize=size, fontweight='bold', y=y)


# ------------------------------------------ auto-placed labels + collision QA
_DIRS8 = [0, 45, 90, 135, 180, 225, 270, 315]


def alabel(ax, p, txt, color='black', size=11, weight='bold', r=0.15,
           prefer=None, avoid=None):
    """Queue a label for automatic placement near point p.

    prefer : optional list of compass degrees to try first, e.g. [90, 45] for
             "above, or above-right". The placer still falls back to all 8.
    avoid  : optional list of extra (x, y) data points to treat as obstacles.
    """
    fig = ax.get_figure()
    if not hasattr(fig, '_figlib_labels'):
        fig._figlib_labels = []
    fig._figlib_labels.append(dict(ax=ax, p=(float(p[0]), float(p[1])), txt=txt,
                                   color=col(color), size=size, weight=weight,
                                   r=r, prefer=prefer or [], avoid=avoid or []))


def _sample_path(verts, step=3.0):
    """Densify a polyline in display space so we can test point-in-bbox."""
    out = []
    verts = np.asarray(verts, dtype=float)
    for i in range(len(verts) - 1):
        a, b = verts[i], verts[i + 1]
        L = float(np.hypot(b[0] - a[0], b[1] - a[1]))
        if not np.isfinite(L):
            continue
        n = max(2, min(400, int(L / step)))
        for t in np.linspace(0.0, 1.0, n):
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    if len(verts) == 1:
        out.append((float(verts[0][0]), float(verts[0][1])))
    return out


def _subpaths(path):
    """Split a display-space Path into the polylines it actually draws.

    Path.cleaned() ends every path with a STOP vertex at (0, 0), and a CLOSEPOLY
    vertex carries no real coordinate. Joining vertices blindly drew a phantom
    segment from each shape to the display origin (the figure's bottom-left
    corner), so any label on that ray was reported as colliding. Here STOP ends
    the path, CLOSEPOLY closes back to its own subpath's start, and MOVETO starts a
    new polyline instead of being joined to the previous one.
    """
    from matplotlib.path import Path as MPath
    verts = np.asarray(path.vertices, dtype=float)
    codes = path.codes
    if codes is None:
        codes = [MPath.MOVETO] + [MPath.LINETO] * (len(verts) - 1)
    lines, cur, start = [], [], None
    for v, c in zip(verts, codes):
        if c == MPath.STOP:
            break
        if c == MPath.MOVETO:
            if len(cur) > 1:
                lines.append(cur)
            cur, start = [v], v
        elif c == MPath.CLOSEPOLY:
            if start is not None:
                cur.append(start)
        elif np.all(np.isfinite(v)):
            cur.append(v)
    if len(cur) > 1:
        lines.append(cur)
    return lines


def _collection_points(cl):
    """Sample what a collection actually draws, in display space.

    A scatter (PathCollection) draws one marker per offset, so its offsets are its
    geometry. Every other collection (PolyCollection fills, LineCollection, vlines)
    draws its own paths, and its offsets are only a translation - often the default
    (0, 0), which used to be sampled as a stray point at the data origin while the
    drawn outline itself was never sampled.
    """
    from matplotlib.collections import PathCollection
    off = cl.get_offsets()
    otr = cl.get_offset_transform()
    if isinstance(cl, PathCollection):
        if off is None or not len(off):
            return []
        return [tuple(q) for q in otr.transform(off)]
    tr = cl.get_transform()
    shifts = otr.transform(off) if off is not None and len(off) else np.zeros((1, 2))
    pts = []
    for i, p in enumerate(cl.get_paths()):
        s = shifts[i % len(shifts)]
        for line in _subpaths(p.cleaned(transform=tr, curves=False)):
            pts += _sample_path(np.asarray(line) + s)
    return pts


def _geometry_points(ax, renderer):
    """All drawn geometry, sampled into display-space points."""
    pts = []
    for ln in ax.lines:
        xy = ln.get_xydata()
        if len(xy):
            pts += _sample_path(ax.transData.transform(xy))
    for pa in ax.patches:
        try:
            # Patch.get_transform() already includes get_patch_transform(); adding it
            # again sampled Circles, Ellipses and Rectangles at the wrong size/place.
            tr = pa.get_transform()
            path = pa.get_path().cleaned(transform=tr, curves=False)
            for line in _subpaths(path):
                pts += _sample_path(line)
        except Exception:
            continue
    for cl in ax.collections:
        try:
            pts += _collection_points(cl)
        except Exception:
            continue
    return pts


def _bbox_of(t, renderer):
    try:
        return t.get_window_extent(renderer=renderer)
    except Exception:
        return None


def _overlap_area(b1, b2):
    dx = min(b1.x1, b2.x1) - max(b1.x0, b2.x0)
    dy = min(b1.y1, b2.y1) - max(b1.y0, b2.y0)
    return dx * dy if (dx > 0 and dy > 0) else 0.0


def _core(bbox, f=None):
    """Shrink a bbox to its central fraction f (area-preserving centre)."""
    from matplotlib.transforms import Bbox
    f = GEO_CORE if f is None else f
    cx, cy = (bbox.x0 + bbox.x1) / 2.0, (bbox.y0 + bbox.y1) / 2.0
    hw, hh = bbox.width * f / 2.0, bbox.height * f / 2.0
    return Bbox.from_extents(cx - hw, cy - hh, cx + hw, cy + hh)


def _hits_in(bbox, pts, pad=2.0):
    n = 0
    for x, y in pts:
        if (bbox.x0 - pad) <= x <= (bbox.x1 + pad) and (bbox.y0 - pad) <= y <= (bbox.y1 + pad):
            n += 1
    return n


def _place_labels(fig):
    """Place every queued label in its least-colliding slot."""
    queued = getattr(fig, '_figlib_labels', [])
    if not queued:
        return
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()

    per_ax = {}
    for item in queued:
        per_ax.setdefault(id(item['ax']), []).append(item)

    for _, items in per_ax.items():
        ax = items[0]['ax']
        geo = _geometry_points(ax, renderer)
        fixed = [b for b in (_bbox_of(t, renderer) for t in ax.texts) if b is not None]
        placed = []
        for item in items:
            extra = [tuple(q) for q in ax.transData.transform(item['avoid'])] if item['avoid'] else []
            t = ax.text(item['p'][0], item['p'][1], item['txt'], color=item['color'],
                        fontsize=item['size'], fontweight=item['weight'],
                        ha='center', va='center', zorder=9)
            order = list(item['prefer']) + [d for d in _DIRS8 if d not in item['prefer']]
            best_score, best_xy = None, None
            for mult in (1.0, 1.45, 2.0):
                for k, deg in enumerate(order):
                    a = np.radians(deg)
                    rr = item['r'] * mult
                    x = item['p'][0] + rr * np.cos(a)
                    y = item['p'][1] + rr * np.sin(a)
                    t.set_position((x, y))
                    fig.canvas.draw()
                    bb = _bbox_of(t, renderer)
                    if bb is None:
                        continue
                    score = (_hits_in(_core(bb), geo + extra) * 6.0
                             + _hits_in(bb, geo + extra) * 0.05
                             + sum(_overlap_area(bb, o) for o in fixed + placed) / 40.0
                             + k * 0.15 + (mult - 1.0) * 3.0)
                    if best_score is None or score < best_score:
                        best_score, best_xy = score, (x, y)
                if best_score is not None and best_score < 1.0:
                    break
            if best_xy:
                t.set_position(best_xy)
            fig.canvas.draw()
            bb = _bbox_of(t, renderer)
            if bb is not None:
                placed.append(bb)
            item['artist'] = t
    fig._figlib_labels = []


def check_collisions(fig, name='<figure>'):
    """Return a list of human-readable collision complaints."""
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    problems = []
    for ax in fig.axes:
        boxes = []
        for t in ax.texts:
            if not t.get_text().strip():
                continue
            b = _bbox_of(t, renderer)
            if b is not None and b.width > 0 and b.height > 0:
                boxes.append((t, b))
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                (t1, b1), (t2, b2) = boxes[i], boxes[j]
                ov = _overlap_area(b1, b2)
                if ov <= 0:
                    continue
                frac = ov / max(1.0, min(b1.width * b1.height, b2.width * b2.height))
                if frac > TXT_OVERLAP_MAX:
                    problems.append(
                        "text %r overlaps text %r by %.0f%%"
                        % (_short(t1.get_text()), _short(t2.get_text()), 100 * frac))
        geo = _geometry_points(ax, renderer)
        for t, b in boxes:
            if t.get_bbox_patch() is not None:
                continue          # boxed callouts are opaque by design
            n = _hits_in(_core(b), geo, pad=0.0)
            if n > GEO_HITS_MAX:
                problems.append(
                    "text %r is drawn on top of geometry (%d sample points inside "
                    "the middle %.0f%% of its box)"
                    % (_short(t.get_text()), n, 100 * GEO_CORE))
    return problems


def _short(s, n=28):
    s = ' '.join(s.split())
    return s if len(s) <= n else s[: n - 1] + '...'


# ---------------------------------------------------------------- save
_REPORT = []


def save(fig, name, strict=True, tight=True, pad=0.10):
    """Place queued labels, run collision QA, write figs/<name>.png.

    strict=True raises CollisionError instead of silently emitting a broken figure.
    Set FIGLIB_STRICT=0 in the environment to downgrade every failure to a warning.
    """
    _place_labels(fig)
    problems = check_collisions(fig, name)
    if problems:
        if strict and os.environ.get('FIGLIB_STRICT', '1') != '0':
            plt.close(fig)
            raise CollisionError(
                "figure %r has %d layout problem(s):\n  - %s\n"
                "Fix by giving the label a `prefer=` direction, enlarging the canvas "
                "(newax w/h or xlim/ylim), or moving the colliding text."
                % (name, len(problems), "\n  - ".join(problems)))
        for p in problems:
            warnings.warn('%s: %s' % (name, p))
    os.makedirs(OUTDIR, exist_ok=True)
    if tight:
        try:
            fig.tight_layout(pad=0.4)
        except Exception:
            pass
    path = os.path.join(OUTDIR, name + '.png')
    fig.savefig(path, bbox_inches='tight', pad_inches=pad)
    plt.close(fig)
    _REPORT.append({'id': name, 'path': path, 'problems': problems})
    print('  -> %s%s' % (name, '  [%d warning(s)]' % len(problems) if problems else ''))
    return path


def write_report(path=None):
    path = path or os.path.join(OUTDIR, '_figreport.json')
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(_REPORT, fh, indent=1)
    bad = sum(1 for r in _REPORT if r['problems'])
    print('figures: %d written, %d with layout warnings' % (len(_REPORT), bad))
    return path
