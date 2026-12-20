"""Extended real Cricsheet IPL intelligence (records, profiles, venues, seasons, partnerships, pressure, context).

Every statistic is computed strictly from the local Cricsheet CSVs (matches.csv, deliveries.csv,
match_players.csv) with zero fabricated biographical/environmental metadata and strict
`date < cutoff_date` isolation whenever `scope == "replay"`.
"""

from __future__ import annotations

import re
from typing import Any

import polars as pl

from .loader import IPLArchive, format_overs
from .models import StatsResponse
from .names import (
    CANONICAL_TEAM,
    canonical_team_name,
    display_player_name,
    resolve_player,
    short_team_name,
)
from .replay import ReplaySession

PHASE_OVERS: dict[str, tuple[int, int]] = {
    "powerplay": (1, 6),
    "middle": (7, 15),
    "death": (16, 20),
}

_DATA_GAP_RE = re.compile(
    r"\b(?:date of birth|dob|birthday|born|age of|how old|nationality|country of|birthplace|"
    r"batting style|bowling style|left[- ]handed|right[- ]handed|handedness|arm pace|arm spin|"
    r"boundary dimensions?|boundary length|boundary size|ground dimensions?|pitch report|pitch conditions?|"
    r"dew factor|dew trend|umpire|umpires|match referee|referee|emerging player|fair play|"
    r"most valuable player|mvp award|orange cap winner's|purple cap winner's|captaincy history|"
    r"who was captain|who is captain|impact player|direct[- ]hits?|as (?:a )?(?:keeper|wicketkeeper|outfielder)|"
    r"(?:indian|australian|overseas|foreign|english|south african) (?:player|batter|bowler|cricketer)s?)\b",
    re.I,
)


def _cache(archive: IPLArchive) -> dict[str, Any]:
    bucket = getattr(archive, "_intel_cache", None)
    if bucket is None:
        bucket = {}
        archive._intel_cache = bucket
    return bucket


def _season_finals_and_playoffs(archive: IPLArchive) -> tuple[set[int], set[int], dict[int, int]]:
    """Return (final_match_ids, playoff_match_ids, season_year -> final_match_id)."""
    c = _cache(archive)
    if "finals_meta" in c:
        return c["finals_meta"]

    ordered = archive.matches.sort(["season_year", "date", "match_id"])
    final_ids: set[int] = set()
    playoff_ids: set[int] = set()
    by_season: dict[int, int] = {}

    for yr_key, grp in ordered.group_by("season_year", maintain_order=True):
        yr = int(yr_key[0])
        mids = [int(x) for x in grp["match_id"].to_list()]
        if not mids:
            continue
        # Only label a season's final if it reached at least 40 matches (completed IPL season).
        if len(mids) >= 40:
            final_ids.add(mids[-1])
            by_season[yr] = mids[-1]
            po_count = 3 if yr in (2008, 2009) else 4
            playoff_ids.update(mids[-po_count:])

    result = (final_ids, playoff_ids, by_season)
    c["finals_meta"] = result
    return result


def _partnerships_df(archive: IPLArchive) -> pl.DataFrame:
    """Lazily compute every batting partnership across innings 1-2 from ball-by-ball rows."""
    c = _cache(archive)
    if "partnerships" in c:
        return c["partnerships"]

    base = (
        archive.deliveries.filter(pl.col("innings") <= 2)
        .sort(["match_id", "innings", "over", "ball_in_over"])
        .with_columns(
            pl.col("is_wicket_lost")
            .shift(1, fill_value=False)
            .over(["match_id", "innings"])
            .cum_sum()
            .over(["match_id", "innings"])
            .add(1)
            .alias("wicket_no")
        )
        .with_columns(
            [
                pl.when(pl.col("batter") <= pl.col("non_striker"))
                .then(pl.col("batter"))
                .otherwise(pl.col("non_striker"))
                .alias("p1"),
                pl.when(pl.col("batter") <= pl.col("non_striker"))
                .then(pl.col("non_striker"))
                .otherwise(pl.col("batter"))
                .alias("p2"),
                pl.col("batting_team").replace(CANONICAL_TEAM).alias("bat_team_canon"),
                pl.col("bowling_team").replace(CANONICAL_TEAM).alias("bowl_team_canon"),
            ]
        )
    )
    df = (
        base.group_by(["match_id", "date", "season_year", "venue_canonical", "innings", "wicket_no", "p1", "p2", "bat_team_canon", "bowl_team_canon"])
        .agg(
            [
                pl.col("total_runs").sum().alias("runs"),
                pl.col("is_legal").sum().alias("balls"),
                pl.col("is_wicket_lost").sum().alias("ended_in_wicket"),
            ]
        )
    )
    c["partnerships"] = df
    return df


def _scope_filter(df: pl.DataFrame, scope: str, cutoff_date: str) -> pl.DataFrame:
    if scope == "archive":
        return df
    return df.filter(pl.col("date") < cutoff_date)


def _prefix(scope: str) -> str:
    return "In the IPL archive, " if scope == "archive" else "Before this match, "


def _player_pool(session: ReplaySession, scope: str, cutoff_date: str) -> tuple[list[str], list[str]]:
    roster = session.active_roster()
    if scope == "archive":
        return roster, session.archive.all_players
    hist = sorted(p for p, dt in session.archive.player_first_date.items() if dt < cutoff_date)
    return roster, hist


def _resolve_one(raw: str, roster: list[str], pool: list[str]):
    return resolve_player(raw, active_roster=roster, historical_players=pool)


def _clarify_player(turn_id: str, snapshot_id: str, intent: str, res, role: str, scope: str) -> StatsResponse:
    if res.status == "clarify" and res.candidates:
        names = ", ".join(display_player_name(c) for c in res.candidates)
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=snapshot_id,
            intent=intent,
            status="clarify",
            line=f"Multiple {role}s match: {names}. Which one?",
            candidates=res.candidates,
            details={"scope": scope},
        )
    scope_lbl = "in the archive" if scope == "archive" else "before this match"
    return StatsResponse(
        turn_id=turn_id,
        snapshot_id=snapshot_id,
        intent=intent,
        status="no_data",
        line=f"I couldn't find that {role} {scope_lbl}.",
        details={"scope": scope},
    )


def _is_data_gap_question(raw: str) -> str | None:
    low = raw.lower()
    if not _DATA_GAP_RE.search(low):
        return None
    if re.search(r"\b(?:dob|date of birth|birthday|born|age|how old|nationality|country|birthplace)\b", low):
        return "Cricsheet IPL data does not include player dates of birth or nationalities. Ask for debut season, teams, runs, wickets, strike rate, or career milestones instead."
    if re.search(r"\b(?:batting style|bowling style|left[- ]handed|right[- ]handed|handedness|arm pace|arm spin)\b", low):
        return "Cricsheet IPL data does not include batting or bowling hand/style tags. I can share ball-by-ball runs, strike rate, economy, phase stats, or batter-vs-bowler matchups."
    if re.search(r"\b(?:boundary dimension|boundary length|boundary size|ground dimension|pitch report|pitch condition|dew)\b", low):
        return "Cricsheet IPL data does not include boundary dimensions, pitch reports, or dew readings. Ask for average first-innings score, highest total, chase vs defend split, or top bowlers at that venue."
    if re.search(r"\b(?:umpire|referee|emerging player|fair play|mvp award|most valuable player)\b", low):
        return "Cricsheet IPL data does not include umpires, match referees, or official Emerging/Fair Play/MVP awards. I can give the season champion, runner-up, Player of the Match, and Orange/Purple Cap statistical leaders."
    return "That detail isn't recorded in the supplied Cricsheet CSVs. Try an IPL career or matchup question."


def _compute_batting_extended(ddf: pl.DataFrame, player: str) -> dict[str, Any]:
    sub = ddf.filter(pl.col("batter") == player)
    dismissals_df = ddf.filter((pl.col("player_dismissed") == player) & pl.col("is_wicket_lost"))
    if sub.is_empty():
        return {"innings": 0, "runs": 0, "balls": 0}

    inn_grp = (
        sub.group_by(["match_id", "date", "season_year", "innings", "batting_team", "bowling_team", "venue_canonical"])
        .agg(
            [
                pl.col("runs_off_bat").sum().alias("runs"),
                pl.col("is_batter_ball").sum().alias("balls"),
                (pl.col("runs_off_bat") == 4).sum().alias("fours"),
                (pl.col("runs_off_bat") == 6).sum().alias("sixes"),
                (pl.col("is_batter_ball") & (pl.col("runs_off_bat") == 0)).sum().alias("dots"),
            ]
        )
        .sort(["date", "match_id", "innings"])
    )
    out_keys = set(
        (int(r["match_id"]), int(r["innings"]))
        for r in dismissals_df.filter(pl.col("wicket_type").fill_null("") != "retired hurt")
        .select(["match_id", "innings"])
        .iter_rows(named=True)
    )
    runs_list = [int(x) for x in inn_grp["runs"].to_list()]
    balls_list = [int(x) for x in inn_grp["balls"].to_list()]
    keys_list = list(zip(inn_grp["match_id"].to_list(), inn_grp["innings"].to_list()))
    dismissed_flags = [(int(m), int(i)) in out_keys for m, i in keys_list]

    total_runs = sum(runs_list)
    total_balls = sum(balls_list)
    innings_count = len(runs_list)
    outs = sum(dismissed_flags)
    not_outs = innings_count - outs
    ducks = sum(1 for r, out in zip(runs_list, dismissed_flags) if r == 0 and out)
    thirties = sum(1 for r in runs_list if r >= 30)
    fifties = sum(1 for r in runs_list if 50 <= r < 100)
    hundreds = sum(1 for r in runs_list if r >= 100)
    fours = int(inn_grp["fours"].sum())
    sixes = int(inn_grp["sixes"].sum())
    dots = int(inn_grp["dots"].sum())
    sr = round(total_runs * 100.0 / total_balls, 1) if total_balls else 0.0
    avg = round(total_runs / outs, 2) if outs else None
    boundary_pct = round((fours * 4 + sixes * 6) * 100.0 / total_runs, 1) if total_runs else 0.0
    dot_pct = round(dots * 100.0 / total_balls, 1) if total_balls else 0.0

    best_idx = max(range(innings_count), key=lambda i: (runs_list[i], -balls_list[i]))
    best_row = inn_grp.row(best_idx, named=True)
    hs_star = "" if dismissed_flags[best_idx] else "*"

    # Best season by runs
    season_grp = sub.group_by("season_year").agg(pl.col("runs_off_bat").sum().alias("sruns")).sort("sruns", descending=True)
    best_season = season_grp.row(0, named=True) if not season_grp.is_empty() else None

    return {
        "matches": int(sub["match_id"].n_unique()),
        "innings": innings_count,
        "runs": total_runs,
        "balls": total_balls,
        "outs": outs,
        "notOuts": not_outs,
        "ducks": ducks,
        "thirtyPlus": thirties,
        "fifties": fifties,
        "fiftyPlus": fifties + hundreds,
        "hundreds": hundreds,
        "fours": fours,
        "sixes": sixes,
        "dots": dots,
        "strikeRate": sr,
        "average": avg,
        "boundaryPct": boundary_pct,
        "dotPct": dot_pct,
        "highestScore": f"{int(best_row['runs'])}{hs_star}",
        "highestRuns": int(best_row["runs"]),
        "highestBalls": int(best_row["balls"]),
        "highestDate": str(best_row["date"]),
        "highestOpp": short_team_name(str(best_row["bowling_team"])),
        "bestSeason": int(best_season["season_year"]) if best_season else None,
        "bestSeasonRuns": int(best_season["sruns"]) if best_season else 0,
        "firstDate": str(inn_grp.row(0, named=True)["date"]),
        "firstMatchId": int(inn_grp.row(0, named=True)["match_id"]),
    }


