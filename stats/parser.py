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
        "side", "sides", "venue", "ground", "stadium", "prior", "heading", "going", "last",
    }
)

_REPLAY_RE = re.compile(
    r"\b(?:prior to (?:this|the|today'?s?) (?:match|game)|before (?:this|the) (?:match|game)|"
    r"heading into (?:this|the) (?:match|game)|going into (?:this|the) (?:match|game)|"
    r"up (?:to|until) (?:this|the) (?:match|game)|before today|prior to today|"
    r"earlier (?:matches|games)|replay mode)\b"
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
_WAKE_PREFIX_RE = re.compile(
    r"^(?:(?:hello|hey|hi|ok|okay)\s+(?:vikram|vikaram|bikram|vidhita|vidita)[,\s]+)",
    flags=re.I,
)
_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_ORDINALS: list[tuple[re.Pattern[str], int]] = [
    (re.compile(r"\b(?:first|1st|option one|option 1|number one|number 1|earlier(?: one| game| match)?)\b"), 1),
    (re.compile(r"\b(?:second|2nd|option two|option 2|number two|number 2|later(?: one| game| match)?)\b"), 2),
    (re.compile(r"\b(?:third|3rd|option three|option 3|number three|number 3)\b"), 3),
    (re.compile(r"\b(?:fourth|4th|option four|option 4|number four|number 4)\b"), 4),
    (re.compile(r"\b(?:fifth|5th|option five|option 5|number five|number 5)\b"), 5),
    (re.compile(r"\b(?:last|latest)(?: one| game| match)?\b"), -1),
]
_NAV_VERBS_RE = re.compile(
    r"\b(?:take me to|go to|load|open|find|switch to|pull up|bring up|show me)\b"
)
_REPLAY_NEXT_RE = re.compile(r"^(?:please\s+)?(?:next(?: ball| delivery)?|advance(?: one| a ball)?|step forward|bowl(?: the)? next(?: ball)?)$")
_REPLAY_PREV_RE = re.compile(r"^(?:please\s+)?(?:prev(?:ious)?(?: ball| delivery)?|go back(?: a ball| one ball)?|step back|rewind(?: a ball| one ball)?)$")
_REPLAY_SEEK_RE = re.compile(r"\b(?:jump|go|seek|move|skip)\s+to\s+(?:over\s+)?(\d{1,2}\.[0-5])\b")
_SLEEP_RE = re.compile(r"^(?:goodbye|bye|go to sleep|sleep|stop listening|stand ?by|that'?s all(?: thanks| thank you)?)$")
_EVIDENCE_RE = re.compile(
    r"^(?:(?:can you |please )?(?:tell me |read |list )?(?:which matches|what matches|the sources|sources|source matches|prove it|evidence|back that up|where is that from))$"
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
    # Normalize common Web Speech API spaced IPL acronyms & team spelling variants.
    for pat, repl in (
        (r"\bl\s+s\s+g\b", "LSG"),
        (r"\bm\s+i\b", "MI"),
        (r"\bc\s+s\s+k\b", "CSK"),
        (r"\bk\s+k\s+r\b", "KKR"),
        (r"\br\s+c\s+b\b", "RCB"),
        (r"\bs\s+r\s+h\b", "SRH"),
        (r"\bd\s+c\b", "DC"),
        (r"\bg\s+t\b", "GT"),
        (r"\br\s+r\b", "RR"),
        (r"\bp\s+b\s+k\s+s\b", "PBKS"),
        (r"\bsupergiants?\b", "Super Giants"),
        (r"\bknightriders\b", "Knight Riders"),
    ):
        text = re.sub(pat, repl, text, flags=re.I)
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


def _extract_two_teams(text: str) -> list[str]:
    """Extract up to two distinct canonical IPL teams using non-overlapping word matches."""
    low = text.lower()
    # Skip city/venue prepositions like "in Bengaluru" or "at Chennai" unless followed by vs/versus/and/v.
    found: list[tuple[int, int, str]] = []
    used: list[tuple[int, int]] = []
    for alias in _TEAM_KEYS:
        for m in re.finditer(r"\b" + re.escape(alias) + r"\b", low):
            s, e = m.start(), m.end()
            if any(not (e <= us or s >= ue) for us, ue in used):
                continue
            before = low[:s].rstrip()
            after = low[e:].lstrip()
            is_city_alias = alias in VENUE_ALIASES and VENUE_ALIASES[alias][0] == "city"
            if is_city_alias and re.search(r"\b(?:at|in)(?:\s+the)?$", before) and not re.match(r"^(?:vs\.?|versus|v|and|against|facing)\b", after):
                continue
            canon = TEAM_ALIASES[alias]
            used.append((s, e))
            if all(t != canon for _, _, t in found):
                found.append((s, e, canon))
    found.sort(key=lambda x: x[0])
    return [t for _, _, t in found[:2]]


def _extract_date_query(text: str, *, allow_bare_day: bool = False) -> str | None:
    low = text.lower()
    m_iso = re.search(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b", low)
    if m_iso:
        return f"{int(m_iso.group(1)):04d}-{int(m_iso.group(2)):02d}-{int(m_iso.group(3)):02d}"
    months = "|".join(_MONTHS.keys())
    m_dm = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({months})\b(?:\s+(20\d{{2}}))?", low)
    if m_dm:
        day, mon = int(m_dm.group(1)), _MONTHS[m_dm.group(2)]
        yr = m_dm.group(3)
        if 1 <= day <= 31:
            return f"{int(yr):04d}-{mon:02d}-{day:02d}" if yr else f"{mon:02d}-{day:02d}"
    m_md = re.search(rf"\b({months})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:[,\s]+(20\d{{2}}))?", low)
    if m_md:
        mon, day = _MONTHS[m_md.group(1)], int(m_md.group(2))
        yr = m_md.group(3)
        if 1 <= day <= 31:
            return f"{int(yr):04d}-{mon:02d}-{day:02d}" if yr else f"{mon:02d}-{day:02d}"
    if allow_bare_day:
        m_day = re.search(r"\b(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)\b", low)
        if m_day and 1 <= int(m_day.group(1)) <= 31:
            return f"day:{int(m_day.group(1))}"
    return None


def _extract_ordinal(text: str) -> int | None:
    low = text.lower()
    for pat, idx in _ORDINALS:
        if pat.search(low):
            return idx
    if re.fullmatch(r"(?:(?:take me to|open|load|pick|option|number|game|match|the)\s+)*(1|2|3|4|5|one|two|three|four|five)(?:\s+one)?", low):
        mapping = {"1": 1, "one": 1, "2": 2, "two": 2, "3": 3, "three": 3, "4": 4, "four": 4, "5": 5, "five": 5}
        for tok in low.split():
            if tok in mapping:
                return mapping[tok]
    return None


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
    cleaned = _WAKE_PREFIX_RE.sub("", cleaned).strip()
    if not cleaned:
        return StructuredQuery(intent="clarify", scope=mode), False

    low = cleaned.lower()

    # 0. Voice-first session, navigation, and replay commands (deterministic).
    if _SLEEP_RE.match(low):
        return StructuredQuery(intent="sleep_voice", scope=mode), False
    if re.match(r"^(?:repeat(?: that| it)?|say that again|what did you say|come again|read that again)$", low):
        return StructuredQuery(intent="repeat_last", scope=mode), False
    if re.match(r"^(?:save|bookmark|pin)(?: that| this| the line| this line)?$", low):
        return StructuredQuery(intent="save_line", scope=mode), False
    if re.match(r"^(?:read|show|list)(?: my)? saved(?: lines)?$|^what did i save$", low):
        return StructuredQuery(intent="read_saved", scope=mode), False
    if re.search(r"\b(?:switch to|use|turn on|enable|go to)\s+(?:full\s+)?archive(?:\s+mode)?\b", low):
        return StructuredQuery(intent="set_scope", scope="archive"), False
    if re.search(r"\b(?:switch to|use|turn on|enable|go back to|back to)\s+replay(?:\s+mode)?\b", low):
        return StructuredQuery(intent="set_scope", scope="replay"), False
    if re.search(r"\b(?:switch to|use|change voice to)\s+vidhita\b", low):
        return StructuredQuery(intent="set_voice", target_view="vidhita", scope=mode), False
    if re.search(r"\b(?:switch to|use|change voice to)\s+vikram\b", low):
        return StructuredQuery(intent="set_voice", target_view="vikram", scope=mode), False

    # UI view navigation (e.g., "take me to the scoreboard page" -> Page 3).
    if re.search(r"\b(?:scoreboard|replay desk|page (?:3|three)|the desk|match screen|show (?:me )?the screen|full screen|dashboard)\b", low) and not re.search(r"\b(?:vs\.?|versus|against|20\d{2})\b", low):
        return StructuredQuery(intent="navigate", target_view="desk", scope=mode), False
    if re.search(r"\b(?:open|show|take me to|view)\s+(?:the\s+)?scorecard\b", low):
        return StructuredQuery(intent="navigate", target_view="scorecard", scope=mode), False
    if re.search(r"\b(?:open|show|take me to|view)\s+(?:the\s+)?(?:evidence|proof|source matches)\b", low):
        return StructuredQuery(intent="navigate", target_view="evidence", scope=mode), False
    if re.search(r"\b(?:back to voice|voice mode|minimal mode|hide (?:the )?(?:screen|scoreboard)|close (?:the )?(?:screen|scoreboard)|voice stage)\b", low):
        return StructuredQuery(intent="navigate", target_view="voice", scope=mode), False
    if re.search(r"\b(?:open|show|take me to)\s+(?:match )?search\b|\b(?:pick another|switch|change|another|different)\s+match\b", low):
        return StructuredQuery(intent="navigate", target_view="search", scope=mode), False

    # Replay transport commands (checked before _FUTURE_RE so "next ball" works as step!).
    if _REPLAY_NEXT_RE.match(low):
        return StructuredQuery(intent="replay_control", replay_cmd="next", scope="current_match"), False
    if _REPLAY_PREV_RE.match(low):
        return StructuredQuery(intent="replay_control", replay_cmd="prev", scope="current_match"), False
    m_seek = _REPLAY_SEEK_RE.search(low)
    if m_seek:
        return StructuredQuery(intent="replay_control", replay_cmd="seek", notation=m_seek.group(1), scope="current_match"), False
    if re.match(r"^(?:please\s+)?(?:play|auto ?play|resume(?: replay)?|start replay)$", low):
        return StructuredQuery(intent="replay_control", replay_cmd="play", scope="current_match"), False
    if re.match(r"^(?:please\s+)?(?:pause|pause replay|stop replay|hold on)$", low):
        return StructuredQuery(intent="replay_control", replay_cmd="pause", scope="current_match"), False
    if re.match(r"^(?:please\s+)?(?:reset|start over|restart)(?: the)?(?: replay| match)?$", low):
        return StructuredQuery(intent="replay_control", replay_cmd="reset", scope="current_match"), False
    if re.match(r"^(?:where are we|what'?s the score|what is the score|current score|match status|match situation|give me the score)$", low):
        return StructuredQuery(intent="replay_control", replay_cmd="state", scope="current_match"), False

    # 1. Explicit repeat / "And now?"
    if _REPEAT_RE.match(low):
        if context and context.get("intent") in {"chase_history", "situation", "recent", "venue", "player_statistics", "head_to_head", "match_player", "team_history"}:
            return _merge_context(context), False
        return StructuredQuery(intent="chase_history", scope="replay"), False

    # 2. "Who did it?" / chase winners
    if is_winner_question(low):
        return StructuredQuery(intent="chase_winners", scope="replay"), False

    # 2b. Verbal provenance ("Which matches?" / "Prove it")
    if _EVIDENCE_RE.match(low):
        return StructuredQuery(intent="read_evidence", scope=mode), False

    # 3. Unsupported non-cricket questions
    if _UNSUPPORTED_RE.search(low):
        return StructuredQuery(intent="clarify", scope=mode), False

    # 4. Future / spoiler refusal (checked before player/stat heuristics, after chase_winners & replay step).
    if _FUTURE_RE.search(low):
        return StructuredQuery(intent="refuse_future", scope=mode), False

    # 4b. Pending match date/ordinal selection (when user was just read a list of matches).
    pending_matches = (context or {}).get("pending_matches") or []
    disc_probe, metric_probe = _extract_metric(cleaned)
    season_probe, _ = _extract_season(cleaned)
    teams_probe = _extract_two_teams(cleaned)
    if pending_matches and len(teams_probe) < 2 and (metric_probe is None or re.search(r"\b(?:game|match|one|date|played on)\b", low)):
        # Avoid hijacking "second innings" or "first ball".
        if not re.search(r"\b(?:innings|powerplay|middle|death|ball|over|runs?|wickets?|strike rate|average|economy)\b", low):
            date_q = _extract_date_query(cleaned, allow_bare_day=True)
            sel = _extract_ordinal(cleaned)
            v_sel, c_sel, _ = _extract_venue_city(cleaned)
            if sel is not None or date_q is not None:
                return StructuredQuery(intent="select_match", selection=sel, date_query=date_q, venue=v_sel, city=c_sel, scope="replay"), False
            if (v_sel or c_sel) and (_NAV_VERBS_RE.search(low) or re.search(r"\b(?:the .+ one|game|match|played)\b", low)):
                return StructuredQuery(intent="select_match", venue=v_sel, city=c_sel, scope="replay"), False

    # 4c. Match discovery ("take me to CSK vs KKR 2018", "load MI vs CSK 2019", "open KKR vs GT 2023")
    if _NAV_VERBS_RE.search(low) and (teams_probe or (season_probe and re.search(r"\b(?:match|game|chase|replay)\b", low))):
        v_fm, c_fm, _ = _extract_venue_city(cleaned)
        date_fm = _extract_date_query(cleaned, allow_bare_day=False)
        return (
            StructuredQuery(
                intent="find_matches",
                team1=teams_probe[0] if len(teams_probe) >= 1 else None,
                team2=teams_probe[1] if len(teams_probe) >= 2 else None,
                season=season_probe,
                venue=v_fm,
                city=c_fm,
                date_query=date_fm,
                scope="replay",
            ),
            False,
        )

    if re.fullmatch(r"(?:this )?(?:matchup|match up|talking point|give me a fact|insight)", low):
        return StructuredQuery(intent="matchup_context", scope="replay"), False

    # 5. Closing line / prior finish / chase history / last six
    if re.search(r"\b(?:closing line|wrap up|close it out|recap)\b", low):
        return StructuredQuery(intent="closing_line", scope="replay"), False
    if re.search(r"\b(?:how (?:did|was).*(?:finish|end|do it)|winning sequence|prior finish|final three balls)\b", low):
        return StructuredQuery(intent="prior_finish", scope="replay"), False
    if re.search(r"\b(?:won from|anyone.*won|ever won|from here|chase history|precedent|how often.*won|has this been done)\b", low):
        return StructuredQuery(intent="chase_history", scope="replay"), False
    if re.search(r"\b(?:last (?:six|6)(?: (?:balls|deliveries))?|momentum|recent)\b", low):
        return StructuredQuery(intent="recent", scope="current_match"), False

    # 6. Determine explicit scope override (check & strip replay phrases BEFORE current_match so
    #    "prior to this match" never triggers "this match"!).
    wants_replay = bool(_REPLAY_RE.search(low))
    low_without_replay = _REPLAY_RE.sub(" ", low)
    wants_archive = bool(_ARCHIVE_RE.search(low_without_replay))
    wants_current = bool(_CURRENT_MATCH_RE.search(low_without_replay)) and not wants_replay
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

    # 6b. Extended real Cricsheet intelligence (data gaps, matchup context, player comparison,
    #     nemesis/top batter vs bowler, fielding, player profiles, pressure stats, all-time records,
    #     single-team records, venue deep profile, season summaries/finals/points table, partnerships).
    ext_q = _parse_extended_intelligence(cleaned, low_without_replay, eff_scope, active_roster, pool)
    if ext_q is not None:
        return ext_q, False

    # 7. Extract independent filters cleanly (strip replay/archive/current markers first).
    work = _REPLAY_RE.sub(" ", cleaned)
    work = _ARCHIVE_RE.sub(" ", work)
    work = _CURRENT_MATCH_RE.sub(" ", work)
    season, work = _extract_season(work)
    phase, work = _extract_phase(work)
    innings, work = _extract_innings(work)
    opposition, work = _extract_opposition(work)
    venue, city, work = _extract_venue_city(work)
    work = re.sub(r"\s+", " ", work).strip()

    # 7b. Team-vs-team historical questions (any two franchises, or "these two teams" / "last meeting").
    active_pair_cue = bool(
        re.search(
            r"\b(?:head[\s-]to[\s-]head|their last meeting|last meeting|previous meeting|last time they played|"
            r"who leads|overall record|rivalry|between (?:these|the) two teams|between them)\b",
            low,
        )
    )
    is_two_team_query = len(teams_probe) == 2 and not re.search(r"\b(?:take me|load|open)\b", low)
    if is_two_team_query or (active_pair_cue and not teams_probe):
        # Ensure an explicit named player (e.g. "Dhoni runs in CSK vs KKR") stays in player_statistics.
        residual_for_player = work
        for alias in _TEAM_KEYS:
            residual_for_player = re.sub(r"\b" + re.escape(alias) + r"\b", " ", residual_for_player, flags=re.I)
        p_frag, has_p = _extract_player_from_text(residual_for_player, active_roster, pool)
        has_named_player = False
        if has_p and p_frag:
            # Guard against words like "scorer", "highest", "total", "record", "lead", "winner" being fuzzily matched.
            if not re.fullmatch(r"(?:most|highest|lowest|top|leading|best|last|previous|overall|head|meetings?|record|lead|leads|scorer|scorers|batter|batters|bowler|bowlers|taker|takers|winner|won|played|time|times|total|totals|score|scores|runs?|wickets?|matches?|games?|\s)+", p_frag):
                r_p = resolve_player(p_frag, active_roster=active_roster, historical_players=pool)
                has_named_player = r_p.status == "ok" and r_p.player_id is not None
        if not has_named_player:
            if re.search(r"\b(?:most sixes|top six|most 6s)\b", low):
                t_metric = "top_sixes"
            elif re.search(r"\b(?:best bowling|best figures|best spell)\b", low):
                t_metric = "best_bowling"
            elif re.search(r"\b(?:highest|biggest|largest)\s+(?:successful\s+)?chase\b", low):
                t_metric = "highest_chase"
            elif re.search(r"\b(?:most runs|top (?:run[\s-]?)?scorer|leading run|highest run)\b", low):
                t_metric = "top_batter"
            elif re.search(r"\b(?:most wickets|top (?:wicket[\s-]?)?(?:taker|bowler)|leading wicket)\b", low):
                t_metric = "top_bowler"
            elif re.search(r"\b(?:highest|biggest|largest)\s+(?:team\s+)?(?:score|total)\b", low):
                t_metric = "highest_score"
            elif re.search(r"\b(?:lowest|smallest)\s+(?:team\s+)?(?:score|total)\b", low):
                t_metric = "lowest_score"
            elif re.search(r"\b(?:last|previous|most recent)\s+(?:meeting|match|game|time)\b", low):
                t_metric = "last_meeting"
            else:
                t_metric = "summary"
            team_opp = opposition if (len(teams_probe) == 2 and re.search(r"\bfor\s+", low)) else None
            return (
                StructuredQuery(
                    intent="team_history",
                    team1=teams_probe[0] if len(teams_probe) == 2 else None,
                    team2=teams_probe[1] if len(teams_probe) == 2 else None,
                    opposition=team_opp,
                    metric=t_metric,
                    venue=venue,
                    city=city,
                    season=season,
                    scope="archive" if eff_scope == "archive" else "replay",
                ),
                False,
            )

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

        if wants_replay:
            target_scope: Scope = "replay"
            target_intent = "player_statistics"
        elif wants_current:
            target_scope = "current_match"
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
            # Multi-metric / general "performed" questions return a full summary (runs, balls, avg, SR, etc.)
            # instead of dropping requested stats like batting average!
            is_compound_bat = bool(
                re.search(
                    r"\b(?:average and strike rate|strike rate and average|runs and (?:strike rate|average)|"
                    r"historically performed|overall performance|performed against|perform against)\b",
                    low,
                )
            )
            is_compound_bowl = bool(
                re.search(r"\b(?:wickets and economy|economy and wickets|bowling average and economy)\b", low)
            )
            if eff_disc == "bowling" and is_compound_bowl:
                eff_metric = "summary"
            elif eff_disc != "bowling" and is_compound_bat:
                eff_metric = "summary"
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


def _clean_player_frag(raw: str) -> str:
    txt = _strip_possessive(raw)
    txt = re.sub(
        r"\b(?:how many|what(?:'s| is| are| was| were)?|who|has|have|had|did|does|do|"
        r"total|career|all[- ]time|ipl|in the ipl|in ipl|in finals?|in playoffs?|finals?|playoffs?|"
        r"catches|stumpings|run[- ]outs?|ducks?|not[- ]outs?|30\+|thirty[- ]plus|boundary percentage|"
        r"dot[- ]ball percentage|maidens?|four[- ]wicket hauls?|five[- ]wicket hauls?|4[- ]fers?|5[- ]fers?|"
        r"best season|debut(?: match| season)?|tell me about|profile|stats|statistics|"
        r"taken|took|bowled|scored|made|got|hit|ever|before today|prior to today|"
        r"before this match|prior to this match|in the archive|overall|super overs?|"
        r"final over|20th over|200\+ chases?|performed|perform|performance|record)\b",
        " ",
        txt,
        flags=re.I,
    )
    txt = re.sub(r"[^a-zA-Z.\s-]", " ", txt)
    return re.sub(r"\s+", " ", txt).strip()


def _parse_extended_intelligence(
    raw: str,
    low: str,
    eff_scope: Scope,
    active_roster: list[str],
    pool: list[str],
) -> StructuredQuery | None:
    """Route Sections 1-16 Cricsheet analytics questions cleanly before generic single-player fallback."""
    from .intelligence import _is_data_gap_question

    # 1. Honest Cricsheet data-gap guard (never hallucinate DOB, nationality, pitch report, etc.)
    gap_msg = _is_data_gap_question(raw)
    if gap_msg:
        return StructuredQuery(intent="data_gap", player=gap_msg, scope=eff_scope)

    scope_hist: Scope = "archive" if eff_scope == "archive" else "replay"
    season, work = _extract_season(raw)
    phase, work = _extract_phase(work)
    venue, city, work = _extract_venue_city(work)
    teams = _find_teams_in_order(raw)

    # 2. Automatic commentator matchup context / briefing (Section 16 standout!)
    if re.search(
        r"\b(?:interesting stat(?:istic)?s? about this matchup|about this matchup|matchup context|"
        r"matchup briefing|pre[- ]match briefing|commentator briefing|briefing|tell me about this matchup|"
        r"context for this matchup)\b",
        low,
    ):
        return StructuredQuery(intent="matchup_context", scope=scope_hist)

    # 3. Three consecutive sixes check (Section 2)
    m_consec = re.search(
        r"\b(?:has|did|ever)\s+(.+?)\s+(?:ever\s+)?(?:hit|smash(?:ed)?|struck)\s+(?:three|3)\s+consecutive\s+sixes\s+(?:against|off|vs\.?|versus)\s+(.+?)$",
        low,
    )
    if m_consec:
        return StructuredQuery(
            intent="matchup_leader",
            batter=m_consec.group(1).strip(),
            bowler=m_consec.group(2).strip(),
            aggregation="consecutive_sixes",
            scope=scope_hist,
        )

    # 4. Nemesis bowler ("Which bowler has dismissed Dhoni the most?")
    m_nem = re.search(
        r"\b(?:which|what)\s+bowler\s+(?:has\s+)?dismissed\s+(.+?)\s+(?:the\s+)?most\b",
        low,
    )
    if m_nem:
        return StructuredQuery(
            intent="matchup_leader",
            batter=_strip_possessive(m_nem.group(1).strip()),
            aggregation="nemesis_bowler",
            phase=phase,
            scope=scope_hist,
        )

    # 5. Top batter against bowler ("Which batter has scored the most runs against Bumrah?")
    m_top_bat = re.search(
        r"\b(?:which|what)\s+(?:batter|batsman)\s+(?:has\s+)?(?:scored|hit)\s+(?:the\s+)?most\s+(runs|sixes|fours)\s+(?:against|off|vs\.?)\s+(.+?)$",
        low,
    )
    if m_top_bat:
        return StructuredQuery(
            intent="matchup_leader",
            bowler=m_top_bat.group(2).strip(),
            metric=m_top_bat.group(1),
            aggregation="top_batter_vs",
            phase=phase,
            scope=scope_hist,
        )

    # 6. Player comparison ("Who has the better IPL strike rate, AB de Villiers or Glenn Maxwell?", "Compare Kohli and Rohit")
    if re.search(r"\b(?:better|higher|lower|more|compare)\b", low) and not teams:
        m_cmp = re.search(r"\bcompare\s+(.+?)\s+(?:and|vs\.?|versus|with|or)\s+(.+?)(?:\s+(?:runs|strike rate|average|sixes|fours|wickets|economy|hundreds|centuries|fifties))?$", raw, flags=re.I)
        if not m_cmp:
            m_cmp = re.search(r",\s*(.+?)\s+or\s+(.+?)$", raw, flags=re.I)
        if m_cmp:
            p1 = _clean_player_frag(m_cmp.group(1))
            p2 = _clean_player_frag(m_cmp.group(2))
            if p1 and p2:
                metric = "runs"
                for pat, mname in (
                    (r"\bstrike rate|\bsr\b", "strike_rate"),
                    (r"\beconomy|\becon\b", "economy"),
                    (r"\baverage|\bavg\b", "average"),
                    (r"\bwickets?\b", "wickets"),
                    (r"\bsixes\b|\b6s\b", "sixes"),
                    (r"\bfours\b|\b4s\b", "fours"),
                    (r"\bcenturies|\bhundreds|\b100s\b", "hundreds"),
                    (r"\bfifties|\b50s\b", "fifties"),
                    (r"\bboundary percentage\b", "boundary_pct"),
                ):
                    if re.search(pat, low):
                        metric = mname
                        break
                return StructuredQuery(
                    intent="compare_players",
                    batter=p1,
                    bowler=p2,
                    metric=metric,
                    scope=scope_hist,
                )

    # 7. Season summary / Orange Cap / Purple Cap / 2016 IPL final / points table
    if season is not None and not re.search(r"\b(?:take me|load|open|find)\b", low):
        if re.search(r"\borange cap\b", low):
            return StructuredQuery(intent="season_summary", season=season, metric="orange_cap", scope=scope_hist)
        if re.search(r"\bpurple cap\b|\bhighest wicket[- ]taker\b|\bmost wickets in\b", low):
            return StructuredQuery(intent="season_summary", season=season, metric="purple_cap", scope=scope_hist)
        if re.search(r"\bpoints table\b|\bstandings\b|\bleague[- ]stage record\b|\btopped the table\b|\bbest league\b", low):
            return StructuredQuery(intent="season_summary", season=season, metric="points_table", scope=scope_hist)
        if re.search(r"\bipl final\b|\bfinal match\b|\bfinal result\b", low) and not re.search(r"\b(?:played|stats?|how has|how did)\b", low):
            return StructuredQuery(intent="season_summary", season=season, metric="final_recall", scope=scope_hist)
        if re.search(r"\b(?:champion|won ipl|winner of ipl|season summary|summary of ipl)\b", low) and not teams:
            return StructuredQuery(intent="season_summary", season=season, metric="summary", scope=scope_hist)

    # 8. Partnership records (Section 7)
    if re.search(r"\bpartnership\b|\bscored the most runs together\b", low):
        if re.search(r"\b(?:this|their|current|present|our|the) partnership\b", low) or low == "partnership":
            return StructuredQuery(intent="partnership_record", scope="current_match", metric="current")
        if re.search(r"\bmost runs together\b|\bhighest pair\b", low):
            return StructuredQuery(intent="partnership_record", aggregation="most_runs_pair", scope=scope_hist)
        wk_map = {
            "opening": 1, "first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3,
            "fourth": 4, "4th": 4, "fifth": 5, "5th": 5, "sixth": 6, "6th": 6,
            "seventh": 7, "7th": 7, "eighth": 8, "8th": 8, "ninth": 9, "9th": 9, "tenth": 10, "10th": 10,
        }
        wk_no = None
        for word, num in wk_map.items():
            if re.search(rf"\b{word}(?:[- ]wicket)?\b", low):
                wk_no = num
                break
        return StructuredQuery(
            intent="partnership_record",
            metric="wicket_stand" if wk_no else "highest",
            season=season,
            innings=wk_no,
            team=teams[0] if len(teams) >= 1 else None,
            opposition=teams[1] if len(teams) >= 2 else None,
            scope=scope_hist,
        )

    # 9. Fielding stats (Section 1C)
    if re.search(r"\b(?:catch(?:es)?|stumpings?|run[- ]outs?|fielding)\b", low):
        metric = "stumpings" if "stumping" in low else ("run_outs" if "run out" in low or "run-out" in low else "catches")
        if re.search(r"\b(?:most|who has the most|record|leader)\b", low) and "how many" not in low:
            return StructuredQuery(intent="fielding_stats", metric=metric, scope=scope_hist)
        field_text = _CURRENT_MATCH_RE.sub("", work.lower())
        opposition, field_text = _extract_opposition(field_text)
        pf = _clean_player_frag(re.sub(r"\b(?:in|fielding|catch|stumping|by|for)\b", " ", field_text))
        if pf:
            return StructuredQuery(intent="fielding_stats", player=pf, metric=metric, scope=eff_scope,
                                   season=season, venue=venue, city=city, phase=phase, opposition=opposition)
        return StructuredQuery(intent="clarify", scope=eff_scope)

    # 10. Venue deep intelligence (Section 4)
    if (venue or city) and not teams:
        if re.search(r"\b(?:average first[- ]innings|avg first[- ]innings|average score)\b", low):
            return StructuredQuery(intent="venue_profile", venue=venue, city=city, metric="average_score", scope=scope_hist)
        if re.search(r"\bchased 200\b|\b200\+? chases?\b", low):
            return StructuredQuery(intent="venue_profile", venue=venue, city=city, metric="chases_200", scope=scope_hist)
        if re.search(r"\bbatting first\b|\bbat first\b|\bgenerally win\b", low):
            return StructuredQuery(intent="venue_profile", venue=venue, city=city, metric="bat_first", scope=scope_hist)
        if re.search(r"\bmost wickets\b|\bhighest wicket[- ]taker\b", low):
            return StructuredQuery(intent="venue_profile", venue=venue, city=city, metric="most_wickets", scope=scope_hist)
        if re.search(r"\bmost runs\b|\bhighest run[- ]scorer\b", low):
            return StructuredQuery(intent="venue_profile", venue=venue, city=city, metric="most_runs", scope=scope_hist)
        if re.search(r"\b(?:venue stats|stadium stats|ground stats|ground record|venue profile)\b", low):
            return StructuredQuery(intent="venue_profile", venue=venue, city=city, metric="summary", scope=scope_hist)

    # 11. Single-team overall records (Section 3)
    if len(teams) == 1:
        if re.search(r"\b(?:which team has won the most(?: matches| games)?|most wins) against\b", low):
            return StructuredQuery(intent="team_record", team=teams[0], aggregation="most_wins_against", scope=scope_hist)
        if re.search(r"\b(?:overall record|team record|win percentage|win rate|titles|runner[- ]up|how many titles|most 200)\b", low) and not re.search(r"\b(?:runs|wickets|strike rate|economy)\b", low):
            return StructuredQuery(intent="team_record", team=teams[0], scope=scope_hist)

    # 12. Pressure / situational stats (Section 12)
    sit = None
    if re.search(r"\bsuper overs?\b", low):
        sit = "super_over"
    elif re.search(r"\bipl finals?\b|\bin finals?\b", low):
        sit = "finals"
    elif re.search(r"\bplayoffs?\b", low):
        sit = "playoffs"
    elif re.search(r"\bfinal over\b|\b20th over\b", low):
        sit = "final_over"
    elif re.search(r"\b200\+ chases?\b", low):
        sit = "chases_200"
    elif re.search(r"\brequired (?:run )?rate (?:is |over |above )?12\b|\brrr (?:> ?|over |above )?12\b", low):
        sit = "rrr_12"
    if sit:
        pf = _clean_player_frag(work)
        return StructuredQuery(intent="pressure_stat", player=pf or None, aggregation=sit, scope=scope_hist)

    # 13. Extended player profile & specialized metrics (ducks, not outs, 30+, boundary %, maidens, 4-fer, 5-fer, debut, best season)
    prof_metric = None
    prof_disc: Discipline | None = None
    for pat, mname, disc in (
        (r"\bducks?\b", "ducks", "batting"),
        (r"\bnot[- ]outs?\b", "not_outs", "batting"),
        (r"\b30\+|thirty[- ]plus\b", "thirty_plus", "batting"),
        (r"\bboundary percentage\b", "boundary_pct", "batting"),
        (r"\bdot[- ]ball percentage\b", "dot_pct", "bowling" if "bowl" in low else "batting"),
        (r"\bmaidens?\b", "maidens", "bowling"),
        (r"\b(?:four[- ]wicket hauls?|4[- ]fers?)\b", "four_fers", "bowling"),
        (r"\b(?:five[- ]wicket hauls?|5[- ]fers?)\b", "five_fers", "bowling"),
        (r"\bbest season\b", "best_season", "batting"),
        (r"\bdebut(?: match| season)?\b", "debut", None),
        (r"\bipl career\b|\bcareer profile\b|\btell me about\b", "profile", None),
    ):
        if re.search(pat, low):
            prof_metric = mname
            prof_disc = disc
            break
    if prof_metric and not re.search(r"\b(?:most|record|who has the most)\b", low) and not teams:
        pf = _clean_player_frag(work)
        if pf:
            res_p = resolve_player(pf, active_roster=active_roster, historical_players=pool)
            if res_p.status in {"ok", "clarify"}:
                return StructuredQuery(
                    intent="player_profile",
                    player=pf,
                    metric=prof_metric,
                    discipline=prof_disc,
                    scope=scope_hist,
                )

    # 14. All-time / pre-match IPL records & over records (Section 8 & 9)
    record_specs: list[tuple[str, str]] = [
        (r"\bfastest century\b|\bfastest 100\b", "fastest_century"),
        (r"\bfastest (?:half[- ]century|fifty|50)\b", "fastest_fifty"),
        (r"\bmost consecutive (?:50\+|fifties|half[- ]centuries)\b", "most_consecutive_fifties"),
        (r"\bmost runs in a (?:single )?season\b", "most_runs_season"),
        (r"\bmost sixes in a (?:single )?season\b", "most_sixes_season"),
        (r"\bmost wickets in a (?:single )?season\b", "most_wickets_season"),
        (r"\bmost expensive over\b|\bmost runs in (?:a single|an) over\b", "most_expensive_over"),
        (r"\bmost wickets in (?:a single|an) over\b", "most_wickets_over"),
        (r"\bmost powerplay wickets\b", "most_powerplay_wickets"),
        (r"\bmost death[- ]over wickets\b", "most_death_wickets"),
        (r"\bmost (?:four[- ]wicket hauls?|4[- ]fers?)\b", "most_four_fers"),
        (r"\bmost (?:five[- ]wicket hauls?|5[- ]fers?)\b", "most_five_fers"),
        (r"\bmost maidens?\b|\bmost maiden overs?\b", "most_maidens"),
        (r"\bmost dot balls?\b", "most_dots"),
        (r"\bbest economy\b", "best_economy"),
        (r"\bbest bowling(?: figures)?\b", "best_figures"),
        (r"\bhighest strike rate\b", "highest_sr"),
        (r"\bhighest (?:individual )?score\b", "highest_score"),
        (r"\bmost centuries\b|\bmost 100s\b", "most_centuries"),
        (r"\bmost (?:half[- ]centuries|fifties|50s)\b", "most_fifties"),
        (r"\bmost sixes\b|\bmost 6s\b", "most_sixes"),
        (r"\bmost fours\b|\bmost 4s\b", "most_fours"),
        (r"\bmost runs\b", "most_runs"),
        (r"\bmost wickets\b", "most_wickets"),
        (r"\bhighest (?:team )?total\b", "highest_total"),
        (r"\blowest (?:team )?total\b", "lowest_total"),
        (r"\bhighest (?:successful )?(?:run )?chase\b", "highest_chase"),
        (r"\blowest (?:successful )?defen[cs]e\b", "lowest_defence"),
        (r"\bbiggest (?:win|victory) by runs\b", "biggest_win_runs"),
        (r"\bbiggest (?:win|victory) by wickets\b", "biggest_win_wickets"),
        (r"\bmost (?:ipl )?titles\b", "most_titles"),
    ]
    if not teams and not venue and not city and season is None:
        has_record_cue = bool(re.search(r"\b(?:ipl|history|historical|all[- ]time|ever|record|fastest|most expensive|biggest|lowest|highest (?:team|individual|strike|successful)|most (?:centuries|fifties|maidens|titles|dot balls|powerplay|death|four|five|consecutive|runs in a|sixes in a|wickets in a))\b", low))
        if has_record_cue:
            for pat, rname in record_specs:
                if re.search(pat, low):
                    return StructuredQuery(intent="ipl_record", metric=rname, scope=scope_hist)

    return None
