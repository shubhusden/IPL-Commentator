"""Unit and acceptance tests for Third Mic Phase 1 (stats/ core).

Verifies every reference check in docs/REPLAY.md plus failure/edge cases
required by docs/CONTRACT.md and docs/PLAN.md.
"""

from __future__ import annotations

import pytest

from stats import (
    ReplaySession,
    StatsRequest,
    execute_query,
    load_archive,
    resolve_player,
)


@pytest.fixture(scope="module")
def archive():
    return load_archive()


def test_archive_counts(archive):
    assert archive.matches.height == 1243
    assert archive.deliveries.height == 295732
    assert archive.match_players.height == 27909
    # All out at 19.1, so the losing side cannot supply a live five-ball sample.
    table = archive.chase_snapshots
    assert table.filter((table["match_id"] == 336000) & (table["balls_left"] == 5)).is_empty()
    assert table["balls_left"].min() == 1


def test_kkr_replay_19_1_and_19_3_and_prior_finish(archive):
    session = ReplaySession(archive, match_id=1359487)

    # Active state before completion must never leak match winner/outcome.
    s_start = session.seek_to_notation("19.1")
    assert s_start.is_replay is True
    assert s_start.runs == 177
    assert s_start.wickets == 7
    assert s_start.target == 205
    assert s_start.runs_needed == 28
    assert s_start.balls_remaining == 5
    assert s_start.overs_notation == "19.1"
    assert s_start.striker == "RK Singh"
    assert s_start.non_striker == "UT Yadav"
    assert s_start.bowler == "Yash Dayal"
    assert s_start.is_innings_complete is False
    assert s_start.outcome is None

    # Rinku vs Dayal before 2023-04-09
    h2h = execute_query(
        session,
        StatsRequest(
            turn_id="t-h2h",
            snapshot_id=s_start.snapshot_id,
            intent="head_to_head",
            batter="Rinku",
            bowler="Dayal",
        ),
    )
    assert h2h.status == "ok"
    assert h2h.source_match_ids == [1304081]
    assert h2h.details["runs"] == 5
    assert h2h.details["balls"] == 4
    assert h2h.details["dismissals"] == 1
    assert h2h.details["dismissedOnPreviousDelivery"] is True
    assert "Five runs from four balls" in h2h.line
    assert "previous delivery" in h2h.line

    # 28 off 5 chase history at 19.1
    ch_19_1 = execute_query(
        session,
        StatsRequest(
            turn_id="t-191",
            snapshot_id=s_start.snapshot_id,
            intent="chase_history",
        ),
    )
    assert ch_19_1.status == "ok"
    assert ch_19_1.wins == 0
    assert ch_19_1.sample_size == 7
    assert ch_19_1.ties == 0
    assert ch_19_1.source_match_ids == [
        501237,
        598035,
        829751,
        829761,
        829773,
        981009,
        1304109,
    ]
    assert "No wins." in ch_19_1.line

    # Closing line must refuse while chase is still live
    early_close = execute_query(
        session,
        StatsRequest(
            turn_id="t-early-close",
            snapshot_id=s_start.snapshot_id,
            intent="closing_line",
        ),
    )
    assert early_close.status == "no_data"

    # Advance two sixes to 19.3 (16 off 3)
    s_mid = session.step(2)
    assert s_mid.snapshot_id != s_start.snapshot_id
    assert s_mid.overs_notation == "19.3"
    assert s_mid.runs == 189
    assert s_mid.wickets == 7
    assert s_mid.runs_needed == 16
    assert s_mid.balls_remaining == 3
    assert s_mid.striker == "RK Singh"

    # Old snapshot ID must be rejected as stale
    stale = execute_query(
        session,
        StatsRequest(
            turn_id="t-stale",
            snapshot_id=s_start.snapshot_id,
            intent="chase_history",
        ),
    )
    assert stale.status == "stale"
    assert stale.wins is None
    assert stale.sample_size is None
    assert stale.source_match_ids == []

    # 16 off 3 chase history at 19.3
    ch_19_3 = execute_query(
        session,
        StatsRequest(
            turn_id="t-193",
            snapshot_id=s_mid.snapshot_id,
            intent="chase_history",
        ),
    )
    assert ch_19_3.status == "ok"
    assert ch_19_3.wins == 1
    assert ch_19_3.sample_size == 10
    assert ch_19_3.ties == 0
    assert 981005 in ch_19_3.source_match_ids
    assert "Dhoni" in ch_19_3.line
    assert "Pune" in ch_19_3.line
    assert "2016" in ch_19_3.line

    # Prior finish for 981005 (must be in prior evidence)
    pf = execute_query(
        session,
        StatsRequest(
            turn_id="t-pf",
            snapshot_id=s_mid.snapshot_id,
            intent="prior_finish",
            reference_match_id=981005,
        ),
    )
    assert pf.status == "ok"
    assert pf.source_match_ids == [981005]
    assert pf.line == "Four, six, six against Punjab."
    # Final over of 981005 has 7 rows because of a wide (6 legal balls)
    assert pf.details["finalOverRows"] == 7
    assert pf.details["finalOverLegalBalls"] == 6

    # Advance to end -> 207/7, won by 3 wickets, closing line unlocked
    s_end = session.step(3)
    assert s_end.is_innings_complete is True
    assert s_end.is_chase_won is True
    assert s_end.runs == 207
    assert s_end.wickets == 7
    assert s_end.outcome == "won by 3 wickets"

    closing = execute_query(
        session,
        StatsRequest(
            turn_id="t-close",
            snapshot_id=s_end.snapshot_id,
            intent="closing_line",
        ),
    )
    assert closing.status == "ok"
    assert closing.source_match_ids == [1304081, 1359487]
    assert (
        closing.line
        == "Dayal dismissed Rinku the last time they met. His next five balls to Rinku all went for six."
    )


