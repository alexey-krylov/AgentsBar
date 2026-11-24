"""Settings and helpers shared with the bundled Claude Agents Bar implementation."""

from dataclasses import asdict
import json
import os
from pathlib import Path

from compat.claude.claude_agents_bar import core, render as legacy_render, sidecars

CLAUDE_ROOT = Path(__file__).resolve().parents[1] / "compat" / "claude"


def legacy_settings():
    # An isolated Agents Bar profile must not accidentally inherit a user's hooks or UI choices.
    if os.environ.get("AGENTS_BAR_HOME") and not os.environ.get("CLAUDE_AGENTS_BAR_CONFIG"):
        return {}
    path = core._config_path()
    if path:
        try:
            data = json.loads(path.read_text())
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
    return {}


def configure(defaults, local):
    inherited = legacy_settings()
    mapping = {**inherited, **local}
    core.CONFIG = core.Config._from_mapping(mapping)
    core._LANG_CACHE = None
    # Accept both the original minute-based settings and Agents Bar's seconds.
    config = {**defaults, **mapping, **asdict(core.CONFIG)}
    for name in ("fresh_sec", "window_sec", "ack_sec"):
        if name in local:
            config[name] = local[name]
    if "idle_reminder_sec" not in local:
        config["idle_reminder_sec"] = core.CONFIG.notify_idle_interval_sec
    if "waiting_reminder_sec" not in local:
        config["waiting_reminder_sec"] = core.CONFIG.notify_blocked_interval_sec
    config.setdefault("legacy_config_path", str(core._config_path() or ""))
    return config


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
