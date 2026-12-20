"""Backend-only tests for open-air speaker/mic echo suppression and PCM tail drain."""

from __future__ import annotations

from fastapi.testclient import TestClient

from speech.service import PCM_BYTES_PER_MS, Playback, Speech
from stats.api import create_app
from stats.vikram import is_self_echo


def test_is_self_echo_catches_speaker_bleed_and_preserves_commands():
    last = "Two matches in 2018: April 10 in Chennai, and May 3 in Kolkata. Which date should I load?"
    # Full and partial speaker echo should be suppressed
    assert is_self_echo(last, last) is True
    assert is_self_echo("April 10 in Chennai, and May 3", last) is True
    assert is_self_echo("two matches in 2018 april 10 chennai", last) is True
    # Valid short selections and controls must NEVER be suppressed
    assert is_self_echo("April 10th", last) is False
    assert is_self_echo("May 3rd", last) is False
    assert is_self_echo("Chennai", last) is False
    assert is_self_echo("first one", last) is False
    assert is_self_echo("next ball", last) is False
    assert is_self_echo("score", last) is False
    assert is_self_echo("repeat", last) is False
    assert is_self_echo("sources", last) is False
    assert is_self_echo("stop", last) is False
    assert is_self_echo("take me to April 10 in Chennai", last) is False


def test_voice_turn_ignores_self_echo_without_losing_pending_or_billing(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-key")
    monkeypatch.setenv("ELEVENLABS_VIKRAM_ID", "test-vikram")
    app = create_app(default_match_id=1359487, default_notation="19.1")
    with TestClient(app) as client:
        # Step 1: Far-field built-in-mic wake with filler + misheard name
        w = client.post("/voice/turn", json={"turnId": "t1", "text": "uh hello bikram", "awake": False})
        assert w.status_code == 200
        wd = w.json()
        assert wd["action"] == "wake" and wd["awake"] is True
        assert wd["ticket"]

        # Step 2: Echo of Vikram's own greeting is silently ignored with zero TTS ticket
        echo = client.post(
            "/voice/turn",
            json={
                "turnId": "t2",
                "text": wd["spoken"],
                "awake": True,
                "lastSpoken": wd["spoken"],
            },
        )
        assert echo.status_code == 200
        ed = echo.json()
        assert ed["action"] == "echo_ignored"
        assert ed["echoIgnored"] is True
        assert ed["spoken"] == ""
        assert "ticket" not in ed or not ed["ticket"]

        # Step 3: List matches, then echo the list -> pendingMatchIds stay intact for selection
        lst = client.post(
            "/voice/turn",
            json={"turnId": "t3", "text": "um take me to CSK vs KKR 2018", "awake": True},
        )
        assert lst.status_code == 200
        ld = lst.json()
        pending = [m["matchId"] for m in ld["pendingMatches"]]
        assert pending == [1136565, 1136593]

        echo2 = client.post(
            "/voice/turn",
            json={
                "turnId": "t4",
                "text": ld["spoken"],
                "awake": True,
                "pendingMatchIds": pending,
                "lastSpoken": ld["spoken"],
            },
        )
        e2d = echo2.json()
        assert e2d["action"] == "echo_ignored"
        assert [m["matchId"] for m in e2d["pendingMatches"]] == pending

        # Step 4: Follow-up selection still works right after ignored echo
        pick = client.post(
            "/voice/turn",
            json={
                "turnId": "t5",
                "text": "April 10th",
                "awake": True,
                "pendingMatchIds": [m["matchId"] for m in e2d["pendingMatches"]],
                "lastSpoken": ld["spoken"],
            },
        )
        pd = pick.json()
        assert pd["action"] == "load_match"
        assert pd["desk"]["replay"]["match_id"] == 1136565
        assert pd["desk"]["replay"]["overs_notation"] == "18.0"


def test_speech_stream_appends_silent_tail_for_speakers(monkeypatch):
    speech = Speech(is_current=lambda _snap: True)
    result = speech.offer({"line": "Hi there!", "snapshotId": "snap_1", "status": "ok"})
    sample_pcm = b"\x01\x00" * 16

    class _FakeAudio:
        headers = {"content-type": "audio/pcm"}

        def iter_bytes(self, chunk_size=4096):
            yield sample_pcm

        def close(self):
            pass

    monkeypatch.setattr("speech.service.config", lambda: ("key", "agent", "voice"))
    monkeypatch.setattr(speech, "_send", lambda *args, **kwargs: _FakeAudio())
    resp = speech.play(Playback(ticket=result["ticket"], snapshotId="snap_1", voice="vidhita", tailSilenceMs=250))
    # TestClient/anyio collects StreamingResponse via sync helper; iterate generator cleanly.
    import asyncio

    async def _collect():
        parts = []
        async for chunk in resp.body_iterator:
            parts.append(chunk)
        return b"".join(parts)

    body = asyncio.run(_collect())
    assert body.startswith(sample_pcm)
    assert body.endswith(b"\x00" * (250 * PCM_BYTES_PER_MS))
    assert len(body) == len(sample_pcm) + 12000
    assert len(body) % 2 == 0

    # Default tailSilenceMs=0 keeps existing byte-for-byte streaming contract intact.
    res2 = speech.offer({"line": "Hi there!", "snapshotId": "snap_1", "status": "ok"})
    resp2 = speech.play(Playback(ticket=res2["ticket"], snapshotId="snap_1", voice="vidhita"))

    async def _collect2():
        parts = []
        async for chunk in resp2.body_iterator:
            parts.append(chunk)
        return b"".join(parts)

    assert asyncio.run(_collect2()) == sample_pcm
