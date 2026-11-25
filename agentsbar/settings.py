"""Agents Bar preferences, including settings inherited from an existing Claude profile."""

from dataclasses import asdict
import json
import os

from .runtime import core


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
    return config