def test_gt_srh_second_match_replay(archive):
    session = ReplaySession(archive, match_id=1304086)
    s_19 = session.seek_to_notation("19.0")
    assert s_19.runs == 174
    assert s_19.wickets == 5
    assert s_19.target == 196
    assert s_19.runs_needed == 22
    assert s_19.balls_remaining == 6
    assert s_19.outcome is None

    ch = execute_query(
        session,
        StatsRequest(
            turn_id="t-gt",
            snapshot_id=s_19.snapshot_id,
            intent="chase_history",
        ),
    )
    assert ch.status == "ok"
    assert ch.wins == 0
    assert ch.sample_size == 9
    assert ch.ties == 0

    seq = []
    for _ in range(6):
        st = session.step(1)
        assert st.last_delivery is not None
        seq.append(st.last_delivery.runs_off_bat)
    assert seq == [6, 1, 6, 0, 6, 6]
    assert st.is_innings_complete is True
    assert st.outcome == "won by 5 wickets"


def test_snapshot_id_rotates_when_returning_to_same_ball(archive):
    session = ReplaySession(archive, match_id=1359487)
    s1 = session.seek_to_notation("19.1")
    session.seek_to_notation("19.3")
    s2 = session.seek_to_notation("19.1")
    assert s1.cursor == s2.cursor
    assert s1.snapshot_id != s2.snapshot_id


def test_match_switch_clears_prior_references(archive):
    session = ReplaySession(archive, match_id=1359487)
    s_mid = session.seek_to_notation("19.3")
    ch = execute_query(
        session,
        StatsRequest(turn_id="t-1", snapshot_id=s_mid.snapshot_id, intent="chase_history"),
    )
    assert 981005 in ch.source_match_ids
    assert 981005 in session.allowed_reference_match_ids

    s_other = session.load_match(1304086)
    assert len(session.allowed_reference_match_ids) == 0

    blocked = execute_query(
        session,
        StatsRequest(
            turn_id="t-2",
            snapshot_id=s_other.snapshot_id,
            intent="prior_finish",
            reference_match_id=981005,
        ),
    )
    assert blocked.status == "error"
    assert blocked.source_match_ids == []


def test_wide_in_final_over_does_not_consume_legal_ball(archive):
    session = ReplaySession(archive, match_id=981005)
    s_before_wide = session.seek_to_notation("19.1")
    assert s_before_wide.legal_balls_bowled == 115

    # Next delivery row is a wide: legal ball count and overs notation stay at 19.1.
    s_after_wide = session.step(1)
    assert s_after_wide.last_delivery is not None
    assert s_after_wide.last_delivery.is_wide is True
    assert s_after_wide.last_delivery.is_legal is False
    assert s_after_wide.legal_balls_bowled == 115
    assert s_after_wide.overs_notation == "19.1"
    assert s_after_wide.runs_needed == s_before_wide.runs_needed - 1
    assert s_after_wide.balls_remaining == s_before_wide.balls_remaining


