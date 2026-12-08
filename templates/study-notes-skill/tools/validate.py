#!/usr/bin/env python3
"""validate.py - structural gate. Fails in under a second, before anything is built.

    python3 tools/validate.py content.json  --schema schema/content.schema.json
    python3 tools/validate.py figures.json  --schema schema/figures.schema.json
    python3 tools/validate.py content.d/07_part.json      (a part: meta not required)

Terse blocks (["p", ...]) are first normalised by `node lib/build.js --check`, the one
normaliser the pipeline has, and the schema is then applied to its output. A Python
copy of the terse table would drift from build.js; this cannot. Needs node and the
docx module on NODE_PATH, exactly like the build itself.

build.js and figbuild.py both run their own semantic checks (does the figure file
exist, is the callout kind real, do the table rows match the header). This adds the
cheap structural pass in front, so a malformed document fails with a JSON path
instead of a stack trace forty seconds into a build.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile

# Windows consoles and pipes default to cp1252; every tool prints chemistry and
# maths symbols, so force UTF-8 on the standard streams.
for _st in (sys.stdout, sys.stderr):
    if hasattr(_st, 'reconfigure'):
        _st.reconfigure(encoding='utf-8')

DEFAULTS = {'content': 'content.schema.json', 'figures': 'figures.schema.json'}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('doc')
    ap.add_argument('--schema')
    a = ap.parse_args()

    schema = a.schema
    key = 'figures' if 'figure' in os.path.basename(a.doc) else 'content'
    if not schema:
        here = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            'schema')
        schema = os.path.join(here, DEFAULTS[key])

    try:
        import jsonschema
    except ImportError:
        print('jsonschema not installed; skipping structural validation '
              '(build.js still validates semantically)', file=sys.stderr)
        json.load(open(a.doc, encoding='utf-8'))
        print('%s: JSON parses' % a.doc)
        return

    doc = json.load(open(a.doc, encoding='utf-8'))
    sch = json.load(open(schema, encoding='utf-8'))
    if key == 'content':
        if 'meta' not in doc:
            # a content.d part: meta lives in whichever part declares it
            sch['required'] = [r for r in sch.get('required', []) if r != 'meta']
        if any(isinstance(b, list) for b in doc.get('blocks', [])):
            doc = normalise(a.doc)
    v = jsonschema.Draft7Validator(sch)
    errs = sorted(v.iter_errors(doc), key=lambda e: list(e.absolute_path))
    for e in errs[:25]:
        path = '/'.join(str(p) for p in e.absolute_path) or '(root)'
        print('  FAIL %s: %s' % (path, e.message[:160]))
    print('%s: %d structural error(s)' % (a.doc, len(errs)))
    sys.exit(1 if errs else 0)


def normalise(path):
    """Run build.js --check on a terse document; return the normalised JSON."""
    build = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         'lib', 'build.js')
    fd, out = tempfile.mkstemp(suffix='.json')
    os.close(fd)
    try:
        r = subprocess.run(['node', build, path, '--check', '--normalized-out', out],
                           capture_output=True, text=True, encoding='utf-8')
        if r.returncode:
            sys.stderr.write(r.stdout + r.stderr)
            print('%s: build.js --check rejected the terse content (see above)' % path)
            sys.exit(1)
        return json.load(open(out, encoding='utf-8'))
    finally:
        os.remove(out)


if __name__ == '__main__':
    main()
