"""Render one provider-neutral session and its SwiftBar submenu."""

from datetime import datetime
import math
import os

from .runtime import core, render
from .families import summary
from .model_icons import model_icon
from .i18n import lang, t
from .menu import ICONS, TAGS, action_params, clean, quoted
from .notification_icons import menu_image


RESET = core._ANSI_RESET
WORKING, WAITING = core._ANSI_WORKING, core._ANSI_WAITING
FRESH, ACK, STALE = core._ANSI_FRESH, core._ANSI_ACK, core._ANSI_STALE
DIM, WORKTREE = core._ANSI_DIM, core._ANSI_FRESH_BAR
COLORS = tuple(group.color for group in core.RenderGroup)
DOTS = ("#ffcc00", "#34c759", "#0a84ff", "old")
NAVIGATION = ("open", "raise_terminal", "resume_terminal")
PASSIVE_ACTIONS = {"copy", "provider-remind", "provider-reveal_file", "provider-reveal_folder",
                   "provider-reveal_project", "folder-cwd", "folder-project"}
ACTION_LABELS = {
    "open": "row.open_session",
    "raise_terminal": "row.raise_terminal",
    "resume_terminal": "row.resume_terminal",
    "reveal_file": "menu.reveal_in_finder",
    "reveal_project": "menu.reveal_in_finder",
    "reveal_folder": "row.reveal_folder",
}
UNAVAILABLE = {
    "Source unavailable": "row.unavailable", "Session unavailable": "row.session_unavailable",
    "Source disabled": "row.source_disabled", "Session no longer present": "row.session_missing",
}
CLIENT_NAMES = {"vscode": "VS Code", "vscodium": "VSCodium", "cursor": "Cursor", "terminal": "CLI"}


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return value if math.isfinite(value) else None
    except OverflowError:
        return None


def age(seconds, bookmark=False):
    seconds = max(0, int(seconds))
    if bookmark:
        return render._humanize_bookmark_age(seconds, lang())
    return core._humanize_age(seconds, lang())


def shorten(text, limit):
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def context(row, config):
    used = number(row.get("context_used"))
    total = number(row.get("context_window_tokens"))
    if total is None or total < 1:
        return "", ""
    threshold = number(row.get("context_warning_threshold", config.get("context_warning_threshold", 80)))
    remaining = number(row.get("context_remaining_percent"))
    if remaining is not None and 0 <= remaining <= 100:
        left = f"{round(remaining)}%"
        counts = f"{round(total / 1000)}k"
        if used is not None and used >= 0:
            counts = f"{round(used / 1000)}k/{counts}"
        warning = core._format_context_warning(100 - remaining, 100, threshold) if threshold is not None else ""
        return f"{left} — {counts}", warning
    if used is None or used < 0:
        return "", ""
    warning = core._format_context_warning(used, total, threshold) if threshold is not None else ""
    return core._format_context_left(used, total), warning


def unavailable_label(row):
    reason = row.get("unavailable")
    return t(UNAVAILABLE.get(reason, "row.unavailable") if isinstance(reason, str) else "row.unavailable")


def status_age(row, mark, now):
    """Use one clock for the visible age and ordering within a status."""
    if row["phase"] in ("working", "waiting"):
        since = number(row.get("state_since"))
        if since is None:
            duration = number(row.get("state_duration_sec"))
            if duration is not None:
                return duration
            since = number(row.get("event_at"))
    else:
        since = number(row.get("completed_at"))
    if since is None:
        since = number(row.get("last_activity_at"))
    if row["phase"] == "idle":
        times = [value for value in (since, number(mark.get("ack")), number(row.get("acknowledged_at")))
                 if value is not None and value > 0]
        since = max(times, default=since)
    return now - since if since is not None else None


def right_label(row, rank, now, mark, bookmarked_view):
    if bookmarked_view:
        pinned = number(mark.get("bookmarked_at"))
        return age(now - pinned, bookmark=True) if pinned and pinned > 0 else ""
    phase = row["phase"]
    if row.get("unavailable"):
        return STALE + unavailable_label(row) + RESET
    if phase == "unknown":
        return STALE + t("row.unknown") + RESET
    active = phase in ("working", "waiting")
    duration = status_age(row, mark, now)
    if duration is None:
        return STALE + t("row.unknown") + RESET
    label = age(duration)
    if phase == "waiting":
        return WAITING + t("label.blocked", duration=label) + RESET
    color = WORKING if active else {1: FRESH, 2: ACK}.get(rank, STALE)
    return color + label + RESET


def leaf(lines, indent, label, icon, action="", token="", style="", checked=None):
    """One menu item. Only the action name and opaque key reach the dispatcher."""
    if label.startswith("-"):
        label = "−" + label[1:]
    parts = []
    if action:
        parts.append(action_params(action, token, refresh=action not in PASSIVE_ACTIONS))
    if style:
        parts.append(style)
    if checked is not None:
        parts.append("checked=true" if checked else "checked=false")
    if icon:
        parts.append("sfimage=" + icon)
    lines.append(f"{indent}{label} | {' '.join(parts)}")


