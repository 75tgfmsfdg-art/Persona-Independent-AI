"use strict";
// Local-only R5 review client. Authentication and policy MUST be enforced server-side.
const REQUEST_ID = /^[A-Za-z0-9_-]{43}$/;
const PAIR_CODE = /^[A-Za-z0-9_-]{8,64}$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const MAX_RESPONSE = 4 * 1024 * 1024;
function requireValue(ok) { if (!ok) throw new Error("Invalid mobile request or response"); }
function stringOk(s, min, max) { return typeof s === "string" && s.length >= min && s.length <= max && s.trim().length > 0; }
function createMobileApi(fetcher, timeoutMs = 15000) {
  let token = null, pending = null, generation = 0, controller = null, busy = false;
  function disconnect() {
    generation++; if (controller) controller.abort();
    token = null; pending = null;
  }
  async function request(path, method, body, auth) {
    requireValue(typeof path === "string" && path.startsWith("/api/") && !/[?#%\\]/.test(path));
    if (busy) throw new Error("Another mobile request is running");
    const started = generation;
    controller = new AbortController(); const local = controller;
    const timer = setTimeout(() => local.abort(), timeoutMs);
    const headers = {"Accept":"application/json"};
    if (auth) headers.Authorization = "Bearer " + auth;
    if (body !== undefined) headers["Content-Type"] = "application/json";
    busy = true;
    try {
      const response = await fetcher(path, {method,headers,cache:"no-store",credentials:"omit",
        redirect:"error",signal:local.signal, ...(body === undefined ? {} : {body:JSON.stringify(body)})});
      requireValue(started === generation);
      if (!response.ok) {
        if (auth && (response.status === 401 || response.status === 403)) disconnect();
        throw new Error("Mobile request could not be completed");
      }
      requireValue(!response.redirected && /^application\/json(?:\s*;|$)/i.test(response.headers.get("Content-Type") || ""));
      const declared = response.headers.get("Content-Length");
      if (declared !== null) requireValue(/^\d+$/.test(declared) && Number(declared) <= MAX_RESPONSE);
      // The reviewed server adapter independently bounds the streamed response.
      const text = await response.text();
      requireValue(text.length <= MAX_RESPONSE && new TextEncoder().encode(text).length <= MAX_RESPONSE && started === generation);
      return JSON.parse(text);
    } catch (_) { throw new Error("Mobile request could not be completed"); }
    finally {clearTimeout(timer); if (controller === local) controller = null; busy = false;}
  }
  function authenticated() { if (!token) throw new Error("Pair this phone first"); return token; }
  async function pair(code, name) {
    requireValue(PAIR_CODE.test(code) && stringOk(name, 1, 80));
    requireValue(!busy);
    disconnect();
    const r = await request("/api/devices/pair","POST",{code,device_name:name.trim()});
    requireValue(r && r.status === "pending" && REQUEST_ID.test(r.request_id));
    pending = r.request_id;
    return {status:"pending"};
  }
  async function pollPair() {
    requireValue(pending && REQUEST_ID.test(pending));
    const id = pending; const started = generation;
    const r = await request("/api/devices/pair-status/"+id, "GET");
    requireValue(r && typeof r.status === "string" && started === generation);
    if (r.status === "approved") {
      requireValue(typeof r.device_token === "string" && REQUEST_ID.test(r.device_token));
      const ack = await request("/api/devices/pair-status/"+id+"/received","POST",undefined,r.device_token);
      requireValue(ack && ack.received === true && started === generation);
      token = r.device_token; pending = null;
      return {status:"paired"};
    }
    if (r.status === "pending") return {status:"pending"};
    requireValue(["expired","rejected","unavailable","delivered"].includes(r.status));
    pending = null; return {status:r.status};
  }
  async function health() { return request("/api/health","GET",undefined,authenticated()); }
  async function sessions() { const r=await request("/api/sessions","GET",undefined,authenticated()); requireValue(Array.isArray(r)); return r.filter(x=>x&&UUID.test(x.id)&&stringOk(x.title,1,120)).slice(0,100); }
  async function createSession(title) {requireValue(stringOk(title,1,120)); const r=await request("/api/sessions","POST",{title},authenticated()); requireValue(r&&UUID.test(r.id)); return {id:r.id};}
  async function readSession(id) {requireValue(UUID.test(id)); const r=await request("/api/sessions/"+id,"GET",undefined,authenticated());requireValue(r&&r.id===id&&Array.isArray(r.messages));return {id:r.id,messages:r.messages.filter(x=>x&&["user","assistant"].includes(x.role)&&typeof x.content==="string").slice(-100)};}
  async function send(id,message) {requireValue(UUID.test(id)&&stringOk(message,1,12000));const r=await request("/api/chat","POST",{session_id:id,message,allow_cloud:false,allow_sensitive_cloud:false},authenticated());requireValue(r&&r.session_id===id&&typeof r.answer==="string");return {session_id:id,answer:r.answer};}
  async function projects() {return request("/api/projects","GET",undefined,authenticated());}
  async function profile() {return request("/api/profile","GET",undefined,authenticated());}
  return Object.freeze({pair,pollPair,health,sessions,createSession,readSession,send,projects,profile,disconnect,isPaired:()=>token!==null});
}
if (typeof module !== "undefined" && module.exports) module.exports={createMobileApi};
else {
  const api=createMobileApi(window.fetch.bind(window)); let active=null, pairGeneration=0;
  const el=id=>document.getElementById(id);
  function say(message){el("status").textContent=message;}
  function showPaired(on){el("paired").hidden=!on;el("pairBox").hidden=on;}
  function emptyChat(){active=null;el("messages").replaceChildren();el("sessionSelect").replaceChildren();el("message").value="";}
  function disconnect(){pairGeneration++; api.disconnect(); emptyChat(); showPaired(false);say("Disconnected here. The owner can revoke the device on NUC.");}
  function textBlock(role,content){const article=document.createElement("article");const label=document.createElement("strong");label.textContent=role==="user"?"You":"Persona";const p=document.createElement("p");p.textContent=content;article.append(label,p);el("messages").append(article);}
  async function refresh(){const sessions=await api.sessions(); const picker=el("sessionSelect");picker.replaceChildren();for(const s of sessions){const o=document.createElement("option");o.value=s.id;o.textContent=s.title;picker.append(o);}if(!sessions.length){const r=await api.createSession("Local conversation");active=r.id;return refresh();}active=sessions.some(s=>s.id===active)?active:sessions[0].id;picker.value=active;await open();}
  async function open(){active=el("sessionSelect").value;const r=await api.readSession(active);el("messages").replaceChildren();for(const m of r.messages)textBlock(m.role,m.content);}
  function failed(){if(!api.isPaired()){emptyChat();showPaired(false);}say("Request failed. Reconnect or try again; no automatic retry.");}
  el("pair").addEventListener("click",async()=>{const button=el("pair");if(button.disabled)return;button.disabled=true;const code=el("code").value.trim();el("code").value="";const g=++pairGeneration;try{await api.pair(code,el("name").value.trim()||"Phone");say("Approve the request on your NUC desktop.");const end=Date.now()+180000;while(g===pairGeneration&&Date.now()<end){await new Promise(resolve=>setTimeout(resolve,1500));if(g!==pairGeneration)return;const q=await api.pollPair();if(q.status==="paired"){showPaired(true);const health=await api.health();requireValue(health&&health.status==="ok"&&health.mode==="local");say("Paired to local Persona.");await refresh();return;}if(q.status!=="pending"){say("Pairing ended. Generate a new code.");return;}}if(g===pairGeneration){api.disconnect();say("Pairing timed out. Generate a new code.");}}catch(_){if(g===pairGeneration)failed();}finally{button.disabled=false;}});
  el("cancel").addEventListener("click",disconnect);
  el("disconnect").addEventListener("click",disconnect);
  el("sessionSelect").addEventListener("change",()=>open().catch(failed));
  el("new").addEventListener("click",async()=>{try{const r=await api.createSession("Local conversation");active=r.id;await refresh();}catch(_){failed();}});
  el("send").addEventListener("click",async()=>{const btn=el("send");if(btn.disabled||!active)return;const m=el("message").value.trim();if(!m)return;btn.disabled=true;try{await api.send(active,m);el("message").value="";await open();say("Saved locally.");}catch(_){failed();}finally{btn.disabled=false;}});
  window.addEventListener("pagehide",()=>api.disconnect());
}
