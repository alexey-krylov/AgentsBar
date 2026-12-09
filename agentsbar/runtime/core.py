"""Menu settings, localization and shared formatting."""

from __future__ import annotations

import datetime as _dt
import enum
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, fields, replace
from pathlib import Path

HOME = Path.home()
CLAUDE_ROOT = Path(os.environ.get("AGENTS_BAR_CLAUDE_ROOT") or HOME / ".claude").expanduser()
PROJECTS_DIR = CLAUDE_ROOT / "projects"
IDLE_REMINDERS_PATH = CLAUDE_ROOT / "agent-state.idle-reminders"
_IDLE_REMINDERS_LOCK_DIR = IDLE_REMINDERS_PATH.with_suffix(
    IDLE_REMINDERS_PATH.suffix + ".lock.d"
)
BLOCKED_REMINDERS_PATH = CLAUDE_ROOT / "agent-state.blocked-reminders"
_BLOCKED_REMINDERS_LOCK_DIR = BLOCKED_REMINDERS_PATH.with_suffix(
    BLOCKED_REMINDERS_PATH.suffix + ".lock.d"
)
USAGE_PATH = CLAUDE_ROOT / "agent-state.usage"
USAGE_ALERTS_PATH = CLAUDE_ROOT / "agent-state.usage-alerts"
_USAGE_ALERTS_LOCK_DIR = USAGE_ALERTS_PATH.with_suffix(
    USAGE_ALERTS_PATH.suffix + ".lock.d"
)
USAGE_FETCH_PATH = CLAUDE_ROOT / "agent-state.usage.fetch"
CLAUDE_JSON_PATH = HOME / ".claude.json"
KEEP_AWAKE_PID_PATH = CLAUDE_ROOT / "agent-state.caffeinate"
JSONL_TAIL_BYTES = 64 * 1024
_ANSI_RESET = "\x1b[0m"
_ANSI_WORKING = "\x1b[1;33m"  # bold yellow — active in flight
_ANSI_WAITING = "\x1b[1;31m"  # bold red    — needs you
_ANSI_FRESH = "\x1b[1;36m"    # bold cyan   — finished, user hasn't seen it yet
_ANSI_ACK = "\x1b[32m"        # green       — acknowledged
_ANSI_STALE = "\x1b[2;37m"    # dim white   — abandoned
_ANSI_ACTIVE_BAR = "\x1b[1;93m"  # bold bright yellow
_ANSI_FRESH_BAR = "\x1b[1;92m"   # bold bright green
_ANSI_ACK_BAR = "\x1b[1;94m"     # bold bright blue
_ANSI_DIM = "\x1b[38;5;245m"
_SESSION_ID_RE = re.compile(r"\A[A-Za-z0-9_-]{1,64}\Z")
_EDITOR_URL_SCHEME_ALLOWLIST = frozenset({
    "vscode://",
    "vscodium://",
    "cursor://",
    "windsurf://",
    "positron://",
})
EDITOR_SCHEME_APP = {
    "vscode://": "/Applications/Visual Studio Code.app",
    "vscodium://": "/Applications/VSCodium.app",
    "cursor://": "/Applications/Cursor.app",
    "windsurf://": "/Applications/Windsurf.app",
    "positron://": "/Applications/Positron.app",
}
IDE_SUPPORT_DIR_BY_SCHEME = {
    "vscode://": "Code",
    "vscodium://": "VSCodium",
    "cursor://": "Cursor",
    "windsurf://": "Windsurf",
    "positron://": "Positron",
}
IDE_EXTRA_SUPPORT_DIRS = ("Code - Insiders", "VSCodium - Insiders")
IDE_STATE_DB_RELPATH = ("User", "globalStorage", "state.vscdb")
IDE_GLOBALSTATE_KEY = "Anthropic.claude-code"
IDE_ARCHIVED_KEY = "hiddenSessionIds"
IDE_ARCHIVED_MAX = 1000
IDE_SESSION_GROUPS_PREFIX = "sessionGroups:"
IDE_GROUPS_MODES = frozenset({"submenu", "inline", "off"})
IDE_GROUPS_MAX = 100
IDE_GROUP_SESSION_IDS_MAX = 1000
IDE_GROUP_ID_MAX = 200
IDE_GROUP_NAME_MAX = 100
_QUIET_HOURS_RE = re.compile(
    r"^(2[0-3]|[01][0-9]):([0-5][0-9])-(2[0-3]|[01][0-9]):([0-5][0-9])$"
)
_QUIET_SILENCE_CHANNELS = frozenset({"sound", "voice", "banner"})
_KEEP_AWAKE_MODES = frozenset({"off", "auto", "always"})
_USAGE_MONITOR_MODES = frozenset({"off", "on"})
_TAG_COLORS = (
    ("red", "ⓡ", "38;5;196", "tag.red"),
    ("orange", "ⓞ", "38;5;208", "tag.orange"),
    ("yellow", "ⓨ", "38;5;220", "tag.yellow"),
    ("green", "ⓖ", "38;5;40", "tag.green"),
    ("blue", "ⓑ", "38;5;39", "tag.blue"),
    ("purple", "ⓟ", "38;5;135", "tag.purple"),
    ("white", "ⓦ", "38;2;255;255;255", "tag.white"),
)
TAG_PALETTE = tuple(
    (key, f"\x1b[{sgr}m{letter}{_ANSI_RESET}", i18n)
    for key, letter, sgr, i18n in _TAG_COLORS
)
TAG_GLYPH = {k: g for k, g, _ in TAG_PALETTE}
_TERMINAL_APPS = frozenset({"auto", "Terminal", "iTerm"})
_CONFIG_FILENAME = "claude-agents-bar/config.json"
PLUGIN_DIR = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Config:
    """Menu preferences with validation and defaults shared by the host and Claude provider."""

    window_sec: int = 3 * 3600
    fresh_sec: int = 60 * 60
    ack_sec: int = 60 * 60
    watchdog_sec: int = 90
    title_max: int = 60
    menubar_icon: str = (
        "template:/Applications/Claude.app/Contents/Resources/TrayIconTemplate@2x.png"
    )
    menubar_icon_fallback: str = "🤖"
    editor_url_scheme: str = "vscode://"
    language: str = ""
    compact: bool = False
    context_window_tokens: int = 1_000_000
    context_warning_threshold: int = 80
    model_badge: bool = True
    use_session_titles_for_menubar: bool = False
    quiet_hours: str | None = "23:00-08:00"
    quiet_hours_silences: tuple[str, ...] = ("sound", "voice")
    notify_audio: bool = True
    notify_summary_marker: str = "-- "
    keep_awake: str = "off"
    multi_workspace_mode: bool = True
    editor_focus_settle_sec: float = 0.1
    notify_idle_interval_sec: int = 30 * 60
    notify_blocked_interval_sec: int = 10 * 60
    hide_archived_sessions: bool = True
    notify_on_usage: bool = True
    notify_usage_threshold_start: int = 50
    notify_usage_threshold_step: int = 10
    usage_monitor: str = "on"
    usage_fetch_interval_sec: int = 3 * 60
    ide_groups_mode: str = "inline"
    terminal_app: str = "auto"
    ide_state_db_paths: tuple[str, ...] = ()

    # --- Loader ------------------------------------------------------------ #

    @classmethod
    def load(cls) -> "Config":
        """Read the JSON config from disk and overlay it onto the defaults."""
        path = _config_path()
        if path is None or not path.is_file():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            _warn(f"config load failed ({path}): {exc}")
            return cls()
        if not isinstance(data, dict):
            _warn(f"config root is not an object ({path}); ignoring")
            return cls()
        return cls._from_mapping(data)

    @classmethod
    def _from_mapping(cls, data: dict) -> "Config":
        """Translate the JSON-friendly schema into the internal field set."""
        coerced: dict[str, object] = {}

        def take(json_key: str, field_name: str, kind: type, transform=None) -> None:
            if json_key not in data:
                return
            raw = data[json_key]
            try:
                value = kind(raw) if not isinstance(raw, kind) else raw
            except (TypeError, ValueError):
                _warn(f"config: ignoring invalid {json_key}={raw!r}")
                return
            if transform is not None:
                try:
                    value = transform(value)
                except (TypeError, ValueError) as exc:
                    _warn(f"config: ignoring invalid {json_key}={raw!r} ({exc})")
                    return
            coerced[field_name] = value

        # Positive-int constraint: 0 or negative would make _format_context_left
        # return an empty string and the row would vanish silently. Better to
        # warn loudly and keep the 1M default.
        def _require_positive(n: int) -> int:
            if n <= 0:
                raise ValueError("must be > 0")
            return n

        def _require_editor_scheme(value: str) -> str:
            if value not in _EDITOR_URL_SCHEME_ALLOWLIST:
                raise ValueError(
                    f"must be one of {sorted(_EDITOR_URL_SCHEME_ALLOWLIST)}"
                )
            return value

        take("window_minutes", "window_sec", float, lambda m: int(m * 60))
        take("fresh_minutes", "fresh_sec", float, lambda m: int(m * 60))
        take("ack_minutes", "ack_sec", float, lambda m: int(m * 60))
        take("watchdog_seconds", "watchdog_sec", int)
        take("title_max", "title_max", int)
        take("menubar_icon", "menubar_icon", str)
        take("menubar_icon_fallback", "menubar_icon_fallback", str)
        # Lock the editor URL scheme to known Code-OSS-family handlers. The
        # value flows into ``open <url>``, so an attacker who can write to
        # the config (e.g. a malicious process running under the same uid,
        # or a synced config from another machine) could otherwise pivot
        # every row click into launching an arbitrary registered URL
        # handler (``file://`` apps, custom schemes). Schemes outside the
        # allow-list are logged and dropped, falling back to the default.
        take("editor_url_scheme", "editor_url_scheme", str, _require_editor_scheme)
        take("language", "language", str)
        take("context_window_tokens", "context_window_tokens", int, _require_positive)

        # Settle delay in seconds — keep it sane. Negative is meaningless and
        # an over-large value would freeze the row click for seconds; cap at
        # 5s. 0 is allowed (skip the settle, at the user's own risk).
        def _require_settle(x: float) -> float:
            if not (0 <= x <= 5):
                raise ValueError("must be in 0..5 seconds")
            return x

        take(
            "editor_focus_settle_sec",
            "editor_focus_settle_sec",
            float,
            _require_settle,
        )

        # Percent — keep in (0, 100]. Values outside that range are useless
        # (≤0 fires the warning unconditionally, >100 is unreachable) so we
        # drop them rather than silently clamping.
        def _require_percent(n: int) -> int:
            if not (1 <= n <= 100):
                raise ValueError("must be in 1..100")
            return n

        take(
            "context_warning_threshold",
            "context_warning_threshold",
            int,
            _require_percent,
        )
        # Usage-alert escalation: the first 5-hour-window alert and the gap
        # between alerts. Defaults keep the original 50/60/70/80/90 ladder
        # (plus the critical 95); e.g. 75 / 3 alerts only in the top quarter.
        take(
            "notify_usage_threshold_start",
            "notify_usage_threshold_start",
            int,
            _require_percent,
        )
        take(
            "notify_usage_threshold_step",
            "notify_usage_threshold_step",
            int,
            _require_percent,
        )
        # JSON booleans are native Python bool after json.loads; bool("false")
        # == True so we can't use the generic take() helper here.
        if "compact" in data and isinstance(data["compact"], bool):
            coerced["compact"] = data["compact"]
        if "model_badge" in data and isinstance(data["model_badge"], bool):
            coerced["model_badge"] = data["model_badge"]
        if "use_session_titles_for_menubar" in data and isinstance(
            data["use_session_titles_for_menubar"], bool
        ):
            coerced["use_session_titles_for_menubar"] = data[
                "use_session_titles_for_menubar"
            ]
        if "multi_workspace_mode" in data and isinstance(
            data["multi_workspace_mode"], bool
        ):
            coerced["multi_workspace_mode"] = data["multi_workspace_mode"]
        if "notify_audio" in data and isinstance(data["notify_audio"], bool):
            coerced["notify_audio"] = data["notify_audio"]
        if "notify_on_usage" in data and isinstance(
            data["notify_on_usage"], bool
        ):
            coerced["notify_on_usage"] = data["notify_on_usage"]
        if "hide_archived_sessions" in data and isinstance(
            data["hide_archived_sessions"], bool
        ):
            coerced["hide_archived_sessions"] = data["hide_archived_sessions"]
        # Grouping mode — a mode string like keep_awake / usage_monitor:
        # it selects a rendering shape, so an unknown value is refused rather
        # than guessed at.
        if "ide_groups_mode" in data:
            raw_mode = data["ide_groups_mode"]
            if isinstance(raw_mode, str) and raw_mode in IDE_GROUPS_MODES:
                coerced["ide_groups_mode"] = raw_mode
            else:
                _warn(
                    f"config: ignoring invalid ide_groups_mode={raw_mode!r}; "
                    f"allowed: {sorted(IDE_GROUPS_MODES)}"
                )

        # Terminal emulator for terminal-session clicks. Restricted to the two
        # we can actually drive — the value selects an AppleScript branch, so
        # an unknown name would just make clicks do nothing.
        def _require_terminal_app(value: str) -> str:
            if value not in _TERMINAL_APPS:
                raise ValueError(f"must be one of {sorted(_TERMINAL_APPS)}")
            return value

        take("terminal_app", "terminal_app", str, _require_terminal_app)

        # Explicit database paths — a list of non-empty strings. Anything else
        # in the list is dropped individually (one bad entry shouldn't cost the
        # user the others); a non-list value drops the whole knob with a warning
        # and autodetection stays in charge.
        if "ide_state_db_paths" in data:
            raw_paths = data["ide_state_db_paths"]
            if isinstance(raw_paths, list):
                coerced["ide_state_db_paths"] = tuple(
                    p for p in raw_paths if isinstance(p, str) and p.strip()
                )
            else:
                _warn(
                    f"config: ignoring invalid ide_state_db_paths={raw_paths!r}; "
                    "expected a list of paths"
                )

        # Usage-monitor master switch — a mode string like
        # keep_awake (it controls a process lifecycle, so refuse rather than
        # guess on a bad value).
        if "usage_monitor" in data:
            raw_um = data["usage_monitor"]
            if isinstance(raw_um, str) and raw_um in _USAGE_MONITOR_MODES:
                coerced["usage_monitor"] = raw_um
            else:
                _warn(
                    f"config: ignoring invalid usage_monitor={raw_um!r}; "
                    f"allowed: {sorted(_USAGE_MONITOR_MODES)}"
                )

        # Fetch interval in minutes → seconds. Floored at 1 min: the numbers
        # move on a 5-hour window, and each fetch still spawns a process.
        # Sub-1 / non-number drops to the default with a warning.
        def _require_fetch_interval(m: float) -> float:
            if m < 1:
                raise ValueError("must be at least 1 minute")
            return m

        take(
            "usage_fetch_interval_min",
            "usage_fetch_interval_sec",
            float,
            lambda m: int(_require_fetch_interval(m) * 60),
        )

        # Nullable string with strict format — take() would either eat the
        # explicit ``null`` (treating it as "fall back to default") or trip
        # on ``str(None)``. Handle the three valid shapes by hand.
        if "quiet_hours" in data:
            raw_qh = data["quiet_hours"]
            if raw_qh is None:
                coerced["quiet_hours"] = None
            elif isinstance(raw_qh, str) and _QUIET_HOURS_RE.match(raw_qh):
                # start == end is treated as "never quiet" at the parse
                # site below — we still accept the literal form here so a
                # user can flip it on/off by edit without re-typing.
                coerced["quiet_hours"] = raw_qh
            else:
                _warn(
                    f"config: ignoring invalid quiet_hours={raw_qh!r} "
                    f"(must be \"HH:MM-HH:MM\" 24h or null)"
                )

        if "quiet_hours_silences" in data:
            raw_qs = data["quiet_hours_silences"]
            if not isinstance(raw_qs, list):
                _warn(
                    f"config: ignoring invalid quiet_hours_silences={raw_qs!r} "
                    f"(must be a list of strings)"
                )
            else:
                kept: list[str] = []
                seen: set[str] = set()
                bad: list[object] = []
                for v in raw_qs:
                    if isinstance(v, str) and v in _QUIET_SILENCE_CHANNELS:
                        if v not in seen:
                            kept.append(v)
                            seen.add(v)
                    else:
                        bad.append(v)
                if bad:
                    _warn(
                        f"config: dropping unknown quiet_hours_silences "
                        f"entries: {bad!r}; allowed: "
                        f"{sorted(_QUIET_SILENCE_CHANNELS)}"
                    )
                coerced["quiet_hours_silences"] = tuple(kept)

        # Nullable string: an explicit ``null``/``""`` disables the spoken
        # summary (and the Remind item); absence keeps the default. Mirrors
        # ``_cfg_string_or_null`` in ``providers/claude/hooks/_notify-common.sh``.
        if "notify_summary_marker" in data:
            raw_marker = data["notify_summary_marker"]
            if raw_marker is None:
                coerced["notify_summary_marker"] = ""
            elif isinstance(raw_marker, str):
                coerced["notify_summary_marker"] = raw_marker
            else:
                _warn(
                    f"config: ignoring invalid notify_summary_marker="
                    f"{raw_marker!r} (must be a string or null)"
                )

        if "keep_awake" in data:
            raw_ka = data["keep_awake"]
            if isinstance(raw_ka, str) and raw_ka in _KEEP_AWAKE_MODES:
                coerced["keep_awake"] = raw_ka
            else:
                _warn(
                    f"config: ignoring invalid keep_awake={raw_ka!r}; "
                    f"allowed: {sorted(_KEEP_AWAKE_MODES)}"
                )

        # A reminder interval doubles as its on/off switch: 0 / null /
        # negative all disable the feature (interval 0 → reconcile returns
        # early). take() won't do here — an explicit ``null`` must map to
        # "off", not "keep the default", and a negative value should clamp to
        # off rather than schedule a reminder in the past. A non-number is
        # logged and the field's default is kept.
        def take_reminder_interval(json_key: str, field_name: str) -> None:
            if json_key not in data:
                return
            raw = data[json_key]
            if raw is None:
                coerced[field_name] = 0
            elif isinstance(raw, bool):
                # JSON ``true``/``false`` are bool (a subclass of int); a
                # boolean here is a config mistake, not a duration.
                _warn(
                    f"config: ignoring invalid {json_key}={raw!r} "
                    f"(must be a number of minutes, 0, or null)"
                )
            elif isinstance(raw, (int, float)):
                coerced[field_name] = max(0, int(raw * 60))
            else:
                _warn(
                    f"config: ignoring invalid {json_key}={raw!r} "
                    f"(must be a number of minutes, 0, or null)"
                )

        take_reminder_interval(
            "notify_idle_interval_min", "notify_idle_interval_sec"
        )
        take_reminder_interval(
            "notify_blocked_interval_min", "notify_blocked_interval_sec"
        )

        # Drop unknown keys silently — they're forward-compatibility hooks.
        valid_names = {f.name for f in fields(cls)}
        coerced = {k: v for k, v in coerced.items() if k in valid_names}
        return replace(cls(), **coerced)


