"""Data structures aligned with docs/CONTRACT.md (v1)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

Intent = Literal["chase_history", "head_to_head", "prior_finish", "closing_line"]
Status = Literal["ok", "clarify", "no_data", "stale", "error"]


@dataclass(frozen=True)
class MatchInfo:
    match_id: int
    season: str
    date: str
    match_number: str | None
    venue: str
    city: str | None
    team1: str
    team2: str
    toss_winner: str | None
    toss_decision: str | None
    method: str | None
    first_innings_total: int
    first_innings_team: str
    second_innings_team: str
    second_innings_deliveries: int


@dataclass(frozen=True)
class DeliveryRow:
    index: int
    over_number: int
    ball_in_over: int
    legal_ball_number: int
    overs_notation: str
    batter: str
    non_striker: str
    bowler: str
    runs_off_bat: int
    extras: int
    total_runs: int
    wides: int
    noballs: int
    byes: int
    legbyes: int
    penalty: int
    is_legal: bool
    is_wicket: bool
    is_wicket_lost: bool
    is_bowler_wicket: bool
    wicket_type: str | None
    player_dismissed: str | None
    label: str


@dataclass(frozen=True)
class BallEvent:
    index: int
    overs_notation: str
    label: str
    batter: str
    bowler: str
    runs_off_bat: int
    total_runs: int
    is_legal: bool
    is_wide: bool
    is_noball: bool
    is_wicket_lost: bool
    wicket_type: str | None


@dataclass(frozen=True)
class ReplayState:
    snapshot_id: str
    is_replay: bool
    match_id: int
    season: str
    date: str
    venue: str
    city: str | None
    batting_team: str
    bowling_team: str
    first_innings_total: int
    target: int
    cursor: int
    total_deliveries: int
    runs: int
    wickets: int
    legal_balls_bowled: int
    balls_remaining: int
    runs_needed: int
    overs_notation: str
    striker: str | None
    non_striker: str | None
    bowler: str | None
    pending_new_batter: bool
    is_chase_won: bool
    is_innings_complete: bool
    current_over_balls: list[BallEvent] = field(default_factory=list)
    last_delivery: BallEvent | None = None
    outcome: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class EvidenceMatch:
    match_id: int
    date: str
    batting_team: str
    bowling_team: str
    venue: str
    chase_won: bool
    is_tie: bool
    result: str
    year: int
    primary_batter: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class StatsRequest:
    turn_id: str
    snapshot_id: str
    intent: str
    batter: str | None = None
    bowler: str | None = None
    reference_match_id: int | None = None


@dataclass(frozen=True)
class StatsResponse:
    turn_id: str
    snapshot_id: str
    intent: str
    status: Status
    line: str
    source_match_ids: list[int] = field(default_factory=list)
    wins: int | None = None
    sample_size: int | None = None
    ties: int | None = None
    candidates: list[str] = field(default_factory=list)
    evidence: list[EvidenceMatch] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    def to_contract_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "turnId": self.turn_id,
            "snapshotId": self.snapshot_id,
            "intent": self.intent,
            "status": self.status,
            "line": self.line,
            "sourceMatchIds": list(self.source_match_ids),
        }
        if self.wins is not None:
            payload["wins"] = self.wins
        if self.sample_size is not None:
            payload["sampleSize"] = self.sample_size
        if self.ties is not None:
            payload["ties"] = self.ties
        if self.candidates:
            payload["candidates"] = list(self.candidates)
        if self.evidence:
            payload["evidence"] = [item.to_dict() for item in self.evidence]
        if self.details:
            payload["details"] = dict(self.details)
        return payload
