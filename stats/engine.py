"""Unified Polars statistics engine for current-match, H2H, and historical IPL queries."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

import polars as pl

from .console import scorecard
from .loader import format_overs
from .models import EvidenceMatch, StatsRequest, StatsResponse
from .names import (
    CANONICAL_TEAM,
    canonical_team_name,
    display_player_name,
    resolve_player,
    short_team_name,
    spoken_player_name,
)
from .queries import _num_word, execute_query
from .replay import ReplaySession

Scope = Literal["replay", "archive", "current_match"]
Discipline = Literal["batting", "bowling"]
Phase = Literal["powerplay", "middle", "death"]

PHASE_OVERS: dict[str, tuple[int, int]] = {
    "powerplay": (1, 6),
    "middle": (7, 15),
    "death": (16, 20),
}

BATTING_METRICS = frozenset(
    {
        "summary",
        "runs",
        "balls",
        "strike_rate",
        "average",
        "fours",
        "sixes",
        "boundaries",
        "dots",
        "dismissals",
        "highest_score",
        "fifties",
        "hundreds",
        "matches",
        "innings",
    }
)
BOWLING_METRICS = frozenset(
    {
        "summary",
        "wickets",
        "runs_conceded",
        "runs",
        "economy",
        "bowling_average",
        "average",
        "bowling_strike_rate",
        "strike_rate",
        "balls",
        "overs",
        "dots",
        "fours",
        "sixes",
        "wides",
        "noballs",
        "best_figures",
        "matches",
        "innings",
    }
)
H2H_METRICS = frozenset(
    {"summary", "runs", "balls", "dismissals", "strike_rate", "fours", "sixes", "dots", "meetings"}
)


@dataclass(frozen=True)
class StructuredQuery:
    intent: str
    player: str | None = None
    batter: str | None = None
    bowler: str | None = None
    discipline: Discipline | None = None
    metric: str | None = None
    aggregation: str | None = None
    venue: str | None = None
    city: str | None = None
    season: int | None = None
    opposition: str | None = None
    team: str | None = None
    innings: int | None = None
    phase: Phase | None = None
    competition: str = "IPL"
    scope: Scope = "replay"
    reference_match_id: int | None = None
    explicit_player_request: bool = False

    def to_context_dict(self) -> dict[str, Any]:
        raw = asdict(self)
        raw.pop("reference_match_id", None)
        raw.pop("explicit_player_request", None)
        return {k: v for k, v in raw.items() if v is not None}

    def has_filters(self) -> bool:
        return any(
            x is not None
            for x in (self.venue, self.city, self.season, self.opposition, self.innings, self.phase)
        )


def _format_understood(q: StructuredQuery, *, resolved: list[str] | None = None, cutoff_date: str | None = None) -> str:
    parts: list[str] = []
    if resolved:
        parts.append(" vs ".join(resolved))
    elif q.player:
        parts.append(q.player)
    elif q.batter or q.bowler:
        parts.append(" vs ".join(p for p in (q.batter, q.bowler) if p))
    if q.discipline:
        parts.append(q.discipline)
    if q.metric and q.metric != "summary":
        parts.append(q.metric.replace("_", " "))
    if q.venue:
        parts.append(q.venue.split(",")[0])
    elif q.city:
        parts.append(q.city)
    if q.season:
        parts.append(str(q.season))
    if q.opposition:
        parts.append(f"vs {short_team_name(q.opposition)}")
    if q.innings:
        parts.append(f"{'1st' if q.innings == 1 else '2nd'} inn")
    if q.phase:
        parts.append(q.phase)
    if q.scope == "archive":
        parts.append("Archive (through May 2026)")
    elif q.scope == "current_match":
        parts.append("Current match")
    elif cutoff_date:
        parts.append(f"Replay < {cutoff_date}")
    return " · ".join(parts) if parts else q.intent.replace("_", " ")


def _player_pool(session: ReplaySession, scope: Scope, cutoff_date: str) -> tuple[list[str], list[str]]:
    roster = session.active_roster()
    if scope == "archive":
        return roster, session.archive.all_players
    historical = sorted(
        player
        for player, first_date in session.archive.player_first_date.items()
        if first_date < cutoff_date
    )
    return roster, historical


def _apply_scope_and_filters(
    df: pl.DataFrame,
    q: StructuredQuery,
    *,
    cutoff_date: str,
    opposition_col: str,
) -> pl.DataFrame:
    out = df.filter(pl.col("innings") <= 2)
    if q.scope == "replay":
        out = out.filter(pl.col("date") < cutoff_date)
    if q.venue:
        out = out.filter(pl.col("venue_canonical") == q.venue)
    elif q.city:
        out = out.filter(pl.col("city_canonical") == q.city)
    if q.season is not None:
        out = out.filter(pl.col("season_year") == q.season)
    if q.opposition:
        canon_opp = canonical_team_name(q.opposition)
        out = out.filter(pl.col(opposition_col).replace(CANONICAL_TEAM) == canon_opp)
    if q.innings in (1, 2):
        out = out.filter(pl.col("innings") == q.innings)
    if q.phase in PHASE_OVERS:
        lo, hi = PHASE_OVERS[q.phase]
        out = out.filter((pl.col("over") >= lo) & (pl.col("over") <= hi))
    return out


def _filter_phrase(q: StructuredQuery) -> str:
    bits: list[str] = []
    if q.phase == "powerplay":
        bits.append("in the powerplay")
    elif q.phase == "middle":
        bits.append("in middle overs")
    elif q.phase == "death":
        bits.append("at the death")
    if q.innings == 1:
        bits.append("in the first innings")
    elif q.innings == 2:
        bits.append("in chases")
    if q.opposition:
        bits.append(f"against {short_team_name(q.opposition)}")
    if q.venue:
        bits.append(f"at {q.venue.split(',')[0]}")
    elif q.city:
        bits.append(f"in {q.city}")
    if q.season is not None:
        bits.append(f"in {q.season}")
    return (" " + " ".join(bits)) if bits else ""


def _scope_suffix(scope: Scope, *, has_season: bool = False) -> str:
    if scope == "archive":
        return "in the archive" if not has_season else "in the archive"
    return "before this match"


def _season_future_guard(q: StructuredQuery, cutoff_date: str, turn_id: str, snapshot_id: str) -> StatsResponse | None:
    if q.scope != "replay" or q.season is None:
        return None
    cutoff_year = int(cutoff_date[:4])
    if q.season > cutoff_year:
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=snapshot_id,
            intent=q.intent,
            status="no_data",
            line=f"Season {q.season} is after the replay date ({cutoff_date}). Switch to Archive mode to query it.",
            details={"scope": q.scope, "cutoffDate": cutoff_date, "understood": _format_understood(q, cutoff_date=cutoff_date), "query": q.to_context_dict()},
        )
    return None


def _clarify_or_missing_player(
    res,
    *,
    role_label: str,
    turn_id: str,
    snapshot_id: str,
    intent: str,
    q: StructuredQuery,
    cutoff_date: str,
) -> StatsResponse:
    if res.status == "clarify":
        if res.candidates:
            names = [display_player_name(c) for c in res.candidates]
            line = f"Multiple {role_label}s match: {', '.join(names)}. Which one?"
        else:
            line = f"Which {role_label} did you mean? Please give the name."
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=snapshot_id,
            intent=intent,
            status="clarify",
            line=line,
            candidates=res.candidates,
            details={"scope": q.scope, "cutoffDate": cutoff_date if q.scope == "replay" else None, "understood": _format_understood(q, cutoff_date=cutoff_date)},
        )
    scope_txt = "in the archive" if q.scope == "archive" else "before this game"
    return StatsResponse(
        turn_id=turn_id,
        snapshot_id=snapshot_id,
        intent=intent,
        status="no_data",
        line=f"Could not match that {role_label} {scope_txt}.",
        details={"scope": q.scope, "cutoffDate": cutoff_date if q.scope == "replay" else None, "understood": _format_understood(q, cutoff_date=cutoff_date)},
    )


def _match_player_response(
    session: ReplaySession,
    turn_id: str,
    q: StructuredQuery,
    *,
    player_id: str,
    discipline: Discipline,
) -> StatsResponse:
    state = session.state()
    card = scorecard(session)
    name = display_player_name(player_id)
    inn1 = card["firstInnings"]
    key = "batters" if discipline == "batting" else "bowlers"

    # Search visible 2nd innings first, then completed 1st innings (zero chase leakage).
    found = next((p for p in card[key] if p["id"] == player_id), None)
    if found is None:
        found = next((p for p in inn1[key] if p["id"] == player_id), None)

    metric = q.metric or "summary"
    if found is None:
        label = "batting" if discipline == "batting" else "bowling"
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=state.snapshot_id,
            intent=q.intent,
            status="no_data",
            line=f"No {label} figures for {name} in this match yet.",
            details={
                "player": player_id,
                "scope": "current_match",
                "understood": _format_understood(q, resolved=[name], cutoff_date=state.date),
                "query": q.to_context_dict(),
            },
        )

    inn_num = found["innings"]
    inn_tag = " in the first innings" if inn_num == 1 else ""
    if discipline == "batting":
        runs = found["runs"]
        balls = found["balls"]
        fours = found["fours"]
        sixes = found["sixes"]
        dots = found["dots"]
        sr = found["strikeRate"]
        dismissal = found["dismissal"]
        f_word = "four" if fours == 1 else "fours"
        s_word = "six" if sixes == 1 else "sixes"

        if metric == "strike_rate":
            sr_txt = f"{sr:.1f}" if sr is not None else "N/A"
            line = f"{name}'s strike rate{inn_tag} is {sr_txt} ({runs} off {balls})."
        elif metric == "sixes":
            line = f"{name} hit {sixes} {s_word}{inn_tag} ({runs} off {balls})."
        elif metric == "fours":
            line = f"{name} hit {fours} {f_word}{inn_tag} ({runs} off {balls})."
        elif metric == "boundaries":
            line = f"{name} hit {fours + sixes} boundaries{inn_tag}: {fours} {f_word} and {sixes} {s_word}."
        elif metric == "dots":
            d_word = "dot ball" if dots == 1 else "dot balls"
            line = f"{name} played {dots} {d_word}{inn_tag} ({runs} off {balls})."
        elif metric == "balls":
            b_word = "ball" if balls == 1 else "balls"
            line = f"{name} faced {balls} {b_word}{inn_tag} for {runs}."
        elif metric == "dismissals":
            line = f"{name} was dismissed ({dismissal}){inn_tag} for {runs} off {balls}." if dismissal else f"{name} is not out on {runs} off {balls}{inn_tag}."
        else:
            out_txt = f" ({dismissal})" if dismissal and inn_num == 1 else ""
            if inn_num == 1:
                line = f"{name} scored {runs} off {balls}{out_txt} in the first innings, including {fours} {f_word} and {sixes} {s_word}."
            else:
                line = f"{name} has {runs} off {balls}, including {fours} {f_word} and {sixes} {s_word}."
        proof = line
    else:
        runs = found["runs"]
        balls = found["balls"]
        wkts = found["wickets"]
        overs = found["overs"]
        econ = found["economy"]
        dots = found["dots"]
        if metric == "economy":
            econ_txt = f"{econ:.2f}" if econ is not None else "N/A"
            line = f"{name}'s economy{inn_tag} is {econ_txt} ({wkts} for {runs} in {overs} overs)."
        elif metric == "wickets":
            w_word = "wicket" if wkts == 1 else "wickets"
            line = f"{name} has {wkts} {w_word}{inn_tag} for {runs} in {overs} overs."
        elif metric == "dots":
            d_word = "dot ball" if dots == 1 else "dot balls"
            line = f"{name} bowled {dots} {d_word}{inn_tag} ({wkts} for {runs} in {overs} overs)."
        elif metric == "runs_conceded":
            line = f"{name} has conceded {runs} runs{inn_tag} in {overs} overs ({wkts} wicket{'s' if wkts != 1 else ''})."
        elif metric == "overs":
            line = f"{name} has bowled {overs} overs{inn_tag} ({wkts} for {runs})."
        elif metric == "fours":
            line = f"{name} has conceded {found['fours']} four{'s' if found['fours'] != 1 else ''}{inn_tag} ({wkts} for {runs} in {overs} overs)."
        elif metric == "sixes":
            line = f"{name} has conceded {found['sixes']} six{'es' if found['sixes'] != 1 else ''}{inn_tag} ({wkts} for {runs} in {overs} overs)."
        elif metric == "wides":
            line = f"{name} bowled {found['wides']} wide{'s' if found['wides'] != 1 else ''}{inn_tag}."
        elif metric == "noballs":
            line = f"{name} bowled {found['noballs']} no-ball{'s' if found['noballs'] != 1 else ''}{inn_tag}."
        else:
            line = f"{name} has {wkts} for {runs} in {overs} overs{inn_tag}."
        proof = line

    note = (
        "Current match · completed first innings."
        if inn_num == 1
        else "Current chase · played balls only."
    )
    row = {
        "match_id": state.match_id,
        "date": state.date,
        "batting_team": state.bowling_team if inn_num == 1 else state.batting_team,
        "bowling_team": state.batting_team if inn_num == 1 else state.bowling_team,
        "venue": state.venue,
        "summary": proof,
    }
    ctx_q = StructuredQuery(
        **{
            **asdict(q),
            "intent": "match_player",
            "player": player_id,
            "discipline": discipline,
            "scope": "current_match",
        }
    )
    return StatsResponse(
        turn_id=turn_id,
        snapshot_id=state.snapshot_id,
        intent=q.intent,
        status="ok",
        line=line,
        source_match_ids=[state.match_id],
        details={
            "player": player_id,
            "playerName": name,
            "innings": inn_num,
            "scope": "current_match",
            "stats": found,
            "rows": [row],
            "note": note,
            "understood": _format_understood(ctx_q, resolved=[name], cutoff_date=state.date),
            "query": ctx_q.to_context_dict(),
        },
    )


def _historical_player_response(
    session: ReplaySession,
    turn_id: str,
    q: StructuredQuery,
    *,
    player_id: str,
    discipline: Discipline,
) -> StatsResponse:
    state = session.state()
    cutoff = state.date
    name = display_player_name(player_id)
    role_col = "batter" if discipline == "batting" else "bowler"
    opp_col = "bowling_team" if discipline == "batting" else "batting_team"

    if discipline == "batting":
        player_rows = session.archive.deliveries.filter(
            (pl.col("batter") == player_id) | (pl.col("non_striker") == player_id)
        )
    else:
        player_rows = session.archive.deliveries.filter(pl.col("bowler") == player_id)

    filtered = _apply_scope_and_filters(player_rows, q, cutoff_date=cutoff, opposition_col=opp_col)

    ctx_q = StructuredQuery(
        **{
            **asdict(q),
            "intent": "player_statistics",
            "player": player_id,
            "discipline": discipline,
            "scope": "archive" if q.scope == "archive" else "replay",
        }
    )

    if discipline == "batting":
        bat_df = filtered.filter(pl.col("batter") == player_id)
        # Count dismissals where this player was actually dismissed (incl. run out at non-striker end).
        dismissed_df = filtered.filter(
            pl.col("is_wicket_lost") & (pl.col("player_dismissed") == player_id)
        )
        if bat_df.is_empty() and dismissed_df.is_empty():
            return StatsResponse(
                turn_id=turn_id,
                snapshot_id=state.snapshot_id,
                intent=ctx_q.intent,
                status="no_data",
                line=f"No IPL batting records for {name}{_filter_phrase(ctx_q)} {_scope_suffix(ctx_q.scope)}.",
                details={
                    "player": player_id,
                    "scope": ctx_q.scope,
                    "cutoffDate": cutoff if ctx_q.scope == "replay" else None,
                    "understood": _format_understood(ctx_q, resolved=[name], cutoff_date=cutoff),
                    "query": ctx_q.to_context_dict(),
                },
            )
        runs = int(bat_df["runs_off_bat"].sum()) if not bat_df.is_empty() else 0
        balls = int(bat_df["is_batter_ball"].sum()) if not bat_df.is_empty() else 0
        fours = int((bat_df["runs_off_bat"] == 4).sum()) if not bat_df.is_empty() else 0
        sixes = int((bat_df["runs_off_bat"] == 6).sum()) if not bat_df.is_empty() else 0
        dots = int(bat_df["is_dot_ball"].sum()) if not bat_df.is_empty() else 0
        dismissals = int(dismissed_df.height)
        sr = round(runs * 100.0 / balls, 1) if balls > 0 else None
        avg = round(runs / dismissals, 2) if dismissals > 0 else None

        by_match = (
            bat_df.group_by("match_id", "date", "batting_team", "bowling_team", "venue_canonical")
            .agg(
                [
                    pl.col("runs_off_bat").sum().alias("total"),
                    pl.col("is_batter_ball").sum().alias("balls"),
                    (pl.col("runs_off_bat") == 4).sum().alias("fours"),
                    (pl.col("runs_off_bat") == 6).sum().alias("sixes"),
                    pl.col("is_dot_ball").sum().alias("dots"),
                ]
            )
            .sort(["date", "match_id"], descending=True)
        )
        # Ensure matches where player was dismissed facing 0 balls still appear in source IDs.
        dismiss_mids = set(int(x) for x in dismissed_df["match_id"].unique().to_list()) if not dismissed_df.is_empty() else set()
        bat_mids = set(int(x) for x in by_match["match_id"].to_list()) if not by_match.is_empty() else set()
        source_ids = sorted(bat_mids | dismiss_mids)
        innings_count = len(source_ids)
        match_count = len(source_ids)

        hs = int(by_match["total"].max()) if not by_match.is_empty() else 0
        fifties = int(((by_match["total"] >= 50) & (by_match["total"] < 100)).sum()) if not by_match.is_empty() else 0
        hundreds = int((by_match["total"] >= 100).sum()) if not by_match.is_empty() else 0

        rows = by_match.rename({"venue_canonical": "venue"}).to_dicts()
        for row in rows:
            row["summary"] = f"{name} · {row['total']} ({row['balls']})"

        metric = ctx_q.metric or "runs"
        filt = _filter_phrase(ctx_q)
        scope_txt = _scope_suffix(ctx_q.scope)
        m_word = "match" if match_count == 1 else "matches"
        has_verb = "has" if ctx_q.scope == "archive" else "had"

        if metric == "runs" and not filt and ctx_q.scope == "replay":
            line = f"{name} had {runs:,} IPL runs before this match."
        elif metric == "strike_rate":
            sr_txt = f"{sr:.1f}" if sr is not None else "N/A"
            line = f"{name}'s IPL strike rate{filt} {scope_txt} is {sr_txt} ({runs:,} runs off {balls:,} balls, {match_count} {m_word})."
        elif metric == "average":
            avg_txt = f"{avg:.2f}" if avg is not None else "not dismissed"
            line = f"{name}'s IPL batting average{filt} {scope_txt} is {avg_txt} ({runs:,} runs, {dismissals} dismissal{'s' if dismissals != 1 else ''}, {match_count} {m_word})."
        elif metric == "sixes":
            line = f"{name} {has_verb} {sixes:,} IPL six{'es' if sixes != 1 else ''}{filt} {scope_txt} ({match_count} {m_word})."
        elif metric == "fours":
            line = f"{name} {has_verb} {fours:,} IPL four{'s' if fours != 1 else ''}{filt} {scope_txt} ({match_count} {m_word})."
        elif metric == "boundaries":
            line = f"{name} {has_verb} {fours + sixes:,} IPL boundaries ({fours:,} fours, {sixes:,} sixes){filt} {scope_txt} ({match_count} {m_word})."
        elif metric == "dots":
            line = f"{name} faced {dots:,} dot ball{'s' if dots != 1 else ''}{filt} {scope_txt} ({match_count} {m_word})."
        elif metric == "balls":
            line = f"{name} faced {balls:,} ball{'s' if balls != 1 else ''}{filt} {scope_txt} ({runs:,} runs, {match_count} {m_word})."
        elif metric == "dismissals":
            line = f"{name} was dismissed {dismissals:,} time{'s' if dismissals != 1 else ''}{filt} {scope_txt} ({match_count} {m_word})."
        elif metric == "highest_score":
            line = f"{name}'s highest IPL score{filt} {scope_txt} is {hs} ({match_count} {m_word})."
        elif metric == "fifties":
            line = f"{name} {has_verb} {fifties} IPL fift{'y' if fifties == 1 else 'ies'}{filt} {scope_txt} ({match_count} {m_word})."
        elif metric == "hundreds":
            line = f"{name} {has_verb} {hundreds} IPL centur{'y' if hundreds == 1 else 'ies'}{filt} {scope_txt} ({match_count} {m_word})."
        elif metric in {"matches", "innings"}:
            line = f"{name} batted in {innings_count} IPL {m_word}{filt} {scope_txt} ({runs:,} runs)."
        elif metric == "summary":
            sr_txt = f"{sr:.1f}" if sr is not None else "N/A"
            line = f"{name} {has_verb} {runs:,} IPL runs off {balls:,} balls (SR {sr_txt}, {fours:,} fours, {sixes:,} sixes){filt} {scope_txt} ({match_count} {m_word})."
        else:
            line = f"{name} {has_verb} {runs:,} IPL runs{filt} {scope_txt} ({match_count} {m_word})."

        if ctx_q.scope == "replay" and not filt:
            session.record_evidence(source_ids)
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=state.snapshot_id,
            intent=ctx_q.intent,
            status="ok",
            line=line,
            source_match_ids=source_ids,
            details={
                "player": player_id,
                "playerName": name,
                "discipline": "batting",
                "metric": metric,
                "scope": ctx_q.scope,
                "cutoffDate": cutoff if ctx_q.scope == "replay" else None,
                "runs": runs,
                "balls": balls,
                "fours": fours,
                "sixes": sixes,
                "dots": dots,
                "dismissals": dismissals,
                "strikeRate": sr,
                "average": avg,
                "highestScore": hs,
                "fifties": fifties,
                "hundreds": hundreds,
                "matches": match_count,
                "innings": innings_count,
                "rows": rows,
                "note": f"{name} · {'full IPL archive (through May 2026)' if ctx_q.scope == 'archive' else 'earlier IPL matches before ' + cutoff}. Super overs excluded.",
                "understood": _format_understood(ctx_q, resolved=[name], cutoff_date=cutoff),
                "query": ctx_q.to_context_dict(),
            },
        )

    # Bowling historical statistics
    if filtered.is_empty():
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=state.snapshot_id,
            intent=ctx_q.intent,
            status="no_data",
            line=f"No IPL bowling records for {name}{_filter_phrase(ctx_q)} {_scope_suffix(ctx_q.scope)}.",
            details={
                "player": player_id,
                "scope": ctx_q.scope,
                "cutoffDate": cutoff if ctx_q.scope == "replay" else None,
                "understood": _format_understood(ctx_q, resolved=[name], cutoff_date=cutoff),
                "query": ctx_q.to_context_dict(),
            },
        )
    wkts = int(filtered["is_bowler_wicket"].sum())
    runs_conceded = int(filtered["bowler_runs"].sum())
    balls = int(filtered["is_legal"].sum())
    dots = int(filtered["is_dot_ball"].sum())
    fours = int((filtered["runs_off_bat"] == 4).sum())
    sixes = int((filtered["runs_off_bat"] == 6).sum())
    wides = int((filtered["wides"] > 0).sum())
    noballs = int((filtered["noballs"] > 0).sum())
    overs = format_overs(balls)
    econ = round(runs_conceded * 6.0 / balls, 2) if balls > 0 else None
    b_avg = round(runs_conceded / wkts, 2) if wkts > 0 else None
    b_sr = round(balls / wkts, 1) if wkts > 0 else None

    by_match = (
        filtered.group_by("match_id", "date", "batting_team", "bowling_team", "venue_canonical")
        .agg(
            [
                pl.col("is_bowler_wicket").sum().alias("total"),
                pl.col("bowler_runs").sum().alias("runs"),
                pl.col("is_legal").sum().alias("balls"),
                pl.col("is_dot_ball").sum().alias("dots"),
            ]
        )
        .sort(["date", "match_id"], descending=True)
    )
    source_ids = sorted(int(mid) for mid in by_match["match_id"].to_list())
    match_count = len(source_ids)
    best_row = by_match.sort(["total", "runs"], descending=[True, False]).row(0, named=True)
    best_figures = f"{int(best_row['total'])}/{int(best_row['runs'])}"

    rows = by_match.rename({"venue_canonical": "venue"}).to_dicts()
    for row in rows:
        row["summary"] = f"{name} · {row['total']}/{row['runs']} ({format_overs(int(row['balls']))})"

    metric = ctx_q.metric or "wickets"
    filt = _filter_phrase(ctx_q)
    scope_txt = _scope_suffix(ctx_q.scope)
    m_word = "match" if match_count == 1 else "matches"
    has_verb = "has" if ctx_q.scope == "archive" else "had"

    if metric == "wickets" and not filt and ctx_q.scope == "replay":
        line = f"{name} had {wkts:,} IPL wickets before this match."
    elif metric == "economy":
        econ_txt = f"{econ:.2f}" if econ is not None else "N/A"
        line = f"{name}'s IPL economy{filt} {scope_txt} is {econ_txt} ({wkts:,} wickets for {runs_conceded:,} in {overs} overs, {match_count} {m_word})."
    elif metric in {"bowling_average", "average"}:
        avg_txt = f"{b_avg:.2f}" if b_avg is not None else "no wickets"
        line = f"{name}'s IPL bowling average{filt} {scope_txt} is {avg_txt} ({wkts:,} wickets for {runs_conceded:,}, {match_count} {m_word})."
    elif metric in {"bowling_strike_rate", "strike_rate"}:
        sr_txt = f"{b_sr:.1f}" if b_sr is not None else "no wickets"
        line = f"{name}'s IPL bowling strike rate{filt} {scope_txt} is {sr_txt} ({balls:,} balls, {wkts:,} wickets, {match_count} {m_word})."
    elif metric in {"runs_conceded", "runs"}:
        line = f"{name} conceded {runs_conceded:,} IPL runs{filt} {scope_txt} in {overs} overs ({wkts:,} wickets, {match_count} {m_word})."
    elif metric == "dots":
        line = f"{name} bowled {dots:,} dot ball{'s' if dots != 1 else ''}{filt} {scope_txt} ({match_count} {m_word})."
    elif metric == "overs":
        line = f"{name} bowled {overs} overs{filt} {scope_txt} ({wkts:,} wickets, {match_count} {m_word})."
    elif metric == "balls":
        line = f"{name} bowled {balls:,} legal ball{'s' if balls != 1 else ''}{filt} {scope_txt} ({wkts:,} wickets, {match_count} {m_word})."
    elif metric == "wides":
        line = f"{name} bowled {wides:,} wide{'s' if wides != 1 else ''}{filt} {scope_txt} ({match_count} {m_word})."
    elif metric == "noballs":
        line = f"{name} bowled {noballs:,} no-ball{'s' if noballs != 1 else ''}{filt} {scope_txt} ({match_count} {m_word})."
    elif metric == "fours":
        line = f"{name} conceded {fours:,} four{'s' if fours != 1 else ''}{filt} {scope_txt} ({match_count} {m_word})."
    elif metric == "sixes":
        line = f"{name} conceded {sixes:,} six{'es' if sixes != 1 else ''}{filt} {scope_txt} ({match_count} {m_word})."
    elif metric == "best_figures":
        line = f"{name}'s best IPL bowling figures{filt} {scope_txt} are {best_figures} ({match_count} {m_word})."
    elif metric in {"matches", "innings"}:
        line = f"{name} bowled in {match_count} IPL {m_word}{filt} {scope_txt} ({wkts:,} wickets)."
    elif metric == "summary":
        econ_txt = f"{econ:.2f}" if econ is not None else "N/A"
        line = f"{name} {has_verb} {wkts:,} wickets for {runs_conceded:,} in {overs} overs (econ {econ_txt}){filt} {scope_txt} ({match_count} {m_word})."
    else:
        line = f"{name} {has_verb} {wkts:,} IPL wickets{filt} {scope_txt} ({match_count} {m_word})."

    return StatsResponse(
        turn_id=turn_id,
        snapshot_id=state.snapshot_id,
        intent=ctx_q.intent,
        status="ok",
        line=line,
        source_match_ids=source_ids,
        details={
            "player": player_id,
            "playerName": name,
            "discipline": "bowling",
            "metric": metric,
            "scope": ctx_q.scope,
            "cutoffDate": cutoff if ctx_q.scope == "replay" else None,
            "wickets": wkts,
            "runsConceded": runs_conceded,
            "balls": balls,
            "overs": overs,
            "economy": econ,
            "average": b_avg,
            "strikeRate": b_sr,
            "dots": dots,
            "fours": fours,
            "sixes": sixes,
            "wides": wides,
            "noballs": noballs,
            "bestFigures": best_figures,
            "matches": match_count,
            "innings": match_count,
            "rows": rows,
            "note": f"{name} · {'full IPL archive (through May 2026)' if ctx_q.scope == 'archive' else 'earlier IPL matches before ' + cutoff}. Super overs excluded.",
            "understood": _format_understood(ctx_q, resolved=[name], cutoff_date=cutoff),
            "query": ctx_q.to_context_dict(),
        },
    )


def _orient_h2h_pair(session: ReplaySession, a_id: str, b_id: str, cutoff: str, scope: Scope) -> tuple[str, str]:
    """If speaker didn't specify roles ('A vs B'), keep the direction with deliveries."""
    base = session.archive.deliveries.filter(pl.col("innings") <= 2)
    if scope == "replay":
        base = base.filter(pl.col("date") < cutoff)
    ab = base.filter((pl.col("batter") == a_id) & (pl.col("bowler") == b_id)).height
    if ab > 0:
        return a_id, b_id
    ba = base.filter((pl.col("batter") == b_id) & (pl.col("bowler") == a_id)).height
    if ba > 0:
        return b_id, a_id
    return a_id, b_id