def _config_path() -> Path | None:
    """Resolve where the user's ``config.json`` lives, or ``None`` if disabled."""
    override = os.environ.get("CLAUDE_AGENTS_BAR_CONFIG")
    if override:
        return Path(override).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else HOME / ".config"
    return base / _CONFIG_FILENAME


def _warn(message: str) -> None:
    """Log a config-time warning to stderr; SwiftBar surfaces it in *Show Logs*."""
    print(f"[agents-bar] {message}", file=sys.stderr)


CONFIG = Config.load()


def usage_monitor_enabled() -> bool:
    """Whether Claude subscription monitoring is enabled."""
    return CONFIG.usage_monitor == "on"


_LOCALES_DIR = PLUGIN_DIR / "agentsbar" / "locales"


def _load_strings() -> dict[str, dict[str, str]]:
    """Load the packaged translations, retaining valid locales when a file is unreadable."""
    tables: dict[str, dict[str, str]] = {}
    if not _LOCALES_DIR.is_dir():
        _warn(f"locales directory missing: {_LOCALES_DIR}")
        return tables
    for path in sorted(_LOCALES_DIR.glob("*.json")):
        lang = path.stem.lower()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            _warn(f"locale {path.name} failed to load: {exc}")
            continue
        if not isinstance(raw, dict):
            _warn(f"locale {path.name} is not a JSON object")
            continue
        tables[lang] = {
            k: v for k, v in raw.items()
            if isinstance(k, str) and isinstance(v, str) and not k.startswith("_")
        }
    if "en" not in tables:
        _warn(f"required source-of-truth locale 'en' not found in {_LOCALES_DIR}")
    return tables


