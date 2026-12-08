#!/usr/bin/env python3
"""retro.py - post-run retrospective. Turns the run log into proposed skill changes.

    python3 tools/retro.py [--rundir .study-notes] [--json]

Run this after delivering the document. It reads .study-notes/run.jsonl - what each
tool actually rejected, how many times, and what the sources cost - and reports:

  1. how many correction rounds each stage needed, and on what
  2. where the tokens went this run
  3. concrete candidate changes to the skill, derived from the failures observed

It proposes; it does not edit the skill. Present the list, get approval, then rebuild
the bundle. Nothing here is inferred from memory: if it is not in the log, it is not
reported, and the report says so rather than guessing.
"""
import argparse
import collections
import json
import os
import sys

# Windows consoles and pipes default to cp1252; every tool prints chemistry and
# maths symbols, so force UTF-8 on the standard streams.
for _st in (sys.stdout, sys.stderr):
    if hasattr(_st, 'reconfigure'):
        _st.reconfigure(encoding='utf-8')

# error signature -> (short label, candidate change to the skill)
RULES = [
    ('inline "/" in visible text', 'inline-slash rejections',
     'The authoring pass keeps writing divisions as "a/b". If these were genuine '
     'divisions, make the {"frac":[n,d]} rule more prominent in SKILL.md. If they '
     'were false positives (units, ratios), add the pattern to SLASH_OK in build.js.'),
    ('does not exist', 'figure referenced before it was built',
     'build.js was run before figbuild.py, or a figure id is misspelt. Consider '
     'having build.js shell out to figbuild.py automatically when a PNG is missing.'),
    ('every figure needs a caption', 'uncaptioned figures',
     'Captions are being forgotten at authoring time. Add a caption placeholder to '
     'the example so the shape is copied rather than recalled.'),
    ('cells, header has', 'table row/header mismatches',
     'Wide tables are being mis-counted. Worth adding column counts to the example '
     'tables as a visible reminder.'),
    ('not one of', 'invalid callout kind',
     'The five callout kinds are being guessed. List them inline in the example.'),
    ('overflows the 0.75in margin', 'margin overflow',
     'Figure widths are too large. Lower the default width in the example and '
     'consider reducing the schema maximum below 640px.'),
    ('cantSplit', 'page-break safety regression',
     'A callout/question/solution row lost cantSplit. This is a code regression in '
     'dochelp.js, not an authoring error - fix before the next run.'),
    ('widowed heading', 'widowed headings',
     'keepNext is not holding. Check the heading helpers in dochelp.js.'),
    ('required section', 'missing required sections',
     'The document skeleton is being assembled from memory. Ship a skeleton '
     'content.d/ template in example/ so required sections start present.'),
    ('practice questions', 'too few practice questions',
     'Question count fell short. Put the minimum in the example filename or a '
     'placeholder block.'),
    ('ramp', 'difficulty ramp wrong',
     'Difficulty levels are not ramping. Add the ramp pattern to the example.'),
    ('transcript topic(s) absent', 'transcript coverage gaps',
     'Concepts from the class transcript did not reach the notes. Have the '
     'transcription subagent return topics as an explicit checklist to tick off.'),
    ('is drawn on top of geometry', 'label-on-geometry collisions',
     'Auto-placement could not find a clear slot. If the same figure recurs across '
     'runs, give its labels prefer= hints or a larger canvas in the example.'),
    ('overlaps text', 'label-on-label collisions',
     'Two labels competing for one region - usually a canvas that is too small.'),
]


