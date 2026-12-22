"""One solo attempt per game session, stored separately from diagnostics."""
from app.games.count_up import GameUpdate
from .store import RoundWriter, utc


class GameStore(RoundWriter):
    def __init__(self, db):
        self.db = db
        with db:
            db.execute("UPDATE sessions SET status='interrupted' WHERE status='in_progress'")

    def save(self, update: GameUpdate):
        self.id = update.game_id
        result = update.score
        ended = None if update.status == "in_progress" else utc()
        with self.db:
            self.db.execute("""
                INSERT INTO sessions(id,mode,started_utc,ended_utc,status) VALUES (?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET status=excluded.status,
                    ended_utc=CASE WHEN excluded.status='in_progress' THEN NULL
                                   ELSE coalesce(sessions.ended_utc,excluded.ended_utc) END
            """, (self.id, "simulation" if update.simulation else "game",
                  update.started.isoformat(), ended, update.status))
            if update.change:
                self._write_update(update.change)
            self.db.execute("""
                INSERT INTO games(session_id,game_type,match_kind,round_limit,bull_points,
                                  change_mode,wait_ns,total,throw_count,bull_count,closed_rounds,closed_points)
                VALUES (?,'count_up','solo',?,50,?,?,?,?,?,?,?)
                ON CONFLICT(session_id) DO UPDATE SET total=excluded.total,
                    throw_count=excluded.throw_count, bull_count=excluded.bull_count,
                    closed_rounds=excluded.closed_rounds, closed_points=excluded.closed_points
            """, (self.id, update.limit, update.mode.value, update.wait_ns, result.total,
                  result.throws, result.bulls, result.rounds, result.closed_points))

    def recent(self):
        return self.db.execute("""
            SELECT started_utc,round_limit,total FROM official_count_up
            ORDER BY started_utc DESC LIMIT 5
        """).fetchall()
