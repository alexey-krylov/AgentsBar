#!/usr/bin/python3
"""Claude Code session provider for Agents Bar."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from contextlib import closing

from statusline import read_context

import clicks
from compatibility import PROVIDER_DIR, core, helper_environment, inherited_options, locale, notification_events, sidecars
from editor import EDITORS, sidebar
from history import display_title, index_database, pending_child, read_history

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from agentsbar.provider import run
from agentsbar.protocol import timestamp as parse_timestamp


IDENTIFIER = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_-]{0,63}\Z")


def stores(config):
    default_root = os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude"
    entries = config.get("stores", [{"id": "default", "root": default_root}])
    defaults = inherited_options()
    options = dict(defaults, **config)
    if "editor_scheme" not in options and options.get("editor_url_scheme"):
        options["editor_scheme"] = options["editor_url_scheme"]
    return {store["id"]: dict(options, **store) for store in entries}


def tsv(root, filename):
    try:
        with (root / filename).open(errors="replace") as file:
            for line in file:
                yield line.rstrip("\n").split("\t")
    except FileNotFoundError:
        return


def snapshots(root, since=0):
    parents, children = {}, {}
    for row in tsv(root, "agent-state.tsv"):
        if len(row) < 5 or not IDENTIFIER.fullmatch(row[0]) or row[1] not in ("waiting", "working", "idle"):
            continue
        try:
            timestamp = int(row[2])
        except ValueError:
            continue
        state_since = int(row[5]) if len(row) >= 6 and row[5].isdigit() else timestamp
        parents[row[0]] = (row[1], timestamp, row[3], row[4], state_since)
    for row in tsv(root, "agent-state.subagents.tsv"):
        if len(row) < 6 or row[3] not in ("working", "stopped") or not IDENTIFIER.fullmatch(row[1]):
            continue
        try:
            if row[3] == "stopped" and int(row[5]) < since:
                continue
            children.setdefault(row[0], {})[row[1]] = (int(row[5]), int(row[4]), row[2], row[3])
        except ValueError:
            continue
    return parents, children


def paths(root, wanted):
    """Return requested top-level transcripts. A failed listing means incomplete discovery."""
    result, partial = {}, False
    if not wanted:
        return result, False
    try:
        projects = {entry.resolve() for entry in (root / "projects").iterdir() if entry.is_dir()}
    except FileNotFoundError:
        return {}, True
    for project in sorted(projects):
        try:
            with os.scandir(project) as entries:
                for entry in entries:
                    if entry.name.endswith(".jsonl") and entry.name[:-6] in wanted and entry.is_file():
                        result.setdefault(entry.name[:-6], Path(entry.path))
        except OSError:
            partial = True
    return result, partial


def registry(root):
    """A registered live PID enables raising the terminal that owns this session."""
    live = {}
    for path in (root / "sessions").glob("[0-9]*.json"):
        try:
            record = json.loads(path.read_bytes())
            pid = int(path.stem)
            if not isinstance(record, dict) or record.get("pid") != pid or pid <= 0:
                continue
            sid = record.get("sessionId")
            if not isinstance(sid, str) or not IDENTIFIER.fullmatch(sid):
                continue
            os.kill(pid, 0)
            live[sid] = record
        except (OSError, ValueError, TypeError):
            continue
    return live


def session(store, path, db, now, since, parents, children, groups, archived, live, deadline, owners, group_order):
    sid = path.stem
    marker = store.get("notify_summary_marker", "-- ") if store.get("use_session_titles_for_menubar") else ""
    meta, complete = read_history(path, db, marker, deadline)
    if not complete:
        return None, False
    entry = meta.get("entrypoint", "")
    if entry not in ("cli", "claude-vscode", ""):
        return None, True
    written = int(path.stat().st_mtime)
    original_phase, timestamp, event, cwd, state_since = parents.get(sid, ("unknown", written, "", "", written))
    phase = original_phase
    watchdog = int(store.get("watchdog_seconds", 90))
    active = []
    details = []
    for aid, (child_ts, child_since, role, status) in children.get(sid, {}).items():
        title = f"{role} · {aid[:8]}" if role else aid[:8]
        if status == "stopped":
            if child_ts >= since:
                details.append(dict(title=title, phase="idle"))
            continue
        age = now - child_ts
        if age <= watchdog or (age <= 1800 and pending_child(path.with_suffix("") / "subagents" / f"agent-{aid}.jsonl")):
            active.append((child_ts, child_since))
            details.append(dict(title=title, phase="working"))
    last = timestamp
    if phase in ("working", "waiting") or active:
        last = max([timestamp, written] + [updated for updated, _ in active])
    if active and phase != "waiting":
        phase = "working"
        if original_phase != "working":
            state_since = min(start for _, start in active)
    elif phase == "waiting" and sid not in live and last < since:
        phase = "unknown"
    elif phase == "working" and now - last > watchdog and not (now - last <= 1800 and meta.get("pending")):
        phase = "unknown"
    client = "terminal" if entry == "cli" else "vscode"
    scheme = store.get("editor_scheme", "vscode").removesuffix("://")
    app_name = core.EDITOR_SCHEME_APP.get(scheme + "://")
    display_names = {"vscode": "VS Code", "vscode-insiders": "VS Code Insiders"}
    display_client = display_names.get(scheme, Path(app_name).stem if app_name else "VS Code")
    actions = []
    if client == "terminal":
        if sid in live:
            actions.append("raise_terminal")
        elif phase == "idle":
            actions.append("resume_terminal")
    elif scheme in EDITORS:
        actions.append("open")
    actions.append("reveal_file")
    cwd = cwd or meta.get("cwd", "")
    if cwd and Path(cwd).is_absolute() and Path(cwd).is_dir():
        actions.append("reveal_folder")
    project_dir = sidecars.project_path(cwd)
    branch = sidecars.current_git_branch(cwd) or meta.get("branch", "")
    if branch and project_dir and Path(project_dir).is_absolute() and Path(project_dir).is_dir():
        actions.append("reveal_project")
    if store.get("notify_summary_marker", "-- "):
        actions.append("remind")
    # A configured project alias may lead outside this store. Only expose deletion
    # for a real transcript whose project physically belongs to the selected root.
    if path.parent.parent.resolve() == (Path(store["root"]).expanduser() / "projects").resolve() and not path.is_symlink():
        actions.append("delete")
    event_owner = "PermissionRequest" if phase == "waiting" else "Stop"
    result = {
        "key": {"provider_id": "claude", "store_id": store["id"], "native_id": sid},
        "title": display_title(meta, sid),
        "last_activity_at": last, "phase": phase, "client": client, "actions": actions,
        "display_client": "CLI" if client == "terminal" else display_client,
        "cwd": cwd, "model": meta.get("model"), "group": groups.get(sid),
        "archived": sid in archived, "subagents": len(active), "worker_details": details, "group_order": group_order.get(groups.get(sid)),
        "project_dir": project_dir, "project": core._project_name(project_dir, path.parent.name),
        "git_branch": branch,
        "is_worktree": sidecars.is_worktree_checkout(cwd), "folder_action_target": "cwd",
        "last_tool_use": meta.get("last_tool_use", ""), "context_used": meta.get("context_used"),
        "context_window_tokens": store.get("context_window_tokens", core.CONFIG.context_window_tokens),
        "context_warning_threshold": store.get("context_warning_threshold", core.CONFIG.context_warning_threshold),
        "state_since": state_since, "state_duration_sec": max(0, now - state_since) if phase in ("working", "waiting") else 0,
        "model_badge": store.get("model_badge", core.CONFIG.model_badge), "event_kind": event,
        "transcript_path": str(path), "notification_owner": "legacy" if event_owner in owners else "agentsbar",
        "action_labels": {"remind": core._t_for("menu.remind_session", locale(store)),
                          "delete": core._t_for("menu.delete_session", locale(store))},
        "evidence": ("subagent_hook" if active and phase == "working" else
                     "last_observed" if phase == "unknown" else event or "hook"),
    }
    try:
        usage_since = parse_timestamp(meta.get("usage_at"))
    except (OverflowError, OSError, ValueError):
        usage_since = 0
    result.update(read_context(Path(store["root"]).expanduser(), sid, meta.get("model"), usage_since))
    if phase == "idle" and event == "Stop":
        result["completed_at"] = timestamp
    return result, True


def collect(request, keys=None):
    now = int(request.get("now", time.time()))
    cutoff = request.get("since", 0)
    sessions, locations, missing = {}, {}, set()
    partial = False
    deadline = time.monotonic() + 1.75
    with closing(index_database(Path(request["cache_dir"]))) as db:
        for store_id, store in stores(request["config"]).items():
            root = Path(store["root"]).expanduser()
            requested = {k["native_id"] for k in keys or [] if k.get("store_id") == store_id
                         and k.get("provider_id") == "claude" and isinstance(k.get("native_id"), str)
                         and IDENTIFIER.fullmatch(k["native_id"])}
            if keys is not None and not requested:
                continue
            try:
                if not root.is_dir():
                    partial |= "stores" in request["config"]
                    continue
                parents, children = snapshots(root, cutoff)
                targets = requested if keys is not None else parents.keys()
                files, incomplete = paths(root, targets)
                if not incomplete and root.is_dir():
                    missing.update((store_id, sid) for sid in requested - files.keys())
                partial |= incomplete
                groups, archived = sidebar(store)
                live = registry(root)
                acknowledged = clicks.read(root)
                owners = notification_events(root)
                group_order = {name: index for index, name in enumerate(dict.fromkeys(groups.values()))}
                for sid, path in files.items():
                    # Look at old active hooks, including a parent stopped before its child.
                    if keys is None and parents[sid][1] < cutoff and parents[sid][0] == "idle" and sid not in children:
                        continue
                    try:
                        if keys is None and parents[sid][1] < cutoff and sid not in live and sid not in children:
                            if path.stat().st_mtime < cutoff:
                                continue
                        row, complete = session(store, path, db, now, request.get("since", now - 10800),
                                                parents, children, groups, archived, live, deadline, owners, group_order)
                        partial |= not complete
                        if row and (keys is not None or row["last_activity_at"] >= cutoff or row["phase"] in ("working", "waiting")):
                            if row.get("completed_at") is not None and acknowledged.get(sid, 0) > row["completed_at"]:
                                row["acknowledged_at"] = acknowledged[sid]
                            sessions[(store_id, sid)] = row
                            locations[(store_id, sid)] = (store, root, path, live.get(sid))
                        elif keys is not None and complete:
                            missing.add((store_id, sid))
                    except (OSError, ValueError):
                        partial = True
            except OSError:
                partial = True
    return sessions, partial, missing, locations


def scan(request):
    sessions, partial, _, _ = collect(request)
    info = []
    for store_id, store in stores(request["config"]).items():
        try:
            record = next(tsv(Path(store["root"]).expanduser(), "agent-state.usage"), [])
            recorded, five, five_reset, week, week_reset = map(int, record[:5])
        except (ValueError, OSError):
            continue
        now = int(request.get("now", time.time()))
        for period, value, reset in (("5-hour", five, five_reset), ("weekly", week, week_reset)):
            if recorded <= now < reset and 0 <= value <= 100:
                info.append(f"{store_id} · {period} usage {value}% (last sampled {(now - recorded) // 60}m ago)")
    return {"sessions": list(sessions.values()), "partial": partial, "info": info}


def lookup(request):
    sessions, _, missing, _ = collect(request, request["keys"])
    results = []
    for key in request["keys"]:
        pair = key.get("store_id"), key.get("native_id")
        row = sessions.get(pair) if key.get("provider_id") == "claude" else None
        if row:
            results.append({"key": key, "status": "found", "session": row})
        else:
            results.append({"key": key, "status": "missing" if pair in missing else "unavailable"})
    return {"results": results}


def acknowledge(request):
    keys = request.get("keys")
    if keys is None:
        keys = [request["key"]]
    rows, _, _, locations = collect(request, keys)
    by_root = {}
    now = int(request.get("now", time.time()))
    for pair, row in rows.items():
        finished = row.get("completed_at")
        if finished is not None and finished <= now:
            root = locations[pair][1]
            by_root.setdefault(root, {})[pair[1]] = now
    for root, times in by_root.items():
        clicks.record(root, times)
    return {"ok": True, "acknowledged": sum(len(times) for times in by_root.values())}


def act(request):
    if request["action"] == "acknowledge":
        return acknowledge(request)
    key, action = request["key"], request["action"]
    rows, _, _, locations = collect(request, [key])
    pair = key.get("store_id"), key.get("native_id")
    row = rows.get(pair)
    if not row or action not in row["actions"]:
        return {"ok": False, "error": "This action is no longer available for this session."}
    store, root, path, process = locations[pair]
    cwd = row["cwd"]
    env = None
    if action == "open":
        scheme = store.get("editor_scheme", "vscode").removesuffix("://") + "://"
        url = scheme + "anthropic.claude-code/open?session=" + path.stem
        app = core.EDITOR_SCHEME_APP.get(scheme, "/Applications/Visual Studio Code - Insiders.app")
        if store.get("multi_workspace", store.get("multi_workspace_mode", False)) and cwd:
            env = dict(os.environ, AGENTS_BAR_CLAUDE_ROOT=str(root), CAB_CLICK_RECORDED="1")
            command = ["/bin/bash", str(PROVIDER_DIR.parents[1] / "bin/raise-and-open.sh"), url, cwd, app, path.stem,
                       str(store.get("editor_focus_settle_sec", 0.1))]
        else:
            command = ["/usr/bin/open", url]
    elif action == "reveal_file":
        command = ["/usr/bin/open", "-R", str(path)]
    elif action in ("reveal_folder", "reveal_project"):
        command = ["/usr/bin/open", cwd if action == "reveal_folder" else row["project_dir"]]
    elif action in ("remind", "delete"):
        env = helper_environment(store, Path(request["cache_dir"]))
        env.update(AGENTS_BAR_TRANSCRIPT=str(path), AGENTS_BAR_SESSION_TITLE=row["title"])
        script = PROVIDER_DIR / "actions" / ("remind-session.sh" if action == "remind" else "delete-session.sh")
        command = ["/bin/bash", str(script), path.stem]
        if action == "remind":
            command.append(core._t_for("remind.no_marker", locale(store)))
        result = subprocess.run(command, env=env, capture_output=True, text=True)
        if result.returncode:
            return {"ok": False, "error": "The Claude session action could not be completed."}
        return {"ok": True, "deleted": result.stdout.strip() == "deleted"} if action == "delete" else {"ok": True}
    else:
        terminal = store.get("terminal_app")
        if terminal not in ("Terminal", "iTerm"):
            terminal = "iTerm" if Path("/Applications/iTerm.app").is_dir() else "Terminal"
        process = process or {}
        command = ["/bin/bash", str(Path(__file__).with_name("terminal.sh")), action, terminal,
                   str(process.get("pid", "")), str(process.get("tmux", "")), cwd, path.stem, str(root)]
    try:
        subprocess.run(command, env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return {"ok": False, "error": "The requested application or terminal could not open this session."}
    if action in ("open", "raise_terminal", "resume_terminal"):
        clicks.record(root, {path.stem: int(request.get("now", time.time()))})
    return {"ok": True}


if __name__ == "__main__":
    sys.exit(run(scan, lookup, act))
