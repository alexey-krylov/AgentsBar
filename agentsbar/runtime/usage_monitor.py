"""Refresh Claude subscription usage outside the SwiftBar rendering process."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from . import core
from .core import _warn

_GET_USAGE_REQUEST = json.dumps(
    {
        "type": "control_request",
        "request_id": "cab_usage",
        "request": {"subtype": "get_usage"},
    }
)
_FETCH_TIMEOUT_SEC = 30.0
_CACHE_FALLBACK_MAX_AGE_SEC = 3600
_CLAUDE_CANDIDATES = (
    Path("/opt/homebrew/bin/claude"),
    Path("/usr/local/bin/claude"),
    core.HOME / ".claude" / "local" / "claude",
    core.HOME / ".local" / "bin" / "claude",
)


def _iso_to_epoch(value: object) -> int:
    """ISO-8601 ``resets_at`` → unix epoch seconds; 0 when unusable.

    The API hands back ``"2026-08-27T16:49:59.947591+00:00"``. Python 3.9's
    ``fromisoformat`` parses that offset form but **not** a trailing ``Z``, so
    normalise it first — the server has used both spellings historically and
    the cost of covering it is one ``replace``. Anything else (``None``, a
    number, a malformed string) reads as 0, which callers treat as "no reset
    time known".
    """
    if not isinstance(value, str) or not value:
        return 0
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        return int(datetime.fromisoformat(text).timestamp())
    except ValueError:
        return 0


def _window(rate_limits: object, key: str) -> tuple[int, int]:
    """One window's ``(utilization %, resets_at epoch)``; ``(-1, 0)`` if absent.

    ``utilization`` is floored to an int so it matches Claude Code's own usage
    view (which never rounds a percentage up) and so a 50 % alert threshold
    fires at a real 50 %, not at 49.6 %. A ``-1`` percentage means the window
    isn't in the payload at all (``null`` for a plan that doesn't have it),
    which :func:`snapshot_from_rate_limits` rejects.
    """
    if not isinstance(rate_limits, dict):
        return -1, 0
    window = rate_limits.get(key)
    if not isinstance(window, dict):
        return -1, 0
    used = window.get("utilization")
    if not isinstance(used, (int, float)) or isinstance(used, bool):
        return -1, 0
    return int(used), _iso_to_epoch(window.get("resets_at"))


def snapshot_from_rate_limits(rate_limits: object, record_ts: int) -> str | None:
    """Encode the account usage snapshot. The five-hour window requires a reset time."""
    five_used, five_reset = _window(rate_limits, "five_hour")
    if five_used < 0 or five_reset <= 0:
        return None
    seven_used, seven_reset = _window(rate_limits, "seven_day")
    if seven_used < 0:
        seven_used, seven_reset = 0, 0
    return "\t".join(
        str(v) for v in (record_ts, five_used, five_reset, seven_used, seven_reset)
    )


def rate_limits_from_response(stdout: str) -> object | None:
    """Pull ``rate_limits`` out of a ``get_usage`` control response.

    The CLI answers on stdout with newline-delimited JSON; we want the
    ``control_response`` whose ``subtype`` is ``success``. Everything else on
    the stream (init frames, an error response, a stray log line) is skipped,
    and a payload that reports ``rate_limits_available: false`` — API-key auth,
    Bedrock, Vertex — yields ``None`` so nothing gets written.
    """
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict) or event.get("type") != "control_response":
            continue
        response = event.get("response")
        if not isinstance(response, dict) or response.get("subtype") != "success":
            continue
        payload = response.get("response")
        if not isinstance(payload, dict):
            continue
        if payload.get("rate_limits_available") is False:
            return None
        return payload.get("rate_limits")
    return None


def cached_rate_limits(
    claude_json: object, now: int, max_age_sec: int
) -> tuple[object, int] | None:
    """``(rate_limits, fetched_ts)`` from ``cachedUsageUtilization``, or ``None``.

    Claude Code stores the raw ``/api/oauth/usage`` body here along with
    ``fetchedAtMs``; any native ``claude`` run refreshes it. We return the
    timestamp so the caller can record **when the data was actually fetched**
    rather than when we read it — the menu's staleness gate keys on that, so a
    cached snapshot must not masquerade as fresh. A cache older than
    ``max_age_sec``, or one from the future (clock skew), reads as absent.
    """
    if not isinstance(claude_json, dict):
        return None
    cached = claude_json.get("cachedUsageUtilization")
    if not isinstance(cached, dict):
        return None
    fetched_ms = cached.get("fetchedAtMs")
    if not isinstance(fetched_ms, (int, float)) or isinstance(fetched_ms, bool):
        return None
    fetched_ts = int(fetched_ms // 1000)
    age = now - fetched_ts
    if age < 0 or age > max_age_sec:
        return None
    utilization = cached.get("utilization")
    if not isinstance(utilization, dict):
        return None
    return utilization, fetched_ts


def _claude_bin() -> str | None:
    """Absolute path to the ``claude`` CLI, or ``None`` when it isn't found."""
    found = shutil.which("claude")
    if found:
        return found
    for candidate in _CLAUDE_CANDIDATES:
        if candidate.exists() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def _read_claude_json() -> object | None:
    """Parse ``~/.claude.json``; ``None`` on any read/parse failure.

    It's a large file owned by Claude Code — we only ever read it, and a
    partial write racing our read just means "no cache this time".
    """
    try:
        raw = core.CLAUDE_JSON_PATH.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _query_claude() -> object | None:
    """Run the ``get_usage`` control request; ``rate_limits`` or ``None``.

    Runs from ``$HOME`` — the request needs no project context, and in headless
    ``-p`` mode there's no trust prompt to satisfy (verified: an untrusted
    directory answers fine and gets no entry in ``~/.claude.json``). stdin is
    the single request line; the CLI exits on its own once it has answered.
    """
    binary = _claude_bin()
    if binary is None:
        _warn("usage_monitor: `claude` not found in PATH — no usage data")
        return None
    try:
        result = subprocess.run(
            [
                binary,
                "-p",
                "--verbose",
                "--input-format",
                "stream-json",
                "--output-format",
                "stream-json",
            ],
            input=_GET_USAGE_REQUEST + "\n",
            capture_output=True,
            text=True,
            timeout=_FETCH_TIMEOUT_SEC,
            cwd=str(core.HOME),
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        _warn(f"usage_monitor: get_usage failed: {exc}")
        return None
    return rate_limits_from_response(result.stdout)


def _write_snapshot(row: str) -> None:
    """Replace :data:`core.USAGE_PATH` atomically; best-effort."""
    tmp = core.USAGE_PATH.with_suffix(core.USAGE_PATH.suffix + f".{os.getpid()}.tmp")
    try:
        core.USAGE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(row, encoding="utf-8")
        tmp.replace(core.USAGE_PATH)
    except OSError as exc:
        _warn(f"usage_monitor: snapshot write failed: {exc}")
        try:
            tmp.unlink()
        except OSError:
            pass


def _read_fetch_ts() -> int:
    """Epoch of the last fetch we started, or 0 if absent / unreadable / bad."""
    try:
        raw = core.USAGE_FETCH_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        return 0
    try:
        return int(raw)
    except ValueError:
        return 0


def _write_fetch_ts(now: int) -> None:
    """Record that a fetch just started; best-effort."""
    try:
        core.USAGE_FETCH_PATH.parent.mkdir(parents=True, exist_ok=True)
        core.USAGE_FETCH_PATH.write_text(f"{now}\n", encoding="utf-8")
    except OSError as exc:
        _warn(f"usage_monitor: fetch-marker write failed: {exc}")


def fetch(now: int) -> int:
    """Refresh from the local Claude cache, then the CLI, then the most recent usable cache."""
    claude_json = _read_claude_json()
    cached = cached_rate_limits(
        claude_json, now, core.CONFIG.usage_fetch_interval_sec
    )
    if cached is not None:
        rate_limits, record_ts = cached
        row = snapshot_from_rate_limits(rate_limits, record_ts)
        if row is not None:
            _write_snapshot(row)
            return 0

    rate_limits = _query_claude()
    if rate_limits is not None:
        row = snapshot_from_rate_limits(rate_limits, now)
        if row is not None:
            _write_snapshot(row)
            return 0

    # The call failed or answered without usable limits — a stale-but-recent
    # cache still beats a menu with no numbers at all.
    stale = cached_rate_limits(claude_json, now, _CACHE_FALLBACK_MAX_AGE_SEC)
    if stale is not None:
        rate_limits, record_ts = stale
        row = snapshot_from_rate_limits(rate_limits, record_ts)
        if row is not None:
            _write_snapshot(row)
            return 0
    return 1


def _spawn_fetch() -> None:
    """Start the usage worker without blocking the menu refresh."""
    try:
        subprocess.Popen(
            [sys.executable, "-m", "agentsbar.runtime.usage_monitor"],
            cwd=core.PLUGIN_DIR,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        _warn(f"usage_monitor: fetch spawn failed: {exc}")


def reconcile(now: int) -> None:
    """Spawn a usage fetch when one is due. Called every tick.

    The marker is written **before** the spawn, so a fetch that hangs (or a
    machine that wakes from sleep into a burst of ticks) can't stack up
    processes: at most one fetch per ``usage_fetch_interval_sec``, whatever
    happens to the child. Same crash-isolation contract as the other
    reconcilers — the caller wraps this so a hiccup never takes the menu down.
    """
    if not core.usage_monitor_enabled():
        return
    if now - _read_fetch_ts() < core.CONFIG.usage_fetch_interval_sec:
        return
    _write_fetch_ts(now)
    _spawn_fetch()


if __name__ == "__main__":
    import time

    sys.exit(fetch(int(time.time())))
