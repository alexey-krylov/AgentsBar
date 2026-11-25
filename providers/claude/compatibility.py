"""Read existing Claude preferences and resolve options for one provider store."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import sys
import tempfile

PROVIDER_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(PROVIDER_DIR.parents[1]))
from agentsbar.runtime import core, sidecars


NATIVE_EVENTS = {"Stop": "notify-stop.sh", "PermissionRequest": "notify-wait.sh"}


def as_object(path):
    try:
        data = json.loads(path.read_bytes())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


# Preference keys accepted from the shared profile and exported to notification scripts.
FLAT_OPTIONS = frozenset((
    'window_minutes fresh_minutes ack_minutes watchdog_seconds title_max menubar_icon '
    'menubar_icon_fallback editor_url_scheme language compact context_window_tokens '
    'context_warning_threshold notify_on_stop notify_threshold_sec notify_phrases notify_on_wait '
    'notify_wait_auto_grace_sec notify_wait_phrases notify_sound_stop notify_sound_wait notify_voice '
    'notify_say_gap_sec notify_say_stale_sec notify_summary_marker use_session_titles_for_menubar '
    'remind_recap_after_min notify_idle_interval_min notify_idle_phrases notify_sound_idle '
    'notify_blocked_interval_min usage_monitor usage_fetch_interval_min notify_on_usage '
    'notify_usage_title notify_usage_phrase_threshold notify_usage_phrase_threshold_reset '
    'notify_usage_phrase_critical notify_sound_usage quiet_hours quiet_hours_silences notify_audio '
    'keep_awake multi_workspace_mode editor_focus_settle_sec ide_groups_mode hide_archived_sessions '
    'ide_state_db_paths terminal_app '
).split())


def flat_options(settings):
    return {key: value for key, value in settings.items() if key in FLAT_OPTIONS}


def inherited_options():
    path = core._config_path()
    return flat_options(as_object(path)) if path else {}


def locale(store):
    raw = store.get("language", "")
    if not raw or raw == "auto":
        return core._lang()
    lang = core._normalize_lang(raw)
    return lang if lang in core.STRINGS else lang.split("-", 1)[0]


def helper_environment(store, cache):
    """Keep the resolved file alive for speech workers after the parent exits."""
    root = Path(store["root"]).expanduser().resolve()
    options = flat_options(store)
    if store.get("editor_scheme"):
        options["editor_url_scheme"] = store["editor_scheme"].removesuffix("://") + "://"
    if "multi_workspace" in store:
        options["multi_workspace_mode"] = store["multi_workspace"]
    content = json.dumps(options, ensure_ascii=False, sort_keys=True)
    digest = hashlib.sha256(str(root).encode()).hexdigest()[:20]
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / ("preferences-" + digest + ".json")
    if not target.is_file() or target.read_text() != content:
        with tempfile.NamedTemporaryFile("w", dir=cache, delete=False) as output:
            output.write(content)
            temporary = Path(output.name)
        try:
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    return dict(os.environ, AGENTS_BAR_CLAUDE_ROOT=str(root), CLAUDE_AGENTS_BAR_CONFIG=str(target))


def notify_args(root, event):
    return ["/usr/bin/python3", str(Path(__file__).with_name("notify.py")),
            "--root", str(root), "--event", event]


def notifier(command, root, event, include_legacy=True):
    if not isinstance(command, str):
        return False
    try:
        args = shlex.split(command)
    except ValueError:
        return False
    root = root.resolve()
    if args == notify_args(root, event):
        return True
    if include_legacy and root == (Path.home() / ".claude").resolve() and len(args) == 1:
        path = args[0].replace("${HOME}", str(Path.home())).replace("$HOME", str(Path.home()))
        return Path(path).resolve() == (root / "hooks" / NATIVE_EVENTS[event]).resolve() and Path(path).is_file()
    return False


def notification_events(root, legacy_only=False):
    settings = as_object(root / "settings.json")
    if settings.get("disableAllHooks"):
        return set()
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        return set()
    events = set()
    for event in NATIVE_EVENTS:
        groups = hooks.get(event, [])
        for group in groups if isinstance(groups, list) else []:
            if not isinstance(group, dict) or group.get("matcher", "") not in ("", "*"):
                continue
            handlers = group.get("hooks")
            if isinstance(handlers, list) and any(
                isinstance(h, dict) and h.get("type") == "command" and notifier(h.get("command"), root, event)
                and not (legacy_only and notifier(h.get("command"), root, event, include_legacy=False))
                for h in handlers
            ):
                events.add(event)
    return events