def _head_to_head_response(
    session: ReplaySession,
    turn_id: str,
    q: StructuredQuery,
    *,
    auto_orient: bool = False,
) -> StatsResponse:
    state = session.state()
    cutoff = state.date
    roster, pool = _player_pool(session, q.scope, cutoff)

    batter_res = resolve_player(q.batter, active_roster=roster, historical_players=pool)
    if batter_res.status != "ok" or batter_res.player_id is None:
        return _clarify_or_missing_player(
            batter_res, role_label="batter", turn_id=turn_id, snapshot_id=state.snapshot_id, intent="head_to_head", q=q, cutoff_date=cutoff
        )

    bowler_res = resolve_player(q.bowler, active_roster=roster, historical_players=pool)
    if bowler_res.status != "ok" or bowler_res.player_id is None:
        return _clarify_or_missing_player(
            bowler_res, role_label="bowler", turn_id=turn_id, snapshot_id=state.snapshot_id, intent="head_to_head", q=q, cutoff_date=cutoff
        )

    batter_id = batter_res.player_id
    bowler_id = bowler_res.player_id
    if auto_orient:
        batter_id, bowler_id = _orient_h2h_pair(session, batter_id, bowler_id, cutoff, q.scope)

    eff_scope: Scope = "archive" if q.scope == "archive" else "replay"
    ctx_q = StructuredQuery(
        **{
            **asdict(q),
            "intent": "head_to_head",
            "player": None,
            "batter": batter_id,
            "bowler": bowler_id,
            "scope": eff_scope,
        }
    )

    df = session.archive.deliveries.filter(
        (pl.col("batter") == batter_id) & (pl.col("bowler") == bowler_id)
    )
    df = _apply_scope_and_filters(df, ctx_q, cutoff_date=cutoff, opposition_col="bowling_team")
    df = df.sort(["date", "match_id", "innings", "over", "ball_in_over"])

    batter_short = spoken_player_name(batter_id)
    bowler_short = spoken_player_name(bowler_id)
    batter_full = display_player_name(batter_id)
    bowler_full = display_player_name(bowler_id)
    filt = _filter_phrase(ctx_q)
    scope_txt = _scope_suffix(eff_scope)

    if df.is_empty():
        line = (
            f"No earlier IPL deliveries between {batter_short} and {bowler_short}{filt}."
            if eff_scope == "replay"
            else f"No IPL deliveries between {batter_short} and {bowler_short}{filt} in the archive."
        )
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=state.snapshot_id,
            intent="head_to_head",
            status="no_data",
            line=line,
            details={
                "batter": batter_id,
                "bowler": bowler_id,
                "scope": eff_scope,
                "cutoffDate": cutoff if eff_scope == "replay" else None,
                "understood": _format_understood(ctx_q, resolved=[batter_full, bowler_full], cutoff_date=cutoff),
                "query": ctx_q.to_context_dict(),
            },
        )

    runs = int(df["runs_off_bat"].sum())
    balls = int(df["is_batter_ball"].sum())
    dismissals = int(df["is_bowler_wicket"].sum())
    fours = int((df["runs_off_bat"] == 4).sum())
    sixes = int((df["runs_off_bat"] == 6).sum())
    dots = int(df["is_dot_ball"].sum())
    sr = round(runs * 100.0 / balls, 1) if balls > 0 else None
    source_ids = sorted(int(mid) for mid in df["match_id"].unique().to_list())
    meetings = len(source_ids)
    last_ball = df.row(df.height - 1, named=True)
    dismissed_prev_ball = bool(last_ball["is_bowler_wicket"])

    metric = ctx_q.metric or "summary"
    d_word = "dismissal" if dismissals == 1 else "dismissals"
    if metric == "summary" and not filt and eff_scope == "replay":
        line = (
            f"{_num_word(runs, capitalize=True)} {'run' if runs == 1 else 'runs'} "
            f"from {_num_word(balls)} {'ball' if balls == 1 else 'balls'}, "
            f"{_num_word(dismissals)} {d_word}."
        )
        if dismissed_prev_ball:
            line += f" {bowler_short} got him out on their previous delivery."
    elif metric == "dismissals":
        t_word = "time" if dismissals == 1 else "times"
        line = f"{bowler_full} has dismissed {batter_full} {dismissals} {t_word}{filt} in {balls} balls ({runs} runs) {scope_txt}."
    elif metric == "strike_rate":
        sr_txt = f"{sr:.1f}" if sr is not None else "N/A"
        line = f"{batter_full} strikes at {sr_txt} against {bowler_full}{filt} ({runs} runs off {balls} balls, {dismissals} {d_word}) {scope_txt}."
    elif metric == "sixes":
        line = f"{batter_full} hit {sixes} six{'es' if sixes != 1 else ''} off {bowler_full}{filt} ({runs} runs off {balls} balls) {scope_txt}."
    elif metric == "fours":
        line = f"{batter_full} hit {fours} four{'s' if fours != 1 else ''} off {bowler_full}{filt} ({runs} runs off {balls} balls) {scope_txt}."
    elif metric == "dots":
        line = f"{batter_full} played {dots} dot ball{'s' if dots != 1 else ''} against {bowler_full}{filt} ({runs} runs off {balls} balls) {scope_txt}."
    elif metric == "meetings":
        line = f"{batter_full} and {bowler_full} met in {meetings} IPL match{'es' if meetings != 1 else ''}{filt} {scope_txt} ({runs} runs off {balls} balls, {dismissals} {d_word})."
    elif metric == "runs":
        line = f"{batter_full} has {runs} run{'s' if runs != 1 else ''} off {balls} ball{'s' if balls != 1 else ''} against {bowler_full}{filt}, {dismissals} {d_word} {scope_txt}."
    elif metric == "balls":
        line = f"{batter_full} faced {balls} ball{'s' if balls != 1 else ''} from {bowler_full}{filt} ({runs} runs, {dismissals} {d_word}) {scope_txt}."
    else:
        sr_txt = f"{sr:.1f}" if sr is not None else "N/A"
        line = (
            f"{batter_full} vs {bowler_full}{filt}: {runs} runs off {balls} balls "
            f"(SR {sr_txt}, {dismissals} {d_word}, {fours} fours, {sixes} sixes, {dots} dots) {scope_txt}."
        )

    evidence: list[EvidenceMatch] = []
    for mid in source_ids:
        mrec = session.archive.get_match_outcome_record(mid)
        if mrec is None:
            continue
        mdf = df.filter(pl.col("match_id") == mid)
        m_runs = int(mdf["runs_off_bat"].sum())
        m_balls = int(mdf["is_batter_ball"].sum())
        evidence.append(
            EvidenceMatch(
                match_id=mid,
                date=str(mrec["date"]),
                batting_team=str(mdf["batting_team"][0]),
                bowling_team=str(mdf["bowling_team"][0]),
                venue=str(mrec["venue_canonical"]),
                chase_won=False,
                is_tie=False,
                result=str(mrec["result"]),
                year=int(str(mrec["date"])[:4]),
                primary_batter=batter_id,
                details={
                    "runs": m_runs,
                    "balls": m_balls,
                    "dismissals": int(mdf["is_bowler_wicket"].sum()),
                    "fours": int((mdf["runs_off_bat"] == 4).sum()),
                    "sixes": int((mdf["runs_off_bat"] == 6).sum()),
                    "dots": int(mdf["is_dot_ball"].sum()),
                    "strikeRate": round(m_runs * 100.0 / m_balls, 1) if m_balls > 0 else None,
                },
            )
        )

    if eff_scope == "replay":
        session.record_evidence(source_ids)

    return StatsResponse(
        turn_id=turn_id,
        snapshot_id=state.snapshot_id,
        intent="head_to_head",
        status="ok",
        line=line,
        source_match_ids=source_ids,
        evidence=evidence,
        details={
            "batter": batter_id,
            "bowler": bowler_id,
            "batterSpoken": batter_short,
            "bowlerSpoken": bowler_short,
            "batterName": batter_full,
            "bowlerName": bowler_full,
            "runs": runs,
            "balls": balls,
            "dismissals": dismissals,
            "fours": fours,
            "sixes": sixes,
            "dots": dots,
            "meetings": meetings,
            "dismissedOnPreviousDelivery": dismissed_prev_ball,
            "strikeRate": sr,
            "scope": eff_scope,
            "cutoffDate": cutoff if eff_scope == "replay" else None,
            "note": f"{'Full IPL archive (through May 2026)' if eff_scope == 'archive' else 'Earlier IPL meetings before ' + cutoff} · batter runs exclude extras.",
            "understood": _format_understood(ctx_q, resolved=[batter_full, bowler_full], cutoff_date=cutoff),
            "query": ctx_q.to_context_dict(),
        },
    )


