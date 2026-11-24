"""Persistent menu state. Only Agents Bar owns and writes this database."""

import json
import sqlite3

from .protocol import key_token


def completion_id(row):
    if row.get("phase") != "idle" or row.get("completed_at") is None:
        return ""
    return json.dumps([row["completed_at"], row.get("turn_id")], separators=(",", ":"))


class State:
    def __init__(self, directory):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(directory / "state.sqlite3"), timeout=1)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS snapshots (
                token TEXT PRIMARY KEY, owner TEXT NOT NULL, body TEXT NOT NULL,
                observed INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS marks (
                token TEXT PRIMARY KEY, bookmarked INTEGER NOT NULL DEFAULT 0,
                tag TEXT NOT NULL DEFAULT '', ack INTEGER NOT NULL DEFAULT 0,
                hidden INTEGER NOT NULL DEFAULT 0, ack_event TEXT NOT NULL DEFAULT '',
                bookmarked_at INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS visible (token TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS preferences (name TEXT PRIMARY KEY, value TEXT);
        """)
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(marks)")}
        if "ack_event" not in columns:
            self.db.execute("ALTER TABLE marks ADD COLUMN ack_event TEXT NOT NULL DEFAULT ''")

        if "bookmarked_at" not in columns:
            self.db.execute("ALTER TABLE marks ADD COLUMN bookmarked_at INTEGER NOT NULL DEFAULT 0")

    def pin(self, token, value, timestamp):
        self.mark(token, "bookmarked", int(value))
        self.db.execute("UPDATE marks SET bookmarked_at=? WHERE token=?", (timestamp if value else 0, token))

    def forget_deleted(self, token):
        for table in ("snapshots", "marks", "visible"):
            self.db.execute(f"DELETE FROM {table} WHERE token=?", (token,))

    def acknowledge(self, token, now):
        self.mark(token, "ack", now)
        row = self.snapshot(token) or {}
        event = completion_id(row) or "no-completion"
        self.db.execute("UPDATE marks SET ack_event=? WHERE token=?", (event, token))

    def get(self, name, default=""):
        row = self.db.execute("SELECT value FROM preferences WHERE name=?", (name,)).fetchone()
        return row[0] if row else default

    def set(self, name, value):
        self.db.execute("INSERT OR REPLACE INTO preferences VALUES (?,?)", (name, str(value)))

    def marks(self):
        return {row["token"]: dict(row) for row in self.db.execute("SELECT * FROM marks")}

    def mark(self, token, field, value):
        if field not in {"bookmarked", "tag", "ack", "hidden"}:
            raise ValueError("Unknown mark")
        self.db.execute("INSERT OR IGNORE INTO marks(token) VALUES (?)", (token,))
        self.db.execute(f"UPDATE marks SET {field}=? WHERE token=?", (value, token))
        self.db.execute("DELETE FROM marks WHERE token=? AND bookmarked=0 AND tag='' AND ack=0 AND hidden=0", (token,))

    def snapshot(self, token):
        row = self.db.execute("SELECT body FROM snapshots WHERE token=?", (token,)).fetchone()
        return json.loads(row[0]) if row else None

    def cached(self, owner, since):
        query = """SELECT body, observed FROM snapshots LEFT JOIN marks USING(token)
                   WHERE owner=? AND (observed>=? OR bookmarked=1)"""
        return [(json.loads(row[0]), row[1]) for row in self.db.execute(query, (owner, since))]

    def remember(self, row, now):
        self.db.execute("""INSERT INTO snapshots VALUES (?,?,?,?)
            ON CONFLICT(token) DO UPDATE SET body=excluded.body, observed=excluded.observed
            WHERE excluded.observed >= snapshots.observed""",
            (key_token(row["key"]), row["key"]["provider_id"], json.dumps(row), now))

    def prune(self, owner, tokens, now):
        for (token,) in self.db.execute(
            """SELECT token FROM snapshots LEFT JOIN marks USING(token) WHERE owner=?
               AND observed<=? AND COALESCE(bookmarked,0)=0""", (owner, now)
        ).fetchall():
            if token not in tokens:
                self.db.execute("DELETE FROM snapshots WHERE token=?", (token,))

    def restore_pin_dates(self, directory, store_id):
        flag = "imported." + store_id + ".bookmark_dates"
        if self.get(flag) or not self.get("imported." + store_id + ".bookmarks"):
            return
        try:
            lines = (directory / "agent-state.bookmarks").read_text().splitlines()
        except OSError:
            return
        for line in lines:
            parts = line.split("\t")
            if len(parts) == 2 and parts[1].isdigit():
                try:
                    token = key_token(dict(provider_id="claude", store_id=store_id, native_id=parts[0]))
                    self.db.execute("UPDATE marks SET bookmarked_at=? WHERE token=? AND bookmarked=1 AND bookmarked_at=0",
                                    (int(parts[1]), token))
                except (ValueError, OverflowError):
                    continue
        self.set(flag, 1)

    def import_claude(self, directory, store_id):
        """Remember each imported file once, preserving subsequent local edits."""
        fields = {"bookmarks": "bookmarked", "tags": "tag", "clicks": "ack", "forget": "hidden"}
        for suffix, field in fields.items():
            flag = "imported." + store_id + "." + suffix
            path = directory / ("agent-state." + suffix)
            if self.get(flag) or not path.is_file():
                continue
            for line in path.read_text().splitlines():
                parts = line.split("\t")
                if len(parts) < 2 or not parts[0]:
                    continue
                try:
                    token = key_token(dict(provider_id="claude", store_id=store_id, native_id=parts[0]))
                    if field == "tag":
                        value = parts[1]
                    else:
                        number = int(parts[1])
                        value = 1 if field == "bookmarked" else number
                except ValueError:
                    continue
                existing = self.db.execute(f"SELECT {field} FROM marks WHERE token=?", (token,)).fetchone()
                if not existing or not existing[0]:
                    if field == "bookmarked":
                        self.pin(token, True, number)
                    else:
                        self.mark(token, field, value)
            self.set(flag, 1)
        flag = "imported." + store_id + ".dismiss"
        path = directory / "agent-state.dismiss"
        if path.is_file() and not self.get(flag):
            self.set("dismiss.claude." + store_id, int(path.read_text().strip()))
            self.set(flag, 1)
