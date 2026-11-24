#!/usr/bin/python3
"""Read sessions attached to the standalone Kimi Code editor extension."""
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from agentsbar.provider import run
from providers.kimi import usage


def activity(wire, live):
    """Read a bounded tail. A truncated start leaves the phase unknown."""
    phase, completed, changed = "unknown", None, None
    reply = ""
    duration = None
    pending = set()
    with wire.open("rb") as stream:
        start = max(0, os.fstat(stream.fileno()).st_size - 262144)
        stream.seek(start)
        if start:
            stream.readline()
        for line in stream:
            try:
                event = json.loads(line)
            except (ValueError, UnicodeError):
                continue
            if not isinstance(event, dict) or type(event.get("time")) is not int:
                continue
            kind = event.get("type")
            when = event["time"] // 1000
            if kind == "context.append_loop_event":
                entry = event.get("event")
                if isinstance(entry, dict):
                    if entry.get("type") == "step.begin":
                        reply = ""
                    part = entry.get("part")
                    if entry.get("type") == "content.part" and isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str):
                        reply = part["text"].rstrip()[-2048:]
                continue
            if kind in ("turn.ended", "prompt.completed"):
                if kind == "turn.ended" and type(event.get("durationMs")) is int:
                    duration = event["durationMs"] / 1000
                pending.clear()
                completed = when if event.get("reason") == "completed" else None
                phase = "idle" if completed else "unknown"
            elif kind == "turn.prompt":
                duration = None
                reply = ""
                pending.clear()
                phase, completed = "working", None
            elif kind in ("interaction.request", "interaction.resolved") and isinstance(event.get("id"), str):
                if kind == "interaction.request":
                    pending.add(event["id"])
                else:
                    pending.discard(event["id"])
                phase, completed = ("waiting" if pending else "working"), None
            else:
                continue
            changed = when
    if phase in ("working", "waiting") and not live:
        phase = "unknown"
    return phase, completed, changed, reply, duration


def store_root(request):
    return Path(request["config"].get("root") or os.environ.get("KIMI_CODE_HOME") or "~/.kimi-code").expanduser()


def read(request):
    root = store_root(request)
    result = {}
    partial = False
    keys = request["keys"] if request["op"] == "lookup" else [request.get("key", {})]
    wanted = {key.get("native_id") for key in keys}
    for file in (root / "sessions").glob("*/*/state.json"):
        if request["op"] != "scan" and file.parent.name not in wanted:
            continue
        try:
            state = json.loads(file.read_bytes())
            sid = file.parent.name
            if state.get("id") != sid:
                continue
            lock = root / "locks" / "sessions" / (sid + ".lock")
            holder = {}
            try:
                holder = json.loads(lock.read_bytes())
            except (OSError, ValueError):
                pass
            owner = holder.get("clientIdentity")
            if owner and owner != "kimi_code_vscode":
                continue
            if not owner and "vscode_legacy_approval" not in (state.get("custom") or {}):
                continue
            updated = int(state["updatedAt"]) // 1000
            wire = file.parent / "agents/main/wire.jsonl"
            if wire.is_file():
                updated = max(updated, int(wire.stat().st_mtime))
            if request["op"] == "scan" and updated < request["since"] and not owner:
                continue
            live = False
            if owner and type(holder.get("pid")) is int and holder["pid"] > 0:
                try:
                    os.kill(holder["pid"], 0)
                    live = True
                except OSError:
                    pass
            phase, end, changed, reply, duration = activity(wire, live) if wire.is_file() else ("unknown", None, None, "", None)
            key = dict(provider_id="kimi", store_id="default", native_id=sid)
            row = dict(key=key, title=state.get("title") or state.get("lastPrompt") or sid,
                       cwd=state.get("cwd"), client="ide", phase=phase, archived=bool(state.get("archived")),
                       reply_tail=reply, turn_duration_sec=duration, last_activity_at=updated, completed_at=end, state_since=changed, actions=["reveal_folder"])
            if request["op"] != "scan" or updated >= request["since"] or phase in ("working", "waiting"):
                result[sid] = row, file.parent
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            partial = True
    return result, partial


def scan(request):
    rows, partial = read(request)
    result = {"sessions": [row for row, _ in rows.values()], "partial": partial}
    if request.get("include_tokens"):
        result["tokens"], incomplete = usage.tokens(rows, request["since"], request["now"])
        result["partial"] |= incomplete
    result["quota"] = usage.cached_quota(request, store_root(request))
    return result


def resolve(rows, key):
    item = rows.get(key["native_id"])
    return item if item and item[0]["key"] == key else None


def lookup(request):
    rows, partial = read(request)
    results = []
    for key in request["keys"]:
        item = resolve(rows, key)
        entry = dict(key=key, status="unavailable" if partial else "missing")
        if item:
            entry.update(status="found", session=item[0])
        results.append(entry)
    return {"results": results}


def act(request):
    rows, _ = read(request)
    item = resolve(rows, request["key"])
    if item and request["action"] == "reveal_folder":
        subprocess.run(["/usr/bin/open", str(item[1])], check=True)
        return {"ok": True}
    return {"ok": False, "error": "Kimi session or action unavailable"}


if __name__ == "__main__":
    sys.exit(run(scan, lookup, act))
