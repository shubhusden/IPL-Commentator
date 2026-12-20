import {bindVoice} from "./voice.js";

// Third Mic. The server owns the replay and its evidence.
const $ = id => document.getElementById(id);
const icons = {
  mic:"M9 5a3 3 0 0 1 6 0v7a3 3 0 0 1-6 0ZM5 11v1a7 7 0 0 0 14 0v-1M12 19v3M9 22h6",
  sound:"M3 9h4l5-5v16l-5-5H3ZM16 8a6 6 0 0 1 0 8m3-11a10 10 0 0 1 0 14",
  silent:"M3 9h4l5-5v16l-5-5H3ZM16 9l6 6m0-6-6 6",
  keys:"M2 5h20v14H2zM5 9h.5m3 0H9m3 0h.5m3 0h.5m3 0h.1M5 12h.5m3 0H9m3 0h.5m3 0h.5m3 0h.1M8 15h8",
  archive:"M3 4h18v5H3zM5 9v11h14V9m-9 4h4",
  card:"M3 4h18v16H3zM3 9h18M3 14h18M9 9v11",
  reset:"M4 10a8.5 8.5 0 1 1 1 7M4 4v6h6",
  prev:"M18 5 8 12l10 7ZM5 5v14",next:"M6 5l10 7-10 7ZM19 5v14",
  play:"M7 4l12 8-12 8Z",pause:"M8 5v14m8-14v14",
  pin:"M6 4h12v17l-6-4-6 4Z",copy:"M8 8h12v13H8zM4 16V3h12",
  search:"M17 17l5 5M18 10a8 8 0 1 1-16 0 8 8 0 1 1 16 0",
  close:"M5 5l14 14M19 5 5 19",arrow:"M4 12h16m-7-7 7 7-7 7",
  layers:"m2 8 10-5 10 5-10 5ZM2 12l10 5 10-5M2 16l10 5 10-5",
  bolt:"M14 2 4 14h7l-1 8 10-13h-7Z",
  help:"M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M9.5 9a2.6 2.6 0 1 1 4 2.2q-1.5.8-1.5 2.3M12 17h.01",
};
const svg = id => '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"><path d="'+icons[id]+'"/></svg>';
document.querySelectorAll("[data-icon]").forEach(el => el.insertAdjacentHTML("afterbegin",svg(el.dataset.icon)));
const esc = x => String(x ?? "").replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;");
const date = value => new Date(value + "T12:00:00").toLocaleDateString("en-GB",{day:"numeric",month:"short",year:"numeric"});
const notation = n => Math.floor(n/6) + "." + n%6;
const text = (id,value) => {$(id).textContent = value};
const html = (id,value) => {$(id).innerHTML = value};
const marks = mark => '<span class="ball '+({6:"hit",4:"four",W:"out","":"blank"}[mark] || "")+'">'+esc(mark||"·")+'</span>';
let matches = [], current, answer, lastAsk, timer, busy = false, speed = 1, serial = 0, request;
let saved = [];
try {saved = JSON.parse(sessionStorage.getItem("savedLines") || "[]")} catch {}
let toastTimer;
function toast(message) {
  clearTimeout(toastTimer);
  text("toast",message);
  $("toast").hidden=false;
  toastTimer=setTimeout(() => $("toast").hidden=true,2200);
}
async function api(path,body,signal) {
  const options = body ? {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)} : {};
  const response = await fetch(path,{...options,signal,cache:"no-store"});
  if(!response.ok) throw new Error(response.status === 400 ? "That position wasn’t reached in this chase." : "Connection lost. Reconnect to the local replay server.");
  return response.json();
}
function cancel() {
  request?.abort();
  request=null;
  serial++;
  $("ask").removeAttribute("aria-busy");
}
function interrupt() {
  stop();
  voice.cancel();
  if($("ask").hasAttribute("aria-busy")){
    cancel();
    if(!answer) text("answer","Cancelled. Ask a question or advance the replay.");
    else toast("Question cancelled");
  }
  $("question").blur();
}
function stop() {
  clearTimeout(timer);
  timer=null;
  html("play",svg("play"));
  $("play").setAttribute("aria-label","Play replay");
  $("play").title="Play (P)";
}
function autoplay() {
  if(timer) return stop();
  if(!current || current.replay.is_innings_complete) return;
  html("play",svg("pause"));
  $("play").setAttribute("aria-label","Pause replay");
  $("play").title="Pause (P)";
  timer=setTimeout(tick,2400/speed);
}
async function tick() {
  await move("step",{delta:1},true);
  if(timer) timer=setTimeout(tick,2400/speed);
}
function error(message) {
  stop();
  $("banner").querySelector("span").textContent=message;
  $("banner").hidden=false;
  $("loader").hidden=true;
}
async function connect() {
  $("banner").hidden=true;
  try {
    const list=await api("/matches?limit=2000");
    matches=list.matches;
    text("coverage",list.total.toLocaleString("en-US")+" chases · IPL 2008–2026");
    $("library").disabled=false;
    await move("state");
  } catch(e) {error(e.message)}
}
async function move(action,body,auto=false) {
  if(busy) return;
  voice.cancel();
  text("heard","");
  if(!auto) stop();
  busy=true;
  cancel();
  try {
    const data=await api("/replay/"+action,body);
    if(!current || data.replay.match_id !== current.replay.match_id || data.replay.cursor<current.replay.cursor){
      lastAsk=null;
      $("question").value="";
    }
    current=data;
    $("banner").hidden=$("loader").hidden=true;
    $("desk").hidden=false;
    if(data.replay.is_innings_complete) stop();
    render();
    query({intent:data.replay.is_innings_complete?"closing_line":"chase_history"},true);
  } catch(e) {
    if(e.message.startsWith("That position")) toast(e.message); else error(e.message);
    if(current) $("timeline").value=current.replay.legal_balls_bowled;
  } finally {busy=false}
}
function jump(matchId) {
  const notation = ({1359487:"19.1",1304086:"19.0"})[matchId] || "0.0";
  move("load",{matchId,notation});
}
function render() {
  const {replay:r,match:m,card} = current;
  text("match",m.bowl+" v "+m.bat);
  text("meta",date(m.date)+"  ·  "+m.venue+(m.city&&!m.venue.includes(m.city)?", "+m.city:""));
  text("team",m.bat+"  /  Batting");
  text("score",r.runs+"/"+r.wickets);
  text("overs",r.overs_notation+" ov");
  text("equation",r.is_innings_complete?"Result":"Target "+r.target+"  /  Need");
  $("need").classList.toggle("done",r.is_innings_complete);
  if(r.is_innings_complete) text("need",m.bat+" "+r.outcome);
  else html("need",r.runs_needed+"<small>off</small>"+r.balls_remaining);
  const over=card.play.at(-1)?.over||1;
  const balls=card.play.filter(b=>b.over===over);
  const total=balls.reduce((n,b)=>n+b.runs,0);
  text("over-label","Over "+over+"  /  "+total+(total===1?" run":" runs"));
  html("dots",balls.map(b=>marks(b.mark)).join("")+marks("").repeat(Math.max(0,6-balls.filter(b=>b.legal).length)));
  const player=(id,tag)=>{
    const p=card.batters.find(b=>b.id===id);
    return '<div><span>'+tag+'</span>'+esc(p?.name||"Pending")+(p?'<b>'+p.runs+' ('+p.balls+')</b>':'')+'</div>';
  };
  const bowler=card.bowlers.find(b=>b.id===r.bowler);
  html("players",player(r.striker,r.is_innings_complete?"Last striker":"On strike")+player(r.non_striker,"Partner")+
    '<div><span>Last bowler</span>'+esc(bowler?.name||"Pending")+(bowler?'<b>'+bowler.wickets+'–'+bowler.runs+' ('+bowler.overs+')</b>':'')+'</div>');
  $("timeline").value=r.legal_balls_bowled;
  $("timeline").setAttribute("aria-valuetext",r.overs_notation+" overs");
  text("position",r.overs_notation);
  $("prev").disabled=r.cursor===0;
  $("play").disabled=$("next").disabled=r.is_innings_complete;
  text("rate","CRR "+(r.legal_balls_bowled?(6*r.runs/r.legal_balls_bowled).toFixed(2):"—"));
  drawChart(card.play);
  html("deliveries",deliveryList(card.play.slice(-3)));
  text("pin-count",saved.length);
  answer=null;
  text("answer","Checking the archive…");
  text("query-label","Replay · "+r.overs_notation);
  $("proof").hidden=$("follow").hidden=true;
  $("copy").disabled=$("pin").disabled=true;
}
function deliveryList(balls) {
  return balls.slice().reverse().map(b=>'<div class="played"><time>'+esc(b.stamp)+'</time>'+marks(b.mark)+
    '<span class="event">'+esc(b.bowler)+' to '+esc(b.batter)+(b.wicket?" · "+esc(b.kind):"")+'</span><strong>'+b.score+'/'+b.wickets+'</strong></div>').join("")||"<p>Step forward to see the first delivery.</p>";
}
function drawChart(play) {
  const overs=Array.from({length:20},(_,i)=>play.filter(b=>b.over===i+1));
  const runs=overs.map(balls=>balls.reduce((t,b)=>t+b.runs,0));
  const largest=Math.max(12,...runs);
  const tip=i=>"Over "+(i+1)+" · "+runs[i]+" runs · "+overs[i].filter(b=>b.wicket).length+" wkts";
  text("bar-label","Runs per over");
  $("chart").replaceChildren();
  overs.forEach((balls,i)=>{
    if(!balls.length) return;
    const bar=document.createElement("button");
    bar.className="bar"+(i===play.at(-1).over-1?" last":"");
    bar.style.height=Math.max(4,88*runs[i]/largest)+"%";
    bar.setAttribute("aria-label",tip(i));
    if(balls.some(b=>b.wicket)) bar.innerHTML="<i></i>";
    bar.onmouseenter=bar.onfocus=()=>text("bar-label",tip(i));
    bar.onmouseleave=bar.onblur=()=>text("bar-label","Runs per over");
    bar.onclick=()=>modal(tip(i),deliveryList(balls));
    $("chart").append(bar);
  });
}

