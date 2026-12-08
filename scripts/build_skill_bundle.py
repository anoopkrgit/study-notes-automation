#!/usr/bin/env python3
"""build_skill_bundle.py -- zip templates/study-notes-skill/ into templates/study-notes.skill.

    python scripts/build_skill_bundle.py           # rebuild the bundle
    python scripts/build_skill_bundle.py --check   # exit 1 if the bundle is out of date

templates/study-notes-skill/ is the source: edit the skill there, then rebuild. The
.skill zip is what the pipeline syncs from (config CLAUDE_SKILL_SOURCE_GLOB =
templates/*.skill), so both are committed together. tests/test_skill_bundle.py fails
if they drift apart.

The zip is reproducible: entries are sorted and every timestamp is fixed, so rebuilding
an unchanged folder gives an identical file. The sync's freshness stamp is the zip's
mtime, so the bundle is only rewritten when its contents actually change; a no-op
rebuild leaves the installed copies alone.
"""
from __future__ import annotations

import argparse
import io
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "templates" / "study-notes-skill"
OUT = ROOT / "templates" / "study-notes.skill"

# Sync-client and runtime litter that must never reach the bundle.
EXCLUDE_NAMES = {"desktop.ini", "Thumbs.db", ".DS_Store", ".synced_from"}
EXCLUDE_DIRS = {"__pycache__", ".study-notes"}
FIXED_TIME = (1980, 1, 1, 0, 0, 0)


def source_files(src: Path = SRC) -> dict[str, bytes]:
    """Map of bundle-relative path -> bytes, for every file that belongs in the bundle."""
    if not src.is_dir():
        raise FileNotFoundError(f"skill source folder not found: {src}")
    files = {}
    for p in sorted(src.rglob("*")):
        rel = p.relative_to(src)
        if any(part in EXCLUDE_DIRS for part in rel.parts):
            continue
        if p.is_file() and p.name not in EXCLUDE_NAMES and p.suffix != ".pyc":
            files[rel.as_posix()] = p.read_bytes()
    return files


def bundle_files(bundle: Path = OUT) -> dict[str, bytes]:
    """Map of path -> bytes for every file entry in an existing bundle."""
    with zipfile.ZipFile(bundle) as z:
        return {n: z.read(n) for n in z.namelist() if not n.endswith("/")}


def build_bytes(files: dict[str, bytes]) -> bytes:
    """A reproducible zip of `files`, with an explicit entry for every directory."""
    dirs = sorted({"/".join(n.split("/")[:i]) + "/"
                   for n in files for i in range(1, n.count("/") + 1)})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for d in dirs:
            z.writestr(zipfile.ZipInfo(d, FIXED_TIME), b"")
        for name in sorted(files):
            info = zipfile.ZipInfo(name, FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, files[name])
    return buf.getvalue()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true",
                    help="report whether the bundle matches the folder; write nothing")
    a = ap.parse_args()

    files = source_files()
    in_sync = OUT.exists() and bundle_files() == files
    if a.check:
        print("bundle is up to date" if in_sync
              else f"bundle is OUT OF DATE - run: python {Path(__file__).relative_to(ROOT).as_posix()}")
        return 0 if in_sync else 1
    if in_sync:
        print(f"{OUT.name} already matches {SRC.name}/ ({len(files)} files); not rewritten")
        return 0
    OUT.write_bytes(build_bytes(files))
    print(f"wrote {OUT.relative_to(ROOT).as_posix()}: {len(files)} files from {SRC.name}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
