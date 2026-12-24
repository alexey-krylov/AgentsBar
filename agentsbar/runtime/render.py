"""Menu header, usage labels and notification formatting."""

from __future__ import annotations

import base64
import os
import subprocess
from pathlib import Path
from typing import Iterator

from . import core, sidecars
from .core import (
    RenderGroup,
    _ANSI_ACK_BAR,
    _ANSI_ACTIVE_BAR,
    _ANSI_FRESH_BAR,
    _ANSI_RESET,
    _humanize_age,
    _lang,
    _project_name,
    _t,
    _warn,
)


def banner_subtitle(cwd: str) -> str:
    """Format the project and current branch for notification banners."""
    if not cwd:
        return ""
    project = _project_name(sidecars.project_path(cwd), "")
    branch = sidecars.current_git_branch(cwd)
    if not branch:
        return project
    icon = "ⓦ" if sidecars.is_worktree_checkout(cwd) else "⎇"
    return f"{project} — {icon} {branch}"


PASSIVE = "ansi=true"


def _dim(text: str) -> str:
    """Grey a passive row's label with ANSI instead of SwiftBar's ``color=``.

    SwiftBar attaches a click action to every row that carries ``color=`` —
    it needs one so ``menu(_:willHighlight:)`` can repaint the custom colour
    against the selection highlight. The side effect is that our read-only
    rows (branch, model, context, usage, section headers) become selectable
    and highlight under the cursor even though clicking them does nothing.
    Colour delivered through ANSI escapes has no such cost: with ``ansi=true``
    SwiftBar ignores ``color=`` entirely, the row keeps no action, and AppKit
    leaves it un-highlightable.

    Nested resets are rewritten to re-open the grey rather than fall back to
    the default label colour, so a segment that colours itself (the usage bar,
    a warn percentage) can sit inside a dimmed line without bleaching the rest
    of it.
    """
    return (
        core._ANSI_DIM
        + text.replace(core._ANSI_RESET, core._ANSI_DIM)
        + core._ANSI_RESET
    )


_MENUBAR_COUNTER_ORDER: tuple[RenderGroup, ...] = (
    RenderGroup.ACTIVE,
    RenderGroup.FRESH,
    RenderGroup.ACKNOWLEDGED,
)
_COMPACT_ANSI: dict[RenderGroup, str] = {
    RenderGroup.ACTIVE: _ANSI_ACTIVE_BAR,
    RenderGroup.FRESH: _ANSI_FRESH_BAR,
    RenderGroup.ACKNOWLEDGED: _ANSI_ACK_BAR,
}


def menubar_title(counts: dict[RenderGroup, int], compact: bool, active_workers: int = 0) -> str:
    """Emit the menu-bar title line: icon plus coloured counters.

    Counters are omitted when zero so the bar doesn't carry empty labels.
    When nothing is active we dim the entire title so it visually recedes
    on the bar instead of demanding attention.

    In compact mode (``CONFIG.compact``) the Claude icon is suppressed and
    the wide emoji circles (🟡🟢🔵) are replaced with ANSI-coloured ``●``
    bullets — e.g. ``●2 ●1 ●3`` — roughly halving the menu-bar footprint.
    """
    if compact:
        parts: list[str] = []
        for group in _MENUBAR_COUNTER_ORDER:
            n = counts.get(group, 0)
            if n:
                parts.append(f"{_COMPACT_ANSI[group]}●{_ANSI_RESET}{n}")
        if active_workers:
            parts.append(f"↳{active_workers}")
        if parts:
            return f"{' '.join(parts)} | ansi=true"
        return "● | color=#888888"

    counter_parts: list[str] = []
    for group in _MENUBAR_COUNTER_ORDER:
        n = counts.get(group, 0)
        if n:
            counter_parts.append(f"{group.icon}{n}")
    if active_workers:
        counter_parts.append(f"↳{active_workers}")
    icon_param, icon_glyph = _menubar_icon_pieces()
    if counter_parts:
        title = f"{icon_glyph} {' '.join(counter_parts)}".strip()
        return f"{title}{icon_param}".rstrip()
    return f"{icon_glyph}{icon_param} | color=#888888".rstrip()