const prompts={
  chase_history:"Has anyone won from here?", head_to_head:"Head to head", recent:"Last six",
  venue:"Venue history", batter:"Batter figures",bowler:"Bowler figures",situation:"Match equation",
  prior_finish:"How did he finish?", closing_line:"Give me a closing line"
};
function parse(input) {
  const q=input.toLowerCase().replace(/[?.!]+$/,"").trim();
  if(/^(and now|now|how about now|what about now|again|repeat|same question)$/.test(q)) return lastAsk||{intent:"chase_history"};
  const names=q.match(/^(?:how (?:did|has|does) )?(.+?)(?: do| done| perform| performed| fare| fared)? (?:vs\.?|versus|against) (.+?)(?: before today| today| historically| in the ipl)?$/);
  if(names) return {intent:"head_to_head",batter:names[1],bowler:names[2]};
  const rules=[
    ["prior_finish",/how (did|was).*(finish|end|do it)|winning sequence/],
    ["closing_line",/clos(ing|e)|wrap up/],["cue",/give me|interesting|insight|dead air/],
    ["head_to_head",/head.to.head|h2h|matchup|these two/],
    ["venue",/venue|ground|stadium/],["recent",/last (six|6)|momentum|recent/],
    ["bowler",/bowler|spell|bowling/],["batter",/batter|striker|batting|how many sixes/],
    ["chase_history",/won from|history|anyone|chase|precedent|how often|ever won/],
    ["situation",/need|target|equation|score|left/]
  ];
  return {intent:rules.find(([,test])=>test.test(q))?.[0]};
}
function show(response,label) {
  const r=current.replay;
  answer=response;
  text("query-label",label+"  /  "+r.overs_notation);
  text("answer",answer.line);
  const n=answer.sourceMatchIds?.length||0;
  $("proof").hidden=!n;
  html("proof",svg("layers")+n+(n===1?" source match":" source matches")+" ↗");
  $("copy").disabled=$("pin").disabled=answer.status!=="ok";
  $("pin").setAttribute("aria-pressed",saved.some(item=>item.key===pinKey()));
  $("follow").hidden=!(answer.intent==="chase_history" && answer.wins===1);
  $("result").classList.remove("fresh");
  requestAnimationFrame(()=>$("result").classList.add("fresh"));
  document.querySelectorAll(".chips button").forEach(button=>button.classList.toggle("active",button.dataset.intent===answer.intent));
}
async function query(payload,auto=false,label="") {
  if(!current||busy&&!auto) return;
  voice.cancel();
  text("heard","");
  if(!auto) stop();
  cancel();
  const r=current.replay,turnId=String(serial);
  let {intent,batter,bowler}=payload;
  if(intent==="cue") intent=r.is_innings_complete?"closing_line":r.cursor?"recent":"situation";
  if(!intent) return show({line:"Try chase history, last six, venue, or two names like Rinku vs Dayal."},"Try another question");
  const title=auto?"Suggested line":label||prompts[intent];
  if(intent==="head_to_head"){
    batter=batter||r.striker;
    bowler=bowler||r.bowler;
    if(!batter||!bowler) return show({line:"Enter both names, for example Rinku vs Dayal."},title);
  }
  request=new AbortController();
  $("ask").setAttribute("aria-busy","true");
  try {
    const data=await api("/stats/query",{turnId,snapshotId:r.snapshot_id,intent,batter,bowler},request.signal);
    if(turnId!==String(serial)||data.turnId!==turnId||data.snapshotId!==current.replay.snapshot_id) return;
    if(data.status==="stale") return move("state");
    if(!auto&&data.status==="ok"&&intent!=="prior_finish") lastAsk=payload;
    show(data,title);
  } catch(e) {
    if(e.name!=="AbortError"&&turnId===String(serial)) error(e.message);
  } finally {
    if(turnId===String(serial)) $("ask").removeAttribute("aria-busy");
  }
}
function startTurn() {
  if(!current||busy) return;
  stop();
  if($("ask").hasAttribute("aria-busy")) interrupt();
  const r=current.replay;
  return {id:r.snapshot_id,turnId:String(++serial),at:current.match.bat+" · "+r.overs_notation};
}
async function voiceLookup(tool,snapshot,signal) {
  const r=current.replay;
  if(snapshot.id!==r.snapshot_id) return;
  const payload=tool.intent==="repeat"?lastAsk||{intent:"chase_history"}:tool;
  let {intent,batter,bowler}=payload;
  if(intent==="cue") intent=r.is_innings_complete?"closing_line":r.cursor?"recent":"situation";
  if(intent==="head_to_head"){
    batter=batter||r.striker;
    bowler=bowler||r.bowler;
    if(!batter||!bowler) intent="clarify";
  }
  const data=await api("/speech/lookup",{turnId:snapshot.turnId,snapshotId:snapshot.id,intent,batter,bowler},signal);
  if(signal.aborted||snapshot.id!==current.replay.snapshot_id||data.snapshotId!==snapshot.id||
      data.turnId!==snapshot.turnId||String(serial)!==snapshot.turnId) return;
  if(data.status==="stale"){move("state");return}
  if(data.status==="ok"&&intent!=="prior_finish") lastAsk=payload;
  const {ticket,...visible}=data;
  show(visible,"Voice · "+(prompts[intent]||"Replay"));
  return data;
}
function trialHistory(trials) {
  const secs=ms=>ms===undefined?"—":(ms/1000).toFixed(2)+" s";
  const rows=trials.map(t=>'<div class="trial"><strong>'+esc(t.at)+' · '+esc(t.outcome)+'</strong>'+
    '<p>'+esc(t.transcript||"No transcript")+'</p><p>'+esc(t.line||"No answer")+'</p>'+
    '<small>Playback start '+secs(t.startMs)+' · Heard fact '+secs(t.factMs)+' · End '+secs(t.endMs)+'</small>'+
    (t.sources?.length?'<details><summary>Sources ('+t.sources.length+')</summary>'+esc(t.sources.join(", "))+'</details>':"")+'</div>');
  modal("Voice trials","<p>Press F as you hear the key fact. Times start at mic release. Check accuracy against sources separately. These trials clear on reload.</p>"+(rows.join("")||"<p>No trials yet.</p>"));
}
const voice=bindVoice({begin:startTurn,lookup:voiceLookup,showTrials:trialHistory,icon:svg});
function modal(title,content) {
  stop();
  voice.cancel();
  text("modal-title",title);
  html("content",content);
  $("content").scrollTop=0;
  $("modal").showModal();
}
function library() {
  modal("Match library",'<input id="filter" class="field" aria-label="Search matches" placeholder="Team, year, venue or match ID"><div id="games"></div>');
  const filter=$("filter");
  const list=()=>{
    const terms=filter.value.toLowerCase().trim().split(/\s+/);
    const rows=matches.filter(m=>{
      const words=[m.bat,m.bowl,m.team1,m.team2,m.city,m.venue,m.date,m.matchId].join(" ").toLowerCase();
      return terms.every(term=>words.includes(term));
    });
    html("games",rows.length?'<p>'+rows.length+' matches · two featured replays open in the last over</p>'+rows.map(m=>
      '<button class="row" data-match="'+m.matchId+'"><span><strong>'+esc(m.bowl)+' v '+esc(m.bat)+' · '+date(m.date)+'</strong><small>'+esc(m.venue)+' · #'+m.matchId+'</small></span><b>'+(m.featured?"Featured ↗":"Replay ↗")+'</b></button>').join(""):
      '<p>No matches found. Try a team code or another year.</p><button id="clear">Clear search</button>');
    if($("clear")) $("clear").onclick=()=>{filter.value="";list();filter.focus()};
  };
  filter.oninput=list;
  list();
  filter.focus();
  $("games").onclick=e=>{
    const btn=e.target.closest("[data-match]");
    if(btn){$("modal").close();jump(Number(btn.dataset.match))}
  };
}
function evidence(a) {
  let note=a.details?.note||"From the supplied IPL archive.";
  if(a.intent==="head_to_head") note="Earlier IPL meetings only · batter runs exclude extras.";
  if(a.intent==="prior_finish") note="Closing deliveries in the referenced chase.";
  const rows=a.evidence||a.details?.rows||a.sourceMatchIds.map(id=>{
    const m=matches.find(m=>m.matchId===id);
    return {match_id:id,date:m?.date,batting_team:m?.bat,bowling_team:m?.bowl,summary:m?.venue};
  });
  const proof=rows.map(row=>{
    let detail=row.summary||row.venue||"";
    if(row.details?.balls!==undefined) detail=row.details.runs+" runs off "+row.details.balls+" · dismissals "+row.details.dismissals;
    else if(row.details?.sequence) detail=row.details.sequence.join(" · ");
    else if(row.result) detail=(row.is_tie?"Tied":(row.chase_won?row.batting_team:row.bowling_team)+" "+row.result);
    return '<div class="row"><span><strong>'+esc(row.batting_team)+' v '+esc(row.bowling_team)+'</strong><small>'+
      (row.date?date(row.date)+" · ":"")+esc(detail)+'</small></span><b>#'+esc(row.match_id)+'</b></div>';
  }).join("");
  modal("Match evidence",'<h3>'+esc(a.line)+'</h3><p>'+esc(note)+'</p>'+proof);
}
function scorecard() {
  const {card:c,match:m}=current;
  function table(head,rows){
    return '<table><thead><tr>'+head.map(t=>'<th>'+t+'</th>').join("")+'</tr></thead><tbody>'+
      rows.map(row=>'<tr>'+row.map(t=>'<td>'+esc(t)+'</td>').join("")+'</tr>').join("")+'</tbody></table>';
  }
  modal("Replay scorecard",'<p>'+esc(m.bowl)+' '+m.firstInningsTotal+' · '+esc(m.bat)+' '+current.replay.runs+'/'+current.replay.wickets+' at '+current.replay.overs_notation+'</p>'+
    (c.play.length?'<h3>Batting</h3>'+table(["Batter","R","B","4s","6s"],c.batters.map(b=>[b.name+(b.dismissal?" · "+b.dismissal:"*"),b.runs,b.balls,b.fours,b.sixes]))+
    '<h3>Bowling</h3>'+table(["Bowler","O","R","W"],c.bowlers.map(b=>[b.name,b.overs,b.runs,b.wickets])):"<p>No deliveries yet.</p>"));
}
function pinKey(){return current.replay.match_id+"/"+current.replay.cursor+"/"+answer.line}
function pin() {
  const key=pinKey(),existing=saved.some(item=>item.key===key);
  if(existing) saved=saved.filter(item=>item.key!==key);
  else saved.unshift({key,answer,tag:current.match.bowl+" v "+current.match.bat+" · "+current.replay.overs_notation+" ov"});
  try {sessionStorage.setItem("savedLines",JSON.stringify(saved))} catch {}
  text("pin-count",saved.length);
  $("pin").setAttribute("aria-pressed",!existing);
  toast(existing?"Line removed":"Saved in this tab");
}
function examples() {
  modal("Supported questions",'<p>Text shortcuts · choose one to run it now.</p>'+
    [...Object.values(prompts),"Rinku vs Dayal","And now?"].map(x=>'<button class="row">'+esc(x)+'</button>').join(""));
  $("content").querySelectorAll("button").forEach(b=>b.onclick=()=>{$("modal").close();query(parse(b.textContent),false,b.textContent)});
}
$("ask").onsubmit=e=>{
  e.preventDefault();
  const q=$("question").value.trim();
  if(!q) return examples();
  query(parse(q),false,q);
  $("question").value="";
  $("question").blur();
};
$("chips").onclick=e=>{
  const item=e.target.closest("[data-intent]");
  if(item) query({intent:item.dataset.intent});
};
$("library").onclick=library;
$("retry").onclick=connect;
$("scorecard").onclick=scorecard;
$("examples").onclick=examples;
$("cancel").onclick=interrupt;
$("log").onclick=()=>modal("Played deliveries",deliveryList(current.card.play));
$("reset").onclick=()=>jump(current.replay.match_id);
$("next").onclick=()=>move("step",{delta:1});
$("prev").onclick=()=>move("step",{delta:-1});
$("play").onclick=autoplay;
$("speed").onclick=()=>{
  speed=speed===1?2:speed===2?4:1;
  text("speed",speed+"×");
  $("speed").setAttribute("aria-label","Playback speed, "+speed+" times");
};
$("timeline").oninput=e=>{stop();text("position",notation(Number(e.target.value)))};
$("timeline").onchange=e=>move("seek",{notation:notation(Number(e.target.value))});
$("proof").onclick=()=>evidence(answer);
$("follow").onclick=()=>query({intent:"prior_finish"});
$("copy").onclick=async()=>{
  try {await navigator.clipboard.writeText(answer.line);toast("Line copied")} catch {toast("Select the line and copy it manually")}
};
$("pin").onclick=pin;
$("saved").onclick=()=>{
  modal("Saved lines",saved.map(item=>'<button class="row"><span>'+esc(item.answer.line)+'<small>Replay · '+esc(item.tag)+' · View sources ↗</small></span></button>').join("")||"<p>Bookmark a line to keep it here for this tab.</p>");
  $("content").querySelectorAll("button").forEach((button,i)=>button.onclick=()=>evidence(saved[i].answer));
};
$("keys").onclick=()=>modal("Keyboard shortcuts",Object.entries({"← / →":"Previous / next delivery","Hold Space or V":"Speak a question","F":"Mark key fact heard","P":"Play / pause","R":"Reset replay","/":"Ask a question","Esc":"Close or cancel"}).map(([key,title])=>'<div class="row"><span>'+title+'</span><b>'+key+'</b></div>').join(""));
$("close").onclick=()=>$("modal").close();
$("modal").onclick=e=>{if(e.target===$("modal")) $("modal").close()};
document.addEventListener("keydown",e=>{
  if($("modal").open||!current||e.ctrlKey||e.altKey||e.metaKey) return;
  if(e.key==="Escape"){interrupt();return}
  if(e.target.tagName==="INPUT") return;
  if(e.key===" "&&e.target.tagName==="BUTTON") return;
  const action={ArrowRight:"next",ArrowLeft:"prev",p:"play",r:"reset"}[e.key];
  if(action){e.preventDefault();$(action).click()}
  if(e.key==="/"){e.preventDefault();$("question").focus()}
});
connect();
