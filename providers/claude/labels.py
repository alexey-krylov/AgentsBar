#!/usr/bin/python3
"""Resolve the same localized labels for Claude dialogs, banners and session rows."""
from argparse import ArgumentParser
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import time

from compatibility import core
from history import display_title, index_database, read_history
from agentsbar.runtime import actions


def session_title(path):
    if path.suffix != ".jsonl" or not path.is_file():
        return 1
    home = Path(os.environ.get("AGENTS_BAR_HOME", "~/Library/Application Support/AgentsBar")).expanduser()
    marker = core.CONFIG.notify_summary_marker if core.CONFIG.use_session_titles_for_menubar else ""
    try:
        with closing(index_database(home / "cache/claude")) as db:
            meta, _ = read_history(path, db, marker, time.monotonic() + 1.75)
    except (OSError, sqlite3.Error, ValueError):
        return 1
    print(display_title(meta, ""))
    return 0


def main():
    parser = ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--session-title", type=Path)
    group.add_argument("--banner-subtitle")
    group.add_argument("--print-strings", action="store_true")
    args = parser.parse_args()
    if args.session_title is not None:
        return session_title(args.session_title)
    if args.banner_subtitle is not None:
        return actions._run_banner_subtitle(args.banner_subtitle)
    actions._print_shell_strings()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