def _venue_history_response(session: ReplaySession, turn_id: str, q: StructuredQuery, catalog: dict) -> StatsResponse:
    state = session.state()
    cutoff = state.date
    eff_scope: Scope = "archive" if q.scope == "archive" else "replay"
    target_venue = q.venue
    target_city = q.city
    if not target_venue and not target_city:
        target_venue = catalog[state.match_id]["venue"]
        # Use canonical venue for matching legacy/renamed grounds in replay venue history.
        mrec = session.archive.get_match_outcome_record(state.match_id)
        if mrec:
            target_venue = str(mrec["venue_canonical"])

    # If the user asked about the active ground with no extra filters in replay mode, keep the exact chase-record line.
    chases = session.archive.chase_snapshots.filter(pl.col("cum_legal") == 0).join(
        session.archive.matches.select(["match_id", "venue_canonical", "city_canonical", "season_year"]),
        on="match_id",
        how="inner",
    )
    if eff_scope == "replay":
        chases = chases.filter(pl.col("date") < cutoff)
    if target_venue:
        chases = chases.filter(pl.col("venue_canonical") == target_venue)
    elif target_city:
        chases = chases.filter(pl.col("city_canonical") == target_city)
    if q.season is not None:
        chases = chases.filter(pl.col("season_year") == q.season)
    if q.opposition:
        canon_opp = canonical_team_name(q.opposition)
        chases = chases.filter(
            (pl.col("batting_team").replace(CANONICAL_TEAM) == canon_opp)
            | (pl.col("bowling_team").replace(CANONICAL_TEAM) == canon_opp)
        )

    ctx_q = StructuredQuery(
        **{
            **asdict(q),
            "intent": "venue",
            "venue": target_venue,
            "city": None if target_venue else target_city,
            "scope": eff_scope,
        }
    )

    if chases.is_empty():
        where = target_venue.split(",")[0] if target_venue else (target_city or "this ground")
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=state.snapshot_id,
            intent="venue",
            status="no_data",
            line=f"No {'standard chases' if eff_scope == 'archive' else 'earlier standard chases'} at {where}{_filter_phrase(StructuredQuery(intent='venue', season=q.season, opposition=q.opposition))}.",
            details={
                "scope": eff_scope,
                "cutoffDate": cutoff if eff_scope == "replay" else None,
                "understood": _format_understood(ctx_q, cutoff_date=cutoff),
                "query": ctx_q.to_context_dict(),
            },
        )

    evidence = chases.sort("date", descending=True).to_dicts()
    wins = sum(int(bool(r["chase_won"])) for r in evidence)
    total = len(evidence)
    avg_first = round(sum(int(r["target"]) - 1 for r in evidence) / total, 1)
    where = target_venue.split(",")[0] if target_venue else target_city
    if q.metric in {"average", "runs"}:
        line = f"Average first-innings score at {where} is {avg_first} across {total} standard chases {_scope_suffix(eff_scope)} (chasing teams won {wins})."
    elif not q.venue and not q.city and not q.season and not q.opposition and eff_scope == "replay":
        line = f"Chasing sides won {wins} of {total} here."
    else:
        line = f"Chasing sides won {wins} of {total} at {where}{_filter_phrase(StructuredQuery(intent='venue', season=q.season, opposition=q.opposition))} {_scope_suffix(eff_scope)} (avg 1st inn {avg_first})."

    return StatsResponse(
        turn_id=turn_id,
        snapshot_id=state.snapshot_id,
        intent="venue",
        status="ok",
        line=line,
        source_match_ids=[int(r["match_id"]) for r in evidence],
        wins=wins,
        sample_size=total,
        details={
            "rows": evidence,
            "venue": target_venue,
            "city": target_city,
            "averageFirstInnings": avg_first,
            "scope": eff_scope,
            "cutoffDate": cutoff if eff_scope == "replay" else None,
            "note": f"{where} · {'full archive (through May 2026)' if eff_scope == 'archive' else 'earlier standard chases before ' + cutoff}.",
            "understood": _format_understood(ctx_q, cutoff_date=cutoff),
            "query": ctx_q.to_context_dict(),
        },
    )