def passive(lines, indent, label, icon):
    if label:
        leaf(lines, indent, DIM + clean(label) + RESET, icon, style="font=Menlo ansi=true")


def session_actions(lines, prefix, token, row, mark, rank, primary):
    available = row["actions"]
    labels = row.get("action_labels")
    labels = labels if isinstance(labels, dict) else {}
    if "remind" in available:
        leaf(lines, prefix, t("menu.remind_session"), "speaker.wave.2.fill", "provider-remind", token, "sfcolor=systemBlue")
    elif "remind" in labels and not row.get("unavailable"):
        passive(lines, prefix, t("menu.remind_session"), "speaker.wave.2.fill")
    if rank == 1 and not row.get("unavailable"):
        leaf(lines, prefix, t("menu.mark_read"), "checkmark.circle.fill", "ack", token, "sfcolor=systemBlue")
    leaf(lines, prefix, t("menu.forget_session"), "eraser.fill", "hide", token, "sfcolor=systemOrange")
    pinned = bool(mark.get("bookmarked"))
    leaf(lines, prefix, t("menu.bookmark"), "bookmark.fill", "unpin" if pinned else "pin", token,
         "sfcolor=systemYellow", pinned)
    leaf(lines, prefix, t("menu.session"), "doc.badge.gearshape")
    nested = prefix + "--"
    for action in available:
        if action == primary or action in {"remind", "delete"}:
            continue
        if action == "reveal_project":
            project_line = row.get("project") and row.get("git_branch")
            same_folder = row.get("cwd") and row.get("project_dir", row["cwd"]) == row["cwd"]
            if project_line or (same_folder and not row.get("git_branch")):
                continue
        # A folder capability referring to the checkout is also carried by the
        # corresponding metadata row. A storage folder belongs under Session.
        if action == "reveal_folder" and row.get("folder_action_target") == "cwd" and row.get("cwd"):
            if not row.get("git_branch") or row.get("is_worktree") or row.get("project"):
                continue
        default = t(ACTION_LABELS[action]) if action in ACTION_LABELS else action.replace("_", " ").capitalize()
        label = clean(labels.get(action) or default).lstrip("-") or default
        icon = {"reveal_file": "doc.text.magnifyingglass", "reveal_folder": "folder",
                "raise_terminal": "terminal", "resume_terminal": "terminal"}.get(action, "arrow.up.forward.app")
        leaf(lines, nested, label, icon, "provider-" + action, token, "sfcolor=systemGray")
    leaf(lines, nested, t("menu.copy_session_id"), "doc.on.doc", "copy", token, "sfcolor=systemGray")
    if "delete" in available:
        leaf(lines, nested, t("menu.delete_session"), "trash.fill", "provider-delete", token, "sfcolor=systemRed")
    leaf(lines, prefix, t("menu.tags"), "tag")
    for tag in TAGS:
        selected = mark.get("tag") == tag
        leaf(lines, nested, core.TAG_GLYPH[tag] + " " + t("tag." + tag), "",
             "tag-none" if selected else "tag-" + tag, token, "ansi=true", selected)


def location_lines(lines, prefix, token, row, collision):
    cwd = row.get("cwd")
    checkout = cwd and os.path.isabs(cwd) and not row.get("unavailable")
    cwd_action = "folder-cwd" if checkout else ""
    branch = clean(row.get("git_branch") or "")
    if not branch:
        if cwd:
            if "reveal_project" in row["actions"] and row.get("project_dir", cwd) == cwd:
                cwd_action = "provider-reveal_project"
            leaf(lines, prefix, clean(cwd), "folder.fill", cwd_action, token, "font=Menlo color=#999999")
        return
    project = clean(row.get("project") or "")
    project_dir = row.get("project_dir") or cwd
    if project:
        project_action = ""
        if "reveal_project" in row["actions"]:
            project_action = "provider-reveal_project"
        elif isinstance(project_dir, str) and os.path.isabs(project_dir) and not row.get("unavailable"):
            project_action = "folder-project" if row.get("project_dir") else cwd_action
        leaf(lines, prefix, project, "folder", project_action, token, "font=Menlo color=#999999")
    if collision or row.get("is_worktree"):
        color = "#cc0000" if collision else "#1f7a1f"
        leaf(lines, prefix, branch, "arrow.triangle.branch", cwd_action if row.get("is_worktree") else "",
             token, "font=Menlo color=" + color)
    else:
        passive(lines, prefix, branch, "arrow.triangle.branch")


def client_of(row):
    client = row.get("display_client")
    return client if isinstance(client, str) and client else row.get("client") or ""


