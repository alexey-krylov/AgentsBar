"""Collect provider responses in parallel, then update the local cache in one transaction."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import time

from .runtime import sidecars
from .protocol import decode_key, key_token, snapshot


def enrich_folders(rows):
    cache = {}
    for row in rows.values():
        path = row.get("cwd")
        if row.get("unavailable") or not isinstance(path, str) or not os.path.isabs(path):
            continue
        if path not in cache:
            folder = sidecars.project_path(path)
            cache[path] = dict(project_dir=folder, project=Path(folder).name,
                               is_worktree=sidecars.is_worktree_checkout(path),
                               git_branch=sidecars.current_git_branch(path))
        for name, value in cache[path].items():
            if not row.get(name):
                row[name] = value


def valid_quota(entry, now):
    if not isinstance(entry, dict) or entry.get("label") not in ("primary", "secondary"):
        return False
    if not all(type(entry.get(name)) is int for name in ("used_percent", "resets_at", "observed_at", "window_minutes")):
        return False
    return (0 <= entry["used_percent"] <= 100 and 0 < entry["observed_at"] <= now < entry["resets_at"]
            and (entry["window_minutes"] > 0 or (entry["window_minutes"] == 0 and entry.get("calendar_month") is True)) and all(isinstance(entry.get(k), str) for k in ("store_id", "limit_id")))


def read_provider(provider, now, since, pins, cache, deadline):
    rows = {}
    problems = []
    missing = set()
    info = []
    request = dict(now=now, since=since)
    try:
        result = provider.request(dict(request, op="scan"), cache, deadline)
        if not isinstance(result.get("sessions"), list):
            raise ValueError("Missing sessions array")
        if isinstance(result.get("info"), list):
            info = [s for s in result["info"] if isinstance(s, str)][:16]
        quota = result.get("quota", [])
        if isinstance(quota, list):
            info.extend(entry for entry in quota[:16] if valid_quota(entry, now))
        partial = result.get("partial", False)
        if partial:
            problems.append(str(result.get("error") or "Incomplete scan"))
        for raw in result["sessions"]:
            try:
                row = snapshot(raw, provider.id)
                rows[key_token(row["key"])] = row
            except (TypeError, KeyError, ValueError):
                if "Invalid session record" not in problems:
                    problems.append("Invalid session record")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return rows, set(), missing, [str(exc)], info
    recent = set(rows)
    absent = pins - recent
    if absent:
        try:
            response = provider.request(dict(request, op="lookup", keys=[decode_key(k) for k in sorted(absent)]), cache, deadline)
            for item in response["results"]:
                token = key_token(item["key"])
                if token not in absent:
                    continue
                if item["status"] == "found":
                    row = snapshot(item["session"], provider.id)
                    if key_token(row["key"]) != token:
                        raise ValueError("Mismatched lookup result")
                    rows[token] = row
                elif item["status"] == "missing":
                    missing.add(token)
        except (OSError, KeyError, ValueError, TypeError) as exc:
            problems.append("Bookmark lookup: " + str(exc))
    return rows, recent, missing, problems, info


def unavailable(row, observed, reason):
    return dict(row, phase="unknown", actions=[], unavailable=reason, observed=observed)


def collect(state, providers, config, now, cache, errors):
    since = now - config["window_sec"]
    marks = state.marks()
    pins = {}
    for token, mark in marks.items():
        if mark["bookmarked"]:
            pins.setdefault(decode_key(token)["provider_id"], set()).add(token)
    rows = {}
    recent = set()
    deadline = time.monotonic() + config["provider_timeout"]
    with ThreadPoolExecutor(max_workers=max(1, len(providers))) as pool:
        work = {pid: pool.submit(read_provider, p, now, since, pins.get(pid, set()), cache, deadline)
                for pid, p in providers.items()}
        results = {pid: future.result() for pid, future in work.items()}
    source_info = {}
    for pid, (fresh, visible, missing, issues, info) in results.items():
        if info:
            source_info[providers[pid].name] = info
        enrich_folders(fresh)
        for row in fresh.values():
            state.remember(row, now)
        recent.update(visible)
        rows.update(fresh)
        if issues:
            errors.extend(f"{providers[pid].name}: {issue}" for issue in issues)
            for cached, observed in state.cached(pid, since):
                token = key_token(cached["key"])
                if token not in rows and token not in missing:
                    rows[token] = unavailable(cached, observed, "Source unavailable")
                    if (cached.get("last_activity_at") or 0) >= since:
                        recent.add(token)
        else:
            state.prune(pid, fresh, now)
        for token in missing:
            old = state.snapshot(token)
            if old:
                rows[token] = unavailable(old, None, "Session no longer present")
    for pid, tokens in pins.items():
        for token in tokens - rows.keys():
            old = state.snapshot(token)
            if old is None:
                key = decode_key(token)
                old = dict(key=key, title=key["native_id"], last_activity_at=None)
            reason = "Source disabled" if pid not in providers else "Session unavailable"
            rows[token] = unavailable(old, None, reason)
    # An owning UI may explicitly identify a native backend conversation.
    # Suppress only exact, available matches; bookmarks retain their original identity.
    for token in list(recent):
        row = rows[token]
        if not row.get("unavailable"):
            recent.difference_update(key_token(key) for key in row.get("backend_keys", []))
    return rows, recent, marks, source_info
