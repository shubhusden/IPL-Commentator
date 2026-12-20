// Voice-first assistant loop: local wake word -> cached greeting -> hands-free ElevenAgents + verified desk PCM.
const $ = id => document.getElementById(id);
const silence = btoa("\0".repeat(3200));
const intents = new Set(["auto","player_statistics","match_player","head_to_head","recent","venue","batter","bowler",
  "chase_history","situation","prior_finish","closing_line","repeat","cue","refuse_future","clarify",
  "find_matches","select_match","team_history","read_evidence","navigate","replay_control",
  "set_scope","set_voice","repeat_last","save_line","read_saved","sleep_voice"]);
const WAKE_RE = /\b(?:hello|hey|hi|ok|okay)\s+(vikram|vikaram|bikram|vidhita|vidita)\b/i;
const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;

// Strip old private links without saving or forwarding their fragment.
if(location.hash.startsWith("#judge=")) history.replaceState(null,"",location.pathname);
let replayState = "";
export async function deskFetch(path, options={}) {
  const headers = new Headers(options.headers);
  if(replayState && (path.startsWith("/replay/") || ["/stats/query","/speech/lookup","/speech/audio","/voice/turn"].includes(path))){
    headers.set("X-Replay-State",replayState);
  }
  const response = await fetch(path,{...options,headers,redirect:"error"});
  const next = response.headers.get("X-Replay-State");
  if(response.ok && next && !options.signal?.aborted) replayState = next;
  return response;
}

