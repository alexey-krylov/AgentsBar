#!/usr/bin/python3
"""Capture Claude Code's per-session context window from statusLine stdin."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from hook import IDENT


def snapshot_path(root, sid):
    if not isinstance(sid, str) or not IDENT.fullmatch(sid):
        raise ValueError("Invalid session ID")
    return root / "agents-bar-context" / (sid + ".json")


def fields(capacity, used, remaining):
    if type(capacity) is not int or not 0 < capacity <= sys.maxsize:
        return {}
    result = {"context_window_tokens": capacity}
    if type(used) is int and 0 <= used <= sys.maxsize:
        result["context_used"] = used
    if type(remaining) in (float, int) and 0 <= remaining <= 100:
        result["context_remaining_percent"] = remaining
    return result


def record(root, payload):
    if not isinstance(payload, dict):
        return
    target = snapshot_path(root, payload.get("session_id"))
    window = payload.get("context_window")
    if not isinstance(window, dict):
        return
    used = None
    usage = window.get("current_usage")
    if isinstance(usage, dict):
        counts = [usage.get("input_tokens"), usage.get("cache_read_input_tokens", 0),
                  usage.get("cache_creation_input_tokens", 0)]
        if all(type(n) is int and 0 <= n <= sys.maxsize for n in counts):
            used = sum(counts)
    snapshot = fields(window.get("context_window_size"), used, window.get("remaining_percentage"))
    if not snapshot:
        return
    model = payload.get("model")
    if isinstance(model, dict) and isinstance(model.get("id"), str):
        snapshot["model"] = model["id"]
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    out = tempfile.NamedTemporaryFile("w", dir=target.parent, delete=False)
    temporary = Path(out.name)
    try:
        with out:
            json.dump(snapshot, out)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def read_context(root, sid, model, usage_since=0):
    try:
        with snapshot_path(root, sid).open("rb") as stream:
            if os.fstat(stream.fileno()).st_mtime < usage_since:
                return {}
            data = json.load(stream)
        if not isinstance(data, dict):
            return {}
        recorded_model = data.get("model")
        if model and recorded_model and model.removesuffix("[1m]") != recorded_model.removesuffix("[1m]"):
            return {}
        return fields(data.get("context_window_tokens"), data.get("context_used"),
                      data.get("context_remaining_percent"))
    except (AttributeError, OSError, ValueError, RecursionError):
        return {}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--forward", help="Run the original status line command with the same stdin.")
    args = parser.parse_args()
    raw = sys.stdin.buffer.read()
    try:
        record(args.root, json.loads(raw))
    except (OSError, ValueError, RecursionError):
        pass
    if args.forward is not None:
        # The command is the user's existing shell program from settings. Never
        # interpolate Claude's JSON or session ID into its command line.
        code = subprocess.run(args.forward, shell=True, input=raw).returncode
        return code if code >= 0 else 128 - code
    return 0


if __name__ == "__main__":
    sys.exit(main())
