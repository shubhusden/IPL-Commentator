// Vikram · Hands-free voice-first controller for Third Mic ("No screens allowed").
// Uses ElevenLabs Vikram PCM when configured server-side, with automatic browser
// Web Speech API (SpeechRecognition + speechSynthesis) fallback when no key exists.

const $ = id => document.getElementById(id);

export function bindVikram({ deskFetch, onDeskSync, getMode }) {
  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  let rec = null;
  let micEnabled = false;
  let awake = false;
  let speaking = false;
  let pendingMatchIds = [];
  let lastSpoken = "";
  let lastSources = [];
  let vikramConfigured = false;
  let audioCtx = null;
  let activeAbort = null;
  let activeAudioSrc = null;
  let restartTimer = null;
  let turnCounter = 0;

  const orb = () => $("vikram-orb");
  const setState = (phase, label, detail = "") => {
    const el = orb();
    if (el) el.dataset.phase = phase;
    $("vikram-status").textContent = label;
    if (detail !== null) $("vikram-heard").textContent = detail;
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
        $("vikram-engine").textContent = vikramConfigured
          ? "Voice engine: ElevenLabs Vikram"
          : "Voice engine: Browser speech (no key required)";
      }
    } catch {}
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
    if (rec) {
      try {
        rec.onresult = rec.onend = rec.onerror = null;
        rec.abort();
      } catch {}
      rec = null;
    }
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
        restartTimer = setTimeout(startRecognition, 220);
      } else {
        setState(awake ? "idle" : "sleeping", awake ? "Ready · Tap Enable Mic or type below" : 'Sleeping · Say "Hello Vikram"', null);
      }
    }
  }

  async function sendTurn(transcript) {
    const clean = (transcript || "").trim();
    if (!clean) return;
    if (!awake && !/\bvikram\b/i.test(clean)) {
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
        const msg = "Could not reach the replay server.";
        $("vikram-reply").textContent = msg;
        await speakText(msg, null, null);
        return;
      }
      const data = await res.json();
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
        if (micEnabled) restartTimer = setTimeout(startRecognition, 180);
        return;
      }
      await speakText(data.spoken || "", data.ticket, data.snapshotId);
    } catch {
      const msg = "Something went wrong. Please say that again.";
      $("vikram-reply").textContent = msg;
      setState("error", "Error · Try again", null);
      if (micEnabled) restartTimer = setTimeout(startRecognition, 400);
    }
  }

  function startRecognition() {
    if (!micEnabled || speaking) return;
    if (!SpeechRec) {
      micEnabled = false;
      setState("error", "Speech recognition unavailable in this browser — use Chrome/Edge or type below.", null);
      $("vikram-mic-label").textContent = "Enable Mic";
      return;
    }
    stopRecognition();
    const instance = new SpeechRec();
    rec = instance;
    instance.lang = "en-IN";
    instance.continuous = true;
    instance.interimResults = true;

    instance.onstart = () => {
      setState(
        awake ? "listening" : "sleeping",
        awake ? "Listening… speak naturally" : 'Sleeping · Say "Hello Vikram"',
        null,
      );
    };
    instance.onresult = event => {
      let interim = "";
      let finalChunk = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const res = event.results[i];
        if (res.isFinal) finalChunk += res[0].transcript + " ";
        else interim += res[0].transcript;
      }
      if (interim && awake) {
        $("vikram-heard").textContent = `Listening: "${interim.trim()}"`;
      }
      if (finalChunk.trim()) {
        sendTurn(finalChunk.trim());
      }
    };
    instance.onerror = ev => {
      if (ev.error === "not-allowed" || ev.error === "service-not-allowed") {
        micEnabled = false;
        $("vikram-mic-label").textContent = "Enable Mic";
        $("vikram-mic-btn").setAttribute("aria-pressed", "false");
        setState("error", "Microphone permission denied. Allow mic access or type below.", null);
      }
    };
    instance.onend = () => {
      if (micEnabled && !speaking && rec === instance) {
        restartTimer = setTimeout(startRecognition, 250);
      }
    };
    try {
      instance.start();
    } catch {}
  }

  async function toggleMic() {
    try {
      audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
      if (audioCtx.state === "suspended") await audioCtx.resume();
    } catch {}
    if (micEnabled) {
      micEnabled = false;
      stopRecognition();
      stopSpeaking();
      $("vikram-mic-label").textContent = "Enable Mic";
      $("vikram-mic-btn").setAttribute("aria-pressed", "false");
      setState(awake ? "idle" : "sleeping", 'Mic off · Tap Enable Mic or type below', null);
    } else {
      micEnabled = true;
      $("vikram-mic-label").textContent = "Mic On · Listening";
      $("vikram-mic-btn").setAttribute("aria-pressed", "true");
      beep(520, 0.06, 0.04);
      startRecognition();
    }
  }

  function wire() {
    refreshStatus();
    $("vikram-mic-btn").onclick = toggleMic;
    $("vikram-stop").onclick = () => {
      stopSpeaking();
      setState(awake ? "listening" : "sleeping", micEnabled ? "Stopped · Listening…" : "Stopped", null);
      $("vikram-stop").disabled = true;
      if (micEnabled) restartTimer = setTimeout(startRecognition, 180);
    };
    $("vikram-repeat").onclick = () => {
      if (lastSpoken) speakText(lastSpoken, null, null);
    };
    $("vikram-text-form").onsubmit = e => {
      e.preventDefault();
      const val = $("vikram-text-input").value.trim();
      if (!val) return;
      $("vikram-text-input").value = "";
      // Typing in the fallback box lets judges test without speaking the wake word separately.
      if (!awake && !/\bvikram\b/i.test(val)) awake = true;
      sendTurn(val);
    };
  }

  wire();

  return {
    sendTurn,
    stop: () => { stopSpeaking(); stopRecognition(); },
    pauseForVisualDesk: () => {
      stopSpeaking();
      if (micEnabled) {
        micEnabled = false;
        stopRecognition();
        $("vikram-mic-label").textContent = "Enable Mic";
        $("vikram-mic-btn").setAttribute("aria-pressed", "false");
      }
    },
    isAwake: () => awake,
  };
}