def _compute_bowling_extended(ddf: pl.DataFrame, player: str) -> dict[str, Any]:
    sub = ddf.filter(pl.col("bowler") == player)
    if sub.is_empty():
        return {"innings": 0, "wickets": 0, "legal": 0}

    spell_grp = (
        sub.group_by(["match_id", "date", "season_year", "innings", "batting_team"])
        .agg(
            [
                pl.col("is_bowler_wicket").sum().alias("wkts"),
                pl.col("bowler_runs").sum().alias("runs"),
                pl.col("is_legal").sum().alias("legal"),
                (pl.col("is_legal") & (pl.col("bowler_runs") == 0)).sum().alias("dots"),
                (pl.col("wides") + pl.col("noballs")).sum().alias("extras"),
            ]
        )
        .sort(["date", "match_id", "innings"])
    )
    over_grp = (
        sub.group_by(["match_id", "innings", "over"])
        .agg([pl.col("is_legal").sum().alias("legal"), pl.col("bowler_runs").sum().alias("runs")])
    )
    maidens = int(over_grp.filter((pl.col("legal") >= 6) & (pl.col("runs") == 0)).height)

    wkts = int(spell_grp["wkts"].sum())
    runs = int(spell_grp["runs"].sum())
    legal = int(spell_grp["legal"].sum())
    dots = int(spell_grp["dots"].sum())
    extras = int(spell_grp["extras"].sum())
    four_fers = int(spell_grp.filter(pl.col("wkts") == 4).height)
    five_fers = int(spell_grp.filter(pl.col("wkts") >= 5).height)
    best = spell_grp.sort(["wkts", "runs"], descending=[True, False]).row(0, named=True)
    econ = round(runs * 6.0 / legal, 2) if legal else 0.0
    avg = round(runs / wkts, 2) if wkts else None
    bsr = round(legal / wkts, 1) if wkts else None
    dot_pct = round(dots * 100.0 / legal, 1) if legal else 0.0

    return {
        "matches": int(sub["match_id"].n_unique()),
        "innings": int(spell_grp.height),
        "wickets": wkts,
        "runs": runs,
        "legal": legal,
        "overs": format_overs(legal),
        "dots": dots,
        "dotPct": dot_pct,
        "extras": extras,
        "maidens": maidens,
        "fourFers": four_fers,
        "fiveFers": five_fers,
        "economy": econ,
        "average": avg,
        "strikeRate": bsr,
        "bestFigures": f"{int(best['wkts'])}/{int(best['runs'])}",
        "bestDate": str(best["date"]),
        "bestMatchId": int(best["match_id"]),
    }


def _compute_fielding_for_player(ddf: pl.DataFrame, player: str) -> dict[str, Any]:
    caught = ddf.filter(
        ((pl.col("wicket_type") == "caught") & (pl.col("fielder") == player))
        | ((pl.col("wicket_type") == "caught and bowled") & (pl.col("bowler") == player))
    )
    stumped = ddf.filter((pl.col("wicket_type") == "stumped") & (pl.col("fielder") == player))
    run_out = ddf.filter((pl.col("wicket_type") == "run out") & (pl.col("fielder") == player))

    combined = pl.concat([
        caught.select("match_id"),
        stumped.select("match_id"),
        run_out.select("match_id"),
    ])
    most_in_match = 0
    best_mid = None
    if not combined.is_empty():
        per_m = combined.group_by("match_id").len().sort("len", descending=True)
        most_in_match = int(per_m.row(0, named=True)["len"])
        best_mid = int(per_m.row(0, named=True)["match_id"])

    c_cnt = int(caught.height)
    s_cnt = int(stumped.height)
    r_cnt = int(run_out.height)
    return {
        "catches": c_cnt,
        "stumpings": s_cnt,
        "runOuts": r_cnt,
        "total": c_cnt + s_cnt + r_cnt,
        "mostInMatch": most_in_match,
        "bestMatchId": best_mid,
    }


def _match_brief_milestone(player: str, bat: dict[str, Any], bowl: dict[str, Any]) -> str | None:
    """Return one crisp approaching milestone if the player is close."""
    runs = int(bat.get("runs", 0))
    for target in (1000, 2000, 3000, 4000, 5000, 6000, 7000, 8000, 9000):
        gap = target - runs
        if 0 < gap <= 75:
            return f"{display_player_name(player)} is {gap} runs away from {target} IPL runs."
    sixes = int(bat.get("sixes", 0))
    for target in (50, 100, 150, 200, 250, 300, 350, 400):
        gap = target - sixes
        if 0 < gap <= 10:
            return f"{display_player_name(player)} needs {gap} six{'es' if gap != 1 else ''} for {target} IPL sixes."
    wkts = int(bowl.get("wickets", 0))
    for target in (50, 100, 150, 200, 250):
        gap = target - wkts
        if 0 < gap <= 5:
            return f"{display_player_name(player)} is {gap} wicket{'s' if gap != 1 else ''} shy of {target} IPL wickets."
    return None


def _execute_matchup_context(session: ReplaySession, turn_id: str, snapshot_id: str, scope: str) -> StatsResponse:
    state = session.state()
    cutoff = state.date
    if not state.striker or not state.bowler:
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=snapshot_id,
            intent="matchup_context",
            status="no_data",
            line="Load a match delivery first so I have an active batter and bowler to brief.",
        )
    ddf = _scope_filter(session.archive.deliveries.filter(pl.col("innings") <= 2), scope, cutoff)
    striker = state.striker
    bowler = state.bowler
    bowl_team_canon = canonical_team_name(state.bowling_team)
    bat_team_canon = canonical_team_name(state.batting_team)
    venue = state.venue_canonical if hasattr(state, "venue_canonical") else ""
    if not venue:
        m_row = session.archive.matches.filter(pl.col("match_id") == state.match_id)
        if not m_row.is_empty():
            venue = str(m_row.row(0, named=True)["venue_canonical"])

    # 1. Active H2H
    h2h = ddf.filter((pl.col("batter") == striker) & (pl.col("bowler") == bowler))
    h2h_runs = int(h2h["runs_off_bat"].sum())
    h2h_balls = int(h2h["is_batter_ball"].sum())
    h2h_outs = int(h2h["is_bowler_wicket"].sum())
    h2h_mids = [int(x) for x in h2h["match_id"].unique().to_list()] if not h2h.is_empty() else []

    s_name = display_player_name(striker)
    b_name = display_player_name(bowler)
    bits: list[str] = []
    if h2h_balls:
        sr = round(h2h_runs * 100.0 / h2h_balls, 1)
        out_txt = f"{h2h_outs} dismissal{'s' if h2h_outs != 1 else ''}"
        bits.append(f"{s_name} vs {b_name}: {h2h_runs} off {h2h_balls} (SR {sr}), {out_txt}.")
    else:
        bits.append(f"{s_name} and {b_name} have no prior IPL meetings.")

    # 2. Striker vs bowling team & venue
    s_opp = ddf.filter(
        (pl.col("batter") == striker) & (pl.col("bowling_team").replace(CANONICAL_TEAM) == bowl_team_canon)
    )
    if not s_opp.is_empty():
        sr_opp = round(int(s_opp["runs_off_bat"].sum()) * 100.0 / max(1, int(s_opp["is_batter_ball"].sum())), 1)
        bits.append(
            f"{s_name} vs {short_team_name(bowl_team_canon)}: {int(s_opp['runs_off_bat'].sum())} runs at SR {sr_opp}."
        )
    if venue:
        s_ven = ddf.filter((pl.col("batter") == striker) & (pl.col("venue_canonical") == venue))
        if not s_ven.is_empty():
            bits.append(f"At {venue.split(',')[0]}: {int(s_ven['runs_off_bat'].sum())} runs.")

    # 3. Bowler vs batting team
    b_opp = ddf.filter(
        (pl.col("bowler") == bowler) & (pl.col("batting_team").replace(CANONICAL_TEAM) == bat_team_canon)
    )
    if not b_opp.is_empty():
        b_wkts = int(b_opp["is_bowler_wicket"].sum())
        b_econ = round(int(b_opp["bowler_runs"].sum()) * 6.0 / max(1, int(b_opp["is_legal"].sum())), 2)
        bits.append(f"{b_name} vs {short_team_name(bat_team_canon)}: {b_wkts} wicket{'s' if b_wkts != 1 else ''}, econ {b_econ:.2f}.")

    # 4. Approaching milestone
    bat_ext = _compute_batting_extended(ddf, striker)
    bowl_ext = _compute_bowling_extended(ddf, bowler)
    ms = _match_brief_milestone(striker, bat_ext, {}) or _match_brief_milestone(bowler, {}, bowl_ext)
    if ms:
        bits.append(ms)

    prefix = "" if scope == "archive" else "Before this match, "
    src = sorted(h2h_mids)
    return StatsResponse(
        turn_id=turn_id,
        snapshot_id=snapshot_id,
        intent="matchup_context",
        status="ok",
        line=prefix + bits[0],
        source_match_ids=src,
        details={
            "scope": scope,
            "cutoffDate": cutoff if scope != "archive" else None,
            "striker": s_name,
            "bowler": b_name,
            "h2h": {"runs": h2h_runs, "balls": h2h_balls, "dismissals": h2h_outs},
            "context": bits[1:],
            "milestone": ms,
            "understood": f"Matchup briefing: {s_name} vs {b_name}",
        },
    )


