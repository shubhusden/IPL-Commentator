"""Deterministic historical IPL queries adhering to docs/CONTRACT.md and docs/REPLAY.md."""

from __future__ import annotations

from collections import Counter

import polars as pl

from .models import EvidenceMatch, StatsRequest, StatsResponse
from .names import resolve_player, short_team_name, spoken_player_name
from .replay import ReplaySession

NUMBER_WORDS = {
    0: "zero",
    1: "one",
    2: "two",
    3: "three",
    4: "four",
    5: "five",
    6: "six",
    7: "seven",
    8: "eight",
    9: "nine",
    10: "ten",
    11: "eleven",
    12: "twelve",
}

SUPPORTED_INTENTS = frozenset({"chase_history", "chase_winners", "head_to_head", "prior_finish", "closing_line"})


def _num_word(n: int, *, capitalize: bool = False) -> str:
    text = NUMBER_WORDS.get(n, str(n))
    return text.capitalize() if capitalize else text


def _ball_word(row: dict[str, object]) -> str:
    wides = int(row["wides"])
    noballs = int(row["noballs"])
    runs_off_bat = int(row["runs_off_bat"])
    is_wicket_lost = bool(row["is_wicket_lost"])
    if is_wicket_lost:
        return "wicket"
    if wides > 0:
        return "wide"
    if noballs > 0:
        return "no-ball" if runs_off_bat == 0 else f"no-ball plus {_num_word(runs_off_bat)}"
    total = int(row["total_runs"])
    if total == 0:
        return "dot"
    return _num_word(total)


def _historical_players_before(session: ReplaySession, cutoff_date: str) -> list[str]:
    return sorted(
        player
        for player, first_date in session.archive.player_first_date.items()
        if first_date < cutoff_date
    )


def _chase_history(session: ReplaySession, req: StatsRequest) -> StatsResponse:
    state = session.state()
    if state.is_innings_complete or state.runs_needed <= 0 or state.balls_remaining <= 0:
        return StatsResponse(
            turn_id=req.turn_id,
            snapshot_id=state.snapshot_id,
            intent=req.intent,
            status="no_data",
            line="Chase comparison is only available while a chase is still live.",
        )

    runs_req = state.runs_needed
    balls_req = state.balls_remaining
    cutoff = state.date

    matches_df = session.archive.chase_snapshots.filter(
        (pl.col("date") < cutoff)
        & (pl.col("runs_needed") == runs_req)
        & (pl.col("balls_left") == balls_req)
    ).sort(["date", "match_id"])

    sample_size = int(matches_df.height)
    if sample_size == 0:
        return StatsResponse(
            turn_id=req.turn_id,
            snapshot_id=state.snapshot_id,
            intent=req.intent,
            status="no_data",
            line=f"No earlier chases needed exactly {runs_req} off {_num_word(balls_req)}.",
            wins=0,
            sample_size=0,
            ties=0,
            details={"runsNeeded": runs_req, "ballsRemaining": balls_req, "cutoffDate": cutoff},
        )

    source_ids: list[int] = []
    winning_ids: list[int] = []
    ties = 0
    evidence: list[EvidenceMatch] = []

    for rec in matches_df.iter_rows(named=True):
        mid = int(rec["match_id"])
        won = bool(rec["chase_won"])
        is_tie = bool(rec["is_tie"])
        source_ids.append(mid)
        if is_tie:
            ties += 1
        if won:
            winning_ids.append(mid)

        primary_batter: str | None = None
        if won and balls_req <= 6:
            # Credit a player only for a finish faced entirely by that batter.
            tail = (
                session.archive.deliveries.filter(
                    (pl.col("match_id") == mid)
                    & (pl.col("innings") == 2)
                )
                .with_columns(pl.col("is_legal").cast(pl.Int64).cum_sum().alias("n"))
                .filter(pl.col("n") - pl.col("is_legal").cast(pl.Int64) >= 120 - balls_req)
                .group_by("batter")
                .agg(pl.col("runs_off_bat").sum().alias("r"))
                .sort("r", descending=True)
            )
            if tail.height == 1:
                primary_batter = str(tail["batter"][0])

        evidence.append(
            EvidenceMatch(
                match_id=mid,
                date=str(rec["date"]),
                batting_team=str(rec["batting_team"]),
                bowling_team=str(rec["bowling_team"]),
                venue=str(rec["venue"]),
                chase_won=won,
                is_tie=is_tie,
                result=str(rec["result"]),
                year=int(rec["year"]),
                primary_batter=primary_batter,
                details={"cumLegal": int(rec["cum_legal"]), "target": int(rec["target"])},
            )
        )

    wins = len(winning_ids)
    sorted_ids = sorted(source_ids)

    if wins == 0:
        line = (
            f"{_num_word(sample_size, capitalize=True)} previous chase"
            f"{'' if sample_size == 1 else 's'} needed {runs_req} off {_num_word(balls_req)}. "
            "No wins."
        )
        if ties > 0:
            line += f" {_num_word(ties, capitalize=True)} tie{'' if ties == 1 else 's'}."
    elif wins == 1:
        win_ev = next(ev for ev in evidence if ev.match_id == winning_ids[0])
        who = spoken_player_name(win_ev.primary_batter) if win_ev.primary_batter else short_team_name(win_ev.batting_team)
        team_short = short_team_name(win_ev.batting_team)
        finish = f"{who} did it for {team_short}" if win_ev.primary_batter else f"{team_short} did it"
        line = f"Once in {_num_word(sample_size)}. {finish} in {win_ev.year}."
    else:
        line = (
            f"{_num_word(wins, capitalize=True)} wins in {_num_word(sample_size)} earlier chases "
            f"needing {runs_req} off {_num_word(balls_req)}."
        )

    session.record_evidence(
        sorted_ids,
        chase_winning_ids=winning_ids,
        balls_remaining=balls_req,
    )

    return StatsResponse(
        turn_id=req.turn_id,
        snapshot_id=state.snapshot_id,
        intent=req.intent,
        status="ok",
        line=line,
        source_match_ids=sorted_ids,
        wins=wins,
        sample_size=sample_size,
        ties=ties,
        evidence=evidence,
        details={
            "runsNeeded": runs_req,
            "ballsRemaining": balls_req,
            "cutoffDate": cutoff,
            "winningMatchIds": winning_ids,
            "note": "Exact runs needed and legal balls left regardless of wickets; ties separate.",
        },
    )


