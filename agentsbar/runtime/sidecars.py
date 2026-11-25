"""Claude state file readers, locking and project metadata."""

from __future__ import annotations

import functools
import json
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator
from urllib.parse import quote

from . import core
from .core import _clean_text, _warn


def iter_project_dirs() -> Iterator[Path]:
    """Yield each project directory under ``~/.claude/projects`` exactly once.

    A renamed project is sometimes kept reachable by aliasing its old
    ``-Users-…-OldName`` directory with a symlink to the new one. Globbing
    through both would surface every transcript twice — duplicate menu rows,
    double-counted stats — so directories are deduplicated by resolved path.
    Real directories come before symlinks, so the yielded path is the
    canonical one rather than the alias.
    """
    try:
        entries = sorted(core.PROJECTS_DIR.iterdir(), key=lambda p: p.is_symlink())
    except OSError:
        return
    seen: set[Path] = set()
    for project_dir in entries:
        try:
            if not project_dir.is_dir():
                continue
            real = project_dir.resolve()
        except OSError:
            continue
        if real in seen:
            continue
        seen.add(real)
        yield project_dir


@contextmanager
def _mkdir_lock(lock_dir: Path, timeout_sec: float = 2.0) -> Iterator[None]:
    """Acquire ``lock_dir`` via atomic ``mkdir``.

    If the lock is held longer than ``timeout_sec`` we assume the previous
    holder crashed and steal it — keeps the menu from deadlocking on a
    stuck hook. Lock holders only run for microseconds, so a 2 s ceiling
    is generous in practice.
    """
    deadline = time.monotonic() + timeout_sec
    while True:
        try:
            lock_dir.mkdir()
            break
        except FileExistsError:
            if time.monotonic() > deadline:
                try:
                    lock_dir.rmdir()
                except OSError:
                    pass
                continue
            time.sleep(0.05)
    try:
        yield
    finally:
        try:
            lock_dir.rmdir()
        except OSError:
            pass


def _idle_reminders_lock(timeout_sec: float = 2.0):
    """Mutex on ``agent-state.idle-reminders``. Only the plugin tick writes it,
    but SwiftBar runs the plugin concurrently (scheduled tick + hook-fired
    ``refreshallplugins``). :func:`idle_reminders.reconcile` holds this across
    the whole read→decide→fire→write so two ticks can't fire the same reminder
    twice; :func:`_write_idle_reminders_locked` is the reentrancy-safe write it
    uses inside."""
    return _mkdir_lock(core._IDLE_REMINDERS_LOCK_DIR, timeout_sec)


def _blocked_reminders_lock(timeout_sec: float = 2.0):
    """Mutex on ``agent-state.blocked-reminders`` — the 🔴 twin of
    :func:`_idle_reminders_lock`, held by
    :func:`idle_reminders.reconcile_blocked` for the same reason: two
    overlapping SwiftBar ticks must not both decide the same escalation step
    is due."""
    return _mkdir_lock(core._BLOCKED_REMINDERS_LOCK_DIR, timeout_sec)


def _usage_alerts_lock(timeout_sec: float = 2.0):
    """Mutex on ``agent-state.usage-alerts``. Only the plugin tick writes it,
    but SwiftBar runs the plugin concurrently (scheduled tick + hook-fired
    ``refreshallplugins``). :func:`usage_alerts.reconcile` holds this across the
    whole read→decide→fire→write so two ticks can't fire the same threshold
    twice; :func:`_write_usage_alerts_locked` is the reentrancy-safe write it
    uses inside."""
    return _mkdir_lock(core._USAGE_ALERTS_LOCK_DIR, timeout_sec)


def _parse_clicks(raw: str) -> dict[str, int]:
    """Decode click TSV text into ``{sid: ts}``. Pure helper."""
    out: dict[str, int] = {}
    for line in raw.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        sid, ts_raw = parts[0], parts[1]
        try:
            ts = int(ts_raw)
        except ValueError:
            continue
        out[sid] = ts
    return out


_IDE_GROUP_UNSAFE_RE = re.compile(r"[|\x00-\x1f\x7f]+")