def _execute_compare_players(
    session: ReplaySession,
    turn_id: str,
    snapshot_id: str,
    q,
    scope: str,
    cutoff: str,
) -> StatsResponse:
    roster, pool = _player_pool(session, scope, cutoff)
    r1 = _resolve_one(q.batter or q.player or "", roster, pool)
    if r1.status != "ok" or not r1.player_id:
        return _clarify_player(turn_id, snapshot_id, "compare_players", r1, "player", scope)
    r2 = _resolve_one(q.bowler or q.opposition or "", roster, pool)
    if r2.status != "ok" or not r2.player_id:
        return _clarify_player(turn_id, snapshot_id, "compare_players", r2, "player", scope)

    p1, p2 = r1.player_id, r2.player_id
    ddf = _scope_filter(session.archive.deliveries.filter(pl.col("innings") <= 2), scope, cutoff)
    metric = q.metric or "runs"
    is_bowl = metric in {"wickets", "economy", "bowling_average", "bowling_strike_rate", "maidens"}
    n1, n2 = display_player_name(p1), display_player_name(p2)
    pref = _prefix(scope)

    if is_bowl:
        s1 = _compute_bowling_extended(ddf, p1)
        s2 = _compute_bowling_extended(ddf, p2)
        if not s1["legal"] or not s2["legal"]:
            return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent="compare_players", status="no_data", line=f"{pref}I need bowling figures for both players.")
        if metric == "economy":
            v1, v2 = s1["economy"], s2["economy"]
            winner = n1 if (s1["legal"] and (not s2["legal"] or v1 < v2)) else n2
            line = f"{pref}{winner} has the better economy: {n1} {v1:.2f} ({s1['overs']} ov) vs {n2} {v2:.2f} ({s2['overs']} ov)."
        else:
            v1, v2 = s1["wickets"], s2["wickets"]
            winner = n1 if v1 > v2 else (n2 if v2 > v1 else "They are tied")
            line = f"{pref}{winner}: {n1} has {v1} wickets (econ {s1['economy']:.2f}) vs {n2} with {v2} wickets (econ {s2['economy']:.2f})."
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=snapshot_id,
            intent="compare_players",
            status="ok",
            line=line,
            source_match_ids=ddf.filter(pl.col("bowler").is_in([p1,p2]))["match_id"].unique().sort().to_list(),
            details={"scope": scope, "metric": metric, "players": {n1: s1, n2: s2}, "understood": f"Compare {n1} vs {n2} ({metric})"},
        )

    s1 = _compute_batting_extended(ddf, p1)
    s2 = _compute_batting_extended(ddf, p2)
    if not all(s["balls"] and (metric != "average" or s["outs"]) for s in (s1, s2)):
        return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent="compare_players", status="no_data", line="Insufficient batting records to compare both players.")
    if metric == "strike_rate":
        v1, v2 = s1["strikeRate"], s2["strikeRate"]
        winner = n1 if v1 > v2 else (n2 if v2 > v1 else "They are tied")
        line = f"{pref}{winner} has the better IPL strike rate: {n1} {v1} ({s1['runs']} off {s1['balls']}) vs {n2} {v2} ({s2['runs']} off {s2['balls']})."
    elif metric == "average":
        v1, v2 = s1["average"] or 0.0, s2["average"] or 0.0
        winner = n1 if v1 > v2 else (n2 if v2 > v1 else "They are tied")
        line = f"{pref}{winner} has the better IPL average: {n1} {s1['average']} vs {n2} {s2['average']}."
    elif metric in {"sixes", "fours", "hundreds", "fifties", "ducks", "boundary_pct"}:
        key_map = {"sixes": "sixes", "fours": "fours", "hundreds": "hundreds", "fifties": "fifties", "ducks": "ducks", "boundary_pct": "boundaryPct"}
        k = key_map[metric]
        v1, v2 = s1[k], s2[k]
        winner = n1 if v1 > v2 else (n2 if v2 > v1 else "They are tied")
        lbl = metric.replace("_", " ")
        line = f"{pref}{winner} leads on {lbl}: {n1} {v1} vs {n2} {v2}."
    else:
        v1, v2 = s1["runs"], s2["runs"]
        winner = n1 if v1 > v2 else (n2 if v2 > v1 else "They are tied")
        line = f"{pref}{winner} leads on runs: {n1} {v1} (SR {s1['strikeRate']}) vs {n2} {v2} (SR {s2['strikeRate']})."
    return StatsResponse(
        turn_id=turn_id,
        snapshot_id=snapshot_id,
        intent="compare_players",
        status="ok",
        line=line,
        source_match_ids=ddf.filter(pl.col("batter").is_in([p1,p2]))["match_id"].unique().sort().to_list(),
        details={"scope": scope, "metric": metric, "players": {n1: s1, n2: s2}, "understood": f"Compare {n1} vs {n2} ({metric})"},
    )


def _execute_matchup_leader(
    session: ReplaySession,
    turn_id: str,
    snapshot_id: str,
    q,
    scope: str,
    cutoff: str,
) -> StatsResponse:
    roster, pool = _player_pool(session, scope, cutoff)
    ddf = _scope_filter(session.archive.deliveries.filter(pl.col("innings") <= 2), scope, cutoff)
    if q.phase in PHASE_OVERS:
        lo, hi = PHASE_OVERS[q.phase]
        ddf = ddf.filter((pl.col("over") >= lo) & (pl.col("over") <= hi))
    pref = _prefix(scope)

    # Special: consecutive sixes check ("Has Kohli ever hit three consecutive sixes against Bumrah?")
    if q.aggregation == "consecutive_sixes":
        r_bat = _resolve_one(q.batter or "", roster, pool)
        r_bowl = _resolve_one(q.bowler or "", roster, pool)
        if r_bat.status != "ok" or not r_bat.player_id:
            return _clarify_player(turn_id, snapshot_id, "matchup_leader", r_bat, "batter", scope)
        if r_bowl.status != "ok" or not r_bowl.player_id:
            return _clarify_player(turn_id, snapshot_id, "matchup_leader", r_bowl, "bowler", scope)
        bat, bowl = r_bat.player_id, r_bowl.player_id
        seq = (
            ddf.filter((pl.col("batter") == bat) & (pl.col("bowler") == bowl))
            .sort(["date", "match_id", "innings", "over", "ball_in_over"])
        )
        rows = seq.select(["match_id", "date", "innings", "over", "ball_in_over", "runs_off_bat"]).to_dicts()
        max_streak = 0
        streak_mid = None
        streak_date = None
        cur = 0
        last_key = None
        for r in rows:
            key = (r["match_id"], r["innings"], r["over"], r["ball_in_over"])
            if int(r["runs_off_bat"]) == 6 and last_key == (*key[:3], key[3] - 1):
                cur += 1
                last_key = key
            elif int(r["runs_off_bat"]) == 6:
                cur = 1
                last_key = key
            else:
                cur = 0
                last_key = key
            if cur > max_streak:
                max_streak = cur
                streak_mid = int(r["match_id"])
                streak_date = str(r["date"])
        bn, bwn = display_player_name(bat), display_player_name(bowl)
        if max_streak >= 3:
            line = f"Yes. {bn} hit {max_streak} consecutive sixes off {bwn} on {streak_date}."
            src = [streak_mid] if streak_mid else []
        else:
            line = f"No. {pref}{bn}'s longest run of consecutive sixes against {bwn} in one innings is {max_streak}."
            src = [streak_mid] if streak_mid else []
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=snapshot_id,
            intent="matchup_leader",
            status="ok",
            line=line,
            source_match_ids=src,
            details={"scope": scope, "maxConsecutiveSixes": max_streak, "understood": f"Consecutive sixes: {bn} vs {bwn}"},
        )

    # Bowler who dismissed <batter> the most
    if q.aggregation == "nemesis_bowler":
        res = _resolve_one(q.batter or q.player or "", roster, pool)
        if res.status != "ok" or not res.player_id:
            return _clarify_player(turn_id, snapshot_id, "matchup_leader", res, "batter", scope)
        bat = res.player_id
        grp = (
            ddf.filter((pl.col("batter") == bat) & pl.col("is_bowler_wicket"))
            .group_by("bowler")
            .agg([pl.len().alias("outs"), pl.col("match_id").n_unique().alias("matches")])
            .sort(["outs", "matches"], descending=[True, False])
            .head(5)
        )
        if grp.is_empty():
            return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent="matchup_leader", status="no_data", line=f"{pref}no bowler dismissals found for {display_player_name(bat)}.")
        best = grp.row(0, named=True)
        outs = int(best["outs"])
        bname = display_player_name(str(best["bowler"]))
        src_ids = [int(x) for x in ddf.filter((pl.col("batter") == bat) & (pl.col("bowler") == best["bowler"]) & pl.col("is_bowler_wicket"))["match_id"].unique().to_list()]
        line = f"{pref}{bname} has dismissed {display_player_name(bat)} the most: {outs} time{'s' if outs != 1 else ''}."
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=snapshot_id,
            intent="matchup_leader",
            status="ok",
            line=line,
            source_match_ids=src_ids,
            details={"scope": scope, "leaders": [{"bowler": display_player_name(str(r["bowler"])), "dismissals": int(r["outs"])} for r in grp.iter_rows(named=True)], "understood": f"Most dismissals vs {display_player_name(bat)}"},
        )

    # Batter who scored most runs/sixes/fours against <bowler>
    res = _resolve_one(q.bowler or q.player or "", roster, pool)
    if res.status != "ok" or not res.player_id:
        return _clarify_player(turn_id, snapshot_id, "matchup_leader", res, "bowler", scope)
    bowl = res.player_id
    metric = q.metric or "runs"
    agg_expr = (
        pl.col("runs_off_bat").sum().alias("val")
        if metric == "runs"
        else (pl.col("runs_off_bat") == (6 if metric == "sixes" else 4)).sum().alias("val")
    )
    grp = (
        ddf.filter(pl.col("bowler") == bowl)
        .group_by("batter")
        .agg([agg_expr, pl.col("runs_off_bat").sum().alias("runs"), pl.col("is_batter_ball").sum().alias("balls"), pl.col("is_bowler_wicket").sum().alias("outs")])
        .sort(["val", "runs", "balls"], descending=[True, True, False])
        .head(5)
    )
    if grp.is_empty():
        return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent="matchup_leader", status="no_data", line=f"{pref}no batters found against {display_player_name(bowl)}.")
    best = grp.row(0, named=True)
    bat_name = display_player_name(str(best["batter"]))
    bowl_name = display_player_name(bowl)
    src_ids = [int(x) for x in ddf.filter((pl.col("bowler") == bowl) & (pl.col("batter") == best["batter"]))["match_id"].unique().to_list()]
    if metric == "runs":
        sr = round(int(best["runs"]) * 100.0 / max(1, int(best["balls"])), 1)
        line = f"{pref}{bat_name} has scored the most runs against {bowl_name}: {int(best['runs'])} off {int(best['balls'])} balls (SR {sr}, {int(best['outs'])} out{'s' if int(best['outs']) != 1 else ''})."
    else:
        lbl = "sixes" if metric == "sixes" else "fours"
        line = f"{pref}{bat_name} has hit the most {lbl} against {bowl_name} with {int(best['val'])}."
    return StatsResponse(
        turn_id=turn_id,
        snapshot_id=snapshot_id,
        intent="matchup_leader",
        status="ok",
        line=line,
        source_match_ids=src_ids,
        details={"scope": scope, "metric": metric, "leaders": [{"batter": display_player_name(str(r["batter"])), "value": int(r["val"]), "runs": int(r["runs"]), "balls": int(r["balls"])} for r in grp.iter_rows(named=True)], "understood": f"Top batter vs {bowl_name} ({metric})"},
    )


def _execute_fielding_stats(session: ReplaySession, turn_id: str, snapshot_id: str, q, scope: str, cutoff: str) -> StatsResponse:
    from .engine import _apply_scope_and_filters, _filter_phrase
    rows = session.archive.deliveries.filter(pl.col("innings") <= 2)
    if scope == "current_match":
        rows = rows.filter(pl.col("match_id") == session.match_id)
        ddf = pl.concat([rows.filter(pl.col("innings") == 1),
                         rows.filter(pl.col("innings") == 2).sort(["over","ball_in_over"]).head(session.state().cursor)])
        pref = "In this replay so far, "
    else:
        ddf = _apply_scope_and_filters(rows, q, cutoff_date=cutoff, opposition_col="batting_team")
        pref = _prefix(scope)
    credited = pl.when(pl.col("wicket_type") == "caught and bowled").then(pl.col("bowler")).otherwise(pl.col("fielder"))
    kinds = {"catches":["caught","caught and bowled"], "stumpings":["stumped"], "run_outs":["run out"]}
    metric = q.metric or "catches"
    events = ddf.filter(pl.col("wicket_type").is_in(kinds[metric]))
    if q.player:
        roster, pool = _player_pool(session, scope, cutoff)
        res = _resolve_one(q.player, roster, pool)
        if res.status != "ok" or not res.player_id:
            return _clarify_player(turn_id, snapshot_id, "fielding_stats", res, "player", scope)
        p = res.player_id
        f = _compute_fielding_for_player(ddf, p)
        name = display_player_name(p)
        values = {"catches": f["catches"], "stumpings": f["stumpings"], "run_outs": f["runOuts"]}
        line = f"{pref}{name} has {values[metric]} {metric.replace('_', '-')}{_filter_phrase(q)}."
        ids = events.filter(credited == p)["match_id"].unique().sort().to_list()
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=snapshot_id,
            intent="fielding_stats",
            status="ok",
            line=line,
            source_match_ids=ids,
            details={"scope": scope, "fielding": f, "understood": f"Fielding stats: {name}"},
        )

    # Leaderboard
    if metric == "stumpings":
        grp = ddf.filter((pl.col("wicket_type") == "stumped") & pl.col("fielder").is_not_null()).group_by("fielder").len().sort("len", descending=True).head(5)
        lbl = "stumpings"
    elif metric == "run_outs":
        grp = ddf.filter((pl.col("wicket_type") == "run out") & pl.col("fielder").is_not_null()).group_by("fielder").len().sort("len", descending=True).head(5)
        lbl = "run-outs"
    else:
        c1 = ddf.filter((pl.col("wicket_type") == "caught") & pl.col("fielder").is_not_null()).select(pl.col("fielder").alias("p"))
        c2 = ddf.filter(pl.col("wicket_type") == "caught and bowled").select(pl.col("bowler").alias("p"))
        grp = pl.concat([c1, c2]).group_by("p").len().sort("len", descending=True).head(5).rename({"p": "fielder"})
        lbl = "catches"
    if grp.is_empty():
        return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent="fielding_stats", status="no_data", line=f"No {lbl} data found.")
    best = grp.row(0, named=True)
    line = f"{pref}{display_player_name(str(best['fielder']))} leads IPL {lbl} with {int(best['len'])}."
    return StatsResponse(
        turn_id=turn_id,
        snapshot_id=snapshot_id,
        intent="fielding_stats",
        status="ok",
        line=line,
        source_match_ids=events.filter(credited == best["fielder"])["match_id"].unique().sort().to_list(),
        details={"scope": scope, "metric": metric, "leaders": [{"player": display_player_name(str(r["fielder"])), "count": int(r["len"])} for r in grp.iter_rows(named=True)], "understood": f"Most {lbl}"},
    )