STRINGS: dict[str, dict[str, str]] = _load_strings()


def _normalize_lang(raw: str) -> str:
    """Normalize ``zh_TW`` / ``zh-TW`` / ``zh_TW.UTF-8`` → ``zh-tw``.

    Strips any codepage suffix, unifies the separator to ``-``, and lowercases
    the whole thing so the result matches ``locales/<code>.json`` filename
    stems (themselves lowercased on load). Preserves the optional region
    subtag so Traditional Chinese for Taiwan (``zh-tw``) stays distinguishable
    from generic Chinese (``zh``).
    """
    return raw.strip().split(".", 1)[0].replace("_", "-").lower()


def _detect_system_lang() -> str:
    """macOS GUI locale (e.g. ``zh-tw`` or ``en``), or ``"en"`` if nothing usable was found.

    GUI apps under launchd don't inherit a shell ``LANG``, so the canonical
    source is ``defaults read -g AppleLocale`` (the same value System Settings
    writes). We still consult ``LANG`` / ``LC_*`` as a fallback for terminal
    runs (tests, manual invocation).
    """
    try:
        result = subprocess.run(
            ["/usr/bin/defaults", "read", "-g", "AppleLocale"],
            capture_output=True, text=True, timeout=0.5, check=False,
        )
        if result.returncode == 0:
            code = _normalize_lang(result.stdout)
            if code:
                return code
    except (OSError, subprocess.SubprocessError):
        pass
    for env in ("LANG", "LC_ALL", "LC_MESSAGES"):
        val = os.environ.get(env, "")
        if val and val.lower() not in ("c", "posix"):
            return _normalize_lang(val)
    return "en"


