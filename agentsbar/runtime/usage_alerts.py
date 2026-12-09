"""Notify when a Claude subscription window crosses a configured threshold."""

from __future__ import annotations

import subprocess

from . import core, sidecars
from .core import _warn

#: the final "template B" alert — almost exhausted, only a refresh restores it.
_CRITICAL = 95


def _thresholds(start: int, step: int) -> tuple[int, ...]:
    """Escalating "template A" thresholds: ``start``, then every ``step`` %.

    The values come from validated config (1..100), so ``range`` is safe.
    Defaults (50, 10) reproduce the original 50/60/70/80/90 ladder; a
    ``start`` at or above :data:`_CRITICAL` yields an empty ladder and only
    the critical alert remains.
    """
    return tuple(range(start, _CRITICAL, step))


def _fire(pct: int, kind: str, reset_secs: int) -> None:
    """Deliver a detached usage notification with the threshold and time to reset."""
    script = core.PLUGIN_DIR / "providers" / "claude" / "hooks" / "notify-usage.sh"
    try:
        subprocess.Popen(
            ["/bin/bash", str(script), str(pct), kind, str(reset_secs)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        _warn(f"usage_alerts: notify spawn failed: {exc}")


def reconcile(now: int) -> None:
    """Fire any due usage alert and persist the escalation progress.

    Ignore missing and expired subscription windows.

    Progress is a single ``(window_key, max_threshold_fired)`` pair keyed by
    the window's ``resets_at``: a different key means the window rolled over,
    so the counter resets to 0 and the fresh window alerts from the first
    threshold again.
    Only the highest newly-crossed threshold fires (collapsing a
    multi-threshold catch-up into one alert), and the notification carries the
    *actual* current percentage, not the threshold value.
    """
    if not core.usage_monitor_enabled() or not core.CONFIG.notify_on_usage:
        # Master switch off (whole feature dark) or alerts sub-flag off. Leave
        # any existing sidecar alone — cheap, and it'll be overwritten the
        # moment the user re-enables the feature.
        return

    usage = sidecars.read_usage()
    if usage is None:
        return  # API-key auth, or the sensor isn't wired up.
    if now >= int(usage.five_resets_at):
        return  # Window expired; the snapshot is stale, don't alert on it.

    pct = usage.five_used
    window = usage.five_resets_at

    # Hold the sidecar lock across the whole read→decide→fire→write. SwiftBar
    # runs the plugin concurrently — the scheduled 5-s tick plus any
    # ``swiftbar://refreshallplugins`` fired by a hook or a menu action — so
    # without this two ticks could both read the same ``max_fired``, both cross
    # the same threshold, and fire the same alert twice (a double banner +
    # double "you've hit N%" speech). Serialising the section makes the second
    # tick observe the first's write and stay quiet. Reads/writes inside use
    # the unlocked helpers because the mkdir lock is not reentrant.
    with sidecars._usage_alerts_lock():
        prev = sidecars.read_usage_alerts()
        max_fired = prev[1] if (prev is not None and prev[0] == window) else 0

        thresholds = _thresholds(
            core.CONFIG.notify_usage_threshold_start,
            core.CONFIG.notify_usage_threshold_step,
        )
        crossed = [t for t in (*thresholds, _CRITICAL) if pct >= t and t > max_fired]
        if not crossed:
            # Nothing new to announce. Still persist the window rollover (so a
            # new window starts from a 0 counter) — but only when the stored
            # state has actually changed, to avoid a needless write every tick.
            if prev != (window, max_fired):
                sidecars._write_usage_alerts_locked((window, max_fired))
            return

        top = max(crossed)  # collapse a multi-threshold catch-up into one alert.
        reset_secs = max(0, int(usage.five_resets_at) - now)
        _fire(pct, "B" if top >= _CRITICAL else "A", reset_secs)
        sidecars._write_usage_alerts_locked((window, top))