def _execute_player_profile(session: ReplaySession, turn_id: str, snapshot_id: str, q, scope: str, cutoff: str) -> StatsResponse:
    roster, pool = _player_pool(session, scope, cutoff)
    res = _resolve_one(q.player or "", roster, pool)
    if res.status != "ok" or not res.player_id:
        return _clarify_player(turn_id, snapshot_id, "player_profile", res, "player", scope)
    p = res.player_id
    ddf = _scope_filter(session.archive.deliveries.filter(pl.col("innings") <= 2), scope, cutoff)
    mp = session.archive.match_players.join(
        session.archive.matches.select(["match_id", "date", "season_year"]), on="match_id"
    )
    mp = _scope_filter(mp, scope, cutoff).filter(pl.col("player") == p)
    teams = sorted({short_team_name(str(t)) for t in mp["team"].drop_nulls().to_list()})
    seasons = sorted({int(y) for y in mp["season_year"].drop_nulls().to_list()})
    matches_played = int(mp["match_id"].n_unique())

    bat = _compute_batting_extended(ddf, p)
    bowl = _compute_bowling_extended(ddf, p)
    fld = _compute_fielding_for_player(ddf, p)
    name = display_player_name(p)
    pref = _prefix(scope)

    metric = q.metric or "profile"
    if (not matches_played or (q.discipline == "batting" and not bat["innings"])
            or (q.discipline == "bowling" and not bowl["innings"])):
        return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent=q.intent, status="no_data",
                             line=f"No qualifying IPL records for {name}.")
    if metric == "ducks":
        line = f"{pref}{name} has {bat['ducks']} IPL duck{'s' if bat['ducks'] != 1 else ''} in {bat['innings']} innings."
    elif metric == "not_outs":
        line = f"{pref}{name} has {bat['notOuts']} not-out innings out of {bat['innings']}."
    elif metric == "thirty_plus":
        line = f"{pref}{name} has {bat['thirtyPlus']} thirty-plus scores ({bat['fifties']} fifties, {bat['hundreds']} hundreds)."
    elif metric == "boundary_pct":
        line = f"{pref}{bat['boundaryPct']}% of {name}'s IPL runs come from boundaries ({bat['fours']} fours, {bat['sixes']} sixes)."
    elif metric == "dot_pct":
        if q.discipline == "bowling" and bowl["legal"]:
            line = f"{pref}{name}'s bowling dot-ball percentage is {bowl['dotPct']}% ({bowl['dots']} dots in {bowl['overs']} overs)."
        else:
            line = f"{pref}{name}'s batting dot-ball percentage is {bat['dotPct']}% ({bat['dots']} dots in {bat['balls']} balls)."
    elif metric == "maidens":
        line = f"{pref}{name} has bowled {bowl['maidens']} maiden over{'s' if bowl['maidens'] != 1 else ''} in the IPL."
    elif metric == "four_fers":
        line = f"{pref}{name} has {bowl['fourFers']} four-wicket hauls and {bowl['fiveFers']} five-wicket hauls."
    elif metric == "five_fers":
        line = f"{pref}{name} has {bowl['fiveFers']} five-wicket haul{'s' if bowl['fiveFers'] != 1 else ''} ({bowl['fourFers']} four-fers)."
    elif metric == "best_season":
        if bat["bestSeason"]:
            line = f"{pref}{name}'s best IPL batting season was {bat['bestSeason']} with {bat['bestSeasonRuns']} runs."
        else:
            line = f"{pref}no batting season data found for {name}."
    elif metric == "debut":
        first_dt = str(mp.sort("date").row(0, named=True)["date"]) if not mp.is_empty() else bat.get("firstDate")
        line = f"{name}'s earliest IPL match in this dataset was {first_dt} ({len(seasons)} season{'s' if len(seasons) != 1 else ''}: {', '.join(teams)})."
    else:
        parts = [f"{pref}{name} has played {matches_played} IPL matches across {len(seasons)} seasons ({', '.join(teams[:5])})."]
        if bat["runs"]:
            parts.append(
                f"Batting: {bat['runs']} runs (avg {bat['average']}, SR {bat['strikeRate']}, HS {bat['highestScore']}, "
                f"{bat['hundreds']} 100s, {bat['fifties']} 50s, {bat['sixes']} sixes, {bat['ducks']} ducks, {bat['boundaryPct']}% boundary runs)."
            )
        if bowl["legal"] >= 6:
            parts.append(
                f"Bowling: {bowl['wickets']} wickets in {bowl['overs']} overs (econ {bowl['economy']:.2f}, best {bowl['bestFigures']}, {bowl['maidens']} maidens)."
            )
        if fld["total"]:
            parts.append(f"Fielding: {fld['catches']} catches, {fld['stumpings']} stumpings, {fld['runOuts']} run-outs.")
        line = " ".join(parts)

    return StatsResponse(
        turn_id=turn_id,
        snapshot_id=snapshot_id,
        intent="player_profile",
        status="ok",
        line=line,
        source_match_ids=mp["match_id"].unique().sort().to_list(),
        details={
            "scope": scope,
            "matches": matches_played,
            "seasons": seasons,
            "teams": teams,
            "batting": bat,
            "bowling": bowl,
            "fielding": fld,
            "understood": f"Player profile: {name} ({metric})",
        },
    )


def _execute_pressure_stat(session: ReplaySession, turn_id: str, snapshot_id: str, q, scope: str, cutoff: str) -> StatsResponse:
    final_ids, playoff_ids, _ = _season_finals_and_playoffs(session.archive)
    ddf = _scope_filter(session.archive.deliveries, scope, cutoff)
    pref = _prefix(scope)
    sit = q.aggregation or "finals"

    if sit == "super_over":
        so = ddf.filter(pl.col("innings") >= 3)
        if q.player:
            roster, pool = _player_pool(session, scope, cutoff)
            res = _resolve_one(q.player, roster, pool)
            if res.status == "ok" and res.player_id:
                p = res.player_id
                bat_so = so.filter(pl.col("batter") == p)
                bowl_so = so.filter(pl.col("bowler") == p)
                name = display_player_name(p)
                return StatsResponse(
                    turn_id=turn_id,
                    snapshot_id=snapshot_id,
                    intent="pressure_stat",
                    status="ok",
                    line=f"{pref}in Super Overs, {name} has {int(bat_so['runs_off_bat'].sum())} runs off {int(bat_so['is_batter_ball'].sum())} balls and {int(bowl_so['is_bowler_wicket'].sum())} wickets.",
                    source_match_ids=[int(x) for x in so["match_id"].unique().to_list()[:10]],
                    details={"scope": scope, "situation": "super_over"},
                )
        n_so = int(so["match_id"].n_unique())
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=snapshot_id,
            intent="pressure_stat",
            status="ok",
            line=f"{pref}there have been {n_so} IPL matches with Super Overs in the dataset.",
            source_match_ids=[int(x) for x in so["match_id"].unique().to_list()[:15]],
            details={"scope": scope, "situation": "super_over", "matches": n_so},
        )

    sub = ddf.filter(pl.col("innings") <= 2)
    label = "in IPL"
    if sit == "finals":
        sub = sub.filter(pl.col("match_id").is_in(list(final_ids)))
        label = "in IPL finals"
    elif sit == "playoffs":
        sub = sub.filter(pl.col("match_id").is_in(list(playoff_ids)))
        label = "in IPL playoffs"
    elif sit == "final_over":
        sub = sub.filter(pl.col("over") == 20)
        label = "in the 20th over"
    elif sit == "chases_200":
        inn1 = sub.filter(pl.col("innings") == 1).group_by("match_id").agg(pl.col("total_runs").sum().alias("inn1"))
        big_mids = [int(x) for x in inn1.filter(pl.col("inn1") >= 200)["match_id"].to_list()]
        sub = sub.filter((pl.col("innings") == 2) & pl.col("match_id").is_in(big_mids))
        label = "in 200+ chases"
    elif sit == "rrr_12":
        inn1 = sub.filter(pl.col("innings") == 1).group_by("match_id").agg(pl.col("total_runs").sum().alias("inn1"))
        c2 = (
            sub.filter(pl.col("innings") == 2)
            .sort(["match_id", "over", "ball_in_over"])
            .join(inn1, on="match_id")
            .with_columns(
                [
                    pl.col("total_runs").cum_sum().shift(1, fill_value=0).over("match_id").alias("prev_runs"),
                    pl.col("is_legal").cum_sum().shift(1, fill_value=0).over("match_id").alias("prev_legal"),
                ]
            )
            .with_columns((120 - pl.col("prev_legal")).alias("rem_balls"))
            .filter((pl.col("rem_balls") > 0) & ((pl.col("inn1") + 1 - pl.col("prev_runs")) * 6.0 / pl.col("rem_balls") >= 12.0))
        )
        sub = c2
        label = "when required rate is 12+"

    if not q.player:
        m_cnt = int(sub["match_id"].n_unique())
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=snapshot_id,
            intent="pressure_stat",
            status="ok",
            line=f"{pref}there are {m_cnt} matches with data {label} ({int(sub['runs_off_bat'].sum())} bat runs, {int(sub['is_bowler_wicket'].sum())} wickets).",
            details={"scope": scope, "situation": sit, "matches": m_cnt},
        )

    roster, pool = _player_pool(session, scope, cutoff)
    res = _resolve_one(q.player, roster, pool)
    if res.status != "ok" or not res.player_id:
        return _clarify_player(turn_id, snapshot_id, "pressure_stat", res, "player", scope)
    p = res.player_id
    bat = _compute_batting_extended(sub, p)
    bowl = _compute_bowling_extended(sub, p)
    name = display_player_name(p)
    parts = []
    if bat["balls"]:
        parts.append(f"{bat['runs']} runs off {bat['balls']} balls (SR {bat['strikeRate']}, HS {bat['highestScore']}, {bat['sixes']} sixes)")
    if bowl["legal"]:
        parts.append(f"{bowl['wickets']} wickets in {bowl['overs']} overs (econ {bowl['economy']:.2f})")
    if not parts:
        return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent="pressure_stat", status="no_data", line=f"{pref}{name} has no deliveries recorded {label}.")
    m_ids = [int(x) for x in sub.filter((pl.col("batter") == p) | (pl.col("bowler") == p))["match_id"].unique().to_list()]
    return StatsResponse(
        turn_id=turn_id,
        snapshot_id=snapshot_id,
        intent="pressure_stat",
        status="ok",
        line=f"{pref}{label}, {name} has {' and '.join(parts)} ({len(m_ids)} match{'es' if len(m_ids) != 1 else ''}).",
        source_match_ids=m_ids,
        details={"scope": scope, "situation": sit, "batting": bat, "bowling": bowl, "understood": f"{name} {label}"},
    )


