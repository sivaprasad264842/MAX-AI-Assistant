import { renderMarkdown } from "./md.js";
import { Player, Mic, audioCtx, setTorch } from "./audio.js";

const $ = (s) => document.querySelector(s);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const store = {
  get: (k, d = null) => { try { const v = localStorage.getItem("max." + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set: (k, v) => { try { localStorage.setItem("max." + k, JSON.stringify(v)); } catch { /* private mode */ } },
  del: (k) => { try { localStorage.removeItem("max." + k); } catch { /* ignore */ } },
};

function detectPlatform() {
  const ua = navigator.userAgent;
  if (/android/i.test(ua)) return "android";
  if (/iPad|iPhone|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)) return "ios";
  if (/Windows/.test(ua)) return "windows";
  if (/Macintosh/.test(ua)) return "mac";
  if (/Linux/.test(ua)) return "linux";
  return "other";
}

const S = {
  token: null, ws: null, connected: false, retry: 0, mode: "offline", device: "",
  convId: store.get("conv"), convs: [], view: "chat",
  live: null,             // streaming assistant message {root, body, tools, text, convId}
  voiceMode: "off", voiceState: "idle",
  speakReplies: store.get("speak", false), handsfree: store.get("handsfree", false),
  platform: detectPlatform(), confirmId: null, lightbox: null, renderQueued: false,
};
const player = new Player(24000);
const mic = new Mic();

// ---------- auth ----------
function readToken() {
  const m = location.hash.match(/token=([\w-]+)/);
  const c = location.hash.match(/conv=([\w-]+)/);
  if (m) store.set("token", m[1]);
  if (c) { store.set("conv", c[1]); S.convId = c[1]; }
  if (m || c) history.replaceState(null, "", location.pathname);
  return store.get("token");
}
function setCookie(tok) {
  const secure = location.protocol === "https:" ? "; Secure" : "";
  document.cookie = `max_token=${tok}; path=/; max-age=31536000; SameSite=Strict${secure}`;
}
async function api(path, opts = {}) {
  const headers = { Authorization: `Bearer ${S.token}`, ...(opts.headers || {}) };
  if (opts.json !== undefined) { headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(opts.json); }
  const r = await fetch(path, { ...opts, headers });
  if (r.status === 401) { unpair("This device's token was revoked."); throw new Error("unauthorized"); }
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.headers.get("content-type")?.includes("json") ? r.json() : r.text();
}
function showPair(err) {
  $("#app").hidden = true; $("#pair").hidden = false;
  $("#pair-error").hidden = !err; $("#pair-error").textContent = err || "";
}
async function tryPair(tok) {
  S.token = tok;
  try {
    const r = await fetch("/api/me", { headers: { Authorization: `Bearer ${tok}` } });
    if (!r.ok) throw new Error();
    store.set("token", tok); setCookie(tok);
    $("#pair").hidden = true; $("#app").hidden = false;
    start();
  } catch { store.del("token"); showPair("That token didn't work."); }
}
function unpair(msg) {
  store.del("token"); store.del("conv"); document.cookie = "max_token=; path=/; max-age=0";
  try { S.ws && S.ws.close(); } catch { /* ignore */ }
  S.token = null; showPair(msg);
}

// ---------- websocket ----------
function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws?token=${encodeURIComponent(S.token)}`);
  ws.binaryType = "arraybuffer";
  S.ws = ws;
  setConn("connecting");
  ws.onopen = () => {
    S.connected = true; S.retry = 0; setConn("on");
    send({ type: "hello", platform: S.platform, speak_replies: S.speakReplies, conversation_id: S.convId });
    if (S.handsfree) startVoice("handsfree");
  };
  ws.onmessage = (e) => {
    if (typeof e.data !== "string") { player.play(e.data); return; }
    let ev; try { ev = JSON.parse(e.data); } catch { return; }
    handle(ev);
  };
  ws.onclose = (e) => {
    S.connected = false; setConn("off");
    if (S.live) finishLive();
    mic.stop(); setVoiceUI("off");
    if (e.code === 4401) { unpair("This device's token was revoked."); return; }
    const delay = Math.min(15000, 800 * 2 ** S.retry++);
    setTimeout(() => { if (S.token) connect(); }, delay);
  };
}
function send(obj) { if (S.ws && S.ws.readyState === 1) { S.ws.send(JSON.stringify(obj)); return true; } return false; }
function setConn(state) {
  const c = $("#conn");
  c.className = "conn " + (state === "on" ? "on" : state === "off" ? "off" : "");
  c.querySelector("span").textContent = state === "on" ? "Connected" : state === "off" ? "Offline" : "Connecting";
}

// ---------- events ----------
function handle(ev) {
  // "own" events come from this device's session; others (e.g. the laptop mic) are shown
  // only when they belong to the conversation that is open here.
  const own = ev.source === S.device;
  if (own && ev.conversation_id && !S.convId && ev.type !== "conversation") setConv(ev.conversation_id, false);
  const here = own || (ev.conversation_id && ev.conversation_id === S.convId);
  const live = S.live && (own || S.live.convId === ev.conversation_id);
  switch (ev.type) {
    case "ready": S.device = ev.device; setMode(ev.mode); break;
    case "conversation": if (own) setConv(ev.id, false); refreshConvsSoon(); break;
    case "conversation_title": refreshConvsSoon(); if (ev.id === S.convId) $("#title").textContent = ev.title; break;
    case "user_text": if (here) addUser(ev.text, "voice"); break;
    case "assistant_start": if (here) startLive(ev.conversation_id); break;
    case "delta": if (live) { S.live.text += ev.text; queueRender(); } break;
    case "tool": if (live) toolChip(ev); break;
    case "assistant_end": if (live) { S.live.text = ev.text || S.live.text; finishLive(); } refreshConvsSoon(); break;
    case "notice":
      if (live && ev.level) addNote(ev.text, ev.level);
      else if (own || !ev.source || here) toast(ev.text);
      break;
    case "error": if (own) { toast(ev.text, true); if (S.live) finishLive(); } break;
    case "confirm_request": openConfirm(ev); break;
    case "confirm_resolved": if (S.confirmId === ev.id) closeConfirm(); break;
    case "voice_state": if (own) setVoiceState(ev.state); break;
    case "mic": if (own && !ev.open) { if (S.handsfree) send({ type: "voice", mode: "handsfree" }); else stopVoice(false); } break;
    case "stop_audio": player.stop(); break;
    case "client_action": clientAction(ev.action); break;
    case "job": onJob(ev.job); break;
    case "mode": setMode(ev.mode); if (S.view === "gallery") loadImageOptions(); break;
  }
}

// ---------- chat rendering ----------
const msgs = () => $("#messages");
function hideEmpty() { $("#empty").hidden = true; }
function atBottom() { const m = msgs(); return m.scrollHeight - m.scrollTop - m.clientHeight < 80; }
function scrollDown(force) { const m = msgs(); if (force || atBottom()) m.scrollTop = m.scrollHeight; }
function addUser(text, via) {
  hideEmpty();
  const row = el("div", "msg user");
  if (via === "voice") row.append(el("span", "via", "voice"));
  row.append(el("div", "bubble", text));
  msgs().append(row); scrollDown(true);
}
function addAssistant(text) {
  hideEmpty();
  const row = el("div", "msg assistant"); const body = el("div", "body");
  body.innerHTML = renderMarkdown(text); row.append(body); msgs().append(row);
}
function addNote(text, level) { const n = el("div", "note " + (level || ""), text); msgs().append(n); scrollDown(); }
function startLive(convId) {
  if (S.live) finishLive();
  hideEmpty();
  const root = el("div", "msg assistant"); const tools = el("div", "tools"); tools.hidden = true;
  const body = el("div", "body cursor");
  root.append(tools, body); msgs().append(root);
  S.live = { root, body, tools, text: "", convId }; scrollDown(true);
}
function queueRender() {
  if (S.renderQueued) return;
  S.renderQueued = true;
  requestAnimationFrame(() => {
    S.renderQueued = false;
    if (!S.live) return;
    const stick = atBottom();
    S.live.body.innerHTML = renderMarkdown(S.live.text);
    if (stick) scrollDown(true);
  });
}
function finishLive() {
  const l = S.live; if (!l) return;
  l.body.classList.remove("cursor");
  l.body.innerHTML = renderMarkdown(l.text);
  S.live = null; scrollDown();
}
const TOOL_LABEL = { open_app: "Opening app", close_app: "Closing app", set_volume: "Volume", power: "Power", device_action: "Device", set_brightness: "Brightness",
  media_control: "Media", system_stats: "System stats", take_screenshot: "Screenshot", read_screen: "Reading screen",
  generate_image: "Image job", edit_image: "Edit job", remember: "Remembering", forget: "Forgetting", list_memories: "Memory",
  find_file: "Searching files", open_file: "Opening file", web_search: "Web search", open_url: "Opening link", run_script: "Script",
  run_shell: "Shell", type_text: "Typing", hotkey: "Shortcut", switch_window: "Switching window", create_note: "Note" };
function toolChip(ev) {
  const l = S.live; l.tools.hidden = false;
  let chip = [...l.tools.children].find((c) => c.dataset.name === ev.name && c.dataset.status === "running");
  if (!chip) { chip = el("span", "tool-chip"); chip.dataset.name = ev.name; chip.append(el("i"), el("span", null, TOOL_LABEL[ev.name] || ev.name.replace(/_/g, " "))); l.tools.append(chip); }
  chip.dataset.status = ev.status;
  chip.className = "tool-chip " + (ev.status === "running" ? "" : ev.status);
  if (ev.result) chip.title = ev.result;
  if (ev.media) { const c = el("div", "card media"); const img = el("img"); img.src = ev.media; img.alt = "screenshot"; img.loading = "lazy"; c.append(img); l.root.after(c); }
}

// ---------- conversations ----------
async function refreshConvs() {
  try { S.convs = await api("/api/conversations"); } catch { return; }
  const ul = $("#conv-list"); ul.textContent = "";
  for (const c of S.convs) {
    const li = el("li"); li.classList.toggle("active", c.id === S.convId);
    li.append(el("span", null, c.title || "Chat"));
    if (c.channel === "voice") li.append(el("span", "tag", "voice"));
    const del = el("button", "del", "×"); del.title = "Delete"; del.setAttribute("aria-label", "Delete chat");
    del.onclick = async (e) => { e.stopPropagation(); if (!confirm("Delete this chat?")) return; await api(`/api/conversations/${c.id}`, { method: "DELETE" }); if (c.id === S.convId) newChat(); refreshConvs(); };
    li.append(del);
    li.onclick = () => { setConv(c.id, true); closeSidebar(); showView("chat"); };
    ul.append(li);
  }
  const cur = S.convs.find((c) => c.id === S.convId);
  $("#title").textContent = cur ? cur.title : "New chat";
}
let convTimer = null;
function refreshConvsSoon() { clearTimeout(convTimer); convTimer = setTimeout(refreshConvs, 600); }
async function setConv(id, load) {
  S.convId = id; store.set("conv", id);
  send({ type: "select_conversation", id });
  document.querySelectorAll("#conv-list li").forEach((li, i) => li.classList.toggle("active", S.convs[i]?.id === id));
  if (!load) return;
  if (S.live) finishLive();
  msgs().querySelectorAll(".msg,.note,.card").forEach((n) => n.remove());
  $("#empty").hidden = false;
  if (!id) { $("#title").textContent = "New chat"; return; }
  try {
    const list = await api(`/api/conversations/${id}/messages`);
    for (const m of list) { if (m.role === "user") addUser(m.content, m.meta?.channel === "voice" ? "voice" : null); else addAssistant(m.content); }
    scrollDown(true);
  } catch (e) { toast("Couldn't load chat"); }
  const cur = S.convs.find((c) => c.id === id); $("#title").textContent = cur ? cur.title : "Chat";
}
function newChat() { setConv(null, true); $("#input").focus(); }

// ---------- composer ----------
const input = $("#input");
function autosize() { input.style.height = "auto"; input.style.height = Math.min(200, input.scrollHeight) + "px"; $("#send").disabled = !input.value.trim(); }
function submit(text) {
  text = (text ?? input.value).trim();
  if (!text) return;
  audioCtx();
  if (!send({ type: "chat", text, conversation_id: S.convId, speak: S.speakReplies })) { toast("Not connected yet"); return; }
  addUser(text); input.value = ""; autosize();
}

// ---------- voice ----------
async function startVoice(mode) {
  try {
    audioCtx();
    await mic.start((buf) => { if (S.ws && S.ws.readyState === 1) S.ws.send(buf); });
    S.voiceMode = mode;
    send({ type: "voice", mode });
    setVoiceUI(mode);
  } catch (e) {
    toast(e.message || "Microphone unavailable", true);
    S.handsfree = false; store.set("handsfree", false); $("#set-handsfree").checked = false;
    setVoiceUI("off");
  }
}
function stopVoice(tell = true) {
  if (tell) send({ type: "voice", mode: "off" });
  mic.stop(); S.voiceMode = "off"; setVoiceUI("off");
}
function setVoiceUI(mode) {
  S.voiceMode = mode;
  $("#mic").classList.toggle("live", mode !== "off");
  $("#voicebar").hidden = mode === "off" && S.voiceState !== "speaking";
  if (mode === "off" && S.voiceState !== "speaking") S.voiceState = "idle";
}
function setVoiceState(state) {
  S.voiceState = state;
  const bar = $("#voicebar");
  const label = { listening: S.voiceMode === "handsfree" ? "Listening for “Hey Max”" : "Listening", thinking: "Thinking", speaking: "Speaking", idle: S.voiceMode === "handsfree" ? "Listening for “Hey Max”" : "Ready" }[state] || state;
  $("#voice-text").textContent = label;
  bar.className = "voicebar " + state;
  bar.hidden = S.voiceMode === "off" && state !== "speaking" && state !== "thinking";
}
function micTap() {
  audioCtx();
  if (S.voiceState === "speaking" || player.playing) { send({ type: "cancel" }); player.stop(); return; }
  if (S.voiceMode === "off") { startVoice("tap"); return; }
  if (S.voiceMode === "tap") { send({ type: "ptt_end" }); return; }
  if (S.voiceMode === "handsfree") send({ type: "voice", mode: "tap" }); // talk without the wake word
}

// ---------- mode ----------
function setMode(m) {
  S.mode = m;
  const p = $("#mode"); p.classList.toggle("online", m === "online");
  p.querySelector("span").textContent = m === "online" ? "Online" : "Offline";
}

// ---------- confirm ----------
function openConfirm(ev) {
  S.confirmId = ev.id;
  $("#confirm-text").textContent = ev.summary + "?";
  $("#confirm").hidden = false;
  $("#confirm-yes").focus();
}
function closeConfirm() { S.confirmId = null; $("#confirm").hidden = true; }
function answerConfirm(ok) { if (S.confirmId) send({ type: "confirm", id: S.confirmId, approved: ok }); closeConfirm(); }

// ---------- client actions (phone / iPad) ----------
async function clientAction(a) {
  if (!a) return;
  const card = el("div", "card");
  const text = el("div", "grow", a.label || a.kind);
  const btn = el("button", "btn primary small", a.kind === "share" ? "Share" : a.kind === "torch" ? (a.on ? "Turn on" : "Turn off") : "Open");
  card.append(text, btn);
  const run = async () => {
    try {
      if (a.kind === "open_url") window.location.href = a.url;
      else if (a.kind === "torch") { await setTorch(a.on); toast(a.on ? "Flashlight on" : "Flashlight off"); }
      else if (a.kind === "share") await shareUrl(a.url);
      card.remove();
    } catch (e) { toast(e.message || "Couldn't do that here", true); }
  };
  btn.onclick = run;
  hideEmpty(); msgs().append(card); scrollDown(true);
  if (a.kind === "torch" && !a.on) run();
}
async function shareUrl(url) {
  const r = await fetch(url, { headers: { Authorization: `Bearer ${S.token}` } });
  const blob = await r.blob();
  const file = new File([blob], url.split("/").pop(), { type: blob.type || "image/png" });
  if (navigator.canShare && navigator.canShare({ files: [file] })) await navigator.share({ files: [file], title: "MAX image" });
  else { const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = file.name; a.click(); }
}

// ---------- images: jobs, studio, gallery ----------
const jobs = new Map();
const jobCards = new Map();   // job id -> chat card (jobs started from this device)
const PROVIDER_NAMES = { local: "this laptop", pollinations: "Pollinations (cloud)", huggingface: "Hugging Face (cloud)" };
const providerName = (p) => PROVIDER_NAMES[p] || p || "";

function jobView(j) {
  const card = el("div", "jobcard " + j.status);
  const top = el("div", "top");
  const label = j.kind === "upscale" ? "HD upscale" : j.kind === "variation" ? "Variation" : j.kind === "edit" ? "Edit" : (j.count > 1 ? `${j.count} images` : "Image");
  top.append(el("b", null, label), el("span", "grow muted", j.prompt || j.source || ""));
  if (j.status === "queued" || j.status === "running") {
    const c = el("button", "btn ghost small", "Cancel");
    c.onclick = () => api(`/api/jobs/${j.id}/cancel`, { method: "POST" }).catch(() => send({ type: "cancel_job", id: j.id }));
    top.append(c);
  }
  card.append(top);
  if (j.status === "queued" || j.status === "running") {
    const bar = el("div", "bar" + (j.progress > 0 ? "" : " indet")); const i = el("i"); i.style.width = `${Math.round((j.progress || 0) * 100)}%`;
    bar.append(i); card.append(bar);
    card.append(el("div", "stage", j.status === "queued" ? (j.ahead ? `Queued (${j.ahead} ahead)` : "Queued") : (j.stage || "Working")));
  } else if (j.status === "error") {
    card.append(el("div", "stage", j.error || "Failed"));
  } else if (j.status === "cancelled") {
    card.append(el("div", "stage", "Cancelled"));
  }
  if (j.final_prompt && j.final_prompt !== j.prompt && j.enhance) card.append(el("div", "final", "Enhanced: " + j.final_prompt));
  return card;
}

function mediaCard(j) {
  const c = el("div", "card media"); const grid = el("div", "imgs");
  (j.files || [j.file]).forEach((f, i) => {
    const url = (j.urls || [j.url])[i]; const img = el("img"); img.src = url; img.alt = j.prompt; img.loading = "lazy";
    img.onclick = () => openLightboxByName(f, { file: f, url, prompt: j.prompt, final_prompt: j.final_prompt, seed: (j.seeds || [])[i], provider: j.provider, model: j.model, preset: j.preset });
    grid.append(img);
  });
  c.append(grid, el("figcaption", null, `${providerName(j.provider)} · ${j.model || ""} · seed ${(j.seeds || []).join(", ")}`));
  return c;
}

function onJob(job) {
  jobs.set(job.id, job);
  renderJobs();
  const mine = job.device === S.device;
  if (mine) {
    let card = jobCards.get(job.id);
    if (job.status === "done") {
      const m = mediaCard(job);
      if (card) card.replaceWith(m); else { hideEmpty(); msgs().append(m); }
      jobCards.delete(job.id); scrollDown(true);
      if (job.seeds?.length) { S.lastSeed = job.seeds[0]; if ($("#img-reuse").checked) $("#img-seed").value = S.lastSeed; }
    } else {
      const v = jobView(job);
      if (card) card.replaceWith(v); else { hideEmpty(); msgs().append(v); scrollDown(true); }
      jobCards.set(job.id, v);
      if (job.status !== "queued" && job.status !== "running") jobCards.delete(job.id);
    }
  }
  if (job.status === "done") {
    if (S.view === "gallery") loadGallery();
    setTimeout(() => { jobs.delete(job.id); renderJobs(); }, 2500);
  } else if (job.status === "error" || job.status === "cancelled") {
    // the job card already shows the reason in Images (and in chat for this device's jobs)
    if (job.status === "error" && !mine && S.view !== "gallery") toast("Image failed: " + (job.error || "unknown"), true);
    setTimeout(() => { jobs.delete(job.id); renderJobs(); }, 10000);
  }
}
function renderJobs() {
  const box = $("#jobs"); box.textContent = "";
  for (const j of jobs.values()) if (j.status !== "done") box.append(jobView(j));
}

// studio form
const studio = { preset: store.get("img.preset", "fast"), options: null };
function setPreset(v) {
  studio.preset = v; store.set("img.preset", v);
  document.querySelectorAll("#img-preset button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.v === v)));
}
async function loadImageOptions() {
  try { studio.options = await api("/api/images/options"); } catch { return; }
  const o = studio.options; const parts = [];
  for (const p of o.providers) {
    const off = !p.local && o.cloud_requires_online && o.mode !== "online";
    parts.push(`<b>${providerName(p.name)}</b> ${!p.configured ? "not set up" : off ? "only in online mode" : "ready"}`);
  }
  $("#img-providers").innerHTML = "Auto tries: " + parts.join(" → ");
  if (store.get("img.enhance") === null) $("#img-enhance").checked = !!o.enhance_default;
}
async function submitImage(e) {
  e?.preventDefault();
  const prompt = $("#img-prompt").value.trim(); if (!prompt) return;
  const seedV = $("#img-seed").value.trim();
  const body = { prompt, negative: $("#img-negative").value.trim(), preset: studio.preset, aspect: $("#img-aspect").value,
    count: +$("#img-count").value, provider: $("#img-provider").value, enhance: $("#img-enhance").checked, seed: seedV ? +seedV : 0 };
  for (const k of ["aspect", "count", "provider", "enhance"]) store.set("img." + k, body[k]);
  $("#img-go").disabled = true;
  try { const j = await api("/api/images/generate", { method: "POST", json: body }); onJob(j); }
  catch (err) { toast(String(err.message).replace(/^\d+ /, "").replace(/^\{"detail":"(.*)"\}$/, "$1"), true); }
  finally { $("#img-go").disabled = !$("#img-prompt").value.trim(); }
}
function restoreStudio() {
  setPreset(studio.preset);
  const a = store.get("img.aspect"); if (a) $("#img-aspect").value = a;
  const c = store.get("img.count"); if (c) $("#img-count").value = String(c);
  const p = store.get("img.provider"); if (p) $("#img-provider").value = p;
  const en = store.get("img.enhance"); if (en !== null) $("#img-enhance").checked = !!en;
}

async function loadGallery() {
  let list = [];
  try { list = await api("/api/gallery"); } catch { return; }
  S.gallery = list;
  const g = $("#gallery"); g.textContent = "";
  $("#gallery-empty").hidden = list.length > 0;
  for (const it of list) {
    const f = el("figure"); const img = el("img"); img.src = it.url; img.alt = it.prompt || it.file; img.loading = "lazy"; img.decoding = "async";
    f.append(img);
    if (it.provider && it.provider !== "local") f.append(el("span", "tag", "cloud"));
    if (it.kind === "upscale") f.append(el("span", "tag", "HD"));
    f.onclick = () => openLightbox(it); g.append(f);
  }
}
function openLightboxByName(name, fallback) {
  const it = (S.gallery || []).find((x) => x.file === name);
  openLightbox(it || fallback);
}
function openLightbox(it) {
  S.lightbox = it;
  $("#lb-img").src = it.url; $("#lb-prompt").textContent = it.prompt || "";
  const fin = it.final_prompt && it.final_prompt !== it.prompt ? it.final_prompt : "";
  $("#lb-final").hidden = !fin; $("#lb-final").textContent = fin ? "Final prompt: " + fin : "";
  const meta = [providerName(it.provider), it.model, it.preset, it.seed != null ? `seed ${it.seed}` : "",
    it.width ? `${it.width}×${it.height}` : "", it.seconds ? `${it.seconds}s` : ""].filter(Boolean);
  $("#lb-meta").textContent = meta.join(" · ");
  $("#lb-download").href = it.url; $("#lb-download").setAttribute("download", it.file);
  const generated = !!it.provider;
  $("#lb-variation").hidden = !generated; $("#lb-reuse").hidden = !generated;
  $("#lb-hd").hidden = it.kind === "upscale";
  $("#lightbox").hidden = false;
}
async function imageAction(path, label) {
  if (!S.lightbox) return;
  try { const j = await api(`/api/images/${encodeURIComponent(S.lightbox.file)}/${path}`, { method: "POST", json: path === "variation" ? { provider: $("#img-provider").value } : undefined }); onJob(j); toast(label); $("#lightbox").hidden = true; }
  catch (err) { toast(String(err.message).replace(/^\d+ /, ""), true); }
}
async function uploadPhoto(file) {
  const fd = new FormData(); fd.append("file", file);
  try {
    const r = await api("/api/upload", { method: "POST", body: fd });
    toast("Uploaded. Ask MAX to edit it.");
    if (S.view === "gallery") loadGallery();
    input.value = `Edit the image ${r.file}: `; autosize(); showView("chat"); input.focus();
  } catch (e) { toast("Upload failed", true); }
}

// ---------- memory & activity ----------
async function loadFacts() {
  let list = [];
  try { list = await api("/api/memory"); } catch { return; }
  const ul = $("#facts"); ul.textContent = "";
  if (!list.length) ul.append(el("li", "muted", "Nothing saved yet."));
  for (const f of list) {
    const li = el("li"); li.append(el("span", null, f.text));
    const b = el("button", "btn ghost small", "Forget");
    b.onclick = async () => { await api(`/api/memory/${f.id}`, { method: "DELETE" }); loadFacts(); };
    li.append(b); ul.append(li);
  }
}
async function loadAudit() {
  let list = [];
  try { list = await api("/api/audit?n=100"); } catch { return; }
  const ul = $("#audit"); ul.textContent = "";
  if (!list.length) ul.append(el("li", "muted", "No actions yet."));
  for (const a of list.reverse()) {
    const li = el("li");
    li.append(el("span", "t", a.ts.replace("T", " ").slice(5, 16)));
    li.append(el("span", null, `${a.tool} ${JSON.stringify(a.args)} — ${a.outcome}`));
    li.append(el("span", "badge" + (a.risk === "confirm" ? " warn" : ""), a.device));
    ul.append(li);
  }
}

// ---------- views / chrome ----------
function showView(v) {
  S.view = v;
  for (const id of ["chat", "gallery", "memory", "activity"]) $(`#view-${id}`).hidden = id !== v;
  document.querySelectorAll(".view-btn").forEach((b) => b.classList.toggle("active", b.dataset.view === v));
  const cur = S.convs.find((c) => c.id === S.convId);
  $("#title").textContent = v === "chat" ? (cur ? cur.title : "New chat") : v === "gallery" ? "Images" : v[0].toUpperCase() + v.slice(1);
  if (v === "gallery") { loadGallery(); loadImageOptions(); }
  if (v === "memory") loadFacts();
  if (v === "activity") loadAudit();
  closeSidebar();
}
function openSidebar() { $("#sidebar").classList.add("open"); $("#scrim").hidden = false; }
function closeSidebar() { $("#sidebar").classList.remove("open"); $("#scrim").hidden = true; }
let toastN = 0;
function toast(text, err) {
  if (!text) return;
  const t = el("div", "toast" + (err ? " error" : ""), text); $("#toasts").append(t);
  if (++toastN > 3) $("#toasts").firstChild?.remove(), toastN--;
  setTimeout(() => { t.remove(); toastN--; }, err ? 6000 : 3500);
}
async function openSettings() {
  $("#set-speak").checked = S.speakReplies; $("#set-handsfree").checked = S.handsfree;
  $("#info-device").textContent = `${S.device || "—"} · ${S.platform}`;
  try {
    const me = await api("/api/me");
    const v = me.voice.ready ? (me.voice.stt && me.voice.tts ? "voice ready" : "voice partly unavailable") : "voice loading";
    $("#info-core").textContent = `${me.profile} · ${me.llm} · ${v}${me.online_providers.length ? " · online: " + me.online_providers.join(", ") : ""}`;
  } catch { /* offline */ }
  $("#settings").hidden = false;
}

// ---------- wire up ----------
function bind() {
  $("#composer").addEventListener("submit", (e) => { e.preventDefault(); submit(); });
  input.addEventListener("input", autosize);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing && !matchMedia("(pointer: coarse)").matches) { e.preventDefault(); submit(); }
  });
  $("#mic").onclick = micTap;
  $("#voice-stop").onclick = () => { send({ type: "cancel" }); player.stop(); if (S.voiceMode === "tap") stopVoice(); };
  $("#new-chat").onclick = () => { newChat(); showView("chat"); };
  $("#menu").onclick = openSidebar; $("#scrim").onclick = closeSidebar;
  document.querySelectorAll(".view-btn").forEach((b) => (b.onclick = () => showView(b.dataset.view)));
  document.querySelectorAll(".chip[data-q]").forEach((b) => (b.onclick = () => submit(b.dataset.q)));
  $("#mode").onclick = async () => {
    const next = S.mode === "online" ? "offline" : "online";
    try { const r = await api("/api/mode", { method: "POST", json: { mode: next } }); setMode(r.mode); toast(r.message); } catch { toast("Couldn't switch mode", true); }
  };
  $("#confirm-yes").onclick = () => answerConfirm(true);
  $("#confirm-no").onclick = () => answerConfirm(false);
  $("#open-settings").onclick = openSettings;
  $("#settings-close").onclick = () => ($("#settings").hidden = true);
  $("#set-speak").onchange = (e) => { S.speakReplies = e.target.checked; store.set("speak", S.speakReplies); audioCtx(); send({ type: "speak_replies", on: S.speakReplies }); };
  $("#set-handsfree").onchange = (e) => {
    S.handsfree = e.target.checked; store.set("handsfree", S.handsfree);
    if (S.handsfree) startVoice("handsfree"); else stopVoice();
  };
  $("#signout").onclick = () => { if (confirm("Unpair this device? You'll need a new token.")) { $("#settings").hidden = true; unpair(); } };
  $("#attach").onclick = () => $("#file").click();
  $("#gallery-upload").onclick = () => $("#file").click();
  $("#file").onchange = (e) => { const f = e.target.files[0]; e.target.value = ""; if (f) uploadPhoto(f); };
  $("#fact-form").onsubmit = async (e) => {
    e.preventDefault(); const v = $("#fact-input").value.trim(); if (!v) return;
    try { const r = await api("/api/memory", { method: "POST", json: { text: v } }); toast(r.message); $("#fact-input").value = ""; loadFacts(); } catch { toast("Couldn't save", true); }
  };
  $("#activity-refresh").onclick = loadAudit;
  $("#lb-close").onclick = () => ($("#lightbox").hidden = true);
  $("#img-form").onsubmit = submitImage;
  $("#img-prompt").oninput = () => ($("#img-go").disabled = !$("#img-prompt").value.trim());
  $("#img-prompt").onkeydown = (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) submitImage(e); };
  document.querySelectorAll("#img-preset button").forEach((b) => (b.onclick = () => setPreset(b.dataset.v)));
  $("#img-reuse").onchange = (e) => { $("#img-seed").value = e.target.checked && S.lastSeed ? S.lastSeed : ""; };
  $("#img-enhance").onchange = (e) => store.set("img.enhance", e.target.checked);
  $("#lb-variation").onclick = () => imageAction("variation", "Making a variation…");
  $("#lb-hd").onclick = () => imageAction("upscale", "Making the HD version…");
  $("#lb-reuse").onclick = () => {
    const it = S.lightbox; if (!it) return; $("#lightbox").hidden = true; showView("gallery");
    $("#img-prompt").value = it.prompt || ""; $("#img-go").disabled = !it.prompt;
    if (it.preset) setPreset(it.preset);
    if (it.seed != null) { $("#img-seed").value = it.seed; document.querySelector(".img-more").open = true; }
    if (it.negative) $("#img-negative").value = it.negative;
    $("#img-prompt").focus();
  };
  $("#lightbox").onclick = (e) => { if (e.target.id === "lightbox") $("#lightbox").hidden = true; };
  $("#lb-share").onclick = () => S.lightbox && shareUrl(S.lightbox.url).catch((e) => toast(e.message, true));
  $("#lb-edit").onclick = () => { if (!S.lightbox) return; $("#lightbox").hidden = true; showView("chat"); input.value = `Edit the image ${S.lightbox.file}: `; autosize(); input.focus(); };
  $("#lb-delete").onclick = async () => { if (!S.lightbox || !confirm("Delete this image?")) return; await api(`/api/gallery/${encodeURIComponent(S.lightbox.file)}`, { method: "DELETE" }); $("#lightbox").hidden = true; loadGallery(); };
  msgs().addEventListener("click", (e) => {
    const b = e.target.closest("button.copy"); if (!b) return;
    const code = b.parentElement.querySelector("code").innerText;
    navigator.clipboard?.writeText(code).then(() => { b.textContent = "Copied"; setTimeout(() => (b.textContent = "Copy"), 1200); });
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { $("#lightbox").hidden = true; $("#settings").hidden = true; if (S.confirmId) answerConfirm(false); }
  });
  document.addEventListener("pointerdown", () => audioCtx(), { once: true });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && S.token && (!S.ws || S.ws.readyState > 1)) { S.retry = 0; connect(); }
  });
  $("#pair-form").onsubmit = (e) => { e.preventDefault(); const t = $("#pair-token").value.trim(); if (t) tryPair(t); };
}

function start() {
  setCookie(S.token);
  restoreStudio();
  connect();
  refreshConvs().then(() => { if (S.convId) setConv(S.convId, true); });
}

bind();
S.token = readToken();
if (S.token) { $("#app").hidden = false; tryPair(S.token); } else showPair();
if ("serviceWorker" in navigator && (location.protocol === "https:" || location.hostname === "127.0.0.1" || location.hostname === "localhost")) {
  navigator.serviceWorker.register("sw.js").catch(() => {});
}
