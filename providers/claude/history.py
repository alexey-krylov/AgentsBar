"""Incremental, restartable index of Claude transcript metadata."""
import hashlib
import json
import os
import sqlite3
import time

from compatibility import sidecars


def text(value):
    return value.strip() if isinstance(value, str) else ""


def preview(value):
    return " ".join(text(value).split())[:240]


def display_title(meta, fallback):
    return next((meta[k] for k in ("marker", "custom", "ai", "prompt", "raw") if meta.get(k)), fallback)


def consume(meta, event, marker):
    for field in ("cwd", "entrypoint"):
        if not meta.get(field) and text(event.get(field)):
            meta[field] = text(event[field])
    if text(event.get("gitBranch")):
        meta["branch"] = text(event["gitBranch"])
    kind = event.get("type")
    if kind == "custom-title":
        meta["custom"] = preview(event.get("customTitle"))
    elif kind == "ai-title" and not meta.get("ai"):
        meta["ai"] = preview(event.get("aiTitle"))
    message = event.get("message")
    if not isinstance(message, dict) or kind not in ("user", "assistant"):
        return
    content = message.get("content")
    blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
    if kind == "assistant":
        usage = message.get("usage")
        if isinstance(usage, dict) and type(usage.get("input_tokens")) is int:
            counts = [usage.get(k, 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")]
            if all(type(n) is int and n >= 0 for n in counts):
                meta["context_used"] = sum(counts)
                meta["usage_at"] = event.get("timestamp")
        if text(message.get("model")):
            meta["model"] = preview(message["model"])
        if marker:
            lines = [line.strip().strip("*_").strip() for b in blocks if b.get("type") == "text"
                     for line in text(b.get("text")).splitlines() if line.strip()]
            if lines and lines[-1].startswith(marker):
                title, divider, _ = lines[-1][len(marker):].partition(" - ")
                if divider and title.strip():
                    meta["marker"] = preview(title)
    elif not event.get("isMeta"):
        first = blocks[0] if blocks else {}
        value = content if isinstance(content, str) else first.get("text") if first.get("type") == "text" else ""
        prompt = preview(value)
        if prompt:
            meta.setdefault("raw", prompt)
            if not prompt.startswith(("<system-reminder", "<ide_", "<command-", "[Request interrupted", "<local-command")):
                meta["prompt"] = prompt
    pending = set(meta.get("pending", []))
    for block in blocks:
        if kind == "user" and block.get("type") == "tool_result":
            pending.discard(text(block.get("tool_use_id")))
        if kind == "assistant" and block.get("type") == "tool_use" and text(block.get("id")):
            pending.add(text(block["id"]))
            meta["last_tool_use"] = sidecars._summarise_tool_use(block.get("name"), block.get("input"))
    meta["pending"] = sorted(pending)


def index_database(directory):
    directory.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(directory / "metadata.sqlite3"), timeout=0.25)
    con.execute("CREATE TABLE IF NOT EXISTS history "
                "(path TEXT PRIMARY KEY, identity TEXT, position INTEGER, signature TEXT, metadata TEXT)")
    return con


def signature(stream, position):
    """Detect a truncated and rewritten file that has grown past the old cursor."""
    stream.seek(0)
    start = stream.read(min(128, position))
    stream.seek(max(0, position - 128))
    end = stream.read(min(128, position))
    return hashlib.sha256(start + end).hexdigest()


def read_history(path, db, marker, deadline):
    with path.open("rb") as stream:
        stat = os.fstat(stream.fileno())
        identity = json.dumps([2, stat.st_dev, stat.st_ino, marker])
        saved = db.execute("SELECT identity,position,signature,metadata FROM history WHERE path=?",
                           (str(path),)).fetchone()
        position, meta = 0, {}
        if saved and saved[0] == identity and saved[1] <= stat.st_size and signature(stream, saved[1]) == saved[2]:
            position, meta = saved[1], json.loads(saved[3])
        stream.seek(position)
        start = position
        incomplete_record = False
        while position < stat.st_size and time.monotonic() < deadline:
            line = stream.readline(stat.st_size - position)
            if not line.endswith(b"\n"):
                incomplete_record = True
                break  # The writer is still appending a record.
            position += len(line)
            try:
                event = json.loads(line)
            except (ValueError, UnicodeError, RecursionError):
                continue
            if isinstance(event, dict):
                consume(meta, event, marker)
        if position != start or not saved or saved[0] != identity or saved[1] != start:
            with db:
                db.execute("INSERT OR REPLACE INTO history VALUES (?,?,?,?,?)",
                           (str(path), identity, position, signature(stream, position), json.dumps(meta)))
        # A final unterminated line is intentionally deferred until the writer finishes.
        complete = position == stat.st_size or incomplete_record
        return meta, complete


def pending_child(path):
    """Consult only the child's tail when its hook heartbeat expired."""
    try:
        with path.open("rb") as file:
            file.seek(max(0, os.fstat(file.fileno()).st_size - 131072))
            meta = {}
            for raw in file:
                try:
                    value = json.loads(raw)
                except (ValueError, UnicodeError):
                    continue
                if isinstance(value, dict):
                    consume(meta, value, "")
            return bool(meta.get("pending"))
    except OSError:
        return False
