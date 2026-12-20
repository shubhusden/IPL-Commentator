"""Private ElevenLabs calls and one-use playback of verified replay lines."""

import os
import secrets
import threading
import time
from pathlib import Path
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
    ticket: str = Field(min_length=16, max_length=100)
    snapshotId: str = Field(min_length=1, max_length=128)


def local_only(request: Request):
    # Only this desk can initiate a paid request, even across localhost ports.
    host = request.headers.get("host", "")
    if (request.url.hostname not in {"localhost", "127.0.0.1", "::1"}
            or request.headers.get("origin") != f"{request.url.scheme}://{host}"
            or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"):
        raise HTTPException(403, "Use the local replay desk.")


def config():
    local = dotenv_values(ENV_PATH, interpolate=False)
    return tuple((os.getenv(k) or local.get(k) or "").strip() for k in (
        "ELEVENLABS_API_KEY", "ELEVENLABS_AGENT_ID", "ELEVENLABS_VOICE_ID"
    ))


class Speech:
    def __init__(self, is_current):
        self.is_current = is_current
        self.http = httpx.Client(base_url="https://api.elevenlabs.io", timeout=6.0)
        self.lock = threading.Lock()
        self.pending = None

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
                self.pending = ticket, result["snapshotId"], time.monotonic() + 12, result["line"]
                result["ticket"] = ticket
        return result

    def play(self, payload: Playback):
        with self.lock:
            if not self.pending or self.pending[:2] != (payload.ticket, payload.snapshotId):
                raise HTTPException(409, "Discarded an old answer.")
            _, snapshot, expiry, line = self.pending
            self.pending = None
        if time.monotonic() > expiry or not self.is_current(snapshot):
            raise HTTPException(409, "Replay moved.")
        key, _, voice = config()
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
