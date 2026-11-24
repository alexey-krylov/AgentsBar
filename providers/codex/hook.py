#!/usr/bin/python3
"""Optional passive Codex command hook. Register only the four root lifecycle events below."""

import fcntl
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time


STATES = {"UserPromptSubmit": "working", "Stop": "idle", "Interrupt": "idle", "SessionEnd": "idle"}
UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"


def write_event(directory, payload, at):
    event = payload.get("hook_event_name")
    if event not in STATES or payload.get("agent_id"):
        return
    file = payload.get("transcript_path")
    match = re.fullmatch(r"rollout-.*-(" + UUID + r")\.jsonl", Path(file).name) if isinstance(file, str) else None
    if not match:
        return
    native = match.group(1).lower()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = directory / (native + ".json")
    with (directory / (native + ".lock")).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            previous = json.loads(target.read_text())
        except (OSError, ValueError):
            previous = {}
        if previous.get("at", 0) >= at:
            return
        turn = payload.get("turn_id")
        if (event in ("Stop", "Interrupt") and turn and previous.get("phase") == "working"
                and previous.get("turn") and previous["turn"] != turn):
            return
        output = dict(id=native, event=event, phase=STATES[event], at=at, turn=turn)
        if event == "SessionEnd" and previous.get("event") in ("Stop", "SessionEnd"):
            output["completed_at"] = previous.get("completed_at") or previous["at"]
        with tempfile.NamedTemporaryFile("w", dir=str(directory), delete=False) as tmp:
            json.dump(output, tmp)
        try:
            os.replace(tmp.name, target)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        if len(sys.argv) == 2:
            write_event(Path(sys.argv[1]).expanduser(), json.load(sys.stdin), time.time())
    except (OSError, ValueError, TypeError, AttributeError):
        pass
