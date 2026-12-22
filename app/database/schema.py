"""Ordered, transactional migrations for the local diagnostic database."""
from pathlib import Path
import sqlite3
from uuid import uuid4


V1 = """
CREATE TABLE sessions (
    id TEXT PRIMARY KEY NOT NULL,
    mode TEXT NOT NULL CHECK(mode='diagnostic'),
    started_utc TEXT NOT NULL,
    ended_utc TEXT,
    status TEXT NOT NULL CHECK(status IN ('active','closed','incomplete','interrupted'))
);
CREATE INDEX sessions_started ON sessions(started_utc);

CREATE TABLE input_events (
    session_id TEXT NOT NULL REFERENCES sessions(id),
    input_no INTEGER NOT NULL CHECK(input_no>0),
    source TEXT NOT NULL,
    kind TEXT NOT NULL,
    raw_payload BLOB NOT NULL,
    received_utc TEXT NOT NULL,
    monotonic_ns INTEGER NOT NULL,
    segment_code INTEGER,
    disposition TEXT NOT NULL,
    reason TEXT,
    PRIMARY KEY(session_id,input_no)
);

CREATE TABLE turns (
    session_id TEXT NOT NULL REFERENCES sessions(id),
    round_no INTEGER NOT NULL CHECK(round_no>0),
    order_known INTEGER NOT NULL CHECK(order_known IN (0,1)),
    close_reason TEXT,
    threshold_ns INTEGER NOT NULL CHECK(threshold_ns>0),
    PRIMARY KEY(session_id,round_no)
);

CREATE TABLE throws (
    session_id TEXT NOT NULL,
    round_no INTEGER NOT NULL,
    slot INTEGER NOT NULL CHECK(slot BETWEEN 1 AND 3),
    position INTEGER CHECK(position IS NULL OR position=slot),
    input_no INTEGER,
    sequence_no INTEGER,
    source TEXT NOT NULL,
    segment_code INTEGER CHECK(segment_code BETWEEN 1 AND 82),
    is_miss INTEGER NOT NULL CHECK(is_miss=(segment_code IS NULL)),
    score INTEGER NOT NULL CHECK(score>=0),
    observed_ns INTEGER,
    elapsed_ns INTEGER CHECK(elapsed_ns>=0),
    interval_ns INTEGER CHECK(interval_ns>=0),
    breaks_json TEXT NOT NULL,
    excluded_json TEXT NOT NULL,
    PRIMARY KEY(session_id,round_no,slot),
    UNIQUE(session_id,input_no),
    FOREIGN KEY(session_id,round_no) REFERENCES turns(session_id,round_no),
    FOREIGN KEY(session_id,input_no) REFERENCES input_events(session_id,input_no)
);

CREATE TABLE corrections (
    id INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    round_no INTEGER NOT NULL,
    operation TEXT NOT NULL,
    created_utc TEXT NOT NULL,
    before_json TEXT NOT NULL,
    after_json TEXT NOT NULL
);
CREATE INDEX corrections_turn ON corrections(session_id,round_no);

CREATE TABLE timeline_events (
    id INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    round_no INTEGER NOT NULL,
    kind TEXT NOT NULL,
    occurred_utc TEXT NOT NULL,
    monotonic_ns INTEGER NOT NULL,
    input_no INTEGER,
    FOREIGN KEY(session_id,input_no) REFERENCES input_events(session_id,input_no)
);
CREATE INDEX timeline_session ON timeline_events(session_id,id);
"""

MIGRATIONS = (V1,)


def migrate(db: sqlite3.Connection, path: Path):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if not 0 <= version <= len(MIGRATIONS):
        raise ValueError(f"未対応のDBバージョン {version}")
    if version == 0 and db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
        raise ValueError("既存DBの形式を確認できません")
    if version == len(MIGRATIONS):
        return
    if version:
        backup = sqlite3.connect(path.with_name(f"{path.stem}-v{version}-{uuid4().hex}.sqlite3"))
        try:
            db.backup(backup)
        finally:
            backup.close()
    # executescript commits pending work before starting, so BEGIN belongs inside it.
    with db:
        db.executescript("BEGIN IMMEDIATE;\n" + "\n".join(MIGRATIONS[version:]))
        db.execute(f"PRAGMA user_version={len(MIGRATIONS)}")
