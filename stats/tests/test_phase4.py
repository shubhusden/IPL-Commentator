"""Phase 4 regression tests: tie phrasing, aliases, follow-ups, and future refusal."""

from __future__ import annotations

import pytest

from stats import ReplaySession, StatsRequest, execute_query, load_archive


@pytest.fixture(scope="module")
def archive():
    return load_archive()


def test_single_win_chase_line_reports_separate_ties(archive):
    session = ReplaySession(archive, match_id=1304086)
    s_191 = session.seek_to_notation("19.1")
    r_191 = execute_query(
        session, StatsRequest("t-191", s_191.snapshot_id, "chase_history")
    )
    assert r_191.status == "ok"
    assert r_191.wins == 1
    assert r_191.sample_size == 16
    assert r_191.ties == 2
    assert "two ties" in r_191.line.lower()

    s_193 = session.seek_to_notation("19.3")
    r_193 = execute_query(
        session, StatsRequest("t-193", s_193.snapshot_id, "chase_history")
    )
    assert r_193.status == "ok"
    assert r_193.wins == 1
    assert r_193.sample_size == 10
    assert r_193.ties == 2
    assert "two ties" in r_193.line.lower()


def test_spoken_aliases_resolve_cleanly(archive):
    session = ReplaySession(archive, match_id=1359487)
    s = session.seek_to_notation("19.0")
    r = execute_query(
        session,
        StatsRequest(
            "t-dre",
            s.snapshot_id,
            "head_to_head",
            batter="Dre Russ",
            bowler="Shami",
        ),
    )
    assert r.status == "ok"
    assert r.details["batter"] == "AD Russell"
    assert r.details["bowler"] == "Mohammed Shami"
    assert r.details["runs"] == 88
    assert r.details["balls"] == 35

    no_meet = execute_query(
        session,
        StatsRequest(
            "t-sh",
            s.snapshot_id,
            "head_to_head",
            batter="Shardul Thakur",
            bowler="Yash Dayal",
        ),
    )
    assert no_meet.status == "no_data"
    assert no_meet.source_match_ids == []

    session.load_match(1304086)
    s2 = session.seek_to_notation("19.0")
    no_meet2 = execute_query(
        session,
        StatsRequest(
            "t-mj",
            s2.snapshot_id,
            "head_to_head",
            batter="Tewatia",
            bowler="Marco Jansen",
        ),
    )
    assert no_meet2.status == "no_data"
    assert no_meet2.source_match_ids == []


def test_chase_history_before_finish_and_rewind_clears(archive):
    session = ReplaySession(archive, match_id=1359487)
    s_193 = session.seek_to_notation("19.3")
    ch = execute_query(
        session, StatsRequest("t-c", s_193.snapshot_id, "chase_history")
    )
    assert 981005 in ch.source_match_ids
    pf = execute_query(
        session,
        StatsRequest("t-pf", s_193.snapshot_id, "prior_finish", reference_match_id=981005),
    )
    assert pf.status == "ok"
    assert pf.line == "Four, six, six against Punjab."

    s_191 = session.seek_to_notation("19.1")
    blocked = execute_query(
        session,
        StatsRequest("t-b", s_191.snapshot_id, "prior_finish", reference_match_id=981005),
    )
    assert blocked.status == "error"
    assert blocked.source_match_ids == []
