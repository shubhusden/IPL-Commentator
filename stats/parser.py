"""Shared deterministic NL parser and conversational context merger for text and voice."""

from __future__ import annotations

import re
from dataclasses import asdict
from typing import Any, Literal

from .engine import Discipline, Phase, Scope, StructuredQuery
from .names import SPOKEN_ALIASES, TEAM_ALIASES, VENUE_ALIASES, _norm, resolve_player, resolve_team, resolve_venue

# Ordered longest-first so multi-word venue/team phrases match before shorter tokens.
_VENUE_KEYS = sorted(VENUE_ALIASES.keys(), key=len, reverse=True)
_TEAM_KEYS = sorted(TEAM_ALIASES.keys(), key=len, reverse=True)

_STOP_WORDS = frozenset(
    {
        "a", "an", "the", "of", "for", "to", "from", "by", "on", "in", "at", "with", "into",
        "and", "or", "only", "just", "all", "ever", "also", "too", "about", "what", "whats",
        "how", "many", "much", "which", "who", "when", "where", "is", "are", "was", "were",
        "has", "have", "had", "did", "do", "does", "can", "could", "tell", "me", "give",
        "show", "list", "please", "his", "her", "their", "its", "he", "she", "they", "him",
        "this", "that", "these", "those", "today", "todays", "tonight", "now", "current",
        "currently", "match", "game", "ipl", "career", "total", "overall", "entire", "full",
        "archive", "history", "historical", "record", "stats", "stat", "statistics", "numbers",
        "figures", "figure", "spell", "batting", "bowling", "batter", "bowler", "batsman",
        "score", "scored", "scores", "scoring", "runs", "run", "balls", "ball", "faced",
        "bowled", "hit", "made", "got", "taken", "took", "conceded", "played", "performed",
        "perform", "done", "fare", "fared", "been", "being", "times", "time", "dismissed",
        "dismissal", "dismissals", "out", "wicket", "wickets", "wkt", "wkts", "strike", "rate",
        "sr", "average", "avg", "economy", "econ", "four", "fours", "six", "sixes", "4s", "6s",
        "boundary", "boundaries", "dot", "dots", "wide", "wides", "no", "noball", "noballs",
        "over", "overs", "highest", "best", "top", "fifty", "fifties", "50s", "hundred",
        "hundreds", "century", "centuries", "100s", "matches", "games", "innings", "inn",
        "first", "1st", "second", "2nd", "chase", "chases", "chasing", "powerplay", "power",
        "play", "middle", "death", "slog", "season", "year", "before", "after", "through",
        "upto", "up", "till", "until", "against", "vs", "versus", "facing", "between", "off",
        "yet", "so", "far", "here", "there", "thereabouts", "same", "again", "then", "ok",
        "okay", "hey", "well", "number", "count",
        "left", "remaining", "need", "needed", "needs", "required", "require", "target",
        "equation", "situation", "won", "win", "wins", "lost", "lose", "team", "teams",
        "side", "sides", "venue", "ground", "stadium",
    }
)

_CURRENT_MATCH_RE = re.compile(
    r"\b(?:today'?s?(?: match| game)?|this (?:match|game|innings|chase)|in this (?:match|game|chase)|so far|right now)\b"
)
_ARCHIVE_RE = re.compile(
    r"\b(?:entire archive|full archive|through 2026|all[\s-]time|in the archive|overall archive)\b"
)
_REPLAY_RE = re.compile(
    r"\b(?:prior to (?:today|tonight|this (?:match|game|innings|clash))|"
    r"before (?:today|tonight|this (?:match|game|innings|clash))|"
    r"up ?to (?:today|this (?:match|game))|"
    r"until (?:today|this (?:match|game))|"
    r"in (?:previous|earlier) (?:matches|games|meetings|seasons)|"
    r"earlier (?:matches|games)|replay mode)\b"
)
_FUTURE_RE = re.compile(
    r"\b(?:who wins?|who will win|who won (?:this|the) (?:match|game)|final score|final result|"
    r"what happens? next|next ball|unseen|future (?:match|matches|game|games|deliveries|balls)|"
    r"player of the match|man of the match|potm|mom|predict|prediction|forecast|win probability|"
    r"rest of the match|rest of this over|outcome of this (?:match|game)|result of this (?:match|game)|"
    r"spoiler|spoilers)\b"
)
_REPEAT_RE = re.compile(
    r"^(?:and now|now|how about now|what about now|again|repeat|same again|same question|update)$"
)
_WINNER_RE_1 = re.compile(
    r"^(?:who|which teams?|what teams?) (?:did (?:it|that)|managed (?:it|that)|pulled (?:it|that) off)$"
)
_WINNER_RE_2 = re.compile(
    r"^(?:who|which teams?|what teams?) won(?: (?:those|these)(?: \w+)?(?: chases| matches)?| the(?: \w+)? (?:chases|matches))?$"
)
_WINNER_RE_3 = re.compile(r"^who were (?:they|(?:those|the)(?: \w+)? (?:teams|winners))$")
_WINNER_RE_4 = re.compile(r"^(?:name|list) (?:the|those)(?: \w+)? (?:teams|winners)$")
_WINNER_RE_5 = re.compile(r"^(?:what|which) teams?(?: were (?:they|those))?$")

