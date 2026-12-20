// One private, short-lived socket per question. Only play verified desk audio.
const $ = id => document.getElementById(id);
const silence = btoa("\0".repeat(3200));
const intents = new Set(["auto","player_statistics","match_player","head_to_head","recent","venue","batter","bowler",
  "chase_history","situation","prior_finish","closing_line","repeat","cue","refuse_future","clarify"]);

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
    throw new Error(typeof reason.detail==="string" ? reason.detail : "Voice unavailable. Use text.");
  }
  return response;
}

export function bindVoice({begin,lookup,isWinnerQuestion,showTrials,icon}) {
  let active, muted=false, held=false, configured;
  const trials=[];
  const status = message => $("voice-state").textContent=message;
  const alive = t => active===t && !t.abort.signal.aborted;
  const elapsed = t => Math.round(performance.now()-t.released);
  const endMic = t => {
    t.stream?.getTracks().forEach(track=>track.stop());
    t.source?.disconnect();
    t.node?.disconnect();
  };
  function endCall(t) {
    clearInterval(t.tail);
    if(t.ws){
      t.ws.onmessage=t.ws.onerror=t.ws.onclose=null;
      t.ws.close();
    }
  }
  function finish(t, message, outcome) {
    if(!alive(t)) return;
    active=null;
    clearTimeout(t.timeout);
    t.abort.abort();
    endMic(t);
    endCall(t);
    t.player?.stop();
    t.ctx?.close().catch(()=>{});
    t.log.outcome=outcome;
    $("mark-fact").hidden=true;
    $("trials").hidden=false;
    $("talk-label").textContent="Talk";
    $("talk").setAttribute("aria-pressed","false");
    status(message);
  }
  function cancel() {
    if(active) finish(active,"Stopped · Ask again","interrupted");
  }
  function fail(t,e) {
    if(!alive(t)) return;
    const problem=e.name==="NotAllowedError" ? "Allow microphone access to talk." :
      e.name==="NotFoundError" ? "Microphone not found." :
      e.name==="Error" ? e.message : "Voice unavailable. Try text.";
    finish(t,problem,"failed · "+problem);
  }
  function arm(t,ms,message) {
    clearTimeout(t.timeout);
    t.timeout=setTimeout(()=>fail(t,new Error(message)),ms);
  }

  async function answer(t) {
    if(!alive(t) || !t.released || !t.tool || t.answered) return;
    t.answered=true;
    endCall(t);
    status("Checking the replay…");
    const result=await lookup(t.tool,t.snapshot,t.abort.signal,t.log.transcript);
    if(!alive(t)) return;
    if(!result || result.snapshotId!==t.snapshot.id || result.status==="stale"){
      finish(t,"Replay moved · Ask again","stale");
      return;
    }
    Object.assign(t.log,{line:result.line,sources:result.sourceMatchIds,status:result.status});
    if(muted) return finish(t,"Muted · Answer on screen","muted");
    status("Preparing audio…");
    arm(t,10000,"Audio timed out. Read the verified line.");
    const res=await post("audio",{ticket:result.ticket,snapshotId:result.snapshotId,voice:$("speaker").value},t.abort.signal);
    const reader=res.body.getReader();
    let next=0,odd=null;
    // Network chunks can split a 16-bit PCM sample. Keep its low byte for the next read.
    while(alive(t)){
      const {done,value}=await reader.read();
      if(done||!alive(t)) break;
      // Time out a stalled stream, never an answer that is still arriving.
      arm(t,10000,"Audio interrupted. Read the verified line.");
      const bytes=odd===null?value:new Uint8Array([odd,...value]);
      odd=bytes.length%2?bytes.at(-1):null;
      const count=Math.floor(bytes.length/2);
      if(!count) continue;
      if(t.ctx.state!=="running") throw new Error("Playback blocked. Read the line on screen.");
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
        $("mark-fact").hidden=false;
        $("trials").hidden=true;
        status("Speaking · F when you hear the fact");
        $("talk-label").textContent="Stop";
      }
      next+=clip.duration;
    }
    if(!alive(t)) return;
    if(!t.player||odd!==null) throw new Error("Incomplete audio. Read the verified line.");
    clearTimeout(t.timeout);
    const complete=()=>{
      if(!alive(t)) return;
      t.log.endMs=elapsed(t);
      finish(t,"Ready · Hold Space to ask","played");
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
    status("Finding the stat…");
    $("talk-label").textContent="Cancel";
    $("talk").setAttribute("aria-pressed","false");
    arm(t,10000,"Voice timed out. Try text.");
    // Supply silence after release so the remote turn detector can commit the utterance.
    t.tail=setInterval(()=>{if(alive(t))send(t,silence)},100);
    answer(t).catch(e=>fail(t,e));
  }
  function event(t,data) {
    if(!alive(t)) return;
    if(data.type==="ping") t.ws.send(JSON.stringify({type:"pong",event_id:data.ping_event.event_id}));
    if(data.type==="conversation_initiation_metadata"){
      const format=data.conversation_initiation_metadata_event?.user_input_audio_format;
      if(format && format!=="pcm_16000") throw new Error("Voice input must use 16 kHz PCM.");
      t.ready=true;
      if(t.released) arm(t,10000,"No voice response. Try again or use text.");
      t.queue.splice(0).forEach(chunk=>send(t,chunk));
    }
    if(data.type==="user_transcript"){
      t.log.transcript=data.user_transcription_event?.user_transcript || "";
      $("heard").textContent=t.log.transcript;
      if(isWinnerQuestion(t.log.transcript)){
        t.tool={intent:"chase_winners"};
        answer(t).catch(e=>fail(t,e));
      }
    }
    if(data.type==="client_error") throw new Error("Voice session failed. Try text.");
    if(data.type!=="client_tool_call" || t.tool?.intent==="chase_winners") return;
    const call=data.client_tool_call;
    if(call?.tool_name!=="third_mic" || !intents.has(call.parameters?.intent)){
      throw new Error("Unsupported voice request. Try another question.");
    }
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

  async function start() {
    if(active) return active.released ? cancel() : release();
    const snapshot=begin();
    if(!snapshot) return;
    const log={at:snapshot.at,outcome:"pending"};
    const t=active={snapshot,log,abort:new AbortController(),queue:[]};
    trials.unshift(log);
    $("trial-count").textContent=trials.length;
    $("heard").textContent="";
    $("talk-label").textContent="Cancel";
    status("Opening microphone…");
    arm(t,20000,"Microphone timed out.");
    try{
      if(!navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode){
        throw new Error("Use Chrome on localhost or HTTPS for voice.");
      }
      t.ctx=new AudioContext({sampleRate:16000});
      await t.ctx.resume();
      if(!alive(t)) return;
      if(configured===false) throw new Error("Voice setup needed · Use text");
      await t.ctx.audioWorklet.addModule("/capture.js");
      if(!alive(t)) return;
      t.stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:true,noiseSuppression:true}});
      if(!alive(t)) return endMic(t);
      t.source=t.ctx.createMediaStreamSource(t.stream);
      t.node=new AudioWorkletNode(t.ctx,"third-mic");
      t.node.port.onmessage=({data})=>{
        if(alive(t)&&!t.released) send(t,btoa(String.fromCharCode(...new Uint8Array(data))));
      };
      t.source.connect(t.node).connect(t.ctx.destination);
      status(held?"Listening · Release to send":"Listening · Tap Send when ready");
      $("talk").setAttribute("aria-pressed","true");
      $("talk-label").textContent="Send";
      arm(t,12000,"Question stopped after 12 seconds. Try a shorter one.");
      await connect(t);
    }catch(e){fail(t,e)}
  }
  $("talk").onclick=start;
  $("speaker").onchange=cancel;
  $("mute").onclick=()=>{
    muted=!muted;
    if(muted && active?.released) cancel();
    $("mute").setAttribute("aria-pressed",String(muted));
    $("mute").innerHTML=icon(muted?"silent":"sound");
    $("mute").title=muted?"Unmute spoken answers":"Mute spoken answers";
    if(!active) status(muted?"Muted · Answers on screen":"Ready · Hold Space to ask");
  };
  $("trials").onclick=()=>showTrials(trials);
  function markFact(){
    if(!active?.player || active.log.factMs || elapsed(active)<active.log.startMs) return;
    active.log.factMs=elapsed(active);
    status("Fact marked · "+(active.log.factMs/1000).toFixed(2)+" s");
  }
  $("mark-fact").onclick=markFact;
  document.addEventListener("keydown",e=>{
    const vikramPage=$("page-vikram");
    if((vikramPage && !vikramPage.hidden) || e.ctrlKey||e.metaKey||e.altKey||$("modal").open||e.target.matches("input,textarea,select,[contenteditable]")) return;
    if(e.code==="KeyF") markFact();
    if(e.code==="KeyV" || (e.code==="Space"&&!e.target.closest("button"))){
      e.preventDefault();
      if(!e.repeat&&!active){held=e.code;start()}
    }
  });
  document.addEventListener("keyup",e=>{
    if(e.code===held){held=false;release()}
  });
  const leave=()=>{held=false;cancel()};
  window.addEventListener("pagehide",leave);
  window.addEventListener("blur",()=>{if(active?.node) leave()});
  document.addEventListener("visibilitychange",()=>{if(document.hidden) leave()});
  deskFetch("/speech/status",{cache:"no-store"}).then(r=>r.json()).then(data=>{
    configured=data.configured;
    $("access-mode").textContent=data.configured?"Voice and text ready":"Text replay";
    if(!active) status(data.configured?"Hold Space or tap Talk · ElevenLabs":"Voice setup needed · Text ready");
  }).catch(()=>{if(!active)status("Voice unavailable · Try text")});
  return {cancel};
}
