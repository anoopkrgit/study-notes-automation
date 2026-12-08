"""
The committed skill bundle (templates/study-notes.skill) must be an exact build of
its source folder (templates/study-notes-skill/). The pipeline syncs from the zip,
but people edit the folder; without this check, an edit that skips the rebuild
silently never reaches a run.
"""
from __future__ import annotations

import importlib.util
import zipfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "build_skill_bundle", ROOT_DIR / "scripts" / "build_skill_bundle.py")
bsb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bsb)


def test_bundle_matches_source_folder():
    src, bundle = bsb.source_files(), bsb.bundle_files()
    missing = sorted(set(src) - set(bundle))
    extra = sorted(set(bundle) - set(src))
    changed = sorted(n for n in set(src) & set(bundle) if src[n] != bundle[n])
    assert not (missing or extra or changed), (
        "templates/study-notes.skill is out of date with templates/study-notes-skill/ "
        "- run: python scripts/build_skill_bundle.py\n"
        f"  only in folder: {missing}\n  only in zip: {extra}\n  differ: {changed}")


def test_skill_sources_use_lf_line_endings():
    # The skill's tools run under WSL too; CRLF crept in once via Windows text-mode
    # writes. .gitattributes keeps git from adding it; this catches editors.
    crlf = sorted(n for n, b in bsb.source_files().items() if b"\r\n" in b)
    assert not crlf, f"CRLF line endings in skill sources: {crlf}"


def test_build_is_reproducible_and_complete(tmp_path):
    files = {"SKILL.md": b"# s\n", "lib/a.py": b"x = 1\n", "tools/b/c.py": b""}
    one, two = bsb.build_bytes(files), bsb.build_bytes(files)
    assert one == two
    p = tmp_path / "t.skill"
    p.write_bytes(one)
    with zipfile.ZipFile(p) as z:
        names = z.namelist()
    assert {"lib/", "tools/", "tools/b/"} <= set(names)
    assert bsb.bundle_files(p) == files


def test_sync_litter_is_excluded(tmp_path):
    (tmp_path / "lib" / "__pycache__").mkdir(parents=True)
    (tmp_path / "SKILL.md").write_bytes(b"x\n")
    (tmp_path / "desktop.ini").write_bytes(b"y")
    (tmp_path / ".synced_from").write_bytes(b"z")
    (tmp_path / "lib" / "__pycache__" / "m.cpython-312.pyc").write_bytes(b"\0")
    assert set(bsb.source_files(tmp_path)) == {"SKILL.md"}
