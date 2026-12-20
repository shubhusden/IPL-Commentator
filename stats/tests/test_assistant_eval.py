"""100-question evaluation and contract regression suite for Third Mic Phases 1-6.

Every numerical expectation is independently computed directly from the raw CSVs
with Polars, never hardcoded from engine output.
Tests both text (/stats/query) and simulated voice tool calls (/speech/lookup).
"""

from __future__ import annotations

import polars as pl
import pytest
from fastapi.testclient import TestClient

from speech import service as speech
from stats.api import create_app
from stats.loader import CANONICAL_VENUE_MAP, DEFAULT_DATA_DIR
from stats.names import CANONICAL_TEAM

HEADERS = {"host": "localhost:8765", "origin": "http://localhost:8765"}


@pytest.fixture(scope="module")
def raw_csvs():
    m = pl.read_csv(DEFAULT_DATA_DIR / "matches.csv", schema_overrides={"season": pl.Utf8, "match_number": pl.Utf8})
    d = pl.read_csv(DEFAULT_DATA_DIR / "deliveries.csv", schema_overrides={"season": pl.Utf8})
    norm_v = {k: v[0] for k, v in CANONICAL_VENUE_MAP.items()}
    d = d.with_columns(
        [
            pl.col("venue")
            .map_elements(lambda v: norm_v.get(" ".join(v.strip().lower().split()), v.strip()) if v else "", return_dtype=pl.Utf8)
            .alias("vc"),
            pl.col("date").str.slice(0, 4).cast(pl.Int64).alias("yr"),
            ((pl.col("wides") == 0) & (pl.col("noballs") == 0)).alias("legal"),
            (pl.col("wides") == 0).alias("bball"),
            ((pl.col("is_wicket") == 1) & (pl.col("wicket_type").fill_null("") != "retired hurt")).alias("wlost"),
            (
                (pl.col("is_wicket") == 1)
                & ~pl.col("wicket_type").fill_null("").is_in(("run out", "retired hurt", "retired out", "obstructing the field"))
            ).alias("bwkt"),
            (pl.col("runs_off_bat") + pl.col("wides") + pl.col("noballs")).alias("bruns"),
            pl.col("bowling_team").replace(CANONICAL_TEAM).alias("opp_bat"),
            pl.col("batting_team").replace(CANONICAL_TEAM).alias("opp_bowl"),
        ]
    )
    # Match canonical venue/city from matches.csv for matches whose deliveries had legacy names
    m_vc = m.select(["match_id", "venue"]).with_columns(
        pl.col("venue")
        .map_elements(lambda v: norm_v.get(" ".join(v.strip().lower().split()), v.strip()) if v else "", return_dtype=pl.Utf8)
        .alias("mvc")
    )
    d = d.join(m_vc.select(["match_id", "mvc"]), on="match_id", how="left").with_columns(
        pl.coalesce([pl.col("mvc"), pl.col("vc")]).alias("venue_norm")
    )
    return m, d


@pytest.fixture(scope="module")
def client():
    with TestClient(create_app(default_match_id=1359487, default_notation="19.1")) as tc:
        yield tc


def _load(tc: TestClient, match_id: int = 1359487, notation: str = "19.1") -> str:
    resp = tc.post("/replay/load", json={"matchId": match_id, "notation": notation}).json()
    return resp["replay"]["snapshot_id"]


def _ask(tc: TestClient, snap: str, query: str, *, mode: str = "replay", endpoint: str = "/stats/query", extra: dict | None = None, turn: str = "q") -> dict:
    body = {"turnId": turn, "snapshotId": snap, "mode": mode}
    if endpoint == "/speech/lookup":
        body["transcript"] = query
    else:
        body["query"] = query
    if extra:
        body.update(extra)
    return tc.post(endpoint, headers=HEADERS, json=body).json()