def _execute_ipl_record(session: ReplaySession, turn_id: str, snapshot_id: str, q, scope: str, cutoff: str) -> StatsResponse:
    rec = q.metric or "most_runs"
    mdf = _scope_filter(session.archive.matches, scope, cutoff)
    ddf = _scope_filter(session.archive.deliveries.filter(pl.col("innings") <= 2), scope, cutoff)
    pref = _prefix(scope)
    src: list[int] = []
    leaders: list[dict[str, Any]] = []

    if rec == "most_runs":
        grp = ddf.group_by("batter").agg([pl.col("runs_off_bat").sum().alias("val"), pl.col("is_batter_ball").sum().alias("balls")]).sort("val", descending=True).head(5)
        b = grp.row(0, named=True)
        line = f"{pref}{display_player_name(str(b['batter']))} leads IPL batting with {int(b['val'])} runs."
        leaders = [{"player": display_player_name(str(r["batter"])), "runs": int(r["val"])} for r in grp.iter_rows(named=True)]
    elif rec == "highest_score":
        grp = ddf.group_by(["match_id", "date", "batter", "batting_team"]).agg([pl.col("runs_off_bat").sum().alias("runs"), pl.col("is_batter_ball").sum().alias("balls")]).sort(["runs", "balls"], descending=[True, False]).head(5)
        b = grp.row(0, named=True)
        src = [int(b["match_id"])]
        line = f"{pref}the highest individual IPL score is {int(b['runs'])} off {int(b['balls'])} by {display_player_name(str(b['batter']))} on {b['date']}."
        leaders = [{"player": display_player_name(str(r["batter"])), "runs": int(r["runs"]), "balls": int(r["balls"]), "matchId": int(r["match_id"])} for r in grp.iter_rows(named=True)]
    elif rec == "fastest_century":
        cum = (
            ddf.sort(["match_id", "innings", "over", "ball_in_over"])
            .with_columns([
                pl.col("runs_off_bat").cum_sum().over(["match_id", "innings", "batter"]).alias("cruns"),
                pl.col("is_batter_ball").cum_sum().over(["match_id", "innings", "batter"]).alias("cballs"),
            ])
            .filter(pl.col("cruns") >= 100)
            .group_by(["match_id", "date", "batter"])
            .agg(pl.col("cballs").min().alias("balls"))
            .sort("balls")
            .head(5)
        )
        b = cum.row(0, named=True)
        src = [int(b["match_id"])]
        line = f"{pref}the fastest IPL century is off {int(b['balls'])} balls by {display_player_name(str(b['batter']))} on {b['date']}."
        leaders = [{"player": display_player_name(str(r["batter"])), "balls": int(r["balls"]), "matchId": int(r["match_id"])} for r in cum.iter_rows(named=True)]
    elif rec == "fastest_fifty":
        cum = (
            ddf.sort(["match_id", "innings", "over", "ball_in_over"])
            .with_columns([
                pl.col("runs_off_bat").cum_sum().over(["match_id", "innings", "batter"]).alias("cruns"),
                pl.col("is_batter_ball").cum_sum().over(["match_id", "innings", "batter"]).alias("cballs"),
            ])
            .filter(pl.col("cruns") >= 50)
            .group_by(["match_id", "date", "batter"])
            .agg(pl.col("cballs").min().alias("balls"))
            .sort("balls")
            .head(5)
        )
        b = cum.row(0, named=True)
        src = [int(b["match_id"])]
        line = f"{pref}the fastest IPL half-century is off {int(b['balls'])} balls by {display_player_name(str(b['batter']))} on {b['date']}."
        leaders = [{"player": display_player_name(str(r["batter"])), "balls": int(r["balls"]), "matchId": int(r["match_id"])} for r in cum.iter_rows(named=True)]
    elif rec in {"most_centuries", "most_fifties"}:
        inn = ddf.group_by(["match_id", "innings", "batter"]).agg(pl.col("runs_off_bat").sum().alias("runs"))
        filt = pl.col("runs") >= 100 if rec == "most_centuries" else ((pl.col("runs") >= 50) & (pl.col("runs") < 100))
        grp = inn.filter(filt).group_by("batter").len().sort("len", descending=True).head(5)
        b = grp.row(0, named=True)
        lbl = "centuries" if rec == "most_centuries" else "half-centuries"
        line = f"{pref}{display_player_name(str(b['batter']))} has the most IPL {lbl} with {int(b['len'])}."
        leaders = [{"player": display_player_name(str(r["batter"])), "count": int(r["len"])} for r in grp.iter_rows(named=True)]
    elif rec in {"most_sixes", "most_fours"}:
        val = 6 if rec == "most_sixes" else 4
        lbl = "sixes" if val == 6 else "fours"
        grp = ddf.filter(pl.col("runs_off_bat") == val).group_by("batter").len().sort("len", descending=True).head(5)
        b = grp.row(0, named=True)
        line = f"{pref}{display_player_name(str(b['batter']))} has the most IPL {lbl} with {int(b['len'])}."
        leaders = [{"player": display_player_name(str(r["batter"])), "count": int(r["len"])} for r in grp.iter_rows(named=True)]
    elif rec == "highest_sr":
        grp = (
            ddf.group_by("batter")
            .agg([pl.col("runs_off_bat").sum().alias("runs"), pl.col("is_batter_ball").sum().alias("balls")])
            .filter(pl.col("balls") >= 500)
            .with_columns((pl.col("runs") * 100.0 / pl.col("balls")).alias("sr"))
            .sort("sr", descending=True)
            .head(5)
        )
        b = grp.row(0, named=True)
        line = f"{pref}{display_player_name(str(b['batter']))} has the highest IPL strike rate (min 500 balls) at {float(b['sr']):.1f} ({int(b['runs'])} off {int(b['balls'])})."
        leaders = [{"player": display_player_name(str(r["batter"])), "sr": round(float(r["sr"]), 1), "balls": int(r["balls"])} for r in grp.iter_rows(named=True)]
    elif rec == "most_runs_season":
        grp = ddf.group_by(["season_year", "batter"]).agg(pl.col("runs_off_bat").sum().alias("runs")).sort("runs", descending=True).head(5)
        b = grp.row(0, named=True)
        line = f"{pref}the most runs in a single IPL season is {int(b['runs'])} by {display_player_name(str(b['batter']))} in {int(b['season_year'])}."
    elif rec == "most_sixes_season":
        grp = ddf.filter(pl.col("runs_off_bat") == 6).group_by(["season_year", "batter"]).len().sort("len", descending=True).head(5)
        b = grp.row(0, named=True)
        line = f"{pref}the most sixes in a single IPL season is {int(b['len'])} by {display_player_name(str(b['batter']))} in {int(b['season_year'])}."
    elif rec == "most_wickets":
        grp = ddf.group_by("bowler").agg([pl.col("is_bowler_wicket").sum().alias("wkts"), pl.col("match_id").n_unique().alias("matches")]).sort("wkts", descending=True).head(5)
        b = grp.row(0, named=True)
        line = f"{pref}{display_player_name(str(b['bowler']))} leads IPL bowling with {int(b['wkts'])} wickets in {int(b['matches'])} matches."
        leaders = [{"player": display_player_name(str(r["bowler"])), "wickets": int(r["wkts"])} for r in grp.iter_rows(named=True)]
    elif rec == "most_wickets_season":
        grp = ddf.group_by(["season_year", "bowler"]).agg(pl.col("is_bowler_wicket").sum().alias("wkts")).sort("wkts", descending=True).head(5)
        b = grp.row(0, named=True)
        line = f"{pref}the most wickets in a single IPL season is {int(b['wkts'])} by {display_player_name(str(b['bowler']))} in {int(b['season_year'])}."
    elif rec == "best_figures":
        grp = ddf.group_by(["match_id", "date", "bowler"]).agg([pl.col("is_bowler_wicket").sum().alias("wkts"), pl.col("bowler_runs").sum().alias("runs")]).sort(["wkts", "runs"], descending=[True, False]).head(5)
        b = grp.row(0, named=True)
        src = [int(b["match_id"])]
        line = f"{pref}the best IPL bowling figures are {int(b['wkts'])} for {int(b['runs'])} by {display_player_name(str(b['bowler']))} on {b['date']}."
    elif rec == "best_economy":
        grp = ddf.group_by("bowler").agg([pl.col("bowler_runs").sum().alias("runs"), pl.col("is_legal").sum().alias("legal")]).filter(pl.col("legal") >= 300).with_columns((pl.col("runs") * 6.0 / pl.col("legal")).alias("econ")).sort("econ").head(5)
        b = grp.row(0, named=True)
        line = f"{pref}{display_player_name(str(b['bowler']))} has the best IPL economy (min 50 overs) at {float(b['econ']):.2f}."
    elif rec == "most_maidens":
        ov = ddf.group_by(["match_id", "innings", "over", "bowler"]).agg([pl.col("is_legal").sum().alias("legal"), pl.col("bowler_runs").sum().alias("runs")])
        grp = ov.filter((pl.col("legal") >= 6) & (pl.col("runs") == 0)).group_by("bowler").len().sort("len", descending=True).head(5)
        b = grp.row(0, named=True)
        line = f"{pref}{display_player_name(str(b['bowler']))} has bowled the most IPL maiden overs with {int(b['len'])}."
    elif rec in {"most_four_fers", "most_five_fers"}:
        sp = ddf.group_by(["match_id", "innings", "bowler"]).agg(pl.col("is_bowler_wicket").sum().alias("wkts"))
        filt = (pl.col("wkts") >= 5) if rec == "most_five_fers" else (pl.col("wkts") == 4)
        grp = sp.filter(filt).group_by("bowler").len().sort("len", descending=True).head(5)
        b = grp.row(0, named=True)
        lbl = "five-wicket hauls" if rec == "most_five_fers" else "four-wicket hauls"
        line = f"{pref}{display_player_name(str(b['bowler']))} has the most IPL {lbl} with {int(b['len'])}."
    elif rec == "most_dots":
        grp = ddf.filter(pl.col("is_legal") & (pl.col("bowler_runs") == 0)).group_by("bowler").len().sort("len", descending=True).head(5)
        b = grp.row(0, named=True)
        line = f"{pref}{display_player_name(str(b['bowler']))} has bowled the most IPL dot balls with {int(b['len'])}."
    elif rec in {"most_powerplay_wickets", "most_death_wickets"}:
        lo, hi = (1, 6) if rec == "most_powerplay_wickets" else (16, 20)
        lbl = "powerplay" if rec == "most_powerplay_wickets" else "death-over"
        grp = ddf.filter((pl.col("over") >= lo) & (pl.col("over") <= hi)).group_by("bowler").agg(pl.col("is_bowler_wicket").sum().alias("wkts")).sort("wkts", descending=True).head(5)
        b = grp.row(0, named=True)
        line = f"{pref}{display_player_name(str(b['bowler']))} has the most IPL {lbl} wickets with {int(b['wkts'])}."
    elif rec == "most_expensive_over":
        ov = ddf.group_by(["match_id", "date", "over", "bowler", "batting_team"]).agg([pl.col("total_runs").sum().alias("runs"), pl.col("bowler_runs").sum().alias("bruns"), (pl.col("runs_off_bat") == 6).sum().alias("sixes")]).sort("runs", descending=True).head(5)
        b = ov.row(0, named=True)
        src = [int(b["match_id"])]
        line = f"{pref}the most expensive IPL over cost {int(b['runs'])} runs off {display_player_name(str(b['bowler']))} (over {int(b['over'])}, {b['date']}, {int(b['sixes'])} sixes)."
    elif rec == "most_wickets_over":
        ov = ddf.group_by(["match_id", "date", "over", "bowler"]).agg(pl.col("is_bowler_wicket").sum().alias("wkts")).sort("wkts", descending=True).head(5)
        b = ov.row(0, named=True)
        src = [int(b["match_id"])]
        line = f"{pref}the most bowler wickets in a single IPL over is {int(b['wkts'])} by {display_player_name(str(b['bowler']))} on {b['date']}."
    elif rec in {"highest_total", "lowest_total", "highest_chase", "lowest_defence"}:
        inn = ddf.group_by(["match_id", "date", "innings", "batting_team", "bowling_team"]).agg([pl.col("total_runs").sum().alias("total"), pl.col("is_wicket_lost").sum().alias("wkts"), pl.col("is_legal").sum().alias("legal")])
        if rec == "highest_total":
            b = inn.sort("total", descending=True).row(0, named=True)
            src = [int(b["match_id"])]
            line = f"{pref}the highest IPL team total is {int(b['total'])}/{int(b['wkts'])} by {short_team_name(str(b['batting_team']))} on {b['date']}."
        elif rec == "lowest_total":
            # Full/all-out innings only (avoid rain-abandoned 2-over stubs)
            b = inn.filter((pl.col("wkts") >= 10) | (pl.col("legal") >= 120)).sort("total").row(0, named=True)
            src = [int(b["match_id"])]
            line = f"{pref}the lowest completed IPL team total is {int(b['total'])}/{int(b['wkts'])} by {short_team_name(str(b['batting_team']))} on {b['date']}."
        elif rec == "highest_chase":
            w_df = mdf.filter(pl.col("winner").is_not_null()).select(["match_id", "winner"])
            ch = inn.filter(pl.col("innings") == 2).join(w_df, on="match_id").filter(pl.col("batting_team") == pl.col("winner")).sort("total", descending=True)
            b = ch.row(0, named=True)
            src = [int(b["match_id"])]
            line = f"{pref}the highest successful IPL run chase is {int(b['total'])}/{int(b['wkts'])} by {short_team_name(str(b['batting_team']))} on {b['date']}."
        else:
            w_df = mdf.filter(pl.col("winner").is_not_null() & pl.col("method").is_null()).select(["match_id", "winner"])
            df1 = inn.filter((pl.col("innings") == 1) & (pl.col("legal") >= 108)).join(w_df, on="match_id").filter(pl.col("batting_team") == pl.col("winner")).sort("total")
            b = df1.row(0, named=True)
            src = [int(b["match_id"])]
            line = f"{pref}the lowest successful IPL defence (no D/L) is {int(b['total'])} by {short_team_name(str(b['batting_team']))} on {b['date']}."
    elif rec == "biggest_win_runs":
        b = mdf.filter(pl.col("winner_runs").is_not_null()).sort("winner_runs", descending=True).row(0, named=True)
        src = [int(b["match_id"])]
        line = f"{pref}the biggest IPL win by runs is {int(b['winner_runs'])} runs by {short_team_name(str(b['winner']))} on {b['date']}."
    elif rec == "biggest_win_wickets":
        b = mdf.filter(pl.col("winner_wickets").is_not_null()).sort("winner_wickets", descending=True).row(0, named=True)
        src = [int(b["match_id"])]
        line = f"{pref}the biggest IPL win by wickets is {int(b['winner_wickets'])} wickets (done by {short_team_name(str(b['winner']))}, e.g. on {b['date']})."
    elif rec == "most_titles":
        final_ids, _, _ = _season_finals_and_playoffs(session.archive)
        fins = mdf.filter(pl.col("match_id").is_in(list(final_ids)) & pl.col("winner").is_not_null()).with_columns(pl.col("winner").replace(CANONICAL_TEAM).alias("cw"))
        grp = fins.group_by("cw").len().sort("len", descending=True)
        if grp.is_empty():
            return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent="ipl_record", status="no_data", line=f"{pref}no completed IPL finals found.")
        top_n = int(grp.row(0, named=True)["len"])
        tied = [short_team_name(str(r["cw"])) for r in grp.filter(pl.col("len") == top_n).iter_rows(named=True)]
        line = f"{pref}{' and '.join(tied)} lead IPL titles with {top_n} title{'s' if top_n != 1 else ''}."
    elif rec == "most_consecutive_fifties":
        inn = ddf.group_by(["match_id", "date", "innings", "batter"]).agg(pl.col("runs_off_bat").sum().alias("runs")).sort(["batter", "date", "match_id", "innings"])
        best_p, best_s = "", 0
        cur_p, cur_s = "", 0
        for r in inn.select(["batter", "runs"]).iter_rows():
            p, runs = str(r[0]), int(r[1])
            if p != cur_p:
                cur_p, cur_s = p, 0
            cur_s = cur_s + 1 if runs >= 50 else 0
            if cur_s > best_s:
                best_s, best_p = cur_s, p
        line = f"{pref}{display_player_name(best_p)} holds the longest streak of consecutive 50+ IPL scores at {best_s}."
    else:
        return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent="ipl_record", status="clarify", line="Ask for most runs, most wickets, highest score, fastest century, fastest fifty, most sixes, most titles, or most expensive over.")

    if not src:
        if rec == "most_titles":
            src = fins["match_id"].sort().to_list()
        elif rec == "most_consecutive_fifties":
            src = inn.filter(pl.col("batter") == best_p)["match_id"].unique().sort().to_list()
        else:
            role = "batter" if "batter" in b else "bowler"
            records = ddf.filter(pl.col(role) == b[role])
            if "season_year" in b:
                records = records.filter(pl.col("season_year") == b["season_year"])
            src = records["match_id"].unique().sort().to_list()
    return StatsResponse(
        turn_id=turn_id,
        snapshot_id=snapshot_id,
        intent="ipl_record",
        status="ok",
        line=line,
        source_match_ids=src,
        details={"scope": scope, "record": rec, "leaders": leaders, "understood": f"IPL record: {rec.replace('_', ' ')}"},
    )


