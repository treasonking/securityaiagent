"""Monitoring tables in the existing history database. Times are epoch seconds, event stamps microseconds."""
import json
import os
import secrets
import time

from controller.repository import Repository

SCHEMA = """
CREATE TABLE IF NOT EXISTS net_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS net_sources (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, folder TEXT NOT NULL, pattern TEXT NOT NULL, kind TEXT NOT NULL,
    nature TEXT NOT NULL CHECK (nature IN ('actual','synthetic')),
    state TEXT NOT NULL CHECK (state IN ('running','paused','stopped')),
    from_start INTEGER NOT NULL, silent_minutes INTEGER NOT NULL, created_at INTEGER NOT NULL,
    started_at INTEGER, last_data_at INTEGER, last_poll_at INTEGER, error TEXT, UNIQUE (folder, pattern)
);
CREATE TABLE IF NOT EXISTS net_files (
    id INTEGER PRIMARY KEY, source_id TEXT NOT NULL REFERENCES net_sources ON DELETE CASCADE,
    name TEXT NOT NULL, identity TEXT NOT NULL, size INTEGER NOT NULL, offset INTEGER NOT NULL,
    mtime REAL NOT NULL, head_length INTEGER NOT NULL, head TEXT NOT NULL, tail TEXT NOT NULL,
    line INTEGER, state TEXT NOT NULL, rotated_at INTEGER, gone INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS net_file_source ON net_files(source_id, gone);
CREATE TABLE IF NOT EXISTS net_events (
    id INTEGER PRIMARY KEY, source_id TEXT NOT NULL REFERENCES net_sources ON DELETE CASCADE,
    key TEXT NOT NULL, digest TEXT NOT NULL, received INTEGER NOT NULL, stamp INTEGER NOT NULL,
    kind TEXT NOT NULL, action TEXT, actor TEXT, src TEXT, dst TEXT, port INTEGER, proto TEXT,
    sent INTEGER, returned INTEGER, asset_id TEXT, file TEXT NOT NULL, line INTEGER, position INTEGER NOT NULL,
    UNIQUE (source_id, key)
);
CREATE INDEX IF NOT EXISTS net_event_time ON net_events(stamp);
CREATE INDEX IF NOT EXISTS net_event_src ON net_events(src, stamp);
CREATE INDEX IF NOT EXISTS net_event_actor ON net_events(actor, stamp) WHERE kind='auth';
CREATE INDEX IF NOT EXISTS net_event_asset ON net_events(asset_id, stamp);
CREATE TABLE IF NOT EXISTS net_pending (
    source_id TEXT NOT NULL REFERENCES net_sources ON DELETE CASCADE, kind TEXT NOT NULL, subject TEXT NOT NULL,
    since INTEGER NOT NULL, PRIMARY KEY (source_id, kind, subject)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS net_excluded (
    id INTEGER PRIMARY KEY, source_id TEXT NOT NULL REFERENCES net_sources ON DELETE CASCADE,
    file TEXT NOT NULL, line INTEGER, position INTEGER NOT NULL, reason TEXT NOT NULL, at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS net_ingest (
    source_id TEXT NOT NULL REFERENCES net_sources ON DELETE CASCADE, minute INTEGER NOT NULL,
    accepted INTEGER NOT NULL, excluded INTEGER NOT NULL, duplicates INTEGER NOT NULL, ignored INTEGER NOT NULL,
    bytes INTEGER NOT NULL, PRIMARY KEY (source_id, minute)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS net_assets (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, type TEXT, area TEXT, note TEXT NOT NULL DEFAULT '',
    trusted INTEGER NOT NULL DEFAULT 0, managed INTEGER NOT NULL, origin TEXT NOT NULL,
    edited TEXT NOT NULL DEFAULT '[]', first_seen INTEGER, last_seen INTEGER, basis TEXT, created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS net_identities (
    asset_id TEXT NOT NULL REFERENCES net_assets ON DELETE CASCADE, kind TEXT NOT NULL, value TEXT NOT NULL,
    source TEXT NOT NULL, first_seen INTEGER NOT NULL, last_seen INTEGER NOT NULL, current INTEGER NOT NULL,
    PRIMARY KEY (asset_id, kind, value)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS net_identity_value ON net_identities(kind, value, current);
CREATE TABLE IF NOT EXISTS net_asset_sources (
    asset_id TEXT NOT NULL REFERENCES net_assets ON DELETE CASCADE, source TEXT NOT NULL,
    nature TEXT NOT NULL, first_seen INTEGER NOT NULL, last_seen INTEGER NOT NULL, PRIMARY KEY (asset_id, source)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS net_links (
    src TEXT NOT NULL, dst TEXT NOT NULL, source TEXT NOT NULL, nature TEXT NOT NULL,
    first_seen INTEGER NOT NULL, last_seen INTEGER NOT NULL,
    events INTEGER NOT NULL, answered INTEGER NOT NULL, PRIMARY KEY (src, dst, source)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS net_alerts (
    id TEXT PRIMARY KEY, type TEXT NOT NULL, subject TEXT NOT NULL, signature TEXT NOT NULL,
    asset_id TEXT, source_id TEXT, nature TEXT NOT NULL, first_at INTEGER NOT NULL, last_at INTEGER NOT NULL,
    created_at INTEGER NOT NULL, count INTEGER NOT NULL, detail TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open','reviewed','dismissed')), note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS net_alert_subject ON net_alerts(type, subject, last_at);
CREATE INDEX IF NOT EXISTS net_alert_time ON net_alerts(last_at);
CREATE TABLE IF NOT EXISTS net_traffic (
    interface TEXT NOT NULL, minute INTEGER NOT NULL, name TEXT NOT NULL, main INTEGER NOT NULL,
    rx INTEGER NOT NULL, tx INTEGER NOT NULL, errors INTEGER NOT NULL, drops INTEGER NOT NULL,
    seconds REAL NOT NULL, PRIMARY KEY (interface, minute)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS net_traffic_time ON net_traffic(minute);
CREATE TABLE IF NOT EXISTS net_imports (
    digest TEXT PRIMARY KEY, name TEXT NOT NULL, format TEXT NOT NULL, created_at INTEGER NOT NULL,
    result TEXT NOT NULL
);
"""

