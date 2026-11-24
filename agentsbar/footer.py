"""SwiftBar Tools and Statistics menus."""
from contextlib import redirect_stdout
from io import StringIO
from urllib.parse import urlsplit

from .compat import legacy_render
from .i18n import lang, t
from .services import claude_stores, effective_options, legacy_profile, quiet
from .compat import core
from pathlib import Path


def footer_lines(items, config, now, prefs, source_info, errors):
    from .menu import action_params, clean

    def item(key, action, icon, depth="--", checked=None, color=""):
        label = clean(t(key))
        attrs = action_params(action, refresh=action not in ("stats", "config")) + " sfimage=" + icon
        if checked is not None:
            attrs += " checked=" + ("true" if checked else "false")
        if color:
            attrs += " sfcolor=" + color
        return depth + label + " | " + attrs

    def header(key, icon):
        return "--" + legacy_render._dim(t(key)) + " | font=Menlo ansi=true sfimage=" + icon

    options = effective_options(config, prefs)
    status = quiet(config, prefs, now)
    quiet_line = legacy_render._format_quiet_status(status)
    if prefs.get("quiet") == "1":
        quiet_line = t("agents.quiet_manual")
    lines = [t("menu.tools") + " | sfimage=wrench.adjustable.fill",
             item("menu.ack_all", "ack-all", "checkmark.circle.fill", color="systemBlue"),
             item("menu.forget_all", "hide-all", "eraser.fill", color="systemOrange"), "-----",
             header("menu.notifications", "bell.fill"),
             "--  " + legacy_render._dim(quiet_line) + " | font=Menlo ansi=true"]
    if prefs.get("quiet") == "1" or status["kind"] in ("paused", "paused_and_scheduled_active"):
        lines.append(item("quiet.resume", "pause-resume", "bell.fill", "--  ", color="systemGreen"))
    elif status["kind"] == "bypassed":
        lines.append(item("quiet.bypass_cancel", "bypass-cancel", "bell.slash.fill", "--  ", color="systemIndigo"))
    elif status["kind"] == "scheduled_active":
        lines.append(item("quiet.bypass", "bypass-start", "bell.fill", "--  ", color="systemGreen"))
    else:
        lines += [item("quiet.pause_hour", "pause-hour", "moon.fill", "--  ", color="systemIndigo"),
                  item("quiet.pause_tomorrow", "pause-tomorrow", "moon.zzz.fill", "--  ", color="systemIndigo")]
    lines += [item("notify.mode_voice", "audio-on", "speaker.wave.2.fill", "--  ", options["audio"]),
              item("notify.mode_banner", "audio-off", "speaker.slash.fill", "--  ", not options["audio"]),
              "-----", header("menu.keep_awake", "cup.and.saucer.fill")]
    working = sum(1 for _, _, row, _ in items if row.get("phase") == "working" and not row.get("unavailable"))
    mode = options["awake"]
    mode_key = ("auto_holding" if working else "auto_idle") if mode == "auto" else mode
    lines.append("--  " + legacy_render._dim(t("keep_awake.status_" + mode_key, n=working)) + " | font=Menlo ansi=true")
    for value, icon in (("off", "moon.fill"), ("auto", "bolt.badge.automatic"), ("always", "bolt.fill")):
        lines.append(item("keep_awake.mode_" + value, "awake-" + value, icon, "--  ", mode == value))
    lines += ["-----", item("menu.multi_workspace", "multi_workspace-" + ("off" if options["multi_workspace"] else "on"),
                            "macwindow.on.rectangle", checked=options["multi_workspace"]),
              "--" + t("menu.ide_groups") + " | font=Menlo sfimage=tray.full"]
    for value, icon in (("submenu", "list.bullet.indent"), ("inline", "list.dash"), ("flat", "xmark.circle")):
        label = "ide_groups.mode_" + ("off" if value == "flat" else value)
        lines.append(item(label, "grouping-" + value, icon, "----", options["grouping"] == value))
    compact = prefs.get("compact", str(int(config.get("compact", False)))) == "1"
    lines.append(item("agents.compact", "compact", "circle.grid.2x1", checked=compact))
    lines.append(item("menu.config", "config", "gearshape.fill"))
    feedback = config.get("feedback_url", "https://github.com/alexey-krylov/AgentsBar/issues/new")
    if isinstance(feedback, str) and urlsplit(feedback).scheme == "https" and all(c.isprintable() and c not in '| "\\' for c in feedback):
        lines.append("--" + t("menu.suggest") + " | href=" + feedback + " sfimage=lightbulb.fill")
    if errors:
        lines.append("--" + t("agents.diagnostics") + " | font=Menlo sfimage=exclamationmark.triangle")
        lines.extend("----⚠ " + clean(error)[:240] for error in errors)
    lines += [t("menu.stats") + " | sfimage=chart.bar.fill",
              item("menu.stats_today", "stats", "calendar", color="systemPurple")]
    native_ids = set()
    if legacy_profile(config):
        native_ids = {store["id"] for store in claude_stores(config)
                      if Path(store["root"]).expanduser() == core.CLAUDE_ROOT}
        output = StringIO()
        with redirect_stdout(output):
            legacy_render._print_usage_lines()
        has_other_quota = any(isinstance(entry, dict) for summaries in source_info.values() for entry in summaries)
        for line in output.getvalue().splitlines():
            lines.append("--Claude Code · " + line[2:] if has_other_quota else line)
    quotas = []
    for provider, summaries in source_info.items():
        for summary in summaries:
            if isinstance(summary, dict):
                minutes = summary["window_minutes"]
                if summary.get("calendar_month") is True:
                    period = t("menu.usage_month")
                elif minutes % 1440 == 0:
                    period = t("age.days", n=minutes // 1440)
                elif minutes % 60 == 0:
                    period = t("age.hours", n=minutes // 60)
                else:
                    period = t("age.minutes", n=minutes)
                names = [provider]
                if summary["store_id"] != "default":
                    names.append(summary["store_id"])
                if summary["limit_id"].casefold() != provider.casefold():
                    names.append(summary["limit_id"])
                names.append(period)
                quotas.append((" · ".join(map(clean, names)), summary))
                continue
            store_id, _, detail = summary.partition(" · ")
            if provider == "Claude Code" and detail.startswith(("5-hour usage ", "weekly usage ")):
                if store_id in native_ids or config.get("usage_monitor") == "off":
                    continue
            lines.append("--" + clean(provider) + " · " + clean(summary) + " | font=Menlo")
    width = max((len(label) for label, _ in quotas), default=0)
    for label, quota in quotas:
        until = legacy_render._format_until(quota["resets_at"] - now, lang())
        bar = legacy_render._usage_row(label, width, quota["used_percent"], until)
        if quota.get("show_remaining") is True:
            bar += " · " + t("menu.quota_remaining", pct=100 - quota["used_percent"])
        lines.append("--" + legacy_render._dim(bar) + " | font=Menlo ansi=true sfimage=chart.line.uptrend.xyaxis")
    return lines