def session_lines(item, indent, providers, config, collisions, now, bookmarked_view=False, logos=False, branch="",
                  descendants=(), child_lines=()):
    rank, token, row, mark = item
    key = row["key"]
    provider = providers.get(key["provider_id"])
    name = provider.name if provider else key["provider_id"]
    badge = (provider.short_name if config.get("text_badges") else provider.icon) if provider else name
    group = clean(row.get("group") or "") if config.get("grouping", "inline") == "inline" else ""
    context_label, warning = context(row, config)
    cwd = row.get("cwd")
    collision = rank == 0 and bool(cwd) and os.path.normpath(cwd) in collisions
    primary = next((action for action in NAVIGATION if action in row["actions"]), None)

    extra = tuple(map(str, config.get("extra_providers", ())))
    logo = menu_image(key["provider_id"], client_of(row), extra)
    image = ""
    hooch = key["provider_id"] == "hooch" and config.get("show_provider", True)
    unknown = row["phase"] == "unknown" or row.get("unavailable")
    if (logos or hooch) and not config.get("text_badges"):
        dot = "" if bookmarked_view else ("unknown" if unknown else DOTS[rank])
        vendor = model_icon(row.get("model")) if hooch else None
        if vendor:
            image = menu_image("hooch", client_of(row), extra, dot, vendor)
        if not image and logo:
            image = logo if bookmarked_view else menu_image(key["provider_id"], client_of(row), extra, dot)
    markers = [] if bookmarked_view or image else ["(?)" if unknown else ICONS[rank]]
    if row.get("client") == "terminal":
        markers.append(STALE + "❯" + RESET)
    if mark.get("tag") in core.TAG_GLYPH:
        markers.append(core.TAG_GLYPH[mark["tag"]])
    title_max = number(config.get("title_max", 60)) or 60
    title = shorten(clean(row.get("title") or key["native_id"]), max(1, int(title_max)))
    if group:
        title = STALE + render._shorten_group(group) + " · " + RESET + title
    if row.get("is_worker") and not branch:
        markers.append("↳")
    if (branch or row.get("is_worker")) and row.get("executor"):
        title = STALE + clean(row["executor"]) + " · " + RESET + title
    markers.append(title)
    segments = [" ".join(markers)]
    if row.get("is_worktree"):
        segments.append((WAITING if collision else WORKTREE) + "ⓦ" + RESET)
    elif collision:
        segments.append(WAITING + "⎇" + RESET)
    native = row.get("worker_details", [])
    workers = [*descendants, *native]
    if workers:
        segments.append(summary(workers))
    elif row.get("subagents"):
        segments.append(t("row.subagent_badge", n=row["subagents"]))
    if row["phase"] == "waiting" and not bookmarked_view:
        segments.append("❓")
    if warning:
        segments.append(warning)
    status = right_label(row, rank, now, mark, bookmarked_view)
    if status:
        segments.append(status)
    lines = []
    text = branch + " · ".join(segments)
    style = "font=Menlo ansi=true"
    if image:
        # A fixed-size image keeps glyph widths from shifting titles; explicit size stops SwiftBar shrinking it.
        style += " image=" + image + ("" if bookmarked_view else " width=30 height=16")
    elif logos:
        style += " badge=" + quoted(badge)
    # SwiftBar 2.1.1 drops an inline image when it recolours a `color=` row on hover.
    if not bookmarked_view and not image:
        style += " color=" + COLORS[rank]
    elif not primary:
        # SwiftBar disables an item with neither an action nor `color=`, and a disabled row cannot open its submenu.
        style += " shell=/usr/bin/true terminal=false refresh=false"
    leaf(lines, indent, text, "", "provider-" + primary if primary else "", token, style)

    prefix = indent + "--"
    if workers:
        if primary:
            leaf(lines, prefix, t(ACTION_LABELS[primary]), "arrow.up.forward", "provider-" + primary, token)
        passive(lines, prefix, t("row.workers", n=len(workers)), "person.2")
        lines.extend(child_lines)
        for worker in sorted(native, key=lambda w: w["phase"] != "working"):
            icon = {"working": "circle.fill", "idle": "checkmark.circle"}.get(worker["phase"], "questionmark.circle")
            passive(lines, prefix, shorten(clean(worker["title"]), int(title_max)), icon)
        lines.append(prefix + "---")
    session_actions(lines, prefix, token, row, mark, rank, primary)
    client = client_of(row)
    source = " · ".join(clean(v) for v in (name, CLIENT_NAMES.get(client, client), row.get("executor")) if v)
    if logo and source:
        leaf(lines, prefix, DIM + source + RESET, "", style="font=Menlo ansi=true image=" + logo)
    else:
        passive(lines, prefix, source, "square.stack.3d.up")
    if group:
        passive(lines, prefix, group, "tray.full")
    location_lines(lines, prefix, token, row, collision)
    if row.get("model_badge", config.get("model_badge", True)):
        passive(lines, prefix, row.get("model"), "cpu")
    passive(lines, prefix, context_label, "gauge.medium")
    if bookmarked_view and row.get("unavailable"):
        passive(lines, prefix, unavailable_label(row), "exclamationmark.circle")
    observed = number(row.get("observed"))
    if row.get("unavailable") and observed is not None:
        try:
            when = datetime.fromtimestamp(observed).strftime("%Y-%m-%d %H:%M:%S")
            passive(lines, prefix, t("row.last_seen", when=when), "clock")
        except (OverflowError, OSError, ValueError):
            pass
    return lines