async function post(path, body, signal) {
  const response = await deskFetch("/speech/"+path,{method:"POST",signal,cache:"no-store",
    headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
  if(!response.ok){
    const reason = await response.json().catch(()=>({}));
    throw new Error(typeof reason.detail==="string" ? reason.detail : "Voice unavailable. Try again.");
  }
  return response;
}

export function bindVoice({begin,lookup,isWinnerQuestion,showTrials,icon,onAction,onStep,vikramControls}) {
  let active, muted=false, held=false, configured, vikramAvailable=true;
  let wakeEnabled=false, handsFree=false, wakeRec=null, wakeRestart=null, greeting=null;
  let rearmTimer=null, cueCtx=null, silentTurns=0, uiState="idle";
  const trials=[];

  const selectedVoice = () => ($("stage-speaker")?.value || $("speaker")?.value || "vikram");
  function syncSpeaker(name) {
    const next = name === "vidhita" || (name === "vikram" && !vikramAvailable) ? "vidhita" : "vikram";
    if($("speaker")) $("speaker").value = next;
    if($("stage-speaker")) $("stage-speaker").value = next;
    return next;
  }
  function setStage(state, heading, detail, caption) {
    uiState = state;
    const page = $("page-voice");
    if(page) page.dataset.state = state;
    if(heading !== undefined && $("stage-heading")) $("stage-heading").textContent = heading;
    if(detail !== undefined && $("stage-status")) $("stage-status").textContent = detail;
    if(caption !== undefined && $("stage-caption")) $("stage-caption").textContent = caption;
    if($("stage-mic")) $("stage-mic").setAttribute("aria-pressed", String(state==="listening" || state==="speaking"));
  }
  const status = message => {
    if($("voice-state")) $("voice-state").textContent = message;
    if($("stage-status")) $("stage-status").textContent = message;
  };
  const alive = t => active===t && !t.abort.signal.aborted;
  const elapsed = t => Math.round(performance.now()-t.released);

  // Subtle Web Audio earcons replace visual status indicators when eyes-free.
  function playCue(kind) {
    if(muted) return;
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if(!AC) return;
      if(!cueCtx || cueCtx.state === "closed") cueCtx = new AC();
      if(cueCtx.state === "suspended") cueCtx.resume().catch(()=>{});
      const now = cueCtx.currentTime;
      const tone = (freq, start, dur, vol=0.05) => {
        const osc = cueCtx.createOscillator(), gain = cueCtx.createGain();
        osc.type = "sine";
        osc.frequency.setValueAtTime(freq, now + start);
        gain.gain.setValueAtTime(0.0001, now + start);
        gain.gain.linearRampToValueAtTime(vol, now + start + 0.012);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + start + dur);
        osc.connect(gain).connect(cueCtx.destination);
        osc.start(now + start);
        osc.stop(now + start + dur + 0.01);
      };
      if(kind === "wake"){ tone(523, 0, 0.09); tone(784, 0.08, 0.14); }
      else if(kind === "listen") tone(660, 0, 0.07, 0.04);
      else if(kind === "think") tone(440, 0, 0.05, 0.025);
      else if(kind === "stale" || kind === "cancel"){ tone(460, 0, 0.07, 0.035); tone(310, 0.07, 0.1, 0.035); }
      else if(kind === "error"){ tone(240, 0, 0.08, 0.05); tone(210, 0.11, 0.1, 0.05); }
    } catch {}
  }

  const endMic = t => {
    t.stream?.getTracks().forEach(track=>track.stop());
    t.source?.disconnect();
    t.node?.disconnect();
  };
  function endCall(t) {
    clearInterval(t.tail);
    clearTimeout(t.toolFallback);
    if(t.ws){
      t.ws.onmessage=t.ws.onerror=t.ws.onclose=null;
      t.ws.close();
    }
  }
  function stopWake() {
    clearTimeout(wakeRestart);
    wakeRestart = null;
    if(wakeRec){
      wakeRec.onresult = wakeRec.onerror = wakeRec.onend = null;
      try { wakeRec.stop(); } catch {}
      wakeRec = null;
    }
  }
  function stopGreeting() {
    window.speechSynthesis?.cancel();
    if(!greeting) return;
    const g = greeting;
    greeting = null;
    g.abort.abort();
    try { g.player?.stop(); } catch {}
    g.ctx?.close().catch(()=>{});
  }
  // Browser speech fallback ONLY when ElevenLabs is unconfigured (never replaces Vikram when keys exist).
  function browserSpeak(text) {
    if(muted || !("speechSynthesis" in window)) return Promise.resolve();
    window.speechSynthesis.cancel();
    return new Promise(resolve => {
      const u = new SpeechSynthesisUtterance(text);
      u.lang = "en-IN";
      u.rate = 1.05;
      u.onend = u.onerror = resolve;
      window.speechSynthesis.speak(u);
    });
  }
  async function runBrowserFallbackTurn() {
    if(!SpeechRec) return setStage("error", "Voice unavailable", "Browser speech recognition unavailable. Open Scoreboard for text.");
    const snapshot = begin();
    if(!snapshot) return;
    setStage("listening", "Browser fallback", "Listening… (no ElevenLabs key configured)");
    const rec = wakeRec = new SpeechRec();
    rec.continuous = false;
    rec.interimResults = false;
    rec.lang = "en-IN";
    rec.onresult = async e => {
      const said = (e.results[0]?.[0]?.transcript || "").trim();
      if(!said) return;
      if($("heard")) $("heard").textContent = said;
      setStage("thinking", "Browser fallback", "Checking the archive…", "“"+said+"”");
      try {
        const result = await lookup({intent:"auto"}, snapshot, new AbortController().signal, said);
        if(!result) return;
        if(result.details?.action){
          if(result.details.action.type === "sleep_voice") handsFree = false;
          onAction?.(result.details.action, result);
        }
        setStage("speaking", "Browser fallback", "Speaking (browser fallback voice)", result.line);
        await browserSpeak(result.line);
        if(handsFree && !document.hidden) runBrowserFallbackTurn();
        else scheduleWakeListen();
      } catch {
        setStage("error", "Voice unavailable", "Could not answer that. Try again.");
      }
    };
    rec.onerror = () => { if(wakeRec === rec) wakeRec = null; scheduleWakeListen(); };
    rec.onend = () => { if(wakeRec === rec) wakeRec = null; };
    rec.start();
  }

  function scheduleWakeListen() {
    clearTimeout(wakeRestart);
    if(!wakeEnabled || active || greeting || document.hidden || !SpeechRec) return;
    const label = selectedVoice() === "vidhita" ? "Vidhita" : "Vikram";
    const modeHint = configured === false ? " (browser fallback)" : "";
    setStage("armed", "Listening for “Hello "+label+"”", "Say “Hello "+label+"” or tap the mic anytime."+modeHint);
    wakeRestart = setTimeout(() => {
      if(!wakeEnabled || active || greeting || document.hidden || wakeRec) return;
      try {
        const rec = wakeRec = new SpeechRec();
        rec.continuous = true;
        rec.interimResults = true;
        rec.lang = "en-IN";
        rec.onresult = e => {
          for(let i = e.resultIndex; i < e.results.length; i++){
            const heard = (e.results[i][0]?.transcript || "").trim();
            const m = heard.match(WAKE_RE);
            if(m){
              const who = /vid/i.test(m[1]) ? "vidhita" : "vikram";
              stopWake();
              wakeAndGreet(who);
              return;
            }
          }
        };
        rec.onerror = e => {
          if(e.error === "not-allowed" || e.error === "service-not-allowed"){
            wakeEnabled = false;
            stopWake();
            setStage("idle", "Tap to talk", "Microphone blocked. Allow mic access or tap the mic directly.");
          }
        };
        rec.onend = () => {
          if(wakeRec === rec) wakeRec = null;
          if(wakeEnabled && !active && !greeting && !document.hidden) scheduleWakeListen();
        };
        rec.start();
      } catch {
        wakeRec = null;
        setStage("armed", "Tap to wake "+label, "Browser wake listener unavailable. Tap the mic or press Space.");
      }
    }, 320);
  }

  function finish(t, message, outcome, {autoRearm=false}={}) {
    if(!alive(t)) return;
    active=null;
    clearTimeout(t.timeout);
    clearTimeout(t.toolFallback);
    t.abort.abort();
    endMic(t);
    endCall(t);
    try { t.player?.stop(); } catch {}
    t.ctx?.close().catch(()=>{});
    t.log.outcome=outcome;
    if($("mark-fact")) $("mark-fact").hidden=true;
    if($("trials")) $("trials").hidden=false;
    if($("talk-label")) $("talk-label").textContent="Talk";
    if($("talk")) $("talk").setAttribute("aria-pressed","false");
    status(message);

    if(t.sleepAfter){
      handsFree = false;
      silentTurns = 0;
      scheduleWakeListen();
      return;
    }
    if(autoRearm && handsFree && configured !== false && !document.hidden){
      silentTurns = 0;
      clearTimeout(rearmTimer);
      rearmTimer = setTimeout(() => { if(!active && handsFree && !document.hidden) start(true); }, 280);
      return;
    }
    if(outcome === "silent"){
      silentTurns++;
      if(handsFree && silentTurns < 2 && !document.hidden){
        clearTimeout(rearmTimer);
        rearmTimer = setTimeout(() => { if(!active && handsFree && !document.hidden) start(true); }, 200);
        return;
      }
      handsFree = false;
      silentTurns = 0;
      if(wakeEnabled) scheduleWakeListen();
      else setStage("idle", "Tap to wake Vikram", message);
      return;
    }
    if(outcome === "interrupted" || outcome === "stale" || outcome.startsWith("failed") || outcome === "muted"){
      if(wakeEnabled && !handsFree) scheduleWakeListen();
      else if(!handsFree) setStage(outcome.startsWith("failed") ? "error" : "idle", "Tap to wake Vikram", message);
    }
  }

  function cancel({keepWake=false}={}) {
    clearTimeout(rearmTimer);
    rearmTimer = null;
    stopGreeting();
    if(!keepWake) handsFree = false;
    if(active) finish(active,"Stopped. Say hello Vikram or press Space.","interrupted");
    else if(keepWake && wakeEnabled) scheduleWakeListen();
  }

  function fail(t,e) {
    if(!alive(t)) return;
    playCue("error");
    const problem=e.name==="NotAllowedError" ? "Allow microphone access to talk." :
      e.name==="NotFoundError" ? "Microphone not found." :
      e.name==="Error" ? e.message : "Voice unavailable. Try again.";
    handsFree = false;
    setStage("error", "Voice paused", problem);
    finish(t,problem,"failed · "+problem);
  }
  function arm(t,ms,message,outcome) {
    clearTimeout(t.timeout);
    t.timeout=setTimeout(()=>{
      if(outcome === "silent"){
        finish(t, message, "silent");
      } else {
        fail(t, new Error(message));
      }
    },ms);
  }

  async function playPcmBytes(ctx, bytes, signal) {
    const count = Math.floor(bytes.byteLength / 2);
    if(!count) throw new Error("Empty audio reply.");
    if(ctx.state !== "running") throw new Error("Playback blocked. Tap once to allow audio.");
    const clip = ctx.createBuffer(1, count, 24000);
    const samples = clip.getChannelData(0);
    const view = new DataView(bytes.buffer, bytes.byteOffset, count * 2);
    for(let i = 0; i < count; i++) samples[i] = view.getInt16(i * 2, true) / 32768;
    const player = ctx.createBufferSource();
    player.buffer = clip;
    player.connect(ctx.destination);
    return new Promise((resolve, reject) => {
      if(signal.aborted){ reject(new DOMException("Aborted","AbortError")); return; }
      signal.addEventListener("abort", () => { try { player.stop(); } catch {} reject(new DOMException("Aborted","AbortError")); }, {once:true});
      player.onended = resolve;
      player.start(ctx.currentTime + 0.02);
    });
  }

  async function wakeAndGreet(voiceName) {
    stopWake();
    clearTimeout(rearmTimer);
    if(active) cancel();
    stopGreeting();
    const who = syncSpeaker(voiceName || selectedVoice());
    const label = who === "vidhita" ? "Vidhita" : "Vikram";
    playCue("wake");
    if(configured === false){
      setStage("speaking", label+" (browser fallback)", "Hi there!", "Hi there!");
      await browserSpeak("Hi there!");
      handsFree = true;
      runBrowserFallbackTurn();
      return;
    }
    const g = greeting = {abort: new AbortController(), ctx: null, player: null};
    setStage("speaking", label, "Hi there!", "Hi there!");
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      g.ctx = new AC({sampleRate: 24000});
      await g.ctx.resume();
      if(greeting !== g || g.abort.signal.aborted) return;
      if(!muted){
        const res = await post("greet", {voice: who, phrase: "hi_there"}, g.abort.signal);
        const buf = new Uint8Array(await res.arrayBuffer());
        if(greeting !== g || g.abort.signal.aborted) return;
        await playPcmBytes(g.ctx, buf, g.abort.signal);
      }
      if(greeting !== g || g.abort.signal.aborted) return;
      g.ctx.close().catch(()=>{});
      greeting = null;
      handsFree = true;
      silentTurns = 0;
      start(true);
    } catch(e) {
      g.ctx?.close().catch(()=>{});
      if(greeting === g) greeting = null;
      if(e.name === "AbortError") return;
      playCue("error");
      // If greeting TTS fails but agent is configured, still proceed to listening so user isn't stuck.
      setStage("listening", label, "Voice greeting unavailable. Listening anyway…", "");
      handsFree = true;
      silentTurns = 0;
      start(true);
    }
  }

  async function answer(t) {
    if(!alive(t) || !t.released || !t.tool || t.answered) return;
    t.answered=true;
    endCall(t);
    playCue("think");
    setStage("thinking", selectedVoice()==="vidhita"?"Vidhita":"Vikram", "Checking the archive…");
    status("Checking the replay…");
    const result=await lookup(t.tool,t.snapshot,t.abort.signal,t.log.transcript);
    if(!alive(t)) return;
    if(result?.details?.loadedReplay){
      t.snapshot.id = result.snapshotId;
    }
    if(!result || result.snapshotId!==t.snapshot.id || result.status==="stale"){
      playCue("stale");
      finish(t,"Replay moved. Ask again.","stale");
      return;
    }
    Object.assign(t.log,{line:result.line,sources:result.sourceMatchIds,status:result.status});
    if($("stage-caption")) $("stage-caption").textContent = result.line;
    const action = result.details?.action;
    if(action){
      if(action.type === "set_voice") syncSpeaker(action.voice);
      else if(action.type === "sleep_voice") t.sleepAfter = true;
      onAction?.(action, result);
    }
    if(muted){
      setStage(wakeEnabled?"armed":"idle", selectedVoice()==="vidhita"?"Vidhita":"Vikram", "Audio muted. Unmute to hear replies.", result.line);
      finish(t,"Audio muted.","muted");
      return;
    }
    status("Speaking…");
    arm(t,10000,"Audio timed out. Say repeat to try again.");
    const res=await post("audio",{ticket:result.ticket,snapshotId:result.snapshotId,voice:selectedVoice()},t.abort.signal);
    const reader=res.body.getReader();
    let next=0,odd=null;
    // Network chunks can split a 16-bit PCM sample. Keep its low byte for the next read.
    while(alive(t)){
      const {done,value}=await reader.read();
      if(done||!alive(t)) break;
      arm(t,10000,"Audio interrupted. Ask again.");
      const bytes=odd===null?value:new Uint8Array([odd,...value]);
      odd=bytes.length%2?bytes.at(-1):null;
      const count=Math.floor(bytes.length/2);
      if(!count) continue;
      if(t.ctx.state!=="running") throw new Error("Playback blocked. Tap once to allow audio.");
      const clip=t.ctx.createBuffer(1,count,24000),samples=clip.getChannelData(0);
      const pcm=new DataView(bytes.buffer,bytes.byteOffset);
      for(let i=0;i<count;i++) samples[i]=pcm.getInt16(i*2,true)/32768;
      const player=t.player=t.ctx.createBufferSource();
      player.buffer=clip;
      player.connect(t.ctx.destination);
      next=Math.max(next,t.ctx.currentTime+.025);
      player.start(next);
      if(t.log.startMs===undefined){
        t.log.startMs=elapsed(t)+25;
        if($("mark-fact")) $("mark-fact").hidden=false;
        if($("trials")) $("trials").hidden=true;
        setStage("speaking", selectedVoice()==="vidhita"?"Vidhita":"Vikram", "Speaking… press Space or tap to interrupt.", result.line);
        status("Speaking · F when you hear the fact");
        if($("talk-label")) $("talk-label").textContent="Stop";
      }
      next+=clip.duration;
    }
    if(!alive(t)) return;
    if(!t.player||odd!==null) throw new Error("Incomplete audio. Ask again.");
    clearTimeout(t.timeout);
    const complete=()=>{
      if(!alive(t)) return;
      t.log.endMs=elapsed(t);
      const readyMsg = handsFree ? "Listening next…" : "Ready · Hold Space or say hello Vikram";
      finish(t, readyMsg, "played", {autoRearm: handsFree});
    };
    if(t.ctx.currentTime>=next) complete();
    else t.player.onended=complete;
  }

  function send(t,chunk) {
    if(t.ready) t.ws.send(JSON.stringify({user_audio_chunk:chunk}));
    else t.queue.push(chunk);
  }
  function release() {
    const t=active;
    if(!t || t.released) return;
    if(!t.node) return finish(t,"Wait for Listening before speaking.","interrupted");
    t.released=performance.now();
    endMic(t);
    setStage("thinking", selectedVoice()==="vidhita"?"Vidhita":"Vikram", "Finding the answer…");
    status("Finding the stat…");
    if($("talk-label")) $("talk-label").textContent="Cancel";
    if($("talk")) $("talk").setAttribute("aria-pressed","false");
    arm(t,10000,"Voice timed out. Try again.");
    // Supply silence after release so the remote turn detector commits the utterance.
    t.tail=setInterval(()=>{if(alive(t))send(t,silence)},100);
    // Fallback if ElevenAgents transcribes cleanly but skips calling third_mic (e.g. control commands).
    t.toolFallback=setTimeout(()=>{
      if(alive(t) && t.released && !t.tool && t.log.transcript){
        t.tool={intent:"auto"};
        answer(t).catch(e=>fail(t,e));
      }
    },2200);
    answer(t).catch(e=>fail(t,e));
  }
  function event(t,data) {
    if(!alive(t)) return;
    if(data.type==="ping") t.ws.send(JSON.stringify({type:"pong",event_id:data.ping_event.event_id}));
    if(data.type==="conversation_initiation_metadata"){
      const format=data.conversation_initiation_metadata_event?.user_input_audio_format;
      if(format && format!=="pcm_16000") throw new Error("Voice input must use 16 kHz PCM.");
      t.ready=true;
      if(t.released) arm(t,10000,"No voice response. Try again.");
      t.queue.splice(0).forEach(chunk=>send(t,chunk));
    }
    if(data.type==="user_transcript"){
      const said = data.user_transcription_event?.user_transcript || "";
      t.log.transcript=said;
      if($("heard")) $("heard").textContent=said;
      if($("stage-caption") && !t.answered) $("stage-caption").textContent="“"+said+"”";
      if(isWinnerQuestion(said)){
        t.tool={intent:"chase_winners"};
        answer(t).catch(e=>fail(t,e));
      }
    }
    if(data.type==="client_error") throw new Error("Voice session failed. Try again.");
    if(data.type!=="client_tool_call" || t.tool?.intent==="chase_winners") return;
    const call=data.client_tool_call;
    if(call?.tool_name!=="third_mic" || !intents.has(call.parameters?.intent)){
      throw new Error("Unsupported voice request. Try another question.");
    }
    clearTimeout(t.toolFallback);
    const params=call.parameters || {};
    const str=value=>typeof value==="string"?value.trim().slice(0,120)||undefined:undefined;
    const num=value=>typeof value==="number"&&Number.isFinite(value)?Math.trunc(value):undefined;
    t.tool={
      intent:params.intent,
      player:str(params.player),
      batter:str(params.batter),
      bowler:str(params.bowler),
      discipline:params.discipline==="batting"||params.discipline==="bowling"?params.discipline:undefined,
      metric:str(params.metric),
      aggregation:str(params.aggregation),
      venue:str(params.venue),
      city:str(params.city),
      season:num(params.season),
      opposition:str(params.opposition),
      innings:params.innings===1||params.innings===2?params.innings:undefined,
      phase:["powerplay","middle","death"].includes(params.phase)?params.phase:undefined,
      scope:["replay","archive","current_match"].includes(params.scope)?params.scope:undefined,
    };
    // Provider audio and prose are deliberately ignored. The desk is the only speaker.
    answer(t).catch(e=>fail(t,e));
  }

  async function connect(t) {
    const session=await post("session",{},t.abort.signal);
    const {url}=await session.json();
    if(!alive(t)) return;
    const ws=t.ws=new WebSocket(url);
    ws.onopen=()=>{if(alive(t)) ws.send(JSON.stringify({type:"conversation_initiation_client_data"}))};
    ws.onmessage=e=>{try{event(t,JSON.parse(e.data))}catch(err){fail(t,err)}};
    ws.onerror=ws.onclose=()=>fail(t,new Error("Voice disconnected. Try again."));
  }

  async function start(autoHandsFree=false) {
    stopWake();
    stopGreeting();
    clearTimeout(rearmTimer);
    if(active) return active.released ? cancel({keepWake: wakeEnabled}) : release();
    const snapshot=begin();
    if(!snapshot) return;
    if(autoHandsFree) handsFree = true;
    const log={at:snapshot.at,outcome:"pending"};
    const t=active={snapshot,log,abort:new AbortController(),queue:[],auto:autoHandsFree,loudFrames:0,spoke:false,lastVoiceAt:0,listenStart:performance.now()};
    trials.unshift(log);
    if($("trial-count")) $("trial-count").textContent=trials.length;
    if($("heard")) $("heard").textContent="";
    if($("talk-label")) $("talk-label").textContent="Cancel";
    setStage("thinking", selectedVoice()==="vidhita"?"Vidhita":"Vikram", "Opening microphone…");
    status("Opening microphone…");
    arm(t,20000,"Microphone timed out.");
    try{
      if(!navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode){
        throw new Error("Use Chrome on localhost or HTTPS for voice.");
      }
      t.ctx=new AudioContext({sampleRate:16000});
      await t.ctx.resume();
      if(!alive(t)) return;
      if(configured===false) throw new Error("Voice setup needed. Add ElevenLabs keys on the server.");
      await t.ctx.audioWorklet.addModule("/capture.js");
      if(!alive(t)) return;
      t.stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:true,noiseSuppression:true}});
      if(!alive(t)) return endMic(t);
      t.source=t.ctx.createMediaStreamSource(t.stream);
      t.node=new AudioWorkletNode(t.ctx,"third-mic");
      t.node.port.onmessage=({data})=>{
        if(!alive(t)||t.released) return;
        send(t,btoa(String.fromCharCode(...new Uint8Array(data))));
        if(t.auto && !held){
          const pcm=new Int16Array(data);
          let sum=0;
          for(let i=0;i<pcm.length;i++){ const v=pcm[i]/32768; sum+=v*v; }
          const rms=Math.sqrt(sum/pcm.length);
          const now=performance.now();
          if(rms>=0.02){
            t.loudFrames++;
            if(t.loudFrames>=4) t.spoke=true;
            t.lastVoiceAt=now;
          } else {
            if(!t.spoke) t.loudFrames=0;
            if(t.spoke && now-t.lastVoiceAt>=1200) release();
          }
        }
      };
      t.source.connect(t.node).connect(t.ctx.destination);
      playCue("listen");
      const msg = held ? "Listening · Release to send" : (t.auto ? "Listening… ask anything" : "Listening · Tap Send when ready");
      setStage("listening", selectedVoice()==="vidhita"?"Vidhita":"Vikram", msg, "");
      status(msg);
      if($("talk")) $("talk").setAttribute("aria-pressed","true");
      if($("talk-label")) $("talk-label").textContent="Send";
      if(t.auto) arm(t, 8000, "Standing by.", "silent");
      else arm(t, 12000, "Question stopped after 12 seconds. Try a shorter one.");
      await connect(t);
    }catch(e){fail(t,e)}
  }

  function armOrToggle() {
    if(active){
      if(active.released) cancel({keepWake: wakeEnabled});
      else release();
      return;
    }
    if(greeting){
      stopGreeting();
      handsFree = false;
      scheduleWakeListen();
      return;
    }
    if(!wakeEnabled && SpeechRec){
      wakeEnabled = true;
      playCue("listen");
      scheduleWakeListen();
      return;
    }
    // Second tap while armed (or browsers without SpeechRecognition) wakes directly.
    wakeAndGreet(selectedVoice());
  }

  if($("stage-mic")) $("stage-mic").onclick = armOrToggle;
  if($("talk")) $("talk").onclick = () => start(false);
  if($("speaker")) $("speaker").onchange = () => { syncSpeaker($("speaker").value); cancel({keepWake: wakeEnabled}); };
  if($("stage-speaker")) $("stage-speaker").onchange = () => { syncSpeaker($("stage-speaker").value); cancel({keepWake: wakeEnabled}); };
  function toggleMute() {
    muted=!muted;
    if(muted && active?.released) cancel({keepWake: wakeEnabled});
    if($("mute")){
      $("mute").setAttribute("aria-pressed",String(muted));
      $("mute").innerHTML=icon(muted?"silent":"sound");
      $("mute").title=muted?"Unmute spoken answers":"Mute spoken answers";
    }
    if($("stage-mute")){
      $("stage-mute").setAttribute("aria-pressed",String(muted));
      $("stage-mute").textContent=muted?"Muted":"Audio on";
    }
    if(!active) status(muted?"Audio muted":"Ready · Say hello Vikram or hold Space");
  }
  if($("mute")) $("mute").onclick = toggleMute;
  if($("stage-mute")) $("stage-mute").onclick = toggleMute;
  if($("trials")) $("trials").onclick=()=>showTrials(trials);
  function markFact(){
    if(!active?.player || active.log.factMs || elapsed(active)<active.log.startMs) return;
    active.log.factMs=elapsed(active);
    status("Fact marked · "+(active.log.factMs/1000).toFixed(2)+" s");
  }
  if($("mark-fact")) $("mark-fact").onclick=markFact;

  // Bind headset media buttons for eyes-free control.
  if("mediaSession" in navigator){
    try {
      const route = (action, primary, desk) => navigator.mediaSession.setActionHandler(action, () => {
        const vikram = vikramControls?.();
        return vikram ? primary(vikram) : desk();
      });
      route("play", v => v.play(), armOrToggle);
      route("pause", v => v.stop(), () => cancel({keepWake: wakeEnabled}));
      route("nexttrack", v => v.sendTurn("Vikram next ball"), () => onStep?.(1));
      route("previoustrack", v => v.sendTurn("Vikram previous ball"), () => onStep?.(-1));
    } catch {}
  }

  document.addEventListener("keydown",e=>{
    const vikramPage=$("page-vikram");
    if((vikramPage && !vikramPage.hidden) || e.ctrlKey||e.metaKey||e.altKey||$("modal").open||e.target.matches("input,textarea,select,[contenteditable]")) return;
    if(e.code==="KeyF") markFact();
    if(e.code==="KeyV" || (e.code==="Space"&&!e.target.closest("button"))){
      e.preventDefault();
      if(!e.repeat&&!active){
        if(greeting){ stopGreeting(); return; }
        held=e.code;
        start(false);
      }
    }
  });
  document.addEventListener("keyup",e=>{
    if(e.code===held){held=false;release()}
  });
  const leave=()=>{held=false;stopWake();cancel({keepWake:false});cueCtx?.close().catch(()=>{})};
  window.addEventListener("pagehide",leave);
  document.addEventListener("visibilitychange",()=>{if(document.hidden){held=false;stopWake();cancel({keepWake:false})}});

  deskFetch("/speech/status",{cache:"no-store"}).then(r=>r.json()).then(data=>{
    configured=data.configured;
    vikramAvailable=data.vikramAvailable !== false;
    syncSpeaker(vikramAvailable ? "vikram" : "vidhita");
    if($("access-mode")) $("access-mode").textContent=data.configured?"Voice and text ready":"Text replay";
    if(!data.configured){
      const label = selectedVoice()==="vidhita"?"Vidhita":"Vikram";
      setStage("idle", "Tap to arm "+label, "No ElevenLabs key · browser fallback ready. Click once and say “Hello "+label+"”.");
      status("No ElevenLabs key · browser fallback ready");
    } else if(!active && !wakeEnabled){
      const label = selectedVoice()==="vidhita"?"Vidhita":"Vikram";
      setStage("idle", "Tap to arm "+label, "Click once to enable the mic, then say “Hello "+label+"”.");
      status("Say “Hello "+label+"” or hold Space · ElevenLabs");
    }
  }).catch(()=>{if(!active)status("Voice unavailable. Try again.")});

  return {cancel:()=>cancel({keepWake:wakeEnabled}), setSpeaker:syncSpeaker, arm:armOrToggle, wake:wakeAndGreet};
}
