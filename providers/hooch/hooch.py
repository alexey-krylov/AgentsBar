#!/usr/bin/python3
"""Discover Hooch Code's v2 session headers across editor profiles."""

import json
import math
import os
import sqlite3
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from agentsbar.provider import run


EDITORS = {"vscode": "Code", "vscodium": "VSCodium"}
PHASES = ("working", "waiting", "idle", None)
READ_ERRORS = (OSError, UnicodeError, ValueError)


def timestamp(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return value if math.isfinite(value) else None
        except OverflowError:
            return None
    if isinstance(value, str):
        try:
            date = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return date.timestamp() if date.tzinfo is not None else None
        except (ValueError, OverflowError, OSError):
            pass
    return None


def local_directory(meta, chat):
    locations = (("chat", "folder"),) if chat else (("worktree", "folder"), ("folders", "working"))
    for field, key in locations:
        obj = meta.get(field)
        if isinstance(obj, dict):
            path = obj.get(key)
            if isinstance(path, str) and os.path.isabs(path):
                return path
    raw = meta.get("rootUri")
    if isinstance(raw, str):
        uri = urlsplit(raw)
        if uri.scheme == "file" and uri.netloc in ("", "localhost"):
            return unquote(uri.path)
    return None


def stores(request):
    configured = request.get("config", {}).get("stores")
    if configured is not None:
        result = {}
        for store in configured:
            store_id = store["id"]
            if store_id in result:
                raise ValueError("Duplicate Hooch store id")
            result[store_id] = (Path(store["root"]).expanduser().absolute(), store.get("client"), False)
        return result
    support = Path.home() / "Library" / "Application Support"
    return {
        client + "-default": (support / app / "User/globalStorage/hooch-code.hooch-code", client, True)
        for client, app in EDITORS.items()
    }


@contextmanager
def metadata_cache(request):
    directory = request.get("cache_dir")
    db = None
    if directory:
        try:
            Path(directory).mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(str(Path(directory) / "headers.sqlite3"), timeout=0.05)
            db.execute("CREATE TABLE IF NOT EXISTS completions "
                       "(path TEXT PRIMARY KEY, signature TEXT, turn TEXT, finished REAL)")
            db.execute("CREATE TABLE IF NOT EXISTS headers (path TEXT PRIMARY KEY, signature TEXT, data TEXT)")
        except (OSError, sqlite3.Error):
            if db:
                db.close()
            db = None
    try:
        yield db
        if db:
            try:
                db.commit()
            except sqlite3.Error:
                pass
    finally:
        if db:
            db.close()


def get_meta(path, db):
    stat = path.stat()
    signature = "%d:%d:%d:%d" % (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
    if db is not None:
        try:
            cached = db.execute("SELECT data FROM headers WHERE path=? AND signature=?", (str(path), signature)).fetchone()
            if cached:
                value = json.loads(cached[0])
                if isinstance(value, dict):
                    return value
        except (sqlite3.Error, ValueError, TypeError):
            pass
    with path.open(encoding="utf-8") as stream:
        value = json.load(stream)
    if not isinstance(value, dict) or value.get("schemaVersion") != 2 or value.get("id") != path.parent.name:
        raise ValueError("Unsupported or mismatched session header")
    if db is not None:
        try:
            db.execute("INSERT OR REPLACE INTO headers VALUES (?, ?, ?)", (str(path), signature, json.dumps(value)))
        except sqlite3.Error:
            pass
    return value


def live_records(root, now):
    """Optional producer contract. A lease is short and belongs to one window."""
    directory = root / "agents-bar" / "v1" / "windows"
    records = {}
    try:
        windows = list(directory.iterdir())
    except OSError:
        return records
    for path in windows:
        if path.suffix != ".json" or path.is_symlink():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("version") != 1 or data.get("window_id") != path.stem:
                continue
            issued, expires = timestamp(data.get("observed_at")), timestamp(data.get("expires_at"))
            if issued is None or expires is None or not (int(issued) <= now < expires <= issued + 60):
                continue
            entries = data.get("sessions")
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or entry.get("phase") not in PHASES:
                    continue
                event_at = timestamp(entry.get("event_at"))
                if event_at is None or event_at > issued:
                    continue
                row = dict(entry, event_at=event_at, window_id=path.stem, open_uri=data.get("open_uri"))
                current = records.get(entry["id"])
                priority = (entry.get("phase") is not None, event_at, issued)
                if current is None or priority > current[1]:
                    records[entry["id"]] = (row, priority)
        except READ_ERRORS:
            continue
    return {key: value[0] for key, value in records.items()}


def open_uri(client, key, live):
    if not live or client not in EDITORS or not isinstance(live.get("open_uri"), str):
        return None
    try:
        target = urlsplit(live["open_uri"])
    except ValueError:
        return None
    if target.scheme != client or target.netloc != "hooch-code.hooch-code" or target.path != "/session/" + live["window_id"] or target.fragment:
        return None
    separator = "&" if target.query else "?"
    return live["open_uri"] + separator + "session=" + quote(key["native_id"], safe="")


def stored_completion(path, native_id, last_activity, db):
    """Verify the final assistant turn, preserving its time across later edits."""
    if not last_activity or path.is_symlink():
        return None
    try:
        stat = path.stat()
        signature = f"{stat.st_ino}:{stat.st_size}:{stat.st_mtime_ns}"
        cached = db.execute("SELECT signature, turn, finished FROM completions WHERE path=?",
                            (str(path),)).fetchone() if db is not None else None
        if cached and cached[0] == signature:
            return (cached[1], cached[2]) if cached[1] else None
        data = json.loads(path.read_bytes())
        if not isinstance(data, dict) or data.get("sessionId") != native_id:
            return None
        messages = data.get("messages")
        if not isinstance(messages, list):
            return None
        last = next((m for m in reversed(messages) if isinstance(m, dict)
                     and m.get("kind") in ("assistant", "user")), {})
        turn, finished = None, None
        if last.get("kind") == "assistant" and last.get("finish") in ("stop", "length") and isinstance(last.get("id"), str):
            turn = last["id"]
            finished = cached[2] if cached and cached[1] == turn else last_activity
        if db is not None:
            db.execute("INSERT OR REPLACE INTO completions VALUES (?, ?, ?, ?)", (str(path), signature, turn, finished))
        return (turn, finished) if turn else None
    except (OSError, ValueError, sqlite3.Error):
        return None


def session(store_id, client, path, meta, live, request, db):
    native_id = meta["id"]
    is_chat = path.parents[2].name == "_chats"
    if is_chat and not isinstance(meta.get("chat"), dict):
        raise ValueError("Chat folder has no chat header")
    agent = meta.get("agent")
    agent = agent if isinstance(agent, dict) else {}
    phase = "idle" if "activeRunStartedAt" in meta and meta["activeRunStartedAt"] is None else "unknown"
    row = {
        "key": {"provider_id": "hooch", "store_id": store_id, "native_id": native_id},
        "title": meta.get("title") or native_id,
        "client": client,
        "cwd": local_directory(meta, is_chat),
        "model": agent.get("model"),
        "executor": agent.get("name"),
        "archived": meta.get("archived") is not None,
        "last_activity_at": timestamp(meta.get("lastActivityAt")) or timestamp(meta.get("createdAt")),
        "phase": phase,
        "evidence": "stored_metadata",
        "transcript_path": str(path.with_name("transcript.json")),
        "actions": ["reveal_folder"],
    }
    row["failed"] = phase == "idle" and meta.get("lastOutcome") == "failed"
    delegation = meta.get("delegatedFrom")
    row["is_worker"] = isinstance(delegation, dict)
    if row["is_worker"] and isinstance(delegation.get("by"), str):
        row["parent_native_id"] = delegation["by"]
    if not isinstance(row["title"], str):
        raise ValueError("Invalid Hooch title")
    if live and live["phase"]:
        row.update(phase=live["phase"], evidence="window_snapshot", event_at=live["event_at"], state_since=live["event_at"])
        row["last_activity_at"] = max(row.get("last_activity_at") or 0, live["event_at"])
        completed = timestamp(live.get("completed_at"))
        if completed is not None and completed <= live["event_at"] and live["phase"] == "idle":
            row["completed_at"] = completed
        if isinstance(live.get("turn_id"), str):
            row["turn_id"] = live["turn_id"]
    elif "lastOutcome" in meta:
        started = timestamp(meta.get("activeRunStartedAt"))
        activity = timestamp(meta.get("lastActivityAt"))
        now = request["now"]
        if started is not None and meta["lastOutcome"] is None and started <= now + 1:
            latest = max(started, activity or started)
            if now - 1800 <= latest <= now + 1:
                row.update(phase="working", state_since=started, last_activity_at=latest,
                           evidence="recent_run_start")
        elif (phase == "idle" and meta["lastOutcome"] == "completed" and activity
              and (activity >= request["since"] or request.get("op") == "lookup")):
            completed = stored_completion(path.with_name("transcript.json"), native_id, activity, db)
            if completed:
                row.update(turn_id=completed[0], completed_at=completed[1], evidence="finished_transcript")
    if open_uri(client, row["key"], live):
        row["actions"].insert(0, "open")
    return row


def first_workspace_folder(section):
    try:
        data = json.loads((section / "workspace.json").read_text(encoding="utf-8"))
        folders = data.get("folders") if isinstance(data, dict) and data.get("schemaVersion") == 1 else None
        if isinstance(folders, list) and folders and isinstance(folders[0], str) and os.path.isabs(folders[0]):
            return folders[0]
    except READ_ERRORS:
        pass
    return None


def workspace_groups(section):
    path = section / "layout.json"
    if path.is_symlink():
        return {}
    try:
        layout = json.loads(path.read_bytes())
        if isinstance(layout, dict) and layout.get("schemaVersion") == 2 and isinstance(layout.get("groups"), list):
            return {g["id"]: g for g in layout["groups"] if isinstance(g, dict)
                    and isinstance(g.get("id"), str) and isinstance(g.get("name"), str)}
    except READ_ERRORS:
        pass
    return {}


def read_store(store_id, store, request, db, wanted=None):
    """Lookup reads only the requested ids in each section, including after a move."""
    root, client, optional = store
    rows = {}
    partial = False
    ambiguous = set()
    try:
        sections = list((root / "v2" / "ws").iterdir())
    except FileNotFoundError:
        return {}, wanted is not None or not optional
    except OSError:
        return {}, True
    live = live_records(root, request["now"])
    for section in sections:
        if section.is_symlink() or not section.is_dir():
            continue
        directory = section / "sessions"
        if directory.is_symlink():
            continue
        try:
            children = list(directory.iterdir()) if wanted is None else [directory / sid for sid in wanted]
        except FileNotFoundError:
            continue
        except OSError:
            partial = True
            continue
        groups = workspace_groups(section)
        fallback_folder = None
        read_workspace = False
        for child in children:
            # A session is a directory. Finder drops .DS_Store beside the sessions once a
            # click shows the folder; a file there must not fail the whole store.
            if child.is_symlink() or not child.is_dir():
                continue
            path = child / "meta.json"
            try:
                if path.is_symlink():
                    continue
                meta = get_meta(path, db)
                row = session(store_id, client, path, meta, live.get(child.name), request, db)
                group_id = meta.get("groupId")
                if isinstance(group_id, str) and group_id in groups:
                    group = groups[group_id]
                    row.update(group=group["name"], group_id=section.name + "/" + group_id)
                    if type(group.get("order")) is int:
                        row["group_order"] = group["order"]
                if not row.get("cwd") and section.name not in ("_none", "_chats"):
                    if not read_workspace:
                        fallback_folder = first_workspace_folder(section)
                        read_workspace = True
                    row["cwd"] = fallback_folder
            except FileNotFoundError:
                if child.is_dir():
                    partial = True
                continue
            except READ_ERRORS:
                partial = True
                continue
            if child.name in rows:
                ambiguous.add(child.name)
                partial = True
            rows[child.name] = (row, child, live.get(child.name))
    for sid in ambiguous:
        rows.pop(sid, None)
    return rows, partial


def scan(request):
    sessions = []
    partial = False
    with metadata_cache(request) as db:
        for store_id, store in stores(request).items():
            rows, incomplete = read_store(store_id, store, request, db)
            partial |= incomplete
            visible = set()
            for row, _, _ in rows.values():
                activity = row["last_activity_at"]
                if row["phase"] in ("working", "waiting") or (activity or 0) >= request["since"]:
                    # Keep older ancestors reachable when a worker outlives its caller.
                    current = row["key"]["native_id"]
                    while current in rows and current not in visible:
                        visible.add(current)
                        ancestor = rows[current][0]
                        sessions.append(ancestor)
                        current = ancestor.get("parent_native_id")
    return {"sessions": sessions, "partial": partial}


def valid_key(key):
    if not isinstance(key, dict) or key.get("provider_id") != "hooch" or not isinstance(key.get("store_id"), str):
        return False
    sid = key.get("native_id")
    return isinstance(sid, str) and sid not in ("", ".", "..") and "/" not in sid and sid.isprintable()


def resolve(request, keys):
    by_store = {}
    for key in keys:
        if valid_key(key):
            by_store.setdefault(key["store_id"], set()).add(key["native_id"])
    configured = stores(request)
    found = {}
    for store_id, wanted in by_store.items():
        if store_id in configured:
            found[store_id] = read_store(store_id, configured[store_id], request, None, wanted)
    for key in keys:
        rows, partial = found.get(key["store_id"], ({}, True)) if valid_key(key) else ({}, True)
        item = rows.get(key["native_id"]) if valid_key(key) else None
        yield key, item, partial


def lookup(request):
    results = []
    for key, item, partial in resolve(request, request["keys"]):
        entry = {"key": key, "status": "unavailable" if partial else "missing"}
        if item:
            entry.update(status="found", session=item[0])
        results.append(entry)
    return {"results": results}


def act(request):
    key, item, _ = next(resolve(request, [request["key"]]))
    action = request["action"]
    if not item or action not in item[0]["actions"]:
        return {"ok": False, "error": "This Hooch session or action is unavailable"}
    row, directory, live = item
    if action == "open":
        target = open_uri(row["client"], key, live)
    else:
        target = str(directory)
    try:
        subprocess.run(["/usr/bin/open", target], check=True, capture_output=True, timeout=3)
        return {"ok": True}
    except (OSError, subprocess.SubprocessError):
        return {"ok": False, "error": "The editor or Finder could not open this Hooch session"}


if __name__ == "__main__":
    sys.exit(run(scan, lookup, act))