def execute_structured_query(
    session: ReplaySession,
    turn_id: str,
    snapshot_id: str,
    q: StructuredQuery,
    catalog: dict,
    *,
    auto_orient_h2h: bool = False,
) -> StatsResponse:
    """Execute any validated StructuredQuery against the active ReplaySession."""
    if not session.verify_snapshot(snapshot_id):
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=snapshot_id,
            intent=q.intent,
            status="stale",
            line="Replay position moved before that answer arrived.",
        )

    state = session.state()
    cutoff = state.date

    if q.intent == "refuse_future":
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=state.snapshot_id,
            intent="clarify",
            status="clarify",
            line="I can only use played deliveries and earlier matches.",
            details={"scope": q.scope, "understood": "Refused future/spoiler request"},
        )

    if q.intent == "clarify":
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=state.snapshot_id,
            intent="clarify",
            status="clarify",
            line="Try asking about a player, batter vs bowler, venue, season, or the chase equation.",
            details={"scope": q.scope, "understood": "Needs clarification"},
        )

    future_err = _season_future_guard(q, cutoff, turn_id, state.snapshot_id)
    if future_err is not None:
        return future_err

    if q.intent == "head_to_head":
        if not q.batter or not q.bowler:
            return StatsResponse(
                turn_id=turn_id,
                snapshot_id=state.snapshot_id,
                intent="head_to_head",
                status="clarify",
                line="Name both a batter and a bowler, for example Kohli vs Bumrah.",
                details={"scope": q.scope, "understood": _format_understood(q, cutoff_date=cutoff)},
            )
        return _head_to_head_response(session, turn_id, q, auto_orient=auto_orient_h2h)

    if q.intent in {"player_statistics", "match_player", "batter", "bowler"}:
        discipline: Discipline = q.discipline or ("bowling" if q.intent == "bowler" else "batting")
        asked = q.player or (q.bowler if discipline == "bowling" else q.batter) or q.batter or q.bowler

        # Never silently substitute the striker if the request named a player or asked a general player query.
        if not asked:
            if q.explicit_player_request:
                return StatsResponse(
                    turn_id=turn_id,
                    snapshot_id=state.snapshot_id,
                    intent=q.intent,
                    status="clarify",
                    line="Which player did you mean? Please give the player's name.",
                    details={"scope": q.scope, "understood": "Missing player name"},
                )
            default_id = state.bowler if discipline == "bowling" else state.striker
            if not default_id:
                return StatsResponse(
                    turn_id=turn_id,
                    snapshot_id=state.snapshot_id,
                    intent=q.intent,
                    status="no_data",
                    line="No balls bowled yet." if discipline == "bowling" else "Waiting for the next batter.",
                )
            return _match_player_response(
                session,
                turn_id,
                StructuredQuery(**{**asdict(q), "intent": q.intent, "discipline": discipline, "scope": "current_match"}),
                player_id=default_id,
                discipline=discipline,
            )

        roster, pool = _player_pool(session, q.scope, cutoff)
        res = resolve_player(asked, active_roster=roster, historical_players=pool)
        if res.status != "ok" or res.player_id is None:
            return _clarify_or_missing_player(
                res, role_label="player", turn_id=turn_id, snapshot_id=state.snapshot_id, intent=q.intent, q=q, cutoff_date=cutoff
            )
        pid = res.player_id

        # Route to current match ONLY when scope is current_match OR (no historical filters and player is active).
        if q.scope == "current_match":
            return _match_player_response(session, turn_id, q, player_id=pid, discipline=discipline)
        if q.intent in {"batter", "bowler"} and not q.has_filters() and q.scope != "archive" and pid in roster:
            return _match_player_response(session, turn_id, q, player_id=pid, discipline=discipline)
        return _historical_player_response(session, turn_id, q, player_id=pid, discipline=discipline)

    if q.intent == "venue":
        return _venue_history_response(session, turn_id, q, catalog)

    if q.intent == "team_history":
        return _team_history_response(session, turn_id, q, catalog)

    if q.intent == "rivalry_leader":
        return _rivalry_leader_response(session, turn_id, q)

    if q.intent in {"situation", "recent"}:
        from .console import extra_query
        resp = extra_query(session, StatsRequest(turn_id, state.snapshot_id, q.intent), catalog)
        details = dict(resp.details)
        details["understood"] = _format_understood(q, cutoff_date=cutoff)
        details["query"] = q.to_context_dict()
        return StatsResponse(
            turn_id=resp.turn_id,
            snapshot_id=resp.snapshot_id,
            intent=resp.intent,
            status=resp.status,
            line=resp.line,
            source_match_ids=resp.source_match_ids,
            wins=resp.wins,
            sample_size=resp.sample_size,
            ties=resp.ties,
            candidates=resp.candidates,
            evidence=resp.evidence,
            details=details,
        )

    # Core replay intents: chase_history, chase_winners, prior_finish, closing_line
    resp = execute_query(
        session,
        StatsRequest(
            turn_id=turn_id,
            snapshot_id=state.snapshot_id,
            intent=q.intent,
            batter=q.batter,
            bowler=q.bowler,
            reference_match_id=q.reference_match_id,
        ),
    )
    details = dict(resp.details)
    details["understood"] = _format_understood(q, cutoff_date=cutoff)
    if q.intent == "chase_history":
        details["query"] = {"intent": "chase_history", "scope": "replay"}
    return StatsResponse(
        turn_id=resp.turn_id,
        snapshot_id=resp.snapshot_id,
        intent=resp.intent,
        status=resp.status,
        line=resp.line,
        source_match_ids=resp.source_match_ids,
        wins=resp.wins,
        sample_size=resp.sample_size,
        ties=resp.ties,
        candidates=resp.candidates,
        evidence=resp.evidence,
        details=details,
    )


