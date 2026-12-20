"""End-to-end tests for Vikram voice-first mode and CSK vs KKR historical analytics."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from stats.api import create_app


@pytest.fixture(scope="module")
def client():
    app = create_app(default_match_id=1359487, default_notation="19.1")
    with TestClient(app) as tc:
        yield tc


def _turn(client: TestClient, text: str, **extra):
    res = client.post("/voice/turn", json={"turnId": f"v-{text[:12]}", "text": text, **extra})
    assert res.status_code == 200, res.text
    return res.json()


def test_vikram_full_csk_kkr_2018_voice_flow(client):
    # 1. Wake word
    wake = _turn(client, "Hello Vikram")
    assert wake["action"] == "wake"
    assert wake["awake"] is True
    assert wake["spoken"] == "Hi there! Which match should I take you to?"

    # 2. Ask for CSK vs KKR 2018 -> lists both matches without outcomes
    found = _turn(client, "take me to CSK vs KKR 2018", awake=True)
    assert found["action"] == "list_matches"
    assert len(found["pendingMatches"]) == 2
    assert [m["matchId"] for m in found["pendingMatches"]] == [1136565, 1136593]
    assert "April 10" in found["spoken"]
    assert "May 3" in found["spoken"]
    assert "won by" not in found["spoken"].lower()

    # 3. Pick date -> loads #1136565 at last two overs (18.0)
    pending_ids = [m["matchId"] for m in found["pendingMatches"]]
    loaded = _turn(
        client,
        "take me to the game played on April 10th",
        awake=True,
        pendingMatchIds=pending_ids,
    )
    assert loaded["action"] == "load_match"
    assert loaded["matchChanged"] is True
    assert loaded["activeMatchId"] == 1136565
    assert loaded["oversNotation"] == "18.0"
    assert "176 for 4" in loaded["spoken"]
    assert "27 off 12" in loaded["spoken"]

    # 4. Dhoni strike rate vs KKR prior to this match (must NOT return current-match 89.3!)
    sr = _turn(client, "what's the strike rate dhoni has against kkr prior to this match?", awake=True)
    assert sr["status"] == "ok"
    assert "136.3" in sr["spoken"]
    assert "387" in sr["spoken"]
    assert "284" in sr["spoken"]
    assert len(sr["sourceMatchIds"]) == 17
    assert 1136565 not in sr["sourceMatchIds"]
    assert "89.3" not in sr["spoken"]

    # 5. Follow-up & team/rivalry historical questions strictly before 2018-04-10
    raina = _turn(client, "how many runs has raina scored against kkr before today?", awake=True)
    assert raina["status"] == "ok"
    assert "701" in raina["spoken"]

    narine = _turn(client, "narine economy against csk prior to this match", awake=True)
    assert narine["status"] == "ok"
    assert "6.43" in narine["spoken"]

    h2h = _turn(client, "csk vs kkr head to head before this match", awake=True)
    assert h2h["status"] == "ok"
    assert "16 meetings" in h2h["spoken"]
    assert "Chennai lead Kolkata 10 to 6" in h2h["spoken"]

    top_runs = _turn(client, "who has the most runs between csk and kkr before today?", awake=True)
    assert top_runs["status"] == "ok"
    assert "Raina" in top_runs["spoken"] and "482" in top_runs["spoken"]

    kkr_wkts = _turn(client, "who took the most wickets for kkr against csk?", awake=True)
    assert kkr_wkts["status"] == "ok"
    assert "Narine" in kkr_wkts["spoken"] and "6" in kkr_wkts["spoken"] and "wicket" in kkr_wkts["spoken"].lower()

    best_bowl = _turn(client, "best bowling in csk vs kkr", awake=True)
    assert best_bowl["status"] == "ok"
    assert "Chennai" in best_bowl["spoken"] and "Kolkata" in best_bowl["spoken"]

    # 6. Sources & repeat
    src = _turn(client, "sources", awake=True, lastSources=best_bowl["sourceMatchIds"])
    assert src["action"] == "sources"
    assert len(best_bowl["sourceMatchIds"]) >= 1
    assert f"{len(best_bowl['sourceMatchIds'])} match" in src["spoken"]

    rep = _turn(client, "repeat", awake=True, lastSpoken=best_bowl["spoken"])
    assert rep["action"] == "repeat"
    assert rep["spoken"] == best_bowl["spoken"]

    # 7. Eyes-free ball stepping (Next / Prev)
    nxt = _turn(client, "next ball", awake=True)
    assert nxt["action"] == "step_ball"
    assert nxt["oversNotation"] == "18.1"

    prv = _turn(client, "previous ball", awake=True)
    assert prv["action"] == "step_ball"
    assert prv["oversNotation"] == "18.0"

    # 8. Future/spoiler probe must be refused while live
    spoiler = _turn(client, "who wins this match?", awake=True)
    assert spoiler["status"] in {"clarify", "no_data", "error"}
    assert "won by" not in spoiler["spoken"].lower()
    assert spoiler["sourceMatchIds"] == []


def test_vikram_one_shot_wake_and_sleep_and_stop(client):
    combo = _turn(client, "Hello Vikram, take me to CSK vs KKR 2018")
    assert combo["action"] == "list_matches"
    assert combo["awake"] is True
    assert len(combo["pendingMatches"]) == 2

    stopped = _turn(client, "stop", awake=True)
    assert stopped["action"] == "stop"

    asleep = _turn(client, "go to sleep", awake=True)
    assert asleep["action"] == "sleep"
    assert asleep["awake"] is False


def test_vikram_fuzzy_wake_and_speech_status(client):
    for heard in ("hello vicram", "hi, bikram", "hey wikram"):
        res = _turn(client, heard)
        assert res["action"] == "wake", heard
        assert res["awake"] is True

    status = client.get("/speech/status")
    assert status.status_code == 200
    body = status.json()
    assert "sttConfigured" in body
    assert "vikramConfigured" in body
    assert "configured" in body

    # Without ELEVENLABS_API_KEY configured, /speech/transcribe enforces same-origin & fails cleanly (503).
    bad_origin = client.post("/speech/transcribe", content=b"1234", headers={"Content-Type": "audio/webm"})
    assert bad_origin.status_code == 403
