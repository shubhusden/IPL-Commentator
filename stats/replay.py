"""Zero-leakage replay state machine with opaque snapshot IDs."""

from __future__ import annotations

from uuid import uuid4

from .loader import IPLArchive, STANDARD_INNINGS_BALLS, format_overs
from .models import BallEvent, DeliveryRow, MatchInfo, ReplayState


def _new_snapshot_id() -> str:
    return f"snap_{uuid4().hex[:12]}"


def _ball_event(row: DeliveryRow) -> BallEvent:
    return BallEvent(
        index=row.index,
        overs_notation=row.overs_notation,
        label=row.label,
        batter=row.batter,
        bowler=row.bowler,
        runs_off_bat=row.runs_off_bat,
        total_runs=row.total_runs,
        is_legal=row.is_legal,
        is_wide=row.wides > 0,
        is_noball=row.noballs > 0,
        is_wicket_lost=row.is_wicket_lost,
        wicket_type=row.wicket_type,
    )


def _runs_crossed(row: DeliveryRow) -> int:
    """Runs completed by batters running (for strike rotation without future peeking)."""
    wide_ran = max(0, row.wides - 1) if row.wides > 0 else 0
    return row.runs_off_bat + row.byes + row.legbyes + wide_ran


class ReplaySession:
    """Owns the active second-innings replay position and permitted reference evidence."""

    def __init__(self, archive: IPLArchive, match_id: int | None = None) -> None:
        self.archive = archive
        self._match_info: MatchInfo | None = None
        self._deliveries: list[DeliveryRow] = []
        self._cursor: int = 0
        self._snapshot_id: str = _new_snapshot_id()

        # Evidence & follow-up state scoped to the active match only.
        self._allowed_reference_match_ids: set[int] = set()
        self._last_chase_winning_ids: list[int] = []
        self._last_chase_balls_remaining: dict[int, int] = {}
        self._query_context: dict[str, object] | None = None

        if match_id is not None:
            self.load_match(match_id)

    @property
    def snapshot_id(self) -> str:
        return self._snapshot_id

    @property
    def match_id(self) -> int:
        if self._match_info is None:
            raise RuntimeError("No replay match is loaded.")
        return self._match_info.match_id

    @property
    def allowed_reference_match_ids(self) -> frozenset[int]:
        return frozenset(self._allowed_reference_match_ids)

    @property
    def last_chase_winning_ids(self) -> list[int]:
        return list(self._last_chase_winning_ids)

    @property
    def query_context(self) -> dict[str, object] | None:
        return dict(self._query_context) if self._query_context is not None else None

    def set_query_context(self, context: dict[str, object] | None) -> None:
        self._query_context = dict(context) if context is not None else None

    def clear_context(self) -> None:
        self._query_context = None

    def clear_references(self) -> None:
        self._allowed_reference_match_ids.clear()
        self._last_chase_winning_ids.clear()
        self._last_chase_balls_remaining.clear()

    def record_evidence(
        self,
        match_ids: list[int],
        *,
        chase_winning_ids: list[int] | None = None,
        balls_remaining: int | None = None,
    ) -> None:
        for mid in match_ids:
            self._allowed_reference_match_ids.add(int(mid))
        if chase_winning_ids is not None:
            self._last_chase_winning_ids = [int(mid) for mid in chase_winning_ids]
            if balls_remaining is not None:
                for mid in chase_winning_ids:
                    self._last_chase_balls_remaining[int(mid)] = int(balls_remaining)

    def get_reference_balls_remaining(self, match_id: int) -> int | None:
        return self._last_chase_balls_remaining.get(match_id)

    def verify_snapshot(self, snapshot_id: str) -> bool:
        return bool(snapshot_id) and snapshot_id == self._snapshot_id

    def _rotate_snapshot(self) -> str:
        """Always mint a fresh opaque ID on any load, step, seek, or return."""
        self.clear_references()
        self._snapshot_id = _new_snapshot_id()
        return self._snapshot_id

    def load_match(self, match_id: int, cursor: int = 0) -> ReplayState:
        info = self.archive.get_match_info(match_id)
        if info is None:
            raise ValueError(f"Match {match_id} not found or lacks standard two innings.")
        deliveries = self.archive.get_innings_deliveries(match_id, innings=2)
        if not deliveries:
            raise ValueError(f"Match {match_id} has no second-innings deliveries.")

        self._match_info = info
        self._deliveries = deliveries
        self._cursor = max(0, min(cursor, len(deliveries)))
        # Switching matches clears all prior historical references & conversational context.
        self.clear_references()
        self.clear_context()
        self._rotate_snapshot()
        return self.state()

    def step(self, delta: int = 1) -> ReplayState:
        if self._match_info is None:
            raise RuntimeError("No replay match is loaded.")
        new_cursor = max(0, min(self._cursor + delta, len(self._deliveries)))
        if new_cursor < self._cursor:
            self.clear_context()
        self._cursor = new_cursor
        self._rotate_snapshot()
        return self.state()

    def seek_to_cursor(self, cursor: int) -> ReplayState:
        if self._match_info is None:
            raise RuntimeError("No replay match is loaded.")
        new_cursor = max(0, min(cursor, len(self._deliveries)))
        if new_cursor < self._cursor:
            self.clear_context()
        self._cursor = new_cursor
        self._rotate_snapshot()
        return self.state()

    def seek_to_notation(self, notation: str) -> ReplayState:
        """Seek to just after the specified legal-ball notation (e.g. '19.0', '19.1', '19.3')."""
        if self._match_info is None:
            raise RuntimeError("No replay match is loaded.")
        parts = notation.strip().split(".")
        if len(parts) != 2 or not all(p.isdigit() for p in parts):
            raise ValueError(f"Invalid overs notation: {notation!r}. Expected e.g. '19.1'.")
        overs, balls = int(parts[0]), int(parts[1])
        if balls > 5:
            raise ValueError(
                f"Invalid balls component in {notation!r}; use e.g. '{overs + 1}.0' instead."
            )
        target_legal = overs * 6 + balls
        if target_legal == 0:
            return self.seek_to_cursor(0)

        for row in self._deliveries:
            if row.is_legal and row.legal_ball_number == target_legal:
                return self.seek_to_cursor(row.index)
        raise ValueError(
            f"Over position {notation!r} (legal ball {target_legal}) not reached in match "
            f"{self._match_info.match_id}."
        )

    def active_roster(self) -> list[str]:
        if self._match_info is None:
            return []
        return self.archive.rosters.get(self._match_info.match_id, [])

    def first_innings_deliveries(self) -> list[DeliveryRow]:
        """Return completed first-innings deliveries for the active match (zero chase leakage)."""
        if self._match_info is None:
            return []
        return self.archive.get_innings_deliveries(self._match_info.match_id, innings=1)

    def visible_deliveries(self) -> list[DeliveryRow]:
        """Return strictly visible second-innings deliveries up to cursor (no future rows)."""
        return list(self._deliveries[: self._cursor])

    def state(self) -> ReplayState:
        if self._match_info is None:
            raise RuntimeError("No replay match is loaded.")

        info = self._match_info
        target = info.first_innings_total + 1
        visible = self._deliveries[: self._cursor]

        runs = sum(r.total_runs for r in visible)
        wickets = sum(1 for r in visible if r.is_wicket_lost)
        legal_balls = visible[-1].legal_ball_number if visible else 0
        balls_remaining = max(0, STANDARD_INNINGS_BALLS - legal_balls)
        runs_needed = max(0, target - runs)
        overs_notation = format_overs(legal_balls)
        is_chase_won = runs >= target
        is_innings_complete = self._cursor == len(self._deliveries) or is_chase_won or wickets >= 10

        # Derive current striker, non-striker, and bowler using ONLY visible balls.
        striker: str | None = None
        non_striker: str | None = None
        bowler: str | None = None
        pending_new_batter = False
        current_over_balls: list[BallEvent] = []
        last_delivery: BallEvent | None = None

        if visible:
            last = visible[-1]
            last_delivery = _ball_event(last)
            striker = last.batter
            non_striker = last.non_striker
            bowler = last.bowler

            if last.is_wicket_lost:
                pending_new_batter = True
                if last.player_dismissed == striker:
                    striker = None
                elif last.player_dismissed == non_striker:
                    non_striker = None

            # Swap strike on odd runs crossed during the ball.
            if _runs_crossed(last) % 2 == 1:
                striker, non_striker = non_striker, striker

            # Swap strike at the end of a completed legal over.
            if last.is_legal and legal_balls > 0 and legal_balls % 6 == 0:
                striker, non_striker = non_striker, striker

            # Collect balls belonging to the active display over (same CSV over number).
            active_over = last.over_number
            current_over_balls = [
                _ball_event(r) for r in visible if r.over_number == active_over
            ]

        # Derive outcome ONLY from visible balls once the chase ends (never peek at matches.csv).
        outcome: str | None = None
        if is_innings_complete:
            if is_chase_won:
                wkts_left = max(0, 10 - wickets)
                unit = "wicket" if wkts_left == 1 else "wickets"
                outcome = f"won by {wkts_left} {unit}"
            elif runs == info.first_innings_total:
                outcome = "tied"
            else:
                margin = info.first_innings_total - runs
                unit = "run" if margin == 1 else "runs"
                outcome = f"lost by {margin} {unit}"

        return ReplayState(
            snapshot_id=self._snapshot_id,
            is_replay=True,
            match_id=info.match_id,
            season=info.season,
            date=info.date,
            venue=info.venue,
            city=info.city,
            batting_team=info.second_innings_team,
            bowling_team=info.first_innings_team,
            first_innings_total=info.first_innings_total,
            target=target,
            cursor=self._cursor,
            total_deliveries=len(self._deliveries),
            runs=runs,
            wickets=wickets,
            legal_balls_bowled=legal_balls,
            balls_remaining=balls_remaining,
            runs_needed=runs_needed,
            overs_notation=overs_notation,
            striker=striker,
            non_striker=non_striker,
            bowler=bowler,
            pending_new_batter=pending_new_batter,
            is_chase_won=is_chase_won,
            is_innings_complete=is_innings_complete,
            current_over_balls=current_over_balls,
            last_delivery=last_delivery,
            outcome=outcome,
        )