_MENUBAR_ICON_PT = 22
_MENUBAR_ICON_SCALES = (1, 2, 3)


def _menubar_cache_dir() -> Path:
    """Resolve ``$XDG_CACHE_HOME/claude-agents-bar`` (or ``~/.cache/...``)."""
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg).expanduser() if xdg else core.HOME / ".cache"
    return base / "claude-agents-bar"


def _resized_menubar_image(src: Path) -> Path:
    """Return a path to a menubar-sized multi-rep TIFF of ``src``, cached on disk.

    Single-rep PNGs at 22×22 look pixelated on retina because NSImage has
    no way to know the file is a 1× asset — it just draws one physical
    pixel per source pixel. The native fix is the same one Apple's own
    apps use: stitch 1× / 2× / 3× PNGs into a multi-representation TIFF
    via ``tiffutil -cathidpicheck``. NSImage detects the reps and picks
    the right density for the current display.

    The intermediate PNGs are scrubbed after assembly so the cache
    holds only the final ``icon-<hash>-<pt>.tiff``. The cache is
    invalidated when the source's mtime moves forward. On any failure
    (sips missing, source unreadable, tiffutil error) we return ``src``
    unchanged so the menu still renders something.
    """
    try:
        src_mtime = src.stat().st_mtime
    except OSError:
        return src

    import hashlib
    # Hash the absolute path to a stable short filename — readable, and
    # no collisions across two assets that happen to share a basename.
    key = hashlib.sha1(str(src.resolve()).encode("utf-8")).hexdigest()[:12]
    cache_dir = _menubar_cache_dir()
    cache_path = cache_dir / f"icon-{key}-{_MENUBAR_ICON_PT}.tiff"

    try:
        if cache_path.stat().st_mtime >= src_mtime:
            return cache_path
    except OSError:
        pass

    rep_paths: list[Path] = []
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        for scale in _MENUBAR_ICON_SCALES:
            rep = cache_dir / f"icon-{key}-{_MENUBAR_ICON_PT}@{scale}x.png"
            subprocess.run(
                ["/usr/bin/sips", "-Z", str(_MENUBAR_ICON_PT * scale),
                 str(src), "--out", str(rep)],
                capture_output=True, check=True,
            )
            rep_paths.append(rep)
        subprocess.run(
            ["/usr/bin/tiffutil", "-cathidpicheck",
             *(str(p) for p in rep_paths), "-out", str(cache_path)],
            capture_output=True, check=True,
        )
    except (subprocess.CalledProcessError, OSError) as exc:
        _warn(f"icon resize/multi-rep failed ({src}): {exc}")
        return src
    finally:
        # Clean up the intermediate PNGs whether the TIFF assembly
        # succeeded or not — we don't want stragglers in the cache.
        for rep in rep_paths:
            try:
                rep.unlink()
            except OSError:
                pass
    return cache_path


