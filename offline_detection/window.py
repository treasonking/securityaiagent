"""A FIFO for a single sorted subject, with bounded in-memory event pages."""

import json
import sqlite3
from collections import deque
from collections.abc import Iterator


PAGE = 2048


class Window:
    """Keep the oldest and newest pages in RAM. Only dense windows touch SQLite.

    Rules and subjects are consumed serially, so there is just one live queue.
    Entries are (UTC microseconds, event ID, optional port).
    """

    def __init__(self, db: sqlite3.Connection):
        self.db = db
        db.execute("CREATE TABLE overflow (body TEXT)")
        self.front = deque()
        self.tail = []
        self.pages = 0

    def __len__(self):
        return len(self.front) + self.pages * PAGE + len(self.tail)

    def append(self, entry):
        if not self.pages and not self.tail and len(self.front) < PAGE:
            self.front.append(entry)
            return
        self.tail.append(entry)
        if len(self.tail) == PAGE:
            self.db.execute("INSERT INTO overflow VALUES (?)", (json.dumps(self.tail),))
            self.pages += 1
            self.tail.clear()

    def popleft(self):
        entry = self.front.popleft()
        if not self.front:
            if self.pages:
                rowid, body = self.db.execute(
                    "SELECT rowid, body FROM overflow ORDER BY rowid LIMIT 1"
                ).fetchone()
                self.front.extend(json.loads(body))
                self.db.execute("DELETE FROM overflow WHERE rowid = ?", (rowid,))
                self.pages -= 1
            elif self.tail:
                self.front.extend(self.tail)
                self.tail.clear()
        return entry

    def ids(self) -> Iterator[str]:
        for entry in self.front:
            yield entry[1]
        if self.pages:
            for (body,) in self.db.execute("SELECT body FROM overflow ORDER BY rowid"):
                for entry in json.loads(body):
                    yield entry[1]
        for entry in self.tail:
            yield entry[1]

    def clear(self):
        if self.pages:
            self.db.execute("DELETE FROM overflow")
            self.pages = 0
        self.front.clear()
        self.tail.clear()
