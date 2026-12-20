"""Contract and endpoint tests for Third Mic Phase 2 (stats/api.py)."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from speech import service as speech
from stats.api import create_app


@pytest.fixture(scope="module")
def client():
    app = create_app(default_match_id=1359487, default_notation="19.1")
    with TestClient(app) as tc:
        yield tc


def test_health_and_featured_matches_no_leakage(client):
    h = client.get("/health")
    assert h.status_code == 200
    body = h.json()
    assert body["status"] == "ok"
    assert body["dataLoaded"] is True
    assert body["matches"] == 1243
    assert body["deliveries"] == 295732
    assert body["attribution"] == "Data from cricsheet.org"
    assert body["license"] == "ODC-By 1.0"

    m = client.get("/matches", params={"featuredOnly": "true"})
    assert m.status_code == 200
    items = m.json()["matches"]
    assert [x["matchId"] for x in items] == [1359487, 1304086]
    for item in items:
        assert item["isReplay"] is True
        assert "winner" not in item
        assert "result" not in item
        assert "playerOfMatch" not in item
        assert "player_of_match" not in item


def test_catalog_and_visible_scorecard(client):
    catalog = client.get("/matches?limit=2000").json()
    assert catalog["total"] == len(catalog["matches"]) == 1192
    assert all("secondInningsDeliveries" not in item for item in catalog["matches"])
    view = client.post("/replay/load", json={"matchId": 1359487, "notation": "19.1"}).json()
    state = view["replay"]
    assert "total_deliveries" not in state
    assert len(view["card"]["play"]) == state["cursor"]
    assert view["card"]["play"][-1]["score"] == 177
    striker = next(b for b in view["card"]["batters"] if b["id"] == state["striker"])
    assert (striker["name"], striker["runs"], striker["balls"]) == ("Rinku Singh", 18, 16)
    for intent in ("batter", "bowler", "recent", "situation", "venue"):
        res = client.post("/stats/query", json={
            "intent": intent, "turnId": intent, "snapshotId": state["snapshot_id"]
        }).json()
        assert res["status"] == "ok"
        assert res["sourceMatchIds"]
        if intent == "venue":
            assert all(e["date"] < state["date"] for e in res["details"]["rows"])
    # Invalid load leaves the active position intact.
    assert client.post("/replay/load", json={"matchId": 1304086, "notation": "99.9"}).status_code == 400
    assert client.get("/replay/state").json()["replay"]["snapshot_id"] == state["snapshot_id"]


def test_rewind_clears_finish_evidence(client):
    view = client.post("/replay/load", json={"matchId": 1359487, "notation": "19.3"}).json()
    client.post("/stats/query", json={"turnId": "start", "intent": "chase_history",
                                      "snapshotId": view["replay"]["snapshot_id"]})
    earlier = client.post("/replay/seek", json={"notation": "19.1"}).json()
    assert earlier["allowedReferenceMatchIds"] == []
    denied = client.post("/stats/query", json={"turnId": "new", "intent": "prior_finish",
                          "referenceMatchId": 981005, "snapshotId": earlier["replay"]["snapshot_id"]}).json()
    assert denied["status"] == "error"


def test_full_kkr_contract_flow_via_http(client):
    # Reset cleanly to 1359487 at 19.1
    st_res = client.post("/replay/load", json={"matchId": 1359487, "notation": "19.1"})
    assert st_res.status_code == 200
    st = st_res.json()
    rep = st["replay"]
    snap_191 = rep["snapshot_id"]
    assert rep["is_replay"] is True
    assert rep["runs"] == 177
    assert rep["wickets"] == 7
    assert rep["runs_needed"] == 28
    assert rep["balls_remaining"] == 5
    assert rep["outcome"] is None
    assert st["chasePreviewReady"] is True
    assert st["allowedReferenceMatchIds"] == []
    assert isinstance(st["suggestion"], str) and st["suggestion"]

    # Rinku vs Dayal
    h2h = client.post(
        "/stats/query",
        json={
            "turnId": "api-h2h",
            "snapshotId": snap_191,
            "intent": "head_to_head",
            "batter": "Rinku",
            "bowler": "Dayal",
        },
    ).json()
    assert h2h["turnId"] == "api-h2h"
    assert h2h["snapshotId"] == snap_191
    assert h2h["status"] == "ok"
    assert h2h["sourceMatchIds"] == [1304081]
    assert h2h["cached"] is False
    assert h2h["timingMs"] >= 0

    # 28 off 5 (prewarmed cache hit)
    ch1 = client.post(
        "/stats/query",
        json={
            "turnId": "api-191",
            "snapshotId": snap_191,
            "intent": "chase_history",
        },
    ).json()
    assert ch1["status"] == "ok"
    assert ch1["cached"] is True
    assert ch1["wins"] == 0
    assert ch1["sampleSize"] == 7
    assert ch1["sourceMatchIds"] == [
        501237,
        598035,
        829751,
        829761,
        829773,
        981009,
        1304109,
    ]

    # Step two sixes to 19.3
    st2 = client.post("/replay/step", json={"delta": 2}).json()
    snap_193 = st2["replay"]["snapshot_id"]
    assert snap_193 != snap_191
    assert st2["replay"]["overs_notation"] == "19.3"
    assert st2["replay"]["runs_needed"] == 16
    assert st2["replay"]["balls_remaining"] == 3

    # Prewarm cache at 19.3 must NOT unlock prior_finish before chase_history is queried
    premature = client.post(
        "/stats/query",
        json={
            "turnId": "api-premature-pf",
            "snapshotId": snap_193,
            "intent": "prior_finish",
            "referenceMatchId": 981005,
        },
    ).json()
    assert premature["status"] == "error"
    assert premature["sourceMatchIds"] == []

    # Stale snapshot rejected
    stale = client.post(
        "/stats/query",
        json={
            "turnId": "api-stale",
            "snapshotId": snap_191,
            "intent": "chase_history",
        },
    ).json()
    assert stale["status"] == "stale"
    assert stale["sourceMatchIds"] == []
    assert "wins" not in stale
    assert "sampleSize" not in stale

    # 16 off 3 at 19.3 (cache hit, records 981005 into allowed references)
    ch2 = client.post(
        "/stats/query",
        json={
            "turnId": "api-193",
            "snapshotId": snap_193,
            "intent": "chase_history",
        },
    ).json()
    assert ch2["status"] == "ok"
    assert ch2["cached"] is True
    assert ch2["wins"] == 1
    assert ch2["sampleSize"] == 10
    assert 981005 in ch2["sourceMatchIds"]

    # Now prior_finish succeeds
    pf = client.post(
        "/stats/query",
        json={
            "turnId": "api-pf",
            "snapshotId": snap_193,
            "intent": "prior_finish",
            "referenceMatchId": 981005,
        },
    ).json()
    assert pf["status"] == "ok"
    assert pf["sourceMatchIds"] == [981005]
    assert pf["line"] == "Four, six, six against Punjab."
    assert pf["details"]["finalOverRows"] == 7
    assert pf["details"]["finalOverLegalBalls"] == 6

    # Advance to End
    end_res = client.post("/replay/step", json={"delta": 3}).json()
    end_rep = end_res["replay"]
    assert end_rep["is_innings_complete"] is True
    assert end_rep["outcome"] == "won by 3 wickets"
    assert end_res["chasePreviewReady"] is False

    closing = client.post(
        "/stats/query",
        json={
            "turnId": "api-close",
            "snapshotId": end_rep["snapshot_id"],
            "intent": "closing_line",
        },
    ).json()
    assert closing["status"] == "ok"
    assert closing["sourceMatchIds"] == [1304081, 1359487]


def test_second_match_switch_and_snapshot_rotation(client):
    sw = client.post("/replay/load", json={"matchId": 1304086, "notation": "19.0"})
    assert sw.status_code == 200
    body = sw.json()
    assert body["allowedReferenceMatchIds"] == []
    rep = body["replay"]
    snap_190 = rep["snapshot_id"]
    assert rep["runs"] == 174
    assert rep["wickets"] == 5
    assert rep["runs_needed"] == 22
    assert rep["balls_remaining"] == 6
    assert rep["outcome"] is None

    # Prior match 981005 reference must be cleared
    blocked = client.post(
        "/stats/query",
        json={
            "turnId": "api-blocked",
            "snapshotId": snap_190,
            "intent": "prior_finish",
            "referenceMatchId": 981005,
        },
    ).json()
    assert blocked["status"] == "error"
    assert blocked["sourceMatchIds"] == []

    ch = client.post(
        "/stats/query",
        json={"turnId": "api-gt", "snapshotId": snap_190, "intent": "chase_history"},
    ).json()
    assert ch["status"] == "ok"
    assert ch["wins"] == 0
    assert ch["sampleSize"] == 9

    # Seeking away and returning to 19.0 mints a brand-new snapshotId
    client.post("/replay/seek", json={"notation": "19.2"})
    back = client.post("/replay/seek", json={"notation": "19.0"}).json()
    assert back["replay"]["snapshot_id"] != snap_190

    seq = []
    for _ in range(6):
        stepped = client.post("/replay/step", json={"delta": 1}).json()
        seq.append(stepped["replay"]["last_delivery"]["runs_off_bat"])
    assert seq == [6, 1, 6, 0, 6, 6]
    assert stepped["replay"]["outcome"] == "won by 5 wickets"


def test_rejects_extra_fields_bad_inputs_and_unknown_intent(client):
    snap = client.get("/replay/state").json()["replay"]["snapshot_id"]

    # Reject free-form SQL, future dates, caller-supplied outcomes
    for extra in (
        {"sql": "SELECT * FROM matches"},
        {"cutoffDate": "2027-01-01"},
        {"outcome": "won"},
        {"runsNeeded": 5},
    ):
        payload = {"turnId": "bad", "snapshotId": snap, "intent": "chase_history", **extra}
        res = client.post("/stats/query", json=payload)
        assert res.status_code == 422

    # Unknown intent returns contract status="error" without numerical claims
    bad_intent = client.post(
        "/stats/query",
        json={"turnId": "bad-i", "snapshotId": snap, "intent": "win_probability"},
    ).json()
    assert bad_intent["status"] == "error"
    assert bad_intent["sourceMatchIds"] == []
    assert "wins" not in bad_intent
    assert "sampleSize" not in bad_intent

    # Bad match / seek errors
    assert client.post("/replay/load", json={"matchId": 99999999}).status_code == 404
    assert client.post("/replay/seek", json={"notation": "99.9"}).status_code == 400
    assert client.post("/replay/seek", json={}).status_code == 422
    assert (
        client.post("/replay/seek", json={"notation": "19.1", "cursor": 115}).status_code
        == 422
    )
    assert client.post("/replay/reset", json={"notation": "19.1"}).status_code == 200


@pytest.fixture
def voice_desk(client, monkeypatch):
    calls = []

    def send(self, method, path, key, **options):
        calls.append((method, path, options))
        assert key == "fixture"
        if method == "GET":
            return httpx.Response(200, json={"signed_url": "wss://api.elevenlabs.io/mock"})
        return httpx.Response(200, content=b"\x10\x00" * 3200, headers={"content-type": "audio/pcm"})

    monkeypatch.setattr(speech, "config", lambda: ("fixture", "demo", "stock"))
    monkeypatch.setattr(speech.Speech, "_send", send)
    headers = {"host": "localhost:8765", "origin": "http://localhost:8765"}
    view = client.post("/replay/load", json={"matchId": 1359487, "notation": "19.1"}).json()
    body = {"turnId": "spoken", "snapshotId": view["replay"]["snapshot_id"], "intent": "chase_history"}
    return headers, body, calls


def test_private_voice_session(client, voice_desk, monkeypatch):
    headers, _, calls = voice_desk
    assert client.post("/speech/session").status_code == 403
    other = dict(headers, origin="http://localhost:9000")
    assert client.post("/speech/session", headers=other).status_code == 403
    assert not calls
    signed = client.post("/speech/session", headers=headers)
    assert signed.json() == {"url": "wss://api.elevenlabs.io/mock"}
    assert signed.headers["cache-control"] == "no-store"
    monkeypatch.setattr(speech, "config", lambda: ("", "", ""))
    assert client.post("/speech/session", headers=headers).status_code == 503
    assert len(calls) == 1


def test_only_verified_voice_line_can_play_once(client, voice_desk):
    headers, req, calls = voice_desk
    result = client.post("/speech/lookup", headers=headers, json=req).json()
    assert result["wins"] == 0 and len(result["sourceMatchIds"]) == 7
    audio = {"snapshotId": req["snapshotId"], "ticket": result["ticket"]}
    assert client.post("/speech/audio", headers=headers, json=dict(audio, text="invented")).status_code == 422
    assert not calls
    played = client.post("/speech/audio", headers=headers, json=audio)
    assert played.status_code == 200 and len(played.content) == 6400
    assert calls[0][2]["json"]["text"] == result["line"]
    assert calls[0][2]["params"]["output_format"] == "pcm_24000"
    assert client.post("/speech/audio", headers=headers, json=audio).status_code == 409
    assert len(calls) == 1


def test_stale_speech_does_not_bill_or_play(client, voice_desk):
    headers, req, calls = voice_desk
    result = client.post("/speech/lookup", headers=headers, json=req).json()
    client.post("/replay/step", json={"delta": 1})
    audio = {"snapshotId": req["snapshotId"], "ticket": result["ticket"]}
    assert client.post("/speech/audio", headers=headers, json=audio).status_code == 409
    stale = client.post("/speech/lookup", headers=headers, json=req).json()
    assert stale["status"] == "stale" and "ticket" not in stale
    assert not calls


def test_voice_cannot_supply_a_result_or_future_data(client, voice_desk):
    headers, req, calls = voice_desk
    assert client.post("/speech/lookup", headers=headers, json=dict(req, winner="KKR")).status_code == 422
    refusal = client.post("/speech/lookup", headers=headers, json=dict(req, intent="refuse_future")).json()
    assert refusal["status"] == "clarify" and refusal["sourceMatchIds"] == []
    assert "earlier matches" in refusal["line"] and "wins" not in refusal
    assert not calls


def test_team_history_and_open_last_two_overs(client):
    # GT vs KKR (1359487, 2023-04-09) -> 1 prior meeting (1304081, GT won)
    h1 = client.get("/matches/1359487/team-history")
    assert h1.status_code == 200
    b1 = h1.json()
    assert b1["played"] == 1
    assert b1["cutoffDate"] == "2023-04-09"
    assert [m["matchId"] for m in b1["meetings"]] == [1304081]
    assert all(m["date"] < "2023-04-09" for m in b1["meetings"])

    # MI vs CSK 2019 final (1181768) -> 27 prior meetings (MI 16, CSK 11)
    h2 = client.get("/matches/1181768/team-history").json()
    assert h2["played"] == 27
    assert {h2["team1"]["code"]: h2["team1"]["wins"], h2["team2"]["code"]: h2["team2"]["wins"]} == {"MI": 16, "CSK": 11}
    assert all(m["date"] < "2019-05-12" and m["matchId"] != 1181768 for m in h2["meetings"])
    assert all(m["result"] != "won by 1 wickets" for m in h2["meetings"])

    # GT vs RCB 2026 final (1535465) unites Royal Challengers Bangalore & Bengaluru
    h3 = client.get("/matches/1535465/team-history").json()
    assert h3["played"] == 9
    assert "Royal Challengers Bangalore" in h3["includesRenamed"]

    # Unknown match ID -> 404
    assert client.get("/matches/99999999/team-history").status_code == 404

    # openLastTwoOvers opens featured matches at demo points & other matches 2 overs from end without total_deliveries
    l1 = client.post("/replay/load", json={"matchId": 1359487, "openLastTwoOvers": True}).json()
    assert l1["replay"]["overs_notation"] == "19.1"
    assert "total_deliveries" not in l1["replay"]

    l2 = client.post("/replay/load", json={"matchId": 1304086, "openLastTwoOvers": True}).json()
    assert l2["replay"]["overs_notation"] == "19.0"

    l3 = client.post("/replay/load", json={"matchId": 1181768, "openLastTwoOvers": True}).json()
    assert l3["replay"]["overs_notation"] == "18.0"
    assert l3["replay"]["is_innings_complete"] is False
    assert l3["replay"]["outcome"] is None


def test_who_did_it_lists_only_winners_from_this_comparison(client):
    def ask(intent, snapshot):
        return client.post("/stats/query", json={
            "turnId": "follow", "intent": intent, "snapshotId": snapshot,
        }).json()

    view = client.post("/replay/load", json={"matchId": 980917, "notation": "19.5"}).json()
    snapshot = view["replay"]["snapshot_id"]
    assert ask("chase_winners", snapshot)["status"] == "clarify"
    comparison = ask("chase_history", snapshot)
    assert (comparison["wins"], comparison["sampleSize"]) == (8, 9)
    result = ask("chase_winners", snapshot)
    assert result["sourceMatchIds"] == [336009, 336040, 392207, 392228, 392231, 501218, 548366, 829727]
    assert result["evidence"] == [row for row in comparison["evidence"] if row["chase_won"]]
    assert all(row["date"] < view["replay"]["date"] for row in result["evidence"])
    assert "Rajasthan twice" in result["line"] and "Punjab twice" in result["line"]
    moved = client.post("/replay/step", json={"delta": -1}).json()["replay"]
    assert ask("chase_winners", snapshot)["status"] == "stale"
    assert ask("chase_winners", moved["snapshot_id"])["status"] == "clarify"


def test_hosted_desks_isolate_replays_and_protect_playback(monkeypatch, voice_desk):
    _, _, calls = voice_desk
    monkeypatch.setenv("THIRD_MIC_SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("ELEVENLABS_VIKRAM_ID", "alternate")
    headers = {"origin": "https://desk.example"}
    token = "X-Replay-State"
    with TestClient(create_app(), base_url="https://desk.example") as tc:
        assert tc.get("/speech/status").json()["configured"]
        assert tc.post("/speech/session").status_code == 403
        assert tc.post("/speech/session", headers=headers).status_code == 200
        calls.clear()
        assert tc.post("/speech/session", headers=dict(headers, origin="https://elsewhere.example")).status_code == 403
        a = tc.post("/replay/load", json={"matchId": 980917, "notation": "19.5"})
        b = tc.post("/replay/load", json={"matchId": 1359487, "notation": "19.1"})
        assert tc.get("/replay/state", headers={token: "tampered"}).status_code == 409
        req = {"turnId": "question", "snapshotId": a.json()["replay"]["snapshot_id"], "intent": "chase_history"}
        assert tc.post("/stats/query", headers={token: b.headers[token]}, json=req).json()["status"] == "stale"
        history = tc.post("/stats/query", headers={token: a.headers[token]}, json=req)
        assert history.json()["wins"] == 8
        headers[token] = history.headers[token]
        lookup = tc.post("/speech/lookup", headers=headers, json=dict(req, intent="chase_winners"))
        assert "Punjab twice" in lookup.json()["line"]
        audio = {"snapshotId": req["snapshotId"], "ticket": lookup.json()["ticket"], "voice": "vikram"}
        assert tc.post("/speech/audio", headers=headers, json=audio).status_code == 409
        headers[token] = lookup.headers[token]
        assert tc.post("/speech/audio", headers=headers, json=dict(audio, voice="another")).status_code == 422
        played = tc.post("/speech/audio", headers=headers, json=audio)
        assert played.status_code == 200
        assert calls[0][1] == "/v1/text-to-speech/alternate/stream"
        assert calls[0][2]["json"]["text"] == lookup.json()["line"]
        headers[token] = played.headers[token]
        assert tc.post("/speech/audio", headers=headers, json=audio).status_code == 409
        assert len(calls) == 1
        for _ in range(14):
            assert tc.post("/speech/session", headers=headers).status_code == 200
        assert tc.post("/speech/session", headers=headers).status_code == 429


def test_player_name_survives_text_and_voice_lookup(client, voice_desk):
    headers, req, calls = voice_desk
    for endpoint in ("/stats/query", "/speech/lookup"):
        def figures(role, player=None):
            body = dict(req, intent=role)
            if player:
                body[role] = player
            return client.post(endpoint, headers=headers, json=body).json()

        kohli = figures("batter", "Virat Kohli")
        assert kohli["line"] == "Virat Kohli had 6,727 IPL runs before this match."
        rows = kohli["details"]["rows"]
        assert len(kohli["sourceMatchIds"]) == len(rows) == 217
        assert all(row["date"] < "2023-04-09" for row in rows)
        assert sum(row["total"] for row in rows) == 6727
        assert figures("batter", "Virat")["line"] == kohli["line"]
        assert "Rinku Singh has 18 off 16" in figures("batter")["line"]
        assert "83 off" in figures("batter", "Venkatesh Iyer")["line"]
        assert "Rashid Khan" in figures("bowler", "Rashid Khan")["line"]
        assert figures("batter", "Unknown Player")["status"] == "no_data"
        assert figures("batter", "Kohli")["status"] == "clarify"
    assert not calls