def _execute_team_record(session: ReplaySession, turn_id: str, snapshot_id: str, q, scope: str, cutoff: str) -> StatsResponse:
    canon = canonical_team_name(q.team or q.opposition or "")
    mdf = _scope_filter(session.archive.matches, scope, cutoff).with_columns([
        pl.col("team1").replace(CANONICAL_TEAM).alias("c1"),
        pl.col("team2").replace(CANONICAL_TEAM).alias("c2"),
        pl.col("winner").replace(CANONICAL_TEAM).alias("cw"),
    ])
    ddf = _scope_filter(session.archive.deliveries.filter(pl.col("innings") <= 2), scope, cutoff).with_columns([
        pl.col("batting_team").replace(CANONICAL_TEAM).alias("cb"),
        pl.col("bowling_team").replace(CANONICAL_TEAM).alias("cbo"),
    ])
    pref = _prefix(scope)
    tn = short_team_name(canon)

    # Special: "Which team has won the most matches against <team>?"
    if q.aggregation == "most_wins_against":
        games = mdf.filter(((pl.col("c1") == canon) | (pl.col("c2") == canon)) & pl.col("cw").is_not_null() & (pl.col("cw") != canon))
        grp = games.group_by("cw").len().sort("len", descending=True).head(3)
        if grp.is_empty():
            return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent="team_record", status="no_data", line=f"{pref}no defeats recorded for {tn}.")
        b = grp.row(0, named=True)
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=snapshot_id,
            intent="team_record",
            status="ok",
            line=f"{pref}{short_team_name(str(b['cw']))} has won the most matches against {tn} with {int(b['len'])} wins.",
            source_match_ids=games.filter(pl.col("cw") == b["cw"])["match_id"].sort().to_list(),
            details={"scope": scope, "team": tn, "understood": f"Most wins vs {tn}"},
        )

    tm = mdf.filter((pl.col("c1") == canon) | (pl.col("c2") == canon))
    if tm.is_empty():
        return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent="team_record", status="no_data", line=f"{pref}no IPL matches found for {tn}.")
    played = int(tm.height)
    won = int(tm.filter(pl.col("cw") == canon).height)
    ties = int(tm.filter(pl.col("result") == "tie").height)
    nr = int(tm.filter(pl.col("result") == "no result").height)
    lost = played - won - ties - nr
    win_pct = round(won * 100.0 / max(1, played - nr), 1)

    final_ids, playoff_ids, _ = _season_finals_and_playoffs(session.archive)
    fins = tm.filter(pl.col("match_id").is_in(list(final_ids)))
    titles = int(fins.filter(pl.col("cw") == canon).height)
    runner_ups = int(fins.filter(pl.col("cw").is_not_null() & (pl.col("cw") != canon)).height)
    playoffs = int(tm.filter(pl.col("match_id").is_in(list(playoff_ids))).height)

    t_bat = ddf.filter(pl.col("cb") == canon)
    inn = t_bat.group_by(["match_id", "date", "innings"]).agg([pl.col("total_runs").sum().alias("total"), pl.col("is_wicket_lost").sum().alias("wkts"), pl.col("is_legal").sum().alias("legal")])
    hi = inn.sort("total", descending=True).row(0, named=True)
    comp = inn.filter((pl.col("wkts") >= 10) | (pl.col("legal") >= 120))
    lo = comp.sort("total").row(0, named=True) if not comp.is_empty() else hi
    t200 = int(inn.filter(pl.col("total") >= 200).height)
    t250 = int(inn.filter(pl.col("total") >= 250).height)
    sixes = int((t_bat["runs_off_bat"] == 6).sum())

    ch_won = inn.filter(pl.col("innings") == 2).join(tm.select(["match_id", "cw"]), on="match_id").filter(pl.col("cw") == canon).sort("total", descending=True)
    hi_chase = int(ch_won.row(0, named=True)["total"]) if not ch_won.is_empty() else 0

    line = (
        f"{pref}{tn} have played {played} matches: {won} won, {lost} lost, {ties} tied, {nr} no result ({win_pct}% win rate). "
        f"{titles} title{'s' if titles != 1 else ''}, {runner_ups} runner-up, {playoffs} playoff games. "
        f"Highest total {int(hi['total'])}, lowest {int(lo['total'])}, highest chase {hi_chase}, {t200} scores of 200+ ({sixes} sixes)."
    )
    return StatsResponse(
        turn_id=turn_id,
        snapshot_id=snapshot_id,
        intent="team_record",
        status="ok",
        line=line,
        source_match_ids=tm["match_id"].sort().to_list(),
        details={
            "scope": scope,
            "team": tn,
            "played": played, "won": won, "lost": lost, "ties": ties, "noResults": nr, "winPct": win_pct,
            "titles": titles, "runnerUps": runner_ups, "playoffs": playoffs,
            "highestTotal": int(hi["total"]), "lowestTotal": int(lo["total"]), "highestChase": hi_chase,
            "totals200Plus": t200, "totals250Plus": t250, "sixes": sixes,
            "understood": f"Team record: {tn}",
        },
    )