_DISMISSED_BY_RE = re.compile(
    r"^(?:how many times (?:has|have|did|had) |has |have |did |had )?(.+?)\s+"
    r"(?:ever\s+)?(?:dismissed|dismiss|got(?:ten)?|bowled out|removed|taken the wicket of|caught out)\s+(.+?)"
    r"(?:\s+out)?$"
)
_BOWLED_TO_RE = re.compile(
    r"^(?:how many (?:dot balls?|balls?|runs?|sixes?|fours?|wickets?) (?:has|have|did|had) )?(.+?)\s+"
    r"(?:bowled?|bowl|conceded?|concede)\s+(?:to|against)\s+(.+?)$"
)
_VS_RE = re.compile(
    r"^(.+?)\s+(?:vs\.?|versus|against|facing)\s+(.+?)$"
)
_BETWEEN_RE = re.compile(
    r"\b(?:between|meetings? (?:of|between))\s+(.+?)\s+and\s+(.+?)$"
)
_FOLLOWUP_PLAYER_RE = re.compile(
    r"^(?:what about|how about|and what about|and for|now for|same for|switch to|for)\s+(.+?)$"
)
_UNSUPPORTED_RE = re.compile(
    r"\b(?:weather|temperature|rain|pitch report|joke|recipe|news|stock|crypto|score of another|"
    r"other match|caption|tweet|write a|poem|song|headline|fantasy|dream11|odds|betting)\b"
)

_METRIC_PATTERNS: list[tuple[str, Discipline | None, str]] = [
    ("best bowling figures", "bowling", "best_figures"),
    ("best bowling", "bowling", "best_figures"),
    ("best figures", "bowling", "best_figures"),
    ("bowling strike rate", "bowling", "bowling_strike_rate"),
    ("bowling average", "bowling", "bowling_average"),
    ("bowling avg", "bowling", "bowling_average"),
    ("bowling figures", "bowling", "summary"),
    ("runs conceded", "bowling", "runs_conceded"),
    ("economy rate", "bowling", "economy"),
    ("economy", "bowling", "economy"),
    ("econ", "bowling", "economy"),
    ("no balls", "bowling", "noballs"),
    ("no-balls", "bowling", "noballs"),
    ("noballs", "bowling", "noballs"),
    ("no ball", "bowling", "noballs"),
    ("wides", "bowling", "wides"),
    ("wide", "bowling", "wides"),
    ("wickets", "bowling", "wickets"),
    ("wicket", "bowling", "wickets"),
    ("wkts", "bowling", "wickets"),
    ("wkt", "bowling", "wickets"),
    ("spell", "bowling", "summary"),
    ("bowling", "bowling", "summary"),
    ("figures", "bowling", "summary"),
    ("overs", "bowling", "overs"),
    ("strike rate", None, "strike_rate"),
    ("highest score", "batting", "highest_score"),
    ("best score", "batting", "highest_score"),
    ("top score", "batting", "highest_score"),
    ("boundaries", "batting", "boundaries"),
    ("dot balls", None, "dots"),
    ("dots", None, "dots"),
    ("sixes", None, "sixes"),
    ("6s", None, "sixes"),
    ("six", None, "sixes"),
    ("fours", None, "fours"),
    ("4s", None, "fours"),
    ("four", None, "fours"),
    ("centuries", "batting", "hundreds"),
    ("hundreds", "batting", "hundreds"),
    ("100s", "batting", "hundreds"),
    ("fifties", "batting", "fifties"),
    ("50s", "batting", "fifties"),
    ("dismissals", None, "dismissals"),
    ("dismissal", None, "dismissals"),
    ("dismissed", None, "dismissals"),
    ("got out", "batting", "dismissals"),
    ("times out", None, "dismissals"),
    ("average", None, "average"),
    ("avg", None, "average"),
    ("balls faced", "batting", "balls"),
    ("balls", None, "balls"),
    ("meetings", None, "meetings"),
    ("encounters", None, "meetings"),
    ("matches", None, "matches"),
    ("games", None, "matches"),
    ("innings", None, "innings"),
    ("scored", "batting", "runs"),
    ("score", "batting", "summary"),
    ("runs", None, "runs"),
    ("run", None, "runs"),
    ("sr", None, "strike_rate"),
]


