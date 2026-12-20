import {bindVoice,deskFetch} from "./voice.js";
import {bindVikram} from "./vikram.js";

// Third Mic · Voice-First IPL Assistant with optional 3-page Replay Desk.
// Default landing view is the minimal Voice Stage; "take me to the scoreboard" opens Page 3.
// The server owns the replay cursor, zero-leakage state, and historical evidence.
const $ = id => document.getElementById(id);
const icons = {
  mic:"M9 5a3 3 0 0 1 6 0v7a3 3 0 0 1-6 0ZM5 11v1a7 7 0 0 0 14 0v-1M12 19v3M9 22h6",
  sound:"M3 9h4l5-5v16l-5-5H3ZM16 8a6 6 0 0 1 0 8m3-11a10 10 0 0 1 0 14",
  silent:"M3 9h4l5-5v16l-5-5H3ZM16 9l6 6m0-6-6 6",
  keys:"M2 5h20v14H2zM5 9h.5m3 0H9m3 0h.5m3 0h.5m3 0h.1M5 12h.5m3 0H9m3 0h.5m3 0h.5m3 0h.1M8 15h8",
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
const dateFmt = value => new Date(value + "T12:00:00").toLocaleDateString("en-GB",{day:"numeric",month:"short",year:"numeric"});
const notation = n => Math.floor(n/6) + "." + n%6;
const text = (id,value) => {$(id).textContent = value};
const html = (id,value) => {$(id).innerHTML = value};
const ballChip = (mark,latest=false) => {
  const cls = ({6:"hit",4:"four",W:"out","":"blank"}[mark] || "") + (latest ? " is-latest" : "");
  return '<span class="ball '+cls+'">'+esc(mark||"·")+'</span>';
};

// Search-only franchise rename aliases so legacy/modern names both find accurate matches.
const SEARCH_ALIASES = {
  RCB:"royal challengers bangalore bengaluru",
  DC:"delhi capitals daredevils dd",
  DD:"delhi capitals daredevils dc",
  PBKS:"punjab kings kings xi kxip",
  KXIP:"punjab kings kings xi pbks",
  RPS:"rising pune supergiant supergiants",
  SRH:"sunrisers hyderabad",
  DEC:"deccan chargers",
  KKR:"kolkata knight riders",
  GT:"gujarat titans",
  CSK:"chennai super kings",
  MI:"mumbai indians",
  RR:"rajasthan royals",
  LSG:"lucknow super giants",
  GL:"gujarat lions",
  PWI:"pune warriors",
  KTK:"kochi tuskers kerala",
};
const NOISE_WORDS = new Set(["vs","v","versus","and","at","on","in","the","match"]);

let matches = [], catalogReady = false, currentPage = "voice";
let filteredMatches = [], selectedMatchId = null, activeResultIdx = -1;
let current, teamHistory = null, answer, lastAsk, mode = "replay", timer, busy = false, speed = 1, serial = 0, request;
let navigation = new AbortController();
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
  const response = await deskFetch(path,{...options,signal,cache:"no-store"});
  if(response.status === 409) throw new Error("Replay expired. Reconnect to open this match again.");
  if(!response.ok) throw new Error(response.status === 400 ? "That position wasn’t reached in this chase." : "Connection lost. Reconnect to the replay desk.");
  return response.json();
}
function showError(message) {
  stop();
  $("banner").querySelector("span").textContent=message;
  $("banner").hidden=false;
  $("loader").hidden=true;
}
function cancel() {
  request?.abort();
  request=null;
  serial++;
  $("ask").removeAttribute("aria-busy");
}
function interrupt() {
  voice.cancel();
  stop();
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

// ── PAGE ROUTING (voice default + welcome/search/desk) ───────────────────────
function setPage(page, pushHash=true, matchId=null) {
  navigation.abort();
  navigation = new AbortController();
  busy = false;
  if(page !== "desk" && page !== "voice") voice.cancel();
  if(page !== "desk") stop();
  if(page !== "desk" && page !== "voice") cancel();
  currentPage = page;
  $("banner").hidden = true;
  $("page-vikram").hidden = page !== "vikram";
  $("page-welcome").hidden = page !== "welcome";
  $("page-search").hidden = page !== "search";
  $("page-desk").hidden = page !== "desk";
  $("keys").hidden = page !== "desk";
  $("nav-voice").hidden = page === "vikram";

  const back = $("nav-back");
  if(page === "vikram" || page === "welcome"){
    back.hidden = true;
  } else if(page === "welcome"){
    back.hidden = false;
    text("nav-back","← Voice");
  } else if(page === "search"){
    back.hidden = false;
    text("nav-back","← Voice");
  } else {
    back.hidden = false;
    text("nav-back","← Change match");
  }

  const active = page === "vikram" ? $("page-vikram") : page === "welcome" ? $("page-welcome") : page === "search" ? $("page-search") : $("page-desk");
  if(pushHash && active){
    active.classList.remove("stage-in");
    void active.offsetWidth;
    active.classList.add("stage-in");
  }

  if(pushHash){
    const nextHash = page === "desk" && matchId ? "#desk/"+matchId : "#"+page;
    if(location.hash !== nextHash) history.pushState({page,matchId},"",nextHash);
  }
}

async function ensureActiveState() {
  if(current) return current;
  try {
    const data = await api("/replay/state");
    current = data;
    selectedMatchId = data.replay.match_id;
    updateStageMeta();
    return data;
  } catch {
    return null;
  }
}

function updateStageMeta() {
  if(!$("stage-match") || !current) return;
  const {match:m, replay:r} = current;
  text("stage-match", m.bowl+" v "+m.bat+" · "+dateFmt(m.date)+" · "+r.overs_notation+" ov ("+r.runs+"/"+r.wickets+")");
}

async function ensureCatalog() {
  if(catalogReady) return true;
  try {
    const list = await api("/matches?limit=2000");
    matches = list.matches;
    catalogReady = true;
    const summary = list.total.toLocaleString("en-US")+" eligible chases · IPL 2008–2026";
    if($("voice-coverage")) text("voice-coverage", summary);
    text("welcome-coverage", summary);
    text("search-coverage", summary);
    text("coverage", summary);
    renderSearchResults($("match-search-input").value);
    return true;
  } catch(e) {
    showError(e.message);
    return false;
  }
}

// ── PAGE 2: MATCH SEARCH ─────────────────────────────────────────────────────
function matchSearchHaystack(m) {
  return [
    m.matchId, m.date, m.season, m.city, m.venue,
    m.team1, m.team2, m.bat, m.bowl,
    SEARCH_ALIASES[m.bat] || "", SEARCH_ALIASES[m.bowl] || "",
  ].join(" ").toLowerCase();
}
function filterMatches(raw) {
  const cleaned = raw.toLowerCase().replace(/[^a-z0-9\s]/g," ").trim();
  const tokens = cleaned ? cleaned.split(/\s+/).filter(t => t && !NOISE_WORDS.has(t)) : [];
  if(!tokens.length) return matches.slice(0,25);

  const scored = [];
  for(const m of matches){
    const hay = matchSearchHaystack(m);
    if(!tokens.every(tok => hay.includes(tok))) continue;
    let score = m.featured ? 40 : 0;
    if(tokens.some(t => t === String(m.matchId))) score += 200;
    if(tokens.some(t => t === m.bat.toLowerCase() || t === m.bowl.toLowerCase())) score += 20;
    if(tokens.some(t => t === String(m.season))) score += 10;
    scored.push({m, score});
  }
  scored.sort((a,b) => b.score - a.score || b.m.date.localeCompare(a.m.date) || b.m.matchId - a.m.matchId);
  return scored.slice(0,25).map(x => x.m);
}
function updateSelectedUI() {
  const chosen = matches.find(m => m.matchId === selectedMatchId);
  if(chosen){
    html("selected-preview","Selected: <strong>"+esc(chosen.bowl)+" v "+esc(chosen.bat)+"</strong> · "+dateFmt(chosen.date)+" · #"+chosen.matchId);
    $("btn-enter-match").disabled = false;
  } else {
    text("selected-preview","No match selected yet");
    $("btn-enter-match").disabled = true;
  }
}
function renderSearchResults(queryText) {
  filteredMatches = filterMatches(queryText);
  $("btn-search-clear").hidden = !queryText.trim();
  if(!filteredMatches.length){
    activeResultIdx = -1;
    html("search-results",'<div class="search-empty">No matching IPL games found. Try team codes (e.g. GT vs KKR), year, venue, or match ID.</div>');
    return;
  }
  if(selectedMatchId !== null){
    activeResultIdx = filteredMatches.findIndex(m => m.matchId === selectedMatchId);
  } else {
    activeResultIdx = -1;
  }
  html("search-results", filteredMatches.map((m,idx) => {
    const isSel = m.matchId === selectedMatchId;
    const isAct = idx === activeResultIdx;
    return '<button type="button" role="option" aria-selected="'+isSel+'" data-idx="'+idx+'" data-match="'+m.matchId+'" class="search-option'+(isSel?" is-selected":"")+(isAct?" is-active":"")+'">'
      +'<span><strong>'+esc(m.bowl)+' v '+esc(m.bat)+' · '+dateFmt(m.date)+'</strong>'
      +'<small>'+esc(m.venue)+' · Season '+esc(m.season)+' · #'+m.matchId+'</small></span>'
      +'<b>'+(m.featured?"Featured":"Select")+'</b></button>';
  }).join(""));
}
function pickMatch(matchId) {
  selectedMatchId = Number(matchId);
  const m = matches.find(x => x.matchId === selectedMatchId);
  if(m){
    $("match-search-input").value = m.bowl+" v "+m.bat+" "+m.date.slice(0,4);
    $("btn-search-clear").hidden = false;
  }
  updateSelectedUI();
  renderSearchResults(m ? String(m.matchId) : $("match-search-input").value);
  $("btn-enter-match").focus();
}
function highlightOption(nextIdx) {
  if(!filteredMatches.length) return;
  activeResultIdx = (nextIdx + filteredMatches.length) % filteredMatches.length;
  $("search-results").querySelectorAll(".search-option").forEach((el,i) => {
    el.classList.toggle("is-active", i === activeResultIdx);
    if(i === activeResultIdx) el.scrollIntoView({block:"nearest"});
  });
}

async function openDeskForMatch(matchId, pushHash=true) {
  const id = Number(matchId);
  if(!id) return;
  setPage("desk", pushHash, id);
  const {signal} = navigation;
  $("desk-content").hidden = true;
  $("loader").hidden = false;
  teamHistory = null;
  lastAsk = null;
  $("question").value = "";
  cancel();

  const ok = await ensureCatalog();
  if(!ok || signal.aborted) return;

  try {
    const [data, hist] = await Promise.all([
      api("/replay/load",{matchId:id, openLastTwoOvers:true},signal),
      api("/matches/"+id+"/team-history",null,signal).catch(() => null),
    ]);
    if(signal.aborted) return;
    current = data;
    teamHistory = hist;
    $("loader").hidden = true;
    $("desk-content").hidden = false;
    render();
    renderTeamHistory();
    query({intent:data.replay.is_innings_complete ? "closing_line" : "chase_history"}, true);
  } catch(e) {
    if(!signal.aborted) showError(e.message);
  }
}

// ── PAGE 3: REPLAY DESK ──────────────────────────────────────────────────────
async function move(action,body,auto=false) {
  voice.cancel();
  text("heard","");
  if(busy || $("desk-content").hidden) return;
  const {signal} = navigation;
  if(!auto) stop();
  busy = true;
  cancel();
  try {
    const data = await api("/replay/"+action,body,signal);
    if(signal.aborted) return;
    if(!current || data.replay.match_id !== current.replay.match_id || data.replay.cursor < current.replay.cursor){
      lastAsk = null;
      $("question").value = "";
    }
    current = data;
    $("banner").hidden = $("loader").hidden = true;
    $("desk-content").hidden = false;
    if(data.replay.is_innings_complete) stop();
    render();
    query({intent:data.replay.is_innings_complete ? "closing_line" : "chase_history"}, true);
  } catch(e) {
    if(signal.aborted) return;
    if(e.message.startsWith("That position")) toast(e.message); else showError(e.message);
    if(current) $("timeline").value = current.replay.legal_balls_bowled;
  } finally {if(!signal.aborted) busy = false}
}

function renderLastTwoOvers(play) {
  if(!play.length){
    html("last-two-overs",'<div class="two-overs-empty">No balls bowled yet — press Next to start.</div>');
    return;
  }
  const latestOver = play.at(-1).over;
  const startOver = Math.max(1, latestOver - 1);
  const rows = [];
  for(let ov = startOver; ov <= latestOver; ov++){
    const balls = play.filter(b => b.over === ov);
    if(!balls.length) continue;
    const runs = balls.reduce((sum,b) => sum + b.runs, 0);
    const legalCount = balls.filter(b => b.legal).length;
    const isCurrent = ov === latestOver;
    const blanks = isCurrent ? Math.max(0, 6 - legalCount) : 0;
    const chips = balls.map((b,idx) => ballChip(b.mark, isCurrent && idx === balls.length - 1)).join("")
      + ballChip("").repeat(blanks);
    rows.push(
      '<div class="over-row">'
      +'<div class="over-row-head"><strong>Over '+ov+'</strong><small>'+runs+(runs===1?" run":" runs")+'</small></div>'
      +'<div class="dots">'+chips+'</div>'
      +'</div>'
    );
  }
  html("last-two-overs", rows.join(""));
}

function render() {
  const {replay:r, match:m, card} = current;
  text("match", m.bowl+" v "+m.bat);
  text("meta", dateFmt(m.date)+"  ·  "+m.venue+(m.city && !m.venue.includes(m.city) ? ", "+m.city : ""));
  text("team", m.bat+"  /  Batting");
  text("score", r.runs+"/"+r.wickets);
  text("overs", r.overs_notation+" ov");
  text("equation", r.is_innings_complete ? "Result" : "Target "+r.target+"  /  Need");
  $("need").classList.toggle("done", r.is_innings_complete);
  if(r.is_innings_complete) text("need", m.bat+" "+r.outcome);
  else html("need", r.runs_needed+"<small>off</small>"+r.balls_remaining);

  renderLastTwoOvers(card.play);

  const player = (id,tag) => {
    const p = card.batters.find(b => b.id === id);
    return '<div><span>'+tag+'</span>'+esc(p?.name || "Pending")+(p ? '<b>'+p.runs+' ('+p.balls+')</b>' : '')+'</div>';
  };
  const bowler = card.bowlers.find(b => b.id === r.bowler);
  html("players",
    player(r.striker, r.is_innings_complete ? "Last striker" : "On strike")
    + player(r.non_striker, "Partner")
    + '<div><span>Last bowler</span>'+esc(bowler?.name || "Pending")+(bowler ? '<b>'+bowler.wickets+'–'+bowler.runs+' ('+bowler.overs+')</b>' : '')+'</div>'
  );

  $("timeline").value = r.legal_balls_bowled;
  $("timeline").setAttribute("aria-valuetext", r.overs_notation+" overs");
  text("position", r.overs_notation);
  $("prev").disabled = r.cursor === 0;
  $("play").disabled = $("next").disabled = r.is_innings_complete;
  text("rate","CRR "+(r.legal_balls_bowled ? (6*r.runs/r.legal_balls_bowled).toFixed(2) : "—"));
  updateStageMeta();
  drawChart(card.play);
  html("deliveries", deliveryList(card.play.slice(-3)));
  text("pin-count", saved.length);
  answer = null;
  text("answer","Checking the archive…");
  text("query-label","Replay · "+r.overs_notation);
  $("understood").hidden = true;
  text("understood","");
  $("proof").hidden = $("follow").hidden = true;
  $("copy").disabled = $("pin").disabled = true;
}

function renderTeamHistory() {
  if(!teamHistory){
    text("history-cutoff","Unavailable");
    html("history-summary","");
    $("history-note").hidden = true;
    html("history-list",'<div class="history-empty">Could not load prior team history.</div>');
    return;
  }
  const h = teamHistory;
  text("history-cutoff","Prior to "+dateFmt(h.cutoffDate));
  const pills = [
    {val:h.played, label:"Played", accent:false},
    {val:h.team1.wins, label:h.team1.code+" wins", accent:h.team1.wins >= h.team2.wins && h.team1.wins > 0},
    {val:h.team2.wins, label:h.team2.code+" wins", accent:h.team2.wins > h.team1.wins},
  ];
  if(h.ties > 0) pills.push({val:h.ties, label:h.ties===1?"Tie":"Ties", accent:false});
  if(h.noResults > 0) pills.push({val:h.noResults, label:"NR", accent:false});

  html("history-summary", pills.map(p =>
    '<div class="stat-pill'+(p.accent?" accent":"")+'"><strong>'+p.val+'</strong><small>'+esc(p.label)+'</small></div>'
  ).join(""));

  if(h.includesRenamed && h.includesRenamed.length){
    text("history-note","Includes prior franchise name: "+h.includesRenamed.join(", "));
    $("history-note").hidden = false;
  } else {
    $("history-note").hidden = true;
  }

  if(!h.meetings.length){
    html("history-list",'<div class="history-empty">First IPL meeting between '+esc(h.team1.code)+' and '+esc(h.team2.code)+'.</div>');
    return;
  }

  html("history-list", h.meetings.map(g => {
    const label = g.isTie ? "Tie" : g.isNoResult ? "No result" : (g.winnerCode || "Winner")+" "+g.result;
    return '<div class="history-item">'
      +'<span><strong>'+esc(label)+'</strong><small>'+dateFmt(g.date)+' · '+esc(g.city || g.venue)+'</small></span>'
      +'<b>#'+g.matchId+'</b>'
      +'</div>';
  }).join(""));
}

function deliveryList(balls) {
  return balls.slice().reverse().map(b =>
    '<div class="played"><time>'+esc(b.stamp)+'</time>'+ballChip(b.mark)
    +'<span class="event">'+esc(b.bowler)+' to '+esc(b.batter)+(b.wicket?" · "+esc(b.kind):"")+'</span><strong>'+b.score+'/'+b.wickets+'</strong></div>'
  ).join("") || "<p>Press Next to see the first delivery.</p>";
}

function drawChart(play) {
  const overs = Array.from({length:20},(_,i) => play.filter(b => b.over === i+1));
  const runs = overs.map(balls => balls.reduce((t,b) => t+b.runs, 0));
  const largest = Math.max(12,...runs);
  const tip = i => "Over "+(i+1)+" · "+runs[i]+" runs · "+overs[i].filter(b => b.wicket).length+" wkts";
  text("bar-label","Runs per over");
  $("chart").replaceChildren();
  overs.forEach((balls,i) => {
    if(!balls.length) return;
    const bar = document.createElement("button");
    bar.type = "button";
    bar.className = "bar"+(i === play.at(-1).over - 1 ? " last" : "");
    bar.style.height = Math.max(4,88*runs[i]/largest)+"%";
    bar.setAttribute("aria-label", tip(i));
    if(balls.some(b => b.wicket)) bar.innerHTML = "<i></i>";
    bar.onmouseenter = bar.onfocus = () => text("bar-label", tip(i));
    bar.onmouseleave = bar.onblur = () => text("bar-label","Runs per over");
    bar.onclick = () => modal(tip(i), deliveryList(balls));
    $("chart").append(bar);
  });
}

// ── CHATBOT / QUESTIONS ──────────────────────────────────────────────────────
const prompts = {
  chase_history:"Has anyone won from here?", head_to_head:"Head to head", recent:"Last six",
  venue:"Venue history", player_statistics:"Player stats", match_player:"Match figures",
  batter:"Batter figures", bowler:"Bowler figures", situation:"Match equation",
  chase_winners:"Who did it?", prior_finish:"How did he finish?", closing_line:"Give me a closing line",
  find_matches:"Find match", select_match:"Match loaded", team_history:"Team history",
  read_evidence:"Source matches", navigate:"Opening view", replay_control:"Replay",
  set_scope:"Scope", set_voice:"Voice", repeat_last:"Repeat", save_line:"Saved",
  read_saved:"Saved lines", sleep_voice:"Standing by"
};
function isWinnerQuestion(input) {
  const q = input.toLowerCase().replace(/[,.?!]/g,"").replace(/\s+/g," ").trim()
    .replace(/^(?:(?:and|so|then|okay|ok|can you tell me|tell me) )+/,"").replace(/ please$/,"");
  return /^(?:who|which teams?|what teams?) (?:did (?:it|that)|managed (?:it|that)|pulled (?:it|that) off)$/.test(q)
    || /^(?:who|which teams?|what teams?) won(?: (?:those|these)(?: \w+)?(?: chases| matches)?| the(?: \w+)? (?:chases|matches))?$/.test(q)
    || /^who were (?:they|(?:those|the)(?: \w+)? (?:teams|winners))$/.test(q)
    || /^(?:name|list) (?:the|those)(?: \w+)? (?:teams|winners)$/.test(q)
    || /^(?:what|which) teams?(?: were (?:they|those))?$/.test(q);
}
function setMode(next) {
  mode = next === "archive" ? "archive" : "replay";
  for (const [rId, aId] of [["mode-replay", "mode-archive"], ["vikram-mode-replay", "vikram-mode-archive"]]) {
    const rb = $(rId), ab = $(aId);
    if (rb) {
      rb.classList.toggle("active", mode === "replay");
      rb.setAttribute("aria-pressed", String(mode === "replay"));
    }
    if (ab) {
      ab.classList.toggle("active", mode === "archive");
      ab.setAttribute("aria-pressed", String(mode === "archive"));
    }
  }
  toast(mode === "archive" ? "Archive mode · full IPL dataset through May 2026" : "Replay mode · strictly before this match date");
}
function show(response,label) {
  const r = current.replay;
  answer = response;
  const scopeTag = response.details?.scope === "archive" ? "Archive" : r.overs_notation;
  text("query-label", (label || prompts[response.intent] || "Third Mic")+"  /  "+scopeTag);
  const understood = response.details?.understood || "";
  text("understood", understood ? "Understood: "+understood : "");
  $("understood").hidden = !understood;
  text("answer", answer.line);
  const n = answer.sourceMatchIds?.length || 0;
  $("proof").hidden = !n;
  html("proof", svg("layers")+n+(n===1?" source match":" source matches")+" ↗");
  $("copy").disabled = $("pin").disabled = answer.status !== "ok";
  $("pin").setAttribute("aria-pressed", saved.some(item => item.key === pinKey()));
  const canFollow = (answer.intent === "chase_history" && answer.wins > 0) ||
    (answer.intent === "chase_winners" && answer.wins === 1);
  $("follow").hidden = !canFollow;
  text("follow", (answer.wins === 1 ? prompts.prior_finish : prompts.chase_winners)+" ↗");
  $("result").classList.remove("fresh");
  requestAnimationFrame(() => $("result").classList.add("fresh"));
  document.querySelectorAll(".chips button").forEach(button => button.classList.toggle("active", button.dataset.intent === answer.intent));
}
async function query(payload,auto=false,label="") {
  voice.cancel();
  text("heard","");
  if(!current || (busy && !auto)) return;
  if(!auto) stop();
  cancel();
  const r = current.replay;
  const turnId = auto ? "__auto_"+serial : String(serial);
  const body = {turnId, snapshotId:r.snapshot_id, mode};
  if(typeof payload === "string"){
    body.query = payload;
  } else {
    Object.assign(body, payload);
    if(body.intent === "head_to_head" && !body.batter && !body.bowler && !body.query){
      body.batter = r.striker;
      body.bowler = r.bowler;
      if(!body.batter || !body.bowler) return show({line:"Enter both names, for example Kohli vs Bumrah."}, label || prompts.head_to_head);
    }
  }
  const title = auto ? "Suggested line" : label || prompts[body.intent] || "Third Mic";
  request = new AbortController();
  $("ask").setAttribute("aria-busy","true");
  try {
    const data = await api("/stats/query", body, request.signal);
    if(turnId !== (auto ? "__auto_"+serial : String(serial)) || data.turnId !== turnId) return;
    if(data.details?.loadedReplay){
      await applyLoadedReplay(data.details.loadedReplay);
    } else if(data.snapshotId !== current.replay.snapshot_id){
      return;
    }
    if(data.status === "stale") return move("state");
    if(!auto && data.status === "ok" && !["prior_finish","chase_winners","navigate","replay_control","set_scope","set_voice","save_line","read_saved","sleep_voice","repeat_last","read_evidence"].includes(data.intent)) lastAsk = {intent:data.intent, ...(data.details?.query || {})};
    const visible = data.details?.loadedReplay ? {...data, details:{...data.details}} : data;
    if(visible.details?.loadedReplay) delete visible.details.loadedReplay;
    show(visible, auto ? "Suggested line" : label || prompts[data.intent] || "Third Mic");
    if(data.details?.action) await handleVoiceAction(data.details.action, visible);
  } catch(e) {
    if(e.name !== "AbortError" && turnId === (auto ? "__auto_"+serial : String(serial))) showError(e.message);
  } finally {
    if(turnId === (auto ? "__auto_"+serial : String(serial))) $("ask").removeAttribute("aria-busy");
  }
}

function startTurn() {
  if((currentPage!=="desk" && currentPage!=="voice")||!current||busy) return;
  if(currentPage==="desk" && $("desk-content").hidden) return;
  stop();
  if($("ask").hasAttribute("aria-busy")) interrupt();
  const r=current.replay;
  return {id:r.snapshot_id,turnId:String(++serial),at:current.match.bat+" · "+r.overs_notation};
}
async function applyLoadedReplay(data) {
  const prevId = current?.replay?.match_id;
  current = data;
  selectedMatchId = data.replay.match_id;
  updateStageMeta();
  if(data.replay.match_id !== prevId || !teamHistory){
    teamHistory = await api("/matches/"+data.replay.match_id+"/team-history").catch(()=>null);
  }
  if(!$("desk-content").hidden || currentPage === "desk"){
    $("loader").hidden = true;
    $("desk-content").hidden = false;
    render();
    renderTeamHistory();
  }
}
async function showDeskCurrent(pushHash=true) {
  if(!current) await ensureActiveState();
  if(!current) return openDeskForMatch(1359487, pushHash);
  const id = current.replay.match_id;
  setPage("desk", pushHash, id);
  const ok = await ensureCatalog();
  if(!ok) return;
  if(!teamHistory || teamHistory.matchId !== id){
    teamHistory = await api("/matches/"+id+"/team-history").catch(()=>null);
  }
  $("loader").hidden = true;
  $("desk-content").hidden = false;
  const savedAnswer = answer;
  render();
  renderTeamHistory();
  if(savedAnswer) show(savedAnswer, prompts[savedAnswer.intent] || "Third Mic");
  else query({intent:current.replay.is_innings_complete ? "closing_line" : "chase_history"}, true);
}
async function handleVoiceAction(action, result) {
  if(!action) return;
  if(action.type === "navigate"){
    if(action.view === "voice") setPage("voice");
    else if(action.view === "search"){ setPage("search"); await ensureCatalog(); $("match-search-input").focus(); }
    else {
      await showDeskCurrent(true);
      if(action.view === "scorecard") scorecard();
      else if(action.view === "evidence" && answer?.sourceMatchIds?.length) evidence(answer);
    }
  } else if(action.type === "play"){
    if(currentPage === "desk") autoplay();
  } else if(action.type === "pause"){
    stop();
  } else if(action.type === "set_scope"){
    setMode(action.scope);
  } else if(action.type === "save_line"){
    if(answer?.status === "ok" && current) pin();
  } else if(action.type === "read_saved"){
    const summary = saved.length ? saved.slice(0,3).map(item=>item.answer.line).join(" ") : "No saved lines yet.";
    if($("stage-caption")) text("stage-caption", summary);
    if(currentPage === "desk") $("saved").click();
  }
}
async function voiceLookup(tool,snapshot,signal,transcript) {
  const r=current.replay;
  if(snapshot.id!==r.snapshot_id) return;
  // Pass tool arguments AND raw transcript to the exact same server engine used for text.
  const body = {turnId:snapshot.turnId, snapshotId:snapshot.id, mode};
  for(const [k,v] of Object.entries(tool || {})){
    if(v !== undefined) body[k] = v;
  }
  if(transcript) body.transcript = transcript;
  const data=await api("/speech/lookup",body,signal);
  if(signal.aborted||data.turnId!==snapshot.turnId||String(serial)!==snapshot.turnId) return;
  if(data.details?.loadedReplay){
    await applyLoadedReplay(data.details.loadedReplay);
  } else if(snapshot.id!==current.replay.snapshot_id||data.snapshotId!==snapshot.id){
    return;
  }
  if(data.status==="stale"){move("state");return}
  if(data.status==="ok"&&!["prior_finish","chase_winners","navigate","replay_control","set_scope","set_voice","save_line","read_saved","sleep_voice","repeat_last","read_evidence"].includes(data.intent)) lastAsk={intent:data.intent, ...(data.details?.query || {})};
  const {ticket,...visible}=data;
  if(visible.details?.loadedReplay) delete visible.details.loadedReplay;
  if(currentPage==="desk") show(visible,"Voice · "+(prompts[data.intent]||"Replay"));
  else answer = visible;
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
const voice=bindVoice({
  begin:startTurn,
  lookup:voiceLookup,
  isWinnerQuestion,
  showTrials:trialHistory,
  icon:svg,
  onAction:handleVoiceAction,
  onStep:delta=>move("step",{delta}),
});
function modal(title,content) {
  voice.cancel();
  stop();
  text("modal-title", title);
  html("content", content);
  $("content").scrollTop = 0;
  $("modal").showModal();
}
function evidence(a) {
  let note = a.details?.note || "From the supplied IPL archive.";
  if(a.intent === "head_to_head") note = "Earlier IPL meetings only · batter runs exclude extras.";
  if(a.intent === "prior_finish") note = "Closing deliveries in the referenced chase.";
  const rows = a.evidence || a.details?.rows || a.sourceMatchIds.map(id => {
    const m = matches.find(x => x.matchId === id);
    return {match_id:id, date:m?.date, batting_team:m?.bat, bowling_team:m?.bowl, summary:m?.venue};
  });
  const proof = rows.map(row => {
    let detail = row.summary || row.venue || "";
    if(row.details?.balls !== undefined) detail = row.details.runs+" runs off "+row.details.balls+" · dismissals "+row.details.dismissals;
    else if(row.details?.sequence) detail = row.details.sequence.join(" · ");
    else if(a.intent === "chase_winners") detail = row.batting_team+" won"+(row.primary_batter?" · Faced the finish — "+row.primary_batter:"");
    else if(row.result) detail = (row.is_tie ? "Tied" : (row.chase_won ? row.batting_team : row.bowling_team)+" "+row.result);
    return '<div class="row"><span><strong>'+esc(row.batting_team)+' v '+esc(row.bowling_team)+'</strong><small>'
      +(row.date ? dateFmt(row.date)+" · " : "")+esc(detail)+'</small></span><b>#'+esc(row.match_id)+'</b></div>';
  }).join("");
  modal("Match evidence",'<h3>'+esc(a.line)+'</h3><p>'+esc(note)+'</p>'+proof);
}
function scorecard() {
  const {card:c, match:m} = current;
  const table = (head,rows) => '<table><thead><tr>'+head.map(t=>'<th>'+t+'</th>').join("")+'</tr></thead><tbody>'
    + rows.map(row => '<tr>'+row.map(t=>'<td>'+esc(t)+'</td>').join("")+'</tr>').join("")+'</tbody></table>';
  const inn1 = c.firstInnings;
  const inn1Html = inn1
    ? '<h3>1st innings · '+esc(inn1.code)+' '+inn1.runs+'/'+inn1.wickets+' ('+esc(inn1.overs)+')</h3>'
      + table(["Batter","R","B","4s","6s","SR"], inn1.batters.map(b => [b.name+(b.dismissal?" · "+b.dismissal:"*"), b.runs, b.balls, b.fours, b.sixes, b.strikeRate ?? "—"]))
      + table(["Bowler","O","R","W","Econ"], inn1.bowlers.map(b => [b.name, b.overs, b.runs, b.wickets, b.economy ?? "—"]))
    : "";
  modal("Replay scorecard",
    '<p>'+esc(m.bowl)+' '+m.firstInningsTotal+' · '+esc(m.bat)+' '+current.replay.runs+'/'+current.replay.wickets+' at '+current.replay.overs_notation+'</p>'
    +(c.play.length
      ? '<h3>Chase · '+esc(m.bat)+'</h3>'+table(["Batter","R","B","4s","6s","SR"], c.batters.map(b => [b.name+(b.dismissal?" · "+b.dismissal:"*"), b.runs, b.balls, b.fours, b.sixes, b.strikeRate ?? "—"]))
        +table(["Bowler","O","R","W","Econ"], c.bowlers.map(b => [b.name, b.overs, b.runs, b.wickets, b.economy ?? "—"]))
      : "<p>No chase deliveries yet.</p>")
    +inn1Html
  );
}
function pinKey(){return current.replay.match_id+"/"+current.replay.cursor+"/"+answer.line}
function pin() {
  const key = pinKey(), existing = saved.some(item => item.key === key);
  if(existing) saved = saved.filter(item => item.key !== key);
  else saved.unshift({key, answer, tag:current.match.bowl+" v "+current.match.bat+" · "+current.replay.overs_notation+" ov"});
  try {sessionStorage.setItem("savedLines", JSON.stringify(saved))} catch {}
  text("pin-count", saved.length);
  $("pin").setAttribute("aria-pressed", !existing);
  toast(existing ? "Line removed" : "Saved in this tab");
}
function examples() {
  modal("Supported questions",'<p>Ask naturally by voice or text · choose one to run it now.</p>'
    + [
      "Has anyone won from here?",
      "Shubman Gill's score?",
      "Jagadeesan's score?",
      "Rana vs Shami",
      "Rinku Singh's total IPL runs at Eden Gardens?",
      "How many times has Bumrah dismissed Virat Kohli?",
      "Rashid Khan's bowling figures?",
      "Last 6 balls",
      "Balls left",
      "And now?"
    ].map(x => '<button type="button" class="row">'+esc(x)+'</button>').join(""));
  $("content").querySelectorAll("button").forEach(b => b.onclick = () => {$("modal").close(); query(b.textContent, false, b.textContent)});
}

// ── WIRE EVENTS ──────────────────────────────────────────────────────────────
$("brand-home").onclick = () => setPage("voice");
if($("nav-voice")) $("nav-voice").onclick = () => setPage("voice");
if($("btn-open-desk")) $("btn-open-desk").onclick = () => showDeskCurrent(true);
$("nav-back").onclick = async () => {
  if(currentPage === "desk"){
    setPage("search");
    await ensureCatalog();
    $("match-search-input").focus();
  } else {
    setPage("voice");
  }
};
$("btn-proceed").onclick = async () => {
  setPage("search");
  const ok = await ensureCatalog();
  if(ok) $("match-search-input").focus();
};
$("btn-search-toggle").onclick = async () => {
  await ensureCatalog();
  $("search-panel").hidden = false;
  $("match-search-input").focus();
  $("match-search-input").select();
  renderSearchResults($("match-search-input").value);
};
$("match-search-input").oninput = e => {
  selectedMatchId = null;
  updateSelectedUI();
  renderSearchResults(e.target.value);
};
$("btn-search-clear").onclick = () => {
  $("match-search-input").value = "";
  selectedMatchId = null;
  updateSelectedUI();
  renderSearchResults("");
  $("match-search-input").focus();
};
$("search-form").onsubmit = e => {
  e.preventDefault();
  renderSearchResults($("match-search-input").value);
  if(activeResultIdx >= 0 && filteredMatches[activeResultIdx]){
    pickMatch(filteredMatches[activeResultIdx].matchId);
  } else if(filteredMatches.length === 1){
    pickMatch(filteredMatches[0].matchId);
  } else if(filteredMatches.length > 0){
    highlightOption(0);
  }
};
$("match-search-input").onkeydown = e => {
  if(e.key === "ArrowDown"){e.preventDefault(); highlightOption(activeResultIdx + 1)}
  else if(e.key === "ArrowUp"){e.preventDefault(); highlightOption(activeResultIdx - 1)}
};
$("search-results").onclick = e => {
  const btn = e.target.closest("[data-match]");
  if(btn) pickMatch(btn.dataset.match);
};
$("btn-enter-match").onclick = () => {
  if(selectedMatchId) openDeskForMatch(selectedMatchId);
};

$("retry").onclick = () => {
  if(currentPage === "desk" && (selectedMatchId || current?.replay?.match_id)){
    openDeskForMatch(selectedMatchId || current.replay.match_id, false);
  } else {
    ensureCatalog();
  }
};
$("ask").onsubmit = e => {
  e.preventDefault();
  const q = $("question").value.trim();
  if(!q) return examples();
  query(q, false, q);
  $("question").value = "";
  $("question").blur();
};
$("mode-replay").onclick = () => setMode("replay");
$("mode-archive").onclick = () => setMode("archive");
$("chips").onclick = e => {
  const item = e.target.closest("[data-intent]");
  if(item) query({intent:item.dataset.intent});
};
$("scorecard").onclick = scorecard;
$("examples").onclick = examples;
$("cancel").onclick = interrupt;
$("log").onclick = () => modal("Played deliveries", deliveryList(current.card.play));
$("reset").onclick = () => move("load",{matchId:current.replay.match_id, openLastTwoOvers:true});
$("next").onclick = () => move("step",{delta:1});
$("prev").onclick = () => move("step",{delta:-1});
$("play").onclick = autoplay;
$("speed").onclick = () => {
  speed = speed === 1 ? 2 : speed === 2 ? 4 : 1;
  text("speed", speed+"×");
  $("speed").setAttribute("aria-label","Playback speed, "+speed+" times");
};
$("timeline").oninput = e => {stop(); text("position", notation(Number(e.target.value)))};
$("timeline").onchange = e => move("seek",{notation:notation(Number(e.target.value))});
$("proof").onclick = () => evidence(answer);
$("follow").onclick = () => query({intent:answer.wins===1?"prior_finish":"chase_winners"});
$("copy").onclick = async () => {
  try {await navigator.clipboard.writeText(answer.line); toast("Line copied")} catch {toast("Select the line and copy it manually")}
};
$("pin").onclick = pin;
$("saved").onclick = () => {
  modal("Saved lines", saved.map(item => '<button type="button" class="row"><span>'+esc(item.answer.line)+'<small>Replay · '+esc(item.tag)+' · View sources ↗</small></span></button>').join("") || "<p>Bookmark a line to keep it here for this tab.</p>");
  $("content").querySelectorAll("button").forEach((button,i) => button.onclick = () => evidence(saved[i].answer));
};
$("keys").onclick = () => modal("Keyboard shortcuts", Object.entries({"← / →":"Previous / next ball","Hold V or Space":"Talk","F":"Mark fact heard","P":"Play / pause","R":"Reset replay","/":"Ask a question","Esc":"Close or cancel"}).map(([key,title]) => '<div class="row"><span>'+title+'</span><b>'+key+'</b></div>').join(""));
$("close").onclick = () => $("modal").close();
$("modal").onclick = e => {if(e.target === $("modal")) $("modal").close()};

document.addEventListener("keydown", e => {
  if($("modal").open || e.ctrlKey || e.altKey || e.metaKey) return;
  if(e.key === "Escape" && (currentPage === "desk" || currentPage === "voice")){interrupt(); return}
  if(currentPage !== "desk" || $("desk-content").hidden || !current) return;
  if(e.target.matches("input,select,textarea")) return;
  if(e.key === " " && e.target.tagName === "BUTTON") return;
  const action = {ArrowRight:"next", ArrowLeft:"prev", p:"play", r:"reset"}[e.key];
  if(action){e.preventDefault(); $(action).click()}
  if(e.key === "/"){e.preventDefault(); $("question").focus()}
});

window.addEventListener("popstate", () => {
  routeFromHash(false);
});

const vikram = bindVikram({
  deskFetch,
  getMode: () => mode,
  setMode,
  onDeskSync: data => {
    current = data.desk;
    if(data.matchChanged || data.activeMatchId !== teamHistory?.matchId){
      teamHistory = null;
      api("/matches/"+data.activeMatchId+"/team-history").then(h => {
        teamHistory = h;
        if(currentPage === "desk") renderTeamHistory();
      }).catch(() => {});
    }
    if(currentPage === "desk"){
      render();
      renderTeamHistory();
    }
  },
});

$("vikram-mode-replay").onclick = () => setMode("replay");
$("vikram-mode-archive").onclick = () => setMode("archive");
$("nav-voice").onclick = () => setPage("vikram");
$("btn-open-desk").onclick = async () => {
  vikram.pauseForVisualDesk();
  if(current?.replay?.match_id){
    setPage("desk", true, current.replay.match_id);
    await ensureCatalog();
    $("loader").hidden = true;
    $("desk-content").hidden = false;
    render();
    if(!teamHistory || teamHistory.matchId !== current.replay.match_id){
      teamHistory = await api("/matches/"+current.replay.match_id+"/team-history").catch(() => null);
    }
    renderTeamHistory();
    query({intent:current.replay.is_innings_complete ? "closing_line" : "chase_history"}, true);
  } else {
    setPage("welcome");
    ensureCatalog();
  }
};

async function routeFromHash(push=false) {
  const hash = location.hash || "#vikram";
  if(hash === "#welcome"){
    vikram.pauseForVisualDesk();
    setPage("welcome", push);
    ensureCatalog();
    return;
  }
  if(hash.startsWith("#desk/")){
    vikram.pauseForVisualDesk();
    const id = Number(hash.slice(6));
    if(id){
      selectedMatchId = id;
      await openDeskForMatch(id, push);
      return;
    }
  }
  if(hash === "#search"){
    vikram.pauseForVisualDesk();
    setPage("search", push);
    await ensureCatalog();
    $("match-search-input").focus();
    return;
  }
  setPage("vikram", push);
  ensureCatalog();
}

routeFromHash(false);