def _execute_venue_profile(session: ReplaySession, turn_id: str, snapshot_id: str, q, scope: str, cutoff: str) -> StatsResponse:
    mdf = _scope_filter(session.archive.matches, scope, cutoff)
    ddf = _scope_filter(session.archive.deliveries.filter(pl.col("innings") <= 2), scope, cutoff)
    if q.venue:
        mdf = mdf.filter(pl.col("venue_canonical") == q.venue)
        ddf = ddf.filter(pl.col("venue_canonical") == q.venue)
        vname = q.venue.split(",")[0]
    elif q.city:
        mdf = mdf.filter(pl.col("city_canonical") == q.city)
        ddf = ddf.filter(pl.col("city_canonical") == q.city)
        vname = q.city
    else:
        return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent="venue_profile", status="clarify", line="Which venue or city should I look up?")
    pref = _prefix(scope)
    if mdf.is_empty():
        return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent="venue_profile", status="no_data", line=f"{pref}no IPL matches found at {vname}.")

    metric = q.metric or "summary"
    inn = ddf.group_by(["match_id", "date", "innings", "batting_team"]).agg([pl.col("total_runs").sum().alias("total"), pl.col("is_wicket_lost").sum().alias("wkts"), pl.col("is_legal").sum().alias("legal")])
    inn1 = inn.filter(pl.col("innings") == 1)
    inn1_full = inn1.filter((pl.col("legal") >= 120) | (pl.col("wkts") >= 10))
    avg_inn1 = round(float(inn1_full["total"].mean()), 1) if not inn1_full.is_empty() else 0.0

    # Successful 200+ chases
    w_df = mdf.filter(pl.col("winner").is_not_null() & pl.col("method").is_null()).select(["match_id", "winner", "toss_winner"])
    ch200 = inn1_full.filter(pl.col("total") >= 199).select("match_id").join(
        inn.filter(pl.col("innings") == 2).join(w_df, on="match_id").filter(pl.col("batting_team") == pl.col("winner")),
        on="match_id",
    )
    # Bat first vs chase wins
    decided = mdf.filter(pl.col("winner").is_not_null())
    inn1_teams = inn1.select(["match_id", pl.col("batting_team").alias("bat1")])
    bat_first_wins = int(decided.join(inn1_teams, on="match_id").filter(pl.col("winner") == pl.col("bat1")).height)
    chase_wins = int(decided.height) - bat_first_wins
    toss_wins = int(decided.filter(pl.col("winner") == pl.col("toss_winner")).height)

    if metric == "chases_200":
        cnt = int(ch200.height)
        line = f"{pref}teams have successfully chased 200+ at {vname} {cnt} time{'s' if cnt != 1 else ''}."
        src = ch200["match_id"].sort().to_list()
    elif metric == "most_wickets":
        grp = ddf.group_by("bowler").agg(pl.col("is_bowler_wicket").sum().alias("wkts")).sort("wkts", descending=True).head(5)
        b = grp.row(0, named=True)
        line = f"{pref}{display_player_name(str(b['bowler']))} has the most IPL wickets at {vname} with {int(b['wkts'])}."
        src = ddf.filter(pl.col("bowler") == b["bowler"])["match_id"].unique().sort().to_list()
    elif metric == "most_runs":
        grp = ddf.group_by("batter").agg(pl.col("runs_off_bat").sum().alias("runs")).sort("runs", descending=True).head(5)
        b = grp.row(0, named=True)
        line = f"{pref}{display_player_name(str(b['batter']))} has the most IPL runs at {vname} with {int(b['runs'])}."
        src = ddf.filter(pl.col("batter") == b["batter"])["match_id"].unique().sort().to_list()
    elif metric == "average_score":
        if inn1_full.is_empty():
            return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent=q.intent, status="no_data",
                                 line="No completed first innings at this venue yet.")
        line = f"{pref}the average first-innings IPL score at {vname} is {avg_inn1} across {int(inn1_full.height)} completed innings."
        src = inn1_full["match_id"].sort().to_list()
    elif metric == "bat_first":
        tot = max(1, int(decided.height))
        bf_pct = round(bat_first_wins * 100.0 / tot, 1)
        ch_pct = round(chase_wins * 100.0 / tot, 1)
        lead = "batting first" if bat_first_wins > chase_wins else ("chasing" if chase_wins > bat_first_wins else "neither side")
        line = f"{pref}at {vname}, {lead} has the edge: {bat_first_wins} wins batting first ({bf_pct}%) vs {chase_wins} chasing ({ch_pct}%)."
        src = decided["match_id"].sort().to_list()
    else:
        pp = ddf.filter((pl.col("innings") == 1) & (pl.col("over") <= 6)).group_by("match_id").agg(pl.col("total_runs").sum().alias("pp"))
        avg_pp = round(float(pp["pp"].mean()), 1) if not pp.is_empty() else 0.0
        hi_t = inn.sort("total", descending=True).row(0, named=True)
        tot = max(1, int(decided.height))
        toss_pct = round(toss_wins * 100.0 / tot, 1)
        line = (
            f"{pref}{vname} has hosted {int(mdf.height)} IPL matches. "
            f"Avg 1st innings {avg_inn1} (powerplay {avg_pp}), highest {int(hi_t['total'])} by {short_team_name(str(hi_t['batting_team']))}. "
            f"Bat first {bat_first_wins} wins vs chasing {chase_wins} (200+ chases won: {int(ch200.height)}, toss winner wins {toss_pct}%)."
        )
        src = mdf["match_id"].sort().to_list()
    out_intent = "venue" if metric == "average_score" else "venue_profile"
    return StatsResponse(
        turn_id=turn_id,
        snapshot_id=snapshot_id,
        intent=out_intent,
        status="ok",
        line=line,
        source_match_ids=src,
        details={"scope": scope, "venue": vname, "avgFirstInnings": avg_inn1, "batFirstWins": bat_first_wins, "chaseWins": chase_wins, "chases200": int(ch200.height), "understood": f"Venue stats: {vname} ({metric})"},
    )


def _league_points_table(mdf: pl.DataFrame, ddf: pl.DataFrame, playoff_ids: set[int]) -> list[dict[str, Any]]:
    lg = mdf.filter(~pl.col("match_id").is_in(list(playoff_ids))).with_columns([
        pl.col("team1").replace(CANONICAL_TEAM).alias("c1"),
        pl.col("team2").replace(CANONICAL_TEAM).alias("c2"),
        pl.col("winner").replace(CANONICAL_TEAM).alias("cw"),
    ])
    mids = [int(x) for x in lg["match_id"].to_list()]
    inn = (
        ddf.filter(pl.col("match_id").is_in(mids) & (pl.col("innings") <= 2))
        .with_columns([
            pl.col("batting_team").replace(CANONICAL_TEAM).alias("cb"),
            pl.col("bowling_team").replace(CANONICAL_TEAM).alias("cbo"),
        ])
        .group_by(["match_id", "innings", "cb", "cbo"])
        .agg([pl.col("total_runs").sum().alias("runs"), pl.col("is_legal").sum().alias("legal"), pl.col("is_wicket_lost").sum().alias("wkts")])
    )
    table: dict[str, dict[str, Any]] = {}
    def slot(t: str) -> dict[str, Any]:
        return table.setdefault(t, {"team": short_team_name(t), "played": 0, "won": 0, "lost": 0, "ties": 0, "nr": 0, "points": 0, "rf": 0, "bf": 0, "ra": 0, "ba": 0})
    for r in lg.iter_rows(named=True):
        c1, c2, cw, res = str(r["c1"]), str(r["c2"]), r["cw"], str(r["result"] or "")
        s1, s2 = slot(c1), slot(c2)
        s1["played"] += 1; s2["played"] += 1
        if res == "tie":
            s1["ties"] += 1; s2["ties"] += 1; s1["points"] += 1; s2["points"] += 1
        elif res == "no result" or cw is None:
            s1["nr"] += 1; s2["nr"] += 1; s1["points"] += 1; s2["points"] += 1
        elif cw == c1:
            s1["won"] += 1; s1["points"] += 2; s2["lost"] += 1
        else:
            s2["won"] += 1; s2["points"] += 2; s1["lost"] += 1
    for r in inn.iter_rows(named=True):
        cb, cbo = str(r["cb"]), str(r["cbo"])
        balls = 120 if int(r["wkts"]) >= 10 else int(r["legal"])
        sf, sa = slot(cb), slot(cbo)
        sf["rf"] += int(r["runs"]); sf["bf"] += balls
        sa["ra"] += int(r["runs"]); sa["ba"] += balls
    out = []
    for row in table.values():
        nrr = ((row["rf"] / (row["bf"] / 6.0)) if row["bf"] else 0.0) - ((row["ra"] / (row["ba"] / 6.0)) if row["ba"] else 0.0)
        out.append({**{k: row[k] for k in ("team", "played", "won", "lost", "ties", "nr", "points")}, "nrr": round(nrr, 3)})
    out.sort(key=lambda x: (x["points"], x["won"], x["nrr"]), reverse=True)
    return out


def _execute_season_summary(session: ReplaySession, turn_id: str, snapshot_id: str, q, scope: str, cutoff: str) -> StatsResponse:
    yr = q.season
    if yr is None:
        return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent="season_summary", status="clarify", line="Which IPL season year should I summarize?")
    if scope == "replay" and yr > int(cutoff[:4]):
        return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent="season_summary", status="no_data", line=f"Season {yr} is after the replay date ({cutoff}). Switch to Archive mode to query it.")

    mdf = _scope_filter(session.archive.matches, scope, cutoff).filter(pl.col("season_year") == yr)
    ddf = _scope_filter(session.archive.deliveries.filter(pl.col("innings") <= 2), scope, cutoff).filter(pl.col("season_year") == yr)
    if mdf.is_empty():
        return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent="season_summary", status="no_data", line=f"No IPL data found for {yr}.")

    final_ids, playoff_ids, by_season = _season_finals_and_playoffs(session.archive)
    metric = q.metric or "summary"

    orange = ddf.group_by("batter").agg(pl.col("runs_off_bat").sum().alias("runs")).sort("runs", descending=True).row(0, named=True)
    purple = ddf.group_by("bowler").agg(pl.col("is_bowler_wicket").sum().alias("wkts")).sort("wkts", descending=True).row(0, named=True)

    fin_row = None
    if yr in by_season:
        fr = mdf.filter(pl.col("match_id") == by_season[yr])
        if not fr.is_empty():
            fin_row = fr.row(0, named=True)

    if not fin_row:
        return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent=q.intent, status="no_data",
                             line=f"No completed {yr} season is available at this cutoff.")
    sources = mdf["match_id"].unique().sort().to_list()
    if metric == "orange_cap":
        sources = ddf.filter(pl.col("batter") == orange["batter"])["match_id"].unique().sort().to_list()
        line = f"In IPL {yr}, {display_player_name(str(orange['batter']))} led all scorers (Orange Cap leader) with {int(orange['runs'])} runs."
    elif metric == "purple_cap":
        sources = ddf.filter(pl.col("bowler") == purple["bowler"])["match_id"].unique().sort().to_list()
        line = f"In IPL {yr}, {display_player_name(str(purple['bowler']))} led all wicket-takers (Purple Cap leader) with {int(purple['wkts'])} wickets."
    elif metric == "points_table":
        tbl = _league_points_table(mdf, ddf, playoff_ids)
        top = tbl[0]
        extras = []
        if top["ties"]:
            extras.append(f"{top['ties']} tie{'s' if top['ties'] != 1 else ''}")
        if top["nr"]:
            extras.append(f"{top['nr']} NR")
        extra_txt = f", {', '.join(extras)}" if extras else ""
        line = f"In our IPL {yr} reconstruction, {top['team']} topped the league stage with {top['won']} wins{extra_txt} in {top['played']} matches ({top['points']} points, estimated NRR {top['nrr']:+.3f})."
        return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent="season_summary", status="ok", line=line, source_match_ids=sorted(set(sources) - playoff_ids), details={"scope": scope, "season": yr, "pointsTable": tbl, "understood": f"IPL {yr} points table"})
    elif metric == "final_recall" and fin_row is not None:
        return _format_match_recall(session, turn_id, snapshot_id, fin_row, scope)
    else:
        fin_txt = (
            f"Champions: {short_team_name(str(fin_row['winner']))} ({fin_row['result']}). "
            if fin_row and fin_row.get("winner")
            else ""
        )
        line = (
            f"IPL {yr} ({int(mdf.height)} matches): {fin_txt}"
            f"Top scorer {display_player_name(str(orange['batter']))} ({int(orange['runs'])} runs), "
            f"top wicket-taker {display_player_name(str(purple['bowler']))} ({int(purple['wkts'])} wickets)."
        )
    return StatsResponse(
        turn_id=turn_id,
        snapshot_id=snapshot_id,
        intent="season_summary",
        status="ok",
        line=line,
        source_match_ids=sources,
        details={"scope": scope, "season": yr, "orangeLeader": display_player_name(str(orange["batter"])), "orangeRuns": int(orange["runs"]), "purpleLeader": display_player_name(str(purple["bowler"])), "purpleWickets": int(purple["wkts"]), "understood": f"IPL {yr} ({metric})"},
    )