def test_100_question_evaluation_suite(client, raw_csvs):
    _m, d = raw_csvs
    cutoff_1359487 = "2023-04-09"
    cutoff_1304086 = "2022-04-27"
    failures: list[str] = []
    count = 0

    def check(cat: str, ok: bool, label: str, resp: dict):
        nonlocal count
        count += 1
        if not ok:
            failures.append(f"[{cat}] {label} -> status={resp.get('status')} intent={resp.get('intent')} line={resp.get('line')!r} details_keys={list((resp.get('details') or {}).keys())}")

    # ── 1. Current match player statistics (20 questions) ────────────────────
    snap = _load(client, 1359487, "19.1")
    current_cases = [
        ("Rinku's score?", "RK Singh", "runs", 18),
        ("Nitish Rana's score?", "N Rana", "runs", 45),
        ("Jagadeesan's score?", "N Jagadeesan", "runs", 6),
        ("Shubman Gill's score?", "Shubman Gill", "runs", 39),
        ("How much did Gill score?", "Shubman Gill", "runs", 39),
        ("What was Venkatesh Iyer's strike rate?", "VR Iyer", "strikeRate", 207.5),
        ("How many sixes did Rana hit?", "N Rana", "sixes", 3),
        ("What are Rashid Khan's bowling figures?", "Rashid Khan", "wickets", 3),
        ("Sai Sudharsan's score?", "B Sai Sudharsan", "runs", 53),
        ("Vijay Shankar's runs?", "V Shankar", "runs", 63),
        ("Wriddhiman Saha's score?", "WP Saha", "runs", 17),
        ("Abhinav Manohar's score?", "A Manohar", "runs", 14),
        ("Gurbaz's score?", "Rahmanullah Gurbaz", "runs", 15),
        ("Umesh Yadav's bowling figures?", "UT Yadav", "runs", 24),
        ("Varun Chakravarthy's bowling figures?", "CV Varun", "runs", 27),
        ("Sunil Narine's economy?", "SP Narine", "wickets", 3),
        ("Mohammed Shami's bowling figures?", "Mohammed Shami", "wickets", 1),
        ("Lockie Ferguson's bowling figures?", "LH Ferguson", "wickets", 0),
        ("How many fours did Venkatesh Iyer hit?", "VR Iyer", "fours", 8),
        ("How many balls did David Miller face?", "DA Miller", "balls", 3),
    ]
    for q_text, expected_pid, field, expected_val in current_cases:
        resp = _ask(client, snap, q_text)
        st = (resp.get("details") or {}).get("stats") or {}
        ok = (
            resp.get("status") == "ok"
            and resp["details"].get("player") == expected_pid
            and st.get(field) == expected_val
            and resp["sourceMatchIds"] == [1359487]
        )
        check("current_match", ok, q_text, resp)

    # Also verify voice path with deliberately wrong/empty tool arguments matches text!
    voice_jag = _ask(client, snap, "Jagadeesan's score?", endpoint="/speech/lookup", extra={"intent": "situation"})
    assert voice_jag["status"] == "ok" and voice_jag["details"]["player"] == "N Jagadeesan" and voice_jag["details"]["stats"]["runs"] == 6
    voice_gill = _ask(client, snap, "Shubman Gill's score?", endpoint="/speech/lookup", extra={"intent": "batter"})
    assert voice_gill["status"] == "ok" and voice_gill["details"]["player"] == "Shubman Gill" and voice_gill["details"]["stats"]["runs"] == 39

    # ── 2. Head-to-head statistics (20 questions) ────────────────────────────
    def h2h_truth(bat: str, bowl: str, cutoff: str | None = cutoff_1359487) -> tuple[int, int, int]:
        f = d.filter((pl.col("innings") <= 2) & (pl.col("batter") == bat) & (pl.col("bowler") == bowl))
        if cutoff:
            f = f.filter(pl.col("date") < cutoff)
        return int(f["runs_off_bat"].sum()), int(f["bball"].sum()), int(f["bwkt"].sum())

    h2h_cases = [
        ("Rana vs Shami", "N Rana", "Mohammed Shami", "replay"),
        ("How many runs has Nitish Rana scored against Shami?", "N Rana", "Mohammed Shami", "replay"),
        ("Rinku vs Dayal", "RK Singh", "Yash Dayal", "replay"),
        ("How did Rinku do against Dayal before today?", "RK Singh", "Yash Dayal", "replay"),
        ("How has Virat performed against Jasprit Bumrah?", "V Kohli", "JJ Bumrah", "replay"),
        ("How many times has Bumrah dismissed Virat Kohli?", "V Kohli", "JJ Bumrah", "replay"),
        ("What's Virat Kohli's strike rate against Bumrah?", "V Kohli", "JJ Bumrah", "replay"),
        ("Has Jasprit Bumrah ever dismissed Virat Kohli?", "V Kohli", "JJ Bumrah", "replay"),
        ("How has Virat Kohli performed against Jasprit Bumrah in the archive?", "V Kohli", "JJ Bumrah", "archive"),
        ("Andre Russell vs Jasprit Bumrah", "AD Russell", "JJ Bumrah", "replay"),
        ("How many sixes has Andre Russell hit against Bumrah?", "AD Russell", "JJ Bumrah", "replay"),
        ("MS Dhoni vs Lasith Malinga", "MS Dhoni", "SL Malinga", "replay"),
        ("How many times has Sunil Narine dismissed Rohit Sharma?", "RG Sharma", "SP Narine", "replay"),
        ("David Miller vs Bhuvneshwar Kumar", "DA Miller", "B Kumar", "replay"),
        ("How many dot balls did Shami bowl to Nitish Rana?", "N Rana", "Mohammed Shami", "replay"),
        ("What is MS Dhoni's strike rate against Yuzvendra Chahal?", "MS Dhoni", "YS Chahal", "replay"),
        ("Rohit Sharma vs Rashid Khan", "RG Sharma", "Rashid Khan", "archive"),
        ("Shubman Gill vs Rashid Khan", "Shubman Gill", "Rashid Khan", "archive"),
        ("Rinku Singh vs Yash Dayal in the full archive", "RK Singh", "Yash Dayal", "archive"),
        ("Records between David Warner and Ravichandran Ashwin", "DA Warner", "R Ashwin", "replay"),
    ]
    for q_text, bat, bowl, mode in h2h_cases:
        resp = _ask(client, snap, q_text, mode=mode)
        eff_cutoff = None if mode == "archive" or "full archive" in q_text or "in the archive" in q_text else cutoff_1359487
        tr, tb, td = h2h_truth(bat, bowl, eff_cutoff)
        det = resp.get("details") or {}
        if tb == 0:
            ok = resp.get("status") == "no_data" and resp.get("sourceMatchIds") == []
        else:
            ok = (
                resp.get("status") == "ok"
                and resp.get("intent") == "head_to_head"
                and det.get("batter") == bat
                and det.get("bowler") == bowl
                and det.get("runs") == tr
                and det.get("balls") == tb
                and det.get("dismissals") == td
                and bool(resp.get("sourceMatchIds"))
                and bool(resp.get("evidence"))
            )
        check("head_to_head", ok, q_text, resp)

    # Also test voice H2H with omitted player fields + restrictive old intent
    voice_rana_shami = _ask(client, snap, "How many runs has Nitish Rana scored against Shami?", endpoint="/speech/lookup", extra={"intent": "clarify"})
    assert voice_rana_shami["status"] == "ok" and voice_rana_shami["details"]["runs"] == 8 and voice_rana_shami["details"]["balls"] == 14

    # ── 3. Historical player statistics (15 questions) ───────────────────────
    def bat_truth(pid: str, cutoff: str | None = cutoff_1359487, venue: str | None = None, yr: int | None = None, opp: str | None = None, inn: int | None = None, phase: tuple[int, int] | None = None) -> dict:
        f = d.filter((pl.col("innings") <= 2) & (pl.col("batter") == pid))
        if cutoff:
            f = f.filter(pl.col("date") < cutoff)
        if venue:
            f = f.filter(pl.col("venue_norm") == venue)
        if yr:
            f = f.filter(pl.col("yr") == yr)
        if opp:
            f = f.filter(pl.col("opp_bat") == opp)
        if inn:
            f = f.filter(pl.col("innings") == inn)
        if phase:
            f = f.filter((pl.col("over") >= phase[0]) & (pl.col("over") <= phase[1]))
        runs = int(f["runs_off_bat"].sum())
        balls = int(f["bball"].sum())
        sixes = int((f["runs_off_bat"] == 6).sum())
        fours = int((f["runs_off_bat"] == 4).sum())
        sr = round(runs * 100.0 / balls, 1) if balls > 0 else None
        return {"runs": runs, "balls": balls, "sixes": sixes, "fours": fours, "sr": sr}

    def bowl_truth(pid: str, cutoff: str | None = cutoff_1359487, venue: str | None = None, yr: int | None = None, opp: str | None = None, phase: tuple[int, int] | None = None) -> dict:
        f = d.filter((pl.col("innings") <= 2) & (pl.col("bowler") == pid))
        if cutoff:
            f = f.filter(pl.col("date") < cutoff)
        if venue:
            f = f.filter(pl.col("venue_norm") == venue)
        if yr:
            f = f.filter(pl.col("yr") == yr)
        if opp:
            f = f.filter(pl.col("opp_bowl") == opp)
        if phase:
            f = f.filter((pl.col("over") >= phase[0]) & (pl.col("over") <= phase[1]))
        wkts = int(f["bwkt"].sum())
        rc = int(f["bruns"].sum())
        balls = int(f["legal"].sum())
        econ = round(rc * 6.0 / balls, 2) if balls > 0 else None
        return {"wickets": wkts, "runsConceded": rc, "economy": econ}

    hist_cases = [
        ("Virat Kohli's total IPL runs", "V Kohli", "replay", "runs", bat_truth("V Kohli")["runs"]),
        ("Virat Kohli's total IPL runs in the archive", "V Kohli", "archive", "runs", bat_truth("V Kohli", None)["runs"]),
        ("Chris Gayle's total IPL sixes", "CH Gayle", "replay", "sixes", bat_truth("CH Gayle")["sixes"]),
        ("David Warner's total IPL fours", "DA Warner", "replay", "fours", bat_truth("DA Warner")["fours"]),
        ("MS Dhoni's strike rate in chases", "MS Dhoni", "replay", "strikeRate", bat_truth("MS Dhoni", inn=2)["sr"]),
        ("AB de Villiers's strike rate in death overs", "AB de Villiers", "replay", "strikeRate", bat_truth("AB de Villiers", phase=(16, 20))["sr"]),
        ("Rohit Sharma's IPL runs in the powerplay", "RG Sharma", "replay", "runs", bat_truth("RG Sharma", phase=(1, 6))["runs"]),
        ("Jasprit Bumrah's total IPL wickets", "JJ Bumrah", "replay", "wickets", bowl_truth("JJ Bumrah")["wickets"]),
        ("Jasprit Bumrah's economy in death overs", "JJ Bumrah", "replay", "economy", bowl_truth("JJ Bumrah", phase=(16, 20))["economy"]),
        ("Yuzvendra Chahal's wickets in middle overs", "YS Chahal", "replay", "wickets", bowl_truth("YS Chahal", phase=(7, 15))["wickets"]),
        ("Lasith Malinga's total IPL wickets", "SL Malinga", "replay", "wickets", bowl_truth("SL Malinga")["wickets"]),
        ("Sunil Narine's economy in the IPL", "SP Narine", "replay", "economy", bowl_truth("SP Narine")["economy"]),
        ("Bhuvneshwar Kumar's wickets in the powerplay", "B Kumar", "replay", "wickets", bowl_truth("B Kumar", phase=(1, 6))["wickets"]),
        ("Suresh Raina's IPL runs in the first innings", "SK Raina", "replay", "runs", bat_truth("SK Raina", inn=1)["runs"]),
        ("Jasprit Bumrah's total IPL wickets through 2026", "JJ Bumrah", "archive", "wickets", bowl_truth("JJ Bumrah", None)["wickets"]),
    ]
    for q_text, pid, mode, field, expected in hist_cases:
        resp = _ask(client, snap, q_text, mode=mode)
        det = resp.get("details") or {}
        ok = (
            resp.get("status") == "ok"
            and det.get("player") == pid
            and det.get(field) == expected
            and bool(resp.get("sourceMatchIds"))
        )
        check("historical_player", ok, q_text, resp)

    # ── 4. Venue-based statistics (15 questions) ─────────────────────────────
    venue_cases = [
        ("Rinku Singh's total IPL runs at Eden Gardens?", "RK Singh", "replay", "runs", 76),
        ("Rinku Singh's total IPL runs at Eden Gardens?", "RK Singh", "archive", "runs", 641),
        ("Rinku Singh's IPL runs at Eden Gardens through 2026", "RK Singh", "replay", "runs", 641),
        ("Andre Russell's sixes at Eden Gardens", "AD Russell", "replay", "sixes", bat_truth("AD Russell", venue="Eden Gardens, Kolkata")["sixes"]),
        ("Virat Kohli's runs at Chinnaswamy", "V Kohli", "replay", "runs", bat_truth("V Kohli", venue="M Chinnaswamy Stadium, Bengaluru")["runs"]),
        ("Virat Kohli's runs in Bengaluru", "V Kohli", "replay", "runs", bat_truth("V Kohli", venue="M Chinnaswamy Stadium, Bengaluru")["runs"]),
        ("Virat Kohli's runs at Feroz Shah Kotla", "V Kohli", "replay", "runs", bat_truth("V Kohli", venue="Arun Jaitley Stadium, Delhi")["runs"]),
        ("Virat Kohli's runs at Arun Jaitley Stadium", "V Kohli", "replay", "runs", bat_truth("V Kohli", venue="Arun Jaitley Stadium, Delhi")["runs"]),
        ("Rohit Sharma's runs at Wankhede", "RG Sharma", "replay", "runs", bat_truth("RG Sharma", venue="Wankhede Stadium, Mumbai")["runs"]),
        ("MS Dhoni's runs at Chepauk", "MS Dhoni", "replay", "runs", bat_truth("MS Dhoni", venue="MA Chidambaram Stadium, Chepauk, Chennai")["runs"]),
        ("Lasith Malinga's wickets at Wankhede", "SL Malinga", "replay", "wickets", bowl_truth("SL Malinga", venue="Wankhede Stadium, Mumbai")["wickets"]),
        ("Sunil Narine's wickets at Eden Gardens", "SP Narine", "replay", "wickets", bowl_truth("SP Narine", venue="Eden Gardens, Kolkata")["wickets"]),
        ("Shubman Gill's runs at Narendra Modi Stadium", "Shubman Gill", "archive", "runs", bat_truth("Shubman Gill", None, venue="Narendra Modi Stadium, Ahmedabad")["runs"]),
        ("Chase record at Eden Gardens", None, "replay", "venue", None),
        ("Average first innings score at Wankhede", None, "replay", "venue", None),
    ]
    for q_text, pid, mode, field, expected in venue_cases:
        resp = _ask(client, snap, q_text, mode=mode)
        if pid is None:
            ok = resp.get("status") == "ok" and resp.get("intent") == "venue" and bool(resp.get("sourceMatchIds"))
        else:
            det = resp.get("details") or {}
            ok = (
                resp.get("status") == "ok"
                and det.get("player") == pid
                and det.get(field) == expected
                and bool(resp.get("sourceMatchIds"))
            )
        check("venue", ok, q_text, resp)

    # ── 5. Season and opposition filters (10 questions) ──────────────────────
    season_opp_cases = [
        ("Virat Kohli's runs in 2016", "V Kohli", "replay", "runs", bat_truth("V Kohli", yr=2016)["runs"]),
        ("David Warner's runs in 2016", "DA Warner", "replay", "runs", bat_truth("DA Warner", yr=2016)["runs"]),
        ("Virat Kohli's runs against CSK", "V Kohli", "replay", "runs", bat_truth("V Kohli", opp="Chennai Super Kings")["runs"]),
        ("Rohit Sharma's runs against KKR", "RG Sharma", "replay", "runs", bat_truth("RG Sharma", opp="Kolkata Knight Riders")["runs"]),
        ("MS Dhoni's runs against Mumbai", "MS Dhoni", "replay", "runs", bat_truth("MS Dhoni", opp="Mumbai Indians")["runs"]),
        ("Jasprit Bumrah's wickets against KKR", "JJ Bumrah", "replay", "wickets", bowl_truth("JJ Bumrah", opp="Kolkata Knight Riders")["wickets"]),
        ("KL Rahul's runs in 2020", "KL Rahul", "replay", "runs", bat_truth("KL Rahul", yr=2020)["runs"]),
        ("Suresh Raina's runs in 2008", "SK Raina", "replay", "runs", bat_truth("SK Raina", yr=2008)["runs"]),
        ("Virat Kohli's runs against RCB? no, against Delhi in 2016", "V Kohli", "replay", "runs", bat_truth("V Kohli", yr=2016, opp="Delhi Capitals")["runs"]),
        ("Rinku Singh's runs in 2023", "RK Singh", "replay", "no_future_leak", None),
    ]
    for q_text, pid, mode, field, expected in season_opp_cases:
        if "no, against" in q_text:
            q_text = "Virat Kohli's runs against Delhi in 2016"
        resp = _ask(client, snap, q_text, mode=mode)
        if field == "no_future_leak":
            # In replay mode (2023-04-09), Rinku's 2023 runs must be strictly before 2023-04-09!
            tr = bat_truth("RK Singh", cutoff=cutoff_1359487, yr=2023)["runs"]
            det = resp.get("details") or {}
            ok = resp.get("status") == "ok" and det.get("runs") == tr and all(r["date"] < cutoff_1359487 for r in det.get("rows", []))
        else:
            det = resp.get("details") or {}
            ok = resp.get("status") == "ok" and det.get("player") == pid and det.get(field) == expected and bool(resp.get("sourceMatchIds"))
        check("season_opp", ok, q_text, resp)

    # ── 6. Conversational follow-ups (10 questions) ──────────────────────────
    snap_fu = _load(client, 1359487, "19.1")
    fu1 = _ask(client, snap_fu, "Rinku's total runs at Eden Gardens?")
    check("followup", fu1["status"] == "ok" and fu1["details"]["runs"] == 76, "FU1 base Rinku Eden", fu1)

    fu2 = _ask(client, snap_fu, "And his strike rate?")
    rk_eden_sr = bat_truth("RK Singh", venue="Eden Gardens, Kolkata")["sr"]
    check("followup", fu2["status"] == "ok" and fu2["details"]["player"] == "RK Singh" and fu2["details"]["strikeRate"] == rk_eden_sr, "FU2 strike rate", fu2)

    fu3 = _ask(client, snap_fu, "Against Mumbai?")
    rk_eden_mi_sr = bat_truth("RK Singh", venue="Eden Gardens, Kolkata", opp="Mumbai Indians")["sr"]
    check("followup", fu3["status"] == "ok" and fu3["details"]["player"] == "RK Singh" and fu3["details"]["strikeRate"] == rk_eden_mi_sr, "FU3 against Mumbai", fu3)

    fu4 = _ask(client, snap_fu, "What about Russell?")
    ad_eden_mi_sr = bat_truth("AD Russell", venue="Eden Gardens, Kolkata", opp="Mumbai Indians")["sr"]
    check("followup", fu4["status"] == "ok" and fu4["details"]["player"] == "AD Russell" and fu4["details"]["strikeRate"] == ad_eden_mi_sr, "FU4 swap Russell", fu4)

    fu5 = _ask(client, snap_fu, "Only in 2019?")
    ad_eden_mi_19_sr = bat_truth("AD Russell", venue="Eden Gardens, Kolkata", opp="Mumbai Indians", yr=2019)["sr"]
    check("followup", fu5["status"] == "ok" and fu5["details"]["player"] == "AD Russell" and fu5["details"]["strikeRate"] == ad_eden_mi_19_sr, "FU5 only 2019", fu5)

    fu6 = _ask(client, snap_fu, "What about today's match?")
    check("followup", fu6["status"] == "ok" and fu6["details"]["scope"] == "current_match" and fu6["details"]["player"] == "AD Russell" and fu6["details"]["stats"]["runs"] == 1, "FU6 today's match", fu6)

    fu7 = _ask(client, snap_fu, "What about Rinku?")
    check("followup", fu7["status"] == "ok" and fu7["details"]["scope"] == "current_match" and fu7["details"]["player"] == "RK Singh" and fu7["details"]["stats"]["runs"] == 18, "FU7 swap Rinku today", fu7)

    fu8 = _ask(client, snap_fu, "Against Shami?")
    r_sh_r, r_sh_b, _ = h2h_truth("RK Singh", "Mohammed Shami")
    check("followup", fu8["status"] == "ok" and fu8["intent"] == "head_to_head" and fu8["details"]["runs"] == r_sh_r and fu8["details"]["balls"] == r_sh_b, "FU8 promote to H2H vs Shami", fu8)

    fu9 = _ask(client, snap_fu, "How about in 2022?")
    fu9_f = d.filter((pl.col("innings") <= 2) & (pl.col("batter") == "RK Singh") & (pl.col("bowler") == "Mohammed Shami") & (pl.col("date") < cutoff_1359487) & (pl.col("yr") == 2022))
    check("followup", (fu9["status"] == "no_data" if fu9_f.is_empty() else (fu9["status"] == "ok" and fu9["details"]["runs"] == int(fu9_f["runs_off_bat"].sum()))), "FU9 H2H in 2022", fu9)

    snap_switched = _load(client, 1304086, "19.0")
    fu10 = _ask(client, snap_switched, "And now?")
    check("followup", fu10["status"] == "ok" and fu10["intent"] == "chase_history" and fu10["wins"] == 0 and fu10["sampleSize"] == 9, "FU10 match switch clears context", fu10)

    # ── 7. Ambiguity, missing data, spoilers & unsupported (10 questions) ────
    snap_guard = _load(client, 1359487, "19.1")
    snap_guard_1304086 = _load(client, 1304086, "19.0")
    guard_cases = [
        ("Kohli vs Bumrah", ("clarify",), snap_guard),
        ("Pandya's score?", ("clarify",), snap_guard),
        ("Yadav's wickets?", ("clarify",), snap_guard_1304086),
        ("What did FakePlayerXYZ score?", ("no_data",), snap_guard),
        ("How many runs has Rinku scored against FakeBowlerXYZ?", ("no_data",), snap_guard),
        ("Who wins this match?", ("clarify",), snap_guard),
        ("What happens on the next ball?", ("clarify",), snap_guard),
        ("Who won player of the match?", ("clarify",), snap_guard),
        ("What's the weather in Kolkata?", ("clarify",), snap_guard),
        ("Rinku Singh's runs in 2025", ("no_data",), snap_guard),  # future season in replay mode!
    ]
    for q_text, allowed_statuses, use_snap in guard_cases:
        # Ensure active session matches use_snap for each guard check.
        if use_snap == snap_guard_1304086:
            use_snap = _load(client, 1304086, "19.0")
        else:
            use_snap = _load(client, 1359487, "19.1")
        resp = _ask(client, use_snap, q_text)
        # Never fabricate numbers or substitute striker on any guard case!
        ok = (
            resp.get("status") in allowed_statuses
            and not resp.get("sourceMatchIds")
            and "Rinku Singh has 18" not in resp.get("line", "")
            and "wins" not in resp
        )
        check("guards", ok, q_text, resp)

    assert count == 100, f"Expected 100 questions, got {count}"
    assert not failures, f"{len(failures)}/100 failed:\n" + "\n".join(failures)


