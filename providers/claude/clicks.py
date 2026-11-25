"""Read and merge ClaudeAgentsBar click timestamps under its shared writer lock."""
import os
from pathlib import Path
import sys
import tempfile
import time

from compatibility import sidecars


def read(root):
    try:
        return sidecars._parse_clicks((root / "agent-state.clicks").read_text(errors="replace"))
    except FileNotFoundError:
        return {}


def record(root, timestamps):
    path = root / "agent-state.clicks"
    with sidecars._mkdir_lock(Path(str(path) + ".lock.d")):
        clicks = read(root)
        for sid, timestamp in timestamps.items():
            clicks[sid] = max(clicks.get(sid, 0), timestamp)
        with tempfile.NamedTemporaryFile("w", dir=root, prefix="agent-state.clicks.", delete=False) as writer:
            temporary = Path(writer.name)
            try:
                for sid, timestamp in clicks.items():
                    writer.write(f"{sid}\t{timestamp}\n")
                writer.flush()
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)


if __name__ == "__main__" and len(sys.argv) == 2:
    from hook import IDENT
    sid = sys.argv[1]
    if IDENT.fullmatch(sid):
        root = Path(os.environ.get("AGENTS_BAR_CLAUDE_ROOT", "~/.claude")).expanduser()
        root.mkdir(parents=True, exist_ok=True)
        record(root, {sid: int(time.time())})
