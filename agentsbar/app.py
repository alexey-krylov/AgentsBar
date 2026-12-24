"""SwiftBar entry point and click dispatcher."""

import argparse
import json
from pathlib import Path
import os
import sqlite3
import subprocess
import sys
import time

from .settings import configure
from .i18n import t, lang
from .collect import collect
from .menu import TAGS, clean, group, render
from .protocol import IDENT, decode_key, discover
from .state import State


DEFAULTS = {
    "window_sec": 10800, "fresh_sec": 3600, "ack_sec": 3600,
    "provider_timeout": 3.5, "compact": False, "text_badges": False, "show_provider": True,
    "waiting_reminder_sec": 0, "idle_reminder_sec": 0,
    "providers": {}, "extra_providers": [],
}


def settings(directory):
    path = directory / "config.json"
    local = json.loads(path.read_text()) if path.exists() else {}
    config = configure(DEFAULTS, local)
    for key in ("window_sec", "fresh_sec", "ack_sec", "waiting_reminder_sec", "idle_reminder_sec"):
        if type(config[key]) is not int or config[key] < 0:
            raise ValueError(f"Invalid {key}")
    timeout = config["provider_timeout"]
    if not isinstance(timeout, (int, float)) or not 0 < timeout < 5:
        raise ValueError("provider_timeout must be between zero and five seconds")
    if not isinstance(config["providers"], dict) or not isinstance(config["extra_providers"], list):
        raise ValueError("Invalid provider configuration")
    hooch = config["providers"].get("hooch", {})
    if not isinstance(hooch, dict):
        raise ValueError("Invalid Hooch provider configuration")
    for option in ("speak_workers", "speak_queued_turns", "collapse_finished", "separate_worker_count"):
        if option in hooch and type(hooch[option]) is not bool:
            raise ValueError("Invalid providers.hooch." + option)
    return config


def acknowledge(state, providers, config, cache, tokens, now):
    keys = [decode_key(token) for token in tokens]
    claude_keys = [key for key in keys if key["provider_id"] == "claude"]
    if claude_keys and "claude" in providers:
        response = providers["claude"].request(
            dict(op="act", action="acknowledge", keys=claude_keys, now=now, since=now - config["window_sec"]),
            cache, time.monotonic() + 10)
        if not response.get("ok"):
            raise ValueError(response.get("error") or t("row.unavailable"))
    for token in tokens:
        state.acknowledge(token, now)


def dispatch(state, providers, config, cache, action, token, now):
    from .services import dispatch_extra
    if dispatch_extra(state, providers, config, cache, action, token, now):
        return
    if action in {"compact", "quiet", "show_provider"}:
        default = int(config[action]) if action in {"compact", "show_provider"} else 0
        state.set(action, int(not int(state.get(action, default))))
        return
    if action == "ack-all":
        marks = state.marks()
        tokens = []
        for (visible_token,) in state.db.execute("SELECT token FROM visible").fetchall():
            row = state.snapshot(visible_token)
            if row and group(row, marks.get(visible_token, {}), now, config) == 1:
                tokens.append(visible_token)
        acknowledge(state, providers, config, cache, tokens, now)
        return
    if action == "hide-all":
        state.set("dismiss", now)
        return
    key = decode_key(token)
    if action == "copy":
        subprocess.run(["/usr/bin/pbcopy"], input=key["native_id"].encode(), check=True)
    elif action in {"pin", "unpin"}:
        state.pin(token, action == "pin", now)
    elif action == "ack":
        acknowledge(state, providers, config, cache, [token], now)
    elif action == "hide":
        state.mark(token, "hidden", now)
    elif action.startswith("tag-") and action[4:] in (*TAGS, "none"):
        state.mark(token, "tag", "" if action == "tag-none" else action[4:])
    elif action in {"folder-cwd", "folder-project"}:
        row = state.snapshot(token) or {}
        path = row.get("cwd" if action == "folder-cwd" else "project_dir")
        if not path or not os.path.isabs(path) or not Path(path).is_dir():
            raise ValueError(t("row.unavailable"))
        subprocess.run(["/usr/bin/open", path], check=True)
    elif action.startswith("provider-"):
        provider = providers.get(key["provider_id"])
        action_id = action[len("provider-"):]
        cached = state.snapshot(token)
        if not provider or not IDENT.fullmatch(action_id) or not cached or action_id not in cached["actions"]:
            raise ValueError("Action is no longer available")
        timeout = 300 if action_id == "delete" else 30
        response = provider.request(dict(op="act", action=action_id, key=key, now=now, since=now-config["window_sec"]),
                                    cache, time.monotonic() + timeout)
        if response.get("ok") is not True:
            raise ValueError(response.get("error", "Action is no longer available"))
        if action_id == "delete" and response.get("deleted") is True:
            state.forget_deleted(token)
        if action_id in {"open", "raise_terminal", "resume_terminal"}:
            state.acknowledge(token, now)
    else:
        raise ValueError("Unknown action")