def _read_ide_globalstate(db: Path) -> dict:
    """Return the extension's globalState blob from one database, or ``{}``.

    Two features read this blob on the same tick — the session groups and the
    archive — so the parse is cached on the file's identity
    (:func:`_read_ide_globalstate_cached`) and the second caller pays nothing.

    **Callers must treat the result as read-only.** It is the cached object,
    not a copy; mutating it would poison the other reader.
    """
    try:
        st = db.stat()
    except OSError:
        return {}
    return _read_ide_globalstate_cached(str(db), st.st_size, st.st_mtime_ns)


@functools.lru_cache(maxsize=8)
def _read_ide_globalstate_cached(
    db_str: str, size: int, mtime_ns: int
) -> dict:
    """Backing store for :func:`_read_ide_globalstate`.

    Opened read-only (``mode=ro``) with a short timeout: the editor may hold
    the file while running, and the menu can't afford to block on someone
    else's writer. A missing table or a value that isn't a JSON object is
    treated the same as a missing file. Keyed on the filesystem identity, so
    an edit by the editor invalidates the entry naturally.
    """
    db = Path(db_str)
    if not db.is_file():
        return {}
    # Percent-encode the path: "Application Support" has a space, and a "?"
    # or "#" anywhere in the path would otherwise be parsed as URI syntax.
    uri = "file:" + quote(str(db)) + "?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True, timeout=0.2)
        try:
            row = con.execute(
                "SELECT value FROM ItemTable WHERE key = ?",
                (core.IDE_GLOBALSTATE_KEY,),
            ).fetchone()
        finally:
            con.close()
    except (sqlite3.Error, OSError, ValueError):
        return {}
    if not row or not row[0]:
        return {}
    raw = row[0]
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="replace")
    if not isinstance(raw, str):
        return {}
    try:
        blob = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return {}
    return blob if isinstance(blob, dict) else {}


def _parse_ide_groups(blob: dict) -> dict[str, str]:
    """Decode ``sessionGroups:*`` entries into ``{sid: group_name}``. Pure helper.

    Mirrors the extension's own validator (2.1.241): every field is type-checked,
    duplicate group ids are dropped, names are trimmed and truncated, and the
    per-blob totals are capped (:data:`core.IDE_GROUPS_MAX`,
    :data:`core.IDE_GROUP_SESSION_IDS_MAX`) so a huge or hostile blob can't
    stretch the render tick.

    Two deviations, both deliberate:

    * ids that don't match :data:`core._SESSION_ID_RE` are dropped — this is
      what discards the ``remote:`` prefixed cloud sessions (no transcript on
      this machine, so nothing to attach them to) along with any junk;
    * names are stripped of ``|`` and control bytes, which would otherwise
      corrupt the SwiftBar row they end up in.

    First writer wins on a duplicate session id — a session can only appear in
    one group per workspace, and across workspaces the earlier key is as good
    a pick as any.
    """
    out: dict[str, str] = {}
    for key, value in blob.items():
        if not key.startswith(core.IDE_SESSION_GROUPS_PREFIX):
            continue
        if not isinstance(value, list):
            continue
        seen_gids: set[str] = set()
        for entry in value:
            if len(seen_gids) >= core.IDE_GROUPS_MAX:
                break
            if not isinstance(entry, dict):
                continue
            gid = entry.get("id")
            if (
                not isinstance(gid, str)
                or not gid
                or len(gid) > core.IDE_GROUP_ID_MAX
                or gid in seen_gids
            ):
                continue
            name = entry.get("name")
            if not isinstance(name, str):
                continue
            name = _IDE_GROUP_UNSAFE_RE.sub(" ", name).strip()
            name = name[: core.IDE_GROUP_NAME_MAX].strip()
            if not name:
                continue
            seen_gids.add(gid)
            sids = entry.get("sessionIds")
            if not isinstance(sids, list):
                continue
            for sid in sids:
                if len(out) >= core.IDE_GROUP_SESSION_IDS_MAX:
                    return out
                if not isinstance(sid, str) or not core._SESSION_ID_RE.match(sid):
                    continue
                out.setdefault(sid, name)
    return out