def load(rundir):
    p = os.path.join(rundir, 'run.jsonl')
    if not os.path.exists(p):
        print('no run log at %s - nothing to learn from. Run the pipeline first '
              '(the tools append to it as they go).' % p, file=sys.stderr)
        sys.exit(2)
    out = []
    # encoding= is not optional: the log contains the real symbols the tools
    # rejected (fractions, degree signs, chemistry sub/superscripts), and on
    # Windows open() defaults to cp1252, which dies with UnicodeDecodeError on
    # the first one. That crash made this whole retrospective a no-op on every
    # Windows run - silently, because the caller only saw a non-zero exit.
    for line in open(p, encoding='utf-8'):
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--rundir', default='.study-notes')
    ap.add_argument('--json', action='store_true')
    a = ap.parse_args()
    recs = load(a.rundir)

    # ---- iteration counts per stage
    attempts = collections.Counter()
    for r in recs:
        if r['tool'] == 'build':
            attempts['build ' + ('OK' if r['event'] == 'built' else 'rejected')] += 1
        elif r['event'] == 'result':
            attempts['%s %s' % (r['tool'], 'OK' if not r.get('failed') else 'failed')] += 1
        elif r['event'] in ('collision', 'error'):
            attempts['figbuild ' + r['event']] += 1

    # ---- every failure detail, pooled
    details = []
    for r in recs:
        d = r.get('detail')
        if isinstance(d, list):
            details += [str(x) for x in d]
        elif isinstance(d, str):
            details.append(d)

    hits = []
    for sig, label, advice in RULES:
        n = sum(1 for d in details if sig in d)
        if n:
            hits.append((n, label, advice))
    hits.sort(reverse=True)

    # ---- token accounting from ingest
    ing = [r for r in recs if r['tool'] == 'ingest' and r['event'] == 'result']
    srcs = ing[-1]['sources'] if ing else []

    # ---- figure churn: figures that failed more than once
    figfail = collections.Counter(r.get('figure') for r in recs
                                  if r['tool'] == 'figbuild'
                                  and r['event'] in ('collision', 'error'))

    report = {
        'log_records': len(recs),
        'stage_attempts': dict(attempts),
        'repeated_failures': {k: v for k, v in figfail.items() if v > 1},
        'sources': srcs,
        'candidates': [{'observed': n, 'issue': l, 'change': c} for n, l, c in hits],
    }
    if a.json:
        print(json.dumps(report, indent=1))
        return

    print('RETROSPECTIVE  (%d log records)\n' % len(recs))

    print('Correction rounds by stage:')
    if attempts:
        for k, v in sorted(attempts.items()):
            print('  %-22s %d' % (k, v))
        rej = attempts.get('build rejected', 0)
        if rej >= 2:
            print('  -> build was rejected %d times. Splitting content into '
                  'content.d/ parts would bound how much has to be re-emitted '
                  'after each rejection.' % rej)
    else:
        print('  (none recorded)')

    if srcs:
        print('\nSource cost this run:')
        timg = 0
        for s in srcs:
            timg += (s.get('tokens') or 0) if s.get('kind') == 'images' else 0
            print('  %-46s %-6s %s%s'
                  % (str(s.get('file'))[:44], s.get('kind'),
                     ('%d dpi, ' % s['dpi']) if s.get('dpi') else '',
                     'CACHED (free)' if s.get('cached')
                     else '~%s tokens' % s.get('tokens')))
        if timg:
            print('  %d image tokens total - these must be read in a subagent, not '
                  'the main thread.' % timg)

    if report['repeated_failures']:
        print('\nFigures that failed more than once:')
        for k, v in report['repeated_failures'].items():
            print('  %s (%d attempts) - worth a permanent prefer= hint or a larger '
                  'canvas' % (k, v))

    print('\nCandidate skill changes, most-observed first:')
    if not hits:
        print('  None. No failures were logged this run - there is nothing to learn '
              'from, and no change is warranted.')
    else:
        for i, (n, label, advice) in enumerate(hits, 1):
            print('  %d. %s (seen %dx)\n     %s' % (i, label, n, advice))

    print('\nAlso record, from the session rather than the log:')
    print('  - anything you had to work around that no tool caught')
    print('  - any check that fired but was a false positive (those cost more than '
          'they save)')
    print('  - whether the transcript subagent was used, and what it cost')
    print('\nPresent this list, get approval, then rebuild the bundle. Add each '
          'accepted item to LESSONS.md so the next run starts from it.')


if __name__ == '__main__':
    main()