def _chase_winners(session: ReplaySession, req: StatsRequest) -> StatsResponse:
    """Resolve 'who did it?' only against the comparison served at this ball."""
    winning_ids = session.last_chase_winning_ids
    if not winning_ids:
        return StatsResponse(
            req.turn_id, req.snapshot_id, req.intent, "clarify",
            "I have no winning comparison here. Ask for chase history first.",
        )
    comparison = _chase_history(session, req)
    winners = [m for m in comparison.evidence
               if m.chase_won and not m.is_tie and m.match_id in winning_ids]
    if not winners:
        return StatsResponse(req.turn_id, req.snapshot_id, req.intent, "no_data",
                             "No verified winners for this comparison.")

    counts = Counter(short_team_name(m.batting_team) for m in winners)
    parts = [f"{team} {_num_word(n)} times" if n > 2 else
             f"{team} twice" if n == 2 else team for team, n in counts.most_common()]
    if len(winners) == 1:
        match = winners[0]
        who = f"{spoken_player_name(match.primary_batter)} for " if match.primary_batter else ""
        line = f"{who}{parts[0]} in {match.year}."
    else:
        teams = ", ".join(parts[:-1]) + " and " + parts[-1] if len(parts) > 1 else parts[0]
        line = f"Chase winners were {teams}."
    return StatsResponse(
        req.turn_id, req.snapshot_id, req.intent, "ok", line,
        source_match_ids=sorted(m.match_id for m in winners), wins=len(winners),
        sample_size=comparison.sample_size, evidence=winners,
        details={"note": "Winning chases only, with the same runs needed and legal balls left."},
    )