def _menubar_icon_pieces() -> tuple[str, str]:
    """Return ``(swiftbar_params, inline_glyph)`` for :attr:`Config.menubar_icon`.

    Four prefix conventions:

    * ``sf:<name>`` — an SF Symbol, rendered via SwiftBar's ``sfimage=``.
    * ``template:<path>`` — a monochrome PNG, auto-resized to fit the
      menu bar height and emitted as ``templateImage=<base64>``. macOS
      tints template images to match the menu bar — same mechanism every
      native app (Slack, Mail, Claude.app itself) uses.
    * ``image:<path>`` — a full-colour PNG via ``image=<base64>``. Also
      auto-resized but rendered as-is, no theme tinting.
    * Anything else is treated as a literal inline glyph (emoji, Unicode
      character, …).

    Paths may be absolute or relative to the plugin directory. When the
    file is missing we degrade to :attr:`Config.menubar_icon_fallback`
    (a plain glyph) so the menu still renders — that's the path when
    e.g. the default Claude.app icon isn't available on the machine.
    """
    icon = core.CONFIG.menubar_icon
    if icon.startswith("sf:"):
        return f" | sfimage={icon[3:]}", ""
    for prefix, param in (("template:", "templateImage"), ("image:", "image")):
        if icon.startswith(prefix):
            raw_path = icon[len(prefix):]
            path = Path(raw_path).expanduser()
            if not path.is_absolute():
                path = core.PLUGIN_DIR / raw_path
            if not path.exists():
                # File missing — Claude.app not installed, broken config,
                # whatever. Fall back to the configured emoji so the menu
                # bar still has *some* icon, matching the pre-template
                # behaviour.
                return "", core.CONFIG.menubar_icon_fallback
            sized = _resized_menubar_image(path)
            try:
                b64 = base64.b64encode(sized.read_bytes()).decode("ascii")
            except OSError as exc:
                _warn(f"menubar_icon image read failed ({sized}): {exc}")
                return "", core.CONFIG.menubar_icon_fallback
            return f" | {param}={b64}", ""
    return "", icon


_IDE_GROUP_ROW_MAX = 16


def _shorten_group(name: str) -> str:
    """Truncate a group name for the inline row prefix. Pure helper."""
    if len(name) <= _IDE_GROUP_ROW_MAX:
        return name
    return name[: _IDE_GROUP_ROW_MAX - 1].rstrip() + "…"


def _format_until(seconds: int, lang: str) -> str:
    """Localized "time remaining" for the usage line — ``3ч`` / ``4д``.

    Rounded to **whole hours**, half-up (``2ч29м`` → ``2ч``, ``2ч30м`` → ``3ч``);
    a day or more reads in whole days (``4д``, half-up too), matching Claude
    Code's own USAGE view. Floored at ``1ч`` while time remains. Empty when past.
    Integer arithmetic, not :func:`round`, which rounds halves to even.
    """
    if seconds <= 0:
        return ""
    if seconds >= 86400:
        days = (seconds + 43200) // 86400  # round half up
        return core._t_for("age.days", lang, n=days)
    hours = (seconds + 1800) // 3600  # round half up
    if hours < 1:
        hours = 1  # never "0 ч" while time remains
    return core._t_for("age.hours", lang, n=hours)


def _humanize_bookmark_age(seconds: int, lang: str) -> str:
    """Format the elapsed time since a session was bookmarked."""
    if seconds >= 86400:
        days = (seconds + 43200) // 86400  # round half up
        return core._t_for("age.days", lang, n=days)
    return _humanize_age(max(0, seconds), lang)


def _usage_pct_ansi(pct: int) -> str:
    """A used-% number coloured by zone: ≥85 red, ≥60 yellow, else bare.

    A bare number inherits the line's grey from :func:`_dim`; the warn / crit
    numbers get an ANSI span that overrides it, and their reset re-opens the
    grey rather than dropping to the default label colour. Reuses the menu's
    existing bold yellow / red escapes.
    """
    if pct >= 85:
        return f"{core._ANSI_WAITING}{pct}{core._ANSI_RESET}"  # bold red
    if pct >= 60:
        return f"{core._ANSI_WORKING}{pct}{core._ANSI_RESET}"  # bold yellow
    return str(pct)


_USAGE_BAR_SEGMENTS = 10
_USAGE_BAR_FILLED = "\u2593"
_USAGE_BAR_EMPTY = "\u2591"


def _usage_bar(pct: int) -> str:
    """A ten-cell bar for a used-percentage, coloured by the same zones.

    Rounds half-up to whole cells, but never rounds a non-zero percentage down
    to an empty bar — 4 % has to look different from 0 %. The filled run takes
    the zone colour (≥85 red, ≥60 yellow) via the same ANSI escapes as the
    number; the empty run stays on the line's grey.
    """
    pct = max(0, min(100, pct))
    filled = (pct * _USAGE_BAR_SEGMENTS + 50) // 100
    if pct > 0 and filled == 0:
        filled = 1
    bar = _USAGE_BAR_FILLED * filled
    if pct >= 85:
        bar = f"{core._ANSI_WAITING}{bar}{core._ANSI_RESET}"
    elif pct >= 60:
        bar = f"{core._ANSI_WORKING}{bar}{core._ANSI_RESET}"
    return bar + _USAGE_BAR_EMPTY * (_USAGE_BAR_SEGMENTS - filled)