def _resolve_lang() -> str:
    """Pick the UI locale code, honouring ``CONFIG.language`` overrides.

    Tries the full ``lang-region`` code first so ``zh-tw`` picks
    ``locales/zh-TW.json`` over the generic ``locales/zh.json``; on miss,
    falls back to the primary subtag (``zh``), and finally to English.
    """
    raw = (CONFIG.language or "").strip().lower()
    code = _normalize_lang(raw) if raw and raw != "auto" else _detect_system_lang()
    if code in STRINGS:
        return code
    primary = code.split("-", 1)[0]
    if primary in STRINGS:
        return primary
    return "en"


_LANG_CACHE: str | None = None


def _lang() -> str:
    """Return the resolved UI locale, computing it once on first use."""
    global _LANG_CACHE
    if _LANG_CACHE is None:
        _LANG_CACHE = _resolve_lang()
    return _LANG_CACHE


def _t_for(key: str, lang: str, **kwargs: object) -> str:
    """Look up ``key`` in ``lang``, falling back to English then to the key itself.

    Uses ``.get("en", {})`` rather than indexing — a broken install missing
    ``locales/en.json`` then renders the bare key (e.g. ``menu.refresh``) in
    the UI rather than crashing the SwiftBar tick.
    """
    template = (
        STRINGS.get(lang, {}).get(key)
        or STRINGS.get("en", {}).get(key, key)
    )
    return template.format(**kwargs) if kwargs else template


