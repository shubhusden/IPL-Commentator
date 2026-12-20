"""Roster-aware deterministic player name and alias resolution."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

# Well-known spoken full names / nicknames -> Cricsheet identifier.
# Only used when Cricsheet stores initials that hide the spoken first name.
SPOKEN_ALIASES: dict[str, str] = {
    "rinku": "RK Singh",
    "rinku singh": "RK Singh",
    "dayal": "Yash Dayal",
    "yash dayal": "Yash Dayal",
    "dhoni": "MS Dhoni",
    "ms dhoni": "MS Dhoni",
    "msd": "MS Dhoni",
    "mahendra singh dhoni": "MS Dhoni",
    "kohli": "V Kohli",
    "virat": "V Kohli",
    "virat kohli": "V Kohli",
    "rohit": "RG Sharma",
    "rohit sharma": "RG Sharma",
    "bumrah": "JJ Bumrah",
    "jasprit bumrah": "JJ Bumrah",
    "hardik": "HH Pandya",
    "hardik pandya": "HH Pandya",
    "krunal": "KH Pandya",
    "krunal pandya": "KH Pandya",
    "suryakumar": "SA Yadav",
    "suryakumar yadav": "SA Yadav",
    "sky": "SA Yadav",
    "umesh": "UT Yadav",
    "umesh yadav": "UT Yadav",
    "jadeja": "RA Jadeja",
    "ravindra jadeja": "RA Jadeja",
    "gill": "Shubman Gill",
    "shubman gill": "Shubman Gill",
    "tewatia": "R Tewatia",
    "rahul tewatia": "R Tewatia",
    "rashid": "Rashid Khan",
    "rashid khan": "Rashid Khan",
    "shami": "Mohammed Shami",
    "mohammed shami": "Mohammed Shami",
    "siraj": "Mohammed Siraj",
    "mohammed siraj": "Mohammed Siraj",
    "narine": "SP Narine",
    "sunil narine": "SP Narine",
    "russell": "AD Russell",
    "dre russ": "AD Russell",
    "andre russell": "AD Russell",
    "shardul": "SN Thakur",
    "shardul thakur": "SN Thakur",
    "marco jansen": "M Jansen",
    "jansen": "M Jansen",
    "natarajan": "T Natarajan",
    "t natarajan": "T Natarajan",
    "nitish rana": "N Rana",
    "rana": "N Rana",
    "varun chakravarthy": "VG Chakravarthy",
    "chakravarthy": "VG Chakravarthy",
    "chahal": "YS Chahal",
    "yuzvendra chahal": "YS Chahal",
    "ashwin": "R Ashwin",
    "ravichandran ashwin": "R Ashwin",
    "bhuvneshwar": "B Kumar",
    "bhuvneshwar kumar": "B Kumar",
    "bhuvi": "B Kumar",
    "axar": "AR Patel",
    "axar patel": "AR Patel",
    "kl rahul": "KL Rahul",
    "pant": "RR Pant",
    "rishabh pant": "RR Pant",
    "samson": "SV Samson",
    "sanju samson": "SV Samson",
    "shreyas iyer": "SS Iyer",
    "venkatesh iyer": "VR Iyer",
    "harshal": "HV Patel",
    "harshal patel": "HV Patel",
}

TEAM_SHORT_NAMES: dict[str, str] = {
    "Chennai Super Kings": "Chennai",
    "Deccan Chargers": "Deccan",
    "Delhi Capitals": "Delhi",
    "Delhi Daredevils": "Delhi",
    "Gujarat Lions": "Gujarat Lions",
    "Gujarat Titans": "Gujarat",
    "Kings XI Punjab": "Punjab",
    "Kochi Tuskers Kerala": "Kochi",
    "Kolkata Knight Riders": "Kolkata",
    "Lucknow Super Giants": "Lucknow",
    "Mumbai Indians": "Mumbai",
    "Pune Warriors": "Pune Warriors",
    "Punjab Kings": "Punjab",
    "Rajasthan Royals": "Rajasthan",
    "Rising Pune Supergiant": "Pune",
    "Rising Pune Supergiants": "Pune",
    "Royal Challengers Bangalore": "Bengaluru",
    "Royal Challengers Bengaluru": "Bengaluru",
    "Sunrisers Hyderabad": "Hyderabad",
}

PLAYER_SPOKEN_NAMES: dict[str, str] = {
    "RK Singh": "Rinku",
    "MS Dhoni": "Dhoni",
    "Yash Dayal": "Dayal",
    "V Kohli": "Kohli",
    "RG Sharma": "Rohit",
    "JJ Bumrah": "Bumrah",
    "UT Yadav": "Umesh Yadav",
    "R Tewatia": "Tewatia",
    "Rashid Khan": "Rashid Khan",
    "AB de Villiers": "de Villiers",
}


@dataclass(frozen=True)
class ResolutionResult:
    status: Literal["ok", "clarify", "no_data"]
    player_id: str | None = None
    candidates: list[str] = field(default_factory=list)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", text.lower())).strip()


def _strip_disambiguator(name: str) -> str:
    return re.sub(r"\s*\(\d+\)\s*$", "", name).strip()


def short_team_name(team: str) -> str:
    return TEAM_SHORT_NAMES.get(team, team)


def spoken_player_name(player_id: str) -> str:
    if player_id in PLAYER_SPOKEN_NAMES:
        return PLAYER_SPOKEN_NAMES[player_id]
    cleaned = _strip_disambiguator(player_id)
    parts = cleaned.split()
    return parts[-1] if parts else cleaned


def _match_against_pool(query_norm: str, pool: list[str]) -> list[str]:
    if not query_norm or not pool:
        return []

    # 1. Exact normalized match
    exact = [p for p in pool if _norm(_strip_disambiguator(p)) == query_norm]
    if exact:
        return sorted(set(exact))

    # A nickname must not silently win over two matching surnames.
    surnames = [p for p in pool if _norm(_strip_disambiguator(p)).endswith(" " + query_norm)]
    if len(surnames) > 1:
        return sorted(set(surnames))

    # 2. Spoken alias hit (if target is present in pool)
    alias_target = SPOKEN_ALIASES.get(query_norm)
    if alias_target and alias_target in pool:
        return [alias_target]

    q_tokens = query_norm.split()

    # 3. Initial + surname match: "virat kohli" -> "V Kohli", "ravindra jadeja" -> "RA Jadeja"
    if len(q_tokens) >= 2:
        q_first, q_last = q_tokens[0], q_tokens[-1]
        init_matches: list[str] = []
        for candidate in pool:
            c_tokens = _norm(_strip_disambiguator(candidate)).split()
            if len(c_tokens) >= 2 and c_tokens[-1] == q_last:
                c_first = c_tokens[0]
                if c_first == q_first or c_first == q_first[:1]:
                    init_matches.append(candidate)
        if init_matches:
            return sorted(set(init_matches))

    # 4. Exact surname or whole-token match
    token_matches: list[str] = []
    for candidate in pool:
        c_tokens = _norm(_strip_disambiguator(candidate)).split()
        if not c_tokens:
            continue
        if len(q_tokens) == 1 and q_tokens[0] == c_tokens[-1]:
            token_matches.append(candidate)
        elif len(q_tokens) == 1 and q_tokens[0] in c_tokens:
            token_matches.append(candidate)
        elif all(tok in c_tokens for tok in q_tokens):
            token_matches.append(candidate)
    if token_matches:
        return sorted(set(token_matches))

    return []


def resolve_player(
    query: str | None,
    *,
    active_roster: list[str],
    historical_players: list[str],
) -> ResolutionResult:
    """Resolve a spoken name using the active match roster first, then pre-cutoff players."""
    if not query or not query.strip():
        return ResolutionResult(status="clarify", candidates=[])

    q_norm = _norm(query)
    if not q_norm:
        return ResolutionResult(status="clarify", candidates=[])

    # Check active roster first (scoped context prevents false global ambiguity like "Yadav").
    roster_matches = _match_against_pool(q_norm, active_roster)
    if len(roster_matches) == 1:
        return ResolutionResult(status="ok", player_id=roster_matches[0])
    if len(roster_matches) > 1:
        return ResolutionResult(status="clarify", candidates=roster_matches[:4])

    # Fallback to players seen strictly before the replay date.
    hist_matches = _match_against_pool(q_norm, historical_players)
    if len(hist_matches) == 1:
        return ResolutionResult(status="ok", player_id=hist_matches[0])
    if len(hist_matches) > 1:
        return ResolutionResult(status="clarify", candidates=hist_matches[:4])

    return ResolutionResult(status="no_data")