def _head_to_head(session: ReplaySession, req: StatsRequest) -> StatsResponse:
    state = session.state()
    cutoff = state.date
    roster = session.active_roster()
    historical = _historical_players_before(session, cutoff)

    batter_res = resolve_player(
        req.batter, active_roster=roster, historical_players=historical
    )
    if batter_res.status == "clarify":
        msg = (
            "Which batter did you mean?"
            if not batter_res.candidates
            else f"Multiple batters match: {', '.join(batter_res.candidates)}. Which one?"
        )
        return StatsResponse(
            turn_id=req.turn_id,
            snapshot_id=state.snapshot_id,
            intent=req.intent,
            status="clarify",
            line=msg,
            candidates=batter_res.candidates,
        )
    if batter_res.status == "no_data" or batter_res.player_id is None:
        return StatsResponse(
            turn_id=req.turn_id,
            snapshot_id=state.snapshot_id,
            intent=req.intent,
            status="no_data",
            line="Could not match that batter in the archive before this game.",
        )

    bowler_res = resolve_player(
        req.bowler, active_roster=roster, historical_players=historical
    )
    if bowler_res.status == "clarify":
        msg = (
            "Which bowler did you mean?"
            if not bowler_res.candidates
            else f"Multiple bowlers match: {', '.join(bowler_res.candidates)}. Which one?"
        )
        return StatsResponse(
            turn_id=req.turn_id,
            snapshot_id=state.snapshot_id,
            intent=req.intent,
            status="clarify",
            line=msg,
            candidates=bowler_res.candidates,
        )
    if bowler_res.status == "no_data" or bowler_res.player_id is None:
        return StatsResponse(
            turn_id=req.turn_id,
            snapshot_id=state.snapshot_id,
            intent=req.intent,
            status="no_data",
            line="Could not match that bowler in the archive before this game.",
        )

    batter_id = batter_res.player_id
    bowler_id = bowler_res.player_id

    df = session.archive.deliveries.filter(
        (pl.col("date") < cutoff)
        & (pl.col("innings") <= 2)
        & (pl.col("batter") == batter_id)
        & (pl.col("bowler") == bowler_id)
    ).sort(["date", "match_id", "innings", "over", "ball_in_over"])

    if df.is_empty():
        return StatsResponse(
            turn_id=req.turn_id,
            snapshot_id=state.snapshot_id,
            intent=req.intent,
            status="no_data",
            line=(
                f"No earlier IPL deliveries between {spoken_player_name(batter_id)} "
                f"and {spoken_player_name(bowler_id)}."
            ),
            details={"batter": batter_id, "bowler": bowler_id, "cutoffDate": cutoff},
        )

    runs = int(df["runs_off_bat"].sum())
    balls = int(df["is_batter_ball"].sum())
    dismissals = int(df["is_bowler_wicket"].sum())
    fours = int((df["runs_off_bat"] == 4).sum())
    sixes = int((df["runs_off_bat"] == 6).sum())
    source_ids = sorted(int(mid) for mid in df["match_id"].unique().to_list())
    last_ball = df.row(df.height - 1, named=True)
    dismissed_prev_ball = bool(last_ball["is_bowler_wicket"])

    batter_short = spoken_player_name(batter_id)
    bowler_short = spoken_player_name(bowler_id)
    d_word = "dismissal" if dismissals == 1 else "dismissals"
    line = (
        f"{_num_word(runs, capitalize=True)} {'run' if runs == 1 else 'runs'} "
        f"from {_num_word(balls)} {'ball' if balls == 1 else 'balls'}, "
        f"{_num_word(dismissals)} {d_word}."
    )
    if dismissed_prev_ball:
        line += f" {bowler_short} got him out on their previous delivery."

    evidence: list[EvidenceMatch] = []
    for mid in source_ids:
        mrec = session.archive.get_match_outcome_record(mid)
        if mrec is None:
            continue
        mdf = df.filter(pl.col("match_id") == mid)
        evidence.append(
            EvidenceMatch(
                match_id=mid,
                date=str(mrec["date"]),
                batting_team=str(mdf["batting_team"][0]),
                bowling_team=str(mdf["bowling_team"][0]),
                venue=str(mrec["venue"]),
                chase_won=False,
                is_tie=False,
                result=str(mrec["result"]),
                year=int(str(mrec["date"])[:4]),
                primary_batter=batter_id,
                details={
                    "runs": int(mdf["runs_off_bat"].sum()),
                    "balls": int(mdf["is_batter_ball"].sum()),
                    "dismissals": int(mdf["is_bowler_wicket"].sum()),
                },
            )
        )

    session.record_evidence(source_ids)

    return StatsResponse(
        turn_id=req.turn_id,
        snapshot_id=state.snapshot_id,
        intent=req.intent,
        status="ok",
        line=line,
        source_match_ids=source_ids,
        evidence=evidence,
        details={
            "batter": batter_id,
            "bowler": bowler_id,
            "batterSpoken": batter_short,
            "bowlerSpoken": bowler_short,
            "runs": runs,
            "balls": balls,
            "dismissals": dismissals,
            "fours": fours,
            "sixes": sixes,
            "dismissedOnPreviousDelivery": dismissed_prev_ball,
            "strikeRate": round(runs * 100.0 / balls, 1) if balls > 0 else None,
            "cutoffDate": cutoff,
        },
    )