def _rivalry_pair_matches(
    session: ReplaySession,
    team_a_raw: str,
    team_b_raw: str,
    *,
    scope: Scope,
    cutoff: str,
    season: int | None = None,
) -> tuple[str, str, pl.DataFrame]:
    """Filter archive.matches strictly to games between team_a and team_b respecting cutoff."""
    ca = canonical_team_name(team_a_raw)
    cb = canonical_team_name(team_b_raw)
    pair = [ca, cb]
    df = session.archive.matches.with_columns(
        [
            pl.col("team1").replace(CANONICAL_TEAM).alias("_c1"),
            pl.col("team2").replace(CANONICAL_TEAM).alias("_c2"),
            pl.col("winner").replace(CANONICAL_TEAM).alias("_cw"),
        ]
    ).filter(
        pl.col("_c1").is_in(pair)
        & pl.col("_c2").is_in(pair)
        & (pl.col("_c1") != pl.col("_c2"))
    )
    if scope != "archive":
        df = df.filter(pl.col("date") < cutoff)
    if season is not None:
        df = df.filter(pl.col("season").str.slice(0, 4).cast(pl.Int64, strict=False) == season)
    return ca, cb, df.sort(["date", "match_id"], descending=[True, True])


def _team_history_response(
    session: ReplaySession,
    turn_id: str,
    q: StructuredQuery,
    _catalog: dict,
) -> StatsResponse:
    state = session.state()
    cutoff = state.date
    t1_raw = q.team or state.bowling_team
    t2_raw = q.opposition or state.batting_team
    if canonical_team_name(t1_raw) == canonical_team_name(t2_raw):
        t1_raw, t2_raw = state.bowling_team, state.batting_team

    ca, cb, df = _rivalry_pair_matches(
        session, t1_raw, t2_raw, scope=q.scope, cutoff=cutoff, season=q.season
    )
    sa = short_team_name(ca)
    sb = short_team_name(cb)
    prefix = f"In {q.season}, " if q.season else ("Across the archive, " if q.scope == "archive" else "Before this match, ")

    if df.is_empty():
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=state.snapshot_id,
            intent="team_history",
            status="no_data",
            line=f"{prefix}no earlier IPL meetings between {sa} and {sb}.",
            details={"understood": f"Head-to-head {sa} vs {sb} ({q.scope})"},
        )

    wa = df.filter(pl.col("_cw") == ca).height
    wb = df.filter(pl.col("_cw") == cb).height
    ties = df.filter(pl.col("result").fill_null("").str.to_lowercase() == "tie").height
    nrs = df.filter(pl.col("result").fill_null("").str.to_lowercase() == "no result").height
    played = int(df.height)
    source_ids = [int(x) for x in df["match_id"].to_list()]

    latest = df.row(0, named=True)
    l_date = str(latest["date"])
    l_winner = short_team_name(str(latest["_cw"])) if latest["_cw"] else None
    l_res = str(latest["result"] or "")
    extra_parts: list[str] = []
    if ties:
        extra_parts.append(f"{ties} tie{'s' if ties != 1 else ''}")
    if nrs:
        extra_parts.append(f"{nrs} no result{'s' if nrs != 1 else ''}")
    extra_txt = f", with {' and '.join(extra_parts)}" if extra_parts else ""
    last_txt = (
        f" Last met {l_date}, {l_winner} {l_res}."
        if l_winner and l_res
        else (f" Last met {l_date}, {l_res}." if l_res else "")
    )
    line = (
        f"{prefix}{sa} and {sb} played {played} times: "
        f"{sa} won {wa}, {sb} won {wb}{extra_txt}.{last_txt}"
    )

    evidence = [
        EvidenceMatch(
            match_id=int(r["match_id"]),
            date=str(r["date"]),
            batting_team=str(r["team2"]),
            bowling_team=str(r["team1"]),
            venue=str(r["venue"]),
            chase_won=False,
            is_tie=str(r["result"] or "").lower() == "tie",
            result=str(r["result"] or ""),
            year=int(str(r["date"])[:4]),
        )
        for r in df.head(20).iter_rows(named=True)
    ]

    return StatsResponse(
        turn_id=turn_id,
        snapshot_id=state.snapshot_id,
        intent="team_history",
        status="ok",
        line=line,
        source_match_ids=source_ids,
        sample_size=played,
        ties=ties,
        evidence=evidence,
        details={
            "scope": q.scope,
            "team1": ca,
            "team2": cb,
            "team1Wins": wa,
            "team2Wins": wb,
            "noResults": nrs,
            "cutoffDate": cutoff if q.scope != "archive" else None,
            "understood": f"Head-to-head {sa} vs {sb} ({'before ' + cutoff if q.scope != 'archive' else 'archive'})",
            "query": {"intent": "team_history", "team": ca, "opposition": cb, "scope": q.scope, "season": q.season},
        },
    )


