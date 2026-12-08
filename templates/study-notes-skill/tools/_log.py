"""_log.py - append-only run log shared by every study-notes tool.

Each tool records what it rejected and how often. retro.py aggregates the result
after delivery, so the skill can be improved from evidence about what actually went
wrong rather than from recollection at the end of a long session.

Written as JSON lines to .study-notes/run.jsonl in the working directory. Cheap,
append-only, and survives across the many invocations of a single build.
"""
import json
import os
import time

RUNDIR = os.environ.get('STUDY_NOTES_RUNDIR', '.study-notes')
LOGFILE = os.path.join(RUNDIR, 'run.jsonl')


def log(tool, event, **kw):
    try:
        os.makedirs(RUNDIR, exist_ok=True)
        rec = {'ts': round(time.time(), 1), 'tool': tool, 'event': event}
        rec.update(kw)
        with open(LOGFILE, 'a', encoding='utf-8') as fh:
            fh.write(json.dumps(rec, default=str) + '\n')
    except Exception:
        pass          # logging must never break a build
