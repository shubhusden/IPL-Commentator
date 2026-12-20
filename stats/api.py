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

import os
import threading
import time
from contextlib import asynccontextmanager
from copy import copy
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from itsdangerous import BadSignature, URLSafeTimedSerializer
from pydantic import BaseModel, ConfigDict, Field, model_validator

from speech import service as speech_service
from speech.service import Greeting, Playback, Speech, require_desk

from .loader import IPLArchive, load_archive

from .console import match_catalog, scorecard, team_head_to_head
from .engine import (
    Discipline,
    Phase,
    Scope,
    StructuredQuery,
    ball_update_line,
    compact_source_labels,
    execute_structured_query,
    match_orientation_line,
)
from .models import ReplayState, StatsRequest, StatsResponse
from .names import SPOKEN_ALIASES, display_player_name, resolve_team, resolve_venue, spoken_player_name
from .parser import parse_question
from .queries import execute_query
from .replay import ReplaySession
from .vikram import handle_vikram_turn

FEATURED_MATCH_IDS: tuple[int, ...] = (1359487, 1304086)
ATTRIBUTION_TEXT = "Data from cricsheet.org"
LICENSE_TEXT = "ODC-By 1.0"


class StrictModel(BaseModel):
    """Reject unknown fields (e.g. sql, cutoffDate, outcome, winner)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LoadMatchPayload(StrictModel):
    openLastTwoOvers: bool = False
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


class VikramTurnPayload(StrictModel):
    """Voice-first Vikram assistant request (eyes-free mode)."""

    turnId: str = Field(..., min_length=1, max_length=128)
    text: str = Field(..., min_length=1, max_length=300)
    mode: Literal["replay", "archive"] = "replay"
    awake: bool = False
    autoCues: bool = False
    pendingMatchIds: list[int] | None = Field(default=None, max_length=25)
    lastSpoken: str | None = Field(default=None, max_length=2000)
    lastSources: list[int] | None = Field(default=None, max_length=2000)


class StatsQueryPayload(StrictModel):
    """Contract request payload (Speech/Console -> Stats)."""

    turnId: str = Field(..., min_length=1, max_length=128)
    snapshotId: str = Field(..., min_length=1, max_length=128)
    intent: str | None = Field(default=None, min_length=1, max_length=64)
    query: str | None = Field(default=None, max_length=300)
    transcript: str | None = Field(default=None, max_length=300)
    mode: Literal["replay", "archive"] = "replay"
    scope: Scope | None = None
    player: str | None = Field(default=None, max_length=100)
    batter: str | None = Field(default=None, max_length=100)
    bowler: str | None = Field(default=None, max_length=100)
    discipline: Discipline | None = None
    metric: str | None = Field(default=None, max_length=40)
    aggregation: str | None = Field(default=None, max_length=32)
    venue: str | None = Field(default=None, max_length=120)
    city: str | None = Field(default=None, max_length=64)
    season: int | None = Field(default=None, ge=2008, le=2026)
    opposition: str | None = Field(default=None, max_length=80)
    innings: int | None = Field(default=None, ge=1, le=2)
    phase: Phase | None = None
    competition: str | None = Field(default=None, max_length=16)
    referenceMatchId: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def check_has_request(self) -> StatsQueryPayload:
        if not (self.intent or self.query or self.transcript):
            raise ValueError("Provide at least one of 'intent', 'query', or 'transcript'.")
        return self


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
        self.catalog = {}
        self.session: ReplaySession | None = None
        self._cached_chase: _CachedChase | None = None

    def ensure_loaded(self) -> tuple[IPLArchive, ReplaySession]:
        if self.archive is not None and self.session is not None:
            return self.archive, self.session

        archive = load_archive(self.data_dir)
        self.catalog = match_catalog(archive)
        for mid, match in self.catalog.items():
            match["featured"] = mid in FEATURED_MATCH_IDS
        session = ReplaySession(archive)
        if self.default_match_id in self.catalog:
            session.load_match(self.default_match_id)
            if self.default_notation is not None:
                try:
                    session.seek_to_notation(self.default_notation)
                except ValueError:
                    pass
        elif self.catalog:
            session.load_match(next(iter(self.catalog)))
        else:
            raise ValueError("No standard chases available for replay.")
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
        visible = st.to_dict()
        visible.pop("total_deliveries")
        roster = set(session.active_roster())
        aliases = [name for name, player in SPOKEN_ALIASES.items()
                   if player in roster or session.archive.player_first_date.get(player, "9999") < st.date]
        return {
            "replay": visible,
            "playerAliases": aliases,
            "roster": [{"id": p, "name": display_player_name(p)} for p in session.active_roster()],
            "card": scorecard(session),
            "match": self.catalog[st.match_id],
            "suggestion": _build_suggestion(st, session),
            "allowedReferenceMatchIds": sorted(session.allowed_reference_match_ids),
            "chasePreviewReady": (
                self._cached_chase is not None
                and self._cached_chase.snapshot_id == st.snapshot_id
            ),
            "attribution": ATTRIBUTION_TEXT,
            "license": LICENSE_TEXT,
        }


_VOICE_CONTROL_INTENTS = frozenset(
    {
        "find_matches",
        "select_match",
        "team_history",
        "read_evidence",
        "navigate",
        "replay_control",
        "set_scope",
        "set_voice",
        "repeat_last",
        "data_gap",
        "matchup_context",
        "compare_players",
        "matchup_leader",
        "fielding_stats",
        "player_profile",
        "pressure_stat",
        "ipl_record",
        "team_record",
        "venue_profile",
        "season_summary",
        "partnership_record",
        "save_line",
        "read_saved",
        "sleep_voice",
    }
)


def _merge_explicit_tool_params(base: StructuredQuery, payload: StatsQueryPayload) -> StructuredQuery:
    """Layer explicit structured parameters from a voice tool or API caller onto a parsed query."""
    data = asdict(base)
    if payload.player:
        data["player"] = payload.player
        data["explicit_player_request"] = True
    if payload.batter:
        data["batter"] = payload.batter
    if payload.bowler:
        data["bowler"] = payload.bowler
    if payload.discipline:
        data["discipline"] = payload.discipline
    if payload.metric:
        data["metric"] = payload.metric
    if payload.aggregation:
        data["aggregation"] = payload.aggregation
    if payload.venue:
        hit = resolve_venue(payload.venue)
        data["venue"] = hit[1] if hit and hit[0] == "venue" else payload.venue
        if hit and hit[0] == "city":
            data["city"] = hit[1]
            data["venue"] = None
    elif payload.city:
        hit = resolve_venue(payload.city)
        data["city"] = hit[1] if hit else payload.city
    if payload.season is not None:
        data["season"] = payload.season
    if payload.opposition:
        data["opposition"] = resolve_team(payload.opposition) or payload.opposition
    if payload.innings is not None:
        data["innings"] = payload.innings
    if payload.phase is not None:
        data["phase"] = payload.phase
    if payload.scope is not None:
        data["scope"] = payload.scope
    if payload.referenceMatchId is not None:
        data["reference_match_id"] = payload.referenceMatchId
    return StructuredQuery(**data)


def _resolve_request(session: ReplaySession, payload: StatsQueryPayload) -> tuple[StructuredQuery, bool]:
    state = session.state()
    raw_text = (payload.query or payload.transcript or "").strip()
    roster = session.active_roster()
    historical = sorted(
        p for p, dt in session.archive.player_first_date.items() if dt < state.date
    )

    if raw_text:
        parsed, auto_orient = parse_question(
            raw_text,
            mode=payload.mode,
            active_roster=roster,
            historical_players=historical,
            all_players=session.archive.all_players,
            striker=state.striker,
            bowler=state.bowler,
            context=session.query_context,
        )
        # Deterministic voice-first commands bypass stale cloud tool defaults (e.g. clarify / current_match).
        if parsed.intent in _VOICE_CONTROL_INTENTS:
            return parsed, False
        has_struct = any(
            v is not None
            for v in (
                payload.player, payload.batter, payload.bowler, payload.discipline,
                payload.metric, payload.venue, payload.city, payload.season,
                payload.opposition, payload.innings, payload.phase, payload.scope,
                payload.referenceMatchId,
            )
        )
        if has_struct:
            merged = _merge_explicit_tool_params(parsed, payload)
            # Never let a cloud tool's scope='current_match' override an explicit historical phrase ("prior to this match").
            if parsed.intent == "player_statistics" and parsed.scope == "replay" and merged.scope == "current_match":
                merged = StructuredQuery(**{**asdict(merged), "scope": "replay"})
            if parsed.intent in {"clarify", "cue"} and payload.intent and payload.intent not in {"auto", "clarify", "repeat", "cue"}:
                merged = StructuredQuery(**{**asdict(merged), "intent": payload.intent})
            elif parsed.intent == "situation" and payload.intent == "head_to_head" and payload.batter and payload.bowler:
                merged = StructuredQuery(**{**asdict(merged), "intent": "head_to_head"})
            if merged.intent == "cue":
                resolved = "closing_line" if state.is_innings_complete else ("recent" if state.cursor else "situation")
                merged = StructuredQuery(**{**asdict(merged), "intent": resolved})
            return merged, auto_orient
        if parsed.intent == "cue":
            resolved = "closing_line" if state.is_innings_complete else ("recent" if state.cursor else "situation")
            return StructuredQuery(**{**asdict(parsed), "intent": resolved}), False
        return parsed, auto_orient

    raw_intent = payload.intent or "clarify"
    if raw_intent == "repeat":
        ctx = session.query_context
        if ctx:
            allowed = {
                "intent", "player", "batter", "bowler", "discipline", "metric", "aggregation",
                "venue", "city", "season", "opposition", "innings", "phase", "competition", "scope",
            }
            return StructuredQuery(**{k: v for k, v in ctx.items() if k in allowed}), False
        return StructuredQuery(intent="chase_history", scope="replay"), False
    if raw_intent == "cue":
        raw_intent = "closing_line" if state.is_innings_complete else ("recent" if state.cursor else "situation")

    venue_val = payload.venue
    city_val = payload.city
    if venue_val:
        hit = resolve_venue(venue_val)
        if hit and hit[0] == "venue":
            venue_val = hit[1]
        elif hit and hit[0] == "city":
            city_val = hit[1]
            venue_val = None
    elif city_val:
        hit = resolve_venue(city_val)
        if hit:
            city_val = hit[1]
    opp_val = resolve_team(payload.opposition) or payload.opposition if payload.opposition else None
    eff_scope: Scope = payload.scope or (
        "archive" if payload.mode == "archive" and raw_intent in {"player_statistics", "head_to_head", "venue"}
        else ("current_match" if raw_intent in {"situation", "recent"} else payload.mode)
    )
    q = StructuredQuery(
        intent=raw_intent,
        player=payload.player,
        batter=payload.batter,
        bowler=payload.bowler,
        discipline=payload.discipline,
        metric=payload.metric,
        aggregation=payload.aggregation,
        venue=venue_val,
        city=city_val,
        season=payload.season,
        opposition=opp_val,
        innings=payload.innings,
        phase=payload.phase,
        competition=payload.competition or "IPL",
        scope=eff_scope,
        reference_match_id=payload.referenceMatchId,
        explicit_player_request=bool(payload.player),
    )
    return q, False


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
    if state.striker and state.bowler and state.legal_balls_bowled % 6:
        return (
            f"How did {spoken_player_name(state.striker)} do against "
            f"{spoken_player_name(state.bowler)} before today?"
        )
    return "Has anyone won from here?"


def _isolate_replays(app: FastAPI, root: _ServiceState, speech: Speech, secret: str):
    """Keep the archive shared, but carry a signed replay position per browser tab."""
    signer = URLSafeTimedSerializer(secret, salt="third-mic-replay-v1")

    @app.middleware("http")
    async def restore_desk(request: Request, call_next):
        path = request.url.path
        if not path.startswith("/replay/") and path not in {"/stats/query", "/speech/lookup", "/speech/audio", "/voice/turn"}:
            return await call_next(request)

        token = request.headers.get("x-replay-state")
        saved = None
        if token and path != "/replay/load":
            try:
                saved = signer.loads(token, max_age=14400)
            except BadSignature:
                return Response("Reopen the match to start a new replay.", status_code=409)

        with root.lock:
            archive, initial = root.ensure_loaded()
            desk = copy(root)
        desk.lock = threading.Lock()
        desk._cached_chase = None
        session = desk.session = ReplaySession(archive)
        if saved:
            mid, cursor, snapshot, references, winners, pending = saved[:6]
            saved_ctx = saved[6] if len(saved) > 6 else None
            state = session.load_match(mid, cursor)
            session._snapshot_id = snapshot
            session.record_evidence(references, chase_winning_ids=winners, balls_remaining=state.balls_remaining)
            session.set_query_context(saved_ctx)
        else:
            session.load_match(initial.match_id, initial.state().cursor)
            pending = None

        voice = copy(speech)
        voice.pending = tuple(pending) if pending else None
        voice.is_current = lambda snap: desk.session.verify_snapshot(snap)
        request.state.desk = desk
        request.state.voice = voice
        response = await call_next(request)
        if response.status_code == 200:
            session = desk.session
            state = session.state()
            response.headers["X-Replay-State"] = signer.dumps([
                state.match_id, state.cursor, state.snapshot_id,
                sorted(session.allowed_reference_match_ids), session.last_chase_winning_ids,
                None if path.startswith("/replay/") else voice.pending,
                session.query_context,
            ])
            response.headers["Cache-Control"] = "no-store"
        return response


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

    def is_current(snapshot: str) -> bool:
        with service.lock:
            return bool(service.session and service.session.verify_snapshot(snapshot))

    speech = Speech(is_current)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        with service.lock:
            service.ensure_loaded()
        try:
            yield
        finally:
            speech.http.close()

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

    secret = os.getenv("THIRD_MIC_SESSION_SECRET", "").strip()
    if secret:
        _isolate_replays(app, service, speech, secret)
    elif os.getenv("VERCEL"):
        raise RuntimeError("Set THIRD_MIC_SESSION_SECRET before deployment.")

    def active_desk(request: Request) -> _ServiceState:
        return getattr(request.state, "desk", service)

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
        limit: int = Query(default=50, ge=1, le=2000),
    ) -> dict[str, Any]:
        with service.lock:
            service.ensure_loaded()
            items = [service.catalog[mid] for mid in FEATURED_MATCH_IDS if mid in service.catalog]
            if not featured_only:
                items.extend(m for mid, m in service.catalog.items() if mid not in FEATURED_MATCH_IDS)
            if season:
                items = [m for m in items if m["season"] == season.strip()]
            if search:
                needle = search.strip().casefold()
                keys = ("team1", "team2", "bat", "bowl", "date", "venue", "city", "matchId")
                items = [m for m in items if any(needle in str(m[k] or "").casefold() for k in keys)]
            return {"matches": items[:limit], "total": len(items), "attribution": ATTRIBUTION_TEXT}

    @app.get("/matches/{match_id}/team-history")
    def get_team_history(
        match_id: int,
        limit: int = Query(default=25, ge=1, le=100),
    ) -> dict[str, Any]:
        with service.lock:
            archive, _session = service.ensure_loaded()
            if match_id not in service.catalog:
                raise HTTPException(
                    status_code=404,
                    detail=f"Match {match_id} not found or lacks standard two innings.",
                )
            history = team_head_to_head(archive, match_id, limit=limit)
            if history is None:
                raise HTTPException(status_code=404, detail=f"Match {match_id} not found.")
            return history

    @app.get("/replay/state")
    def get_replay_state(request: Request) -> dict[str, Any]:
        service = active_desk(request)
        with service.lock:
            _archive, session = service.ensure_loaded()
            return service.replay_payload(session)

    @app.get("/replay/briefing")
    def get_replay_briefing(request: Request) -> dict[str, Any]:
        """Pre-match Playing XI and active batter-vs-bowler briefing (strictly < match date)."""
        from .intelligence import build_match_briefing
        service = active_desk(request)
        with service.lock:
            _archive, session = service.ensure_loaded()
            return build_match_briefing(session)

    def _load_match(
        service: _ServiceState,
        match_id: int,
        *,
        open_last_two_overs: bool = False,
        notation: str | None = None,
        cursor: int | None = None,
    ) -> ReplaySession:
        archive, _ = service.ensure_loaded()
        if match_id not in service.catalog:
            raise HTTPException(
                status_code=404,
                detail=f"Match {match_id} not found or lacks standard two innings.",
            )
        try:
            candidate = ReplaySession(archive)
            candidate.load_match(match_id, cursor=cursor or 0)
            if notation is not None:
                candidate.seek_to_notation(notation)
            elif cursor is None and open_last_two_overs:
                if match_id == 1359487:
                    candidate.seek_to_notation("19.1")
                elif match_id == 1304086:
                    candidate.seek_to_notation("19.0")
                else:
                    inn2 = archive.get_innings_deliveries(match_id, innings=2)
                    max_legal = inn2[-1].legal_ball_number if inn2 else 0
                    open_over = max(0, (max_legal - 1) // 6 - 1)
                    if open_over > 0:
                        candidate.seek_to_notation(f"{open_over}.0")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        service.session = candidate
        service._prepare_chase_cache(candidate)
        return candidate

    @app.post("/replay/load")
    def load_replay_match(request: Request, payload: LoadMatchPayload) -> dict[str, Any]:
        service = active_desk(request)
        with service.lock:
            session = _load_match(
                service,
                payload.matchId,
                open_last_two_overs=payload.openLastTwoOvers,
                notation=payload.notation,
                cursor=payload.cursor,
            )
            return service.replay_payload(session)

    @app.post("/replay/step")
    def step_replay(request: Request, payload: StepPayload) -> dict[str, Any]:
        service = active_desk(request)
        with service.lock:
            _archive, session = service.ensure_loaded()
            session.step(payload.delta)
            service._prepare_chase_cache(session)
            return service.replay_payload(session)

    @app.post("/replay/seek")
    def seek_replay(request: Request, payload: SeekPayload) -> dict[str, Any]:
        service = active_desk(request)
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
    def reset_replay(request: Request, payload: ResetPayload | None = None) -> dict[str, Any]:
        service = active_desk(request)
        with service.lock:
            _archive, session = service.ensure_loaded()
            if payload and payload.notation is not None:
                try:
                    session.seek_to_notation(payload.notation)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
            else:
                session.seek_to_cursor(0)

            service._prepare_chase_cache(session)
            return service.replay_payload(session)

    @app.post("/stats/query")
    def query_stats(request: Request, payload: StatsQueryPayload) -> dict[str, Any]:
        service = active_desk(request)
        started = time.perf_counter()
        with service.lock:
            _archive, session = service.ensure_loaded()
            cached = False
            no_text = not (payload.query or payload.transcript)
            no_extra_filters = not any(
                x is not None for x in (payload.venue, payload.city, payload.season, payload.opposition, payload.innings, payload.phase)
            )

            if not session.verify_snapshot(payload.snapshotId):
                response = StatsResponse(
                    turn_id=payload.turnId,
                    snapshot_id=payload.snapshotId,
                    intent=payload.intent or "auto",
                    status="stale",
                    line="Replay position moved before that answer arrived.",
                )
            elif (
                no_text
                and no_extra_filters
                and payload.intent == "chase_history"
                and service._cached_chase is not None
                and payload.snapshotId == service._cached_chase.snapshot_id
            ):
                hit = service._cached_chase
                base = hit.response
                if base.status == "ok":
                    session.record_evidence(
                        base.source_match_ids,
                        chase_winning_ids=hit.winning_ids,
                        balls_remaining=hit.balls_remaining,
                    )
                    session.set_query_context({"intent": "chase_history", "scope": "replay"})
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
                q, auto_orient = _resolve_request(session, payload)
                response = execute_structured_query(
                    session,
                    payload.turnId,
                    payload.snapshotId,
                    q,
                    service.catalog,
                    auto_orient_h2h=auto_orient,
                )
                # Execute match loads and replay moves inline so the spoken orientation and ticket share one snapshot.
                action = response.details.get("action") if isinstance(response.details, dict) else None
                if isinstance(action, dict) and action.get("type") == "load_match":
                    session = _load_match(
                        service,
                        int(action["matchId"]),
                        open_last_two_overs=bool(action.get("openLastTwoOvers", True)),
                    )
                    new_state = session.state()
                    line = match_orientation_line(session, service.catalog)
                    details = dict(response.details)
                    details.pop("pendingMatches", None)
                    details["loadedReplay"] = service.replay_payload(session)
                    response = StatsResponse(
                        turn_id=response.turn_id,
                        snapshot_id=new_state.snapshot_id,
                        intent="select_match",
                        status="ok",
                        line=line,
                        source_match_ids=[new_state.match_id],
                        details=details,
                    )
                    session.set_query_context({"last_line": line[:220]})
                    # Refresh hosted ticket binding after replacing desk.session.
                elif isinstance(action, dict) and action.get("type") in {"next", "prev", "seek", "reset"}:
                    cmd = str(action["type"])
                    try:
                        if cmd == "next":
                            session.step(1)
                        elif cmd == "prev":
                            session.step(-1)
                        elif cmd == "reset":
                            session.seek_to_cursor(0)
                        elif cmd == "seek" and action.get("notation"):
                            session.seek_to_notation(str(action["notation"]))
                        service._prepare_chase_cache(session)
                        new_state = session.state()
                        line = ball_update_line(session, action=cmd)
                        details = dict(response.details)
                        details["loadedReplay"] = service.replay_payload(session)
                        response = StatsResponse(
                            turn_id=response.turn_id,
                            snapshot_id=new_state.snapshot_id,
                            intent="replay_control",
                            status="ok",
                            line=line,
                            source_match_ids=[new_state.match_id],
                            details=details,
                        )
                    except ValueError as exc:
                        response = StatsResponse(
                            turn_id=response.turn_id,
                            snapshot_id=session.snapshot_id,
                            intent="replay_control",
                            status="no_data",
                            line=str(exc),
                        )
                elif response.intent in {"find_matches", "select_match"} and response.details.get("pendingMatches"):
                    prev_ctx = dict(session.query_context or {})
                    prev_ctx["pending_matches"] = response.details["pendingMatches"][:5]
                    prev_ctx["last_line"] = response.line[:220]
                    session.set_query_context(prev_ctx)
                elif (
                    response.status == "ok"
                    and response.intent not in {"prior_finish", "chase_winners", "closing_line", "repeat_last", "read_evidence", "navigate", "set_scope", "set_voice", "save_line", "read_saved", "sleep_voice"}
                    and not payload.turnId.startswith("__auto")
                ):
                    new_ctx = dict(response.details.get("query") or (session.query_context or {}))
                    new_ctx.pop("pending_matches", None)
                    new_ctx["last_line"] = response.line[:220]
                    if response.source_match_ids:
                        new_ctx["last_sources"] = compact_source_labels(response, service.catalog, limit=5)
                        new_ctx["last_source_count"] = len(response.source_match_ids)
                    session.set_query_context(new_ctx)

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        out = response.to_contract_dict()
        out["timingMs"] = elapsed_ms
        out["cached"] = cached
        return out

    @app.get("/speech/status")
    def voice_status(response: Response):
        response.headers["Cache-Control"] = "no-store"
        key, agent, default_voice = speech_service.config()
        vikram_id = (
            os.getenv("ELEVENLABS_VIKRAM_ID")
            or speech_service.dotenv_values(speech_service.ENV_PATH, interpolate=False).get("ELEVENLABS_VIKRAM_ID")
            or ""
        ).strip()
        return {
            "configured": all((key, agent, default_voice)),
            "vikramAvailable": bool(vikram_id),
            "vikramConfigured": bool(key and vikram_id),
            "sttConfigured": bool(key),
        }

    @app.post("/voice/turn")
    def vikram_turn(request: Request, payload: VikramTurnPayload) -> dict[str, Any]:
        service_obj = active_desk(request)
        voice_obj = getattr(request.state, "voice", speech)
        started = time.perf_counter()
        with service_obj.lock:
            result = handle_vikram_turn(
                service=service_obj,
                turn_id=payload.turnId,
                raw_text=payload.text,
                mode=payload.mode,
                awake=payload.awake,
                auto_cues=payload.autoCues,
                pending_match_ids=payload.pendingMatchIds,
                last_spoken=payload.lastSpoken,
                last_sources=payload.lastSources,
            )
            result["desk"] = service_obj.replay_payload(service_obj.session)
            # Issue a one-use ElevenLabs playback ticket when server TTS is configured.
            key, _agent, _default_voice = speech_service.config()
            vikram_id = (
                os.getenv("ELEVENLABS_VIKRAM_ID")
                or speech_service.dotenv_values(speech_service.ENV_PATH, interpolate=False).get("ELEVENLABS_VIKRAM_ID")
                or ""
            ).strip()
            if key and vikram_id and result.get("spoken"):
                ticket_payload = voice_obj.offer(
                    {
                        "line": result["spoken"],
                        "snapshotId": result["snapshotId"],
                        "status": "ok",
                    }
                )
                result["ticket"] = ticket_payload.get("ticket")
        result["timingMs"] = round((time.perf_counter() - started) * 1000.0, 2)
        return result

    voice = APIRouter(prefix="/speech", dependencies=[Depends(require_desk)])
    voice.post("/session")(speech.connect)

    @voice.post("/greet")
    def greet_voice(payload: Greeting):
        return speech.greet(payload)

    @voice.post("/audio")
    def play_audio(request: Request, payload: Playback):
        return getattr(request.state, "voice", speech).play(payload)

    @voice.post("/transcribe")
    async def transcribe_audio(request: Request):
        return await getattr(request.state, "voice", speech).transcribe(request)

    @voice.post("/lookup")
    def voice_lookup(request: Request, payload: StatsQueryPayload):
        result = query_stats(request, payload)
        return getattr(request.state, "voice", speech).offer(result)

    app.include_router(voice)
    web = Path(__file__).resolve().parent.parent / "web"
    if web.is_dir():
        app.mount("/", StaticFiles(directory=web, html=True), name="desk")
    return app


app = create_app()
