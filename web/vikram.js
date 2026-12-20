// Vikram · Hands-free voice-first controller for Third Mic ("No screens allowed").
// Supports:
//   1. Browser Web Speech API (SpeechRecognition + speechSynthesis) in Chrome/Edge (zero key)
//   2. Automatic ElevenLabs Scribe STT (/speech/transcribe) + Vikram PCM TTS when configured
//   3. Live mic level meter, fuzzy wake-word matching, silent-loop detection & clear diagnostics

const $ = id => document.getElementById(id);
const WAKE_RE = /\b(?:vikr[au]m|vicr[au]m|bikr[au]m|wikr[au]m|vikrm|bickr[au]m|wickr[au]m|vi\s*kram|vik\s*ram)\b/i;
const LANG_FALLBACKS = ["en-IN", "en-US", ""];

export function bindVikram({ deskFetch, onDeskSync, getMode, setMode }) {
  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  let rec = null;
  let sttMode = SpeechRec ? "browser" : "scribe";
  let langIdx = 0;
  let micEnabled = false;
  let awake = false;
  let speaking = false;
  let recording = false;
  let pendingMatchIds = [];
  let lastSpoken = "";
  let lastSources = [];
  let vikramConfigured = false;
  let sttConfigured = false;
  let audioCtx = null;
  let micStream = null;
  let micSource = null;
  let analyser = null;
  let meterRaf = 0;
  let mediaRecorder = null;
  let recordChunks = [];
  let recordTimer = null;
  let recordSilenceMs = 0;
  let recordHeardSpeech = false;
  let activeAbort = null;
  let activeAudioSrc = null;
  let restartTimer = null;
  let startWatchdog = null;
  let silentEndCount = 0;
  let noSpeechCount = 0;
  let lastFinalText = "";
  let lastFinalAt = 0;
  let turnCounter = 0;

  const orb = () => $("vikram-orb");
  const setState = (phase, label, detail = "") => {
    const el = orb();
    if (el) el.dataset.phase = phase;
    $("vikram-status").textContent = label;
    if (detail !== null) $("vikram-heard").textContent = detail;
  };
  const showHint = (message = "", showCopy = false) => {
    const hint = $("vikram-hint");
    const copy = $("vikram-copy-url");
    if (hint) {
      hint.textContent = message;
      hint.hidden = !message;
    }
    if (copy) copy.hidden = !showCopy;
  };
  const updateEngineLabel = () => {
    const el = $("vikram-engine");
    if (!el) return;
    if (vikramConfigured && sttMode === "scribe") {
      el.textContent = "Voice engine: ElevenLabs Scribe + Vikram";
    } else if (vikramConfigured) {
      el.textContent = "Voice engine: Browser mic + ElevenLabs Vikram";
    } else if (sttConfigured && sttMode === "scribe") {
      el.textContent = "Voice engine: ElevenLabs Scribe + browser voice";
    } else {
      el.textContent = "Voice engine: Browser speech (no key required)";
    }
  };
  const setMicUi = active => {
    const btn = $("vikram-mic-btn");
    const label = $("vikram-mic-label");
    if (btn) btn.setAttribute("aria-pressed", String(active));
    if (!label) return;
    if (!active) label.textContent = "Enable Mic";
    else if (sttMode === "scribe") label.textContent = recording ? "Send Voice" : "Speak Now";
    else label.textContent = "Mic On · Listening";
  };

  function beep(freq = 520, dur = 0.08, vol = 0.05) {
    try {
      const ctx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
      audioCtx = ctx;
      if (ctx.state === "suspended") return;
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.value = freq;
      gain.gain.value = vol;
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      gain.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + dur);
      osc.stop(ctx.currentTime + dur);
    } catch {}
  }

  async function refreshStatus() {
    try {
      const res = await fetch("/speech/status", { cache: "no-store" });
      if (res.ok) {
        const data = await res.json();
        vikramConfigured = Boolean(data.vikramConfigured);
        sttConfigured = Boolean(data.sttConfigured);
        if (!SpeechRec && sttConfigured) sttMode = "scribe";
        updateEngineLabel();
      }
    } catch {}
  }

  function stopMeter() {
    if (meterRaf) {
      cancelAnimationFrame(meterRaf);
      meterRaf = 0;
    }
    const meter = $("vikram-meter");
    const fill = $("vikram-meter-fill");
    if (fill) fill.style.width = "0%";
    if (meter) meter.hidden = true;
  }

  function stopMicStream() {
    stopMeter();
    try { micSource?.disconnect(); } catch {}
    micSource = null;
    analyser = null;
    micStream?.getTracks().forEach(t => t.stop());
    micStream = null;
  }

  function startMeterLoop() {
    if (!analyser) return;
    const meter = $("vikram-meter");
    const fill = $("vikram-meter-fill");
    if (meter) meter.hidden = false;
    const data = new Uint8Array(analyser.fftSize);
    let lastTick = performance.now();

    const tick = now => {
      if (!analyser) return;
      analyser.getByteTimeDomainData(data);
      let sum = 0;
      for (let i = 0; i < data.length; i++) {
        const v = (data[i] - 128) / 128;
        sum += v * v;
      }
      const rms = Math.sqrt(sum / data.length);
      const pct = Math.min(100, Math.round(rms * 340));
      if (fill) fill.style.width = `${pct}%`;

      // Simple silence auto-stop while recording for ElevenLabs Scribe mode.
      const dt = now - lastTick;
      lastTick = now;
      if (recording && mediaRecorder && mediaRecorder.state === "recording") {
        if (rms > 0.035) {
          recordHeardSpeech = true;
          recordSilenceMs = 0;
        } else if (recordHeardSpeech) {
          recordSilenceMs += dt;
          if (recordSilenceMs >= 1350) {
            stopScribeRecording(false);
          }
        }
      }
      meterRaf = requestAnimationFrame(tick);
    };
    meterRaf = requestAnimationFrame(tick);
  }

  async function ensureMicStream() {
    if (!navigator.mediaDevices?.getUserMedia) {
      const err = new Error("Microphone API unavailable in this browser. Open http://127.0.0.1:8765 in Chrome or Edge.");
      err.name = "UnsupportedError";
      throw err;
    }
    if (micStream && micStream.getAudioTracks().some(t => t.readyState === "live")) {
      return micStream;
    }
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    });
    micStream = stream;
    try {
      audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
      if (audioCtx.state === "suspended") await audioCtx.resume();
      micSource = audioCtx.createMediaStreamSource(stream);
      analyser = audioCtx.createAnalyser();
      analyser.fftSize = 512;
      micSource.connect(analyser);
      startMeterLoop();
    } catch {}
    return stream;
  }

  function stopSpeaking() {
    activeAbort?.abort();
    activeAbort = null;
    try { activeAudioSrc?.stop(); } catch {}
    activeAudioSrc = null;
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    speaking = false;
  }

  function stopRecognition() {
    clearTimeout(restartTimer);
    restartTimer = null;
    clearTimeout(startWatchdog);
    startWatchdog = null;
    if (rec) {
      try {
        rec.onstart = rec.onaudiostart = rec.onresult = rec.onend = rec.onerror = null;
        rec.abort();
      } catch {}
      rec = null;
    }
  }

  function stopScribeRecording(cancel = false) {
    clearTimeout(recordTimer);
    recordTimer = null;
    recording = false;
    const mr = mediaRecorder;
    mediaRecorder = null;
    if (mr && mr.state !== "inactive") {
      if (cancel) {
        mr.ondataavailable = mr.onstop = null;
        recordChunks = [];
      }
      try { mr.stop(); } catch {}
    }
    setMicUi(micEnabled);
  }

  function pickVoice() {
    const voices = window.speechSynthesis?.getVoices?.() || [];
    return (
      voices.find(v => /en[-_]?IN/i.test(v.lang) && /male|ravi|prabhat|rishabh|google/i.test(v.name)) ||
      voices.find(v => /en[-_]?IN/i.test(v.lang)) ||
      voices.find(v => /^en/i.test(v.lang) && /daniel|george|ravi|google uk english male/i.test(v.name)) ||
      voices.find(v => /^en/i.test(v.lang)) ||
      null
    );
  }

  async function speakBrowser(text) {
    if (!("speechSynthesis" in window) || !text) return;
    await new Promise(resolve => {
      const utt = new SpeechSynthesisUtterance(text);
      const voice = pickVoice();
      if (voice) utt.voice = voice;
      utt.lang = voice?.lang || "en-IN";
      utt.rate = 1.04;
      utt.pitch = 1.0;
      utt.onend = utt.onerror = () => resolve();
      window.speechSynthesis.cancel();
      window.speechSynthesis.speak(utt);
    });
  }

  async function speakElevenLabs(ticket, snapshotId, signal) {
    const res = await deskFetch("/speech/audio", {
      method: "POST",
      signal,
      cache: "no-store",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ticket, snapshotId, voice: "vikram" }),
    });
    if (!res.ok) throw new Error("ElevenLabs fallback");
    const ctx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    audioCtx = ctx;
    if (ctx.state === "suspended") await ctx.resume();
    const buf = await res.arrayBuffer();
    if (signal.aborted) return;
    const samples = new Int16Array(buf);
    const audioBuf = ctx.createBuffer(1, samples.length, 24000);
    const channel = audioBuf.getChannelData(0);
    for (let i = 0; i < samples.length; i++) channel[i] = samples[i] / 32768;
    await new Promise(resolve => {
      const src = ctx.createBufferSource();
      src.buffer = audioBuf;
      src.connect(ctx.destination);
      activeAudioSrc = src;
      src.onended = () => { activeAudioSrc = null; resolve(); };
      src.start();
    });
  }

  async function speakText(text, ticket, snapshotId) {
    stopSpeaking();
    stopRecognition();
    stopScribeRecording(true);
    speaking = true;
    setState("speaking", "Vikram speaking…", null);
    $("vikram-stop").disabled = false;

    const controller = new AbortController();
    activeAbort = controller;
    try {
      if (vikramConfigured && ticket && snapshotId) {
        try {
          await speakElevenLabs(ticket, snapshotId, controller.signal);
        } catch {
          if (!controller.signal.aborted) await speakBrowser(text);
        }
      } else {
        await speakBrowser(text);
      }
    } finally {
      if (activeAbort === controller) activeAbort = null;
      speaking = false;
      $("vikram-stop").disabled = true;
      if (micEnabled) {
        if (sttMode === "browser") {
          restartTimer = setTimeout(startRecognition, 260);
        } else {
          setMicUi(true);
          setState(awake ? "idle" : "sleeping", awake ? "Ready · Tap orb or Speak Now" : 'Sleeping · Tap orb or say "Hello Vikram"', null);
        }
      } else {
        setState(awake ? "idle" : "sleeping", awake ? "Ready · Tap Enable Mic or type below" : 'Sleeping · Tap Enable Mic & say "Hello Vikram"', null);
      }
    }
  }

  async function sendTurn(transcript) {
    const clean = (transcript || "").trim();
    if (!clean) return;
    if (!awake && !WAKE_RE.test(clean)) {
      $("vikram-heard").textContent = `Heard (sleeping): "${clean}" — say "Hello Vikram" or tap the orb`;
      return;
    }

    stopSpeaking();
    setState("thinking", "Checking archive…", `Heard: "${clean}"`);
    $("vikram-stop").disabled = false;

    try {
      const res = await deskFetch("/voice/turn", {
        method: "POST",
        cache: "no-store",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          turnId: `vik-${++turnCounter}`,
          text: clean,
          mode: getMode ? getMode() : "replay",
          awake,
          pendingMatchIds,
          lastSpoken,
          lastSources,
        }),
      });
      if (!res.ok) {
        const errBody = await res.json().catch(() => null);
        const detail = typeof errBody?.detail === "string"
          ? errBody.detail
          : (res.status === 422 ? "Please shorten your question and try again." : `Server error (${res.status}). Try again.`);
        $("vikram-reply").textContent = detail;
        await speakText(detail, null, null);
        return;
      }
      const data = await res.json();
      awake = Boolean(data.awake);
      pendingMatchIds = (data.pendingMatches || []).map(m => Number(m.matchId));
      if (data.action === "set_scope" && (data.mode === "archive" || data.mode === "replay") && setMode) {
        setMode(data.mode);
      }
      if (!["stop", "repeat", "sources", "sleep", "set_scope"].includes(data.action)) {
        lastSpoken = (data.spoken || "").slice(0, 2000);
        lastSources = (data.sourceMatchIds || []).slice(0, 1500);
      }

      if (data.action === "wake") beep(660, 0.09, 0.05);
      else if (data.action === "step_ball") beep(440, 0.05, 0.04);

      $("vikram-reply").textContent = data.spoken || "";
      $("vikram-repeat").disabled = !lastSpoken;
      if (data.understood) {
        $("vikram-meta").textContent = data.understood;
      } else if (data.match) {
        $("vikram-meta").textContent = `${data.match.bowl} v ${data.match.bat} · ${data.oversNotation} ov`;
      }

      if (onDeskSync && data.desk) {
        onDeskSync(data);
      }
      if (data.action === "stop") {
        setState("listening", micEnabled ? "Listening…" : "Stopped", null);
        $("vikram-stop").disabled = true;
        if (micEnabled && sttMode === "browser") restartTimer = setTimeout(startRecognition, 200);
        return;
      }
      await speakText(data.spoken || "", data.ticket, data.snapshotId);
    } catch {
      const msg = "Something went wrong. Please say that again.";
      $("vikram-reply").textContent = msg;
      setState("error", "Error · Try again", null);
      if (micEnabled && sttMode === "browser") restartTimer = setTimeout(startRecognition, 450);
    }
  }

  function failBrowserSpeech(reason, hint, showCopy = true) {
    stopRecognition();
    if (sttConfigured && typeof MediaRecorder !== "undefined") {
      sttMode = "scribe";
      updateEngineLabel();
      showHint("", false);
      setMicUi(micEnabled);
      setState("idle", "Switched to ElevenLabs voice capture · Tap orb or Speak Now", reason);
      return true;
    }
    micEnabled = false;
    stopMicStream();
    setMicUi(false);
    setState("error", reason, "");
    showHint(hint, showCopy);
    return false;
  }

  async function startScribeRecording() {
    if (speaking) stopSpeaking();
    try {
      const stream = await ensureMicStream();
      if (typeof MediaRecorder === "undefined") {
        failBrowserSpeech(
          "Voice recording is unavailable in this browser.",
          "Open http://127.0.0.1:8765 in Google Chrome or Microsoft Edge for voice input.",
          true,
        );
        return;
      }
      showHint("", false);
      recordChunks = [];
      recordHeardSpeech = false;
      recordSilenceMs = 0;
      const mimeType = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"]
        .find(m => MediaRecorder.isTypeSupported?.(m)) || "";
      const mr = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
      mediaRecorder = mr;
      recording = true;
      micEnabled = true;
      setMicUi(true);
      setState("recording", "Listening… speak now (stops automatically)", null);
      beep(520, 0.06, 0.04);

      mr.ondataavailable = ev => {
        if (ev.data && ev.data.size > 0) recordChunks.push(ev.data);
      };
      mr.onstop = async () => {
        const chunks = recordChunks;
        recordChunks = [];
        recording = false;
        setMicUi(micEnabled);
        if (!chunks.length) {
          setState(awake ? "idle" : "sleeping", "Didn't hear anything. Tap Speak Now to try again.", null);
          return;
        }
        const blob = new Blob(chunks, { type: mr.mimeType || "audio/webm" });
        if (blob.size < 600) {
          setState(awake ? "idle" : "sleeping", "Clip was too short. Tap Speak Now and try again.", null);
          return;
        }
        setState("thinking", "Transcribing voice…", null);
        try {
          const res = await deskFetch("/speech/transcribe", {
            method: "POST",
            cache: "no-store",
            headers: { "Content-Type": blob.type || "audio/webm" },
            body: blob,
          });
          if (!res.ok) {
            setState("error", "Transcription failed. Try speaking again or type below.", null);
            return;
          }
          const data = await res.json();
          const text = (data.text || "").trim();
          if (!text) {
            setState(awake ? "idle" : "sleeping", "Couldn't catch any words. Tap Speak Now again.", null);
            return;
          }
          awake = true;
          await sendTurn(text);
        } catch {
          setState("error", "Could not transcribe audio. Try again or type below.", null);
        }
      };
      mr.start(150);
      recordTimer = setTimeout(() => stopScribeRecording(false), 10000);
    } catch (err) {
      micEnabled = false;
      stopMicStream();
      setMicUi(false);
      const msg = err?.name === "NotAllowedError"
        ? "Microphone permission denied. Allow mic access in your browser."
        : err?.name === "NotFoundError"
          ? "No microphone found. Check your Windows audio input device."
          : err?.message || "Could not open microphone.";
      setState("error", msg, null);
    }
  }

  function startRecognition() {
    if (!micEnabled || speaking || sttMode !== "browser") return;
    if (!SpeechRec) {
      failBrowserSpeech(
        "This browser doesn't support built-in speech recognition.",
        `Open ${location.origin} in Google Chrome or Microsoft Edge for free hands-free voice, or add ELEVENLABS_API_KEY to .env.`,
        true,
      );
      return;
    }
    stopRecognition();
    const instance = new SpeechRec();
    rec = instance;
    const chosenLang = LANG_FALLBACKS[Math.min(langIdx, LANG_FALLBACKS.length - 1)];
    if (chosenLang) instance.lang = chosenLang;
    instance.continuous = true;
    instance.interimResults = true;
    instance.maxAlternatives = 1;

    const startedAt = performance.now();
    let sawStart = false;
    let sawFatal = false;
    startWatchdog = setTimeout(() => {
      if (rec === instance && !sawStart && !sawFatal && micEnabled && !speaking) {
        sawFatal = true;
        failBrowserSpeech(
          "This browser did not start voice recognition.",
          `Open ${location.origin} in Google Chrome or Microsoft Edge for free live voice (embedded/Chromium browsers block Web Speech), or add ELEVENLABS_API_KEY to .env.`,
          true,
        );
      }
    }, 3500);

    instance.onstart = () => {
      clearTimeout(startWatchdog);
      startWatchdog = null;
      sawStart = true;
      silentEndCount = 0;
      showHint("", false);
      setState(
        awake ? "listening" : "sleeping",
        awake ? "Listening… speak naturally" : 'Sleeping · Say "Hello Vikram" (or tap orb)',
        null,
      );
    };
    instance.onaudiostart = () => {
      clearTimeout(startWatchdog);
      startWatchdog = null;
      sawStart = true;
      silentEndCount = 0;
    };
    instance.onresult = event => {
      noSpeechCount = 0;
      let interim = "";
      let finalChunk = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const res = event.results[i];
        if (res.isFinal) finalChunk += res[0].transcript + " ";
        else interim += res[0].transcript;
      }
      const trimmedInterim = interim.trim();
      if (trimmedInterim) {
        $("vikram-heard").textContent = awake
          ? `Listening: "${trimmedInterim}"`
          : `Hearing: "${trimmedInterim}"`;
      }
      const cleaned = finalChunk.trim();
      if (cleaned) {
        const now = performance.now();
        if (cleaned.toLowerCase() === lastFinalText.toLowerCase() && now - lastFinalAt < 1200) {
          return;
        }
        lastFinalText = cleaned;
        lastFinalAt = now;
        sendTurn(cleaned);
      }
    };
    instance.onerror = ev => {
      const code = ev?.error || "";
      if (code === "not-allowed") {
        sawFatal = true;
        micEnabled = false;
        stopMicStream();
        setMicUi(false);
        setState("error", "Microphone permission denied. Allow mic access in your browser settings.", null);
        return;
      }
      if (code === "audio-capture") {
        sawFatal = true;
        micEnabled = false;
        stopMicStream();
        setMicUi(false);
        setState("error", "No microphone input detected. Check your Windows mic device and retry.", null);
        return;
      }
      if (code === "language-not-supported" && langIdx < LANG_FALLBACKS.length - 1) {
        langIdx += 1;
        return;
      }
      if (code === "service-not-allowed" || code === "network") {
        sawFatal = true;
        failBrowserSpeech(
          "This browser cannot reach speech recognition.",
          `Open ${location.origin} in Google Chrome or Microsoft Edge for free live voice (this browser blocks Web Speech), or add ELEVENLABS_API_KEY to .env.`,
          true,
        );
        return;
      }
      if (code === "no-speech") {
        noSpeechCount += 1;
        if (noSpeechCount >= 3) {
          $("vikram-heard").textContent = "Still listening — speak closer or check the volume bar above.";
        }
      }
    };
    instance.onend = () => {
      if (rec !== instance || sawFatal || !micEnabled || speaking) return;
      const livedMs = performance.now() - startedAt;
      if (!sawStart && livedMs < 2000) {
        silentEndCount += 1;
        if (silentEndCount >= 2) {
          failBrowserSpeech(
            "This browser blocked built-in voice input.",
            `Open ${location.origin} in Google Chrome or Microsoft Edge for free hands-free voice, or add ELEVENLABS_API_KEY to .env.`,
            true,
          );
          return;
        }
      }
      restartTimer = setTimeout(startRecognition, sawStart ? 220 : 120);
    };
    try {
      instance.start();
    } catch (err) {
      failBrowserSpeech(
        `Could not start speech recognition: ${err?.message || "blocked"}`,
        `Open ${location.origin} in Google Chrome or Microsoft Edge for free live voice.`,
        true,
      );
    }
  }

  async function enableMic({ wake = false } = {}) {
    if (wake) awake = true;
    showHint("", false);
    silentEndCount = 0;
    noSpeechCount = 0;
    try {
      await ensureMicStream();
    } catch (err) {
      micEnabled = false;
      stopMicStream();
      setMicUi(false);
      const msg = err?.name === "NotAllowedError"
        ? "Microphone permission denied. Allow mic access in your browser."
        : err?.name === "NotFoundError"
          ? "No microphone detected. Plug in or enable a mic in Windows."
          : err?.name === "NotReadableError"
            ? "Microphone is busy in another app. Close it and try again."
            : err?.message || "Could not access microphone.";
      setState("error", msg, null);
      if (err?.name === "UnsupportedError") {
        showHint(`Open ${location.origin} in Google Chrome or Microsoft Edge to use your microphone.`, true);
      }
      return;
    }

    micEnabled = true;
    setMicUi(true);
    beep(wake ? 660 : 520, 0.06, 0.04);

    if (sttMode === "scribe") {
      await startScribeRecording();
      return;
    }
    if (!SpeechRec) {
      failBrowserSpeech(
        "This browser doesn't support built-in speech recognition.",
        `Open ${location.origin} in Google Chrome or Microsoft Edge for free hands-free voice, or add ELEVENLABS_API_KEY to .env.`,
        true,
      );
      return;
    }
    setState(
      awake ? "listening" : "sleeping",
      awake ? "Listening… speak naturally" : 'Starting mic… say "Hello Vikram"',
      "Watch the volume bar above move as you speak.",
    );
    startRecognition();
  }

  function disableMic() {
    micEnabled = false;
    stopRecognition();
    stopScribeRecording(true);
    stopSpeaking();
    stopMicStream();
    setMicUi(false);
    setState(awake ? "idle" : "sleeping", "Mic off · Tap Enable Mic or orb to talk", null);
  }

  async function toggleMic() {
    if (sttMode === "scribe") {
      if (recording) stopScribeRecording(false);
      else await startScribeRecording();
      return;
    }
    if (micEnabled) disableMic();
    else await enableMic();
  }

  async function handleOrbClick() {
    if (speaking) {
      stopSpeaking();
      awake = true;
      setState("listening", "Listening… go ahead", null);
      if (micEnabled && sttMode === "browser") restartTimer = setTimeout(startRecognition, 180);
      else if (sttMode === "scribe") await startScribeRecording();
      return;
    }
    if (sttMode === "scribe") {
      if (recording) stopScribeRecording(false);
      else await startScribeRecording();
      return;
    }
    if (!micEnabled) {
      await enableMic({ wake: true });
      return;
    }
    if (!awake) {
      awake = true;
      beep(660, 0.09, 0.05);
      setState("listening", "Listening… speak naturally", "Awake — ask for a match or any stat.");
    } else {
      disableMic();
    }
  }

  function wire() {
    refreshStatus();
    $("vikram-mic-btn").onclick = toggleMic;
    $("vikram-orb").onclick = handleOrbClick;
    $("vikram-stop").onclick = () => {
      stopSpeaking();
      stopScribeRecording(true);
      setState(awake ? "listening" : "sleeping", micEnabled ? "Stopped · Listening…" : "Stopped", null);
      $("vikram-stop").disabled = true;
      if (micEnabled && sttMode === "browser") restartTimer = setTimeout(startRecognition, 200);
    };
    $("vikram-repeat").onclick = () => {
      if (lastSpoken) speakText(lastSpoken, null, null);
    };
    $("vikram-copy-url").onclick = async () => {
      try {
        await navigator.clipboard.writeText(location.origin);
        $("vikram-copy-url").textContent = "Copied! Paste in Chrome/Edge";
        setTimeout(() => { $("vikram-copy-url").textContent = "Copy link for Chrome"; }, 2200);
      } catch {
        prompt("Copy this URL and open it in Google Chrome or Microsoft Edge:", location.origin);
      }
    };
    $("vikram-text-form").onsubmit = e => {
      e.preventDefault();
      const val = $("vikram-text-input").value.trim();
      if (!val) return;
      $("vikram-text-input").value = "";
      if (!awake && !WAKE_RE.test(val)) awake = true;
      sendTurn(val);
    };
    window.addEventListener("pagehide", () => {
      stopSpeaking();
      stopRecognition();
      stopScribeRecording(true);
      stopMicStream();
    });
  }

  wire();

  return {
    sendTurn,
    stop: () => { stopSpeaking(); stopRecognition(); stopScribeRecording(true); },
    pauseForVisualDesk: () => {
      stopSpeaking();
      stopScribeRecording(true);
      if (micEnabled) {
        micEnabled = false;
        stopRecognition();
        stopMicStream();
        setMicUi(false);
      }
    },
    isAwake: () => awake,
  };
}