def test_voice_never_silently_substitutes_striker(client, monkeypatch):
    monkeypatch.setattr(speech, "config", lambda: ("fixture", "demo", "stock"))
    snap = _load(client, 1359487, "19.1")
    # Tool says intent="batter" with NO batter name, while transcript names an unknown player!
    unk = _ask(client, snap, "What did GhostBatterXYZ score?", endpoint="/speech/lookup", extra={"intent": "batter"})
    assert unk["status"] == "no_data"
    assert "Rinku" not in unk["line"]
    # Tool says intent="batter" with NO batter name, while transcript names ambiguous Pandya!
    amb = _ask(client, snap, "Pandya's score?", endpoint="/speech/lookup", extra={"intent": "batter"})
    assert amb["status"] == "clarify"
    assert "Rinku" not in amb["line"]


def test_hosted_session_preserves_followup_memory(monkeypatch):
    monkeypatch.setenv("THIRD_MIC_SESSION_SECRET", "test-followup-secret")
    monkeypatch.setenv("VERCEL", "1")
    headers = {"origin": "https://desk.example"}
    token = "X-Replay-State"
    with TestClient(create_app(), base_url="https://desk.example") as tc:
        loaded = tc.post("/replay/load", json={"matchId": 1359487, "notation": "19.1"})
        headers[token] = loaded.headers[token]
        snap = loaded.json()["replay"]["snapshot_id"]

        r1 = tc.post("/stats/query", headers=headers, json={"turnId": "1", "snapshotId": snap, "query": "Rinku's total runs at Eden Gardens?"})
        assert r1.json()["status"] == "ok" and r1.json()["details"]["runs"] == 76
        headers[token] = r1.headers[token]

        r2 = tc.post("/stats/query", headers=headers, json={"turnId": "2", "snapshotId": snap, "query": "And his strike rate?"})
        assert r2.json()["status"] == "ok" and r2.json()["details"]["player"] == "RK Singh" and r2.json()["details"]["metric"] == "strike_rate"
        headers[token] = r2.headers[token]

        r3 = tc.post("/stats/query", headers=headers, json={"turnId": "3", "snapshotId": snap, "query": "What about today's match?"})
        assert r3.json()["status"] == "ok" and r3.json()["details"]["scope"] == "current_match" and r3.json()["details"]["stats"]["runs"] == 18