def _t(key: str, **kwargs: object) -> str:
    """Look up ``key`` in the resolved UI locale (see :func:`_lang`)."""
    return _t_for(key, _lang(), **kwargs)


class RenderGroup(enum.Enum):
    """Presentation bucket for a session — orthogonal to the raw hook state.

    ``ACTIVE`` deliberately conflates ``waiting`` and ``working``: visually
    they're the same urgency category ("something is happening, look at it"),
    even though semantically one is blocked on the user and the other on the
    model. The distinction is preserved on the per-row label colour
    (:attr:`Session.right_label_ansi`), not on the group icon.

    The three idle buckets express how the user relates to a finished
    session:

    * 🟢 ``FRESH``        — Stop fired recently, user hasn't opened it yet.
    * 🔵 ``ACKNOWLEDGED`` — either user clicked the row, or the fresh
      window expired on its own. The session is still considered worth
      keeping in sight; each new click restarts the timer.
    * ⚪ ``STALE``        — long enough without any interaction that we
      assume it's been abandoned.
    """

    ACTIVE = ("active", 0, "🟡", "#cc7700")
    FRESH = ("fresh", 1, "🟢", "#1f7a1f")
    ACKNOWLEDGED = ("acknowledged", 2, "🔵", "#0a84ff")
    STALE = ("stale", 3, "⚪", "#777777")

    def __init__(self, key: str, order: int, icon: str, color: str) -> None:
        self.key = key
        self.order = order
        self.icon = icon
        self.color = color


