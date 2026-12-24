#!/usr/bin/python3
"""Discover local Codex threads in editor and terminal rollouts."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime
from pathlib import Path
import hashlib
import json
import math
import os
import re
import shlex
import shutil
import sqlite3
import stat as stat_module
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
ROLLOUT = re.compile(r"rollout-.*-(" + UUID + r")\.jsonl\Z", re.IGNORECASE)
ROW_TYPE = re.compile(rb'"type"\s*:\s*"(session_meta|event_msg|turn_context|response_item)"')
MAX_LINE = 2 * 1024 * 1024
PER_FILE = 4 * 1024 * 1024
PER_TICK = 24 * 1024 * 1024
EDITOR_APPS = {
    "vscode": "/Applications/Visual Studio Code.app",
    "vscodium": "/Applications/VSCodium.app",
    "cursor": "/Applications/Cursor.app",
    "vscode-insiders": "/Applications/Visual Studio Code - Insiders.app",
}
# A rollout only says "vscode" for any editor; the store's scheme names the fork actually in use.
EDITOR_NAMES = {"vscode": "VS Code", "vscodium": "VSCodium", "cursor": "Cursor", "vscode-insiders": "VS Code Insiders"}
RAISE_AND_OPEN = Path(__file__).resolve().parents[2] / "bin/raise-and-open.sh"


def timestamp(value):
    if isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except (ValueError, OverflowError, OSError):
            pass
    return None


def stores(request):
    return request.get("config", {}).get("stores", [
        {"id": "default", "root": os.environ.get("CODEX_HOME") or "~/.codex"}
    ])


def client_for(payload):
    source = payload.get("source")
    if source in ("cli", "vscode"):
        return "terminal" if source == "cli" else "vscode"
    if source is None:
        return {"codex_cli_rs": "terminal", "codex_vscode": "vscode"}.get(payload.get("originator"))
    return None


def record_limits(state, raw, observed):
    """Record the newest complete snapshot of each account bucket in this rollout."""
    if not isinstance(raw, dict):
        return
    bucket = raw.get("limit_id") or "codex"
    if not isinstance(bucket, str) or not bucket.isprintable() or len(bucket) > 100:
        return
    windows = []
    for label in ("primary", "secondary"):
        info = raw.get(label)
        if not isinstance(info, dict):
            continue
        pct, minutes, reset = (info.get(k) for k in ("used_percent", "window_minutes", "resets_at"))
        if (type(pct) not in (float, int) or not 0 <= pct <= 100 or type(minutes) is not int
                or minutes <= 0 or type(reset) is not int or reset <= 0):
            continue
        windows.append(dict(label=label, used_percent=int(pct), window_minutes=minutes, resets_at=reset))
    if windows:
        reports = state.setdefault("quota_reports", {})
        if bucket not in reports or observed >= reports[bucket]["observed_at"]:
            reports[bucket] = dict(observed_at=observed, windows=windows)


def update_thread(state, row, native):
    kind = row.get("type")
    payload = row.get("payload")
    if not isinstance(payload, dict):
        return
    when = timestamp(row.get("timestamp"))
    if kind == "session_meta":
        # A fork can start with its own metadata followed by its parent's entire history.
        if payload.get("id") != native:
            state["inherited"] = True
            state.pop("turn", None)
            state.pop("completed_at", None)
            state["phase"] = "unknown"
            return
        state["identified"] = True
        state["client"] = client_for(payload)
        source = payload.get("source")
        agent = source.get("subagent") if isinstance(source, dict) else None
        spawn = agent.get("thread_spawn") if isinstance(agent, dict) else None
        state.pop("parent", None)
        if isinstance(spawn, dict):
            parent = spawn.get("parent_thread_id")
            if isinstance(parent, str) and re.fullmatch(UUID, parent.lower()) and parent.lower() != native:
                state["parent"] = parent.lower()
                names = [spawn.get(k) for k in ("agent_nickname", "agent_role")]
                state["worker_title"] = " · ".join(v[:64] for v in names if isinstance(v, str) and v) or native[:8]
        state["cwd"] = payload.get("cwd")
        state["inherited"] = bool(payload.get("forked_from_id") or state.get("inherited"))
        state.setdefault("activity", when)
        return
    if not state.get("client") and not state.get("parent"):
        return
    if state.get("inherited"):
        # Trust an explicitly attributed turn if present in a newer wire format.
        if not (kind == "event_msg" and payload.get("type") == "task_started"
                and payload.get("thread_id") == native):
            return
        state["inherited"] = False
    if state.get("parent") and kind != "event_msg":
        return
    if kind == "turn_context":
        if isinstance(payload.get("model"), str):
            state["model"] = payload["model"]
        return
    if kind == "response_item" and payload.get("type") in ("function_call", "custom_tool_call"):
        name = payload.get("name")
        if isinstance(name, str):
            state["last_tool_use"] = name[:120]
        return
    if kind != "event_msg" or when is None:
        return
    event = payload.get("type")
    turn = payload.get("turn_id")
    if event == "task_started" and isinstance(turn, str) and turn:
        state.pop("reply_tail", None)
        state.update(turn=turn, turn_started_at=when, phase="working", activity=when, state_since=when)
        state.pop("completed_at", None)
    elif event in ("task_complete", "turn_aborted") and turn and turn == state.get("turn"):
        state.update(phase="idle", activity=when, state_since=when)
        if event == "task_complete":
            final = payload.get("last_agent_message")
            if not state.get("parent") and isinstance(final, str):
                state["reply_tail"] = final.rstrip()[-2048:]
            state["completed_at"] = when
        else:
            state.pop("completed_at", None)
        state.pop("turn", None)
    elif event in ("user_message", "agent_message", "token_count", "item_completed"):
        if state.get("parent"):
            if state.get("phase") == "working" and (not turn or turn == state.get("turn")):
                state["activity"] = when
            return
        if event == "token_count":
            record_limits(state, payload.get("rate_limits"), when)
        if event == "token_count" and isinstance(payload.get("info"), dict):
            info = payload["info"]
            usage = info.get("last_token_usage")
            capacity = info.get("model_context_window")
            used = usage.get("total_tokens") if isinstance(usage, dict) else None
            if type(capacity) is int and capacity > 0 and type(used) is int and used >= 0:
                state.update(context_used=used, context_window_tokens=capacity)
        if event == "agent_message" and state.get("turn") and (not turn or turn == state["turn"]):
            message = payload.get("message")
            if isinstance(message, str) and payload.get("phase") != "commentary":
                state["reply_tail"] = message.rstrip()[-2048:]
        if event == "user_message" and not state.get("first_prompt"):
            message = payload.get("message")
            if isinstance(message, str) and message.strip():
                state["first_prompt"] = message.strip().split("\n", 1)[0][:120]
        if state.get("phase") == "working" and (not turn or turn == state.get("turn")):
            state["activity"] = when


def connect_cache(request):
    path = ":memory:"
    directory = request.get("cache_dir")
    if directory:
        try:
            root = Path(directory)
            root.mkdir(parents=True, exist_ok=True)
            path = str(root / "codex-index-v4.sqlite")
        except OSError:
            pass
    try:
        db = sqlite3.connect(path, timeout=0.3)
        db.executescript("""
          CREATE TABLE IF NOT EXISTS files (
            path TEXT PRIMARY KEY, device INTEGER, inode INTEGER, size INTEGER,
            mtime INTEGER, pos INTEGER, skipping INTEGER, state TEXT);
          CREATE TABLE IF NOT EXISTS account_limits (
            root TEXT, bucket TEXT, observed REAL, windows TEXT, PRIMARY KEY(root,bucket));
          CREATE TABLE IF NOT EXISTS titles (
            path TEXT, id TEXT, title TEXT, PRIMARY KEY(path,id));
        """)
    except sqlite3.Error:
        if path == ":memory:":
            raise
        return connect_cache({})
    return db


def fingerprint(file, pos):
    # A writer can truncate and regrow in place between polls without changing the inode.
    head = os.pread(file.fileno(), min(256, pos), 0)
    tail = os.pread(file.fileno(), min(256, pos), max(0, pos - 256))
    return hashlib.blake2s(head + tail).hexdigest()


def read_changes(db, path, stat, budget, native=None):
    """Commit offsets only through complete records; chunk oversized lines without buffering them."""
    name = str(path)
    cached = db.execute("SELECT device,inode,size,mtime,pos,skipping,state FROM files WHERE path=?",
                        (name,)).fetchone()
    reset = (not cached or cached[:2] != (stat.st_dev, stat.st_ino) or stat.st_size < cached[2]
             or (stat.st_size == cached[2] and stat.st_mtime_ns != cached[3]))
    if reset:
        state, pos, skipping = {}, 0, False
        if native is None:
            db.execute("DELETE FROM titles WHERE path=?", (name,))
    else:
        pos, skipping, state = cached[4], cached[5], json.loads(cached[6])
        if cached[2] == stat.st_size and cached[3] == stat.st_mtime_ns and state.get("caught_up"):
            return state
    state["caught_up"] = False
    if budget[0] <= 0:
        return state
    with path.open("rb") as f:
        if pos and fingerprint(f, pos) != state.get("fingerprint"):
            state, pos, skipping = {"caught_up": False}, 0, False
            if native is None:
                db.execute("DELETE FROM titles WHERE path=?", (name,))
        f.seek(pos)
        limit = min(stat.st_size, pos + min(PER_FILE, budget[0]))
        start = pos
        while pos < limit:
            line = f.readline(min(MAX_LINE + 1, stat.st_size - pos))
            if not line:
                break
            if not line.endswith(b"\n"):
                if len(line) > MAX_LINE or skipping:
                    skipping = True
                    pos += len(line)
                else:
                    # A writer still owns the final unfinished row. Re-read it after the next append.
                    state["caught_up"] = True
                    break
                continue
            pos += len(line)
            if skipping:
                skipping = False
                continue
            if native is not None:
                header = ROW_TYPE.search(line[:180])
                if (header and header.group(1) == b"response_item" and
                        not re.search(rb'"type"\s*:\s*"(function_call|custom_tool_call)"', line[:256])):
                    continue
            try:
                row = json.loads(line)
            except (ValueError, UnicodeError, RecursionError):
                continue
            if not isinstance(row, dict):
                continue
            if native is not None:
                update_thread(state, row, native)
            elif isinstance(row.get("id"), str) and isinstance(row.get("thread_name"), str):
                db.execute("INSERT OR REPLACE INTO titles VALUES (?,?,?)",
                           (name, row["id"].lower(), row["thread_name"][:512]))
        budget[0] -= f.tell() - start
        state["fingerprint"] = fingerprint(f, pos)
    state["caught_up"] = state["caught_up"] or pos == stat.st_size
    db.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,?,?)",
               (name, stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns,
                pos, int(skipping), json.dumps(state)))
    return state


def recent_hooks(store, native, now):
    live_dir = store.get("hook_dir")
    if not live_dir:
        return {}
    try:
        event = json.loads((Path(live_dir).expanduser() / (native + ".json")).read_text())
        if (not isinstance(event, dict) or event.get("id") != native
                or event.get("phase") not in ("idle", "working")
                or not isinstance(event.get("at"), (int, float)) or event["at"] > now + 5):
            return {}
        return event
    except (OSError, ValueError, UnicodeError):
        return {}


def cli_binary(store):
    value = store.get("codex_bin") or shutil.which("codex")
    if isinstance(value, str):
        path = Path(value).expanduser()
        if path.is_absolute() and path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return None


def describe(store, native, path, stat, state, title, archived, now, ttl):
    activity = state.get("activity")
    phase = state.get("phase", "unknown") if state["caught_up"] else "unknown"
    complete = state.get("completed_at") if state["caught_up"] else None
    hook = recent_hooks(store, native, now)
    evidence = "rollout"
    if hook and hook["at"] >= (activity or 0):
        evidence = "hook"
        activity, phase = hook["at"], hook["phase"]
        if hook.get("event") == "Stop":
            complete = hook["at"]
        elif hook.get("event") == "SessionEnd":
            complete = hook.get("completed_at") or complete
        else:
            complete = None
    if phase == "working" and (activity is None or now - activity > ttl):
        phase = "unknown"
    # The mtime helps discover a transcript; it never causes a working or completed signal.
    activity = activity if activity is not None else stat.st_mtime
    client = state["client"]
    actions = ["reveal_file"]
    cwd = state.get("cwd")
    if not isinstance(cwd, str) or not Path(cwd).is_absolute():
        cwd = None
    if cwd and Path(cwd).is_dir():
        actions.append("reveal_folder")
    if client == "vscode" and store.get("editor_scheme") in EDITOR_APPS:
        actions.insert(0, "open")
    if client == "terminal" and phase == "idle" and "reveal_folder" in actions and not archived and cli_binary(store):
        actions.insert(0, "resume_terminal")
    return dict(key=dict(provider_id="codex", store_id=store["id"], native_id=native),
                title=title or state.get("first_prompt") or native[:8], last_activity_at=activity,
                phase=phase, completed_at=complete, client=client, model=state.get("model"),
                display_client=EDITOR_NAMES.get(store.get("editor_scheme")) if client == "vscode" else None,
                cwd=cwd, archived=archived, actions=actions, evidence=evidence,
                state_since=hook["at"] if evidence == "hook" else state.get("state_since"),
                context_used=state.get("context_used"), context_window_tokens=state.get("context_window_tokens"),
                turn_duration_sec=(complete - state["turn_started_at"] if complete == state.get("completed_at")
                                   and complete is not None and state.get("turn_started_at") is not None else None),
                reply_tail=state.get("reply_tail"), folder_action_target="cwd", last_tool_use=state.get("last_tool_use"))


def fresh_hook_ids(store, cutoff):
    directory = store.get("hook_dir")
    if not directory:
        return set()
    fresh = set()
    try:
        for path in Path(directory).expanduser().glob("*.json"):
            if re.fullmatch(UUID, path.stem) and path.stat().st_mtime >= cutoff:
                fresh.add(path.stem)
    except OSError:
        pass
    return fresh


def candidates(root, wanted, cutoff, errors, with_hooks):
    items = []
    for folder, archived in (("sessions", False), ("archived_sessions", True)):
        base = root / folder
        try:
            base.stat()
        except FileNotFoundError:
            continue
        except OSError as exc:
            errors.append(str(exc))
            continue
        for directory, _, names in os.walk(base, onerror=lambda exc: errors.append(str(exc))):
            for name in names:
                match = ROLLOUT.fullmatch(name)
                if not match:
                    continue
                native = match.group(1).lower()
                if wanted is not None and native not in wanted:
                    continue
                path = Path(directory) / name
                try:
                    stat = path.lstat()
                    if not stat_module.S_ISREG(stat.st_mode):
                        continue
                    if wanted is None and stat.st_mtime < cutoff and native not in with_hooks:
                        continue
                    items.append((stat.st_mtime_ns, path, native, archived, stat))
                except OSError as exc:
                    errors.append(str(exc))
    return sorted(items, reverse=True)


def collect(request, wanted=None, quota=None):
    now = request.get("now", time.time())
    since = request.get("since", 0)
    ttl = max(1, int(request.get("config", {}).get("working_ttl_seconds", 600)))
    budget, found, failed, errors = [PER_TICK], {}, set(), []
    with closing(connect_cache(request)) as db, db:
        for store in stores(request):
            sid = store["id"]
            if wanted is not None and sid not in wanted:
                continue
            root = Path(store["root"]).expanduser().absolute()
            before = len(errors)
            try:
                root.stat()
            except FileNotFoundError:
                # A program which isn't installed contributes no visible sessions.
                if wanted is not None or "stores" in request.get("config", {}):
                    errors.append("Missing Codex store: " + sid)
                failed.add(sid)
                continue
            except OSError as exc:
                errors.append(str(exc))
                failed.add(sid)
                continue
            index = root / "session_index.jsonl"
            try:
                if not read_changes(db, index, index.stat(), budget)["caught_up"]:
                    errors.append("Indexing Codex titles")
            except FileNotFoundError:
                db.execute("DELETE FROM titles WHERE path=?", (str(index),))
                db.execute("DELETE FROM files WHERE path=?", (str(index),))
            except OSError as exc:
                errors.append(str(exc))
            cutoff = min(now - ttl, since)
            items = candidates(root, None if wanted is None else wanted[sid], cutoff, errors,
                               fresh_hook_ids(store, cutoff) if wanted is None else set())
            workers = {}
            for _, path, native, archived, stat in items:
                key = (sid, native)
                if key in found:
                    continue
                try:
                    state = read_changes(db, path, stat, budget, native)
                except OSError as exc:
                    errors.append(str(exc))
                    continue
                if not state.get("caught_up"):
                    errors.append("Indexing Codex history")
                if state.get("parent") and not archived and wanted is None:
                    phase = state.get("phase", "unknown") if state.get("caught_up") else "unknown"
                    if phase == "working" and now - (state.get("activity") or 0) > ttl:
                        phase = "unknown"
                    if phase == "idle" and state.get("completed_at") is None:
                        phase = "unknown"
                    workers.setdefault(native, (state["parent"], dict(title=state["worker_title"], phase=phase)))
                    continue
                if not state.get("identified") or not state.get("client"):
                    if not state.get("identified"):
                        failed.add(sid)
                    continue
                if state.get("caught_up") and quota is not None:
                    for bucket, report in state.get("quota_reports", {}).items():
                        if report["observed_at"] <= now:
                            db.execute("""INSERT INTO account_limits VALUES (?,?,?,?)
                                ON CONFLICT(root,bucket) DO UPDATE SET observed=excluded.observed,
                                windows=excluded.windows WHERE excluded.observed>account_limits.observed""",
                                (str(root), bucket, report["observed_at"], json.dumps(report["windows"])))
                title = db.execute("SELECT title FROM titles WHERE path=? AND id=?",
                                   (str(index), native)).fetchone()
                record = describe(store, native, path, stat, state, title[0] if title else None,
                                  archived, now, ttl)
                if wanted is not None or record["last_activity_at"] >= since or record["phase"] == "working":
                    found[key] = record, store, root, path
            # Child rollouts are evidence for their owning chat, never independent actions.
            for native, (parent, detail) in workers.items():
                seen = {native}
                while parent in workers and parent not in seen:
                    seen.add(parent)
                    parent = workers[parent][0]
                if (sid, parent) in found:
                    found[sid, parent][0].setdefault("worker_details", []).append(detail)
            if quota is not None:
                saved = db.execute("SELECT bucket,observed,windows FROM account_limits WHERE root=? ORDER BY bucket",
                                   (str(root),))
                for bucket, observed, encoded in saved:
                    for window in json.loads(encoded):
                        if observed <= now < window["resets_at"]:
                            quota.append(dict(window, store_id=sid, limit_id=bucket, observed_at=int(observed)))
            if before != len(errors):
                failed.add(sid)
    return found, failed, errors


def scan(request):
    quota = []
    found, _, errors = collect(request, quota=quota)
    return {"quota": quota, "sessions": [item[0] for item in found.values()], "partial": bool(errors),
            "error": errors[0] if errors else None}


def lookup(request):
    wanted = {}
    for key in request["keys"]:
        if key["provider_id"] == "codex":
            wanted.setdefault(key["store_id"], set()).add(key["native_id"])
    found, failed, _ = collect(request, wanted)
    configured = {store["id"] for store in stores(request)}
    result = []
    for key in request["keys"]:
        sid, native = key["store_id"], key["native_id"]
        item = found.get((sid, native)) if key["provider_id"] == "codex" else None
        if item:
            result.append(dict(key=key, status="found", session=item[0]))
        else:
            result.append(dict(key=key, status="unavailable" if sid in failed or sid not in configured else "missing"))
    return {"results": result}


def act(request):
    key, action = request["key"], request["action"]
    if key["provider_id"] != "codex" or not re.fullmatch(UUID, key["native_id"]):
        return {"ok": False, "error": "Invalid Codex thread"}
    found, _, _ = collect(request, {key["store_id"]: {key["native_id"]}})
    item = found.get((key["store_id"], key["native_id"]))
    if not item or action not in item[0]["actions"]:
        return {"ok": False, "error": "Action unavailable for this thread"}
    row, store, root, path = item
    if action == "open":
        route = "openai.chatgpt/local"
        if store.get("editor_open_with") == "codex_sessions":
            route = "alexey-local.codex-session-manager/open"
        url = f'{store["editor_scheme"]}://{route}/{key["native_id"]}'
        # Omit the Claude session ID: the helper only needs the workspace
        # to focus the editor before delivering this thread's URL.
        argv = ["/bin/bash", str(RAISE_AND_OPEN), url, row["cwd"] or "", EDITOR_APPS[store["editor_scheme"]]]
    elif action == "reveal_file":
        argv = ["/usr/bin/open", "-R", str(path)]
    elif action == "reveal_folder":
        argv = ["/usr/bin/open", row["cwd"]]
    else:
        cli = cli_binary(store)
        if not cli:
            return {"ok": False, "error": "Set codex_bin to the absolute path of the Codex executable"}
        # Terminal receives the shell command as an argv value, never as AppleScript source.
        cmd = "cd " + shlex.quote(row["cwd"]) + " && " + shlex.join(
            ["/usr/bin/env", "CODEX_HOME=" + str(root), cli, "resume", key["native_id"]])
        argv = ["/usr/bin/osascript", "-e", "on run argv", "-e", 'tell application "Terminal"',
                "-e", "activate", "-e", "do script (item 1 of argv)", "-e", "end tell",
                "-e", "end run", "--", cmd]
    try:
        subprocess.run(argv, check=True, timeout=8, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True}


if __name__ == "__main__":
    from agentsbar.provider import run
    sys.exit(run(scan, lookup, act))
