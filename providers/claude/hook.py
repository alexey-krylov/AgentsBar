#!/usr/bin/python3
"""Record Claude Code hook events using the ClaudeAgentsBar-compatible TSV layout."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time


STATES = {"UserPromptSubmit": "working", "PreToolUse": "working", "PostToolUse": "working",
          "PermissionRequest": "waiting", "Notification": "waiting", "Stop": "idle", "SubagentStop": "stopped"}
IDENT = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_-]{0,63}\Z")


def clean(value):
    return " ".join(value.splitlines()).replace("\t", " ") if isinstance(value, str) else ""


def record(root, event, now):
    sid, aid = event.get("session_id"), event.get("agent_id") or ""
    kind = event.get("hook_event_name")
    state = STATES.get(kind) if isinstance(kind, str) else None
    if not state or not isinstance(sid, str) or not IDENT.fullmatch(sid):
        return
    if not isinstance(aid, str) or (aid and (not IDENT.fullmatch(aid) or state not in ("working", "stopped"))):
        return
    if not aid and state == "stopped":
        return
    root.mkdir(parents=True, exist_ok=True)
    file = root / ("agent-state.subagents.tsv" if aid else "agent-state.tsv")
    key = [sid, aid] if aid else [sid]
    lock = Path(str(file) + ".lock.d")
    # Serialize our writers, including stale-directory recovery. Legacy readers
    # and writers coordinate through the same mkdir lock. flock is released by
    # the kernel even if this hook is killed during replacement.
    guard = (root / (file.name + ".recorder-lock")).open("a")
    deadline = time.monotonic() + 2
    while True:
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
            lock.mkdir()
            break
        except BlockingIOError:
            if time.monotonic() >= deadline:
                guard.close()
                raise OSError("Timed out waiting for the Claude hook recorder")
            time.sleep(0.025)
        except FileExistsError:
            if time.monotonic() >= deadline:
                try:
                    # Legacy updates usually finish in milliseconds. Only an
                    # empty lock left behind for a full minute is recoverable.
                    if time.time() - lock.stat().st_mtime > 60:
                        lock.rmdir()
                        lock.mkdir()
                        break
                except OSError:
                    pass
                guard.close()
                raise OSError("Timed out acquiring the Claude hook state lock")
            time.sleep(0.025)
    temp = None
    try:
        try:
            rows = [line.split("\t") for line in file.read_text(errors="replace").splitlines()]
        except FileNotFoundError:
            rows = []
        existing = next((row for row in rows if row[:len(key)] == key), [])
        now = str(now)
        if aid:
            same = len(existing) >= 6 and existing[3] == state and existing[4].isdigit()
            since = existing[4] if same else now
            first = existing[6] if len(existing) >= 7 and existing[6].isdigit() else since
            role = clean(event.get("agent_type")) or (existing[2] if len(existing) >= 3 else "")
            replacement = [sid, aid, role, state, since, now, first]
        else:
            same = len(existing) >= 6 and existing[1] == state and existing[5].isdigit()
            replacement = [sid, state, now, kind, clean(event.get("cwd")), existing[5] if same else now]
        with tempfile.NamedTemporaryFile("w", dir=root, prefix=file.name + ".", delete=False) as writer:
            temp = Path(writer.name)
            for row in rows:
                if row[:len(key)] != key:
                    writer.write("\t".join(row) + "\n")
            writer.write("\t".join(replacement) + "\n")
        temp.replace(file)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
        lock.rmdir()
        guard.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    try:
        payload = json.load(sys.stdin)
        if isinstance(payload, dict):
            record(args.root, payload, int(time.time()))
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
