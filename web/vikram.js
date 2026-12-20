// Vikram · Hands-free voice-first controller for Third Mic ("No screens allowed").
// Supports:
//   1. Browser Web Speech API (SpeechRecognition + speechSynthesis) in Chrome/Edge (zero key)
//   2. Automatic ElevenLabs Scribe STT (/speech/transcribe) + Vikram PCM TTS when configured
//   3. Live mic level meter, fuzzy wake-word matching, silent-loop detection & clear diagnostics

const $ = id => document.getElementById(id);
const WAKE_RE = /\b(?:vikr[au]m|vicr[au]m|bikr[au]m|wikr[au]m|vikrm|bickr[au]m|wickr[au]m|vi\s*kram|vik\s*ram)\b/i;
const LANG_FALLBACKS = ["en-IN", "en-US", ""];

export function bindVikram({ deskFetch, onDeskSync, getMode }) {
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
  let turnCounter = 0;
  let activeRequest = null;
  let micGeneration = 0;
  let autoCues = false;
  let cloudSession = false;
  let interruptMs = 0;
  let finishSpeech = null;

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
    else if (sttMode === "scribe") label.textContent = "Cloud mic on · Disable";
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

      // In headset mode, sustained speech can interrupt even without Web Speech.
      const dt = now - lastTick;
      lastTick = now;
      if (cloudSession && speaking && micEnabled) {
        interruptMs = rms > 0.06 ? interruptMs + Math.min(dt, 50) : 0;
        if (interruptMs >= 220) interrupt();
      }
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
    const generation = micGeneration;
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    });
    if (generation !== micGeneration) {
      stream.getTracks().forEach(t => t.stop());
      return;
    }
    micStream = stream;
    stream.getAudioTracks?.()[0]?.addEventListener("ended", () => {
      if (micStream !== stream) return;
      disableMic();
      speakBrowser("Microphone disconnected. Reconnect and press Space.");
    });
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
    finishSpeech?.();
    finishSpeech = null;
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
      finishSpeech = resolve;
      utt.onend = () => resolve();
      utt.onerror = () => { if (finishSpeech === resolve) beep(180, 0.3); resolve(); };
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
    stopScribeRecording(true);
    interruptMs = 0;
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
      if (activeAbort !== controller) return;
      activeAbort = null;
      finishSpeech = null;
      speaking = false;
      $("vikram-stop").disabled = true;
      if (micEnabled) {
        setState(awake ? "listening" : "sleeping", awake ? "Listening…" : "Say Hello Vikram", null);
        resumeListening();
      } else {
        setState(awake ? "idle" : "sleeping", awake ? "Ready · Tap Enable Mic or type below" : 'Sleeping · Tap Enable Mic & say "Hello Vikram"', null);
      }
    }
  }

  function resumeListening() {
    if (!micEnabled || speaking || activeRequest) return;
    if (sttMode === "browser" && !rec) startRecognition();
    if (cloudSession && !recording) {
      clearTimeout(restartTimer);
      restartTimer = setTimeout(startScribeRecording, 150);
    }
  }

  function cancelRequest() {
    activeRequest?.abort();
    activeRequest = null;
  }

  function interrupt() {
    cancelRequest();
    stopSpeaking();
    stopScribeRecording(true);
    $("vikram-stop").disabled = true;
    setState(awake ? "listening" : "sleeping", micEnabled ? "Listening…" : "Stopped", null);
    beep(330);
    resumeListening();
  }

  async function sendTurn(transcript) {
    const clean = (transcript || "").trim();
    if (!clean) return;
    const command = clean.toLowerCase().replace(/[.,!?]/g, "").replace(/^(?:(?:hello|hey) )?vikram /, "").trim();
    if (/^(?:microphone off|mic off|turn off (?:the )?mic(?:rophone)?|mute)$/.test(command)) {
      disableMic();
      beep(220, 0.25);
      return;
    }
    if (/^(?:stop|pause|cancel|quiet|hold on|stop talking|stop speaking)$/.test(command)) {
      interrupt();
      return;
    }
    if (!awake && !WAKE_RE.test(clean)) {
      $("vikram-heard").textContent = `Heard (sleeping): "${clean}" — say "Hello Vikram" or tap the orb`;
      resumeListening();
      return;
    }

    cancelRequest();
    stopSpeaking();
    if (/^(?:(?:turn )?(?:auto ?cues?|automatic cues?) (?:on|off)|(?:enable|disable) (?:auto ?cues?|automatic cues?))$/.test(command)) {
      autoCues = /on$|^enable/.test(command);
      return speakText(autoCues ? "Automatic cues on." : "Automatic cues off.");
    }
    const request = new AbortController();
    activeRequest = request;
    const timeout = setTimeout(() => request.abort(), 12000);
    setState("thinking", "Checking archive…", `Heard: "${clean}"`);
    $("vikram-stop").disabled = false;

    try {
      const res = await deskFetch("/voice/turn", {
        method: "POST",
        signal: request.signal,
        cache: "no-store",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          turnId: `vik-${++turnCounter}`,
          text: clean,
          mode: getMode ? getMode() : "replay",
          awake,
          autoCues,
          pendingMatchIds,
          lastSpoken,
          lastSources,
        }),
      });
      if (!res.ok) throw new Error("Replay unavailable");
      const data = await res.json();
      if (activeRequest !== request) return;
      clearTimeout(timeout);
      activeRequest = null;
      awake = Boolean(data.awake);
      pendingMatchIds = (data.pendingMatches || []).map(m => Number(m.matchId));
      if (!["stop", "repeat", "sources", "sleep"].includes(data.action)) {
        lastSpoken = data.spoken || "";
        lastSources = data.sourceMatchIds || [];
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
        resumeListening();
        return;
      }
      if (!awake && cloudSession) disableMic();
      return speakText(data.spoken || "", data.ticket, data.snapshotId);
    } catch {
      if (activeRequest !== request) return;
      activeRequest = null;
      const msg = "Replay unavailable. Please try again.";
      $("vikram-reply").textContent = msg;
      return speakText(msg);
    } finally {
      clearTimeout(timeout);
    }
  }

  function failBrowserSpeech(reason, hint, showCopy = true) {
    stopRecognition();
    disableMic();
    setState("error", reason, "");
    showHint(hint, showCopy);
    const fallback = sttConfigured && typeof MediaRecorder !== "undefined";
    speakBrowser(reason + (fallback
      ? " Press F8 to send speech clips to ElevenLabs for transcription. This uses credits. Or press Space to retry."
      : " Check your microphone and connection. Press Space to retry."));
    return false;
  }

  async function startScribeRecording() {
    if (!micEnabled || !cloudSession || speaking || recording || activeRequest) return;
    const generation = micGeneration;
    try {
      const stream = await ensureMicStream();
      if (!stream || generation !== micGeneration || !cloudSession || speaking) return;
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

      mr.ondataavailable = ev => {
        if (ev.data && ev.data.size > 0) recordChunks.push(ev.data);
      };
      mr.onstop = async () => {
        if (generation !== micGeneration || !cloudSession || mediaRecorder) return;
        const chunks = recordChunks;
        recordChunks = [];
        recording = false;
        setMicUi(micEnabled);
        const blob = new Blob(chunks, { type: mr.mimeType || "audio/webm" });
        if (!recordHeardSpeech || blob.size < 600) {
          resumeListening();
          return;
        }
        const request = new AbortController();
        activeRequest = request;
        const timeout = setTimeout(() => request.abort(), 12000);
        try {
          const res = await deskFetch("/speech/transcribe", {
            method:"POST", signal:request.signal, cache:"no-store",
            headers:{"Content-Type":blob.type}, body:blob,
          });
          if (!res.ok) throw new Error("Transcription unavailable");
          const data = await res.json();
          if (activeRequest !== request) return;
          activeRequest = null;
          if (!data.text?.trim()) return speakText("Please say that again.");
          return sendTurn(data.text);
        } catch {
          if (activeRequest !== request) return;
          disableMic();
          speakBrowser("Transcription failed. Press F8 to retry or Space for browser voice.");
        } finally {
          clearTimeout(timeout);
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
      speakBrowser(msg);
    }
  }

  function startRecognition() {
    if (!micEnabled || sttMode !== "browser") return;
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
      if (rec === instance && !sawStart && !sawFatal && micEnabled) {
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
      const heard = (finalChunk || interim).trim().replace(/[.?!,]/g, "");
      // During playback accept only explicit interruptions, never the spoken answer.
      const control = /^(?:(?:hello |hey )?vikram )?(?:stop(?: speaking| talking)?|pause|cancel|quiet|hold on|mic(?:rophone)? off|mute)$/i;
      if (speaking && !control.test(heard)) return;
      if (!finalChunk && control.test(heard)) {
        if (speaking || activeRequest) interrupt();
        return;
      }
      if (trimmedInterim) {
        $("vikram-heard").textContent = awake
          ? `Listening: "${trimmedInterim}"`
          : `Hearing: "${trimmedInterim}"`;
      }
      // Two consecutive final results can legitimately both be "next ball".
      if (finalChunk.trim()) sendTurn(finalChunk);
    };
    instance.onerror = ev => {
      const code = ev?.error || "";
      if (code === "not-allowed" || code === "audio-capture") {
        sawFatal = true;
        disableMic();
        const msg = code === "not-allowed" ? "Microphone permission denied." : "Check your microphone.";
        setState("error", msg, null);
        speakBrowser(msg + " Press Space to retry.");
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
      if (rec !== instance || sawFatal || !micEnabled) return;
      rec = null;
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

  async function enableMic({ wake = false, cloud = false } = {}) {
    if (cloud && (!sttConfigured || typeof MediaRecorder === "undefined")) {
      speakBrowser("Cloud transcription is unavailable. Press Space to try browser speech.");
      return;
    }
    if (!cloud && !SpeechRec) {
      failBrowserSpeech("Browser speech is unavailable.", "Use Chrome or Edge.");
      return;
    }
    const generation = ++micGeneration;
    cloudSession = cloud;
    sttMode = cloud ? "scribe" : "browser";
    updateEngineLabel();
    if (wake) awake = true;
    showHint("", false);
    silentEndCount = 0;
    noSpeechCount = 0;
    try {
      await ensureMicStream();
      if (generation !== micGeneration) return;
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
      if (generation !== micGeneration) return;
      setState("error", msg, null);
      speakBrowser(msg + " Press Space to retry.");
      if (err?.name === "UnsupportedError") {
        showHint(`Open ${location.origin} in Google Chrome or Microsoft Edge to use your microphone.`, true);
      }
      return;
    }

    micEnabled = true;
    setMicUi(true);
    beep(wake ? 660 : 520, 0.06, 0.04);

    if (!cloud) startRecognition();
    if (!micEnabled) return;
    awake = wake || cloud;
    const prompt = awake ? "Ask for two teams and a year, or say help." : "Say Hello Vikram, then ask for a match or say help.";
    void speakText("IPL historical replay. " + prompt);
  }

  function disableMic() {
    micGeneration++;
    cloudSession = false;
    cancelRequest();
    awake = false;
    micEnabled = false;
    stopRecognition();
    stopScribeRecording(true);
    stopSpeaking();
    stopMicStream();
    setMicUi(false);
    setState(awake ? "idle" : "sleeping", "Mic off · Tap Enable Mic or orb to talk", null);
  }

  async function toggleMic() {
    if (micEnabled) { disableMic(); beep(220, 0.25); }
    else await enableMic();
  }

  function handleOrbClick() {
    if (speaking || activeRequest) return interrupt();
    if (!micEnabled) return enableMic({wake:true});
    if (!awake) { awake = true; beep(660); }
    else disableMic();
  }

  function wire() {
    document.addEventListener("keydown", e => {
      if ($("page-vikram").hidden || e.repeat || e.altKey || e.ctrlKey || e.metaKey) return;
      if (e.key === "Escape") { interrupt(); return; }
      if (e.target.matches("input,textarea,select,[contenteditable]")) return;
      if (e.code === "Space" && !e.target.closest("button")) {
        e.preventDefault();
        toggleMic();
      } else if (e.code === "F8" && !micEnabled) {
        e.preventDefault();
        enableMic({cloud:true});
      }
    });
    refreshStatus();
    $("vikram-mic-btn").onclick = toggleMic;
    $("vikram-orb").onclick = handleOrbClick;
    $("vikram-stop").onclick = interrupt;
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
      disableMic();
      audioCtx?.close?.();
      audioCtx = null;
    });
  }

  wire();

  return {
    sendTurn,
    stop: interrupt,
    play: handleOrbClick,
    pauseForVisualDesk: disableMic,
    isAwake: () => awake,
  };
}
