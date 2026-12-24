"""Pure SwiftBar formatting. Pass only encoded keys and action IDs to the dispatcher."""

from collections import Counter
import os
import unicodedata

from .runtime import core, render as presentation
from .i18n import t, lang

from .families import families
from .protocol import ROOT
from .state import completion_id


ENTRY = ROOT / "agents-bar.5s.py"
ICONS = ("🟡", "🟢", "🔵", "⚪")
TAGS = ("red", "orange", "yellow", "green", "blue", "purple", "white")


def clean(value):
    # SwiftBar interprets a pipe as the start of attributes and unescapes backslashes.
    # Python 3.9 knows Unicode 13, so newer emoji are unassigned (Cn) there; keep them.
    return " ".join("".join(c if c.isprintable() or unicodedata.category(c) == "Cn" else " " for c in str(value)).replace("|", "¦").replace("\\", "＼").split())


def quoted(value):
    return '"' + clean(value).replace('"', "″") + '"'


def action_params(action, token="", refresh=True):
    params = f"shell={quoted(ENTRY)} param1=act param2={action}"
    if token:
        params += f" param3={token}"
    return params + " terminal=false refresh=" + ("true" if refresh else "false")


def group(row, mark, now, config):
    if row["phase"] in {"working", "waiting"}:
        return 0
    if row["phase"] == "unknown":
        return 3
    event = row.get("completed_at")
    last = event or row.get("last_activity_at") or 0
    click = mark.get("ack", 0)
    recorded_event = mark.get("ack_event")
    if event is not None and recorded_event:
        applies = recorded_event == completion_id(row)
    else:
        applies = click > last
    external = row.get("acknowledged_at") or 0
    if external > last and (not applies or external > click):
        click, applies = external, True
    if click > 0 and applies:
        acknowledged = click
    else:
        acknowledged = last + (config["fresh_sec"] if event is not None else 0)
        if event is not None and now < acknowledged:
            return 1
    return 2 if now < acknowledged + config["ack_sec"] else 3


def render(rows, recent, marks, providers, config, now, prefs, errors, source_info):
    from .rows import session_lines
    from .footer import footer_lines
    from .services import effective_options

    config = dict(config, grouping=effective_options(config, prefs)["grouping"])
    items = []
    bookmarks = []
    for token, row in rows.items():
        mark = marks.get(token, {})
        item = (group(row, mark, now, config), token, row, mark)
        if mark.get("bookmarked"):
            bookmarks.append(item)
        key = row["key"]
        cutoff = max(mark.get("hidden", 0), int(prefs.get("dismiss", 0)),
                     int(prefs.get("dismiss." + key["provider_id"] + "." + key["store_id"], 0)))
        shown = token in recent and (not cutoff or (row.get("last_activity_at") or 0) > cutoff)
        if shown and (not config.get("hide_archived_sessions", True) or not row.get("archived") or mark.get("tag") or mark.get("bookmarked")):
            items.append(item)
    items.sort(key=lambda item: (item[0], -(item[2].get("last_activity_at") or 0), item[1]))
    options = config.get("providers", {}).get("hooch", {})
    separate = options.get("separate_worker_count", True)

    def worker(item):
        return separate and item[2]["key"]["provider_id"] == "hooch" and item[2].get("is_worker")

    counts = Counter(i[0] for i in items if not worker(i))
    active_workers = sum(1 for i in items if i[0] == 0 and worker(i))
    compact = prefs.get("compact", str(int(config["compact"]))) == "1"
    title = presentation.menubar_title({g: counts[g.order] for g in core.RenderGroup}, compact, active_workers)
    lines = [title, "---"]
    show_provider = prefs.get("show_provider", str(int(config.get("show_provider", True)))) == "1"
    logos = show_provider and len({i[2]["key"]["provider_id"] for i in items + bookmarks}) > 1
    cwd_counts = Counter(os.path.normpath(i[2]["cwd"]) for i in items if i[0] == 0 and i[2].get("cwd"))
    collisions = {cwd for cwd, count in cwd_counts.items() if count > 1}
    if not items:
        duration = core._humanize_age(config["window_sec"], lang())
        lines.append(presentation._dim(t("menu.no_sessions", duration=duration)) + " | " + presentation.PASSIVE)

    def flat(members):
        previous = None
        for rank, tree in families(members):
            if previous is not None and previous != rank:
                lines.append("---")
            root = tree[0][0][2]
            fold = (root["key"]["provider_id"] == "hooch" and rank > 0
                    and options.get("collapse_finished", False))
            for item, branch in tree:
                indent = "--" if fold and branch else ""
                lines.extend(session_lines(item, indent, providers, config, collisions, now, logos=logos, branch=branch))
            previous = rank

    if config["grouping"] == "submenu":
        groups = {}
        ungrouped = []
        for item in items:
            row = item[2]
            if row.get("group"):
                key = (row["key"]["provider_id"], row["key"]["store_id"], clean(row["group"]))
                groups.setdefault(key, []).append(item)
            else:
                ungrouped.append(item)
        def sidebar_position(pair):
            order = pair[1][0][2].get("group_order")
            return len(groups) if order is None else order

        for (_, _, label), members in sorted(groups.items(), key=sidebar_position):
            by_rank = Counter(i[0] for i in members)
            counters = " ".join(ICONS[n] + (str(by_rank[n]) if by_rank[n] > 1 else "") for n in sorted(by_rank))
            lines.append(counters + " · " + label + " | shell=/usr/bin/true terminal=false refresh=false font=Menlo")
            for item in members:
                lines.extend(session_lines(item, "--", providers, config, collisions, now, logos=logos))
        if groups and ungrouped:
            lines.append("---")
        flat(ungrouped)
    else:
        flat(items)

    lines += ["---", t("menu.refresh") + " | refresh=true sfimage=arrow.clockwise"]
    if bookmarks:
        lines.append(t("menu.bookmarks") + " | font=Menlo sfimage=bookmark.fill")
        for item in sorted(bookmarks, key=lambda i: (i[0], -(i[2].get("last_activity_at") or 0), i[1])):
            lines.extend(session_lines(item, "--", providers, config, collisions, now, bookmarked_view=True, logos=logos))
    lines.extend(footer_lines(items, config, now, prefs, source_info, errors))
    return lines, items
