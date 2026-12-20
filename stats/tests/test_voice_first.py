"""Tests for voice-first flow: match discovery, date select, prior-to-match scope, team history, navigation, and greet."""

from fastapi.testclient import TestClient

from stats.api import create_app


def _client():
    app = create_app(default_match_id=1359487, default_notation="19.1")
    return TestClient(app)


def _snap(client: TestClient, headers: dict | None = None) -> tuple[str, dict]:
    r = client.get("/replay/state", headers=headers or {})
    assert r.status_code == 200
    next_h = {"X-Replay-State": r.headers["X-Replay-State"]} if "X-Replay-State" in r.headers else {}
    return r.json()["replay"]["snapshot_id"], next_h


def _ask(client: TestClient, snap: str, query: str, *, turn: str = "t1", mode: str = "replay", extra: dict | None = None, headers: dict | None = None):
    body = {"turnId": turn, "snapshotId": snap, "query": query, "mode": mode}
    if extra:
        body.update(extra)
    r = client.post("/stats/query", json=body, headers=headers or {})
    assert r.status_code == 200, r.text
    next_h = {"X-Replay-State": r.headers["X-Replay-State"]} if "X-Replay-State" in r.headers else {}
    return r.json(), next_h


def test_csk_kkr_2018_voice_discovery_date_select_and_dhoni_sr_prior():
    with _client() as c:
        snap, _ = _snap(c)

        # Step 1: Discover matches (zero outcomes leaked!)
        res, _ = _ask(c, snap, "Hello Vikram, take me to CSK vs KKR 2018", turn="t1")
        assert res["intent"] == "find_matches"
        assert res["status"] == "clarify"
        assert "10 April" in res["line"] and "3 May" in res["line"]
        assert "Chennai" in res["line"] and "Kolkata" in res["line"]
        assert "won" not in res["line"].lower() and "lost" not in res["line"].lower()
        assert res["sourceMatchIds"] == [1136565, 1136593]

        # Step 2: Pick by spoken date -> opens at last two overs (18.0 for 1136565)
        res2, _ = _ask(c, snap, "take me to the game played on 10th April", turn="t2")
        assert res2["intent"] == "select_match"
        assert res2["status"] == "ok"
        assert res2["sourceMatchIds"] == [1136565]
        assert res2["details"]["loadedReplay"]["replay"]["overs_notation"] == "18.0"
        assert "176 for 4" in res2["line"] and "27 off 12" in res2["line"]
        new_snap = res2["snapshotId"]
        assert new_snap != snap

        # Step 3: Exact bug regression from Subham — "prior to this match" MUST be historical (136.3), NOT current_match (89.3)!
        res3, _ = _ask(c, new_snap, "what's the strike rate dhoni has against kkr prior to this match?", turn="t3")
        assert res3["intent"] == "player_statistics"
        assert res3["status"] == "ok"
        assert res3["details"]["scope"] == "replay"
        assert "136.3" in res3["line"]
        assert "387" in res3["line"] and "284" in res3["line"]
        assert len(res3["sourceMatchIds"]) == 17

        # Even if a stale cloud ElevenAgents tool erroneously passes scope='current_match' + player='dhoni',
        # the explicit "prior to this match" transcript MUST stay historical!
        res3b, _ = _ask(
            c, new_snap, "what's the strike rate dhoni has against kkr prior to this match?",
            turn="t3b",
            extra={"intent": "match_player", "player": "dhoni", "scope": "current_match", "metric": "strike_rate"},
        )
        assert res3b["details"]["scope"] == "replay"
        assert "136.3" in res3b["line"]

        # Step 4: Cross-match CSK vs KKR team history (strictly < 2018-04-10)
        h2h, _ = _ask(c, new_snap, "who leads CSK vs KKR prior to this match?", turn="t4")
        assert h2h["intent"] == "team_history"
        assert h2h["status"] == "ok"
        assert h2h["details"]["cutoffDate"] == "2018-04-10"
        assert all(mid not in (1136565, 1136593) for mid in h2h["sourceMatchIds"])

        top_bat, _ = _ask(c, new_snap, "who has the most runs in CSK vs KKR?", turn="t5")
        assert top_bat["intent"] == "team_history" and top_bat["status"] == "ok"
        assert "runs" in top_bat["line"].lower()

        top_bowl, _ = _ask(c, new_snap, "most wickets between CSK and KKR", turn="t6")
        assert top_bowl["intent"] == "team_history" and top_bowl["status"] == "ok"
        assert "wickets" in top_bowl["line"].lower()

        high, _ = _ask(c, new_snap, "highest score in CSK vs KKR", turn="t7")
        assert high["intent"] == "team_history" and high["status"] == "ok"
        assert "Highest total" in high["line"]

        last_m, _ = _ask(c, new_snap, "who won the last meeting between CSK and KKR?", turn="t8")
        assert last_m["intent"] == "team_history" and last_m["status"] == "ok"
        assert 1136565 not in last_m["sourceMatchIds"]

        # Verbal provenance reads top fixtures concisely
        ev, _ = _ask(c, new_snap, "which matches?", turn="t9")
        assert ev["intent"] == "read_evidence" and ev["status"] == "ok"
        assert "Top sources:" in ev["line"]

        # Unrelated pair works too (not locked to CSK vs KKR!)
        mi_rcb, _ = _ask(c, new_snap, "head to head between MI and RCB", turn="t10")
        assert mi_rcb["intent"] == "team_history" and mi_rcb["status"] == "ok"
        assert mi_rcb["details"]["team1"] == "Mumbai Indians"
        assert mi_rcb["details"]["team2"] == "Royal Challengers Bengaluru"

        # Future season guard on team history in replay mode
        fut, _ = _ask(c, new_snap, "CSK vs KKR in 2025", turn="t11")
        assert fut["intent"] == "team_history" and fut["status"] == "no_data"
        assert "Archive" in fut["line"]