def _prior_finish(session: ReplaySession, req: StatsRequest) -> StatsResponse:
    state = session.state()
    ref_id = req.reference_match_id
    if ref_id is None:
        if len(session.last_chase_winning_ids) == 1:
            ref_id = session.last_chase_winning_ids[0]
        else:
            return StatsResponse(
                turn_id=req.turn_id,
                snapshot_id=state.snapshot_id,
                intent=req.intent,
                status="clarify",
                line="Which earlier match do you want the finish from?",
            )

    if ref_id not in session.allowed_reference_match_ids:
        return StatsResponse(
            turn_id=req.turn_id,
            snapshot_id=state.snapshot_id,
            intent=req.intent,
            status="error",
            line="That match is not in the current replay evidence.",
        )

    mrec = session.archive.get_match_outcome_record(ref_id)
    if mrec is None or str(mrec["date"]) >= state.date:
        return StatsResponse(
            turn_id=req.turn_id,
            snapshot_id=state.snapshot_id,
            intent=req.intent,
            status="error",
            line="Reference match is unavailable before the active replay date.",
        )

    inn2_df = session.archive.deliveries.filter(
        (pl.col("match_id") == ref_id) & (pl.col("innings") == 2)
    ).sort(["over", "ball_in_over"])
    if inn2_df.is_empty():
        return StatsResponse(
            turn_id=req.turn_id,
            snapshot_id=state.snapshot_id,
            intent=req.intent,
            status="no_data",
            line="No second-innings finish found for that match.",
        )

    balls_remaining = session.get_reference_balls_remaining(ref_id)
    over20_df = inn2_df.filter(pl.col("over") == 20)
    legal_inn2 = inn2_df.with_columns(
        pl.col("is_legal").cast(pl.Int64).cum_sum().alias("cum_legal")
    )
    if balls_remaining is not None and 0 < balls_remaining <= 12:
        start_legal = 120 - balls_remaining
        tail_df = legal_inn2.filter(
            pl.col("cum_legal") - pl.col("is_legal").cast(pl.Int64) >= start_legal
        )
    else:
        tail_df = inn2_df.tail(6)

    if tail_df.is_empty():
        tail_df = over20_df

    sequence = [_ball_word(row) for row in tail_df.iter_rows(named=True)]
    if not sequence:
        return StatsResponse(
            turn_id=req.turn_id,
            snapshot_id=state.snapshot_id,
            intent=req.intent,
            status="no_data",
            line="No finishing deliveries found for that match.",
        )

    opponent_short = short_team_name(str(tail_df["bowling_team"][0]))
    formatted_seq = ", ".join(sequence)
    formatted_seq = formatted_seq[0].upper() + formatted_seq[1:]
    line = f"{formatted_seq} against {opponent_short}."

    ev = EvidenceMatch(
        match_id=ref_id,
        date=str(mrec["date"]),
        batting_team=str(tail_df["batting_team"][0]),
        bowling_team=str(tail_df["bowling_team"][0]),
        venue=str(mrec["venue"]),
        chase_won=str(mrec["winner"]) == str(tail_df["batting_team"][0]),
        is_tie=str(mrec["result"]).lower() == "tie",
        result=str(mrec["result"]),
        year=int(str(mrec["date"])[:4]),
        primary_batter=str(tail_df["batter"][0]) if tail_df["batter"].n_unique() == 1 else None,
        details={
            "sequence": sequence,
            "finalOverRows": int(over20_df.height),
            "finalOverLegalBalls": int(over20_df["is_legal"].sum()),
        },
    )

    return StatsResponse(
        turn_id=req.turn_id,
        snapshot_id=state.snapshot_id,
        intent=req.intent,
        status="ok",
        line=line,
        source_match_ids=[ref_id],
        evidence=[ev],
        details={
            "sequence": sequence,
            "opponent": str(tail_df["bowling_team"][0]),
            "finalOverRows": int(over20_df.height),
            "finalOverLegalBalls": int(over20_df["is_legal"].sum()),
        },
    )


