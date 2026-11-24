"""Resolve local notification artwork from a provider or an installed editor extension."""
import json
from pathlib import Path
import sys


BUNDLED = Path(__file__).resolve().parents[1] / "providers"
EDITORS = (".vscode-oss", ".vscode", ".cursor", ".vscode-insiders")


def read_object(path):
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None


def image(directory, value):
    if not isinstance(value, str) or not value or Path(value).is_absolute():
        return None
    path = (directory / value).resolve()
    if (directory.resolve() in path.parents and path.suffix.lower() in (".png", ".jpg", ".jpeg")
            and path.is_file()):
        return path
    return None


def extension_image(extension, client, home):
    editors = sorted(EDITORS, key=lambda e: e != {"vscode": ".vscode", "cursor": ".cursor",
                                                  "vscodium": ".vscode-oss"}.get(client))
    for editor in editors:
        root = home / editor / "extensions"
        entries = read_object(root / "extensions.json")
        for entry in entries if isinstance(entries, list) else ():
            if not isinstance(entry, dict):
                continue
            identifier = entry.get("identifier")
            if not isinstance(identifier, dict) or str(identifier.get("id", "")).lower() != extension:
                continue
            location = entry.get("relativeLocation")
            if not isinstance(location, str) or Path(location).name != location or location in ("", ".", ".."):
                continue
            directory = root / location
            package = read_object(directory / "package.json")
            if isinstance(package, dict):
                icon = image(directory, package.get("icon"))
                if icon:
                    return icon
    return None


def sender_binary(owner):
    return Path.home() / "Applications/Agents Bar Senders" / (owner + ".app") / "Contents/MacOS/terminal-notifier"


def notification_brand(owner, config, client="", home=None):
    directories = [BUNDLED / owner] if Path(owner).name == owner and owner not in (".", "..") else []
    directories.extend(Path(path).expanduser() for path in config.get("extra_providers", ()))
    for directory in directories:
        manifest = read_object(directory / "provider.json")
        if not isinstance(manifest, dict) or manifest.get("id") != owner:
            continue
        icon = image(directory, manifest.get("notification_image"))
        extension = manifest.get("editor_extension")
        if not icon and isinstance(extension, str):
            icon = extension_image(extension.lower(), client, home or Path.home())
        return manifest.get("name") or owner, icon
    return owner, None


if __name__ == "__main__":
    print(notification_brand("claude", {})[1] or "")
