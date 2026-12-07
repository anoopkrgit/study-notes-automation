"""
Tests for the native-Windows support paths added in
docs/windows-native-support-plan.md:

  - src/common/skill_package.locked_refresh (fcntl/msvcrt lock branch)
  - func_tools_and_utils._run_windows_builtin (ls/cat/cp/mv/mkdir emulation)

The emulation helper is pure Python and OS-independent, so these tests
exercise it directly on any platform (the real dispatch is gated on
platform.system() == "Windows", which is covered by test_tool_bash_dispatch).
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "config"))
sys.path.insert(0, str(ROOT_DIR))

from unittest.mock import patch


# --- locked_refresh -------------------------------------------------------

def test_locked_refresh_runs_when_stale(tmp_path):
    from src.common import skill_package
    calls = []
    skill_package.locked_refresh(
        tmp_path / "x.lock", lambda: False, lambda: calls.append("ran")
    )
    assert calls == ["ran"]


def test_locked_refresh_skips_when_fresh(tmp_path):
    from src.common import skill_package
    calls = []
    skill_package.locked_refresh(
        tmp_path / "x.lock", lambda: True, lambda: calls.append("ran")
    )
    assert calls == []


# --- _run_windows_builtin -------------------------------------------------

def _F():
    from src import func_tools_and_utils as F
    return F


def test_builtin_mkdir_p(tmp_path):
    F = _F()
    out = F._run_windows_builtin(["mkdir", "-p", "a/b/c"], str(tmp_path))
    assert "cleanly" in out
    assert (tmp_path / "a" / "b" / "c").is_dir()


def test_builtin_cat(tmp_path):
    F = _F()
    (tmp_path / "f.txt").write_text("hello\nworld\n")
    assert F._run_windows_builtin(["cat", "f.txt"], str(tmp_path)) == "hello\nworld\n"


def test_builtin_cat_missing(tmp_path):
    F = _F()
    out = F._run_windows_builtin(["cat", "nope.txt"], str(tmp_path))
    assert "No such file" in out


def test_builtin_cp_file(tmp_path):
    F = _F()
    (tmp_path / "a.txt").write_text("x")
    F._run_windows_builtin(["cp", "a.txt", "b.txt"], str(tmp_path))
    assert (tmp_path / "b.txt").read_text() == "x"


def test_builtin_cp_dir_requires_recursive(tmp_path):
    F = _F()
    (tmp_path / "d").mkdir()
    out = F._run_windows_builtin(["cp", "d", "d2"], str(tmp_path))
    assert "-r not specified" in out
    assert not (tmp_path / "d2").exists()


def test_builtin_cp_recursive(tmp_path):
    F = _F()
    (tmp_path / "d" / "sub").mkdir(parents=True)
    (tmp_path / "d" / "sub" / "f").write_text("y")
    F._run_windows_builtin(["cp", "-r", "d", "d2"], str(tmp_path))
    assert (tmp_path / "d2" / "sub" / "f").read_text() == "y"


def test_builtin_mv(tmp_path):
    F = _F()
    (tmp_path / "a.txt").write_text("z")
    F._run_windows_builtin(["mv", "a.txt", "b.txt"], str(tmp_path))
    assert not (tmp_path / "a.txt").exists()
    assert (tmp_path / "b.txt").read_text() == "z"


def test_builtin_ls(tmp_path):
    F = _F()
    (tmp_path / "one.txt").touch()
    (tmp_path / "two.txt").touch()
    out = F._run_windows_builtin(["ls"], str(tmp_path))
    assert out.splitlines() == ["one.txt", "two.txt"]


def test_tool_bash_dispatches_to_builtin_on_windows(tmp_path):
    """On Windows, tool_bash services coreutils via _run_windows_builtin and
    never shells out; elsewhere it uses subprocess as before."""
    F = _F()
    (tmp_path / "a.txt").write_text("hi")
    with patch.object(F, "_IS_WINDOWS", True), \
            patch.object(F, "subprocess") as mock_sub:
        out = F.tool_bash("cat a.txt", cwd=str(tmp_path))
    assert out == "hi"
    mock_sub.run.assert_not_called()


# --- python3 shim for the claude CLI's Bash tool (native Windows) ----------

def test_ensure_python_shims_exec_this_interpreter(tmp_path):
    from src.claude_cli_subprocess.common import ensure_python_shims
    bindir = ensure_python_shims(tmp_path)
    assert bindir == tmp_path / ".python-shim"
    for name in ("python3", "python"):
        body = (bindir / name).read_bytes().decode("utf-8")
        assert body.startswith("#!/bin/sh\n")
        assert Path(sys.executable).as_posix() in body
        assert "\r" not in body   # a CRLF shebang would not run under Git Bash


def test_build_claude_env_prepends_shim_dir_on_windows(tmp_path, monkeypatch):
    from src.claude_cli_subprocess import common
    monkeypatch.setattr(common.platform, "system", lambda: "Windows")
    monkeypatch.setenv("PATH", "ORIGINAL")
    env = common.build_claude_env(workspace=tmp_path)
    assert env["PATH"].split(common.os.pathsep)[0] == str(tmp_path / ".python-shim")
    assert env["PATH"].endswith("ORIGINAL")


def test_build_claude_env_leaves_path_alone_off_windows(tmp_path, monkeypatch):
    from src.claude_cli_subprocess import common
    monkeypatch.setattr(common.platform, "system", lambda: "Linux")
    monkeypatch.setenv("PATH", "ORIGINAL")
    env = common.build_claude_env(workspace=tmp_path)
    assert env["PATH"] == "ORIGINAL"
    assert not (tmp_path / ".python-shim").exists()


def test_build_claude_env_without_workspace_adds_no_shim(monkeypatch):
    from src.claude_cli_subprocess import common
    monkeypatch.setattr(common.platform, "system", lambda: "Windows")
    monkeypatch.setenv("PATH", "ORIGINAL")
    assert common.build_claude_env()["PATH"] == "ORIGINAL"


# --- Word detection (layout-QA PDF engine) ---------------------------------

def test_word_available_false_on_plain_linux(monkeypatch):
    from src import func_tools_and_utils as f
    monkeypatch.setattr(f, "_IS_WINDOWS", False)
    monkeypatch.setattr(f, "is_wsl", lambda: False)
    assert f.word_available() is False


def test_word_available_parses_powershell_answer(monkeypatch):
    from src import func_tools_and_utils as f
    monkeypatch.setattr(f, "_IS_WINDOWS", True)
    monkeypatch.setattr(f.shutil, "which", lambda name: "powershell.exe")

    class R:
        def __init__(self, out):
            self.returncode, self.stdout = 0, out
    with patch.object(f.subprocess, "run", return_value=R("yes\n")):
        assert f.word_available() is True
    with patch.object(f.subprocess, "run", return_value=R("no\n")):
        assert f.word_available() is False


def test_skill_package_ships_word_first_docx2pdf():
    import zipfile
    with zipfile.ZipFile(ROOT_DIR / "templates" / "study-notes.skill") as zf:
        names = zf.namelist()
        assert "tools/docx2pdf.py" in names
        qa = zf.read("tools/qa.py").decode("utf-8")
        conv = zf.read("tools/docx2pdf.py").decode("utf-8")
    assert "docx2pdf.convert(" in qa
    assert "soffice" not in qa.split("def check_pdf")[1].split("def ")[0]
    # Word is tried before LibreOffice
    body = conv.split("def convert(")[1]
    assert body.index("word_available()") < body.index("find_soffice()")
