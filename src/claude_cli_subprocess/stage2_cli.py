"""
stage2_cli.py -- Stage 2 (note generation) via the `claude` CLI subprocess,
billed against a Claude subscription instead of the metered Anthropic API
key (see src/claude_cli_subprocess/__init__.py for how this compares to
src/direct_api/ and src/agents/).

WHY THIS MODULE IS SHAPED DIFFERENTLY FROM direct_api.stage2_api
---------------------------------------------------------------------------
The legacy SDK implementation has to paste every transcript/supporting
file's actual TEXT CONTENT into the conversation, because a raw Anthropic
API call has no filesystem access of its own. The `claude` CLI is
different: given `--add-dir <chapter_folder>`, Claude Code can read and
write real files in that folder directly. So this module's prompt (see
build_cli_prompt()) is short -- it names FOLDER PATHS, not file contents --
and delegates the actual multi-step pipeline (ingest -> author JSON ->
validate -> figbuild -> verify -> build -> qa) to the study-notes skill
package itself (templates/study-notes.skill), synced onto local disk by
sync_skill_package() before the CLI call.

ONE call per attempt, not a hand-rolled multi-turn loop: unlike
direct_api.stage2_api's turn-by-turn tool loop, this module makes
a SINGLE `claude -p ...` subprocess call per attempt. Claude Code's own
session persistence (`-r/--resume <session_id>`) is what allows a later
attempt to continue an interrupted run, instead of us replaying full
message history the way the legacy progress file does.

TRUTH-CHECK, NOT SELF-REPORTED SUCCESS: exactly like the other two
implementations, whether the CLI's own JSON envelope claims success is
NEVER trusted on its own -- expected_docx.exists() is the only thing that
gates writing config.MARKER. A model can say "done" and be wrong.
"""

import json
import re
import shutil
import subprocess
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse

import settings as config
from src.func_tools_and_utils import (
    logger, write_retry_epoch, EXIT_OK, EXIT_RATE_LIMITED, EXIT_FATAL
)
from .common import build_claude_env, is_usage_limit
from src.common.skill_package import locked_refresh
# Shared with src/agents/stage2_graph.py -- see src/common/skill_retro.py's
# module docstring for why this lives outside both implementations.
# Re-exported under these names (including the _repackage_skill_dir alias)
# so every existing caller/test in this module keeps working unchanged.
from src.common.skill_retro import (
    capture_retro_findings,
    repackage_skill_dir as _repackage_skill_dir,
    apply_retro_fixes,
)


def _mangle_project_dir(resolved: str) -> str:
    r"""Claude Code's transcript folder name for a cwd: EVERY character that is
    not an ASCII letter or digit becomes "-" -- separators, the drive colon,
    and also spaces, dots and underscores. Confirmed on disk:
    "G:\My Drive\Projects\..." -> "G--My-Drive-Projects-...", and
    "...\anthropicpbc.claude_fnn82j28hfe8t" -> "...-anthropicpbc-claude-fnn82j28hfe8t".
    Mapping only separators and the colon left the space in "My Drive", so the
    lookup missed every workspace under Google Drive."""
    return re.sub(r"[^A-Za-z0-9]", "-", resolved)


def _latest_session_transcript(workspace: Path) -> Path:
    """Locate the newest local Claude Code session transcript JSONL for a
    given subprocess cwd (workspace). Claude Code names each project's
    transcript folder after that project's working directory, with path
    separators swapped for "-", under ~/.claude/projects/. Shared by every
    transcript reader in this module (_heartbeat_summary(),
    write_web_sources_manifest(), verify_resolved_skill()) so this lookup
    lives in exactly one place. Returns None if no transcript exists yet.

    Windows note: the transform is now CONFIRMED against real on-disk
    directories, not guessed. Claude Code maps EVERY path separator and the
    drive colon to "-", so "C:\\Users\\x" becomes "C--Users-x" -- the colon
    contributes its own dash, which is why real directories start with a
    DOUBLE dash after the drive letter.

    This previously dropped the colon instead of replacing it
    ("C-Users-x"), so on native Windows the computed path never matched and
    this function returned None on every single call. That silently disabled
    all four of its callers: _heartbeat_summary() (hence a run that logged
    "starting up" for its entire duration), write_web_sources_manifest(),
    write_run_diagnostics(), and -- most seriously -- verify_resolved_skill(),
    the FATAL wrong-skill check, which reported checked=False and therefore
    could never fire on Windows. See docs/stage2-token-burn-postmortem.md.

    POSIX is unaffected: there is no colon in a POSIX path, so that replace
    is a no-op and a leading "/" still becomes a leading "-".
    """
    resolved = str(workspace.resolve().absolute())
    mangled = _mangle_project_dir(resolved)
    project_dir = Path.home() / ".claude" / "projects" / mangled
    if not project_dir.is_dir():
        return None
    candidates = sorted(project_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0] if candidates else None


def _heartbeat_summary(workspace: Path) -> str:
    """Best-effort one-line description of the most recent thing the
    running `claude` session did, for the periodic "still working" log
    line in run_claude_cli() below. The claude CLI call itself is a single
    blocking subprocess call that prints nothing until it's completely
    done, so this reads a SEPARATE source instead: Claude Code
    automatically writes its own local session transcript (a growing
    JSONL file, one JSON object per line, one folder per working
    directory under ~/.claude/projects/) as it works, regardless of
    --output-format. This just peeks at the tail of that file's newest
    entry and turns it into a short phrase (e.g. "using tool Edit").

    Deliberately best-effort and silent-on-failure: this is a "nice to
    have" progress indicator, not something the actual pipeline result
    should ever depend on -- if the transcript folder doesn't exist yet,
    is unreadable, or its format ever changes, this just falls back to a
    generic "working" string rather than raising and disrupting the real
    generation call.
    """
    try:
        transcript = _latest_session_transcript(workspace)
        if transcript is None:
            return "starting up"
        # Only read the last ~8KB rather than the whole (potentially
        # multi-megabyte) file -- we only need the MOST RECENT entry.
        with open(transcript, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 8000))
            tail = f.read().decode("utf-8", errors="ignore")
        last_line = None
        for line in tail.splitlines():
            line = line.strip()
            if line.startswith("{"):
                last_line = line
        if not last_line:
            return "working"
        content = json.loads(last_line).get("message", {}).get("content")
        if isinstance(content, list):
            for block in reversed(content):
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use":
                    return f"using tool {block.get('name', '?')}"
                if block.get("type") == "text":
                    text = (block.get("text") or "").strip().replace("\n", " ")
                    if text:
                        return text[:100]
        return "working"
    except Exception:
        return "working"