def test_short_chase_1136593_and_voice_navigation_and_replay_controls():
    with _client() as c:
        snap, _ = _snap(c)
        res, _ = _ask(c, snap, "take me to CSK vs KKR 2018", turn="t1")
        assert res["status"] == "clarify"
        # Pick second game (May 3, ends at 17.4 -> opens at 16.0!)
        res2, _ = _ask(c, snap, "the second one", turn="t2")
        assert res2["status"] == "ok" and res2["sourceMatchIds"] == [1136593]
        assert res2["details"]["loadedReplay"]["replay"]["overs_notation"] == "16.0"
        s2 = res2["snapshotId"]

        # Verify Dhoni SR before 2018-05-03 includes 2018-04-10 (132.1, 412 off 312, 18 matches)
        sr2, _ = _ask(c, s2, "what's dhoni's strike rate against kkr prior to this match?", turn="t3")
        assert "132.1" in sr2["line"] and len(sr2["sourceMatchIds"]) == 18

        # Scoreboard navigation returns Page 3 action even when cloud tool says clarify
        nav, _ = _ask(c, s2, "take me to the scoreboard page", turn="t4", extra={"intent": "clarify"})
        assert nav["intent"] == "navigate"
        assert nav["details"]["action"] == {"type": "navigate", "view": "desk"}

        # Back to voice stage
        back, _ = _ask(c, s2, "go back to voice mode", turn="t5")
        assert back["intent"] == "navigate" and back["details"]["action"]["view"] == "voice"

        # Step forward executes server-side and returns fresh snapshot + loadedReplay
        nxt, _ = _ask(c, s2, "next ball", turn="t6")
        assert nxt["intent"] == "replay_control" and nxt["status"] == "ok"
        assert nxt["snapshotId"] != s2
        assert nxt["details"]["loadedReplay"]["replay"]["overs_notation"] == "16.1"
        s3 = nxt["snapshotId"]

        # Repeat returns last spoken line; "what happens next ball" stays refused!
        ref, _ = _ask(c, s3, "what happens next ball?", turn="t7")
        assert ref["status"] == "clarify" and "earlier matches" in ref["line"]

        # City preposition must NOT be misclassified as two-team history
        p_city, _ = _ask(c, s3, "Virat Kohli's runs against Mumbai in Bengaluru", turn="t8")
        assert p_city["intent"] == "player_statistics"
        assert p_city["details"]["query"]["opposition"] == "Mumbai Indians"
        assert p_city["details"]["query"]["city"] == "Bengaluru"

        # Rivalry leaderboard & edge cases from checklist
        h2h_plain, _ = _ask(c, s3, "CSK vs KKR head to head", turn="t9")
        assert h2h_plain["intent"] == "team_history" and "Travis Head" not in h2h_plain["line"]
        sixes, _ = _ask(c, s3, "most sixes in CSK vs KKR", turn="t10")
        assert sixes["intent"] == "team_history" and "sixes" in sixes["line"]
        best_b, _ = _ask(c, s3, "best bowling in CSK vs KKR", turn="t11")
        assert best_b["intent"] == "team_history" and "Best bowling" in best_b["line"]
        hi_ch, _ = _ask(c, s3, "highest chase in CSK vs KKR", turn="t12")
        assert hi_ch["intent"] == "team_history" and "successful chase" in hi_ch["line"]
        for_csk, _ = _ask(c, s3, "most runs for CSK against KKR", turn="t13")
        assert for_csk["intent"] == "team_history" and for_csk["details"]["query"]["opposition"] == "Kolkata Knight Riders"
        raina, _ = _ask(c, s3, "Raina's strike rate against KKR prior to this match", turn="t14")
        assert raina["intent"] == "player_statistics" and raina["details"]["scope"] == "replay"
        narine, _ = _ask(c, s3, "Narine's economy against CSK prior to this match", turn="t15")
        assert narine["intent"] == "player_statistics" and narine["details"]["scope"] == "replay"
        sw, _ = _ask(c, s3, "switch match", turn="t16")
        assert sw["intent"] == "navigate" and sw["details"]["action"]["view"] == "search"


def test_stateless_header_preserves_pending_matches_and_greet_security(monkeypatch):
    monkeypatch.setenv("THIRD_MIC_SESSION_SECRET", "test-secret-key-for-voice-first")
    app = create_app(default_match_id=1359487, default_notation="19.1")
    with TestClient(app, base_url="http://127.0.0.1") as c:
        snap, h = _snap(c)
        res, h = _ask(c, snap, "load CSK vs KKR 2018", turn="t1", headers=h)
        assert res["intent"] == "find_matches" and res["status"] == "clarify"

        # Stateless second request with only X-Replay-State selects May 3 by city!
        res2, h = _ask(c, snap, "the Kolkata one", turn="t2", headers=h)
        assert res2["intent"] == "select_match" and res2["status"] == "ok"
        assert res2["sourceMatchIds"] == [1136593]
        assert res2["details"]["loadedReplay"]["replay"]["overs_notation"] == "16.0"

        # /speech/greet rejects arbitrary phrase and cross-origin calls
        bad_origin = c.post(
            "/speech/greet",
            json={"voice": "vikram", "phrase": "hi_there"},
            headers={"Origin": "https://evil.example"},
        )
        assert bad_origin.status_code == 403
        bad_phrase = c.post(
            "/speech/greet",
            json={"voice": "vikram", "phrase": "say anything"},
            headers={"Origin": "http://127.0.0.1"},
        )
        assert bad_phrase.status_code == 422
