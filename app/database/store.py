"""Single-owner SQLite access. One session is also one monotonic clock epoch."""
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from app.core.events import EventKind, InputEvent, SEGMENTS
from app.core.rounds import CloseReason, Dart, Round, RoundUpdate, Timing, analyze
from .schema import migrate


def utc():
    return datetime.now(timezone.utc).isoformat()


def code(segment):
    return segment.code if segment else None


def snapshot(turn):
    """Source references point to immutable input_events, even after an undo."""
    return json.dumps({
        "order_known": turn.order_known,
        "closed_by": turn.closed_by,
        "throws": [
            {"input_no": d.input_no, "sequence": d.sequence, "segment_code": code(d.segment),
             "source": d.source, "breaks_before": sorted(d.breaks_before)}
            for d in turn.throws
        ],
    }, ensure_ascii=False)


@dataclass(frozen=True)
class HistoryRow:
    session_id: str
    started: datetime
    status: str
    number: int
    turn: Round
    timings: tuple[Timing, ...]
    corrections: int


@contextmanager
def open_database(path: Path, *, games=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        migrate(db, path, games=games)
        yield db


class RoundWriter:
    """Persist a RoundEngine operation inside the caller's transaction."""
    db: sqlite3.Connection
    id: str

    def _write_update(self, change: RoundUpdate):
        input_no = None
        if change.notification:
            input_no, event, disposition = change.notification
            self.db.execute("""
                INSERT INTO input_events(session_id,input_no,source,kind,raw_payload,received_utc,
                                         monotonic_ns,segment_code,disposition,reason)
                VALUES (?,?,?,?,?,?,?,?,?,?)
            """, (self.id, input_no, event.source, event.kind.value, event.raw,
                  event.received_at.astimezone(timezone.utc).isoformat(), event.monotonic_ns,
                  code(event.segment), disposition, event.reason))
        for number, turn in change.turns:
            self._write_turn(number, turn, change.threshold_ns)
        edit = change.correction
        if edit:
            self.db.execute("""
                INSERT INTO corrections(session_id,round_no,operation,created_utc,before_json,after_json)
                VALUES (?,?,?,?,?,?)
            """, (self.id, edit.number, edit.operation, edit.created_at.isoformat(),
                  snapshot(edit.before), snapshot(edit.after)))
        if change.action != "input":
            self.db.execute("""
                INSERT INTO timeline_events(session_id,round_no,kind,occurred_utc,monotonic_ns,input_no)
                VALUES (?,?,?,?,?,?)
            """, (self.id, change.number, change.action, change.occurred_at.isoformat(),
                  change.monotonic_ns, input_no))

    def _write_turn(self, number, turn, threshold_ns):
        # Replace only the affected projection (at most three slots). Raw data is append-only.
        key = (self.id, number)
        self.db.execute("DELETE FROM throws WHERE session_id=? AND round_no=?", key)
        if not turn.throws:
            self.db.execute("DELETE FROM turns WHERE session_id=? AND round_no=?", key)
            return
        self.db.execute("""
            INSERT INTO turns(session_id,round_no,order_known,close_reason,threshold_ns)
            VALUES (?,?,?,?,?) ON CONFLICT(session_id,round_no) DO UPDATE SET
                order_known=excluded.order_known, close_reason=excluded.close_reason,
                threshold_ns=excluded.threshold_ns
        """, (*key, turn.order_known, turn.closed_by, threshold_ns))
        for i, (dart, timing) in enumerate(zip(turn.throws, analyze(turn, threshold_ns)), 1):
            self.db.execute("""
                INSERT INTO throws(session_id,round_no,slot,position,input_no,sequence_no,source,
                                   segment_code,is_miss,score,observed_ns,elapsed_ns,interval_ns,
                                   breaks_json,excluded_json)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (*key, i, i if turn.order_known else None, dart.input_no, dart.sequence,
                  dart.source, code(dart.segment), dart.segment is None,
                  dart.segment.score if dart.segment else 0, dart.observed_ns,
                  timing.elapsed_ns, timing.interval_ns, json.dumps(sorted(dart.breaks_before)),
                  json.dumps(sorted(timing.excluded))))


class SessionStore(RoundWriter):
    """Use only while holding the writer lock for this database."""

    def __init__(self, db: sqlite3.Connection, started_utc=None):
        self.db = db
        self.id = uuid4().hex
        with db:
            # An unclean stop has no known end time. Never synthesize one.
            db.execute("UPDATE sessions SET status='interrupted' WHERE status='active'")
            db.execute("INSERT INTO sessions(id,mode,started_utc,status) VALUES (?,'diagnostic',?,'active')",
                       (self.id, started_utc or utc()))

    def finish(self):
        with self.db:
            self.db.execute("""
                UPDATE sessions SET ended_utc=?, status=CASE WHEN EXISTS(
                    SELECT 1 FROM turns WHERE session_id=? AND close_reason IS NULL
                ) THEN 'incomplete' ELSE 'closed' END WHERE id=?
            """, (utc(), self.id, self.id))

    def save(self, change: RoundUpdate):
        with self.db:
            self._write_update(change)

    def history(self, threshold_ns: int, offset=0, limit=50) -> list[HistoryRow]:
        """Read bounded pages of turns. Reapply today's threshold to original observations."""
        rows = self.db.execute("""
            SELECT t.*, s.started_utc, s.status,
                (SELECT count(*) FROM corrections c WHERE c.session_id=t.session_id
                 AND c.round_no=t.round_no) AS edits
            FROM sessions s JOIN turns t ON t.session_id=s.id
            WHERE s.mode='diagnostic'
            ORDER BY s.started_utc DESC, s.id DESC, t.round_no DESC LIMIT ? OFFSET ?
        """, (limit, offset))
        result = []
        for row in rows:
            darts = self.db.execute("""
                SELECT d.*, i.kind, i.raw_payload, i.received_utc, i.monotonic_ns,
                       i.segment_code AS original_code, i.reason
                FROM throws d LEFT JOIN input_events i
                    ON d.session_id=i.session_id AND d.input_no=i.input_no
                WHERE d.session_id=? AND d.round_no=? ORDER BY d.slot
            """, (row["session_id"], row["round_no"]))
            reason = row["close_reason"]
            turn = Round(tuple(_dart(d) for d in darts), bool(row["order_known"]),
                         CloseReason(reason) if reason else None)
            result.append(HistoryRow(row["session_id"], datetime.fromisoformat(row["started_utc"]),
                                     row["status"], row["round_no"], turn,
                                     analyze(turn, threshold_ns), row["edits"]))
        return result


def _dart(row):
    event = None
    if row["input_no"] is not None:
        event = InputEvent(EventKind(row["kind"]), row["source"], row["raw_payload"],
                           datetime.fromisoformat(row["received_utc"]), row["monotonic_ns"],
                           SEGMENTS.get(row["original_code"]), row["reason"])
    return Dart(SEGMENTS.get(row["segment_code"]), event, row["sequence_no"],
                frozenset(json.loads(row["breaks_json"])), row["input_no"], row["source"] == "inferred")
