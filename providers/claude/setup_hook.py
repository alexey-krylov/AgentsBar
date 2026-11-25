#!/usr/bin/python3
"""Install the event recorder in one Claude Code store; reuse existing ClaudeAgentsBar hooks."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import shlex
import shutil
import tempfile

from compatibility import NATIVE_EVENTS, notifier, notify_args
from hook import STATES


def recorder(command, store, state, legacy=True):
    """Recognize the exact command shapes used by this and the legacy installer."""
    if not isinstance(command, str):
        return False
    try:
        args = shlex.split(command)
    except ValueError:
        return False
    own = Path(__file__).resolve().with_name("hook.py")
    if args == ["/usr/bin/python3", str(own), "--root", str(store)]:
        return True
    if not legacy or store != (Path.home() / ".claude").resolve() or len(args) != 2:
        return False
    old = str(Path.home() / ".claude/hooks/agent-state.sh")
    path = args[0].replace("${HOME}", str(Path.home())).replace("$HOME", str(Path.home()))
    return path == old and args[1] == state and Path(old).is_file()


def update_statusline(config, store, remove):
    """Wrap the existing command in place and unwrap only our own exact registration."""
    base = ["/usr/bin/python3", str(Path(__file__).resolve().with_name("statusline.py")), "--root", str(store)]
    if "statusLine" not in config:
        if remove:
            return False
        config["statusLine"] = {"type": "command", "command": shlex.join(base)}
        return True
    line = config["statusLine"]
    if not isinstance(line, dict) or line.get("type") != "command" or not isinstance(line.get("command"), str):
        # Preserve unknown Claude settings, including an explicitly disabled status line.
        return False
    command = line["command"]
    try:
        args = shlex.split(command)
    except ValueError:
        args = []
    if command == shlex.join(base):
        if remove:
            del config["statusLine"]
        return remove
    if (len(args) == len(base) + 2 and args[:-2] == base and args[-2] == "--forward"
            and command == shlex.join(args)):
        if remove:
            line["command"] = args[-1]
        return remove
    if remove:
        return False
    line["command"] = shlex.join(base + ["--forward", command])
    return True


def update_hooks(config, store, remove, notifications):
    hooks = config.setdefault("hooks", {})
    command = " ".join(shlex.quote(x) for x in ("/usr/bin/python3", str(Path(__file__).resolve().with_name("hook.py")),
                                                 "--root", str(store)))
    changed = False
    for kind, state in STATES.items():
        if remove:
            if kind not in hooks:
                continue
            original = hooks[kind]
            remaining = []
            for group in original:
                handlers = group.get("hooks", [])
                kept = [h for h in handlers if not (h.get("type") == "command" and
                        (recorder(h.get("command"), store, state, legacy=False) or
                         (kind in NATIVE_EVENTS and notifier(h.get("command"), store, kind, include_legacy=False))))]
                if len(kept) == len(handlers):
                    remaining.append(group)
                else:
                    changed = True
                    if kept:
                        remaining.append(dict(group, hooks=kept))
            if remaining:
                hooks[kind] = remaining
            elif original:
                del hooks[kind]
            continue
        groups = hooks.setdefault(kind, [])
        handlers = [handler for group in groups if group.get("matcher", "") in ("", "*")
                    for handler in group.get("hooks", []) if handler.get("type") == "command"]
        if not any(recorder(h.get("command"), store, state) for h in handlers):
            groups.append({"hooks": [{"type": "command", "command": command}]})
            changed = True
        if notifications and kind in NATIVE_EVENTS:
            native = [h for h in handlers if notifier(h.get("command"), store, kind)]
            external = [h for h in native if not notifier(h.get("command"), store, kind, include_legacy=False)]
            if external:
                # The legacy plugin may have been installed after Agents Bar.
                # Keep its existing notifier and relinquish our registration.
                for group in list(groups):
                    remaining = [h for h in group.get("hooks", []) if not (
                        h.get("type") == "command" and notifier(h.get("command"), store, kind, include_legacy=False))]
                    if len(remaining) != len(group.get("hooks", [])):
                        changed = True
                        if remaining:
                            group["hooks"] = remaining
                        else:
                            groups.remove(group)
            elif not native:
                groups.append({"hooks": [{"type": "command", "command": shlex.join(notify_args(store, kind)), "async": True}]})
                changed = True
    return changed


def install(store, remove=False, notifications=False, statusline_only=False):
    if remove and not (store / "settings.json").exists():
        return False
    store.mkdir(parents=True, exist_ok=True)
    settings = store / "settings.json"
    if settings.is_symlink():
        settings = settings.resolve(strict=True)
    try:
        config = json.loads(settings.read_text())
    except FileNotFoundError:
        config = {}
    changed = update_statusline(config, store, remove)
    if not statusline_only:
        changed = update_hooks(config, store, remove, notifications) or changed
    if not changed:
        return False
    with tempfile.NamedTemporaryFile("w", dir=settings.parent, delete=False) as out:
        path = Path(out.name)
        try:
            json.dump(config, out, indent=2, ensure_ascii=False)
            out.write("\n")
            out.flush()
            if settings.exists():
                backup = settings.with_name(settings.name + ".bak." + datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
                shutil.copy2(settings, backup)
                shutil.copymode(settings, path)
            path.replace(settings)
        finally:
            path.unlink(missing_ok=True)
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude"))
    parser.add_argument("--notifications", action="store_true", help="Register native Stop and permission notifications.")
    parser.add_argument("--remove", action="store_true", help="Remove only this copy's recorder commands.")
    parser.add_argument("--statusline-only", action="store_true", help="Update just the Claude status line integration.")
    args = parser.parse_args()
    changed = install(args.root.expanduser().resolve(), remove=args.remove, notifications=args.notifications,
                      statusline_only=args.statusline_only)
    print("Claude hook settings updated." if changed else "Claude hook settings already match.")