def _format_match_recall(session: ReplaySession, turn_id: str, snapshot_id: str, m_row: dict[str, Any], scope: str) -> StatsResponse:
    mid = int(m_row["match_id"])
    ddf = session.archive.deliveries.filter((pl.col("match_id") == mid) & (pl.col("innings") <= 2))
    inn = ddf.group_by(["innings", "batting_team"]).agg([pl.col("total_runs").sum().alias("runs"), pl.col("is_wicket_lost").sum().alias("wkts"), pl.col("is_legal").sum().alias("legal")]).sort("innings")
    scores = [f"{short_team_name(str(r['batting_team']))} {int(r['runs'])}/{int(r['wkts'])} ({format_overs(int(r['legal']))})" for r in inn.iter_rows(named=True)]
    top_bat = ddf.group_by("batter").agg([pl.col("runs_off_bat").sum().alias("runs"), pl.col("is_batter_ball").sum().alias("balls")]).sort("runs", descending=True).row(0, named=True)
    top_bowl = ddf.group_by("bowler").agg([pl.col("is_bowler_wicket").sum().alias("wkts"), pl.col("bowler_runs").sum().alias("runs")]).sort(["wkts", "runs"], descending=[True, False]).row(0, named=True)
    potm = display_player_name(str(m_row["player_of_match"])) if m_row.get("player_of_match") else "N/A"
    line = (
        f"On {m_row['date']} at {str(m_row['venue_canonical']).split(',')[0]}, "
        f"{' vs '.join(scores)}. "
        f"{short_team_name(str(m_row['winner']))} {m_row['result']}. "
        f"Top scorer: {display_player_name(str(top_bat['batter']))} ({int(top_bat['runs'])} off {int(top_bat['balls'])}); "
        f"best bowling: {display_player_name(str(top_bowl['bowler']))} ({int(top_bowl['wkts'])}/{int(top_bowl['runs'])}); "
        f"Player of the Match: {potm}."
    )
    return StatsResponse(
        turn_id=turn_id,
        snapshot_id=snapshot_id,
        intent="match_recall",
        status="ok",
        line=line,
        source_match_ids=[mid],
        details={"scope": scope, "matchId": mid, "date": str(m_row["date"]), "understood": f"Match recall: #{mid}"},
    )


def _execute_partnership_record(session: ReplaySession, turn_id: str, snapshot_id: str, q, scope: str, cutoff: str) -> StatsResponse:
    if q.metric == "current":
        visible = session.visible_deliveries()
        if not visible or visible[-1].is_wicket or session.state().is_innings_complete:
            return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent=q.intent,
                                 status="no_data", line="There is no active partnership yet.")
        last = visible[-1]
        pair = {last.batter, last.non_striker}
        runs = balls = 0
        for ball in reversed(visible):
            if ball.is_wicket or {ball.batter, ball.non_striker} != pair:
                break
            runs += ball.total_runs
            balls += int(ball.is_legal)
        names = " and ".join(display_player_name(p) for p in sorted(pair))
        return StatsResponse(
            turn_id=turn_id, snapshot_id=snapshot_id, intent=q.intent, status="ok",
            line=f"{names} have added {runs} runs off {balls} legal balls, including extras.",
            source_match_ids=[session.match_id], details={"scope":scope,"runs":runs,"balls":balls},
        )
    pdf = _scope_filter(_partnerships_df(session.archive), scope, cutoff)
    pref = _prefix(scope)
    if q.team and q.opposition:
        ca, cb = canonical_team_name(q.team), canonical_team_name(q.opposition)
        pdf = pdf.filter(((pl.col("bat_team_canon") == ca) & (pl.col("bowl_team_canon") == cb)) | ((pl.col("bat_team_canon") == cb) & (pl.col("bowl_team_canon") == ca)))
    elif q.team:
        pdf = pdf.filter(pl.col("bat_team_canon") == canonical_team_name(q.team))
    if q.season:
        pdf = pdf.filter(pl.col("season_year") == q.season)
    if pdf.is_empty():
        return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent="partnership_record", status="no_data", line=f"{pref}no partnership data found for that filter.")

    if q.aggregation == "most_runs_pair":
        grp = pdf.group_by(["p1", "p2"]).agg([pl.col("runs").sum().alias("runs"), pl.col("balls").sum().alias("balls"), pl.len().alias("stands")]).sort("runs", descending=True).head(5)
        b = grp.row(0, named=True)
        n1, n2 = display_player_name(str(b["p1"])), display_player_name(str(b["p2"]))
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=snapshot_id,
            intent="partnership_record",
            status="ok",
            line=f"{pref}{n1} and {n2} have scored the most IPL runs together: {int(b['runs'])} runs across {int(b['stands'])} partnerships.",
            source_match_ids=pdf.filter((pl.col("p1") == b["p1"]) & (pl.col("p2") == b["p2"]))["match_id"].unique().sort().to_list(),
            details={"scope": scope, "leaders": [{"pair": f"{display_player_name(str(r['p1']))} & {display_player_name(str(r['p2']))}", "runs": int(r["runs"])} for r in grp.iter_rows(named=True)], "understood": "Top IPL partnership pair"},
        )

    wicket_no = q.innings  # Reuse innings slot optionally for wicket number (1..10) when metric == "wicket_stand"
    if q.metric == "wicket_stand" and wicket_no and 1 <= wicket_no <= 10:
        pdf = pdf.filter(pl.col("wicket_no") == wicket_no)
        lbl = "opening" if wicket_no == 1 else f"wicket {wicket_no}"
    else:
        lbl = "IPL"
    if pdf.is_empty():
        return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent=q.intent, status="no_data",
                             line="No stands for that wicket in the selected matches.")
    b = pdf.sort(["runs", "balls"], descending=[True, False]).row(0, named=True)
    n1, n2 = display_player_name(str(b["p1"])), display_player_name(str(b["p2"]))
    star = "" if int(b["ended_in_wicket"]) else "*"
    line = f"{pref}the highest {lbl} partnership is {int(b['runs'])}{star} off {int(b['balls'])} balls by {n1} and {n2} ({short_team_name(str(b['bat_team_canon']))}, {b['date']})."
    return StatsResponse(
        turn_id=turn_id,
        snapshot_id=snapshot_id,
        intent="partnership_record",
        status="ok",
        line=line,
        source_match_ids=[int(b["match_id"])],
        details={"scope": scope, "wicketNo": wicket_no, "runs": int(b["runs"]), "balls": int(b["balls"]), "understood": f"Highest {lbl} partnership"},
    )


def dispatch_extended_intent(session: ReplaySession, turn_id: str, snapshot_id: str, q, cutoff_date: str) -> StatsResponse | None:
    """Handle extended Cricsheet intelligence intents; return None for core engine intents."""
    intent = q.intent
    scope = q.scope
    if intent == "data_gap":
        return StatsResponse(
            turn_id=turn_id,
            snapshot_id=snapshot_id,
            intent="data_gap",
            status="no_data",
            line=q.player or "That field is not available in Cricsheet IPL data.",
            details={"scope": scope, "understood": "Dataset field unavailable in Cricsheet"},
        )
    if intent == "matchup_context":
        return _execute_matchup_context(session, turn_id, snapshot_id, scope)
    if intent == "compare_players":
        return _execute_compare_players(session, turn_id, snapshot_id, q, scope, cutoff_date)
    if intent == "matchup_leader":
        return _execute_matchup_leader(session, turn_id, snapshot_id, q, scope, cutoff_date)
    if intent == "fielding_stats":
        return _execute_fielding_stats(session, turn_id, snapshot_id, q, scope, cutoff_date)
    if intent == "player_profile":
        return _execute_player_profile(session, turn_id, snapshot_id, q, scope, cutoff_date)
    if intent == "pressure_stat":
        return _execute_pressure_stat(session, turn_id, snapshot_id, q, scope, cutoff_date)
    if intent == "ipl_record":
        try:
            return _execute_ipl_record(session, turn_id, snapshot_id, q, scope, cutoff_date)
        except pl.exceptions.OutOfBoundsError:
            # Early replays can have no qualifying innings for a record.
            return StatsResponse(turn_id=turn_id, snapshot_id=snapshot_id, intent=intent,
                                 status="no_data", line="No qualifying record at this cutoff.")
    if intent == "team_record":
        return _execute_team_record(session, turn_id, snapshot_id, q, scope, cutoff_date)
    if intent == "venue_profile":
        return _execute_venue_profile(session, turn_id, snapshot_id, q, scope, cutoff_date)
    if intent == "season_summary":
        return _execute_season_summary(session, turn_id, snapshot_id, q, scope, cutoff_date)
    if intent == "partnership_record":
        return _execute_partnership_record(session, turn_id, snapshot_id, q, scope, cutoff_date)
    return None


def build_match_briefing(session: ReplaySession) -> dict[str, Any]:
    """Pre-match statistical briefing for the active match's Playing XIs and live matchup (strictly < date)."""
    state = session.state()
    cutoff = state.date
    m_row = session.archive.matches.filter(pl.col("match_id") == state.match_id)
    venue = str(m_row.row(0, named=True)["venue_canonical"]) if not m_row.is_empty() else ""
    ddf = session.archive.deliveries.filter((pl.col("innings") <= 2) & (pl.col("date") < cutoff))
    mp = session.archive.match_players.filter(pl.col("match_id") == state.match_id)

    teams_xi: dict[str, list[dict[str, Any]]] = {}
    milestones: list[str] = []
    for team_key, grp in mp.group_by("team", maintain_order=True):
        t_raw = str(team_key[0])
        t_short = short_team_name(t_raw)
        players_out = []
        for p in sorted(grp["player"].drop_nulls().unique().to_list()):
            bat = _compute_batting_extended(ddf, str(p))
            bowl = _compute_bowling_extended(ddf, str(p))
            ms = _match_brief_milestone(str(p), bat, bowl)
            if ms:
                milestones.append(ms)
            players_out.append({
                "name": display_player_name(str(p)),
                "runs": bat["runs"],
                "strikeRate": bat.get("strikeRate", 0.0),
                "hundreds": bat.get("hundreds", 0),
                "fifties": bat.get("fifties", 0),
                "wickets": bowl["wickets"],
                "economy": bowl.get("economy", 0.0),
            })
        teams_xi[t_short] = players_out

    live = _execute_matchup_context(session, "brief", state.snapshot_id, "replay")
    return {
        "matchId": state.match_id,
        "date": cutoff,
        "venue": venue,
        "cutoffStrictBefore": cutoff,
        "activeMatchup": {
            "striker": display_player_name(state.striker) if state.striker else None,
            "bowler": display_player_name(state.bowler) if state.bowler else None,
            "summary": live.line,
            "sourceMatchIds": live.source_match_ids,
        },
        "approachingMilestones": milestones[:8],
        "playingXI": teams_xi,
        "attribution": "Data from cricsheet.org",
    }
