#!/usr/bin/python3
"""Run an explicitly registered native Claude notification for its store."""
import argparse
import os
from pathlib import Path

from compatibility import PROVIDER_DIR, NATIVE_EVENTS, as_object, flat_options, helper_environment, inherited_options, notification_events


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--event", choices=NATIVE_EVENTS, required=True)
    args = parser.parse_args()
    app = Path(os.environ.get("AGENTS_BAR_HOME", "~/Library/Application Support/AgentsBar")).expanduser()
    settings = as_object(app / "config.json")
    provider = settings.get("providers", {}).get("claude", {})
    if provider.get("enabled") is False:
        return
    root = args.root.expanduser().resolve()
    if args.event in notification_events(root, legacy_only=True):
        return  # The legacy plugin was installed after this hook.
    store = dict(inherited_options(), **flat_options(settings))
    store.update(provider)
    for entry in provider.get("stores", []):
        if Path(entry["root"]).expanduser().resolve() == root:
            store.update(entry)
            break
    store["root"] = str(root)
    env = helper_environment(store, app / "cache/claude")
    script = PROVIDER_DIR / "hooks" / NATIVE_EVENTS[args.event]
    os.execve("/bin/bash", ["/bin/bash", str(script)], env)


if __name__ == "__main__":
    main()
