"""Install, remove and inspect the SwiftBar plugin and its source integrations."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from .app import settings
from .protocol import ROOT, discover, snapshot
from .runtime import usage_monitor


PLUGIN = ROOT / "agents-bar.5s.py"
HOOK_SETUP = ROOT / "providers/claude/setup_hook.py"
RECEIPT = "installation.json"


def app_home():
    return Path(os.environ.get("AGENTS_BAR_HOME", "~/Library/Application Support/AgentsBar")).expanduser().resolve()


def swiftbar_app():
    return next((app for app in (Path("/Applications/SwiftBar.app"), Path.home() / "Applications/SwiftBar.app")
                 if app.is_dir()), None)


def plugin_directory(explicit):
    value = explicit or os.environ.get("SWIFTBAR_PLUGINS_DIR")
    if not value:
        result = subprocess.run(["/usr/bin/defaults", "read", "com.ameba.SwiftBar", "PluginDirectory"],
                                capture_output=True, text=True)
        value = result.stdout.strip() if result.returncode == 0 else ""
    return Path(value or "~/SwiftBar").expanduser().resolve()


def claude_profiles(config):
    source = config["providers"].get("claude", {})
    if source.get("enabled") is False:
        return {}
    stores = source.get("stores", [{"id": "default", "root": os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude"}])
    profiles = {}
    for store in stores:
        name, path = store["id"], store["root"]
        if not isinstance(name, str) or not name or not isinstance(path, str) or not path:
            raise ValueError("Each Claude store needs a nonempty id and root.")
        root = Path(path).expanduser()
        if not root.is_absolute() or name in profiles or root.resolve() in profiles.values():
            raise ValueError("Claude stores need unique ids and distinct absolute roots.")
        profiles[name] = root.resolve()
    return profiles


def check_link(link):
    if not os.path.lexists(link):
        return False
    if link.is_symlink() and link.resolve() == PLUGIN:
        return True
    raise ValueError(f"Another file owns {link}. Select its existing installation or another plugin directory.")


def check_settings(root):
    """Validate each edited branch before making changes to any store."""
    if root.exists() and not root.is_dir():
        raise ValueError(f"Claude profile is not a directory: {root}")
    path = root / "settings.json"
    if not path.exists():
        if path.is_symlink():
            raise ValueError(f"Dangling settings symlink: {path}")
        return
    config = json.loads(path.read_bytes())
    if not isinstance(config, dict) or not isinstance(config.get("hooks", {}), dict):
        raise ValueError(f"Invalid hooks in {path}")
    for event in ("UserPromptSubmit", "PreToolUse", "PostToolUse", "PermissionRequest", "Notification", "Stop", "SubagentStop"):
        groups = config.get("hooks", {}).get(event, [])
        if not isinstance(groups, list) or not all(
            isinstance(g, dict) and isinstance(g.get("hooks", []), list)
            and all(isinstance(h, dict) for h in g.get("hooks", [])) for g in groups
        ):
            raise ValueError(f"Invalid {event} hook groups in {path}")


def run_hook(root, remove, notifications):
    command = [sys.executable, str(HOOK_SETUP), "--root", str(root)]
    if remove:
        command.append("--remove")
    if notifications:
        command.append("--notifications")
    subprocess.run(command, check=True)


@contextmanager
def installation_lock(directory):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "installation.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def previous(directory):
    file = directory / RECEIPT
    if not file.exists():
        return set(), set()
    receipt = json.loads(file.read_bytes())
    if receipt.get("checkout") != str(ROOT):
        raise ValueError(f"Another checkout owns the installation recorded in {file}")
    links = {Path(p) for p in receipt["links"]}
    profiles = {Path(p) for p in receipt["claude_roots"]}
    if not all(p.is_absolute() and p.name == PLUGIN.name for p in links) or not all(p.is_absolute() for p in profiles):
        raise ValueError(f"Invalid installation receipt: {file}")
    return links, profiles


def save_receipt(directory, links, profiles):
    contents = dict(checkout=str(ROOT), links=sorted(map(str, links)), claude_roots=sorted(map(str, profiles)))
    with tempfile.NamedTemporaryFile("w", dir=directory, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(contents, handle, indent=2)
            handle.write("\n")
            handle.flush()
            temporary.replace(directory / RECEIPT)
        finally:
            temporary.unlink(missing_ok=True)


def change_installation(args, config, directory):
    removing = args.command == "teardown"
    with installation_lock(directory):
        old_links, old_profiles = previous(directory)
        if removing and old_links and not args.plugins_dir and not os.environ.get("SWIFTBAR_PLUGINS_DIR"):
            links = old_links
        else:
            link = plugin_directory(args.plugins_dir) / PLUGIN.name
            links = old_links | {link} if removing else {link}
        # The receipt remembers roots even after a provider is disabled or a profile is moved.
        profiles = old_profiles if removing and (directory / RECEIPT).is_file() else set(claude_profiles(config).values())
        if not removing and not PLUGIN.is_file():
            raise ValueError(f"Missing plugin entry point: {PLUGIN}")
        for target in links:
            if not removing and (target.parent == ROOT or target.parent in ROOT.parents or ROOT in target.parent.parents):
                raise ValueError("Move the checkout outside SwiftBar's plugin directory.")
            check_link(target)
        for root in profiles:
            check_settings(root)
        if not removing:
            # Record intent before the first external write. A retry or teardown
            # can recover every root even after an interrupted partial setup.
            save_receipt(directory, old_links | links, old_profiles | profiles)
        for root in sorted(profiles):
            run_hook(root, removing, getattr(args, "notifications", False))
        for target in sorted(links):
            exists = check_link(target)
            if removing:
                if exists:
                    target.unlink()
                    print(f"Removed {target}")
            elif not exists:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.symlink_to(PLUGIN)
                print(f"Linked {target}")
            else:
                print(f"Already linked: {target}")
        if removing:
            (directory / RECEIPT).unlink(missing_ok=True)
            print("Removed Agents Bar integrations. Session history and menu preferences are preserved.")
    if not args.no_refresh:
        if swiftbar_app():
            subprocess.run(["/usr/bin/open", "-g", "swiftbar://refreshallplugins"], check=False)
        elif not removing:
            print("SwiftBar.app was not found. Install it and select the configured plugins directory.")
    return 0


def doctor(config, directory, explicit):
    errors = []

    def report(ok, label, detail):
        print(f"[{'ok' if ok else 'error'}] {label}: {detail}")
        if not ok:
            errors.append(label)

    app = swiftbar_app()
    report(bool(app), "SwiftBar", str(app) if app else "application not found")
    report(sys.version_info >= (3, 9), "Python", sys.version.split()[0])
    link = plugin_directory(explicit) / PLUGIN.name
    try:
        linked = check_link(link)
        report(linked, "Plugin", str(link) if linked else f"missing link at {link}")
    except ValueError as exc:
        report(False, "Plugin", str(exc))
    providers, problems = discover(config)
    for problem in problems:
        report(False, "Provider discovery", problem)
    if "claude" in providers:
        sys.path.insert(0, str(HOOK_SETUP.parent))
        from hook import STATES
        from setup_hook import recorder
        report(os.access("/usr/bin/jq", os.X_OK), "Claude notification helpers", "/usr/bin/jq")
        for name, root in claude_profiles(config).items():
            path = root / "settings.json"
            try:
                check_settings(root)
                settings_obj = json.loads(path.read_bytes()) if path.is_file() else {}
                hooks = settings_obj.get("hooks", {})
                missing = [event for event, state in STATES.items() if not any(
                    recorder(h.get("command"), root, state)
                    for g in hooks.get(event, []) if g.get("matcher", "") in ("", "*")
                    for h in g.get("hooks", []) if h.get("type") == "command")]
                detail = "missing events " + ", ".join(missing) if missing else "all seven event recorders registered"
                if settings_obj.get("disableAllHooks"):
                    detail = "Claude hooks are disabled in this profile"
                report(not missing and not settings_obj.get("disableAllHooks"), f"Claude hooks ({name})", detail)
            except (ValueError, OSError) as exc:
                report(False, f"Claude hooks ({name})", str(exc))
    now = int(time.time())
    deadline = time.monotonic() + config["provider_timeout"]
    request = dict(op="scan", now=now, since=now-config["window_sec"])
    # Use the regular cache: a large cold source can finish indexing on a later tick.
    with ThreadPoolExecutor(max_workers=max(1, len(providers))) as pool:
        jobs = [(p, pool.submit(p.request, request, directory / "cache", deadline)) for p in providers.values()]
        for provider, job in jobs:
            try:
                scan = job.result()
                if not isinstance(scan.get("sessions"), list):
                    raise ValueError("Invalid sessions array")
                for row in scan["sessions"]:
                    snapshot(row, provider.id)
                partial = scan.get("partial", False)
                if partial:
                    detail = str(scan.get("error") or "partial scan; retry after indexing").splitlines()[0][:180]
                else:
                    detail = f"complete scan, {len(scan['sessions'])} sessions"
                report(not partial, provider.name, detail)
            except (ValueError, OSError, TypeError, KeyError, subprocess.SubprocessError) as exc:
                report(False, provider.name, str(exc))
    return int(bool(errors))


def usage(config, name):
    profiles = claude_profiles(config)
    if not profiles:
        raise ValueError("The Claude provider is disabled or has no configured stores.")
    if name is None:
        name = "default" if "default" in profiles else next(iter(profiles)) if len(profiles) == 1 else None
    if name not in profiles:
        raise ValueError("Select a Claude store with --store: " + ", ".join(profiles))
    source = config["providers"].get("claude", {})
    store = next((s for s in source.get("stores", []) if s["id"] == name), {})
    if store.get("usage_monitor", source.get("usage_monitor", config.get("usage_monitor", "on"))) != "on":
        raise ValueError("Claude subscription usage is disabled for this store.")
    root = profiles[name]
    if not root.is_dir():
        raise ValueError(f"Claude store is unavailable: {root}")
    # The foreground get_usage call uses the selected CLI authentication.
    # Read quota data for this profile rather than the default account cache.
    previous_root = os.environ.get("CLAUDE_CONFIG_DIR")
    try:
        os.environ["CLAUDE_CONFIG_DIR"] = str(root)
        payload = usage_monitor._query_claude()
    finally:
        if previous_root is None:
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
        else:
            os.environ["CLAUDE_CONFIG_DIR"] = previous_root
    row = usage_monitor.snapshot_from_rate_limits(payload, int(time.time()))
    if row is None:
        raise ValueError("Claude returned no subscription usage. Check CLI authentication and subscription access.")
    with tempfile.NamedTemporaryFile("w", dir=root, delete=False) as file:
        path = Path(file.name)
        try:
            file.write(row)
            file.flush()
            path.replace(root / "agent-state.usage")
        finally:
            path.unlink(missing_ok=True)
    print("record_ts  five_used  five_resets_at  seven_used  seven_resets_at")
    print(row.rstrip())
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="agents-bar", description=__doc__)
    subs = parser.add_subparsers(dest="command")
    for name, description in (("setup", "Link the plugin and register Claude source hooks."),
                              ("teardown", "Remove this checkout's plugin link and Claude hooks."),
                              ("doctor", "Check SwiftBar, registration and every enabled session provider.")):
        command = subs.add_parser(name, help=description)
        command.add_argument("--plugins-dir", metavar="DIR", help="Override SwiftBar's configured plugins directory.")
        if name != "doctor":
            command.add_argument("--no-refresh", action="store_true", help="Skip the SwiftBar refresh.")
        if name == "setup":
            command.add_argument("--notifications", action="store_true", help="Register immediate native Claude notifications.")
    query = subs.add_parser("usage", aliases=["usage-fetch"], help="Refresh the selected Claude subscription snapshot.")
    query.add_argument("--store", metavar="ID", help="Claude store ID (defaults to the default or sole store).")
    hook = subs.add_parser("hooch-turn-end", help="Receive a Hooch TurnEnd event on stdin.")
    hook.add_argument("store", help="Hooch store ID for this editor profile.")
    subs.add_parser("version", help="Print the installed build version.")
    subs.add_parser("help", help="Show this help.")
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] in (["--version"], ["-v"]):
        args[0] = "version"
    if args[:1] == ["--usage-fetch"]:
        args[0] = "usage"
    args = parser.parse_args(args)
    if args.command in (None, "help"):
        parser.print_help()
        return 0
    try:
        if args.command == "version":
            version = re.search(r"<xbar.version>([^<]+)</xbar.version>", PLUGIN.read_text())
            print("agents-bar " + (version.group(1) if version else "(development build)"))
            return 0
        directory = app_home()
        config = settings(directory)
        if args.command == "hooch-turn-end":
            from .services import hooch_turn_end
            from .state import State
            payload = json.load(sys.stdin)
            state = State(directory)
            try:
                hooch_turn_end(state, config, args.store, payload, time.time())
            finally:
                state.db.close()
            return 0
        if args.command in ("setup", "teardown"):
            return change_installation(args, config, directory)
        if args.command == "doctor":
            return doctor(config, directory, args.plugins_dir)
        return usage(config, args.store)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"agents-bar: {exc}", file=sys.stderr)
        return 1