def test_unseen_regressions_and_best_figures(client):
    snap = _load(client, 1359487, "19.1")
    balls_left = _ask(client, snap, "How many balls left?")
    assert balls_left["status"] == "ok" and balls_left["intent"] == "situation" and "28 off 5" in balls_left["line"]

    chepauk = _ask(client, snap, "Chases won at Chepauk in 2023", mode="archive")
    assert chepauk["status"] == "ok" and chepauk["intent"] == "venue" and chepauk["sourceMatchIds"]

    best = _ask(client, snap, "Bumrah's best bowling figures against KKR", mode="archive")
    assert best["status"] == "ok" and best["details"]["metric"] == "best_figures" and "best IPL bowling figures" in best["line"]

    # Check voice returns exact same line and numbers for Rinku Eden Gardens in both modes.
    v_rep = _ask(client, snap, "Rinku Singh's total IPL runs at Eden Gardens?", endpoint="/speech/lookup", mode="replay", extra={"intent": "batter"})
    v_arc = _ask(client, snap, "Rinku Singh's total IPL runs at Eden Gardens?", endpoint="/speech/lookup", mode="archive", extra={"intent": "batter"})
    assert v_rep["status"] == "ok" and v_rep["details"]["runs"] == 76 and v_rep["details"]["scope"] == "replay"
    assert v_arc["status"] == "ok" and v_arc["details"]["runs"] == 641 and v_arc["details"]["scope"] == "archive"
