"""Optional presentation events derived from a committed rule transition."""
from dataclasses import dataclass

from .count_up import GameUpdate, is_bull


@dataclass(frozen=True)
class GameEvent:
    kind: str
    round_no: int
    value: str | int


def presentation_events(update: GameUpdate):
    """No replay of hit sounds or awards on edits, undo, or ignored input."""
    change = update.change
    if change is None:
        if update.status == "abandoned":
            yield GameEvent("game_end", update.score.rounds + 1, "abandoned")
        return
    if change.correction:
        return
    for number, turn in change.turns:
        if turn.closed_by:
            yield GameEvent("round_end", number, turn.score)
            if len(turn.throws) == 3 and all(is_bull(d) for d in turn.throws):
                yield GameEvent("award", number, "hat_trick")
            elif turn.score == 180:
                yield GameEvent("award", number, "180")
            if number == update.limit:
                yield GameEvent("game_end", number, update.score.total)
        else:
            dart = turn.throws[-1]
            yield GameEvent("hit" if dart.segment else "miss", number, dart.name)
