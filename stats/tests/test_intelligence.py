"""Comprehensive tests for extended real Cricsheet IPL intelligence (Sections 1-16)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from stats.api import create_app


@pytest.fixture(scope="module")
def client():
    app = create_app(default_match_id=1359487, default_notation="19.1")
    with TestClient(app) as tc:
        yield tc


def _ask(client: TestClient, text: str, *, mode: str = "archive"):
    res = client.post(
        "/voice/turn",
        json={"turnId": f"intel-{hash(text) % 10000}", "text": text, "mode": mode, "awake": True},
    )
    assert res.status_code == 200, res.text
    return res.json()


def test_player_comparison_and_extended_profile_and_fielding(client):
    # Section 1: comparison
    cmp = _ask(client, "Who has the better IPL strike rate, AB de Villiers or Glenn Maxwell?")
    assert cmp["status"] == "ok", cmp
    assert "Villiers" in cmp["spoken"] and "Maxwell" in cmp["spoken"]

    # Section 1A/B/D: full player profile
    prof = _ask(client, "Tell me about MS Dhoni's IPL career")
    assert prof["status"] == "ok", prof
    assert "matches" in prof["spoken"] and "runs" in prof["spoken"] and "catches" in prof["spoken"]

    ducks = _ask(client, "How many ducks has Virat Kohli got in the IPL?")
    assert ducks["status"] == "ok" and "duck" in ducks["spoken"]

    not_outs = _ask(client, "MS Dhoni not outs")
    assert not_outs["status"] == "ok" and "not-out" in not_outs["spoken"]

    b_pct = _ask(client, "Andre Russell boundary percentage")
    assert b_pct["status"] == "ok" and "%" in b_pct["spoken"]

    maidens = _ask(client, "Jasprit Bumrah maidens")
    assert maidens["status"] == "ok" and "maiden" in maidens["spoken"]

    # Section 1C: fielding stats
    fld = _ask(client, "How many catches has Ravindra Jadeja taken?")
    assert fld["status"] == "ok" and "catches" in fld["spoken"] and "run-outs" in fld["spoken"]

    stump = _ask(client, "Most stumpings in IPL history")
    assert stump["status"] == "ok" and "Dhoni" in stump["spoken"]


def test_matchup_leaders_and_consecutive_sixes(client):
    # Section 2: nemesis bowler & top batter vs bowler & consecutive sixes
    nem = _ask(client, "Which bowler has dismissed Dhoni the most?")
    assert nem["status"] == "ok" and "dismissed" in nem["spoken"] and "time" in nem["spoken"]

    top_vs = _ask(client, "Which batter has scored the most runs against Bumrah?")
    assert top_vs["status"] == "ok" and "runs against" in top_vs["spoken"]

    ambig = _ask(client, "Has Kohli ever hit three consecutive sixes against Bumrah?")
    assert ambig["status"] == "clarify" and "T Kohli" in ambig["spoken"]

    sixes = _ask(client, "Has Virat Kohli ever hit three consecutive sixes against Bumrah?")
    assert sixes["status"] == "ok" and ("Yes." in sixes["spoken"] or "No." in sixes["spoken"])


def test_team_records_and_venue_profile_and_seasons(client):
    # Section 3: single-team record + most wins against
    csk = _ask(client, "CSK overall record")
    assert csk["status"] == "ok" and "win rate" in csk["spoken"] and "title" in csk["spoken"]

    vs_rr = _ask(client, "Which team has won the most matches against Rajasthan Royals?")
    assert vs_rr["status"] == "ok" and "won the most matches against Rajasthan" in vs_rr["spoken"]

    # Section 4: venue intelligence
    avg_ch = _ask(client, "What's the average first-innings score at Chinnaswamy?")
    assert avg_ch["status"] == "ok" and "average first-innings IPL score" in avg_ch["spoken"]

    c200 = _ask(client, "How many times has a team successfully chased 200 at Wankhede?")
    assert c200["status"] == "ok" and "200+" in c200["spoken"]

    bf = _ask(client, "Do teams batting first generally win at Chepauk?")
    assert bf["status"] == "ok" and "batting first" in bf["spoken"] and "chasing" in bf["spoken"]

    wkts_eg = _ask(client, "Which bowler has taken the most wickets at Eden Gardens?")
    assert wkts_eg["status"] == "ok" and "wickets at Eden Gardens" in wkts_eg["spoken"]

    # Section 5 & 6: season summaries, Orange/Purple Cap, points table, 2016 final recall
    orange = _ask(client, "Who won the Orange Cap in 2016?")
    assert orange["status"] == "ok" and "Kohli" in orange["spoken"] and "973" in orange["spoken"]

    purple = _ask(client, "Who was the highest wicket-taker in 2013?")
    assert purple["status"] == "ok" and "wickets" in purple["spoken"]

    pts = _ask(client, "Which team had the best league-stage record in 2020?")
    assert pts["status"] == "ok" and "topped the league stage" in pts["spoken"] and "NRR" in pts["spoken"]

    fin = _ask(client, "Tell me about the 2016 IPL final")
    assert fin["status"] == "ok" and "2016-05-29" in fin["spoken"] and "Hyderabad" in fin["spoken"]


def test_partnerships_records_pressure_and_honest_data_gaps(client):
    # Section 7: partnerships
    open_p = _ask(client, "What's the highest opening partnership in IPL history?")
    assert open_p["status"] == "ok" and "opening partnership" in open_p["spoken"]

    pair = _ask(client, "Which pair has scored the most runs together in IPL?")
    assert pair["status"] == "ok" and "runs together" in pair["spoken"]

    # Section 8 & 9: all-time & over records
    for q, needle in [
        ("Most runs in IPL history", "runs"),
        ("Highest individual score in IPL", "off"),
        ("Fastest century in IPL", "balls"),
        ("Fastest fifty in IPL", "balls"),
        ("Most wickets in IPL history", "wickets"),
        ("Most expensive over in IPL history", "cost"),
        ("Highest team total in IPL", "team total"),
        ("Lowest team total in IPL", "lowest completed"),
        ("Highest successful chase in IPL", "run chase"),
        ("Most IPL titles", "title"),
    ]:
        r = _ask(client, q)
        assert r["status"] == "ok" and needle in r["spoken"], (q, r)

    # Section 12: pressure stats
    hp_fin = _ask(client, "How has Hardik Pandya performed in IPL finals?")
    assert hp_fin["status"] == "ok" and "in IPL finals" in hp_fin["spoken"]

    so = _ask(client, "Super Over record")
    assert so["status"] == "ok" and "Super Overs" in so["spoken"]

    # Honest data-gap refusal (ZERO hallucinated metadata!)
    for q in [
        "What is Virat Kohli's date of birth?",
        "What is Wankhede boundary dimension?",
        "Who was the umpire in the 2016 IPL final?",
    ]:
        gap = _ask(client, q)
        assert gap["status"] == "no_data" and "Cricsheet" in gap["spoken"], (q, gap)


def test_matchup_context_briefing_and_replay_no_leakage(client):
    # Replay mode strictly before 2023-04-09 (active default #1359487)
    ctx = _ask(client, "Any interesting statistics about this matchup?", mode="replay")
    assert ctx["status"] == "ok", ctx
    assert ctx["spoken"].startswith("Before this match,")
    assert 1359487 not in ctx["sourceMatchIds"]

    # Future season blocked in replay mode!
    fut = _ask(client, "Who won the Orange Cap in 2025?", mode="replay")
    assert fut["status"] == "no_data" and "Archive" in fut["spoken"]

    # Pre-match Playing XI briefing endpoint (Section 13 + 16)
    brief = client.get("/replay/briefing")
    assert brief.status_code == 200, brief.text
    b = brief.json()
    assert b["matchId"] == 1359487
    assert b["cutoffStrictBefore"] == "2023-04-09"
    assert len(b["playingXI"]) == 2
    assert b["activeMatchup"]["striker"] and b["activeMatchup"]["bowler"]
    assert 1359487 not in b["activeMatchup"]["sourceMatchIds"]
    assert b["attribution"] == "Data from cricsheet.org"


def test_lsg_vs_mi_five_questions_and_large_sources_payload(client):
    # All 5 LSG vs MI + Rohit Sharma questions in Full Archive mode
    q1 = _ask(client, "What's the overall head-to-head record between Lucknow Super Giants and Mumbai Indians in IPL history?", mode="archive")
    assert q1["status"] == "ok" and "Lucknow lead Mumbai 6 to 3" in q1["spoken"] and "9 meetings" in q1["spoken"]

    q2 = _ask(client, "Who has scored the most runs in LSG vs MI encounters, and how many runs have they scored?", mode="archive")
    assert q2["status"] == "ok" and "KL Rahul" in q2["spoken"] and "289" in q2["spoken"]

    q3 = _ask(client, "Which bowler has taken the most wickets in matches between LSG and MI?", mode="archive")
    assert q3["status"] == "ok" and "Ravi Bishnoi" in q3["spoken"] and "8 wickets" in q3["spoken"]

    q4 = _ask(client, "What's the highest team total recorded in an LSG vs MI match?", mode="archive")
    assert q4["status"] == "ok" and "229 for 4" in q4["spoken"]
    assert len(q4["sourceMatchIds"]) == len(set(q4["sourceMatchIds"]))  # no duplicate IDs

    # Compound multi-metric question returns BOTH batting average AND strike rate!
    q5 = _ask(client, "How has Rohit Sharma historically performed against Lucknow Super Giants, and what's his batting average and strike rate against them?", mode="archive")
    assert q5["status"] == "ok"
    assert "261" in q5["spoken"] and "165" in q5["spoken"]
    assert "avg" in q5["spoken"] and "SR 158.2" in q5["spoken"]

    # Spoken spaced acronyms ("L S G vs M I") & Supergiants spelling variant
    spaced = _ask(client, "most wickets between L S G and M I", mode="archive")
    assert spaced["status"] == "ok" and "Ravi Bishnoi" in spaced["spoken"]

    # Voice mode switching & large lastSources (>200) must NOT return HTTP 422!
    sw = _ask(client, "switch to archive", mode="replay")
    assert sw["action"] == "set_scope" and sw["mode"] == "archive"
    res_big = client.post(
        "/voice/turn",
        json={
            "turnId": "big-src",
            "text": "Who has scored the most runs in LSG vs MI encounters?",
            "mode": "archive",
            "awake": True,
            "lastSpoken": "x" * 1200,
            "lastSources": list(range(1, 300)),
        },
    )
    assert res_big.status_code == 200, res_big.text

    # Replay mode keeps strict cutoff AND discloses cutoff cleanly when asked "in IPL history"
    rep = _ask(client, "What's the overall head-to-head record between Lucknow Super Giants and Mumbai Indians in IPL history?", mode="replay")
    assert rep["status"] == "ok" and "2 to 0" in rep["spoken"] and "switch to archive" in rep["spoken"]