def _read_reminders(path: Path) -> dict[str, tuple[int, int]]:
    """Load a reminder sidecar into ``{sid: (episode_ts, fired_count)}``.

    Three-column TSV (``sid\tepisode_ts\tfired_count``), shared by the 🟢
    idle and 🔴 blocked reminders — the two differ only in which moment
    ``episode_ts`` pins (the Stop, or the start of the waiting episode). A row
    missing a column or with non-integer numbers is dropped silently — same
    fail-open stance as :func:`read_clicks`; the worst case is one extra
    reminder, never a crashed menu.
    """
    if not path.exists():
        return {}
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    out: dict[str, tuple[int, int]] = {}
    for line in raw.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        sid = parts[0]
        try:
            episode_ts = int(parts[1])
            fired = int(parts[2])
        except ValueError:
            continue
        out[sid] = (episode_ts, fired)
    return out


def _write_reminders_locked(
    path: Path, state: dict[str, tuple[int, int]], label: str
) -> None:
    """Atomically replace a reminder sidecar — **without** taking its lock.

    Both reconcilers hold their lock across the whole read→decide→fire→write
    so two overlapping SwiftBar ticks can't both observe the same ``fired``
    count and fire the same reminder twice (a double banner + double speech).
    The mkdir lock is not reentrant, so they write through this unlocked
    variant rather than the public wrappers.

    An empty ``state`` removes the file, so a quiet machine leaves no sidecar
    behind. Best-effort: any OSError is logged under ``label`` and swallowed,
    so a write failure never takes the menu down.
    """
    if not state:
        try:
            path.unlink()
        except OSError:
            pass
        return
    lines = [f"{sid}\t{episode}\t{fired}" for sid, (episode, fired) in state.items()]
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        tmp.replace(path)
    except OSError as exc:
        _warn(f"{label} write failed: {exc}")
        try:
            tmp.unlink()
        except OSError:
            pass


def read_usage() -> core.Usage | None:
    """Read account-level subscription usage from the Claude store."""
    if not core.USAGE_PATH.exists():
        return None
    try:
        raw = core.USAGE_PATH.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    parts = raw.strip().split("\t")
    if len(parts) < 5:
        return None
    try:
        record_ts = int(parts[0])
        five_used = int(parts[1])
        int(parts[2])  # validate five_resets_at is numeric; keep the string
        seven_used = int(parts[3])
        int(parts[4])  # validate seven_resets_at is numeric; keep the string
    except ValueError:
        return None
    return core.Usage(
        record_ts=record_ts,
        five_used=five_used,
        five_resets_at=parts[2],
        seven_used=seven_used,
        seven_resets_at=parts[4],
    )


def read_usage_alerts() -> tuple[str, int] | None:
    """Load the usage-alert progress as ``(window_key, max_threshold_fired)``.

    Single-row two-column TSV (``five_resets_at\tmax_threshold_fired``).
    Returns ``None`` when absent / unreadable / malformed — meaning no
    threshold has fired for any window yet. ``window_key`` is the 5-hour
    window's ``resets_at`` string; :func:`usage_alerts.reconcile` resets the
    progress when it no longer matches the current snapshot's window.
    """
    if not core.USAGE_ALERTS_PATH.exists():
        return None
    try:
        raw = core.USAGE_ALERTS_PATH.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    parts = raw.strip().split("\t")
    if len(parts) < 2 or not parts[0]:
        return None
    try:
        max_fired = int(parts[1])
    except ValueError:
        return None
    return (parts[0], max_fired)


