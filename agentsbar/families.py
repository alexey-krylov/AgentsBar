"""Arrange visible provider sessions without changing their identities or notification ranks."""

from collections import defaultdict


def families(items):
    """Return trees ordered by their most urgent member, preserving the existing sort on ties."""
    lookup = {}
    for _, token, row, _ in items:
        key = row["key"]
        lookup[key["provider_id"], key["store_id"], key["native_id"]] = token

    children = defaultdict(list)
    roots = []
    for item in items:
        row = item[2]
        key = row["key"]
        parent = lookup.get((key["provider_id"], key["store_id"], row.get("parent_native_id")))
        if parent is None:
            roots.append(item)
        else:
            children[parent].append(item)

    positions = {item[1]: i for i, item in enumerate(items)}
    visited = set()
    groups = []
    # A malformed cycle has no root. The second pass still shows each member once.
    for root in roots + items:
        if root[1] in visited:
            continue
        tree = []
        stack = [(root, "", "")]
        while stack:
            item, prefix, branch = stack.pop()
            token = item[1]
            if token in visited:
                continue
            visited.add(token)
            tree.append((item, prefix + branch))
            if branch:
                prefix = (prefix + ("│  " if branch == "├─ " else "   "))[-36:]
            for i, child in enumerate(reversed(children.get(token, ()))):
                stack.append((child, prefix, "└─ " if i == 0 else "├─ "))
        rank = min(item[0] for item, _ in tree)
        waiting = len(tree) > 1 and any(item[2]["phase"] == "waiting" for item, _ in tree)
        # Promote a family for a higher priority child, not for routine worker activity.
        position = positions[root[1]] if root[0] == rank else min(positions[item[1]] for item, _ in tree)
        groups.append(((rank, not waiting, position), tree))
    return [(key[0], tree) for key, tree in sorted(groups, key=lambda group: group[0])]


def summary(rows):
    """Count running, waiting and failed descendants independently of the parent's status."""
    active = sum(row["phase"] in ("working", "waiting") for row in rows)
    waiting = sum(row["phase"] == "waiting" for row in rows)
    failed = sum(row.get("failed") is True for row in rows)
    label = f"↳{active}/{len(rows)}" if active else f"↳{len(rows)}"
    if waiting:
        label += f" ❓{waiting}"
    if failed:
        label += f" ⚠{failed}"
    return label