# default, minimum, maximum
SETTINGS = {
    "retention_days": (7, 1, 90), "traffic_days": (30, 1, 365), "max_events": (300_000, 10_000, 2_000_000),
    "unseen_hours": (72, 1, 2160), "cooldown_minutes": (60, 5, 1440),
    "auth_failures": (5, 3, 1000), "auth_window_seconds": (300, 30, 3600),
    "denied_ports": (10, 3, 1000), "denied_window_seconds": (60, 10, 3600), "denied_minimum": (20, 5, 100_000),
    "spike_multiplier": (3, 2, 50), "spike_minimum_mb": (5, 1, 100_000), "local_spike_minimum_mb": (500, 10, 100_000),
}


def new_id(prefix):
    return prefix + "_" + secrets.token_hex(8)


class Store:
    def __init__(self, repo: Repository):
        self.repo = repo
        with self.write() as db:
            from controller.network.cases import SCHEMA as CASE_SCHEMA
            db.executescript(SCHEMA + CASE_SCHEMA)
            db.execute("INSERT OR IGNORE INTO schema_version(version, applied_at) VALUES (6, datetime('now'))")
            db.execute("INSERT OR IGNORE INTO schema_version(version, applied_at) VALUES (7, datetime('now'))")

    def read(self):
        return self.repo._connect()

    def write(self):
        return Writer(self.repo)

    def settings(self, db):
        saved = {row[0]: json.loads(row[1]) for row in db.execute("SELECT key, value FROM net_settings")}
        return {key: saved.get(key, default) for key, (default, *_) in SETTINGS.items()}

    def save_settings(self, values):
        with self.write() as db:
            db.executemany("INSERT OR REPLACE INTO net_settings VALUES (?,?)",
                           [(key, json.dumps(value)) for key, value in values.items()])

    def usage(self):
        with self.read() as db:
            size, pages, free = (db.execute("PRAGMA " + name).fetchone()[0]
                                 for name in ("page_size", "page_count", "freelist_count"))
            events = db.execute("SELECT count(*) FROM net_events").fetchone()[0]
        total = 0
        for suffix in ("", "-wal", "-shm"):
            try:
                total += os.path.getsize(str(self.repo.path) + suffix)
            except OSError:
                pass
        return dict(file_bytes=total, used_bytes=(pages - free) * size, reusable_bytes=free * size, events=events)

    def prune(self, now=None):
        """Short transactions, so the UI and the collector never wait for a large delete."""
        now = int(now or time.time())
        with self.read() as db:
            limits = self.settings(db)
            count = db.execute("SELECT count(*) FROM net_events").fetchone()[0]
        excess = max(0, count - limits["max_events"])
        removed = 0
        while True:
            with self.write() as db:
                if excess:
                    batch = min(excess, 5000)
                    done = db.execute("DELETE FROM net_events WHERE id IN (SELECT id FROM net_events ORDER BY id LIMIT ?)",
                                      (batch,)).rowcount
                    excess -= batch
                else:
                    done = db.execute("DELETE FROM net_events WHERE id IN (SELECT id FROM net_events "
                                      "ORDER BY id LIMIT 5000) AND received<?",
                                      (now - limits["retention_days"] * 86400,)).rowcount
            removed += done
            if not excess and done < 5000:
                break
        with self.write() as db:
            old = now - limits["retention_days"] * 86400
            db.execute("DELETE FROM net_excluded WHERE at<?", (old,))
            db.execute("""DELETE FROM net_excluded WHERE id <= (SELECT id FROM net_excluded
                          ORDER BY id DESC LIMIT 1 OFFSET 5000)""")
            db.execute("DELETE FROM net_ingest WHERE minute<?", (now - limits["traffic_days"] * 86400,))
            db.execute("DELETE FROM net_traffic WHERE minute<?", (now - limits["traffic_days"] * 86400,))
            db.execute("DELETE FROM net_files WHERE gone=1 AND coalesce(rotated_at,0)<?", (old,))
            db.execute("DELETE FROM net_links WHERE last_seen<?", (now - 90 * 86400,))
            # Open or annotated alerts are the operator's work and are never expired.
            db.execute("DELETE FROM net_alerts WHERE status<>'open' AND note='' AND last_at<?", (now - 90 * 86400,))
        return removed


class Writer:
    """Serialize with every existing writer of the same database."""
    def __init__(self, repo):
        self.repo = repo

    def __enter__(self):
        self.repo._write_lock.acquire()
        try:
            self.context = self.repo._connect()
            return self.context.__enter__()
        except BaseException:
            self.repo._write_lock.release()
            raise

    def __exit__(self, *error):
        try:
            return self.context.__exit__(*error)
        finally:
            self.repo._write_lock.release()
