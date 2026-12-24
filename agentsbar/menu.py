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
ICONS = ("🟡", "🟢", "🔵", "○")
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
    from .rows import session_lines, status_age
    from .footer import footer_lines
    from .services import effective_options

    show_provider = prefs.get("show_provider", str(int(config.get("show_provider", True)))) == "1"
    config = dict(config, grouping=effective_options(config, prefs)["grouping"], show_provider=show_provider)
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
    def order(item):
        rank, token, row, mark = item
        elapsed = status_age(row, mark, now)
        return rank, elapsed if elapsed is not None else float("inf"), token

    items.sort(key=order)
    options = config.get("providers", {}).get("hooch", {})
    separate = options.get("separate_worker_count", True)

    def worker(item):
        return separate and item[2]["key"]["provider_id"] == "hooch" and item[2].get("is_worker")

    counts = Counter(i[0] for i in items if not worker(i))
    active_workers = sum(1 for i in items if i[0] == 0 and worker(i))
    compact = prefs.get("compact", str(int(config["compact"]))) == "1"
    title = presentation.menubar_title({g: counts[g.order] for g in core.RenderGroup}, compact, active_workers)
    lines = [title, "---"]
    logos = show_provider and len({i[2]["key"]["provider_id"] for i in items + bookmarks}) > 1
    cwd_counts = Counter(os.path.normpath(i[2]["cwd"]) for i in items if i[0] == 0 and i[2].get("cwd"))
    collisions = {cwd for cwd, count in cwd_counts.items() if count > 1}
    if not items:
        duration = core._humanize_age(config["window_sec"], lang())
        lines.append(presentation._dim(t("menu.no_sessions", duration=duration)) + " | " + presentation.PASSIVE)

    mode = config["grouping"]

    def show_family(rank, tree, indent=""):
        parent = tree[0][0]
        children = tree[1:]
        root = parent[2]
        fold = mode == "submenu" or (mode == "inline" and root["key"]["provider_id"] == "hooch"
                                     and rank > 0 and options.get("collapse_finished", False))
        nested = []
        if fold:
            children.sort(key=lambda pair: pair[0][2]["phase"] != "waiting")
        for child, branch in children:
            nested.extend(session_lines(child, indent + ("--" if fold else ""), providers, config,
                                        collisions, now, logos=logos, branch="" if fold else branch))
        lines.extend(session_lines(parent, indent, providers, config, collisions, now, logos=logos,
                                   descendants=[child[2] for child, _ in children] if fold else [],
                                   child_lines=nested if fold else []))
        if not fold:
            lines.extend(nested)

    groups = {}
    ungrouped = []
    trees = families(items) if mode != "flat" else [(item[0], [(item, "")]) for item in items]
    for rank, tree in trees:
        row = tree[0][0][2]
        if mode == "submenu" and row.get("group"):
            key = (row["key"]["provider_id"], row["key"]["store_id"], row.get("group_id") or row["group"])
            if key not in groups:
                groups[key] = (row, [])
            groups[key][1].append((rank, tree))
        else:
            ungrouped.append((rank, tree))

    def sidebar_position(group):
        order = group[0].get("group_order")
        return len(groups) if order is None else order

    for header, members in sorted(groups.values(), key=sidebar_position):
        label = clean(header["group"])
        by_rank = Counter(rank for rank, _ in members)
        counters = " ".join(ICONS[n] + (str(by_rank[n]) if by_rank[n] > 1 else "") for n in sorted(by_rank))
        lines.append(counters + " · " + label + " | shell=/usr/bin/true terminal=false refresh=false font=Menlo")
        for rank, tree in members:
            show_family(rank, tree, "--")
    if groups and ungrouped:
        lines.append("---")
    previous = None
    for rank, tree in ungrouped:
        if previous is not None and previous != rank:
            lines.append("---")
        show_family(rank, tree)
        previous = rank

    lines += ["---", t("menu.refresh") + " | refresh=true sfimage=arrow.clockwise"]
    if bookmarks:
        lines.append(t("menu.bookmarks") + " | font=Menlo sfimage=bookmark.fill")
        for item in sorted(bookmarks, key=lambda i: (i[0], -(i[2].get("last_activity_at") or 0), i[1])):
            lines.extend(session_lines(item, "--", providers, config, collisions, now, bookmarked_view=True, logos=logos))
    lines.extend(footer_lines(items, config, now, prefs, source_info, errors))
    return lines, items
