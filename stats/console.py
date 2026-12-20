"""Build scorecards and text cues from the visible part of the replay."""

import polars as pl

from .loader import format_overs
from .models import StatsResponse
from .names import CANONICAL_TEAM, PLAYER_DISPLAY_NAMES, display_player_name, resolve_player

TEAM_CODES = {
    "Royal Challengers Bangalore": "RCB", "Royal Challengers Bengaluru": "RCB",
    "Punjab Kings": "PBKS", "Kings XI Punjab": "KXIP", "Deccan Chargers": "DEC",
    "Rising Pune Supergiants": "RPS", "Rising Pune Supergiant": "RPS",
    "Sunrisers Hyderabad": "SRH", "Pune Warriors": "PWI",
}
DISPLAY = PLAYER_DISPLAY_NAMES


def code(team):
    return TEAM_CODES.get(team, "".join(word[0] for word in team.split()))


def match_catalog(archive):
    """Index all eligible chases once without exposing result or final duration."""
    chases = archive.chase_snapshots.filter(
        archive.chase_snapshots["cum_legal"] == 0
    ).to_dicts()
    meta = {row["match_id"]: row for row in archive.matches.to_dicts()}
    result = {}
    for row in sorted(chases, key=lambda item: (item["date"], item["match_id"]), reverse=True):
        mid = row["match_id"]
        m = meta[mid]
        result[mid] = dict(matchId=mid, season=m["season"], date=m["date"],
                           matchNumber=m["match_number"], venue=m["venue"], city=m["city"],
                           team1=m["team1"], team2=m["team2"], battingTeam=row["batting_team"],
                           bowlingTeam=row["bowling_team"], bat=code(row["batting_team"]),
                           bowl=code(row["bowling_team"]), target=row["target"],
                           firstInningsTotal=row["target"] - 1, isReplay=True)
    return result


def _build_innings_card(deliveries, *, innings: int):
    batters, bowlers, log = {}, {}, []
    score = wickets = legal = 0
    for b in deliveries:
        for player in (b.batter, b.non_striker):
            batters.setdefault(
                player,
                dict(
                    id=player,
                    name=display_player_name(player),
                    innings=innings,
                    runs=0,
                    balls=0,
                    fours=0,
                    sixes=0,
                    dots=0,
                    strikeRate=None,
                    dismissal="",
                ),
            )
        bat = batters[b.batter]
        bat["runs"] += b.runs_off_bat
        bat["balls"] += int(not b.wides)
        bat["fours"] += int(b.runs_off_bat == 4)
        bat["sixes"] += int(b.runs_off_bat == 6)
        bat["dots"] += int(b.is_legal and b.total_runs == 0)
        if b.player_dismissed in batters and b.is_wicket_lost:
            batters[b.player_dismissed]["dismissal"] = b.wicket_type or "out"
        spell = bowlers.setdefault(
            b.bowler,
            dict(
                id=b.bowler,
                name=display_player_name(b.bowler),
                innings=innings,
                runs=0,
                balls=0,
                wickets=0,
                dots=0,
                fours=0,
                sixes=0,
                wides=0,
                noballs=0,
                economy=None,
                overs="0.0",
            ),
        )
        spell["balls"] += int(b.is_legal)
        spell["runs"] += b.runs_off_bat + b.wides + b.noballs
        spell["wickets"] += int(b.is_bowler_wicket)
        spell["dots"] += int(b.is_legal and b.total_runs == 0)
        spell["fours"] += int(b.runs_off_bat == 4)
        spell["sixes"] += int(b.runs_off_bat == 6)
        spell["wides"] += int(b.wides > 0)
        spell["noballs"] += int(b.noballs > 0)
        spell["overs"] = format_overs(spell["balls"])
        legal += int(b.is_legal)
        score += b.total_runs
        wickets += int(b.is_wicket_lost)
        log.append(dict(over=b.over_number, stamp=b.overs_notation, mark=b.label,
                        legal=b.is_legal, runs=b.total_runs, wicket=b.is_wicket_lost,
                        kind=b.wicket_type, batter=bat["name"], bowler=spell["name"],
                        score=score, wickets=wickets))
    for bat in batters.values():
        bat["strikeRate"] = round(bat["runs"] * 100.0 / bat["balls"], 1) if bat["balls"] > 0 else None
    for spell in bowlers.values():
        spell["economy"] = round(spell["runs"] * 6.0 / spell["balls"], 2) if spell["balls"] > 0 else None
    return dict(
        runs=score,
        wickets=wickets,
        overs=format_overs(legal),
        batters=list(batters.values()),
        bowlers=list(bowlers.values()),
        play=log,
    )


