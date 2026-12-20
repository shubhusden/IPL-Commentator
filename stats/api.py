"""FastAPI contract service exposing Third Mic replay and deterministic stats.

Run locally with:
    python -m uvicorn stats.api:app --host 127.0.0.1 --port 8000

Adheres to docs/CONTRACT.md (v1):
- Zero free-form SQL, future dates, or caller-supplied outcomes (extra fields rejected).
- Server derives cutoff date, score, and chase requirements strictly from active ReplaySession.
- Precomputes chase_history on every snapshot transition without mutating allowed references
  until the query is actually served.
"""

from __future__ import annotations

import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .loader import IPLArchive, load_archive
from .models import MatchInfo, ReplayState, StatsRequest, StatsResponse
from .names import spoken_player_name
from .queries import execute_query
from .replay import ReplaySession

FEATURED_MATCH_IDS: tuple[int, ...] = (1359487, 1304086)
ATTRIBUTION_TEXT = "Data from cricsheet.org"
LICENSE_TEXT = "ODC-By 1.0"


class StrictModel(BaseModel):
    """Reject unknown fields (e.g. sql, cutoffDate, outcome, winner)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LoadMatchPayload(StrictModel):
    matchId: int = Field(..., gt=0)
    notation: str | None = Field(default=None, min_length=3, max_length=8)
    cursor: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def check_position_args(self) -> LoadMatchPayload:
        if self.notation is not None and self.cursor is not None:
            raise ValueError("Provide either 'notation' or 'cursor', not both.")
        return self


class StepPayload(StrictModel):
    delta: int = Field(default=1, ge=-300, le=300)


class SeekPayload(StrictModel):
    notation: str | None = Field(default=None, min_length=3, max_length=8)
    cursor: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def check_exactly_one(self) -> SeekPayload:
        if (self.notation is None) == (self.cursor is None):
            raise ValueError("Provide exactly one of 'notation' or 'cursor'.")
        return self


class ResetPayload(StrictModel):
    notation: str | None = Field(default=None, min_length=3, max_length=8)


class StatsQueryPayload(StrictModel):
    """Contract request payload (Speech/Console -> Stats)."""

    turnId: str = Field(..., min_length=1, max_length=128)
    snapshotId: str = Field(..., min_length=1, max_length=128)
    intent: str = Field(..., min_length=1, max_length=64)
    batter: str | None = Field(default=None, max_length=100)
    bowler: str | None = Field(default=None, max_length=100)
    referenceMatchId: int | None = Field(default=None, gt=0)


@dataclass
class _CachedChase:
    snapshot_id: str
    response: StatsResponse
    winning_ids: list[int]
    balls_remaining: int


class _ServiceState:
    """Thread-safe container holding the loaded archive, ReplaySession, and chase cache."""

    def __init__(
        self,
        *,
        data_dir: str | Path | None = None,
        default_match_id: int = 1359487,
        default_notation: str | None = "19.1",
    ) -> None:
        self.data_dir = data_dir
        self.default_match_id = default_match_id
        self.default_notation = default_notation
        self.lock = threading.Lock()
        self.archive: IPLArchive | None = None
        self.session: ReplaySession | None = None
        self._cached_chase: _CachedChase | None = None

    def ensure_loaded(self) -> tuple[IPLArchive, ReplaySession]:
        if self.archive is not None and self.session is not None:
            return self.archive, self.session

        archive = load_archive(self.data_dir)
        session = ReplaySession(archive)
        if archive.get_match_info(self.default_match_id) is not None:
            session.load_match(self.default_match_id)
            if self.default_notation is not None:
                try:
                    session.seek_to_notation(self.default_notation)
                except ValueError:
                    pass
        self.archive = archive
        self.session = session
        self._prepare_chase_cache(session)
        return archive, session

    def _prepare_chase_cache(self, session: ReplaySession) -> None:
        """Precompute chase_history for the current snapshot without granting prior_finish access."""
        self._cached_chase = None
        state = session.state()
        if state.is_innings_complete or state.runs_needed <= 0 or state.balls_remaining <= 0:
            return

        # Snapshot prior evidence state so prewarming never side-effects allowed references.
        prev_allowed = set(session.allowed_reference_match_ids)
        prev_wins = list(session.last_chase_winning_ids)
        prev_balls = dict(session._last_chase_balls_remaining)
        try:
            resp = execute_query(
                session,
                StatsRequest(
                    turn_id="__prewarm__",
                    snapshot_id=state.snapshot_id,
                    intent="chase_history",
                ),
            )
            winning_ids = [
                int(mid) for mid in resp.details.get("winningMatchIds", [])
            ]
            self._cached_chase = _CachedChase(
                snapshot_id=state.snapshot_id,
                response=resp,
                winning_ids=winning_ids,
                balls_remaining=state.balls_remaining,
            )
        finally:
            session._allowed_reference_match_ids = prev_allowed
            session._last_chase_winning_ids = prev_wins
            session._last_chase_balls_remaining = prev_balls

    def replay_payload(self, session: ReplaySession) -> dict[str, Any]:
        st = session.state()
        return {
            "replay": st.to_dict(),
            "suggestion": _build_suggestion(st, session),
            "allowedReferenceMatchIds": sorted(session.allowed_reference_match_ids),
            "chasePreviewReady": (
                self._cached_chase is not None
                and self._cached_chase.snapshot_id == st.snapshot_id
            ),
            "attribution": ATTRIBUTION_TEXT,
            "license": LICENSE_TEXT,
        }


def _build_suggestion(state: ReplayState, session: ReplaySession) -> str:
    """Return one short, silent, zero-leakage prompt suggestion for the commentator."""
    if state.is_innings_complete:
        return "Give me a closing line."
    if state.cursor == 0:
        return "Has anyone won from here?"
    if len(session.last_chase_winning_ids) == 1 and state.balls_remaining <= 6:
        return "How did he finish?"
    if state.runs_needed <= 36 and state.balls_remaining <= 12:
        return "Has anyone won from here?"
    if state.striker and state.bowler:
        return (
            f"How did {spoken_player_name(state.striker)} do against "
            f"{spoken_player_name(state.bowler)} before today?"
        )
    return "Has anyone won from here?"


def _match_summary_dict(info: MatchInfo) -> dict[str, Any]:
    """Replay-safe match summary (explicitly omits winner, result, player_of_match)."""
    return {
        "matchId": info.match_id,
        "season": info.season,
        "date": info.date,
        "matchNumber": info.match_number,
        "venue": info.venue,
        "city": info.city,
        "team1": info.team1,
        "team2": info.team2,
        "battingTeam": info.second_innings_team,
        "bowlingTeam": info.first_innings_team,
        "firstInningsTotal": info.first_innings_total,
        "target": info.first_innings_total + 1,
        "secondInningsDeliveries": info.second_innings_deliveries,
        "featured": info.match_id in FEATURED_MATCH_IDS,
        "isReplay": True,
    }


def create_app(
    *,
    data_dir: str | Path | None = None,
    default_match_id: int = 1359487,
    default_notation: str | None = "19.1",
) -> FastAPI:
    """Build the Third Mic FastAPI application."""
    service = _ServiceState(
        data_dir=data_dir,
        default_match_id=default_match_id,
        default_notation=default_notation,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        with service.lock:
            service.ensure_loaded()
        yield

    app = FastAPI(
        title="Third Mic Stats & Replay API",
        version="0.2.0",
        description=(
            "Deterministic IPL replay and historical stats boundary adhering to "
            "docs/CONTRACT.md (v1). Data from cricsheet.org (ODC-By 1.0)."
        ),
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type"],
    )

    @app.get("/health")
    def health() -> dict[str, Any]:
        with service.lock:
            archive, session = service.ensure_loaded()
            return {
                "status": "ok",
                "dataLoaded": True,
                "matches": int(archive.matches.height),
                "deliveries": int(archive.deliveries.height),
                "matchPlayers": int(archive.match_players.height),
                "activeMatchId": session.match_id,
                "snapshotId": session.snapshot_id,
                "attribution": ATTRIBUTION_TEXT,
                "license": LICENSE_TEXT,
            }

    @app.get("/matches")
    def list_matches(
        featured_only: bool = Query(default=False, alias="featuredOnly"),
        season: str | None = Query(default=None, max_length=16),
        search: str | None = Query(default=None, max_length=64),
        limit: int = Query(default=50, ge=1, le=200),
    ) -> dict[str, Any]:
        with service.lock:
            archive, _session = service.ensure_loaded()

            if featured_only:
                infos = [
                    info
                    for mid in FEATURED_MATCH_IDS
                    if (info := archive.get_match_info(mid)) is not None
                ]
            else:
                infos = []
                seen: set[int] = set()
                for mid in FEATURED_MATCH_IDS:
                    info = archive.get_match_info(mid)
                    if info is not None:
                        infos.append(info)
                        seen.add(mid)
                for info in archive.list_matches():
                    if info.match_id not in seen:
                        infos.append(info)

            if season:
                s_clean = season.strip()
                infos = [i for i in infos if i.season == s_clean]

            if search:
                needle = search.strip().lower()
                infos = [
                    i
                    for i in infos
                    if needle in i.team1.lower()
                    or needle in i.team2.lower()
                    or needle in i.venue.lower()
                    or (i.city and needle in i.city.lower())
                    or needle in str(i.match_id)
                ]

            return {
                "matches": [_match_summary_dict(i) for i in infos[:limit]],
                "total": len(infos),
                "attribution": ATTRIBUTION_TEXT,
            }

    @app.get("/replay/state")
    def get_replay_state() -> dict[str, Any]:
        with service.lock:
            _archive, session = service.ensure_loaded()
            return service.replay_payload(session)

    @app.post("/replay/load")
    def load_replay_match(payload: LoadMatchPayload) -> dict[str, Any]:
        with service.lock:
            archive, session = service.ensure_loaded()
            if archive.get_match_info(payload.matchId) is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"Match {payload.matchId} not found or lacks standard two innings.",
                )
            try:
                session.load_match(payload.matchId, cursor=payload.cursor or 0)
                if payload.notation is not None:
                    session.seek_to_notation(payload.notation)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            service._prepare_chase_cache(session)
            return service.replay_payload(session)

    @app.post("/replay/step")
    def step_replay(payload: StepPayload) -> dict[str, Any]:
        with service.lock:
            _archive, session = service.ensure_loaded()
            session.step(payload.delta)
            service._prepare_chase_cache(session)
            return service.replay_payload(session)

    @app.post("/replay/seek")
    def seek_replay(payload: SeekPayload) -> dict[str, Any]:
        with service.lock:
            _archive, session = service.ensure_loaded()
            try:
                if payload.notation is not None:
                    session.seek_to_notation(payload.notation)
                elif payload.cursor is not None:
                    session.seek_to_cursor(payload.cursor)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            service._prepare_chase_cache(session)
            return service.replay_payload(session)

    @app.post("/replay/reset")
    def reset_replay(payload: ResetPayload | None = None) -> dict[str, Any]:
        with service.lock:
            _archive, session = service.ensure_loaded()
            match_id = session.match_id
            session.load_match(match_id, cursor=0)
            if payload and payload.notation is not None:
                try:
                    session.seek_to_notation(payload.notation)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc

            service._prepare_chase_cache(session)
            return service.replay_payload(session)

    @app.post("/stats/query")
    def query_stats(payload: StatsQueryPayload) -> dict[str, Any]:
        started = time.perf_counter()
        with service.lock:
            _archive, session = service.ensure_loaded()
            cached = False

            if (
                payload.intent == "chase_history"
                and service._cached_chase is not None
                and payload.snapshotId == service._cached_chase.snapshot_id
                and session.verify_snapshot(payload.snapshotId)
            ):
                hit = service._cached_chase
                base = hit.response
                if base.status == "ok":
                    session.record_evidence(
                        base.source_match_ids,
                        chase_winning_ids=hit.winning_ids,
                        balls_remaining=hit.balls_remaining,
                    )
                response = StatsResponse(
                    turn_id=payload.turnId,
                    snapshot_id=base.snapshot_id,
                    intent=base.intent,
                    status=base.status,
                    line=base.line,
                    source_match_ids=base.source_match_ids,
                    wins=base.wins,
                    sample_size=base.sample_size,
                    ties=base.ties,
                    candidates=base.candidates,
                    evidence=base.evidence,
                    details=base.details,
                )
                cached = True
            else:
                response = execute_query(
                    session,
                    StatsRequest(
                        turn_id=payload.turnId,
                        snapshot_id=payload.snapshotId,
                        intent=payload.intent,
                        batter=payload.batter,
                        bowler=payload.bowler,
                        reference_match_id=payload.referenceMatchId,
                    ),
                )

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        out = response.to_contract_dict()
        out["timingMs"] = elapsed_ms
        out["cached"] = cached
        return out

    return app


app = create_app()
