"""Token accounting from Kimi wire events and cached managed-account quotas."""
from datetime import datetime
import fcntl
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import select
import shutil
from urllib.parse import urlsplit
import subprocess
import sys
import tempfile
import time


def tokens(rows, since, now):
    counts = dict(prompt=0, output=0, cache_read=0)
    partial = False
    for _, directory in rows.values():
        for wire in (directory / "agents").glob("*/wire.jsonl"):
            try:
                with wire.open("rb") as stream:
                    for line in stream:
                        if b'usage.record' not in line:
                            continue
                        try:
                            event = json.loads(line)
                        except ValueError:
                            partial = True
                            continue
                        if not isinstance(event, dict) or event.get("type") != "usage.record":
                            continue
                        stamp = event.get("time")
                        if type(stamp) is not int or not since <= stamp // 1000 <= now:
                            continue
                        data = event.get("usage")
                        if not isinstance(data, dict):
                            continue
                        values = [data.get(k, 0) for k in ("inputOther", "inputCacheRead", "inputCacheCreation", "output")]
                        if all(type(n) is int and n >= 0 for n in values):
                            counts["prompt"] += sum(values[:3])
                            counts["cache_read"] += values[1]
                            counts["output"] += values[3]
            except (ValueError, OSError):
                partial = True
    return counts, partial


def windows(payload, now):
    result = []
    for field, minutes, label in (("limit5h", 300, "primary"), ("limit7d", 10080, "secondary"),
                                  ("monthTotal", 0, "secondary")):
        try:
            item = payload["usages"][field]
            ratio = float(item["usedRatio"])
            reset = datetime.fromisoformat(item["resetAt"].replace("Z", "+00:00"))
            if reset.tzinfo is None or reset.timestamp() <= now or not 0 <= ratio <= 1:
                continue
            window = dict(store_id="default", limit_id="kimi code", label=label, window_minutes=minutes,
                          show_remaining=True, used_percent=math.floor(100 * ratio + 0.5), observed_at=now, resets_at=int(reset.timestamp()))
            if not minutes:
                window["calendar_month"] = True
            result.append(window)
        except (AttributeError, ValueError, KeyError, TypeError, OverflowError):
            continue
    return result


def cli():
    return shutil.which("kimi") or next((p for p in ("/opt/homebrew/bin/kimi", "/usr/local/bin/kimi")
                                         if os.access(p, os.X_OK)), None)


def fetch(root):
    binary = cli()
    if not binary:
        raise ValueError("Kimi CLI unavailable")
    env = dict(os.environ, KIMI_CODE_HOME=str(root), PATH=str(Path(binary).parent) + os.pathsep + os.defpath)
    with tempfile.TemporaryDirectory() as directory:
        process = subprocess.Popen([binary, "web", "--json", "--host", "127.0.0.1", "--port", "0"],
                                   cwd=directory, env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            if not select.select([process.stdout], [], [], 15)[0]:
                raise ValueError("Kimi startup timed out")
            ready = json.loads(process.stdout.readline(16384))
            url = urlsplit(ready["origin"])
            if url.scheme != "http" or url.hostname != "127.0.0.1" or not url.port:
                raise ValueError("Unexpected Kimi origin")
            conn = http.client.HTTPConnection("127.0.0.1", url.port, timeout=15)
            try:
                conn.request("GET", "/api/v1/oauth/usage", headers={"Authorization": "Bearer " + ready["token"]})
                response = conn.getresponse()
                if response.status != 200:
                    raise ValueError("Quota unavailable")
                data = json.loads(response.read(131072))["data"]
                if data["kind"] != "ok":
                    raise ValueError("Quota unavailable")
                return data["quota"]
            finally:
                conn.close()
        finally:
            process.stdout.close()
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def refresh(path, root):
    with path.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        now = int(time.time())
        if path.exists() and now - path.stat().st_mtime < 300:
            return
        try:
            rows = windows(fetch(root), now)
        except (ValueError, OSError, KeyError, http.client.HTTPException):
            rows = []
        with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as out:
            json.dump(rows, out)
        os.replace(out.name, path)


def cached_quota(request, root):
    if not request.get("cache_dir") or request["config"].get("quota") is False:
        return []
    try:
        if not (root / "config.toml").is_file() or not cli():
            return []
        identity = hashlib.sha256(str(root.resolve()).encode()).hexdigest()[:16]
        path = Path(request["cache_dir"]) / ("quota-" + identity + ".json")
        if not path.exists() or request["now"] - int(path.stat().st_mtime) >= 300:
            subprocess.Popen([sys.executable, str(Path(__file__).resolve()), str(root), str(path)],
                             start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        return json.loads(path.read_bytes()) if path.exists() else []
    except (OSError, ValueError):
        return []


if __name__ == "__main__":
    refresh(Path(sys.argv[2]), Path(sys.argv[1]))
