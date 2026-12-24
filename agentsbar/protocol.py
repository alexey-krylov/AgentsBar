"""Provider discovery, process isolation and validation at the wire boundary."""

import base64
from dataclasses import dataclass
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import time


ROOT = Path(__file__).resolve().parents[1]
IDENT = re.compile(r"[a-z][a-z0-9_-]{0,63}\Z")
PHASES = {"working", "waiting", "idle", "unknown"}


def timestamp(value):
    if isinstance(value, str):
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if date.tzinfo is None:
            raise ValueError("Timestamp requires a time zone")
        value = date.timestamp()
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("Invalid timestamp")
    return int(value)


def key_parts(key):
    parts = tuple(key[name] for name in ("provider_id", "store_id", "native_id"))
    if not all(isinstance(v, str) and 0 < len(v) <= 512 and v.isprintable() for v in parts):
        raise ValueError("Invalid session key")
    return parts


def key_token(key):
    data = json.dumps(key_parts(key), ensure_ascii=False, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def decode_key(token):
    parts = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
    if not isinstance(parts, list) or len(parts) != 3:
        raise ValueError("Invalid session key")
    key = dict(zip(("provider_id", "store_id", "native_id"), parts))
    key_parts(key)
    return key


def snapshot(raw, owner):
    if not isinstance(raw, dict) or not isinstance(raw.get("key"), dict):
        raise ValueError("Missing session key")
    if key_parts(raw["key"])[0] != owner or raw.get("phase") not in PHASES:
        raise ValueError("Invalid provider or phase")
    if not isinstance(raw.get("title"), str):
        raise ValueError("Missing session title")
    actions = raw.get("actions")
    if not isinstance(actions, list) or not all(isinstance(a, str) and IDENT.fullmatch(a) for a in actions):
        raise ValueError("Invalid action list")
    row = dict(raw)
    if "last_activity_at" not in row:
        raise ValueError("Missing last_activity_at")
    for field in ("cwd", "client", "model", "group", "group_id", "executor", "project_dir", "git_branch", "last_tool_use"):
        if row.get(field) is not None and not isinstance(row[field], str):
            raise ValueError("Invalid " + field)
    details = row.get("worker_details", [])
    if not isinstance(details, list) or not all(isinstance(w, dict) and isinstance(w.get("title"), str)
                                                and w.get("phase") in PHASES for w in details):
        raise ValueError("Invalid worker details")
    if "is_worker" in row and type(row["is_worker"]) is not bool:
        raise ValueError("Invalid worker flag")
    if row.get("parent_native_id") is not None:
        key_parts(dict(row["key"], native_id=row["parent_native_id"]))
    if "subagents" in row and (type(row["subagents"]) is not int or row["subagents"] < 0):
        raise ValueError("Invalid subagent count")
    if row.get("group_order") is not None and type(row["group_order"]) is not int:
        raise ValueError("Invalid group order")
    if "archived" in row and type(row["archived"]) is not bool:
        raise ValueError("Invalid archive flag")
    if not isinstance(row.get("backend_keys", []), list):
        raise ValueError("Invalid backend keys")
    for key in row.get("backend_keys", []):
        if not isinstance(key, dict) or key_parts(key)[0] == owner:
            raise ValueError("Expected a backend session in another provider")
    for field in ("last_activity_at", "completed_at", "acknowledged_at"):
        row[field] = timestamp(row[field]) if row.get(field) is not None else None
    return row


@dataclass
class Provider:
    id: str
    name: str
    icon: str
    short_name: str
    executable: Path
    config: dict

    def request(self, data, cache, deadline):
        directory = cache / self.id
        directory.mkdir(parents=True, exist_ok=True)
        request = dict(data, api_version=1, config=self.config, cache_dir=str(directory))
        process = subprocess.Popen(
            [str(self.executable)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, start_new_session=True,
        )
        try:
            output, error = process.communicate(json.dumps(request).encode(), timeout=max(0.01, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.communicate()
            raise ValueError("Timed out")
        if process.returncode:
            message = error.decode(errors="replace").strip().splitlines()
            raise ValueError(message[-1][:180] if message else "Provider exited unsuccessfully")
        value = json.loads(output)
        if not isinstance(value, dict):
            raise ValueError("Expected a JSON object")
        return value


def discover(config):
    providers = {}
    errors = []
    directories = sorted((ROOT / "providers").iterdir())
    directories += [Path(path).expanduser() for path in config.get("extra_providers", [])]
    for directory in directories:
        try:
            manifest = json.loads((directory / "provider.json").read_text())
            pid = manifest["id"]
            if manifest["api_version"] != 1 or not IDENT.fullmatch(pid) or pid in providers:
                raise ValueError("Unsupported or duplicate provider ID")
            settings = config.get("providers", {}).get(pid, {})
            if settings.get("enabled", True) is False:
                continue
            exe = (directory / manifest["executable"]).resolve()
            if directory.resolve() not in exe.parents or not exe.is_file() or not os.access(exe, os.X_OK):
                raise ValueError("Expected an executable inside the provider directory")
            labels = [manifest[k] for k in ("name", "icon", "short_name")]
            if not all(isinstance(s, str) and s.strip() for s in labels):
                raise ValueError("Missing provider labels")
            providers[pid] = Provider(pid, *labels, exe, settings)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            errors.append(f"{directory.name}: {exc}")
    return providers, errors