def main(args=None):
    parser = argparse.ArgumentParser(description="Show agent sessions in SwiftBar.")
    sub = parser.add_subparsers(dest="command")
    act = sub.add_parser("act", help="Handle a menu click")
    act.add_argument("action")
    act.add_argument("token", nargs="?", default="")
    migrate = sub.add_parser("import-claude", help="Import existing Claude Agents Bar marks")
    migrate.add_argument("--root", type=Path, default=Path.home() / ".claude")
    migrate.add_argument("--store", default="default")
    args = parser.parse_args(args)
    now = int(time.time())
    directory = Path(os.environ.get("AGENTS_BAR_HOME", "~/Library/Application Support/AgentsBar")).expanduser()
    try:
        config = settings(directory)
        from .services import effective_options, reconcile
        state = State(directory)
        prefs = dict(state.db.execute("SELECT name,value FROM preferences WHERE name NOT LIKE 'reminder.%'"))
        options = effective_options(config, prefs)
        providers, errors = discover(config)
        if "claude" in providers:
            claude = providers["claude"].config.copy()
            for name in ("context_window_tokens", "context_warning_threshold", "notify_summary_marker",
                         "use_session_titles_for_menubar", "title_max", "model_badge", "terminal_app"):
                claude.setdefault(name, config[name])
            claude.setdefault("watchdog_seconds", config["watchdog_sec"])
            claude.setdefault("editor_scheme", config["editor_url_scheme"].removesuffix("://"))
            claude["language"] = lang()
            claude["grouping"] = options["grouping"]
            if "multi_workspace" not in claude or "multi_workspace" in prefs:
                claude["multi_workspace"] = options["multi_workspace"]
            if "multi_workspace" in prefs and "stores" in claude:
                claude["stores"] = [dict(store, multi_workspace=options["multi_workspace"]) for store in claude["stores"]]
            providers["claude"].config = claude
        cache = directory / "cache"
        with state.db:
            if args.command == "act":
                try:
                    dispatch(state, providers, config, cache, args.action, args.token, now)
                except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as exc:
                    state.set("action_error", f"{now} {exc}")
                    print(str(exc), file=sys.stderr)
                    return 1
                return 0
            if args.command == "import-claude":
                state.import_claude(args.root.expanduser(), args.store)
                return 0
            if "claude" in providers:
                default_store = {"id": "default", "root": os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude"}
                for store in providers["claude"].config.get("stores", [default_store]):
                    state.restore_pin_dates(Path(store["root"]).expanduser(), store["id"])
            rows, recent, marks, source_info = collect(state, providers, config, now, cache, errors)
            prefs = dict(state.db.execute("SELECT name,value FROM preferences WHERE name NOT LIKE 'reminder.%'"))
            when, _, message = prefs.get("action_error", "0 ").partition(" ")
            if int(when) > now - 45:
                errors.append(t("agents.last_action") + ": " + message)
            lines, items = render(rows, recent, marks, providers, config, now, prefs, errors, source_info)
            state.db.execute("DELETE FROM visible")
            state.db.executemany("INSERT INTO visible VALUES (?)", [(item[1],) for item in items])
            try:
                reconcile(state, items, config, now, prefs)
            except OSError as exc:
                lines.append("--⚠ " + clean(exc))
            print("\n".join(lines))
        return 0
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, AttributeError) as exc:
        if args.command:
            print(str(exc), file=sys.stderr)
            return 1
        print("Agents Bar ⚠\n---\n⚠ " + t("error.plugin", exc=clean(exc)))
        return 0