def test_noball_does_not_consume_legal_ball(archive):
    # Find any second-innings no-ball delivery dynamically in the archive.
    nb_row = (
        archive.deliveries.filter(
            (archive.deliveries["innings"] == 2) & (archive.deliveries["noballs"] > 0)
        )
        .head(1)
        .row(0, named=True)
    )
    mid = int(nb_row["match_id"])
    session = ReplaySession(archive, match_id=mid)
    deliveries = archive.get_innings_deliveries(mid, innings=2)
    nb_idx = next(r.index for r in deliveries if r.noballs > 0)

    before = session.seek_to_cursor(nb_idx - 1)
    after = session.step(1)
    assert after.last_delivery is not None
    assert after.last_delivery.is_noball is True
    assert after.last_delivery.is_legal is False
    assert after.legal_balls_bowled == before.legal_balls_bowled
    assert after.balls_remaining == before.balls_remaining
    assert after.runs == before.runs + int(nb_row["total_runs"])


def test_ambiguous_name_unknown_name_and_zero_sample(archive):
    session = ReplaySession(archive, match_id=1359487)
    s = session.seek_to_notation("19.1")

    # Ambiguous name not uniquely in active roster -> clarify
    amb = resolve_player(
        "Sharma",
        active_roster=["R Ashwin"],
        historical_players=["I Sharma", "MM Sharma", "RG Sharma", "S Sharma"],
    )
    assert amb.status == "clarify"
    assert len(amb.candidates) >= 2

    # Unknown name -> no_data
    unk = execute_query(
        session,
        StatsRequest(
            turn_id="t-unk",
            snapshot_id=s.snapshot_id,
            intent="head_to_head",
            batter="Nonexistent Player XYZ",
            bowler="Dayal",
        ),
    )
    assert unk.status == "no_data"
    assert unk.source_match_ids == []

    # Guaranteed zero-sample historical state: match 1422126 (278 off 119 at 0.1)
    session.load_match(1422126)
    st_zero = session.seek_to_cursor(1)
    assert st_zero.runs_needed == 278
    assert st_zero.balls_remaining == 119
    no_samp = execute_query(
        session,
        StatsRequest(
            turn_id="t-zero",
            snapshot_id=st_zero.snapshot_id,
            intent="chase_history",
        ),
    )
    assert no_samp.status == "no_data"
    assert no_samp.sample_size == 0
    assert no_samp.wins == 0
    assert no_samp.source_match_ids == []
    assert "No earlier chases" in no_samp.line

    # Verify contract dict strips numerical stats on clarify/stale/error
    cl = execute_query(
        session,
        StatsRequest(
            turn_id="t-cl",
            snapshot_id=st_zero.snapshot_id,
            intent="head_to_head",
            batter="Sharma",
            bowler="Dayal",
        ),
    )
    cl_dict = cl.to_contract_dict()
    assert cl_dict["status"] in ("clarify", "no_data")
    assert "wins" not in cl_dict
    assert "sampleSize" not in cl_dict
    assert cl_dict["sourceMatchIds"] == []


def test_no_future_match_in_prior_finish_or_invalid_intent(archive):
    session = ReplaySession(archive, match_id=1359487)
    s = session.seek_to_notation("19.1")

    unreferenced = execute_query(
        session,
        StatsRequest(
            turn_id="t-unref",
            snapshot_id=s.snapshot_id,
            intent="prior_finish",
            reference_match_id=1535465,  # future 2026 match
        ),
    )
    assert unreferenced.status == "error"
    assert unreferenced.source_match_ids == []

    bad_intent = execute_query(
        session,
        StatsRequest(
            turn_id="t-bad",
            snapshot_id=s.snapshot_id,
            intent="SELECT * FROM matches",
        ),
    )
    assert bad_intent.status == "error"
    assert bad_intent.source_match_ids == []
    assert bad_intent.wins is None


def test_retired_hurt_and_run_out_counting_rules(archive):
    rh = archive.deliveries.filter(archive.deliveries["wicket_type"] == "retired hurt")
    assert rh.height > 0
    assert int(rh["is_wicket_lost"].sum()) == 0
    assert int(rh["is_bowler_wicket"].sum()) == 0

    ro_out = archive.deliveries.filter(archive.deliveries["wicket_type"] == "retired out")
    assert ro_out.height > 0
    assert int(ro_out["is_wicket_lost"].sum()) == ro_out.height
    assert int(ro_out["is_bowler_wicket"].sum()) == 0

    run_out = archive.deliveries.filter(archive.deliveries["wicket_type"] == "run out")
    assert run_out.height > 0
    assert int(run_out["is_wicket_lost"].sum()) == run_out.height
    assert int(run_out["is_bowler_wicket"].sum()) == 0