def _write_usage_alerts_locked(state: tuple[str, int] | None) -> None:
    """Body of :func:`write_usage_alerts` **without** acquiring the lock.

    :func:`usage_alerts.reconcile` holds :func:`_usage_alerts_lock` across the
    whole read→decide→fire→write so two overlapping SwiftBar ticks can't both
    observe the same ``max_threshold_fired`` and fire the same threshold twice
    (the double-banner / double-speech bug). Because the mkdir lock is not
    reentrant, that caller writes through this unlocked variant rather than
    :func:`write_usage_alerts`.
    """
    if state is None:
        try:
            core.USAGE_ALERTS_PATH.unlink()
        except OSError:
            pass
        return
    window_key, max_fired = state
    tmp = core.USAGE_ALERTS_PATH.with_suffix(
        core.USAGE_ALERTS_PATH.suffix + f".{os.getpid()}.tmp"
    )
    try:
        core.USAGE_ALERTS_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(f"{window_key}\t{max_fired}\n", encoding="utf-8")
        tmp.replace(core.USAGE_ALERTS_PATH)
    except OSError as exc:
        _warn(f"usage-alerts write failed: {exc}")
        try:
            tmp.unlink()
        except OSError:
            pass


_MARKER_FIELD_DIVIDER = " - "


def _parse_marker_line(line: str, marker: str) -> tuple[str, str] | None:
    """Split one summary-marker line into ``(name, summary)``.

    ``marker`` is ``notify_summary_marker`` (the line prefix). Leading and
    trailing markdown emphasis (``*``/``_`` runs) is stripped first, so
    ``*-- …*``, ``_-- …_`` and a bare ``-- …`` all parse. The line must then
    start with the marker; the remainder is split once on the first
    :data:`_MARKER_FIELD_DIVIDER` into the session name and the summary. A
    remainder without that divider is the legacy single-field form — summary
    only, empty name. Returns ``None`` when ``line`` isn't a marker line.
    """
    if not marker:
        return None
    stripped = line.strip().strip("*_").strip()
    if not stripped.startswith(marker):
        return None
    rest = stripped[len(marker):].strip()
    name, divider, summary = rest.partition(_MARKER_FIELD_DIVIDER)
    if not divider:
        return "", rest
    return name.strip(), summary.strip()


def current_git_branch(cwd: str) -> str:
    """Return the branch currently checked out in ``cwd``, or empty string.

    Reads ``.git/HEAD`` directly — no ``git`` subprocess, no PATH dependency.
    Transparently follows the worktree indirection where ``.git`` is a file
    of the form ``gitdir: <path-to-real-gitdir>``.
    """
    if not cwd:
        return ""
    try:
        marker = Path(cwd) / ".git"
        if not marker.exists():
            return ""
        if marker.is_dir():
            head_file = marker / "HEAD"
        else:
            indirection = marker.read_text(encoding="utf-8", errors="replace").strip()
            if not indirection.startswith("gitdir:"):
                return ""
            head_file = Path(indirection.split(":", 1)[1].strip()) / "HEAD"
        head = head_file.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    ref_prefix = "ref: refs/heads/"
    if head.startswith(ref_prefix):
        return head[len(ref_prefix):]
    return head[:7]  # detached HEAD → short SHA


def is_worktree_checkout(cwd: str) -> bool:
    """Return ``True`` when ``cwd`` is a git *worktree* checkout.

    A linked worktree stores ``.git`` as a *file* whose content begins with
    ``gitdir: <path-to-real-gitdir>`` rather than as the usual ``.git``
    directory. We only test that marker shape — the actual gitdir target
    isn't followed here (callers that need the branch use
    :func:`current_git_branch`). Fail-soft: empty ``cwd`` or any ``OSError``
    yields ``False``.
    """
    if not cwd:
        return False
    try:
        marker = Path(cwd) / ".git"
        if not marker.is_file():
            return False
        head = marker.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return head.lstrip().startswith("gitdir:")


def worktree_main_repo(cwd: str) -> str:
    """Path of the repository a worktree checkout belongs to, or ``""``.

    A linked worktree's ``.git`` file points at the owning repo's gitdir::

        gitdir: /Users/me/Projects/Repo/.git/worktrees/my-branch

    Everything from ``/.git/worktrees/`` onwards is stripped, leaving the main
    checkout. Used for the project label: a worktree's own directory name is
    usually the branch name, which the submenu already shows on its own line —
    so labelling the row with it says the same thing twice and hides which
    project this actually is. Fail-soft: not a worktree, an unexpected marker
    shape, or any ``OSError`` yields ``""`` and the caller keeps its default.
    """
    if not cwd:
        return ""
    try:
        marker = Path(cwd) / ".git"
        if not marker.is_file():
            return ""
        head = marker.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    if not head.startswith("gitdir:"):
        return ""
    gitdir = head[len("gitdir:"):].strip()
    needle = "/.git/worktrees/"
    idx = gitdir.find(needle)
    if idx <= 0:
        return ""
    return gitdir[:idx]


