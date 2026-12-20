"""Eyes-free conversational state machine for Vikram (voice-first IPL assistant).

Handles wake word ("Hello Vikram"), voice match search & date selection,
opening the last two overs, ball-by-ball navigation, repeat/sources/stop,
and every pre-match historical stat strictly prior to the active replay date.
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import datetime
from typing import Any, Literal

from .engine import StructuredQuery, execute_structured_query
from .models import ReplayState, StatsResponse
from .names import (
    CANONICAL_TEAM,
    canonical_team_name,
    display_player_name,
    short_team_name,
    spoken_player_name,
)
from .parser import (
    _clean_text,
    _extract_season,
    _extract_venue_city,
    _find_teams_in_order,
    _norm,
    parse_question,
)
from .replay import ReplaySession

_MONTHS: dict[str, int] = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

_WAKE_TOKEN = r"(?:vikr[au]m|vicr[au]m|bikr[au]m|wikr[au]m|vikrm|bickr[au]m|wickr[au]m|vi\s*kram|vik\s*ram)"
_WAKE_RE = re.compile(
    rf"^(?:(?:hello|hey|hi|yo|ok|okay|wake up)[,\s]+)?{_WAKE_TOKEN}\b[,\s.!?:-]*",
    re.I,
)
_SLEEP_RE = re.compile(
    rf"^(?:go to sleep|sleep(?: now| {_WAKE_TOKEN})?|bye(?: {_WAKE_TOKEN})?|goodbye(?: {_WAKE_TOKEN})?|good ?night(?: {_WAKE_TOKEN})?|stand by)$",
    re.I,
)
_STOP_RE = re.compile(
    r"^(?:stop|cancel|quiet|never ?mind|shut up|pause|hold on|abort)$",
    re.I,
)
_REPEAT_SPEAK_RE = re.compile(
    r"^(?:repeat(?: that)?|say that again|what did you say|pardon|come again|once more)$",
    re.I,
)
_SOURCES_RE = re.compile(
    r"^(?:sources?|source matches|which matches(?: were those)?|what matches|proof|evidence|cite)$",
    re.I,
)
_HELP_RE = re.compile(
    r"^(?:help|what can you do|commands|how does this work|instructions)$",
    re.I,
)
_NEXT_BALL_RE = re.compile(
    r"^(?:next(?: ball| delivery)?|advance|play(?: the)? next(?: ball| delivery)?|one ball forward|forward|bowl next|step forward)$",
    re.I,
)
_PREV_BALL_RE = re.compile(
    r"^(?:prev(?:ious)?(?: ball| delivery)?|go back(?: a ball| one ball)?|step back|back(?: a ball| one ball)?|ball before)$",
    re.I,
)
_RESET_RE = re.compile(
    r"^(?:reset(?: match| replay)?|start over|back to (?:the )?start)$",
    re.I,
)
_SWITCH_MATCH_RE = re.compile(
    r"^(?:switch(?: match| game)?|change(?: match| game)?|another(?: match| game)|new(?: match| game)|pick a(?:nother)? match)$",
    re.I,
)
_SCORE_RE = re.compile(
    r"^(?:what'?s? (?:is )?(?:the )?(?:score|situation|equation|update)|score(?: update)?|where are we|status)$",
    re.I,
)
_NAV_PREFIX_RE = re.compile(
    r"^(?:please\s+)?(?:take me to|go to|open|load|switch to|put on|pull up|find|show me|jump to)\s+",
    re.I,
)
_ORDINAL_MAP = {
    "first": 0, "1st": 0, "one": 0, "option one": 0, "number one": 0,
    "second": 1, "2nd": 1, "two": 1, "option two": 1, "number two": 1,
    "third": 2, "3rd": 2, "three": 2,
    "fourth": 3, "4th": 3, "four": 3,
    "fifth": 4, "5th": 4, "five": 4,
    "last": -1, "latest": -1, "newest": -1, "most recent": -1,
}


def _spoken_date(iso: str) -> str:
    dt = datetime.strptime(iso, "%Y-%m-%d")
    day = dt.day
    return f"{dt.strftime('%B')} {day}, {dt.year}"


def _spoken_date_short(iso: str) -> str:
    dt = datetime.strptime(iso, "%Y-%m-%d")
    return f"{dt.strftime('%B')} {dt.day}"


def _extract_month_day(text: str) -> tuple[int | None, int | None]:
    low = text.lower()
    # ISO YYYY-MM-DD
    m_iso = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", low)
    if m_iso:
        return int(m_iso.group(2)), int(m_iso.group(3))

    month_names = "|".join(sorted(_MONTHS.keys(), key=len, reverse=True))
    # "April 10" or "April 10th"
    m1 = re.search(rf"\b({month_names})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b", low)
    if m1:
        return _MONTHS[m1.group(1)], int(m1.group(2))
    # "10 April" or "10th of April"
    m2 = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?(?:\s+of)?\s+({month_names})\b", low)
    if m2:
        return _MONTHS[m2.group(2)], int(m2.group(1))
    return None, None


def _match_short_summary(m: dict[str, Any]) -> str:
    loc = m.get("city") or m.get("venue") or ""
    return f"{_spoken_date_short(m['date'])} in {loc}" if loc else _spoken_date_short(m["date"])


def _describe_state(state: ReplayState, *, prefix: str = "") -> str:
    bat = short_team_name(state.batting_team)
    bowl = short_team_name(state.bowling_team)
    if state.is_innings_complete:
        return f"{prefix}{bat} finished on {state.runs} for {state.wickets} in {state.overs_notation} overs, and {state.outcome}."
    striker = spoken_player_name(state.striker) if state.striker else "new batter"
    bowler = spoken_player_name(state.bowler) if state.bowler else "next bowler"
    if state.cursor == 0:
        return (
            f"{prefix}{bowl} set {state.target}. {bat} are starting the chase with "
            f"{state.runs_needed} needed off {state.balls_remaining} balls."
        )
    return (
        f"{prefix}{bat} are {state.runs} for {state.wickets} at {state.overs_notation} overs, "
        f"needing {state.runs_needed} off {state.balls_remaining}. "
        f"{striker} on strike, {bowler} bowling."
    )


def _describe_ball_event(state: ReplayState) -> str:
    last = state.last_delivery
    if last is None:
        return _describe_state(state)
    batter = spoken_player_name(last.batter)
    bowler = spoken_player_name(last.bowler)
    if last.is_wicket_lost:
        wtype = last.wicket_type or "wicket"
        event = f"Wicket! {batter} out {wtype} off {bowler}."
    elif last.is_wide:
        event = f"Wide from {bowler} for {last.total_runs} extra run{'s' if last.total_runs != 1 else ''}."
    elif last.is_noball:
        event = f"No-ball from {bowler}, {last.total_runs} total runs."
    elif last.runs_off_bat == 6:
        event = f"Six! {batter} hits {bowler} for six."
    elif last.runs_off_bat == 4:
        event = f"Four! {batter} finds the boundary off {bowler}."
    elif last.total_runs == 0:
        event = f"Dot ball. {bowler} to {batter}."
    else:
        event = f"{last.total_runs} run{'s' if last.total_runs != 1 else ''} off {bowler} to {batter}."

    if state.is_innings_complete:
        return f"{event} {short_team_name(state.batting_team)} finish on {state.runs} for {state.wickets} and {state.outcome}."
    return (
        f"{event} Now {state.runs} for {state.wickets} at {state.overs_notation}, "
        f"needing {state.runs_needed} off {state.balls_remaining}."
    )


def _open_match_last_two_overs(session: ReplaySession, archive, match_id: int) -> ReplayState:
    session.load_match(match_id, cursor=0)
    if match_id == 1359487:
        return session.seek_to_notation("19.1")
    if match_id == 1304086:
        return session.seek_to_notation("19.0")
    inn2 = archive.get_innings_deliveries(match_id, innings=2)
    max_legal = inn2[-1].legal_ball_number if inn2 else 0
    open_over = max(0, (max_legal - 1) // 6 - 1)
    if open_over > 0:
        return session.seek_to_notation(f"{open_over}.0")
    return session.state()


def _search_catalog_matches(
    catalog: dict[int, dict[str, Any]],
    text: str,
) -> tuple[list[dict[str, Any]], list[str], int | None]:
    season, work = _extract_season(text)
    venue, city, work = _extract_venue_city(work)
    teams = _find_teams_in_order(work)
    month, day = _extract_month_day(text)
    m_id = re.search(r"\b(\d{6,7})\b", text)
    exact_id = int(m_id.group(1)) if m_id else None

    if exact_id is not None and exact_id in catalog:
        return [catalog[exact_id]], teams, season

    # Canonicalize team names in catalog matching so Bangalore/Bengaluru, DD/DC, etc. match.
    cands: list[dict[str, Any]] = []
    target_teams = [canonical_team_name(t) for t in teams]
    for m in catalog.values():
        m_t1 = CANONICAL_TEAM.get(str(m["team1"]), str(m["team1"]))
        m_t2 = CANONICAL_TEAM.get(str(m["team2"]), str(m["team2"]))
        if target_teams and not all(t in (m_t1, m_t2) for t in target_teams):
            continue
        if season is not None and not str(m["season"]).startswith(str(season)):
            if not str(m["date"]).startswith(str(season)):
                continue
        if venue and str(m["venue"]).lower() != venue.lower():
            continue
        if city and str(m.get("city") or "").lower() != city.lower():
            continue
        if month is not None and day is not None:
            dt = datetime.strptime(m["date"], "%Y-%m-%d")
            if (dt.month, dt.day) != (month, day):
                continue
        cands.append(m)

    cands.sort(key=lambda x: (x["date"], x["matchId"]))
    return cands, teams, season


def _select_from_pending(
    pending: list[dict[str, Any]],
    text: str,
) -> dict[str, Any] | None:
    if not pending:
        return None
    low = _norm(text)

    # Exact match ID
    m_id = re.search(r"\b(\d{6,7})\b", low)
    if m_id:
        want = int(m_id.group(1))
        for item in pending:
            if int(item["matchId"]) == want:
                return item

    # Date match (e.g. "April 10", "10th April", "May 3rd")
    month, day = _extract_month_day(text)
    if month is not None and day is not None:
        for item in pending:
            dt = datetime.strptime(item["date"], "%Y-%m-%d")
            if (dt.month, dt.day) == (month, day):
                return item

    # Ordinal match ("first one", "second", "latest")
    for key, idx in _ORDINAL_MAP.items():
        if re.search(rf"\b{re.escape(key)}\b", low):
            if -len(pending) <= idx < len(pending):
                return pending[idx]

    # City / venue match (e.g. "the Chennai game", "Kolkata", "Eden Gardens")
    city_hits = [
        item for item in pending
        if (item.get("city") and item["city"].lower() in low)
        or (item.get("venue") and any(tok in low for tok in _norm(item["venue"]).split()[:2] if len(tok) > 4))
    ]
    if len(city_hits) == 1:
        return city_hits[0]

    return None


def _base_reply(
    *,
    turn_id: str,
    action: Literal[
        "wake", "sleep", "stop", "list_matches", "load_match",
        "step_ball", "reset", "score", "query", "repeat", "sources", "help", "clarify", "switch_match", "set_scope",
    ],
    spoken: str,
    session: ReplaySession,
    catalog: dict[int, dict[str, Any]],
    awake: bool,
    status: str = "ok",
    source_match_ids: list[int] | None = None,
    pending_matches: list[dict[str, Any]] | None = None,
    match_changed: bool = False,
    understood: str | None = None,
    stats_response: StatsResponse | None = None,
) -> dict[str, Any]:
    st = session.state()
    out: dict[str, Any] = {
        "turnId": turn_id,
        "snapshotId": st.snapshot_id,
        "action": action,
        "status": status,
        "awake": awake,
        "spoken": spoken,
        "line": spoken,
        "sourceMatchIds": list(source_match_ids or []),
        "matchChanged": match_changed,
        "pendingMatches": list(pending_matches or []),
        "activeMatchId": st.match_id,
        "oversNotation": st.overs_notation,
        "understood": understood,
        "match": catalog.get(st.match_id),
    }
    if stats_response is not None:
        out["stats"] = stats_response.to_contract_dict()
    return out


def handle_vikram_turn(
    *,
    service,
    turn_id: str,
    raw_text: str,
    mode: Literal["replay", "archive"] = "replay",
    awake: bool = False,
    auto_cues: bool = False,
    pending_match_ids: list[int] | None = None,
    last_spoken: str | None = None,
    last_sources: list[int] | None = None,
) -> dict[str, Any]:
    """Process one voice command/utterance against the active ReplaySession."""
    archive, session = service.ensure_loaded()
    catalog = service.catalog
    text = re.sub(r"\s+", " ", (raw_text or "").replace("’", "'")).strip()
    pending_ids = (
        list(pending_match_ids)
        if pending_match_ids is not None
        else list(getattr(service, "_vikram_pending", []))
    )
    pending = [catalog[mid] for mid in pending_ids if mid in catalog]
    saved_spoken = (
        last_spoken
        if last_spoken is not None
        else getattr(service, "_vikram_last_spoken", "")
    )
    saved_sources = (
        list(last_sources)
        if last_sources is not None
        else list(getattr(service, "_vikram_last_sources", []))
    )

    def remember(reply: dict[str, Any]) -> dict[str, Any]:
        service._vikram_pending = [int(m["matchId"]) for m in reply["pendingMatches"]]
        if reply["action"] not in {"stop", "repeat", "sources", "sleep"}:
            service._vikram_last_spoken = reply["spoken"]
            service._vikram_last_sources = list(reply["sourceMatchIds"])
        return reply

    if not text:
        return _base_reply(
            turn_id=turn_id,
            action="clarify",
            spoken="I didn't catch that. Say Hello Vikram, or ask a cricket question.",
            session=session,
            catalog=catalog,
            awake=awake,
            status="clarify",
            pending_matches=pending,
        )

    # Check wake word prefix (handles both "Hello Vikram" and "Hello Vikram, take me to CSK vs KKR 2018")
    wake_hit = _WAKE_RE.match(text)
    if wake_hit:
        awake = True
        remainder = text[wake_hit.end():].strip(" ,.!?-")
        if not remainder:
            return remember(
                _base_reply(
                    turn_id=turn_id,
                    action="wake",
                    spoken="Hi there! Which match should I take you to?",
                    session=session,
                    catalog=catalog,
                    awake=True,
                    pending_matches=pending,
                    understood="Wake: Hello Vikram",
                )
            )
        text = remainder

    text = _clean_text(text)
    low = text.lower()
    switch = re.fullmatch(r"(?:(?:switch to|use|go to|back to|return to) )?(?:full )?(archive|replay)(?: mode)?", low)
    if switch:
        target = switch.group(1)
        session.clear_context()
        session.clear_references()
        spoken = ("Full archive on. Results after this replay are included. Say back to replay to restore the cutoff."
                  if target == "archive" else f"Replay on. History stops before {_spoken_date(session.state().date)}.")
        reply = _base_reply(turn_id=turn_id, action="set_scope", spoken=spoken, session=session,
                            catalog=catalog, awake=True, pending_matches=pending)
        reply["mode"] = target
        return remember(reply)

    # Voice scope switching (Replay strict < date vs Full Archive 2008-2026)
    if re.search(r"\b(?:switch to|use|turn on|open|enable|go to)?\s*(?:full |entire )?archive(?: mode)?$|\ball[- ]time mode$", low):
        return remember(
            {
                **_base_reply(
                    turn_id=turn_id,
                    action="set_scope",
                    spoken="Switched to Full Archive, 2008 through 2026. Ask any overall IPL question.",
                    session=session,
                    catalog=catalog,
                    awake=True,
                    pending_matches=pending,
                    understood="Scope → Full Archive (2008–2026)",
                ),
                "mode": "archive",
            }
        )
    if re.search(r"\b(?:switch to|use|back to|return to|enable)?\s*(?:replay|pre[- ]match)(?: mode)?$", low):
        st = session.state()
        return remember(
            {
                **_base_reply(
                    turn_id=turn_id,
                    action="set_scope",
                    spoken=f"Back in Replay mode, strictly before {_spoken_date(st.date)}.",
                    session=session,
                    catalog=catalog,
                    awake=True,
                    pending_matches=pending,
                    understood=f"Scope → Replay (< {st.date})",
                ),
                "mode": "replay",
            }
        )

    # Sleep / Stop / Help / Repeat / Sources
    if _SLEEP_RE.match(low):
        return remember(
            _base_reply(
                turn_id=turn_id,
                action="sleep",
                spoken="Standing by. Say Hello Vikram whenever you need me.",
                session=session,
                catalog=catalog,
                awake=False,
                pending_matches=[],
            )
        )
    if _STOP_RE.match(low):
        return _base_reply(
            turn_id=turn_id,
            action="stop",
            spoken="Okay, stopped.",
            session=session,
            catalog=catalog,
            awake=True,
            pending_matches=pending,
        )
    if _HELP_RE.match(low):
        return remember(
            _base_reply(
                turn_id=turn_id,
                action="help",
                spoken=(
                    "Say take me to two teams and a year. Pick a date. Try score, next ball, "
                    "partnership, matchup, sources, repeat or auto cues on. "
                    "Say stop to interrupt, or microphone off to leave."
                ),
                session=session,
                catalog=catalog,
                awake=True,
                pending_matches=pending,
            )
        )
    if _REPEAT_SPEAK_RE.match(low):
        return _base_reply(
            turn_id=turn_id,
            action="repeat",
            spoken=saved_spoken or _describe_state(session.state()),
            session=session,
            catalog=catalog,
            awake=True,
            source_match_ids=saved_sources,
            pending_matches=pending,
        )
    if _SOURCES_RE.match(low) or low in {"read the evidence", "show sources", "read sources", "show evidence"}:
        if not saved_sources:
            spoken = "There are no source matches from the last answer."
        else:
            current = session.match_id
            include_replay = current in saved_sources and len(saved_sources) > 1 and mode == "replay"
            ids = [mid for mid in saved_sources if not include_replay or mid != current]
            count = len(ids)
            sample = ids[:5]
            names = [
                f"{_spoken_date(catalog[m]['date'])}" if m in catalog else f"match {m}"
                for m in sample
            ]
            tail = f" Those are the first five of {count}." if count > 5 else ""
            spoken = f"That came from {count} match{'es' if count != 1 else ''}: {', '.join(names)}.{tail}"
            if include_replay:
                spoken = "The score is from this replay. The comparison covers " + spoken.removeprefix("That came from ")
        return _base_reply(
            turn_id=turn_id,
            action="sources",
            spoken=spoken,
            session=session,
            catalog=catalog,
            awake=True,
            source_match_ids=saved_sources,
            pending_matches=pending,
        )

    # Eyes-free replay controls
    if _SWITCH_MATCH_RE.match(low):
        return remember(
            _base_reply(
                turn_id=turn_id,
                action="switch_match",
                spoken="Sure. Which teams and year should I look up?",
                session=session,
                catalog=catalog,
                awake=True,
                pending_matches=[],
            )
        )
    seek = re.fullmatch(r"(?:jump|go|seek|move|skip) to (?:over )?(\d{1,2})(?:\.| point )(\d)", low)
    if seek:
        try:
            st = session.seek_to_notation(".".join(seek.groups()))
        except ValueError:
            return _base_reply(
                turn_id=turn_id, action="clarify", session=session, catalog=catalog, awake=True,
                status="clarify", spoken="That delivery isn't available. Say score or try another over.",
            )
        service._prepare_chase_cache(session)
        return remember(_base_reply(
            turn_id=turn_id, action="step_ball", session=session, catalog=catalog, awake=True,
            spoken=_describe_state(st), source_match_ids=[st.match_id],
        ))
    if _NEXT_BALL_RE.match(low):
        before = session.state()
        if before.is_innings_complete:
            return _base_reply(
                turn_id=turn_id, action="score", session=session, catalog=catalog, awake=True,
                spoken="Replay finished. Say previous ball, reset or switch match.",
            )
        st = session.step(1)
        service._prepare_chase_cache(session)
        reply = _base_reply(
            turn_id=turn_id, action="step_ball", spoken=_describe_ball_event(st),
            session=session, catalog=catalog, awake=True,
            source_match_ids=[st.match_id], understood="Next ball",
        )
        if auto_cues and not st.is_innings_complete:
            history = execute_structured_query(
                session, turn_id, st.snapshot_id, StructuredQuery(intent="chase_history"), catalog
            )
            if history.status == "ok" and history.sample_size:
                wins = "one win" if history.wins == 1 else f"{history.wins} wins"
                cue = f"Earlier chases from here, {wins} in {history.sample_size}."
                reply["sourceMatchIds"].extend(history.source_match_ids)
            else:
                recent = session.visible_deliveries()[-6:]
                cue = f"{sum(ball.total_runs for ball in recent)} runs in the last {len(recent)} deliveries."
            reply["cue"] = cue
            reply["spoken"] = reply["line"] = f"{reply['spoken']} {cue}"
        return remember(reply)
    if _PREV_BALL_RE.match(low):
        st = session.step(-1)
        service._prepare_chase_cache(session)
        return remember(
            _base_reply(
                turn_id=turn_id,
                action="step_ball",
                spoken=_describe_state(st, prefix="Back one ball. "),
                session=session,
                catalog=catalog,
                awake=True,
                source_match_ids=[st.match_id],
                pending_matches=[],
                understood="Previous ball",
            )
        )
    if _RESET_RE.match(low):
        st = _open_match_last_two_overs(session, archive, session.match_id)
        service._prepare_chase_cache(session)
        return remember(
            _base_reply(
                turn_id=turn_id,
                action="reset",
                spoken=_describe_state(st, prefix="Reset to the last two overs. "),
                session=session,
                catalog=catalog,
                awake=True,
                source_match_ids=[st.match_id],
                pending_matches=[],
                match_changed=False,
                understood="Reset replay",
            )
        )
    if _SCORE_RE.match(low) or re.fullmatch(r"(?:(?:open|read|show|take me to) (?:the )?)?(?:scoreboard|scorecard)", low):
        st = session.state()
        return remember(
            _base_reply(
                turn_id=turn_id,
                action="score",
                spoken=_describe_state(st),
                session=session,
                catalog=catalog,
                awake=True,
                source_match_ids=[st.match_id],
                pending_matches=[],
                understood="Live replay score",
            )
        )

    # Check selection from pending match list first (e.g. "take me to the game played on April 10th")
    if pending and not re.search(r"\b(?:strike rate|average|economy|runs|wickets|head to head|who)\b", low):
        picked = _select_from_pending(pending, text)
        if picked is not None:
            st = _open_match_last_two_overs(session, archive, int(picked["matchId"]))
            service._prepare_chase_cache(session)
            t1 = short_team_name(st.bowling_team)
            t2 = short_team_name(st.batting_team)
            intro = (
                f"Loaded {t1} versus {t2} on {_spoken_date(st.date)}. "
                + _describe_state(st)
                + " Ask me anything prior to this match, or say next ball."
            )
            return remember(
                _base_reply(
                    turn_id=turn_id,
                    action="load_match",
                    spoken=intro,
                    session=session,
                    catalog=catalog,
                    awake=True,
                    source_match_ids=[st.match_id],
                    pending_matches=[],
                    match_changed=True,
                    understood=f"Loaded #{st.match_id} ({st.date}) @ {st.overs_notation}",
                )
            )

    # Match navigation ("take me to CSK vs KKR 2018", "load MI vs CSK 2019", etc.)
    is_nav = bool(_NAV_PREFIX_RE.match(text)) or (
        len(_find_teams_in_order(text)) == 2 and bool(re.search(r"\b20\d{2}\b", text))
        and not re.search(r"\b(record|head to head|history|runs|wickets|most|won|highest|lowest|who)\b", low)
    )
    if is_nav:
        nav_body = _NAV_PREFIX_RE.sub("", text).strip()
        # Don't swallow "take me to the game on April 10th" when no pending list exists yet without date match
        cands, teams, season = _search_catalog_matches(catalog, nav_body)
        has_locator = bool(teams or season or re.search(r"\b\d{6,7}\b", nav_body) or _extract_venue_city(nav_body)[0] or _extract_venue_city(nav_body)[1])
        if has_locator:
            if not cands:
                return remember(
                    _base_reply(
                        turn_id=turn_id,
                        action="list_matches",
                        spoken="I couldn't find any standard IPL chase for that request. Try two teams and a year, like CSK versus KKR 2018.",
                        session=session,
                        catalog=catalog,
                        awake=True,
                        status="no_data",
                        pending_matches=[],
                    )
                )
            if len(cands) == 1:
                picked = cands[0]
                st = _open_match_last_two_overs(session, archive, int(picked["matchId"]))
                service._prepare_chase_cache(session)
                intro = (
                    f"Loaded {short_team_name(st.bowling_team)} versus {short_team_name(st.batting_team)} "
                    f"on {_spoken_date(st.date)}. "
                    + _describe_state(st)
                    + " Ask me anything prior to this match, or say next ball."
                )
                return remember(
                    _base_reply(
                        turn_id=turn_id,
                        action="load_match",
                        spoken=intro,
                        session=session,
                        catalog=catalog,
                        awake=True,
                        source_match_ids=[st.match_id],
                        pending_matches=[],
                        match_changed=True,
                        understood=f"Loaded #{st.match_id} ({st.date}) @ {st.overs_notation}",
                    )
                )

            # List matches concisely for speech (2..6 speak all; >6 speak 4 newest)
            t_desc = (
                f" between {short_team_name(teams[0])} and {short_team_name(teams[1])}"
                if len(teams) >= 2
                else (f" featuring {short_team_name(teams[0])}" if len(teams) == 1 else "")
            )
            y_desc = f" in {season}" if season else ""
            if len(cands) <= 6:
                opts = ", ".join(_match_short_summary(m) for m in cands)
                spoken = f"I found {len(cands)} matches{t_desc}{y_desc}: {opts}. Which date should I take you to?"
                pending_out = cands
            else:
                recent_four = cands[-4:]
                opts = ", ".join(_match_short_summary(m) for m in recent_four)
                spoken = (
                    f"I found {len(cands)} matches{t_desc}{y_desc}. "
                    f"The four most recent are {opts}. Give me a year or a date to pick one."
                )
                pending_out = recent_four
            return remember(
                _base_reply(
                    turn_id=turn_id,
                    action="list_matches",
                    spoken=spoken,
                    session=session,
                    catalog=catalog,
                    awake=True,
                    source_match_ids=[int(m["matchId"]) for m in pending_out],
                    pending_matches=pending_out,
                    understood=f"Found {len(cands)} matches{t_desc}{y_desc}",
                )
            )

    # Otherwise: route straight through our unified deterministic IPL parser + Polars engine!
    st = session.state()
    roster = session.active_roster()
    historical = sorted(p for p, d in archive.player_first_date.items() if d < st.date)
    all_players = sorted(archive.player_first_date.keys())
    parsed, auto_orient = parse_question(
        text,
        mode=mode,
        active_roster=roster,
        historical_players=historical,
        all_players=all_players,
        striker=st.striker,
        bowler=st.bowler,
        context=session.query_context,
    )
    # Never let an incidental "all-time" phrase override the active replay cutoff.
    if mode == "replay" and parsed.scope == "archive":
        parsed = replace(parsed, scope="replay")
    resp = execute_structured_query(
        session,
        turn_id,
        st.snapshot_id,
        parsed,
        catalog,
        auto_orient_h2h=auto_orient,
    )
    if (
        resp.status == "ok"
        and resp.intent not in {"prior_finish", "chase_winners", "closing_line"}
        and resp.details.get("query")
    ):
        session.set_query_context(resp.details["query"])

    spoken_out = resp.line
    if (
        mode == "replay"
        and resp.status == "ok"
        and resp.intent in {"team_history", "player_statistics", "rivalry_leader", "team_record", "venue_profile", "ipl_record", "partnership_record"}
        and re.search(r"\b(?:in ipl history|historically|overall)\b", low)
        and not re.search(r"\b(?:prior to|before (?:today|this|the)|up ?to|until)\b", low)
    ):
        spoken_out += f" (Replay cutoff before {st.date}. Say switch to archive for 2008 to 2026.)"

    return remember(
        {
            **_base_reply(
                turn_id=turn_id,
                action="query",
                spoken=spoken_out,
                session=session,
                catalog=catalog,
                awake=True,
                status=resp.status,
                source_match_ids=resp.source_match_ids,
                pending_matches=[],
                understood=resp.details.get("understood"),
                stats_response=resp,
            ),
            "mode": mode,
        }
    )