def _usage_row(label: str, width: int, pct: int, until: str) -> str:
    """One usage line: ``Session   ▓▓░░░░░░░░    7% · 3h``.

    ``label`` is padded to ``width`` (the longer of the two localized labels)
    and the percentage right-aligned in three columns, so the bars and numbers
    of the two rows sit in the same columns. Padding is applied **before** the
    ANSI colour is wrapped around the digits — an escape sequence has no width
    on screen but plenty in ``len()``.
    """
    pad = " " * max(0, 3 - len(str(pct)))
    text = f"{label.ljust(width)}  {_usage_bar(pct)} {pad}{_usage_pct_ansi(pct)}%"
    return f"{text} · {until}" if until else text


def usage_lines(now: int) -> Iterator[str]:
    """Yield the available Claude subscription windows as SwiftBar submenu rows."""
    if not core.usage_monitor_enabled():
        return
    usage = sidecars.read_usage()
    if usage is None:
        return
    try:
        resets_at = int(usage.five_resets_at)
    except ValueError:
        return
    if now >= resets_at:
        return  # window expired; snapshot is stale, don't show it
    # Staleness gate: if fetches stopped landing (claude gone, machine offline)
    # the snapshot freezes. Hide it once it's older than two fetch intervals
    # rather than show frozen percentages.
    if now - usage.record_ts > 2 * core.CONFIG.usage_fetch_interval_sec:
        return
    lang = _lang()
    session_label = _t("menu.usage_session")
    week_label = _t("menu.usage_week")
    width = max(len(session_label), len(week_label))
    style = f"font=Menlo {PASSIVE}"
    yield (
        f"--{_dim(_usage_row(session_label, width, usage.five_used, _format_until(resets_at - now, lang)))} | "
        f"{style} sfimage=clock"
    )
    try:
        week_resets_at = int(usage.seven_resets_at)
    except ValueError:
        return
    if week_resets_at <= 0:
        return  # plan has no 7-day window — session row only
    yield (
        f"--{_dim(_usage_row(week_label, width, usage.seven_used, _format_until(week_resets_at - now, lang)))} | "
        f"{style} sfimage=chart.line.uptrend.xyaxis"
    )


def _format_quiet_status(status: dict) -> str:
    """Translate the kind/numbers dict from :func:`core.quiet_status` to a
    localised one-liner.

    Centralised here so the duration humanisation can reuse
    :func:`_humanize_age` (already locale-aware) without core having to
    depend on the rendering helpers.
    """
    kind = status["kind"]
    lang = _lang()
    if kind == "off":
        return _t("quiet.status_off")
    if kind == "scheduled_active":
        return _t(
            "quiet.status_scheduled_active",
            start=status["start"], end=status["end"],
            remaining=_humanize_age(status["scheduled_remaining"], lang),
        )
    if kind == "scheduled_inactive":
        return _t(
            "quiet.status_scheduled_inactive",
            start=status["start"], end=status["end"],
            until_start=_humanize_age(status["scheduled_until_start"], lang),
        )
    if kind == "bypassed":
        return _t(
            "quiet.status_bypassed",
            remaining=_humanize_age(status["bypass_remaining"], lang),
        )
    # Both "paused" and "paused_and_scheduled_active" collapse to the same
    # user-facing line: the user sees that they're paused, and the *Resume*
    # click only clears the ad-hoc sidecar (leaving any scheduled window
    # untouched). Listing the scheduled overlay would crowd the row without
    # changing what the buttons do.
    return _t(
        "quiet.status_paused",
        remaining=_humanize_age(status["paused_remaining"], lang),
    )
