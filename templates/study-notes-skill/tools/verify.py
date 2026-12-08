#!/usr/bin/env python3
"""verify.py - independently recompute every numeric answer in content.json.

    python3 tools/verify.py content.json

This is the check that earned its keep on the first run: it caught a board slip where
the class wrote theta = 18 degrees when (180 - 160) / 2 = 10. The notes shipped the
correct 10 and used the discrepancy to teach substitution-checking.

Declare checks as data, not as a bespoke script:

    "checks": [
      {"id": "WE10.5 ABO", "expr": "(180 - 160) / 2", "expect": 10,
       "note": "board wrote 18"},
      {"id": "Q18 tangent", "expr": "sqrt(13**2 - 11**2)", "expect": "4*sqrt(3)"}
    ]

`expect` may itself be an expression, so exact surds stay exact.
"""
import argparse
import json
import os
import math
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _log import log

# Windows consoles and pipes default to cp1252; every tool prints chemistry and
# maths symbols, so force UTF-8 on the standard streams.
for _st in (sys.stdout, sys.stderr):
    if hasattr(_st, 'reconfigure'):
        _st.reconfigure(encoding='utf-8')

ENV = {k: getattr(math, k) for k in
       ('sqrt', 'pi', 'sin', 'cos', 'tan', 'asin', 'acos', 'atan', 'atan2',
        'degrees', 'radians', 'hypot', 'log', 'exp', 'fabs', 'floor', 'ceil')}
ENV.update({'abs': abs, 'round': round, 'min': min, 'max': max, 'sum': sum})


def ev(x):
    if isinstance(x, (int, float)):
        return float(x)
    return float(eval(str(x), {'__builtins__': {}}, ENV))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('content')
    ap.add_argument('--tol', type=float, default=1e-6)
    a = ap.parse_args()

    norm = os.path.join('.study-notes', 'content.normalized.json')
    src = norm if os.path.exists(norm) else a.content
    checks = json.load(open(src, encoding='utf-8')).get('checks', [])
    if not checks:
        print('no "checks" array in content.json - every worked example and practice '
              'answer should have one', file=sys.stderr)
        sys.exit(1)

    fails = []
    for c in checks:
        try:
            got, want = ev(c['expr']), ev(c['expect'])
        except Exception as e:
            fails.append('%s: could not evaluate (%s: %s)' % (c.get('id', '?'),
                                                              type(e).__name__, e))
            continue
        if abs(got - want) > a.tol:
            fails.append('%s: %s = %.10g, expected %s = %.10g%s'
                         % (c.get('id', '?'), c['expr'], got, c['expect'], want,
                            '  [%s]' % c['note'] if c.get('note') else ''))

    log('verify', 'result', checks=len(checks), failed=len(fails), detail=fails[:12])
    print('%d checks, %d failed' % (len(checks), len(fails)))
    for f in fails:
        print('  FAIL ' + f)
    sys.exit(1 if fails else 0)


if __name__ == '__main__':
    main()