def scorecard(session):
    """Build visible-only chase scorecard plus completed first-innings figures."""
    state = session.state()
    inn2 = _build_innings_card(session.visible_deliveries(), innings=2)
    inn1 = _build_innings_card(session.first_innings_deliveries(), innings=1)
    return dict(
        batters=inn2["batters"],
        bowlers=inn2["bowlers"],
        play=inn2["play"],
        firstInnings=dict(
            team=state.bowling_team,
            code=code(state.bowling_team),
            runs=inn1["runs"],
            wickets=inn1["wickets"],
            overs=inn1["overs"],
            batters=inn1["batters"],
            bowlers=inn1["bowlers"],
        ),
    )


def _earlier_player_figures(session, response, player, role):
    """Use regular innings strictly before the replay, with a row for each source."""
    cutoff = session.state().date
    batting = role == "batter"
    measure = "runs_off_bat" if batting else "is_bowler_wicket"
    unit = "runs" if batting else "wickets"
    prior = session.archive.deliveries.filter(
        (pl.col("date") < cutoff) & (pl.col("innings") <= 2) & (pl.col(role) == player)
    )
    name = DISPLAY.get(player, player)
    if prior.is_empty():
        return StatsResponse(**response, status="no_data", line=f"No earlier {role} figures for {name}.")
    by_match = (
        prior.group_by("match_id", "date", "batting_team", "bowling_team")
        .agg(pl.col(measure).sum().alias("total"))
        .sort(["date", "match_id"], descending=True)
    )
    total = by_match["total"].sum()
    rows = by_match.to_dicts()
    for row in rows:
        row["summary"] = f"{name} · {row['total']} {unit}"
    return StatsResponse(
        **response, status="ok", line=f"{name} had {total:,} IPL {unit} before this match.",
        source_match_ids=sorted(by_match["match_id"].to_list()),
        details={"player": player, unit: total, "rows": rows, "cutoffDate": cutoff,
                 "note": f"{name} · earlier IPL matches in the archive. Super overs excluded."},
    )


def extra_query(session, request, catalog):
    """Quick stats beyond the three historical tools. Every claim carries its source."""
    state = session.state()
    intent = request.intent
    game = catalog[state.match_id]
    response = dict(turn_id=request.turn_id, snapshot_id=state.snapshot_id, intent=intent)
    card = scorecard(session)
    source = dict(match_id=state.match_id, date=state.date, batting_team=state.batting_team,
                  bowling_team=state.bowling_team, venue=state.venue)
    proof = f"{state.runs}/{state.wickets} at {state.overs_notation} overs · target {state.target}"
    player = state.striker if intent == "batter" else state.bowler
    if intent in {"batter", "bowler"} and (request.batter or request.bowler):
        asked = request.batter if intent == "batter" else request.bowler
        if not asked or (request.batter and request.bowler):
            return StatsResponse(**response, status="clarify", line="Which player and role do you mean?")
        historical = [p for p, first in session.archive.player_first_date.items() if first < state.date]
        resolved = resolve_player(asked, active_roster=session.active_roster(), historical_players=historical)
        if resolved.status != "ok":
            return StatsResponse(**response, status=resolved.status, candidates=resolved.candidates,
                                 line="Which player? Please give the full name." if resolved.candidates
                                 else "I couldn't match that name before this replay. Try the full name.")
        player = resolved.player_id
        if not any(row["id"] == player for row in card[intent + "s"]):
            if player in session.active_roster():
                name = DISPLAY.get(player, player)
                return StatsResponse(**response, status="no_data",
                                     line=f"No {intent} figures for {name} in this chase yet.")
            return _earlier_player_figures(session, response, player, intent)
    if intent == "venue":
        prior = [m for m in catalog.values() if m["venue"] == game["venue"] and m["date"] < game["date"]]
        if not prior:
            return StatsResponse(**response, status="no_data", line="No earlier standard chases at this ground.")
        results = session.archive.chase_snapshots
        results = results.filter((results["cum_legal"] == 0) & results["match_id"].is_in([m["matchId"] for m in prior]))
        evidence = results.sort("date", descending=True).to_dicts()
        wins = sum(r["chase_won"] for r in evidence)
        return StatsResponse(**response, status="ok", line=f"Chasing sides won {wins} of {len(prior)} here.",
                             source_match_ids=[r["match_id"] for r in evidence],
                             wins=wins, sample_size=len(prior),
                             details=dict(rows=evidence, note=f"{game['venue']} · earlier standard chases."))
    if intent == "situation":
        if state.outcome:
            line = f"{game['bat']} {state.outcome}."
        else:
            line = f"{game['bat']} need {state.runs_needed} off {state.balls_remaining} with {10 - state.wickets} wickets left."
    elif intent == "recent":
        balls = []
        legal = 0
        for ball in reversed(card["play"]):
            balls.append(ball)
            legal += int(ball["legal"])
            if legal == 6:
                break
        if not balls:
            return StatsResponse(**response, status="no_data", line="No deliveries yet. Step forward to start.")
        runs = sum(b["runs"] for b in balls)
        wickets = sum(b["wicket"] for b in balls)
        line = f"{runs} runs, {wickets} wicket{'s' if wickets != 1 else ''} from the last {len(balls)} deliveries."
        proof = " · ".join(b["mark"] for b in reversed(balls))
    elif intent == "batter":
        bat = next((p for p in card["batters"] if p["id"] == player), None)
        if not bat:
            return StatsResponse(**response, status="no_data", line="Waiting for the next batter.")
        fours = "four" if bat["fours"] == 1 else "fours"
        sixes = "six" if bat["sixes"] == 1 else "sixes"
        line = (f"{bat['name']} has {bat['runs']} off {bat['balls']}, "
                f"including {bat['fours']} {fours} and {bat['sixes']} {sixes}.")
        proof = line
    else:
        bowler = next((p for p in card["bowlers"] if p["id"] == player), None)
        if not bowler:
            return StatsResponse(**response, status="no_data", line="No balls bowled yet.")
        line = f"{bowler['name']} has {bowler['wickets']} for {bowler['runs']} in {bowler['overs']} overs."
        proof = line
    return StatsResponse(**response, status="ok", line=line, source_match_ids=[state.match_id],
                         details=dict(rows=[dict(**source, summary=proof)], note="Current chase · played balls only."))