def project_path(cwd: str) -> str:
    """Directory a session's project label is taken from.

    The owning repository for a linked worktree (see
    :func:`worktree_main_repo`), else ``cwd`` itself. Shared by the menu row
    and the notification banner subtitle so both name the same project.
    """
    return worktree_main_repo(cwd) or cwd


_USER_SYS_PREFIXES = (
    "<system-reminder",
    "<command-name",
    "<command-message",
    "<command-stdout",
    "<command-stderr",
    "<local-command-stdout",
    "<ide_opened_file",
    "<ide_selection",
    "[Request interrupted",
)


def _user_prompt_text(content: object) -> str:
    """Return the raw prompt text for a ``type:"user"`` event, or ``""``.

    Filters out the noise that Claude Code stores as user-events alongside
    real prompts: ``tool_result`` payloads (continuity for assistant tool
    calls), IDE/harness wrappers (``<system-reminder>``, ``<ide_*>``,
    ``<command-*>``) and the synthetic ``[Request interrupted …]`` line
    Claude Code injects when a tool call is cancelled. What's left is
    what the user actually typed — exactly what we want behind the
    aiTitle fallback.
    """
    if isinstance(content, str):
        text = content
    elif isinstance(content, list) and content:
        first = content[0] if isinstance(content[0], dict) else {}
        if first.get("type") != "text":
            return ""
        text = first.get("text", "")
    else:
        return ""
    if not isinstance(text, str):
        return ""
    stripped = text.strip()
    if not stripped:
        return ""
    if stripped.startswith(_USER_SYS_PREFIXES):
        return ""
    return _clean_text(stripped)


_TOOL_INPUT_PREVIEW_KEY = {
    "Bash": "command",
    "Read": "file_path",
    "Write": "file_path",
    "Edit": "file_path",
    "NotebookEdit": "notebook_path",
    "Grep": "pattern",
    "Glob": "pattern",
    "WebFetch": "url",
    "WebSearch": "query",
    "ToolSearch": "query",
    "Task": "description",
    "Agent": "description",
    "AskUserQuestion": "header",
    "Skill": "skill",
    "ScheduleWakeup": "reason",
    "Monitor": "command",
}


def _summarise_tool_use(name: str, input_obj: object) -> str:
    """Format one ``tool_use`` chunk as a single tooltip line.

    Used as the main row's NSMenuItem tooltip — surfaces *what Claude
    is doing right now* (``Read: main.py``, ``Bash: pytest …``) on
    hover. No truncation: tooltips have plenty of room and the full
    command/path is the whole point. Whitespace is collapsed so the
    tooltip stays a single readable line; NSMenuItem.toolTip respects
    ``\\n`` but multi-line tooltips crowd the menu and the preview is
    meant to be glanceable. Returns ``""`` for a chunk with no
    rendered tool name (caller skips rendering).
    """
    if not isinstance(name, str) or not name:
        return ""
    if not isinstance(input_obj, dict):
        return name
    preview_key = _TOOL_INPUT_PREVIEW_KEY.get(name)
    candidate = input_obj.get(preview_key) if preview_key else None
    if not isinstance(candidate, str) or not candidate.strip():
        # Generic fallback: the first string value the tool was called
        # with — typically the most meaningful arg for tools not in the
        # map above (and a sensible default for new tools we haven't
        # explicitly modelled).
        for value in input_obj.values():
            if isinstance(value, str) and value.strip():
                candidate = value
                break
    if not isinstance(candidate, str) or not candidate.strip():
        return name
    preview = " ".join(candidate.split())
    return f"{name}: {preview}"