def _clean_text(raw: str) -> str:
    text = raw.replace("’", "'").replace("—", " ").replace("–", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return text.rstrip("?.!").strip()


def is_winner_question(raw: str) -> bool:
    q = _clean_text(raw).lower().replace(",", "")
    q = re.sub(r"^(?:(?:and|so|then|okay|ok|can you tell me|tell me) )+", "", q)
    q = re.sub(r" please$", "", q).strip()
    return any(p.match(q) for p in (_WINNER_RE_1, _WINNER_RE_2, _WINNER_RE_3, _WINNER_RE_4, _WINNER_RE_5))


def _strip_possessive(text: str) -> str:
    return re.sub(r"'s\b", "", text)


def _extract_season(text: str) -> tuple[int | None, str]:
    m = re.search(r"\b(20\d{2})\b", text)
    if m:
        year = int(m.group(1))
        # Guard against "through 2026" being treated as season=2026 filter.
        start = m.start()
        prefix = text[max(0, start - 10) : start].lower()
        if "through" in prefix or "until" in prefix or "till" in prefix or "to " in prefix:
            return None, text
        if 2008 <= year <= 2026:
            cleaned = re.sub(r"\b(?:only\s+)?(?:in|from|during|for)?\s*(?:the\s+)?(?:season\s+)?" + str(year) + r"(?:\s+season)?\b", " ", text, flags=re.I)
            return year, re.sub(r"\s+", " ", cleaned).strip()
    return None, text


def _extract_phase(text: str) -> tuple[Phase | None, str]:
    for pat, phase in (
        (r"\b(?:in the\s+)?(?:power\s*play|first\s+(?:six|6)\s+overs)\b", "powerplay"),
        (r"\b(?:in (?:the\s+)?)?middle(?:\s+overs)?\b", "middle"),
        (r"\b(?:at the\s+|in (?:the\s+)?)?(?:death|slog)(?:\s+overs)?\b", "death"),
    ):
        if re.search(pat, text, flags=re.I):
            cleaned = re.sub(pat, " ", text, flags=re.I)
            return phase, re.sub(r"\s+", " ", cleaned).strip()
    return None, text


def _extract_innings(text: str) -> tuple[int | None, str]:
    for pat, inn in (
        (r"\b(?:in the\s+)?(?:first|1st)\s+innings\b|\bbatting first\b", 1),
        (r"\b(?:in the\s+)?(?:second|2nd)\s+innings\b|\bin chases\b|\bwhile chasing\b|\bchasing\b", 2),
    ):
        if re.search(pat, text, flags=re.I):
            cleaned = re.sub(pat, " ", text, flags=re.I)
            return inn, re.sub(r"\s+", " ", cleaned).strip()
    return None, text


def _extract_venue_city(text: str) -> tuple[str | None, str | None, str]:
    low = text.lower()
    for alias in _VENUE_KEYS:
        # Match venue/city preceded by a preposition ("at Eden Gardens", "in Kolkata") OR standalone.
        pat = re.compile(r"\b(?:(?:at|in|on)\s+(?:the\s+)?)?" + re.escape(alias) + r"\b", flags=re.I)
        # Avoid consuming team opposition ("against Mumbai" -> handled separately!).
        m = pat.search(low)
        if not m:
            continue
        before = low[: m.start()].rstrip()
        if before.endswith(("against", "vs", "vs.", "versus", "facing")):
            continue
        # Only match bare city names without "at"/"in" when city is the whole clause or followed by stats/end;
        # prevents collisions like player/word fragments.
        has_prep = bool(re.match(r"^(?:at|in|on)\b", m.group(0)))
        kind, canonical = VENUE_ALIASES[alias]
        if kind == "city" and not has_prep and len(low.split()) > 3:
            continue
        cleaned = (text[: m.start()] + " " + text[m.end() :]).strip()
        cleaned = re.sub(r"\s+", " ", cleaned)
        if kind == "venue":
            return canonical, None, cleaned
        return None, canonical, cleaned
    return None, None, text


def _extract_opposition(text: str) -> tuple[str | None, str]:
    low = text.lower()
    for alias in _TEAM_KEYS:
        pat = re.compile(r"\b(?:against|vs\.?|versus|facing)\s+(?:the\s+)?" + re.escape(alias) + r"\b", flags=re.I)
        m = pat.search(low)
        if m:
            cleaned = (text[: m.start()] + " " + text[m.end() :]).strip()
            return TEAM_ALIASES[alias], re.sub(r"\s+", " ", cleaned)
    return None, text


def _extract_metric(text: str) -> tuple[Discipline | None, str | None]:
    low = _norm(text)
    for phrase, disc, metric in _METRIC_PATTERNS:
        p_norm = _norm(phrase)
        if f" {p_norm} " in f" {low} ":
            return disc, metric
    return None, None


def _clean_player_fragment(fragment: str) -> str:
    cleaned = _strip_possessive(fragment)
    cleaned = re.sub(r"\b(?:before today|in the ipl|in ipl|ipl|historically|overall|all[\s-]time|total|career|so far|today|this match|this game|first innings|second innings|powerplay|death overs|middle overs)\b", " ", cleaned, flags=re.I)
    tokens = [t for t in _norm(cleaned).split() if t and t not in _STOP_WORDS]
    return " ".join(tokens).strip()


def _resolve_candidate_fragment(fragment: str, active_roster: list[str], pool: list[str]) -> str | None:
    cleaned = _clean_player_fragment(fragment)
    if not cleaned:
        return None
    # Reject fragments that are pure team names.
    if resolve_team(cleaned) and not resolve_player(cleaned, active_roster=active_roster, historical_players=pool).player_id:
        # e.g. "mumbai" is a team, whereas "dhoni" is not.
        if cleaned in TEAM_ALIASES:
            return None
    # Try full cleaned phrase first, then sliding windows for noisy voice phrases.
    res = resolve_player(cleaned, active_roster=active_roster, historical_players=pool)
    if res.status in {"ok", "clarify"} and (res.player_id or res.candidates):
        return cleaned
    return cleaned


def _extract_player_from_text(
    text: str,
    active_roster: list[str],
    pool: list[str],
) -> tuple[str | None, bool]:
    """Return (player_query_fragment_or_None, looks_like_player_attempt)."""
    no_poss = _strip_possessive(text)
    # Remove known trailing/leading qualifiers before scanning remaining content words.
    tokens = [t for t in _norm(no_poss).split() if t and t not in _STOP_WORDS]
    if not tokens:
        return None, False

    candidate = " ".join(tokens)
    # First check exact/alias resolution on all remaining tokens.
    if len(tokens) <= 4:
        res = resolve_player(candidate, active_roster=active_roster, historical_players=pool)
        if res.status in {"ok", "clarify"} and (res.player_id or res.candidates):
            return candidate, True

    # Try longest contiguous n-gram matching a known alias or player ID (handles leftover noise words).
    for n in range(min(3, len(tokens)), 0, -1):
        for i in range(0, len(tokens) - n + 1):
            sub = " ".join(tokens[i : i + n])
            if sub in SPOKEN_ALIASES:
                return sub, True
            r = resolve_player(sub, active_roster=active_roster, historical_players=pool)
            if r.status == "ok" and r.player_id is not None:
                return sub, True
            if r.status == "clarify" and r.candidates and n == 1:
                return sub, True

    # Still have non-stopword tokens (e.g. an unknown player name like "FakeNameXYZ"): preserve it!
    return candidate, True


def _merge_context(
    prev: dict[str, Any],
    *,
    metric: str | None = None,
    discipline: Discipline | None = None,
    venue: str | None = None,
    city: str | None = None,
    season: int | None = None,
    opposition: str | None = None,
    innings: int | None = None,
    phase: Phase | None = None,
    scope: Scope | None = None,
    replace_player: str | None = None,
    set_bowler: str | None = None,
) -> StructuredQuery:
    data = dict(prev)
    data.setdefault("intent", "player_statistics")
    if set_bowler:
        # Follow-up "Against Shami?" promotes player_statistics -> head_to_head!
        prev_batter = data.get("batter") or data.get("player")
        data["intent"] = "head_to_head"
        data["batter"] = prev_batter
        data["bowler"] = set_bowler
        data.pop("player", None)
    elif replace_player:
        if data.get("intent") == "head_to_head":
            data["batter"] = replace_player
        else:
            data["player"] = replace_player
    if metric is not None:
        data["metric"] = metric
    if discipline is not None:
        data["discipline"] = discipline
    elif data.get("intent") == "player_statistics" and data.get("discipline") is None:
        data["discipline"] = "batting"
    if venue is not None:
        data["venue"] = venue
        data["city"] = None
    elif city is not None:
        data["city"] = city
        data["venue"] = None
    if season is not None:
        data["season"] = season
    if opposition is not None:
        data["opposition"] = opposition
    if innings is not None:
        data["innings"] = innings
    if phase is not None:
        data["phase"] = phase
    if scope is not None:
        data["scope"] = scope
        if scope == "current_match":
            for k in ("venue", "city", "season", "opposition", "innings", "phase"):
                data.pop(k, None)
            data["intent"] = "match_player" if data.get("player") else data.get("intent", "situation")

    allowed_fields = {
        "intent", "player", "batter", "bowler", "discipline", "metric", "aggregation",
        "venue", "city", "season", "opposition", "innings", "phase", "competition", "scope",
    }
    clean = {k: v for k, v in data.items() if k in allowed_fields and v is not None}
    return StructuredQuery(**clean)


def parse_question(
    raw: str,
    *,
    mode: Literal["replay", "archive"] = "replay",
    active_roster: list[str],
    historical_players: list[str],
    all_players: list[str],
    striker: str | None = None,
    bowler: str | None = None,
    context: dict[str, Any] | None = None,
) -> tuple[StructuredQuery, bool]:
    """Parse natural English into a StructuredQuery and whether to auto-orient H2H roles.

    Used identically by text input and voice transcripts.
    """
    cleaned = _clean_text(raw)
    if not cleaned:
        return StructuredQuery(intent="clarify", scope=mode), False

    low = cleaned.lower()

    # 1. Explicit repeat / "And now?"
    if _REPEAT_RE.match(low):
        if context and context.get("intent") in {"chase_history", "situation", "recent", "venue", "player_statistics", "head_to_head", "match_player"}:
            return _merge_context(context), False
        return StructuredQuery(intent="chase_history", scope="replay"), False

    # 2. "Who did it?" / chase winners
    if is_winner_question(low):
        return StructuredQuery(intent="chase_winners", scope="replay"), False

    # 3. Unsupported non-cricket questions
    if _UNSUPPORTED_RE.search(low):
        return StructuredQuery(intent="clarify", scope=mode), False

    # 4. Future / spoiler refusal (checked before player/stat heuristics, after chase_winners).
    if _FUTURE_RE.search(low):
        return StructuredQuery(intent="refuse_future", scope=mode), False

    # 5. Closing line / prior finish / chase history / last six
    if re.search(r"\b(?:closing line|wrap up|close it out|recap)\b", low):
        return StructuredQuery(intent="closing_line", scope="replay"), False
    if re.search(r"\b(?:how (?:did|was).*(?:finish|end|do it)|winning sequence|prior finish|final three balls)\b", low):
        return StructuredQuery(intent="prior_finish", scope="replay"), False
    if re.search(r"\b(?:won from|anyone.*won|ever won|from here|chase history|precedent|how often.*won|has this been done)\b", low):
        return StructuredQuery(intent="chase_history", scope="replay"), False
    if re.search(r"\b(?:last (?:six|6)(?: (?:balls|deliveries))?|momentum|recent)\b", low):
        return StructuredQuery(intent="recent", scope="current_match"), False

    # 6. Determine explicit scope override.
    # Always match & strip replay cutoff phrases BEFORE _CURRENT_MATCH_RE so
    # "prior to this match" never gets misclassified as current_match!
    wants_replay = bool(_REPLAY_RE.search(low))
    low_no_replay = _REPLAY_RE.sub(" ", low)
    wants_archive = bool(_ARCHIVE_RE.search(low_no_replay))
    wants_current = bool(_CURRENT_MATCH_RE.search(low_no_replay))
    if wants_replay:
        eff_scope: Scope = "replay"
    elif wants_archive:
        eff_scope = "archive"
    elif wants_current:
        eff_scope = "current_match"
    else:
        eff_scope = mode

    # Choose player resolution pool matching the effective scope.
    pool = all_players if eff_scope == "archive" else historical_players

    # 6b. Rivalry leaders & team head-to-head (strictly checked before player extraction
    # so "CSK vs KKR head to head" never resolves "head" to Travis Head!).
    rivalry_q = _parse_rivalry_or_team_history(cleaned, low_no_replay, eff_scope)
    if rivalry_q is not None:
        return rivalry_q, False

    # 7. Extract independent filters cleanly
    work = cleaned
    season, work = _extract_season(work)
    phase, work = _extract_phase(work)
    innings, work = _extract_innings(work)
    opposition, work = _extract_opposition(work)
    venue, city, work = _extract_venue_city(work)
    work = _REPLAY_RE.sub(" ", work)
    work = _CURRENT_MATCH_RE.sub(" ", work)
    work = _ARCHIVE_RE.sub(" ", work)
    work = re.sub(r"\s+", " ", work).strip()

    disc, metric = _extract_metric(work)
    has_filters = any(x is not None for x in (season, phase, innings, opposition, venue, city))
    is_standalone_venue = bool(
        re.search(
            r"\b(?:chase record|chases? won|chasing record|average (?:first|1st) innings|"
            r"(?:first|1st) innings score|venue history|ground record|how do chases|how does .+ play)\b",
            low,
        )
    )

    # 8. Pure "What about today's match?" follow-up
    if wants_current and context and not _clean_player_fragment(work):
        return _merge_context(context, scope="current_match"), False

    # 9. Pure follow-up switching filters or metric on the previous query ("And his strike rate?", "Only in 2023?", "Against Mumbai?", "What about Russell?", "At Wankhede?")
    low_work = work.lower().strip()
    if context and not is_standalone_venue and context.get("intent") in {"player_statistics", "head_to_head", "match_player", "venue"}:
        # "Against Mumbai?" -> opposition filter; "Against Shami?" -> head_to_head!
        m_against = re.match(r"^(?:and\s+|what about\s+)?(?:against|vs\.?|versus)\s+(.+)$", low_work)
        if m_against and not opposition:
            target = m_against.group(1).strip()
            t_hit = resolve_team(target)
            if t_hit:
                return _merge_context(context, opposition=t_hit, scope=eff_scope if (wants_archive or wants_replay or wants_current) else None), False
            return _merge_context(context, set_bowler=_clean_player_fragment(target), scope=eff_scope if (wants_archive or wants_replay or wants_current) else None), False
        if opposition and not _clean_player_fragment(work) and metric is None:
            return _merge_context(context, opposition=opposition, season=season, venue=venue, city=city, phase=phase, innings=innings, scope=eff_scope if (wants_archive or wants_replay or wants_current) else None), False

        # "What about Russell?" / "How about Kohli?"
        m_swap = _FOLLOWUP_PLAYER_RE.match(low_work)
        if m_swap and metric is None and not has_filters:
            swap_target = _clean_player_fragment(m_swap.group(1))
            if swap_target:
                return _merge_context(context, replace_player=swap_target, scope=eff_scope if (wants_archive or wants_replay or wants_current) else None), False

        # "Only in 2023?" / "At Wankhede?" / "In the powerplay?" / "In chases?"
        rem_player = _clean_player_fragment(work)
        if not rem_player:
            if metric is not None or has_filters or wants_archive or wants_replay or wants_current:
                return (
                    _merge_context(
                        context,
                        metric=metric,
                        discipline=disc,
                        venue=venue,
                        city=city,
                        season=season,
                        opposition=opposition,
                        innings=innings,
                        phase=phase,
                        scope=eff_scope if (wants_archive or wants_replay or wants_current) else None,
                    ),
                    False,
                )

    # 10. Current-match matchup shortcut ("these two", "this matchup")
    if re.search(r"\b(?:these two|this matchup|current matchup|current pair)\b", low):
        if striker and bowler:
            return StructuredQuery(intent="head_to_head", batter=striker, bowler=bowler, scope=eff_scope, metric=metric or "summary"), False
        return StructuredQuery(intent="head_to_head", scope=eff_scope), False

    # 11. Explicit head-to-head patterns (any phrasing!)
    # 11a. "<bowler> dismissed/got out <batter>" -> role inversion!
    m_dis = _DISMISSED_BY_RE.match(low_work)
    if m_dis:
        left_raw, right_raw = m_dis.group(1), m_dis.group(2)
        left_p = _resolve_candidate_fragment(left_raw, active_roster, pool)
        right_p = _resolve_candidate_fragment(right_raw, active_roster, pool)
        if left_p and right_p:
            return (
                StructuredQuery(
                    intent="head_to_head",
                    batter=right_p,
                    bowler=left_p,
                    metric="dismissals",
                    venue=venue,
                    city=city,
                    season=season,
                    opposition=opposition,
                    innings=innings,
                    phase=phase,
                    scope="archive" if eff_scope == "archive" else "replay",
                ),
                False,
            )

    # 11b. "<bowler> bowled/conceded to <batter>" -> role inversion!
    m_bowl = _BOWLED_TO_RE.match(low_work)
    if m_bowl:
        left_p = _resolve_candidate_fragment(m_bowl.group(1), active_roster, pool)
        right_p = _resolve_candidate_fragment(m_bowl.group(2), active_roster, pool)
        if left_p and right_p:
            return (
                StructuredQuery(
                    intent="head_to_head",
                    batter=right_p,
                    bowler=left_p,
                    metric=metric or "summary",
                    venue=venue,
                    city=city,
                    season=season,
                    opposition=opposition,
                    innings=innings,
                    phase=phase,
                    scope="archive" if eff_scope == "archive" else "replay",
                ),
                False,
            )

    # 11c. "between A and B"
    m_bet = _BETWEEN_RE.search(low_work)
    if m_bet:
        a = _resolve_candidate_fragment(m_bet.group(1), active_roster, pool)
        b = _resolve_candidate_fragment(m_bet.group(2), active_roster, pool)
        if a and b:
            return (
                StructuredQuery(
                    intent="head_to_head",
                    batter=a,
                    bowler=b,
                    metric=metric or "summary",
                    venue=venue,
                    city=city,
                    season=season,
                    opposition=opposition,
                    innings=innings,
                    phase=phase,
                    scope="archive" if eff_scope == "archive" else "replay",
                ),
                True,
            )

    # 11d. General "A vs/versus/against B" (handles "How many runs has Nitish Rana scored against Shami?", "What's Kohli's strike rate against Bumrah?", etc.)
    m_vs = _VS_RE.match(low_work)
    if m_vs and opposition is None:
        left_p = _resolve_candidate_fragment(m_vs.group(1), active_roster, pool)
        right_p = _resolve_candidate_fragment(m_vs.group(2), active_roster, pool)
        if left_p and right_p:
            # Determine if phrasing clearly states who batted (e.g. "scored against", "strike rate against")
            explicit_batter = bool(re.search(r"\b(?:scored?|runs?|hit|faced|strike rate|sr|fours?|sixes?|done|performed?|fared?|record)\b", m_vs.group(1)))
            return (
                StructuredQuery(
                    intent="head_to_head",
                    batter=left_p,
                    bowler=right_p,
                    metric=metric or "summary",
                    venue=venue,
                    city=city,
                    season=season,
                    innings=innings,
                    phase=phase,
                    scope="archive" if eff_scope == "archive" else "replay",
                ),
                not explicit_batter,
            )

    # 12. Pronominal/generic striker or bowler requests (no named player!)
    if re.search(r"\b(?:on strike|striker|current batter)\b", low) and not _clean_player_fragment(re.sub(r"\b(?:on strike|striker|current batter)\b", " ", work, flags=re.I)):
        return StructuredQuery(intent="batter", discipline="batting", metric=metric or "summary", scope="current_match"), False
    if re.search(r"\b(?:last bowler|current bowler|bowler on)\b", low) and not _clean_player_fragment(re.sub(r"\b(?:last bowler|current bowler|bowler on)\b", " ", work, flags=re.I)):
        return StructuredQuery(intent="bowler", discipline="bowling", metric=metric or "summary", scope="current_match"), False

    # 13. Check for a player name (after stripping venue/city/season/opposition/phase/innings!)
    player_frag, has_player_attempt = _extract_player_from_text(work, active_roster, pool)
    if re.search(r"\b(?:venue|ground|stadium)\b", low) and player_frag is not None:
        # Don't treat "venue history" / "ground record" as a player attempt if nothing resolves.
        r_check = resolve_player(player_frag, active_roster=active_roster, historical_players=pool)
        if r_check.status == "no_data":
            player_frag, has_player_attempt = None, False

    # 14. Match-equation / situation (ONLY when no player name or venue query is present!)
    is_situation = bool(re.search(r"\b(?:need|needed|target|equation|balls? left|runs? left|wickets? left|left|situation|required|score)\b", low))
    if is_situation and not has_player_attempt and not is_standalone_venue:
        return StructuredQuery(intent="situation", scope="current_match"), False

    # 15. Venue-only summary (no player)
    if (is_standalone_venue or venue or city or re.search(r"\b(?:venue|ground|stadium)\b", low)) and not has_player_attempt:
        return (
            StructuredQuery(
                intent="venue",
                venue=venue,
                city=city,
                season=season,
                opposition=opposition,
                metric=metric,
                scope="archive" if eff_scope == "archive" else "replay",
            ),
            False,
        )

    # 16. Give me a line / cue (no player)
    if re.search(r"\b(?:give me(?: a line)?|talking point|interesting|insight|dead air|cue)\b", low) and not has_player_attempt:
        return StructuredQuery(intent="cue", scope="current_match"), False

    # 17. Player query (current match OR historical aggregate!)
    if has_player_attempt and player_frag:
        # Resolve first to know if this player belongs to the active match roster.
        res = resolve_player(player_frag, active_roster=active_roster, historical_players=pool)
        eff_disc: Discipline = disc or "batting"
        # Default metric: runs for historical batting, wickets for historical bowling, summary for current match.
        historical_intent = bool(has_filters or wants_archive or wants_replay or re.search(r"\b(?:total|career|ipl|all[\s-]time|overall|historically|ever)\b", low))
        is_active = res.status == "ok" and res.player_id in active_roster

        if wants_current:
            target_scope: Scope = "current_match"
            target_intent = "match_player"
        elif historical_intent:
            target_scope = "archive" if eff_scope == "archive" else "replay"
            target_intent = "player_statistics"
        elif is_active and metric is not None:
            # Active player asked about score / runs / sixes / SR / bowling figures without historical filters -> active match (both innings)!
            target_scope = "current_match"
            target_intent = "match_player"
        elif is_active and not has_filters:
            target_scope = "current_match"
            target_intent = "match_player"
        else:
            target_scope = "archive" if eff_scope == "archive" else "replay"
            target_intent = "player_statistics"

        if target_intent == "match_player":
            eff_metric = metric or "summary"
        else:
            eff_metric = metric or ("wickets" if eff_disc == "bowling" else "runs")

        # Keep "total" or bare "runs" explicitly as runs (never summary) for historical queries.
        if target_intent == "player_statistics" and metric == "summary" and eff_disc == "batting" and "score" in low and "scores" not in low:
            # e.g. "What was Gill's score?" on a non-active player -> still return runs/summary cleanly.
            eff_metric = "summary"

        return (
            StructuredQuery(
                intent=target_intent,
                player=player_frag,
                discipline=eff_disc,
                metric=eff_metric,
                venue=venue,
                city=city,
                season=season,
                opposition=opposition,
                innings=innings,
                phase=phase,
                scope=target_scope,
                explicit_player_request=True,
            ),
            False,
        )

    # 18. Bare metric without player (e.g. "how many sixes?" with context vs current striker)
    if metric == "sixes" and context and context.get("intent") in {"player_statistics", "head_to_head", "match_player"}:
        return _merge_context(context, metric="sixes", discipline=disc), False
    if re.search(r"\b(?:how many sixes|batter|striker|batting)\b", low):
        return StructuredQuery(intent="batter", discipline="batting", metric=metric or "summary", scope="current_match"), False
    if re.search(r"\b(?:bowler|spell|bowling)\b", low):
        return StructuredQuery(intent="bowler", discipline="bowling", metric=metric or "summary", scope="current_match"), False

    return StructuredQuery(intent="clarify", scope=eff_scope), False


def _find_teams_in_order(text: str) -> list[str]:
    """Find distinct canonical IPL teams mentioned in text (ignoring 'at/in <city>')."""
    low = _norm(text)
    padded = f" {low} "
    hits: list[tuple[int, int, str]] = []
    used_spans: list[tuple[int, int]] = []
    for alias in _TEAM_KEYS:
        a_norm = _norm(alias)
        needle = f" {a_norm} "
        start = 0
        while True:
            idx = padded.find(needle, start)
            if idx == -1:
                break
            end = idx + len(needle) - 1
            before = padded[:idx].rstrip()
            after = padded[end:]
            if before.endswith((" at", " in")) and not re.match(r"^\s+(?:vs\.?|versus|and)\b", after):
                start = idx + 1
                continue
            if any(not (end <= s or idx >= e) for s, e in used_spans):
                start = idx + 1
                continue
            used_spans.append((idx, end))
            hits.append((idx, end, TEAM_ALIASES[alias]))
            start = end
    hits.sort(key=lambda item: item[0])
    ordered: list[str] = []
    for _, _, team in hits:
        if team not in ordered:
            ordered.append(team)
    return ordered


def _parse_rivalry_or_team_history(
    raw: str,
    low: str,
    eff_scope: Scope,
) -> StructuredQuery | None:
    """Detect team head-to-head and rivalry leaderboard questions before player lookup."""
    season, work = _extract_season(raw)
    teams = _find_teams_in_order(work)
    mentions_pair = bool(
        re.search(
            r"\b(?:these two teams|both teams|between them|this rivalry|in this matchup|each other|team history)\b",
            low,
        )
    )
    has_two_teams = len(teams) >= 2

    # Detect explicit "for <team>" filter (e.g. "most wickets for KKR against CSK")
    for_team: str | None = None
    m_for = re.search(r"\bfor\s+(?:the\s+)?([a-z\s]+?)(?:\s+(?:against|vs\.?|versus|in)\b|$)", _norm(work))
    if m_for:
        resolved_for = resolve_team(m_for.group(1).strip())
        if resolved_for:
            for_team = resolved_for

    # Rivalry leaderboards (most runs, most wickets, highest score, best bowling, etc.)
    leader_specs: list[tuple[str, Discipline | None, str]] = [
        (r"\bhighest (?:successful )?chase\b|\bbiggest chase\b", None, "highest_chase"),
        (r"\bhighest (?:team )?total\b|\bhighest team score\b|\bbiggest total\b", None, "highest_total"),
        (r"\bhighest (?:individual )?score\b|\bbest (?:individual )?score\b|\btop (?:individual )?score\b", "batting", "highest_score"),
        (r"\bbest bowling\b|\bbest figures\b|\bbest spell\b", "bowling", "best_figures"),
        (r"\bmost sixes\b|\bhighest sixes\b|\bmost 6s\b", "batting", "sixes"),
        (r"\bmost fours\b|\bmost 4s\b", "batting", "fours"),
        (r"\bbest economy\b|\blowest economy\b", "bowling", "economy"),
        (r"\b(?:most|top|leading|highest) (?:runs?|run[- ]scorer|scorer)\b|\btop batter\b", "batting", "runs"),
        (r"\b(?:most|top|leading) (?:wickets?|wicket[- ]taker|wkts?)\b|\btop bowler\b", "bowling", "wickets"),
    ]
    if has_two_teams or mentions_pair:
        for pat, disc, metric in leader_specs:
            if re.search(pat, low):
                t_a = for_team or (teams[0] if len(teams) >= 1 else None)
                t_b = None
                if len(teams) >= 2:
                    t_b = teams[1] if teams[0] == t_a else teams[0]
                elif len(teams) == 1 and teams[0] != t_a:
                    t_b = teams[0]
                return StructuredQuery(
                    intent="rivalry_leader",
                    team=t_a,
                    opposition=t_b,
                    discipline=disc,
                    metric=metric,
                    aggregation="for_team" if for_team else "overall",
                    season=season,
                    scope="archive" if eff_scope == "archive" else "replay",
                )

    # Team head-to-head ("CSK vs KKR head to head", "history between CSK and KKR", "who leads between them")
    is_h2h_phrase = bool(
        re.search(
            r"\b(?:head[- ]to[- ]head|h2h|team history|history|record|rivalry|meetings?|played|"
            r"won|wins|who leads|leads|last (?:met|time|meeting)|previous (?:meetings?|games?))\b",
            low,
        )
    )
    if (has_two_teams and is_h2h_phrase) or (
        mentions_pair and is_h2h_phrase
    ) or (
        has_two_teams and re.fullmatch(r"(?:the\s+)?[a-z\s]+(?:vs\.?|versus|and)[a-z\s]+", _norm(work)) is not None
        and not re.search(r"\b(?:take me|load|open|switch|show me|find)\b", low)
    ):
        return StructuredQuery(
            intent="team_history",
            team=teams[0] if len(teams) >= 1 else None,
            opposition=teams[1] if len(teams) >= 2 else None,
            season=season,
            scope="archive" if eff_scope == "archive" else "replay",
        )

    return None