@dataclass(frozen=True)
class Usage:
    """Cached five-hour and seven-day subscription usage measurements."""

    record_ts: int = 0
    five_used: int = 0
    five_resets_at: str = ""
    seven_used: int = 0
    seven_resets_at: str = ""


_CMD_MSG_RE = re.compile(r"<command-message>(.*?)</command-message>", re.DOTALL)
_CMD_ARGS_RE = re.compile(r"<command-args>(.*?)</command-args>", re.DOTALL)
_TAG_STRIP_RE = re.compile(r"<[^>]+>")
_USAGE_BLOCK_RE = re.compile(
    rb'"usage":\{[^}]*?"input_tokens":(\d+)[^}]*?'
    rb'"cache_creation_input_tokens":(\d+)[^}]*?'
    rb'"cache_read_input_tokens":(\d+)'
)
_MODEL_RE = re.compile(rb'"model":"([^"]+)"')

_MODEL_FAMILY_BADGES: tuple[tuple[str, str], ...] = (
    ("claude-opus-", "ⓞ"),
    ("claude-sonnet-", "ⓢ"),
    ("claude-haiku-", "ⓗ"),
    ("claude-fable-", "ⓕ"),
)

_MODEL_FALLBACK_BADGE = "ⓜ"


def _model_badge(model: str | None, default_model: str | None) -> str:
    """Return the inline badge for a session's model, or ``""`` when the
    badge should be suppressed.

    * ``model is None`` (older JSONL with no parseable ``"model":"..."``)
      → fall back to ⓜ so the badge is never silently absent.
    * ``model == default_model`` → suppress (the badge is a *difference*
      marker; the user's default needs no marker).
    * Family-prefix match → the family glyph.
    * Otherwise → ⓜ (OpenRouter, custom endpoint, anything we don't
      recognise).

    When ``default_model is None`` (the user has no ``model`` field in
    either settings file) every match falls through to the family
    glyph — “safe degradation”, so a misconfigured user is never
    surprised by an *absent* badge.
    """
    if model is None:
        return _MODEL_FALLBACK_BADGE
    if default_model and model == default_model:
        return ""
    for prefix, badge in _MODEL_FAMILY_BADGES:
        if model.startswith(prefix):
            return badge
    return _MODEL_FALLBACK_BADGE