def _closing_line(session: ReplaySession, req: StatsRequest) -> StatsResponse:
    """Strictly gated post-match closing line (refuses while innings is live)."""
    state = session.state()
    if not state.is_innings_complete:
        return StatsResponse(
            turn_id=req.turn_id,
            snapshot_id=state.snapshot_id,
            intent=req.intent,
            status="no_data",
            line="Closing line is only available after the chase ends.",
        )

    visible = session.visible_deliveries()
    final_over_num = visible[-1].over_number
    over_balls = [r for r in visible if r.over_number == final_over_num]
    if not over_balls:
        return StatsResponse(
            turn_id=req.turn_id,
            snapshot_id=state.snapshot_id,
            intent=req.intent,
            status="no_data",
            line="No deliveries available for a closing line.",
        )

    # Pick the dominant batter-bowler pair of the final over.
    pair_counts: dict[tuple[str, str], list] = {}
    for row in over_balls:
        pair_counts.setdefault((row.batter, row.bowler), []).append(row)
    (batter_id, bowler_id), pair_rows = max(pair_counts.items(), key=lambda kv: len(kv[1]))

    prior_df = session.archive.deliveries.filter(
        (pl.col("date") < state.date)
        & (pl.col("innings") <= 2)
        & (pl.col("batter") == batter_id)
        & (pl.col("bowler") == bowler_id)
    ).sort(["date", "match_id", "innings", "over", "ball_in_over"])

    batter_short = spoken_player_name(batter_id)
    bowler_short = spoken_player_name(bowler_id)
    n_balls = len(pair_rows)
    sixes = sum(1 for r in pair_rows if r.runs_off_bat == 6)
    runs_pair = sum(r.runs_off_bat for r in pair_rows)

    source_ids = [state.match_id]
    if not prior_df.is_empty():
        last_prior = prior_df.row(prior_df.height - 1, named=True)
        prior_mid = int(last_prior["match_id"])
        source_ids.append(prior_mid)
        already_met = any(r.batter == batter_id and r.bowler == bowler_id
                          for r in visible if r.over_number != final_over_num)
        if not already_met and bool(last_prior["is_bowler_wicket"]) and sixes == n_balls and n_balls >= 2:
            line = (
                f"{bowler_short} dismissed {batter_short} the last time they met. "
                f"His next {_num_word(n_balls)} balls to {batter_short} all went for six."
            )
        elif sixes == n_balls and n_balls >= 2:
            line = f"{batter_short} hit {bowler_short} for {_num_word(n_balls)} straight sixes to close it out."
        else:
            line = f"{batter_short} took {runs_pair} off {_num_word(n_balls)} balls from {bowler_short} in the final over."
    else:
        line = f"{batter_short} took {runs_pair} off {_num_word(n_balls)} balls from {bowler_short} in the final over."

    sorted_ids = sorted(set(source_ids))
    return StatsResponse(
        turn_id=req.turn_id,
        snapshot_id=state.snapshot_id,
        intent=req.intent,
        status="ok",
        line=line,
        source_match_ids=sorted_ids,
        details={
            "batter": batter_id,
            "bowler": bowler_id,
            "ballsInFinalOver": n_balls,
            "sixes": sixes,
            "runs": runs_pair,
            "outcome": state.outcome,
        },
    )


def execute_query(session: ReplaySession, req: StatsRequest) -> StatsResponse:
    """Execute one contract-compliant stats query against the active ReplaySession."""
    if not session.verify_snapshot(req.snapshot_id):
        return StatsResponse(
            turn_id=req.turn_id,
            snapshot_id=req.snapshot_id,
            intent=req.intent,
            status="stale",
            line="Replay position moved before that answer arrived.",
        )

    if req.intent == "chase_history":
        return _chase_history(session, req)
    if req.intent == "chase_winners":
        return _chase_winners(session, req)
    if req.intent == "head_to_head":
        return _head_to_head(session, req)
    if req.intent == "prior_finish":
        return _prior_finish(session, req)
    if req.intent == "closing_line":
        return _closing_line(session, req)

    return StatsResponse(
        turn_id=req.turn_id,
        snapshot_id=session.snapshot_id,
        intent=req.intent,
        status="error",
        line="Unsupported query intent.",
    )
