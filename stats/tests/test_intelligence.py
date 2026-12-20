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
    assert fld["status"] == "ok" and "catches" in fld["spoken"]
    assert "runOuts" in fld["stats"]["details"]["fielding"]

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


def test_eyes_free_replay_evidence_and_cues(client):
    import csv
    from pathlib import Path

    def turn(text, **extra):
        result = client.post("/voice/turn", json={"turnId":"test", "awake":True, "text":text, **extra})
        assert result.status_code == 200, result.text
        return result.json()

    catches, scorer = [], []
    with (Path(__file__).parents[2] / "data/deliveries.csv").open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row["date"] >= "2023-04-09" or int(row["innings"]) > 2:
                continue
            if row["wicket_type"] == "caught" and row["fielder"] == "MS Dhoni":
                catches.append(int(row["match_id"]))
            if row["season"] == "2017" and row["batter"] == "DA Warner":
                scorer.append((int(row["match_id"]), int(row["runs_off_bat"])))

    result = turn("How many catches has Dhoni taken?")
    assert f"{len(catches)} catches" in result["spoken"]
    assert set(result["sourceMatchIds"]) == set(catches)
    orange = turn("Who won the Orange Cap in 2017?")
    assert "Warner" in orange["spoken"] and str(sum(r for _, r in scorer)) in orange["spoken"]
    assert set(orange["sourceMatchIds"]) == {mid for mid, _ in scorer}
    assert turn("Who won the Orange Cap in 2023?")["status"] == "no_data"
    assert turn("Which Indian player has scored the most IPL centuries?")["status"] == "no_data"
    stand = turn("How many runs has this partnership scored?")
    assert "22 runs" in stand["spoken"] and stand["sourceMatchIds"] == [1359487]
    assert "cue" not in turn("next ball")
    assert "28 runs" in turn("current partnership")["spoken"]
    step = turn("next ball", autoCues=True)
    assert step["cue"] in step["spoken"]
    assert 981005 in step["sourceMatchIds"]
    assert "34 runs" in turn("their partnership")["spoken"]
    assert turn("go to over 19.1")["oversNotation"] == "19.1"
    assert "22 runs" in turn("partnership")["spoken"]
    assert turn("go to over 25.1")["status"] == "clarify"
    assert turn("read the scoreboard")["action"] == "score"
    assert turn("who won this game?")["status"] != "ok"