def _rivalry_leader_response(
    session: ReplaySession,
    turn_id: str,
    q: StructuredQuery,
) -> StatsResponse:
    """Compute top batting/bowling/team leaders strictly within prior meetings of two teams."""
    state = session.state()
    cutoff = state.date
    t1_raw = q.team or state.bowling_team
    t2_raw = q.opposition or state.batting_team
    if canonical_team_name(t1_raw) == canonical_team_name(t2_raw):
        t1_raw, t2_raw = state.bowling_team, state.batting_team

    ca, cb, mdf = _rivalry_pair_matches(
        session, t1_raw, t2_raw, scope=q.scope, cutoff=cutoff, season=q.season
    )
    sa = short_team_name(ca)
    sb = short_team_name(cb)
    # When user asks "for KKR against CSK", q.team is the filtered batting/bowling team.
    filter_team = canonical_team_name(q.team) if (q.aggregation == "for_team" and q.team) else None
    prefix = (
        f"In {q.season} "
        if q.season
        else ("Across the archive, " if q.scope == "archive" else "Before this match, ")
    )
    matchup_label = (
        f"for {short_team_name(filter_team)} against {sb if filter_team == ca else sa}"
        if filter_team
        else f"between {sa} and {sb}"
    )

    if mdf.is_empty():
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=state.snapshot_id,
            intent="rivalry_leader",
            status="no_data",
            line=f"{prefix}no earlier IPL meetings {matchup_label}.",
        )

    mids = [int(x) for x in mdf["match_id"].to_list()]
    ddf = session.archive.deliveries.filter(
        pl.col("match_id").is_in(mids) & (pl.col("innings") <= 2)
    ).with_columns(
        [
            pl.col("batting_team").replace(CANONICAL_TEAM).alias("_bat_team"),
            pl.col("bowling_team").replace(CANONICAL_TEAM).alias("_bowl_team"),
        ]
    )

    metric = q.metric or ("wickets" if q.discipline == "bowling" else "runs")
    top_rows: list[dict[str, Any]] = []
    source_ids: list[int] = mids

    if metric in {"runs", "sixes", "fours"}:
        sub = ddf.filter(pl.col("_bat_team") == filter_team) if filter_team else ddf
        agg_col = (
            pl.col("runs_off_bat").sum().alias("val")
            if metric == "runs"
            else (pl.col("runs_off_bat") == (6 if metric == "sixes" else 4)).sum().alias("val")
        )
        grp = (
            sub.group_by("batter")
            .agg(
                [
                    agg_col,
                    pl.col("runs_off_bat").sum().alias("runs"),
                    pl.col("is_batter_ball").sum().alias("balls"),
                    pl.col("match_id").n_unique().alias("matches"),
                ]
            )
            .sort(["val", "runs", "balls"], descending=[True, True, False])
            .head(5)
        )
        if grp.is_empty():
            return StatsResponse(turn_id=turn_id, snapshot_id=state.snapshot_id, intent="rivalry_leader", status="no_data", line=f"No batting records found {matchup_label}.")
        best = grp.row(0, named=True)
        name = display_player_name(str(best["batter"]))
        if metric == "runs":
            line = f"{prefix}{name} leads {matchup_label} with {int(best['runs'])} runs off {int(best['balls'])} balls in {int(best['matches'])} matches."
        else:
            label = "sixes" if metric == "sixes" else "fours"
            line = f"{prefix}{name} has the most {label} {matchup_label} with {int(best['val'])}."
        top_rows = [{"player": display_player_name(str(r["batter"])), "value": int(r["val"]), "runs": int(r["runs"]), "balls": int(r["balls"])} for r in grp.iter_rows(named=True)]

    elif metric == "highest_score":
        sub = ddf.filter(pl.col("_bat_team") == filter_team) if filter_team else ddf
        grp = (
            sub.group_by(["match_id", "date", "batter"])
            .agg([pl.col("runs_off_bat").sum().alias("runs"), pl.col("is_batter_ball").sum().alias("balls")])
            .sort(["runs", "balls"], descending=[True, False])
            .head(5)
        )
        if grp.is_empty():
            return StatsResponse(turn_id=turn_id, snapshot_id=state.snapshot_id, intent="rivalry_leader", status="no_data", line=f"No scores found {matchup_label}.")
        best = grp.row(0, named=True)
        source_ids = [int(best["match_id"])]
        line = f"{prefix}the highest score {matchup_label} is {int(best['runs'])} off {int(best['balls'])} by {display_player_name(str(best['batter']))} on {best['date']}."
        top_rows = [{"player": display_player_name(str(r["batter"])), "runs": int(r["runs"]), "balls": int(r["balls"]), "matchId": int(r["match_id"]), "date": str(r["date"])} for r in grp.iter_rows(named=True)]

    elif metric in {"wickets", "economy"}:
        sub = ddf.filter(pl.col("_bowl_team") == filter_team) if filter_team else ddf
        grp = (
            sub.group_by("bowler")
            .agg(
                [
                    pl.col("is_bowler_wicket").sum().alias("wkts"),
                    pl.col("bowler_runs").sum().alias("runs"),
                    pl.col("is_legal").sum().alias("legal"),
                    pl.col("match_id").n_unique().alias("matches"),
                ]
            )
        )
        if metric == "economy":
            grp = grp.filter(pl.col("legal") >= 24).with_columns((pl.col("runs") * 6.0 / pl.col("legal")).alias("econ")).sort("econ").head(5)
            if grp.is_empty():
                return StatsResponse(turn_id=turn_id, snapshot_id=state.snapshot_id, intent="rivalry_leader", status="no_data", line=f"Not enough overs bowled for an economy leader {matchup_label}.")
            best = grp.row(0, named=True)
            line = f"{prefix}{display_player_name(str(best['bowler']))} has the best economy {matchup_label} at {float(best['econ']):.2f} across {format_overs(int(best['legal']))} overs."
        else:
            grp = grp.sort(["wkts", "runs"], descending=[True, False]).head(5)
            if grp.is_empty():
                return StatsResponse(turn_id=turn_id, snapshot_id=state.snapshot_id, intent="rivalry_leader", status="no_data", line=f"No bowling records found {matchup_label}.")
            best = grp.row(0, named=True)
            w = int(best["wkts"])
            line = f"{prefix}{display_player_name(str(best['bowler']))} leads {matchup_label} with {w} wicket{'s' if w != 1 else ''} in {int(best['matches'])} matches."
        top_rows = [{"player": display_player_name(str(r["bowler"])), "wickets": int(r["wkts"]), "runs": int(r["runs"]), "overs": format_overs(int(r["legal"]))} for r in grp.iter_rows(named=True)]

    elif metric == "best_figures":
        sub = ddf.filter(pl.col("_bowl_team") == filter_team) if filter_team else ddf
        grp = (
            sub.group_by(["match_id", "date", "bowler"])
            .agg([pl.col("is_bowler_wicket").sum().alias("wkts"), pl.col("bowler_runs").sum().alias("runs"), pl.col("is_legal").sum().alias("legal")])
            .sort(["wkts", "runs"], descending=[True, False])
            .head(5)
        )
        if grp.is_empty():
            return StatsResponse(turn_id=turn_id, snapshot_id=state.snapshot_id, intent="rivalry_leader", status="no_data", line=f"No bowling figures found {matchup_label}.")
        best = grp.row(0, named=True)
        source_ids = [int(best["match_id"])]
        line = f"{prefix}the best bowling {matchup_label} is {int(best['wkts'])} for {int(best['runs'])} by {display_player_name(str(best['bowler']))} on {best['date']}."
        top_rows = [{"player": display_player_name(str(r["bowler"])), "wickets": int(r["wkts"]), "runs": int(r["runs"]), "matchId": int(r["match_id"]), "date": str(r["date"])} for r in grp.iter_rows(named=True)]

    elif metric in {"highest_total", "highest_chase"}:
        inn_totals = (
            ddf.group_by(["match_id", "date", "innings", "_bat_team"])
            .agg(pl.col("total_runs").sum().alias("total"))
        )
        if metric == "highest_chase":
            winners = mdf.select(["match_id", "_cw"])
            inn_totals = inn_totals.join(winners, on="match_id").filter(
                (pl.col("innings") == 2) & (pl.col("_bat_team") == pl.col("_cw"))
            )
        if filter_team:
            inn_totals = inn_totals.filter(pl.col("_bat_team") == filter_team)
        grp = inn_totals.sort("total", descending=True).head(5)
        if grp.is_empty():
            return StatsResponse(turn_id=turn_id, snapshot_id=state.snapshot_id, intent="rivalry_leader", status="no_data", line=f"No matching team totals found {matchup_label}.")
        best = grp.row(0, named=True)
        source_ids = [int(best["match_id"])]
        kind_lbl = "successful chase" if metric == "highest_chase" else "team total"
        line = f"{prefix}the highest {kind_lbl} {matchup_label} is {int(best['total'])} by {short_team_name(str(best['_bat_team']))} on {best['date']}."
        top_rows = [{"team": short_team_name(str(r["_bat_team"])), "total": int(r["total"]), "matchId": int(r["match_id"]), "date": str(r["date"])} for r in grp.iter_rows(named=True)]

    else:
        return StatsResponse(turn_id=turn_id, snapshot_id=state.snapshot_id, intent="rivalry_leader", status="clarify", line="Ask for most runs, most wickets, highest score, best bowling, most sixes, highest total, or highest chase.")

    return StatsResponse(
        turn_id=turn_id,
        snapshot_id=state.snapshot_id,
        intent="rivalry_leader",
        status="ok",
        line=line,
        source_match_ids=source_ids,
        details={
            "scope": q.scope,
            "metric": metric,
            "leaders": top_rows,
            "cutoffDate": cutoff if q.scope != "archive" else None,
            "understood": f"Rivalry leader ({metric}) {matchup_label}",
            "query": {"intent": "rivalry_leader", "team": filter_team or ca, "opposition": cb, "metric": metric, "discipline": q.discipline, "scope": q.scope, "season": q.season},
        },
    )