def _humanize_age(seconds: int, lang: str = "en") -> str:
    """Render a duration in seconds as a compact, human-friendly string.

    Examples (``lang="en"``):
        ``"42s"``, ``"7m"``, ``"1h"``, ``"2h 13m"``.

    The output is *bare* — no "ago" / "назад" / "前" suffix — because every
    place we use this string already implies "ago" from context (the right
    side of a finished session row, or the "No sessions in the last X"
    empty-menu placeholder). Adding the word everywhere just makes the menu
    chattier without conveying anything.

    Defaults to English so unit tests stay locale-independent; the renderer
    passes :func:`_lang` explicitly.
    """
    if seconds < 60:
        return _t_for("age.seconds", lang, n=seconds)
    if seconds < 3600:
        return _t_for("age.minutes", lang, n=seconds // 60)
    hours, remainder = divmod(seconds, 3600)
    minutes = remainder // 60
    if minutes == 0:
        return _t_for("age.hours", lang, n=hours)
    return _t_for("age.hours_minutes", lang, h=hours, m=minutes)


def _format_context_warning(used: int, total: int, threshold: int) -> str:
    """Render the inline ``⚠ {pct}%`` warning for the main row, or ``""``.

    Returned string is wrapped in an ANSI colour escape: yellow while usage
    sits between ``threshold`` and 90 %, red once it crosses 90 % (the
    point at which Claude Code's CLI itself starts shouting). When the
    session is below ``threshold`` we render nothing — the user already
    sees the detailed ``{N}% — {used}k/{total}k`` line in the submenu,
    and crowding every row with a green-zone gauge would defeat the
    purpose of having a warning at all.

    Mirrors the percent-used semantics rather than ``_format_context_left``
    (percent remaining) so the threshold reads naturally as "warn at 80 %
    consumed".
    """
    if total <= 0:
        return ""
    used_clamped = max(0, used)
    pct_used = min(100, round(used_clamped / total * 100))
    if pct_used < threshold:
        return ""
    color = _ANSI_WAITING if pct_used >= 90 else _ANSI_WORKING
    return f"{color}⚠ {pct_used}%{_ANSI_RESET}"


def _format_context_left(used: int, total: int) -> str:
    """Show remaining percentage and used/total tokens, rounded to thousands."""
    if total <= 0:
        return ""
    used_clamped = max(0, used)
    percent_left = max(0, min(100, round((1 - used_clamped / total) * 100)))
    used_k = round(used_clamped / 1000)
    total_k = round(total / 1000)
    return f"{percent_left}% — {used_k}k/{total_k}k"


def _clean_text(text: str) -> str:
    """Surface slash-commands as ``/name args`` and strip XML-ish wrappers.

    Claude Code stores slash-command invocations in transcripts as
    ``<command-message>name</command-message><command-args>...</command-args>``
    rather than as the literal ``/name args`` the user typed. Unwrapping that
    keeps the titles in the menu readable.
    """
    if not text:
        return ""
    if (match := _CMD_MSG_RE.search(text)) is not None:
        cmd = match.group(1).strip()
        args_match = _CMD_ARGS_RE.search(text)
        args = args_match.group(1).strip() if args_match else ""
        return f"/{cmd}" + (f" {args}" if args else "")
    return _TAG_STRIP_RE.sub("", text).strip()


def _project_name(cwd: str, fallback_dirname: str) -> str:
    """Best-effort project name: last segment of cwd, or of the slug if cwd is empty.

    The slug fallback handles sessions started before hooks were installed —
    in those cases the JSONL transcript may not carry an explicit cwd, but the
    directory name itself is a slugified path like ``-Users-name-Projects-foo``,
    so the last hyphen-delimited segment is a reasonable proxy.
    """
    if cwd:
        return Path(cwd).name
    segments = fallback_dirname.rstrip("-").split("-")
    return segments[-1] if segments else fallback_dirname


def _parse_quiet_window(spec: str | None) -> tuple[_dt.time, _dt.time] | None:
    """Parse ``"HH:MM-HH:MM"`` into ``(start, end)``, or ``None``.

    ``start == end`` is treated as ``None`` ("never quiet") rather than
    "always quiet" — the only legitimate way to land matching values is a
    typo, so refusing to silence the user 24/7 is the safer call. The same
    rule lives in ``providers/claude/hooks/_notify-common.sh``; keep them in lockstep.
    """
    if not spec:
        return None
    m = _QUIET_HOURS_RE.match(spec)
    if not m:
        return None
    sh, sm, eh, em = (int(g) for g in m.groups())
    start = _dt.time(sh, sm)
    end = _dt.time(eh, em)
    if start == end:
        return None
    return (start, end)


def _quiet_window_active(now_t: _dt.time, start: _dt.time, end: _dt.time) -> bool:
    """True iff ``now_t`` is inside ``[start, end)`` with midnight wrap.

    Half-open interval matches the hook side — a window ending at 09:00
    means 09:00 sharp is no longer quiet.
    """
    if start < end:
        return start <= now_t < end
    return now_t >= start or now_t < end


def _next_occurrence(now_dt: _dt.datetime, target: _dt.time) -> _dt.datetime:
    """Next wall-clock occurrence of ``target`` strictly after ``now_dt``."""
    candidate = now_dt.replace(
        hour=target.hour, minute=target.minute, second=0, microsecond=0,
    )
    if candidate <= now_dt:
        return candidate + _dt.timedelta(days=1)
    return candidate


def quiet_status(
    now_dt: _dt.datetime,
    spec: str | None,
    paused_until: _dt.datetime | None,
    bypass_until: _dt.datetime | None = None,
) -> dict:
    """Render-ready summary of the quiet-hours state for the Tools submenu.

    Returned dict always carries ``kind`` (one of ``"off"``,
    ``"scheduled_inactive"``, ``"scheduled_active"``, ``"paused"``,
    ``"paused_and_scheduled_active"``, ``"bypassed"``) and, depending on
    the kind, some of: ``start`` / ``end`` formatted as ``"HH:MM"``,
    ``scheduled_remaining`` / ``scheduled_until_start`` /
    ``paused_remaining`` / ``bypass_remaining`` in seconds. Pure —
    callers compose the user-facing string in the renderer so i18n
    stays in one place.

    Precedence when both pause and bypass are set: ``paused`` wins.
    Pause is "do not bother me"; bypass is "do bother me even during
    quiet". Holding both is a contradiction the user resolves by
    cancelling whichever is wrong — the menu keeps showing both
    *remaining* numbers in :attr:`bypass_remaining` /
    :attr:`paused_remaining` regardless of which kind is active.
    """
    endpoints = _parse_quiet_window(spec)
    sched_active = (
        endpoints is not None and _quiet_window_active(now_dt.time(), *endpoints)
    )
    paused = paused_until is not None and paused_until > now_dt
    bypassed = (
        sched_active and bypass_until is not None and bypass_until > now_dt
    )

    info: dict = {}
    if endpoints is not None:
        start, end = endpoints
        info["start"] = start.strftime("%H:%M")
        info["end"] = end.strftime("%H:%M")
        if sched_active:
            next_end = _next_occurrence(now_dt, end)
            info["scheduled_remaining"] = int(
                (next_end - now_dt).total_seconds()
            )
        else:
            next_start = _next_occurrence(now_dt, start)
            info["scheduled_until_start"] = int(
                (next_start - now_dt).total_seconds()
            )
    if paused:
        info["paused_remaining"] = int((paused_until - now_dt).total_seconds())
    if bypassed:
        info["bypass_remaining"] = int((bypass_until - now_dt).total_seconds())

    if paused and sched_active:
        info["kind"] = "paused_and_scheduled_active"
    elif paused:
        info["kind"] = "paused"
    elif bypassed:
        info["kind"] = "bypassed"
    elif sched_active:
        info["kind"] = "scheduled_active"
    elif endpoints is not None:
        info["kind"] = "scheduled_inactive"
    else:
        info["kind"] = "off"
    return info
