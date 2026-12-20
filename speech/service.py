"""Private ElevenLabs calls and one-use playback of verified replay lines."""

import os
import secrets
import threading
import time
from collections import deque
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx
from dotenv import dotenv_values
from fastapi import HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask
from pydantic import BaseModel, ConfigDict, Field

ENV_PATH = Path(__file__).resolve().parents[1] / ".env"
NO_STORE = {"Cache-Control": "no-store"}


class Playback(BaseModel):
    model_config = ConfigDict(extra="forbid")
    voice: Literal["vidhita", "vikram"] = "vidhita"
    ticket: str = Field(min_length=16, max_length=100)
    snapshotId: str = Field(min_length=1, max_length=128)


class Greeting(BaseModel):
    model_config = ConfigDict(extra="forbid")
    voice: Literal["vidhita", "vikram"] = "vikram"
    phrase: Literal["hi_there"] = "hi_there"


_GREET_PHRASES = {"hi_there": "Hi there!"}


# Limit paid requests on each hosted worker. Account limits still apply across workers.
_usage = {}
_usage_lock = threading.Lock()


def require_desk(request: Request):
    hosted = bool(os.getenv("VERCEL"))
    host = request.headers.get("host", "")
    scheme = "https" if hosted else request.url.scheme
    if ((not hosted and request.url.hostname not in {"localhost", "127.0.0.1", "::1"})
            or request.headers.get("origin") != f"{scheme}://{host}"
            or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"):
        raise HTTPException(403, "Use voice from the replay desk.")

    if hosted and request.url.path in {"/speech/session", "/speech/audio", "/speech/greet"}:
        # Vercel sets this header at the edge. Retain only recent request times in memory.
        address = request.headers.get("x-vercel-forwarded-for") or request.client.host
        key = (address, request.url.path)
        now = time.monotonic()
        with _usage_lock:
            for entry, times in list(_usage.items()):
                if times[-1] <= now - 60:
                    del _usage[entry]
            recent = _usage.setdefault(key, deque())
            while recent and recent[0] <= now - 60:
                recent.popleft()
            if len(recent) >= 15:
                raise HTTPException(429, "Voice is busy. Try again in a minute or use text.")
            recent.append(now)


def config():
    local = dotenv_values(ENV_PATH, interpolate=False)
    return tuple((os.getenv(k) or local.get(k) or "").strip() for k in (
        "ELEVENLABS_API_KEY", "ELEVENLABS_AGENT_ID", "ELEVENLABS_VOICE_ID"
    ))


def voice_id_for(name: Literal["vidhita", "vikram"]) -> str:
    key, _, default_voice = config()
    if name == "vikram":
        local = dotenv_values(ENV_PATH, interpolate=False)
        vikram = (os.getenv("ELEVENLABS_VIKRAM_ID") or local.get("ELEVENLABS_VIKRAM_ID") or "").strip()
        if not vikram:
            raise HTTPException(503, "Vikram is unavailable. Choose Vidhita.")
        return vikram
    return default_voice


class Speech:
    def __init__(self, is_current):
        self.is_current = is_current
        self.http = httpx.Client(base_url="https://api.elevenlabs.io", timeout=6.0)
        self.lock = threading.Lock()
        self.pending = None
        self._greet_cache: dict[tuple[str, str], bytes] = {}

    def _send(self, method, path, key, *, stream=False, **kwargs):
        if not key:
            raise HTTPException(503, "Set up ElevenLabs in the server .env file.")
        try:
            request = self.http.build_request(method, path, headers={"xi-api-key": key}, **kwargs)
            response = self.http.send(request, stream=stream)
        except httpx.HTTPError:
            raise HTTPException(502, "ElevenLabs unreachable. Text is available.") from None
        if not response.is_success:
            response.close()
            reason = {
                401: "Check ElevenAgents Write, Text to Speech access and available credits.",
                403: "Check ElevenLabs key permissions.",
                404: "Check the ElevenLabs agent and voice IDs.",
                429: "ElevenLabs limit reached. Try again later.",
            }.get(response.status_code, "ElevenLabs unavailable. Try text.")
            raise HTTPException(502, reason)
        return response

    def connect(self, response: Response):
        response.headers.update(NO_STORE)
        key, agent, voice = config()
        if not all((key, agent, voice)):
            raise HTTPException(503, "Set up ElevenLabs in the server .env file.")
        payload = self._send("GET", "/v1/convai/conversation/get-signed-url", key,
                             params={"agent_id": agent})
        try:
            url = payload.json()["signed_url"]
            parsed = urlsplit(url)
            if parsed.scheme == "wss" and parsed.hostname == "api.elevenlabs.io":
                return {"url": url}
        except (KeyError, TypeError, ValueError):
            pass
        raise HTTPException(502, "Invalid voice session. Try text.")

    def offer(self, result):
        """One desk, one short-lived line. Never accept arbitrary speech text."""
        with self.lock:
            self.pending = None
            if result["status"] in {"ok", "no_data", "clarify", "error"}:
                ticket = secrets.token_urlsafe(24)
                self.pending = ticket, result["snapshotId"], time.time() + 12, result["line"]
                result["ticket"] = ticket
        return result

    async def transcribe(self, request: Request):
        """Transcribe short browser-recorded audio with ElevenLabs Scribe when configured."""
        key, _, _ = config()
        if not key:
            raise HTTPException(503, "Set ELEVENLABS_API_KEY in .env for server transcription.")
        content_type = (request.headers.get("content-type") or "audio/webm").split(";", 1)[0].strip().lower()
        if not content_type.startswith(("audio/", "video/webm", "application/octet-stream")):
            raise HTTPException(415, "Send audio data for transcription.")
        body = await request.body()
        if not body:
            raise HTTPException(400, "Empty audio clip.")
        if len(body) > 5 * 1024 * 1024:
            raise HTTPException(413, "Audio clip too large (max 5 MB).")
        ext = "webm"
        if "ogg" in content_type:
            ext = "ogg"
        elif "mp4" in content_type or "m4a" in content_type:
            ext = "m4a"
        elif "wav" in content_type:
            ext = "wav"
        resp = self._send(
            "POST",
            "/v1/speech-to-text",
            key,
            data={"model_id": "scribe_v1", "language_code": "eng"},
            files={"file": (f"clip.{ext}", body, content_type)},
        )
        try:
            text = (resp.json().get("text") or "").strip()
        except ValueError:
            text = ""
        finally:
            resp.close()
        return {"text": text}

    def play(self, payload: Playback):
        with self.lock:
            if not self.pending or self.pending[:2] != (payload.ticket, payload.snapshotId):
                raise HTTPException(409, "Discarded an old answer.")
            _, snapshot, expiry, line = self.pending
            self.pending = None
        if time.time() > expiry or not self.is_current(snapshot):
            raise HTTPException(409, "Replay moved.")
        key, _, _ = config()
        voice = voice_id_for(payload.voice)
        audio = self._send("POST", f"/v1/text-to-speech/{voice}/stream", key, stream=True,
                           params={"output_format": "pcm_24000"},
                           json={"text": line, "model_id": "eleven_flash_v2_5",
                                 "language_code": "en", "voice_settings": {"speed": 1.1}})
        if not self.is_current(snapshot):
            audio.close()
            raise HTTPException(409, "Replay moved.")
        if not audio.headers.get("content-type", "").startswith(("audio/", "application/octet-stream")):
            audio.close()
            raise HTTPException(502, "No audio. Read the verified line.")

        def chunks():
            for chunk in audio.iter_bytes(chunk_size=4096):
                if not self.is_current(snapshot):
                    break
                yield chunk

        return StreamingResponse(chunks(), media_type="audio/pcm", headers=NO_STORE,
                                 background=BackgroundTask(audio.close))

    def greet(self, payload: Greeting):
        """Serve a cached, allowlisted wake reply as 24 kHz PCM (no arbitrary text)."""
        cache_key = (payload.voice, payload.phrase)
        with self.lock:
            cached = self._greet_cache.get(cache_key)
        if cached:
            return Response(cached, media_type="audio/pcm", headers=NO_STORE)
        key, _, _ = config()
        voice = voice_id_for(payload.voice)
        audio = self._send("POST", f"/v1/text-to-speech/{voice}/stream", key, stream=True,
                           params={"output_format": "pcm_24000"},
                           json={"text": _GREET_PHRASES[payload.phrase], "model_id": "eleven_flash_v2_5",
                                 "language_code": "en", "voice_settings": {"speed": 1.05}})
        try:
            if not audio.headers.get("content-type", "").startswith(("audio/", "application/octet-stream")):
                raise HTTPException(502, "No audio.")
            data = audio.read()
        finally:
            audio.close()
        if not data or len(data) % 2:
            raise HTTPException(502, "Incomplete greeting audio.")
        with self.lock:
            self._greet_cache[cache_key] = data
        return Response(data, media_type="audio/pcm", headers=NO_STORE)