def _domain_of(url: str) -> str:
    """Bare hostname of `url`, for the manifest's domain tally. Kept tiny and
    exception-free -- a malformed URL degrades to "" rather than aborting the
    audit trail it feeds."""
    try:
        return urlparse(url).netloc or ""
    except Exception:
        return ""


def write_web_sources_manifest(target_dir: Path, workspace: Path, enabled: bool = True) -> None:
    """Audit trail for bounded web enrichment (docs/web-enrichment-plan.md,
    guardrail 4): scan Claude Code's own local session transcript JSONL -- the
    SAME file _heartbeat_summary() above reads, just the whole thing instead of
    only the tail -- for every WebSearch/WebFetch tool_use block actually
    issued, and write target_dir/config.WEB_SOURCES.

    Deliberately built from the transcript, not from asking the model to
    self-report what it searched: consistent with this module's
    "TRUTH-CHECK, NOT SELF-REPORTED SUCCESS" rule (see this file's module
    docstring) -- a model can claim it only used approved sources and be
    wrong, but it can't fake tool_use blocks Claude Code never actually
    recorded.

    ALWAYS WRITES A FILE, INCLUDING THE NEGATIVE CASES. Three genuinely
    different outcomes used to collapse into one indistinguishable silence
    (no file, no log line), which is how a real live run's "web research was
    not used -- the transcripts were sufficient" ended up being believed when
    the truth was that the tools had never been granted:

      DISABLED           config.ENABLE_WEB_ENRICHMENT was off; tools never granted
      ENABLED, 0 used    tools were available; the model chose not to search
      ENABLED, N used    full audit trail

    `enabled` is what the caller actually granted for this run (NOT re-read
    from config here -- the caller is the authority on what it passed to
    run_claude_cli, and re-reading could disagree with it).

    Silent-on-failure, same as _heartbeat_summary(): an unreadable or
    missing transcript means a best-effort file, never a failed chapter --
    this is an audit convenience, not something generation should ever be
    gated on.
    """
    try:
        searches, fetches, fetched_chars = [], [], 0
        transcript = _latest_session_transcript(workspace)

        if transcript is not None:
            # First pass collects the WebFetch tool_use ids so the second pass
            # can attribute returned content back to them: "chars ingested" is
            # the quantity of outside material that actually entered the
            # document's context, which is the number that says whether web
            # research contributed anything (a search that returns nothing
            # usable and a search that pulls in 40k chars are both "1 search").
            fetch_ids = set()
            with open(transcript, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if not line.startswith("{"):
                        continue
                    try:
                        entry = json.loads(line)
                    except Exception:
                        continue
                    content = entry.get("message", {}).get("content")
                    if not isinstance(content, list):
                        continue
                    for block in content:
                        if not isinstance(block, dict):
                            continue
                        btype = block.get("type")
                        if btype == "tool_use":
                            name = block.get("name")
                            tool_input = block.get("input") or {}
                            # Defensive parsing: if tool_input isn't a dict (e.g. model
                            # hallucinated a string), skip to avoid aborting the audit trail
                            if not isinstance(tool_input, dict):
                                continue
                            if name == "WebSearch":
                                query = tool_input.get("query", "")
                                domains = (tool_input.get("allowed_domains")
                                           or tool_input.get("blocked_domains"))
                                searches.append(f"{query} (domains: {domains})" if domains else query)
                            elif name == "WebFetch":
                                fetches.append(tool_input.get("url", ""))
                                if block.get("id"):
                                    fetch_ids.add(block["id"])
                        elif btype == "tool_result" and block.get("tool_use_id") in fetch_ids:
                            payload = block.get("content")
                            if isinstance(payload, str):
                                fetched_chars += len(payload)
                            elif isinstance(payload, list):
                                for part in payload:
                                    if isinstance(part, dict):
                                        fetched_chars += len(part.get("text") or "")

        domains = sorted({d for d in (_domain_of(u) for u in fetches) if d})

        if not enabled:
            status = ("Web enrichment: OFF (config.ENABLE_WEB_ENRICHMENT=0) | "
                      "WebSearch/WebFetch were NOT granted to this run")
        else:
            status = (f"Web enrichment: ON | {len(searches)} search(es) | "
                      f"{len(fetches)} fetch(es) | {len(domains)} domain(s)"
                      f"{' (' + ', '.join(domains) + ')' if domains else ''} | "
                      f"{fetched_chars:,} chars ingested | "
                      f"cap {config.MAX_WEB_SEARCHES_PER_CHAPTER}/session")

        lines = [status, "",
                 "Web enrichment audit trail (docs/web-enrichment-plan.md).",
                 "Built from the actual claude CLI session transcript, not self-reported.",
                 ""]
        if transcript is None:
            lines += ["NOTE: the session transcript could not be located, so the counts",
                      "above are not authoritative for this run.", ""]
        lines += [f"Searches issued ({len(searches)}):"]
        lines += [f"  - {q}" for q in searches] or ["  (none)"]
        lines += ["", f"Pages fetched ({len(fetches)}):"]
        lines += [f"  - {u}" for u in fetches] or ["  (none)"]
        (target_dir / config.WEB_SOURCES).write_text("\n".join(lines) + "\n", encoding="utf-8")
        logger.info(status)
    except Exception as e:
        logger.warning(f"Could not write {config.WEB_SOURCES} audit trail: {e}")


def write_run_diagnostics(target_dir: Path, workspace: Path) -> dict:
    """Per-run efficiency telemetry, mined from the same session transcript as
    write_web_sources_manifest() -- and for the same reason: a pattern nothing
    measures is a pattern nobody fixes.

    THIS EXISTS BECAUSE OF A REAL, OBSERVED FAILURE: one live run wrote 16
    ad-hoc scratch Python scripts (_add_crossref.py, _insert_figs.py,
    _fix_slashes.py, ...) to hand-patch content.json, and invoked the skill's
    own `build.js --patch` -- which exists precisely so a revision costs a few
    hundred tokens instead of ~28,000 -- exactly zero times. That is the
    anti-pattern SKILL.md opens by warning about, and it left no trace in any
    pipeline artifact; it was only visible by reading the raw transcript by
    hand afterwards. See docs/stage2-token-burn-postmortem.md.

    Counts, and writes target_dir/config.RUN_DIAGNOSTICS when there is
    anything worth reporting:
      - Write calls targeting *.py at the workspace ROOT (excluding
        fig_scripts/, which is where the skill's own figure scripts
        legitimately live)
      - `--patch` invocations

    Returns {"adhoc_scripts": [...], "patch_invocations": int}. Best-effort and
    silent-on-failure like every other transcript reader here -- diagnostics
    must never fail a chapter that otherwise succeeded.
    """
    result = {"adhoc_scripts": [], "patch_invocations": 0}
    try:
        transcript = _latest_session_transcript(workspace)
        if transcript is None:
            return result

        adhoc, patches = set(), 0
        with open(transcript, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    entry = json.loads(line)
                except Exception:
                    continue
                content = entry.get("message", {}).get("content")
                if not isinstance(content, list):
                    continue
                for block in content:
                    if not isinstance(block, dict) or block.get("type") != "tool_use":
                        continue
                    tool_input = block.get("input") or {}
                    if not isinstance(tool_input, dict):
                        continue
                    name = block.get("name")
                    if name in ("Write", "Edit"):
                        raw = str(tool_input.get("file_path") or "")
                        if raw.endswith(".py"):
                            # Normalize separators before the fig_scripts/ test --
                            # these paths are Windows-style in a native run.
                            posix = raw.replace("\\", "/")
                            if "/fig_scripts/" not in posix:
                                adhoc.add(posix.rsplit("/", 1)[-1])
                    elif name == "Bash":
                        if "--patch" in str(tool_input.get("command") or ""):
                            patches += 1

        result = {"adhoc_scripts": sorted(adhoc), "patch_invocations": patches}
        if not adhoc and not patches:
            return result

        lines = [
            f"Ad-hoc scratch scripts written: {len(adhoc)} | "
            f"build.js --patch invocations: {patches}",
            "",
            "Mined from the claude CLI session transcript, not self-reported.",
            "A high ad-hoc count with zero --patch invocations is the pattern",
            "SKILL.md warns about: hand-rolling content edits in throwaway Python",
            "instead of using the skill's own incremental-revision path.",
            "See docs/stage2-token-burn-postmortem.md.",
            "",
            f"Ad-hoc *.py written outside fig_scripts/ ({len(adhoc)}):",
        ]
        lines += [f"  - {n}" for n in sorted(adhoc)] or ["  (none)"]
        (target_dir / config.RUN_DIAGNOSTICS).write_text("\n".join(lines) + "\n", encoding="utf-8")
        if adhoc and not patches:
            logger.warning(f"{len(adhoc)} ad-hoc scratch script(s) written and 0 --patch "
                            f"invocations this run -- see {config.RUN_DIAGNOSTICS} in "
                            f"{target_dir.name}.")
        else:
            logger.info(f"Wrote {config.RUN_DIAGNOSTICS} ({len(adhoc)} ad-hoc script(s), "
                        f"{patches} --patch invocation(s)).")
        return result
    except Exception as e:
        logger.warning(f"Could not write {config.RUN_DIAGNOSTICS}: {e}")
        return result


def verify_resolved_skill(workspace: Path, expected_dirs: set) -> dict:
    """TRUTH-CHECK for which skill actually ran (see this module's docstring):
    confirm the `/study-notes` invocation in build_cli_prompt() resolved to
    one of `expected_dirs` (normally {config.CLAUDE_SKILL_INSTALL_DIR,
    config.CLAUDE_SKILL_GLOBAL_INSTALL_DIR}, both kept fresh by
    sync_skill_package() -- see run_stage2_chapter()), rather than trusting
    that it did.

    THIS EXISTS BECAUSE OF A REAL, OBSERVED FAILURE: on the first live
    subprocess Stage 2 run, `/study-notes` silently fuzzy-resolved to an
    unrelated, stale, pre-schema GLOBAL skill (~/.claude/skills/study-notes.bak-*)
    instead of this project's own skill -- Claude Code's own
    `<command-name>` tag in the transcript showed `/study-notes` either way,
    so that tag CANNOT distinguish a correct resolution from that failure.
    The real signal is a separate line Claude Code injects when a skill
    invocation resolves: a user-role message whose text starts with
    "Base directory for this skill: <path>" -- that path names the ACTUAL
    resolved directory, which is what this function checks.

    Returns {"checked": bool, "ok": bool, "resolved": str|None}.
    checked=False means no resolution line was found at all (transcript
    missing/unreadable, or genuinely no skill was invoked this session) --
    treated as "can't say it's wrong", not as a failure, same best-effort
    philosophy as _heartbeat_summary(). checked=True and ok=False is the
    one case that matters: a skill WAS resolved, and it wasn't one of
    expected_dirs -- run_stage2_chapter() treats that as fatal.
    """
    try:
        transcript = _latest_session_transcript(workspace)
        if transcript is None:
            return {"checked": False, "ok": True, "resolved": None}
        marker = "Base directory for this skill: "
        with open(transcript, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if marker not in line:
                    continue
                try:
                    entry = json.loads(line)
                except Exception:
                    continue
                content = entry.get("message", {}).get("content")
                if not isinstance(content, list):
                    continue
                for block in content:
                    text = block.get("text", "") if isinstance(block, dict) else ""
                    if text.startswith(marker):
                        resolved = text[len(marker):].split("\n", 1)[0].strip()
                        return {"checked": True, "ok": resolved in expected_dirs, "resolved": resolved}
        return {"checked": False, "ok": True, "resolved": None}
    except Exception:
        return {"checked": False, "ok": True, "resolved": None}


def sync_skill_package(install_dir: Path = None) -> Path:
    """Ensure the current templates/*.skill package is unzipped and
    up to date at `install_dir`, re-extracting only when the source .skill
    file has changed (compared by mtime -- a single curated file a human
    drops in rarely, not something worth hashing on every chapter run).
    Returns the extracted directory path, for LOGGING ONLY -- never
    hardcode this path into the CLI prompt itself; the skill's own
    SKILL.md text says paths must never be hardcoded, Claude Code resolves
    its own skill directory at runtime.

    install_dir defaults to config.CLAUDE_SKILL_INSTALL_DIR (project-local).
    run_stage2_chapter() calls this TWICE: once with the default (unchanged
    behavior) and once with config.CLAUDE_SKILL_GLOBAL_INSTALL_DIR, so both
    the project-local and the global (user-level, always-discoverable)
    copies stay in lockstep -- see CLAUDE_SKILL_GLOBAL_INSTALL_DIR's own
    comment in config/settings.py for why the global copy exists at all
    (project-local skill discovery was confirmed unreliable from this
    module's nested workspace cwd on the first live run).
    """
    install_dir = install_dir or config.CLAUDE_SKILL_INSTALL_DIR
    candidates = sorted(
        config.LOCAL_RUNTIME_ROOT.glob(config.CLAUDE_SKILL_SOURCE_GLOB),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        logger.warning(f"No skill package found matching {config.CLAUDE_SKILL_SOURCE_GLOB}; "
                        f"leaving {install_dir} as-is.")
        return install_dir

    source = candidates[0]
    marker_file = install_dir / ".synced_from"
    stamp = f"{source}|{source.stat().st_mtime}"

    def is_fresh() -> bool:
        if install_dir.exists() and marker_file.exists():
            try:
                return marker_file.read_text(encoding="utf-8").strip() == stamp
            except Exception:
                return False  # unreadable stamp -> treat as stale and re-extract
        return False

    if is_fresh():
        logger.info(f"Skill package unchanged ({source.name}); skipping re-extract.")
        return install_dir

    logger.info(f"Syncing skill package {source} -> {install_dir} ...")

    def refresh() -> None:
        if install_dir.exists():
            shutil.rmtree(install_dir)
        install_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(source, "r") as zf:
            zf.extractall(install_dir)
        marker_file.write_text(stamp, encoding="utf-8")
        logger.info(f"Skill package synced ({source.stat().st_size} bytes from {source.name}).")

    # The flock + re-check-under-lock dance is shared with
    # prompts.ensure_skill_extracted() -- see src/common/skill_package.py.
    locked_refresh(install_dir.parent / f"{install_dir.name}.lock", is_fresh, refresh)
    return install_dir


def _chapter_workspace(target_dir: Path) -> Path:
    """The LOCAL scratch cwd for the `claude` CLI call -- deliberately NOT
    target_dir itself (which lives on synced Google Drive storage).
    npm install/node_modules/build artifacts belong on local disk, not
    Drive-synced storage. One persistent subfolder per chapter (named after
    target_dir.name) so a resumed attempt's node_modules survives instead
    of being rebuilt from scratch on every retry -- that matters for both
    cost (npm install time) and speed."""
    ws = config.CLAUDE_WORKSPACE_ROOT / target_dir.name
    ws.mkdir(parents=True, exist_ok=True)
    return ws


def build_cli_prompt(target_dir: Path, expected_docx: Path, resume: bool = False) -> str:
    """The per-run instructions given to `claude -p`. Deliberately SHORT
    and points at FOLDER PATHS, not file contents -- unlike
    direct_api.stage2_api's build_user_prompt(), which has to
    paste file content into the message because a raw API call has no
    filesystem access. This CLI call has real filesystem access via
    --add-dir, so it doesn't need that.

    resume=True builds a SHORT continuation prompt instead of the full
    invocation prompt -- Claude Code's own session transcript (resumed via
    -r/--resume) already remembers everything from the first prompt;
    re-sending the full prompt into an already-primed session would waste
    tokens/turns re-explaining what it already knows.
    """
    if resume:
        return (
            "Continue the study-notes generation you were working on in this "
            "session. Pick up wherever you left off and finish producing the "
            f"final .docx at exactly this path: {expected_docx}\n"
            "Do not start over from scratch if partial progress already exists."
        )

    transcripts_dir = target_dir / config.TRANSCRIPTS_DIR
    sup_dir = target_dir / config.SUP_DIR
    web_line = ""
    if getattr(config, 'ENABLE_WEB_ENRICHMENT', False):
        web_line = (
            "\n\nRun at least one web search per chapter (WebSearch, limited to: "
            f"{', '.join(config.WEB_SEARCH_ALLOWED_DOMAINS)}). If WebSearch is listed as a "
            "deferred tool, load it with ToolSearch first. Web results enrich topics the "
            "transcripts teach; they never add scope.")
    return f"""/study-notes

Generate ONE chapter's print-ready study-notes .docx, fully unattended -- do not pause for
confirmation and do not ask any questions.

Chapter folder: {target_dir}
Class lecture transcripts (the SPINE -- define scope, completeness against these is
non-negotiable): {transcripts_dir}
Supporting/reference material (enrichment only -- must NOT expand scope beyond the
transcripts): {sup_dir}

Ignore any "{config.SOURCES}" manifest file, "{config.HOLD}", "{config.NEWMAT}", "_prev/"
(old versions), and OS/cloud-sync metadata files (desktop.ini, Thumbs.db, .DS_Store).

Infer the subject (Physics / Chemistry / Maths) and chapter name from the contents.

Save the final .docx to exactly this path: {expected_docx}

Make reasonable assumptions where inputs are ambiguous and proceed to completion.{web_line}"""


def run_claude_cli(target_dir: Path, prompt: str, resume_session_id: str = None, workspace_override: Path = None, timeout_seconds: int = None) -> dict:
    """Make ONE `claude -p ...` subprocess call for this chapter and return
    a plain result dict: {"ok", "result", "session_id", "total_cost_usd",
    "error", "returncode", "raw_stdout"}.

    cwd is the LOCAL scratch workspace (see _chapter_workspace), NOT
    target_dir -- npm install/build artifacts don't belong on synced Drive
    storage. --add-dir extends the CLI's filesystem access to the real
    chapter folder so it can read transcripts and write the final .docx
    there. Never passes --dangerously-skip-permissions (unlike Stage 1's
    read-only router) -- this call WRITES files, so it needs real
    permission handling (--permission-mode acceptEdits).

    Output-format parsing is DEFENSIVE by design: the exact JSON envelope
    shape of `claude -p ... --output-format json` has not been empirically
    confirmed yet (see this module's pilot-verification notes in the
    implementation plan) -- every field is read with .get(...), never a
    hard KeyError, and stdout parsing falls back gracefully if the
    expected envelope isn't found.
    """
    dev_mode = getattr(config, 'DEV_TOKEN_SAVER_MODE', False)
    workspace = workspace_override if workspace_override else _chapter_workspace(target_dir)
    # DEV_TOKEN_SAVER_MODE gets NO tool access at all (empty --allowedTools),
    # not just a cheap prompt -- --max-budget-usd only stops the run AFTER
    # it's exceeded, not before, and a full agentic session with the real
    # production tool list (Bash python3/node/npm/pdftotext/soffice, Write,
    # Edit -- the whole skill's toolbox) can spend real money exploring
    # before the budget check catches up, even against a "just acknowledge
    # and stop" prompt the model doesn't perfectly follow. Confirmed live:
    # an earlier version of this function that always granted
    # config.CLAUDE_ALLOWED_TOOLS spent $0.145 (with reported
    # input/output_tokens both 0 -- the cost came from tool/subagent use
    # the top-level usage object doesn't itemize) on a single dev-mode call
    # before hitting error_max_budget_usd. With no tools granted, the model
    # can only reply in text -- nothing to spend money doing.
    allowed_tools = "" if dev_mode else config.CLAUDE_ALLOWED_TOOLS
    extra_env = None
    web_enabled = bool(not dev_mode and getattr(config, 'ENABLE_WEB_ENRICHMENT', False))
    if web_enabled:
        # Bounded web enrichment (docs/web-enrichment-plan.md). Two SEPARATE
        # guardrail mechanisms, not one config field -- Claude Code's
        # WebSearch permission rule has no domain specifier (allow/deny the
        # whole tool only), so the actual hard domain boundary is on
        # WebFetch, which DOES support WebFetch(domain:...) scoping. Granting
        # WebSearch but ONLY these domain-scoped WebFetch rules (never a bare
        # WebFetch) means even a search result outside the list can't
        # actually be fetched. The search-count cap has no per-request CLI
        # flag either; CLAUDE_CODE_MAX_WEB_SEARCHES_PER_SESSION is the
        # closest equivalent, and since one `claude` session == one chapter
        # here (resumed via -r across retries, never restarted), a
        # session-level cap doubles as our per-chapter budget.
        allowed_tools = allowed_tools + ",WebSearch," + ",".join(
            f"WebFetch(domain:{domain})" for domain in config.WEB_SEARCH_ALLOWED_DOMAINS
        )
        extra_env = {
            "CLAUDE_CODE_MAX_WEB_SEARCHES_PER_SESSION": str(config.MAX_WEB_SEARCHES_PER_CHAPTER),
            "CLAUDE_CODE_MAX_WEB_FETCHES_PER_SESSION": str(config.MAX_WEB_SEARCHES_PER_CHAPTER)
        }
    cmd = [config.CLAUDE_BIN, "-p", prompt,
           "--output-format", "json",
           "--permission-mode", config.CLAUDE_PERMISSION_MODE,
           "--allowedTools", allowed_tools,
           "--add-dir", str(target_dir)]
    if not dev_mode:
        # Grant read access to BOTH freshly-synced skill install locations (see
        # sync_skill_package(), which keeps them in lockstep every run). Without
        # this, the model's own reads/greps of $S/lib/figlib.py, $S/tools/*.py
        # etc. are refused with "may only list files in the allowed working
        # directories" -- observed repeatedly on a live run, each denial costing
        # a wasted turn in a session with nobody present to approve it. Skipped
        # in dev mode, which grants no tools at all and never resolves a skill.
        for skill_dir in (config.CLAUDE_SKILL_INSTALL_DIR,
                          config.CLAUDE_SKILL_GLOBAL_INSTALL_DIR):
            if Path(skill_dir).exists():
                cmd += ["--add-dir", str(skill_dir)]
    if getattr(config, 'CLAUDE_MODEL', ''):
        cmd += ["--model", config.CLAUDE_MODEL]
    if not dev_mode and getattr(config, 'CLAUDE_EFFORT', ''):
        # Live-mode quality/cost knob, independent of dev_mode's own
        # DEV_TOKEN_SAVER_EFFORT below (which always wins while dev mode is
        # on -- the two never both apply).
        cmd += ["--effort", config.CLAUDE_EFFORT]
    if resume_session_id:
        # Exact flag spelling unverified against `claude -p --help` at
        # implementation time -- pilot-verification item, see plan step 1.
        cmd += ["-r", resume_session_id]
    if dev_mode:
        # Same cost-safe smoke-test toggle Stage 1 uses (see stage1_cli.py's
        # run_router()) -- a hard per-call dollar ceiling and a lower
        # reasoning-effort setting, since the CLI has no max_tokens flag.
        # Belt-and-suspenders alongside the empty --allowedTools above.
        cmd += ["--max-budget-usd", str(config.DEV_TOKEN_SAVER_MAX_BUDGET_USD),
                "--effort", config.DEV_TOKEN_SAVER_EFFORT]

    logger.info(f"Invoking claude CLI for chapter '{target_dir.name}' "
                f"(cwd={workspace}, resume={'yes' if resume_session_id else 'no'}) ...")
    # State the web-enrichment grant at INVOCATION time, not just in the
    # post-run manifest. This is pure config -- knowable before the call runs
    # and true even if the run dies before any manifest is written, which is
    # exactly the case that previously left no evidence either way.
    if web_enabled:
        logger.info(f"Web enrichment GRANTED: WebSearch + WebFetch restricted to "
                    f"{len(config.WEB_SEARCH_ALLOWED_DOMAINS)} domain(s) "
                    f"({', '.join(config.WEB_SEARCH_ALLOWED_DOMAINS)}), cap "
                    f"{config.MAX_WEB_SEARCHES_PER_CHAPTER}/session.")
    elif not dev_mode:
        logger.info("Web enrichment NOT granted (config.ENABLE_WEB_ENRICHMENT=0) -- "
                    "this run cannot search or fetch, regardless of what it reports.")

    # This call routinely runs for many minutes (up to CLAUDE_CLI_TIMEOUT_SECONDS,
    # an hour by default) and prints nothing on its own until it's completely
    # done -- without a heartbeat, the pipeline log goes silent that whole
    # time. subprocess.Popen + a polling proc.communicate(timeout=...) loop
    # (instead of one blocking subprocess.run(..., timeout=...) call) lets a
    # short "still working" line get logged periodically in between, without
    # risking a deadlock: communicate() is the one polling method that keeps
    # draining the subprocess's stdout/stderr pipes while it waits, so
    # output the CLI produces can never fill the OS pipe buffer and hang
    # the child -- a plain proc.poll()-and-sleep loop would risk exactly that.
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True, cwd=str(workspace),
                                 env=build_claude_env(extra_env, workspace=workspace))
    except Exception as e:
        logger.error(f"claude CLI call failed to launch: {e}")
        return {"ok": False, "result": None, "session_id": None, "total_cost_usd": None,
                "error": f"launch failure: {e}", "returncode": None, "raw_stdout": ""}

    start = time.monotonic()
    deadline = start + (timeout_seconds or config.CLAUDE_CLI_TIMEOUT_SECONDS)
    heartbeat_seconds = max(1, getattr(config, 'CLAUDE_CLI_HEARTBEAT_SECONDS', 120))
    last_heartbeat_msg = None
    last_heartbeat_log_at = start
    stdout_data = stderr_data = None
    timed_out = False
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_out = True
            break
        try:
            stdout_data, stderr_data = proc.communicate(timeout=min(heartbeat_seconds, remaining))
            break  # process finished
        except subprocess.TimeoutExpired:
            # Not done yet -- log a short status line (skipping it if
            # nothing's changed since last time, to keep the log minimal
            # rather than repeating the same "still working" line every
            # couple of minutes for a step that takes a while). ALSO force a
            # line at least every 5 heartbeat intervals even if the message
            # is unchanged: _heartbeat_summary() can genuinely return the
            # same string for a long stretch of real progress (e.g. one long
            # tool call), and on top of that its transcript lookup is a
            # best-effort guess on native Windows (see
            # _latest_session_transcript()'s docstring) that may never
            # resolve -- without this, either case would go completely
            # silent for up to the full CLAUDE_CLI_TIMEOUT_SECONDS, which
            # reads as "stuck" even when it isn't.
            now = time.monotonic()
            elapsed = int(now - start)
            msg = _heartbeat_summary(workspace)
            if msg != last_heartbeat_msg or (now - last_heartbeat_log_at) >= heartbeat_seconds * 5:
                logger.info(f"claude CLI still working on '{target_dir.name}' ({elapsed}s elapsed): {msg}")
                last_heartbeat_msg = msg
                last_heartbeat_log_at = now
            continue

    if timed_out:
        proc.kill()
        try:
            proc.communicate(timeout=10)
        except Exception:
            pass
        logger.error(f"claude CLI call timed out after {timeout_seconds or config.CLAUDE_CLI_TIMEOUT_SECONDS}s.")
        return {"ok": False, "result": None, "session_id": None, "total_cost_usd": None,
                "error": "timeout", "returncode": None, "raw_stdout": ""}

    # Stand-in for the subprocess.run() result object the rest of this
    # function reads (.stdout/.stderr/.returncode) -- same field names, so
    # nothing below needs to change now that the call itself is a Popen +
    # communicate() loop instead of a single subprocess.run().
    p = SimpleNamespace(stdout=stdout_data, stderr=stderr_data, returncode=proc.returncode)

    combined = (p.stdout or "") + "\n" + (p.stderr or "")

    envelope = None
    for line in (p.stdout or "").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                candidate = json.loads(line)
                if isinstance(candidate, dict):
                    envelope = candidate
                    break
            except Exception:
                continue
    if envelope is None:
        # Fall back: maybe the whole stdout is one JSON document, not
        # line-delimited (unconfirmed which shape --output-format json
        # actually produces for `claude -p` -- see plan's pilot-verification notes).
        try:
            envelope = json.loads(p.stdout or "")
        except Exception:
            m = re.search(r"\{.*\}", p.stdout or "", re.S)
            if m:
                try:
                    envelope = json.loads(m.group(0))
                except Exception:
                    envelope = None

    envelope = envelope or {}
    session_id = envelope.get("session_id")
    total_cost_usd = envelope.get("total_cost_usd")
    result_text = envelope.get("result")
    is_error = bool(envelope.get("is_error"))

    if p.returncode != 0 or is_error:
        error_text = result_text or (p.stderr or "").strip() or combined.strip()
        subtype = envelope.get("subtype")
        logger.warning(f"claude CLI call did not succeed cleanly "
                        f"(returncode={p.returncode}, is_error={is_error}, "
                        f"subtype={subtype}, total_cost_usd={total_cost_usd}): "
                        f"{error_text[:200]}")
        return {"ok": False, "result": result_text, "session_id": session_id,
                "total_cost_usd": total_cost_usd, "error": error_text,
                "returncode": p.returncode, "raw_stdout": p.stdout or ""}

    logger.info(f"claude CLI call finished (session_id={session_id}, "
                f"total_cost_usd={total_cost_usd}).")
    return {"ok": True, "result": result_text, "session_id": session_id,
            "total_cost_usd": total_cost_usd, "error": None,
            "returncode": p.returncode, "raw_stdout": p.stdout or ""}


def classify_cli_result(result: dict) -> dict:
    """Decide what to do after a claude CLI call did NOT succeed (only
    called when result["ok"] is False). Same {retry, retry_epoch, reason}
    shape as func_tools_and_utils.classify_api_error(), so it plugs into
    the same write_retry_epoch() machinery.

    There is no typed exception to catch here -- only a plain error-text
    string (result["error"]) plus a returncode -- so this is pattern
    matching, not isinstance() dispatch.

    JUDGMENT CALL: an error that matches none of the known patterns is
    classified as NON-retryable (FATAL) by default, not transient -- see
    the implementation plan's "Judgment calls" section for the full
    reasoning (Stage 2 failures are higher-stakes than Stage 1 routing
    failures, so unknown-shaped errors default to surfacing immediately
    rather than being assumed transient).
    """
    now = int(time.time())
    error_text = result.get("error") or ""

    if error_text == "timeout":
        return {"retry": True, "retry_epoch": now + config.CLAUDE_RETRY_EPOCH_DEFAULT_SECONDS,
                "reason": f"claude CLI call timed out after {config.CLAUDE_CLI_TIMEOUT_SECONDS}s"}

    if error_text.startswith("launch failure:"):
        # `claude` binary missing/misconfigured, permission error launching
        # the process, etc. Retryable -- could be transient (PATH not yet
        # set up on a cold-started scheduled task) rather than a true bug.
        return {"retry": True, "retry_epoch": now + config.CLAUDE_RETRY_EPOCH_DEFAULT_SECONDS,
                "reason": f"failed to launch claude CLI: {error_text}"}

    if is_usage_limit(error_text):
        return {"retry": True, "retry_epoch": now + config.CLAUDE_RETRY_EPOCH_DEFAULT_SECONDS,
                "reason": f"claude CLI usage limit detected: {error_text[:300]}"}

    if "error_max_budget_usd" in error_text:
        # The --max-budget-usd ceiling (DEV_TOKEN_SAVER_MAX_BUDGET_USD, applied
        # in token-saver mode) stopped the run. Not a failure of the pipeline
        # itself -- surface a plain message with the amount it was about to
        # spend and the cap it hit, instead of dumping the raw result JSON.
        cost = result.get("total_cost_usd")
        spent = f"${cost:.4f}" if isinstance(cost, (int, float)) else "an unknown amount"
        cap = config.DEV_TOKEN_SAVER_MAX_BUDGET_USD
        return {"retry": False, "retry_epoch": None,
                "reason": (f"claude CLI stopped at the ${cap} spend cap "
                           f"(--max-budget-usd); it was about to spend {spent}. "
                           f"This is expected in token-saver mode -- raise "
                           f"DEV_TOKEN_SAVER_MAX_BUDGET_USD, or drop "
                           f"--stage2-mode llm-token-saver for a real run.")}

    # Unrecognized error shape: default to FATAL (see docstring's judgment
    # call above). Logged in full so classify_cli_result()'s patterns can
    # be tuned once real error text is observed in the pilot (verification
    # step 5).
    return {"retry": False, "retry_epoch": None,
            "reason": f"unrecognized/non-retryable claude CLI error: {error_text[:500]}"}


def run_stage2_chapter(target_dir: Path = None, live_mode: bool = False) -> int:
    """Stage 2's subprocess entrypoint -- same contract shape as
    direct_api.stage2_api.run_generate() and
    agents.stage2_graph.run_stage2_chapter(): returns EXIT_OK,
    EXIT_RATE_LIMITED, or EXIT_FATAL.
    """
    logger.info(f"=== Stage 2: claude CLI Subprocess Generator (live_mode={live_mode}) ===")

    if not target_dir:
        from src.direct_api.stage2_api import select_target_chapter
        target_dir = select_target_chapter(config.DEFAULT_TARGET_ROOT)
        if not target_dir:
            logger.info("No chapter folder ready for note generation. Nothing to do.")
            return EXIT_OK
    # Defensive: main.py always passes a Path, but coerce here too in case
    # some other caller (or a test) hands this a plain string -- cheap and
    # a no-op if it's already a Path.
    target_dir = Path(target_dir)

    if not target_dir.is_dir():
        # Only reachable via an explicit --target-dir -- see the matching
        # check/comment in direct_api.stage2_api.run_generate().
        logger.error(f"--target-dir path does not exist or is not a directory: {target_dir}")
        return EXIT_FATAL

    logger.info(f"Target chapter directory: {target_dir}")
    expected_docx = target_dir / f"{target_dir.name}.docx"

    if not live_mode:
        logger.info("[MOCK MODE ACTIVE] Zero-token safety is ON for note GENERATION -- "
                     "no claude CLI subprocess call is made.")
        logger.info("[MOCK MODE]: Skipped full generation loop. 0 tokens consumed.")
        return EXIT_OK

    # ==================== LIVE MODE ====================
    # Wrapped in a broad try/except, matching the same top-level resilience
    # pattern direct_api.stage2_api.run_generate() and
    # agents.stage2_graph.run_stage2_chapter() both use: ANY unexpected
    # failure here (a corrupted skill zip, a permissions error, a bug in
    # prompt-building -- anything outside run_claude_cli()'s own
    # try/except around the subprocess call itself) must degrade to a
    # clean FAILMARK + EXIT_FATAL, never an uncaught traceback that kills
    # the whole nightly process.
    progress_file = config.CHAPTER_PROGRESS_DIR / f"{target_dir.name}.json"
    try:
        sync_skill_package()  # project-local (primary)
        sync_skill_package(config.CLAUDE_SKILL_GLOBAL_INSTALL_DIR)  # global (belt-and-suspenders --
            # see config.CLAUDE_SKILL_GLOBAL_INSTALL_DIR's comment)

        config.CHAPTER_PROGRESS_DIR.mkdir(parents=True, exist_ok=True)

        session_id = None
        attempts = 0
        if progress_file.exists():
            try:
                state = json.loads(progress_file.read_text(encoding="utf-8"))
                session_id = state.get("session_id")
                attempts = state.get("attempts", 0)
                logger.info(f"Resuming session {session_id} (attempt {attempts + 1}).")
            except Exception as e:
                logger.warning(f"Failed to load progress file ({e}); starting fresh.")

        attempts += 1
        if attempts > config.MAX_ATTEMPTS:
            logger.error(f"Max attempts ({config.MAX_ATTEMPTS}) reached for {target_dir.name}. "
                          "Placing failure marker.")
            (target_dir / config.FAILMARK).write_text(
                f"Generation did not complete within {config.MAX_ATTEMPTS} attempts "
                f"(each attempt ended in a retryable claude CLI error). Delete this file to "
                f"retry from scratch.\n", encoding="utf-8")
            progress_file.unlink(missing_ok=True)
            return EXIT_FATAL

        if getattr(config, 'DEV_TOKEN_SAVER_MODE', False):
            # Dummy prompt that does NOT point at real transcripts and,
            # critically, never writes the literal string "/study-notes"
            # anywhere in it -- confirmed live that including that
            # substring risks the CLI parsing it as a real skill
            # invocation even mid-sentence, defeating the whole point of
            # this cheap smoke-test path. run_claude_cli() also grants
            # ZERO tools in dev mode (see its own comment), so this prompt
            # doesn't need to additionally instruct "don't use tools" --
            # there's nothing to invoke either way.
            prompt = ("You are a test agent exercising cost-safe smoke-test wiring. "
                       "Reply with a short acknowledgement only, then stop immediately.")
        else:
            prompt = build_cli_prompt(target_dir, expected_docx, resume=bool(session_id))

        result = run_claude_cli(target_dir, prompt, resume_session_id=session_id)

        def save_progress():
            try:
                progress_file.write_text(
                    json.dumps({"session_id": result.get("session_id") or session_id,
                                "attempts": attempts}),
                    encoding="utf-8")
            except Exception as e:
                logger.warning(f"Could not save progress file: {e}")

        resolved_skill_dir = None
        skill_check = None
        if not getattr(config, 'DEV_TOKEN_SAVER_MODE', False):
            # Skip in dev mode: DEV_TOKEN_SAVER_MODE's dummy prompt never
            # invokes /study-notes at all (see its own comment above), so
            # there is no skill resolution to verify.
            skill_check = verify_resolved_skill(
                _chapter_workspace(target_dir),
                {str(config.CLAUDE_SKILL_INSTALL_DIR), str(config.CLAUDE_SKILL_GLOBAL_INSTALL_DIR)},
            )
            if skill_check["checked"]:
                logger.info(f"Resolved skill dir: {skill_check['resolved']}")
                resolved_skill_dir = Path(skill_check['resolved']) if skill_check.get('resolved') else None

        if not result["ok"]:
            info = classify_cli_result(result)
            if info["retry"]:
                write_retry_epoch(info["retry_epoch"])
                save_progress()
                logger.warning(f"Pausing for retry ({info['reason']}). Progress kept for resume.")
                return EXIT_RATE_LIMITED

        if skill_check and skill_check["checked"] and not skill_check["ok"]:
            # TRUTH-CHECK, NOT SELF-REPORTED SUCCESS (see module docstring):
            # a wrong skill can still produce a file at expected_docx by
            # luck/hand-rolling (confirmed live -- see the plan/commit
            # this check was added after), so this is checked BEFORE and
            # INDEPENDENTLY of the expected_docx.exists() gate below, not
            # folded into it.
            logger.error(f"claude CLI resolved '/study-notes' to the WRONG skill "
                          f"({skill_check['resolved']}), not one of the expected, "
                          f"freshly-synced locations. Placing failure marker.")
            (target_dir / config.FAILMARK).write_text(
                f"claude CLI's /study-notes invocation resolved to an unexpected skill "
                f"directory ({skill_check['resolved']}) instead of the project's own, "
                f"freshly-synced skill. This usually means a stale/misnamed skill is "
                f"shadowing the real one somewhere Claude Code scans for skills -- see "
                f"docs/cli-subprocess-plan.md.\n", encoding="utf-8")
            progress_file.unlink(missing_ok=True)
            return EXIT_FATAL

        if result["ok"] and expected_docx.exists():
            logger.info("Target docx confirmed. Placing success marker.")
            # Written on EVERY successful run, including when enrichment was off:
            # "no file" used to mean three different things at once (see
            # write_web_sources_manifest's docstring).
            write_web_sources_manifest(
                target_dir, _chapter_workspace(target_dir),
                enabled=bool(getattr(config, 'ENABLE_WEB_ENRICHMENT', False)),
            )
            diagnostics = write_run_diagnostics(target_dir, _chapter_workspace(target_dir))
            # Promote the ad-hoc-script pattern to a first-class retro candidate so it
            # lands in the SAME artifact a human reviews after a run, rather than in a
            # separate file nobody thinks to open. Only when it actually happened AND
            # the cheap path went unused -- a run that used --patch has nothing to learn.
            extra = []
            if diagnostics["adhoc_scripts"] and not diagnostics["patch_invocations"]:
                extra.append({
                    "observed": len(diagnostics["adhoc_scripts"]),
                    "issue": "ad-hoc scratch scripts used instead of build.js --patch",
                    "change": (
                        "This run hand-rolled "
                        f"{len(diagnostics['adhoc_scripts'])} throwaway *.py script(s) "
                        f"({', '.join(diagnostics['adhoc_scripts'][:6])}"
                        f"{', ...' if len(diagnostics['adhoc_scripts']) > 6 else ''}) to patch "
                        "content, and invoked build.js --patch zero times. --patch costs a few "
                        "hundred tokens; re-emitting content.json costs ~28,000. If the model is "
                        "not finding --patch, make it more prominent in SKILL.md's Pipeline "
                        "section; if it is finding it but judging it unusable, find out why."
                    ),
                })
            retro = capture_retro_findings(target_dir, _chapter_workspace(target_dir),
                                            resolved_skill_dir=resolved_skill_dir,
                                            extra_candidates=extra)
            if retro["candidates"]:
                if getattr(config, 'ENABLE_AUTO_SKILL_IMPROVEMENT', False):
                    logger.warning(f"{len(retro['candidates'])} skill-improvement candidate(s) "
                                    f"found this run -- see {config.RETRO_FINDINGS} in "
                                    f"{target_dir.name}. Attempting autonomous fix (regress.py-gated)...")
                    fix_result = apply_retro_fixes(retro["candidates"], _chapter_workspace(target_dir))
                    if fix_result["applied"]:
                        logger.warning("Autonomous skill improvement APPLIED and verified via "
                                       "regress.py; templates/study-notes.skill updated and re-synced.")
                    else:
                        logger.warning(f"Autonomous skill improvement NOT applied "
                                        f"({fix_result['reason']}) -- see {config.RETRO_FINDINGS} "
                                        f"in {target_dir.name} to review/apply manually.")
                else:
                    logger.warning(f"ACTION NEEDED: {len(retro['candidates'])} skill-improvement "
                                    f"candidate(s) found this run -- see {config.RETRO_FINDINGS} in "
                                    f"{target_dir.name}. Set ENABLE_AUTO_SKILL_IMPROVEMENT=1 to have "
                                    f"these applied automatically (regress.py-gated), or review "
                                    f"manually (see SKILL.md's retrospective workflow).")
            (target_dir / config.MARKER).write_text("Done", encoding="utf-8")
            progress_file.unlink(missing_ok=True)
            return EXIT_OK

        if result["ok"] and not expected_docx.exists():
            # The CLI reported success but the file genuinely isn't there --
            # NEVER trust self-reported success. Treat as fatal (not
            # retryable): a "successful" call that produced no output is a
            # logic bug, not a transient condition retrying would fix.
            logger.warning(f"claude CLI reported success but {expected_docx.name} was not found. "
                            "Placing failure marker.")
            (target_dir / config.FAILMARK).write_text(
                "claude CLI call completed without error, but the expected .docx "
                f"({expected_docx.name}) was not found afterward.\n", encoding="utf-8")
            progress_file.unlink(missing_ok=True)
            return EXIT_FATAL

        # result["ok"] is False from here on. (Non-retryable fatal errors)
        info = classify_cli_result(result)
        # Surface the session_id even though we're not auto-retrying: a
        # "FATAL" classification is a best-effort guess from error-text
        # pattern matching (classify_cli_result()'s own judgment call is to
        # default unrecognized error shapes to FATAL rather than assume
        # they're safe to retry), and that guess can be wrong -- see the
        # "session limit" incident this comment was added after, where a
        # genuinely resumable, real-money session got its progress file
        # deleted below with no record of the session_id anywhere. Logging
        # and persisting it here means a human can always force a manual
        # resume (seed state/progress/<chapter>.json with this id) without
        # having to go spelunking through Claude Code's own raw local
        # transcripts under ~/.claude/projects/.
        last_session_id = result.get("session_id") or session_id
        logger.error(f"Fatal, non-retryable error during generation: {info['reason']}"
                      + (f" (last claude session_id: {last_session_id} -- if this looks "
                         f"retryable, seed {progress_file} with "
                         f'{{"session_id": "{last_session_id}", "attempts": {attempts}}} '
                         f"and re-run to resume it manually)" if last_session_id else ""))
        (target_dir / config.FAILMARK).write_text(
            f"Fatal error: {info['reason']}\n"
            + (f"Last known claude CLI session_id (for a manual resume, if this was "
               f"actually retryable): {last_session_id}\n" if last_session_id else ""),
            encoding="utf-8")
        progress_file.unlink(missing_ok=True)
        return EXIT_FATAL
    except Exception as e:
        # Something broke outside run_claude_cli()'s own error handling
        # (e.g. sync_skill_package() hit a corrupted zip, a permissions
        # error creating the workspace/progress dirs) -- treat the whole
        # attempt as failed for this run rather than crashing the process.
        logger.exception(f"Unexpected error during Stage 2 subprocess generation: {e}")
        (target_dir / config.FAILMARK).write_text(f"Unexpected fatal error: {e}\n", encoding="utf-8")
        progress_file.unlink(missing_ok=True)
        return EXIT_FATAL
