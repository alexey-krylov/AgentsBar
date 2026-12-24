"""Resolve local notification artwork from a provider or an installed editor extension."""
import base64
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys


BUNDLED = Path(__file__).resolve().parents[1] / "providers"
EDITORS = (".vscode-oss", ".vscode", ".cursor", ".vscode-insiders")
DRAW = Path(__file__).resolve().with_name("menu_icon.js")


def read_object(path):
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None


def image(directory, value, suffixes=(".png", ".jpg", ".jpeg")):
    if not isinstance(value, str) or not value or Path(value).is_absolute():
        return None
    path = (directory / value).resolve()
    if (directory.resolve() in path.parents and path.suffix.lower() in suffixes
            and path.is_file()):
        return path
    return None


def extension_directories(extension, client, home):
    """Installed copies of an editor extension, the one for `client` first."""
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
            yield root / location


def extension_image(extension, client, home):
    for directory in extension_directories(extension, client, home):
        package = read_object(directory / "package.json")
        if isinstance(package, dict):
            icon = image(directory, package.get("icon"))
            if icon:
                return icon
    return None


def sender_binary(owner):
    return Path.home() / "Applications/Agents Bar Senders" / (owner + ".app") / "Contents/MacOS/terminal-notifier"


def provider_manifest(owner, config):
    directories = [BUNDLED / owner] if Path(owner).name == owner and owner not in (".", "..") else []
    directories.extend(Path(path).expanduser() for path in config.get("extra_providers", ()))
    for directory in directories:
        manifest = read_object(directory / "provider.json")
        if isinstance(manifest, dict) and manifest.get("id") == owner:
            return directory, manifest
    return None, None


def notification_brand(owner, config, client="", home=None):
    directory, manifest = provider_manifest(owner, config)
    if manifest is None:
        return owner, None
    icon = image(directory, manifest.get("notification_image"))
    extension = manifest.get("editor_extension")
    if not icon and isinstance(extension, str):
        icon = extension_image(extension.lower(), client, home or Path.home())
    return manifest.get("name") or owner, icon


def menu_sources(owner, config, client="", home=None):
    """Logo files for menu rows and whether they are monochrome templates to tint.

    From the editor extension: `menu_template` (one monochrome logo) or `menu_images` (a light/dark pair);
    otherwise the brand image.
    """
    _, manifest = provider_manifest(owner, config)
    manifest = manifest or {}
    extension = manifest.get("editor_extension")
    template, pair = manifest.get("menu_template"), manifest.get("menu_images")
    if isinstance(extension, str):
        for directory in extension_directories(extension.lower(), client, home or Path.home()):
            if isinstance(template, str):
                found = image(directory, template, (".png", ".svg"))
                if found:
                    return [found], True
            if isinstance(pair, list) and len(pair) == 2:
                found = [image(directory, value, (".png", ".svg")) for value in pair]
                if all(found):
                    return found, False
    icon = notification_brand(owner, config, client, home)[1]
    return ([icon] if icon else []), False


def _drawn(owner, variant, source, color, tint=""):
    shape = color if color in ("old", "unknown") else ""
    if shape:
        color = "#aaaaaf" if variant == "-dark" else "#66666b"
        variant += "-" + shape
    stat, script = source.stat(), DRAW.stat()
    # The drawing script is part of the key, so changing the layout redraws every cached image.
    key = f"{source}\0{stat.st_mtime_ns}\0{stat.st_size}\0{script.st_mtime_ns}\0{script.st_size}"
    digest = hashlib.sha1(key.encode()).hexdigest()[:16]
    cache = Path(os.environ.get("AGENTS_BAR_HOME", "~/Library/Application Support/AgentsBar")).expanduser() / "icons"
    prefix = f"{owner}-{color.lstrip('#') or 'logo'}{variant}-"
    target = cache / f"{prefix}{digest}.png"
    if not target.is_file():
        cache.mkdir(parents=True, exist_ok=True)
        partial = cache / f".{prefix}{digest}.{os.getpid()}.png"
        subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", str(DRAW), str(source), str(partial), color, tint, shape],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=True)
        os.replace(partial, target)
        for stale in cache.glob(prefix + "*.png"):
            if stale != target:
                stale.unlink()
    return base64.b64encode(target.read_bytes()).decode("ascii")


def dark_appearance():
    """SwiftBar passes the theme in OS_APPEARANCE; outside it, read the global preference."""
    value = os.environ.get("OS_APPEARANCE")
    if value:
        return value == "Dark"
    try:
        with open(Path.home() / "Library/Preferences/.GlobalPreferences.plist", "rb") as handle:
            return plistlib.load(handle).get("AppleInterfaceStyle") == "Dark"
    except (OSError, ValueError, plistlib.InvalidFileException):
        return False


@lru_cache(maxsize=None)
def menu_image(owner, client="", extra_providers=(), color="", vendor=None):
    """SwiftBar `image=` value: the provider logo at 16 pt (2x density), optionally after a status dot.

    Drawn once by AppKit through JXA and cached on disk; a tick only reads the cached files.
    From a light/dark logo pair the variant for the current theme is picked here, because SwiftBar 2.1.1
    swaps the two halves of its own `light,dark` image form.
    """
    try:
        if owner == "hooch" and vendor:
            from .model_icons import FAMILIES
            if vendor not in FAMILIES:
                return ""
            sources, template = [BUNDLED / "hooch" / "logos" / (vendor + ".svg")], True
            owner += "-" + vendor
        else:
            sources, template = menu_sources(owner, {"extra_providers": extra_providers}, client)
        if not sources:
            return ""
        dark = dark_appearance()
        variant = "-dark" if dark else "-light"
        if template:
            return _drawn(owner, variant, sources[0], color, "#ffffff" if dark else "#000000")
        if len(sources) == 2:
            return _drawn(owner, variant, sources[dark], color)
        return _drawn(owner, "", sources[0], color)
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""

if __name__ == "__main__":
    print(notification_brand("claude", {})[1] or "")
