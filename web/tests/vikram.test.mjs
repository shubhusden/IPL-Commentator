import test from "node:test";
import assert from "node:assert/strict";
import {setImmediate as tick} from "node:timers/promises";
import {bindVikram} from "../vikram.js";

function session({denied=false}={}) {
  const nodes = {}, events = {}, spoken = [], calls = [];
  const get = id => nodes[id] ??= {dataset:{}, style:{}, setAttribute(){}};
  let rec, stopped = false, cancelled = 0;
  globalThis.document = {getElementById:get, addEventListener:(name, fn)=>events[name]=fn};
  globalThis.window = {
    addEventListener:(name, fn)=>events[name]=fn,
    SpeechRecognition: class {
      start(){ rec=this; this.onstart(); }
      abort(){ rec=null; }
    },
    speechSynthesis:{speak(u){ spoken.push(u); }, cancel(){ cancelled++; }},
  };
  globalThis.SpeechSynthesisUtterance = class { constructor(text){ this.text=text; } };
  Object.defineProperty(globalThis, "navigator", {configurable:true, value:{mediaDevices:{
    async getUserMedia(){
      if(denied) throw Object.assign(new Error(), {name:"NotAllowedError"});
      return {getTracks:()=>[{stop(){stopped=true;}}]};
    }
  }}});
  globalThis.fetch = async ()=>({ok:true, json:async()=>({})});
  const controller = bindVikram({deskFetch:async (url, options)=>{
    const {text}=JSON.parse(options.body);
    calls.push(text);
    if(text==="offline") throw new Error("offline");
    return {ok:true,json:async()=>({awake:true,spoken:"Reply for "+text,action:"query"})};
  }});
  return {controller, calls, spoken, events, get, stopped:()=>stopped, cancelled:()=>cancelled,
    async say(text){
      assert.ok(rec?.onresult,"recognition must remain armed");
      rec.onresult({resultIndex:0,results:[Object.assign([{transcript:text}],{isFinal:true})]});
      await tick();
    }};
}

test("eyes-free startup, stop during speech, recovery and exit",async ()=>{
  const s=session();
  const key=code=>s.events.keydown({code,key:code,preventDefault(){},target:{matches:()=>false,closest:()=>null}});
  key("Space");
  await tick();
  assert.match(s.spoken.at(-1).text,/replay/i);
  s.spoken.at(-1).onend();
  await tick();
  await s.say("Hello Vikram");
  await s.say("Reply for Hello Vikram");
  assert.deepEqual(s.calls,["Hello Vikram"]);
  const before=s.cancelled();
  await s.say("stop");
  assert.ok(s.cancelled()>before);
  for (let i=0; i<2; i++) {
    await s.say("next ball");
    s.spoken.at(-1).onend();
    await tick();
  }
  assert.deepEqual(s.calls.slice(-2), ["next ball","next ball"]);
  await s.say("offline");
  assert.match(s.spoken.at(-1).text,/again/i);
  key("Escape");
  await s.say("microphone off");
  assert.ok(s.stopped());
  s.events.pagehide();
});

test("permission failure is audible",async ()=>{
  const s=session({denied:true});
  await s.get("vikram-mic-btn").onclick();
  assert.match(s.spoken.at(-1).text,/permission/i);
});