def _clean_result(text: str | None) -> str:
    raw = str(text or "").strip()
    if raw == "won by 1 wickets":
        return "won by 1 wicket"
    if raw == "won by 1 runs":
        return "won by 1 run"
    return raw


def team_head_to_head(archive, match_id: int, limit: int = 25) -> dict | None:
    """Return prior meetings between the two franchises strictly before match_id's date.

    Combines confirmed IPL franchise renames (RCB, DC, PBKS, RPS) while keeping
    distinct franchises (e.g., Deccan Chargers vs Sunrisers Hyderabad) separate.
    Never includes the active match, same-day games, or future dates.
    """
    target_df = archive.matches.filter(pl.col("match_id") == match_id)
    if target_df.is_empty():
        return None
    target = target_df.row(0, named=True)
    cutoff = str(target["date"])
    t1_raw, t2_raw = str(target["team1"]), str(target["team2"])
    t1_canon = CANONICAL_TEAM.get(t1_raw, t1_raw)
    t2_canon = CANONICAL_TEAM.get(t2_raw, t2_raw)
    pair = [t1_canon, t2_canon]

    prior_df = (
        archive.matches.with_columns(
            [
                pl.col("team1").replace(CANONICAL_TEAM).alias("_c1"),
                pl.col("team2").replace(CANONICAL_TEAM).alias("_c2"),
                pl.col("winner").replace(CANONICAL_TEAM).alias("_cw"),
            ]
        )
        .filter(
            (pl.col("date") < cutoff)
            & (pl.col("match_id") != match_id)
            & pl.col("_c1").is_in(pair)
            & pl.col("_c2").is_in(pair)
            & (pl.col("_c1") != pl.col("_c2"))
        )
        .sort(["date", "match_id"], descending=[True, True])
    )

    wins1 = wins2 = ties = no_results = 0
    seen_aliases: set[str] = set()
    meetings: list[dict] = []

    for row in prior_df.iter_rows(named=True):
        res_raw = str(row["result"] or "")
        res_low = res_raw.lower()
        is_tie = res_low == "tie"
        is_nr = res_low == "no result"
        w_canon = str(row["_cw"]) if row["_cw"] is not None else None
        if is_tie:
            ties += 1
        elif is_nr:
            no_results += 1
        elif w_canon == t1_canon:
            wins1 += 1
        elif w_canon == t2_canon:
            wins2 += 1

        for raw_name in (str(row["team1"]), str(row["team2"])):
            if raw_name not in (t1_raw, t2_raw):
                seen_aliases.add(raw_name)

        if len(meetings) < limit:
            w_raw = str(row["winner"]) if row["winner"] is not None else None
            meetings.append(
                {
                    "matchId": int(row["match_id"]),
                    "date": str(row["date"]),
                    "season": str(row["season"]),
                    "venue": str(row["venue"]),
                    "city": str(row["city"]) if row["city"] is not None else None,
                    "team1": str(row["team1"]),
                    "team2": str(row["team2"]),
                    "t1Code": code(str(row["team1"])),
                    "t2Code": code(str(row["team2"])),
                    "winner": w_raw,
                    "winnerCode": code(w_raw) if w_raw else None,
                    "result": _clean_result(res_raw),
                    "isTie": is_tie,
                    "isNoResult": is_nr,
                }
            )

    return {
        "matchId": int(match_id),
        "cutoffDate": cutoff,
        "team1": {"name": t1_raw, "canonical": t1_canon, "code": code(t1_raw), "wins": wins1},
        "team2": {"name": t2_raw, "canonical": t2_canon, "code": code(t2_raw), "wins": wins2},
        "played": int(prior_df.height),
        "ties": ties,
        "noResults": no_results,
        "includesRenamed": sorted(seen_aliases),
        "meetings": meetings,
        "attribution": "Data from cricsheet.org",
    }
