"use strict";
const $ = s => document.querySelector(s);
const msgs = $("#msgs"), input = $("#input");
let pendingFile = null, rec = null, chunks = [];

function friendlyHttp(s) {
  if ([502, 503, 504, 520, 521, 522, 523, 524].includes(s)) return "KairoAI took too long or the connection dropped. Please try again in a moment.";
  if (s === 429) return "You're sending messages too quickly – wait a few seconds and try again.";
  return "Something went wrong (" + s + "). Please try again.";
}
function friendlyErr(e) {
  const m = String(e && e.message || e);
  if (e && e.name === "AbortError") return "KairoAI didn't respond in time. Please try again.";
  if (/Failed to fetch|NetworkError|network|Load failed|connection closed/i.test(m)) return "Connection lost – check your internet and try again.";
  return m;
}
async function api(path, opts = {}) {
  const o = { credentials: "same-origin", headers: { "X-KairoAI": "1" }, ...opts };
  if (opts.json !== undefined) { o.method = o.method || "POST"; o.headers["Content-Type"] = "application/json"; o.body = JSON.stringify(opts.json); }
  const r = await fetch(path, o);
  if (r.status === 401 && path !== "/api/login") { showLogin(); throw new Error("login required"); }
  if (r.status === 423) { showLock(); throw new Error("KairoAI is locked"); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || data.error || friendlyHttp(r.status));
  return data;
}

// --- minimal safe markdown ---
function esc(s) { return s.replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
function inline(s) {
  return s.replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>").replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<i>$2</i>")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
    .replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, '$1<a href="$2" target="_blank" rel="noopener">$2</a>');
}
function md(src) {
  const parts = esc(src || "").split(/```/); let html = "";
  parts.forEach((p, i) => {
    if (i % 2) { const lang = (p.match(/^(\w*)\n/) || [, ""])[1]; html += `<div class="codebox"><div class="bar"><span>${lang || "code"}</span><button class="copy">Copy</button></div><pre><code>${p.replace(/^\w*\n/, "")}</code></pre></div>`; return; }
    let list = null; const L = p.split("\n");
    for (let li = 0; li < L.length; li++) {
      const line = L[li];
      if (/^\s*\|.*\|\s*$/.test(line) && li + 1 < L.length && /^\s*\|?\s*:?-{2,}/.test(L[li + 1])) {
        if (list) { html += `</${list}>`; list = null; }
        const cells = s => s.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map(c => inline(c.trim()));
        const head = cells(line); li += 2; const body = [];
        while (li < L.length && /^\s*\|/.test(L[li])) body.push(cells(L[li++]));
        li--;
        html += `<div class="tcard"><button class="tfull" aria-label="Expand table"><svg viewBox="0 0 24 24"><path d="M14 3h7v7h-2V6.4l-4.3 4.3-1.4-1.4L17.6 5H14zM3 14h2v3.6l4.3-4.3 1.4 1.4L6.4 19H10v2H3z"/></svg></button><div class="tscroll"><table><thead><tr>${head.map(h => `<th>${h}</th>`).join("")}</tr></thead><tbody>${body.map(r => `<tr>${r.map(c => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div></div>`;
        continue;
      }
      const ul = line.match(/^\s*[-*•]\s+(.*)/), ol = line.match(/^\s*(\d+)[.)](?:\s+(.*)|\s*$)/), h = line.match(/^#{1,4}\s+(.*)/);
      const want = ul ? "ul" : ol ? "ol" : null;
      if (!line.trim()) {   // blank line: keep the list open if the next non-blank line continues it (loose lists)
        if (list) { let k = li + 1; while (k < L.length && !L[k].trim()) k++; const nx = L[k] || "";
          const cont = list === "ol" ? /^\s*\d+[.)](\s|$)/.test(nx) : /^\s*[-*•]\s+/.test(nx);
          if (!cont && !/^\s{2,}\S/.test(nx)) { html += `</li></${list}>`; list = null; } }
        continue;
      }
      if (list && want && /^\s{2,}/.test(line)) {   // indented list line inside an item -> nested list
        const sub = ul ? "ul" : "ol"; html += `<${sub}><li>${inline(ul ? ul[1] : (ol[2] || ""))}`;
        while (li + 1 < L.length && /^\s{2,}(?:[-*•]|\d+[.)])\s/.test(L[li + 1])) { li++; const m = L[li].match(/^\s*(?:[-*•]|\d+[.)])\s+(.*)/); html += "</li><li>" + inline(m ? m[1] : ""); }
        html += `</li></${sub}>`; continue;
      }
      if (list && !want && /^\s{2,}\S/.test(line)) { html += "<p>" + inline(line.trim()) + "</p>"; continue; }   // indented paragraph inside an item
      if (list && want !== list) { html += `</li></${list}>`; list = null; }
      if (want) {
        if (!list) { const st = ol ? parseInt(ol[1], 10) : 1; html += want === "ol" && st !== 1 ? `<ol start="${st}">` : `<${want}>`; list = want; }
        else html += "</li>";
        html += "<li>" + inline(ul ? ul[1] : (ol[2] || ""));
      }
      else if (h) html += "<h4>" + inline(h[1]) + "</h4>";
      else html += "<p>" + inline(line) + "</p>";
    }
    if (list) html += `</li></${list}>`;
  });
  return html;
}

function time(ts) { return new Date((ts || Date.now() / 1000) * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); }
function scroll() { requestAnimationFrame(() => msgs.scrollTop = msgs.scrollHeight); }
function add(role, text, extra = {}) {
  $("#empty")?.remove();
  const row = document.createElement("div"); row.className = "row-msg " + role;
  if (role === "bot") { const av = document.createElement("span"); av.className = "mark"; row.appendChild(av); }
  const d = document.createElement("div"); d.className = "msg"; row.appendChild(d);
  let files = extra.files || [];
  if (role === "bot" && text) text = text.replace(/\s*<<\s*FU\s*:[\s\S]*?>>\s*/gi, "\n").trim();
  if (role === "bot" && text) {   // history stores generated files as "[file: name]"
    text = text.replace(/\n?\[file: ([A-Za-z0-9._-]+)\]/g, (_, n) => { if (/\.preview\.png$/.test(n)) return ""; files.push({ url: "/api/files/" + n, name: n.split("-").slice(1).join("-") || n, image: n.endsWith(".png"), preview: n.endsWith(".html"), docpreview: n.endsWith(".docx") ? "/api/files/" + n.replace(/\.docx$/, ".preview.png") : null }); return ""; });
  }
  if (role === "user") {
    text = (text || "").replace(/^\[image:([A-Za-z0-9._-]+)\]\n?/, (_, n) => { extra.image = extra.image || "/api/files/" + n; return ""; })
      .split("\n\n[Content of the attached image]")[0].split("\n\n[Document text]")[0].replace(/^\[sent a [^\]]+ file\]\s*/, "");
    if (extra.image) { const im = document.createElement("img"); im.className = "uimg"; im.src = extra.image; im.alt = "Attached image"; im.onclick = () => openFull(im.src, "img"); row.insertBefore(im, d); row.classList.add("withimg"); if (extra.imgRef) extra.imgRef.el = im; }
    d.textContent = text; if (!text) d.hidden = true;
  } else if (text) d.innerHTML = md(text);
  files.forEach(f => {
    if (/\.(docx|xlsx|pdf|pptx)$/i.test(f.name)) { d.appendChild(docCard(f)); return; }
    const box = document.createElement("div"); box.className = "filecard";
    if (f.image) { const im = document.createElement("img"); im.src = f.url; im.alt = f.name; im.loading = "lazy"; im.onclick = () => window.open(f.url, "_blank", "noopener"); box.appendChild(im); }
    const row = document.createElement("div"); row.className = "filerow";
    const ext = (f.name.split(".").pop() || "file").toUpperCase();
    row.innerHTML = '<span class="fext"></span><span class="fname"></span>';
    row.querySelector(".fext").textContent = ext; row.querySelector(".fname").textContent = f.name + (f.size ? ` · ${f.size < 1048576 ? Math.max(1, Math.round(f.size / 1024)) + " KB" : (f.size / 1048576).toFixed(1) + " MB"}` : "");
    if (f.preview) { const p = document.createElement("a"); p.href = f.url + "?view=1"; p.target = "_blank"; p.rel = "noopener"; p.textContent = "Preview"; p.className = "fbtn"; row.appendChild(p); }
    const a = document.createElement("a"); a.href = f.url; a.setAttribute("download", f.name); a.textContent = "Download"; a.className = "fbtn"; row.appendChild(a);
    if (f.image && navigator.share) { const s = document.createElement("button"); s.className = "fbtn"; s.textContent = "Share"; s.onclick = async () => { try { const bl = await (await fetch(f.url, { credentials: "same-origin" })).blob(); await navigator.share({ files: [new File([bl], f.name, { type: bl.type || "image/png" })] }); } catch {} }; row.appendChild(s); }
    box.appendChild(row); d.appendChild(box);
  });
  d.querySelectorAll(".tfull").forEach(b => b.onclick = () => openFull(b.parentElement.querySelector("table").outerHTML, "html"));
  d.querySelectorAll(".copy").forEach(b => b.onclick = async () => { await navigator.clipboard.writeText(b.closest(".codebox").querySelector("code").textContent).catch(() => {}); b.textContent = "Copied"; setTimeout(() => b.textContent = "Copy", 1500); });
  if (extra.audio) { const a = document.createElement("audio"); a.controls = true; a.src = extra.audio; a.preload = "metadata"; a.onerror = () => a.remove(); d.appendChild(a); if (extra.autoplay) a.play().catch(() => {}); }
  if (extra.buttons && extra.buttons.length) {
    const b = document.createElement("div"); b.className = "btns";
    extra.buttons.forEach(x => {
      const btn = document.createElement("button"); btn.textContent = x.label; btn.className = x.data.startsWith("no:") ? "no" : "yes";
      btn.onclick = async () => { b.remove(); await send({ confirm: x.data }); }; b.appendChild(btn);
    });
    d.appendChild(b);
  }
  if (extra.trace) d.prepend(extra.trace);
  if (extra.sources && extra.sources.length) d.appendChild(sourceChips(extra.sources));
  const t = document.createElement("div"); t.className = "meta"; t.textContent = time(extra.ts); d.appendChild(t);
  if (role === "bot" && text && !text.startsWith("⚠️") && !extra.noActions) d.appendChild(actionRow(text, extra));
  if (role === "bot" && /chapter by chapter|being written/i.test(text || "")) setTimeout(pollJobs, 1500);
  if (role === "bot" && extra.followups && extra.followups.length) { msgs.querySelectorAll(".fus").forEach(x => x.remove()); d.appendChild(followRow(extra.followups)); }
  msgs.appendChild(row); scroll(); return d;
}
// ---- reply action row (copy · share · 👍 · 👎 · speaker · regenerate · … · time) ----
const IC = {
  copy: '<path d="M8 3h11a2 2 0 0 1 2 2v11h-2V5H8zM4 7h11a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V9a2 2 0 0 1 2-2zm0 2v11h11V9z"/>',
  share: '<path d="M12 2 7 7l1.4 1.4L11 5.8V16h2V5.8l2.6 2.6L17 7zM4 14h2v6h12v-6h2v6a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z"/>',
  up: '<path d="M9 21H5a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2h4zm2 0V10l4.3-7.2A2 2 0 0 1 19 4.4L18 9h3a2 2 0 0 1 2 2.3l-1.3 7.6A2.5 2.5 0 0 1 19.2 21zm2-2h6.2a.5.5 0 0 0 .5-.4L21 11h-5.5l1.3-6-3.8 5.6zM5 12v7h2v-7z"/>',
  down: '<path d="M15 3h4a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2h-4zm-2 0v11l-4.3 7.2A2 2 0 0 1 5 19.6L6 15H3a2 2 0 0 1-2-2.3l1.3-7.6A2.5 2.5 0 0 1 4.8 3zm-2 2H4.8a.5.5 0 0 0-.5.4L3 13h5.5l-1.3 6 3.8-5.6zm8 7V5h-2v7z"/>',
  spk: '<path d="M3 9v6h4l5 5V4L7 9zm2 2h2.8L10 8.8v6.4L7.8 13H5zm11.5 1A4.5 4.5 0 0 0 14 8v8a4.5 4.5 0 0 0 2.5-4zM14 3.2v2.1a7 7 0 0 1 0 13.4v2.1a9 9 0 0 0 0-17.6z"/>',
  re: '<path d="M17.6 6.4A8 8 0 1 0 19.7 14h-2.1a6 6 0 1 1-1.4-6.2L13 11h7V4z"/>',
  more: '<path d="M5 10a2 2 0 1 1 0 4 2 2 0 0 1 0-4zm7 0a2 2 0 1 1 0 4 2 2 0 0 1 0-4zm7 0a2 2 0 1 1 0 4 2 2 0 0 1 0-4z"/>',
};
const icon = (k, label) => `<button class="act" data-k="${k}" aria-label="${label}"><svg viewBox="0 0 24 24">${IC[k]}</svg></button>`;
function plain(text) { return text.replace(/\[([^\]]+)\]\([^)]*\)/g, "$1").replace(/[*_`#>]/g, ""); }
function toast(m) { let t = $("#toast"); if (!t) { t = document.createElement("div"); t.id = "toast"; document.body.appendChild(t); } t.textContent = m; t.classList.add("on"); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("on"), 1600); }
function actionRow(text, extra) {
  const r = document.createElement("div"); r.className = "acts";
  r.innerHTML = icon("copy", "Copy") + icon("share", "Share") + icon("up", "Good response") + icon("down", "Bad response") + icon("spk", "Read aloud") + (extra.prompt ? icon("re", "Regenerate") : "") + icon("more", "More") +
    (extra.elapsed ? `<span class="rt">${Number(extra.elapsed).toFixed(2)}s</span>` : "");
  r.onclick = async ev => {
    const b = ev.target.closest(".act"); if (!b) return; const k = b.dataset.k;
    if (k === "copy") { await navigator.clipboard.writeText(plain(text)).catch(() => {}); toast("Copied"); }
    else if (k === "share") { if (navigator.share) navigator.share({ text: plain(text) }).catch(() => {}); else { await navigator.clipboard.writeText(plain(text)).catch(() => {}); toast("Copied to share"); } }
    else if (k === "up" || k === "down") {
      const up = k === "up"; r.querySelectorAll('[data-k="up"],[data-k="down"]').forEach(x => x.classList.remove("on")); b.classList.add("on");
      let note = ""; if (!up) note = (prompt("What was wrong? (optional – I'll remember it as a rule)") || "").trim();
      const d = await api("/api/feedback", { json: { up, reply: text.slice(0, 2000), note } }).catch(() => ({}));
      toast(d.rule ? "Thanks – I'll remember that" : "Thanks for the feedback");
    }
    else if (k === "spk") playAloud(b, text);
    else if (k === "re") { const row = r.closest(".row-msg"); msgs.querySelectorAll(".fus").forEach(x => x.remove()); row.remove(); streamChat(extra.prompt); }
    else if (k === "more") moreMenu(text, extra);
  };
  return r;
}
function followRow(list) {
  const w = document.createElement("div"); w.className = "fus";
  list.forEach(q => { const b = document.createElement("button"); b.className = "fu"; b.innerHTML = '<svg viewBox="0 0 24 24"><path d="M5 4h2v9h9.2l-3.6-3.6L14 8l6 6-6 6-1.4-1.4 3.6-3.6H5z"/></svg><span></span>'; b.querySelector("span").textContent = q; b.onclick = () => { w.remove(); input.value = q; sync(); doSend(); }; w.appendChild(b); });
  return w;
}
function moreMenu(text, extra) {
  const m = $("#chatMenu"); $("#chatMenuTitle").textContent = "This reply";
  const items = [["Make it shorter", "Make your last answer shorter."], ["Explain more simply", "Explain your last answer more simply."], ["Check sources again (accurate)", "Double-check your last answer with live sources and cite them."]];
  const box = document.createElement("div"); box.className = "mmx";
  items.forEach(([l, p]) => { const b = document.createElement("button"); b.textContent = l; b.onclick = () => { closeMore(); input.value = p; sync(); doSend(); }; box.appendChild(b); });
  m.querySelectorAll(".mmx").forEach(x => x.remove()); m.insertBefore(box, $("#cmRename")); $("#cmRename").hidden = $("#cmDelete").hidden = true; m.hidden = false;
  const closeMore = () => { m.hidden = true; box.remove(); $("#cmRename").hidden = $("#cmDelete").hidden = false; };
  $("#cmCancel").onclick = () => { closeMore(); $("#cmCancel").onclick = closeChatMenu; };
}

function typing(on) {
  let t = $("#typing");
  if (on && !t) { t = document.createElement("div"); t.id = "typing"; t.className = "row-msg bot"; t.innerHTML = '<span class="mark"></span><div class="msg"><span class="shimmer">Thinking…</span></div>'; msgs.appendChild(t); scroll(); }
  if (!on && t) t.remove();
  $("#status").innerHTML = on ? "typing…" : ("online" + (ME.mock ? ' <span class="demo-badge">KairoAI demo</span>' : ""));
}

async function send(o = {}) { try { return await send_(o); } finally { setTimeout(pollJobs, 1500); } }
async function send_({ text, file, confirm, ref } = {}) {
  typing(true);
  try {
    let res;
    if (confirm) res = await api("/api/confirm", { json: { data: confirm } });
    else if (file) { const f = new FormData(); f.append("file", file, file.name || "voice.webm"); f.append("caption", text || ""); if (PRIVATE) f.append("private", "1"); f.append("space", SPACE); res = await api("/api/upload", { method: "POST", body: f }); }
    else return await streamChat(text);
    typing(false);
    if (res.user_image && ref && ref.el) ref.el.src = res.user_image;
    res.replies.forEach(r => add("bot", r.text, { audio: r.audio, buttons: r.buttons, files: r.files, autoplay: !!r.audio }));
    loadChats();
  } catch (e) { typing(false); add("bot", "⚠️ " + friendlyErr(e)); }
}

function sync() {
  const has = input.value.trim() || pendingFile;
  $("#sendBtn").disabled = !has;
  $("#sendBtn").hidden = !has; $("#voiceBtn").hidden = !!has;
  input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 160) + "px";
}
input.addEventListener("input", sync);
input.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey && matchMedia("(pointer:fine)").matches) { e.preventDefault(); doSend(); } });
$("#sendBtn").onclick = doSend;
function doSend() {
  const text = input.value.trim(), file = pendingFile;
  if (!text && !file) return;
  const ig = !file && imageAsk(text);
  if (ig) { input.value = ""; sync(); add("user", text); genImage(ig.prompt, ig.size); return; }
  const isImg = file && /^image\//.test(file.type || "") , ref = {};
  if (isImg) add("user", text, { image: URL.createObjectURL(file), imgRef: ref });
  else add("user", file ? `📎 ${file.name}${text ? "\n" + text : ""}` : text);
  input.value = ""; pendingFile = null; $("#attach").hidden = true; sync();
  send({ text, file, ref });
}
let THINK = false;
const pm = $("#plusMenu");
function pmClose() { if (pm.hidden) return; pm.classList.remove("open"); setTimeout(() => { if (!pm.classList.contains("open")) pm.hidden = true; }, 180); }
function showThink() { $("#thinkChip").hidden = !THINK; pm.querySelector('[data-a="think"]').classList.toggle("on", THINK); }
$("#fileBtn").onclick = e => { e.stopPropagation(); if (!pm.hidden && pm.classList.contains("open")) return pmClose(); pm.hidden = false; requestAnimationFrame(() => pm.classList.add("open")); };
document.addEventListener("pointerdown", e => { if (!pm.hidden && !pm.contains(e.target) && !$("#fileBtn").contains(e.target)) pmClose(); });
pm.onclick = e => { const b = e.target.closest("button"); if (!b) return; const a = b.dataset.a; pmClose();
  if (a === "cam") $("#camIn").click(); else if (a === "photo") $("#photoIn").click(); else if (a === "file") $("#anyIn").click(); else if (a === "image") igOpen();
  else { THINK = !THINK; showThink(); toast(THINK ? "Think harder on for your next message" : "Think harder off"); } };
$("#thinkChip").onclick = () => { THINK = false; showThink(); };
["#camIn", "#photoIn", "#anyIn"].forEach(id => $(id).onchange = e => $("#file").onchange(e));
$("#file").onchange = e => { pendingFile = e.target.files[0] || null; e.target.value = ""; if (pendingFile) { $("#attachName").textContent = "📎 " + pendingFile.name; $("#attach").hidden = false; } sync(); input.focus(); };
$("#attachX").onclick = () => { pendingFile = null; $("#attach").hidden = true; sync(); };

// mic = dictation into the box (browser speech where available, otherwise record → server transcription)
let dict = null;
$("#micBtn").onclick = async () => {
  const btn = $("#micBtn");
  if (dict) { dict.stop(); return; }
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  const base = input.value ? input.value.replace(/\s*$/, " ") : "";
  if (SR && !/iPhone|iPad|iPod/.test(navigator.userAgent)) {
    const r = new SR(); r.lang = /^fr/i.test(navigator.language) ? "fr-FR" : "en-US"; r.interimResults = true; r.continuous = true;
    r.onresult = ev => { let t = ""; for (const x of ev.results) t += x[0].transcript; input.value = base + t; sync(); };
    r.onerror = ev => { if (ev.error === "not-allowed" || ev.error === "service-not-allowed") toast("Microphone is blocked – allow it in browser settings"); };
    r.onend = () => { dict = null; btn.classList.remove("rec"); input.focus(); };
    try { r.start(); dict = r; btn.classList.add("rec"); toast("Listening… tap mic to stop"); } catch (e) { toast("Microphone not available"); }
    return;
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const type = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4", "audio/webm"].find(t => MediaRecorder.isTypeSupported(t)) || "";
    const rec2 = new MediaRecorder(stream, type ? { mimeType: type } : {}), ch = [];
    rec2.ondataavailable = e => ch.push(e.data);
    rec2.onstop = async () => {
      stream.getTracks().forEach(t => t.stop()); dict = null; btn.classList.remove("rec");
      const mime = (rec2.mimeType || "audio/webm").split(";")[0], fd = new FormData();
      fd.append("file", new File([new Blob(ch, { type: mime })], "dictation." + (mime.split("/")[1] || "webm"), { type: mime }));
      toast("Transcribing…");
      try { const d = await api("/api/voice/stt", { method: "POST", body: fd }); if (d.text) { input.value = base + d.text; sync(); input.focus(); } }
      catch (e) { toast("Couldn't transcribe: " + friendlyErr(e)); }
    };
    rec2.start(); dict = rec2; btn.classList.add("rec"); toast("Recording… tap mic to stop");
  } catch (e) { toast(e && e.name === "NotAllowedError" ? "Microphone is blocked – allow it in browser settings" : "Microphone not available"); }
};

// Fast / Accurate mode pill (maps to accuracy mode)
let ACCURATE = false;
function showMode() { $("#modeBtn").classList.toggle("acc", ACCURATE); $("#modeLbl").textContent = ACCURATE ? "Accurate" : "Fast"; }
async function loadMode() { try { ACCURATE = (await api("/api/modes")).accurate; showMode(); } catch {} }
$("#modeBtn").onclick = async () => { ACCURATE = !ACCURATE; showMode(); toast(ACCURATE ? "Accurate: live sources, citations" : "Fast: quick answers"); await api("/api/kb/accuracy", { json: { on: ACCURATE } }).catch(() => {}); };

// floating scroll-to-bottom
msgs.addEventListener("scroll", () => { $("#toBottom").hidden = msgs.scrollHeight - msgs.scrollTop - msgs.clientHeight < 240; });
$("#toBottom").onclick = () => msgs.scrollTo({ top: msgs.scrollHeight, behavior: "smooth" });

// --- sheets ---
function openSheet(id) { $("#scrim").hidden = false; $(id).hidden = false; }
function closeSheets() { $("#scrim").hidden = true; ["#sheet", "#remSheet", "#appsSheet", "#appSheet", "#kbSheet", "#srcSheet", "#adminSheet"].forEach(s => $(s).hidden = true); }
$("#scrim").onclick = closeSheets;
document.querySelectorAll(".grab").forEach(g => g.onclick = closeSheets);
let S = null;
async function loadSettings() {
  S = await api("/api/settings");
  if (!S.owner) { $("#myUsage").textContent = `${S.my_msgs} of ${S.my_cap || "unlimited"} messages used today (resets at midnight, Lagos time).`; }
  else { $("#accessMode").value = S.access_mode; $("#userCap").value = S.user_cap; $("#globalCap").value = S.global_cap; $("#userCount").textContent = `${S.users} active users`; }
  $("#voiceOn").checked = S.voice;
  const v = $("#voices"); v.innerHTML = "";
  S.voices.forEach(x => { const b = document.createElement("button"); b.textContent = x.id; b.title = x.desc; if (x.id === S.voice_id) b.className = "on"; b.onclick = () => save({ voice_id: x.id }); v.appendChild(b); });
  let desc = $("#voiceDesc"); if (!desc) { desc = document.createElement("div"); desc.id = "voiceDesc"; desc.className = "muted"; v.after(desc); }
  const cur = S.voices.find(x => x.id === S.voice_id); desc.textContent = `${cur.id}: ${cur.desc}`;
  if (!S.owner) { fillPreview("#remPreview", S.reminders.slice(0, 4).map(r => [r.text, r.when]), "No reminders"); fillPreview("#factPreview", S.facts.slice(0, 5).map(f => [f, ""]), "Nothing saved yet"); }
  const sel = $("#modelTask"), keep = sel.value; sel.innerHTML = "";
  if (!S.owner) { renderLists(); return; }
  Object.keys(S.models).forEach(k => { const o = document.createElement("option"); o.value = k; o.textContent = k; sel.appendChild(o); });
  sel.value = keep || "chat"; $("#modelName").value = S.models[sel.value];
  $("#usage").innerHTML = `<table class="u">${S.usage.map(u => `<tr><td>${esc(u.model)} · ${u.calls} calls</td><td>${u.total.toLocaleString()}</td></tr>`).join("") || "<tr><td class='muted'>Nothing yet</td><td></td></tr>"}<tr><td><b>Total tokens</b></td><td><b>${S.tokens_today.toLocaleString()}</b></td></tr></table>`;
  $("#cap").value = S.cap;
  renderLists();
}
function renderLists() {
  $("#facts").innerHTML = ""; S.facts.forEach((f, i) => { const li = document.createElement("li"); li.innerHTML = `<span></span><button aria-label="Forget">✕</button>`; li.firstChild.textContent = f; li.lastChild.onclick = () => save({ forget: String(i + 1) }); $("#facts").appendChild(li); });
  if (!S.facts.length) $("#facts").innerHTML = "<li class='muted'><span>No saved facts</span></li>";
  $("#rems").innerHTML = ""; S.reminders.forEach(r => { const li = document.createElement("li"); li.innerHTML = `<span><b></b><br><small class="muted"></small></span><button aria-label="Cancel">✕</button>`; li.querySelector("b").textContent = r.text; li.querySelector("small").textContent = r.when + " (Lagos)"; li.lastChild.onclick = () => save({ cancel_reminder: r.id }); $("#rems").appendChild(li); });
  if (!S.reminders.length) $("#rems").innerHTML = "<li class='muted'><span>No pending reminders</span></li>";
  fillPreview("#remPreview", S.reminders.slice(0, 4).map(r => [r.text, r.when]), "No reminders");
  fillPreview("#factPreview", S.facts.slice(0, 5).map(f => [f, ""]), "Nothing saved yet");
}
function fillPreview(sel, items, empty) {
  const ul = $(sel); ul.innerHTML = "";
  if (!items.length) { ul.innerHTML = `<li class="empty">${empty}</li>`; return; }
  items.forEach(([t, s]) => { const li = document.createElement("li"); li.textContent = t; if (s) { const sm = document.createElement("small"); sm.textContent = s + " · Lagos"; li.appendChild(sm); } ul.appendChild(li); });
}
async function save(body) { try { await api("/api/settings", { json: body }); } catch (e) { alert(e.message); } await loadSettings(); }
const drawer = on => $("#app").classList.toggle("open", on);
$("#menuBtn").onclick = () => drawer(true); $("#drawerX").onclick = () => drawer(false); $("#dscrim").onclick = () => drawer(false);
const openSettings = async () => { drawer(false); openSheet("#sheet"); await loadSettings(); };
$("#setBtn").onclick = openSettings; $("#setBtn2").onclick = openSettings;
$("#remBtn").onclick = async () => { drawer(false); openSheet("#remSheet"); await loadSettings(); };
// --- read a reply aloud on demand ---
let aloud = null;
async function playAloud(btn, text) {
  if (aloud && !aloud.paused) { aloud.pause(); const was = aloud._btn; aloud = null; was.textContent = "🔊"; if (was === btn) return; }
  btn.textContent = "…";
  try {
    const r = await fetch("/api/voice/tts", { method: "POST", credentials: "same-origin", headers: { "X-KairoAI": "1", "Content-Type": "application/json" }, body: JSON.stringify({ text: text.slice(0, 600) }) });
    if (!r.ok) throw new Error();
    aloud = new Audio(URL.createObjectURL(await r.blob())); aloud._btn = btn; btn.textContent = "⏸";
    aloud.onended = () => { btn.textContent = "🔊"; }; await aloud.play();
  } catch { btn.textContent = "🔊"; }
}

// --- saved chats ---
let CUR = null;
function whenStr(ts) {
  const d = new Date(ts * 1000), now = new Date(), day = 864e5;
  const d0 = new Date(d.getFullYear(), d.getMonth(), d.getDate()), n0 = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const diff = Math.round((n0 - d0) / day);
  if (diff <= 0) return "Today";
  if (diff === 1) return "Yesterday";
  if (diff < 7) return d.toLocaleDateString("en-GB", { weekday: "long" });
  return String(d.getDate()).padStart(2, "0") + "/" + String(d.getMonth() + 1).padStart(2, "0") + "/" + d.getFullYear();
}
const WAVE = '<svg viewBox="0 0 24 24" aria-label="voice chat"><path d="M3 10h2v4H3zm4-3h2v10H7zm4-4h2v18h-2zm4 4h2v10h-2zm4 3h2v4h-2z"/></svg>';
let chatQ = "", chatQT = 0, menuChat = null;
let SPACE = "";
function setSpace(sp) { SPACE = sp; document.documentElement.classList.toggle("asst", sp === "assistant"); $("#segChats").classList.toggle("on", !sp); $("#segAsst").classList.toggle("on", !!sp); }
$("#segChats").onclick = () => { if (SPACE) { setSpace(""); newChat(true); } };
$("#segAsst").onclick = () => { if (!SPACE) { setSpace("assistant"); newChat(true); } };
async function loadChats() {
  let d; try { d = await api("/api/chats?space=" + SPACE + (chatQ ? "&q=" + encodeURIComponent(chatQ) : "")); } catch { return; }
  if (!CUR && d.current && d.chats.some(c => c.id === d.current)) CUR = d.current;
  const ul = $("#chatList"); ul.innerHTML = "";
  if (!d.chats.length) { ul.innerHTML = '<li class="cempty"></li>'; ul.firstChild.textContent = chatQ ? "No chats match “" + chatQ + "”" : (SPACE ? "No Assistant chats yet" : "No saved chats yet"); return; }
  d.chats.forEach(c => {
    const li = document.createElement("li"); li.className = "chat" + (c.id === CUR ? " cur" : ""); li.dataset.id = c.id;
    li.innerHTML = '<span class="ct"></span><span class="cw">' + (c.voice ? WAVE : "") + '<span></span></span>';
    li.querySelector(".ct").textContent = c.title; li.querySelector(".cw span").textContent = whenStr(c.updated);
    let timer = 0, long = false, sx = 0, sy = 0;
    li.addEventListener("pointerdown", ev => { long = false; sx = ev.clientX; sy = ev.clientY; timer = setTimeout(() => { long = true; navigator.vibrate?.(15); chatMenu(c); }, 520); });
    li.addEventListener("pointermove", ev => { if (Math.abs(ev.clientX - sx) > 10 || Math.abs(ev.clientY - sy) > 10) clearTimeout(timer); if (sx - ev.clientX > 60 && Math.abs(ev.clientY - sy) < 25) { clearTimeout(timer); long = true; chatMenu(c); sx = 1e9; } });
    ["pointerup", "pointercancel", "pointerleave"].forEach(t => li.addEventListener(t, () => clearTimeout(timer)));
    li.addEventListener("contextmenu", ev => { ev.preventDefault(); clearTimeout(timer); if (!long) { long = true; chatMenu(c); } });
    li.onclick = () => { if (long) { long = false; return; } openChat(c.id); };
    ul.appendChild(li);
  });
}
function chatMenu(c) { menuChat = c; $("#chatMenuTitle").textContent = c.title; $("#chatMenu").hidden = false; }
const closeChatMenu = () => { $("#chatMenu").hidden = true; menuChat = null; };
$("#cmCancel").onclick = closeChatMenu;
$("#cmRename").onclick = async () => {
  const c = menuChat; closeChatMenu(); if (!c) return;
  const t = prompt("Rename chat", c.title); if (!t || !t.trim()) return;
  await api(`/api/chats/${c.id}/rename`, { json: { title: t.trim() } }).catch(e => alert(e.message)); loadChats();
};
$("#cmDelete").onclick = async () => {
  const c = menuChat; closeChatMenu(); if (!c || !confirm("Delete “" + c.title + "”? This can't be undone.")) return;
  await api(`/api/chats/${c.id}/delete`, { json: {} }).catch(e => alert(e.message));
  if (c.id === CUR) { CUR = null; msgs.innerHTML = ""; emptyState(); }
  loadChats();
};
$("#chatSearch").addEventListener("input", e => { clearTimeout(chatQT); chatQT = setTimeout(() => { chatQ = e.target.value.trim(); loadChats(); }, 180); });
// account dropdown
$("#acctBtn").onclick = ev => { ev.stopPropagation(); $("#acctMenu").hidden = !$("#acctMenu").hidden; };
document.addEventListener("click", ev => { if (!$("#acctMenu").hidden && !ev.target.closest("#acctMenu")) $("#acctMenu").hidden = true; });
$("#acctSettings").onclick = () => { $("#acctMenu").hidden = true; openSettings(); };
$("#acctReminders").onclick = () => { $("#acctMenu").hidden = true; $("#remBtn").click(); };
$("#acctLogout").onclick = async () => { $("#acctMenu").hidden = true; drawer(false); await api("/api/logout", { json: {} }).catch(() => {}); showLogin(); };
function renderHistory(h) {
  msgs.innerHTML = ""; let day = "", lastUser = null; CUR = h.cid || null;
  h.messages.forEach(m => { const d = new Date(m.ts * 1000).toDateString(); if (d !== day) { day = d; const e = document.createElement("div"); e.className = "day"; e.textContent = d === new Date().toDateString() ? "Today" : d; msgs.appendChild(e); } add(m.role, m.text, { ts: m.ts, prompt: m.role === "bot" ? lastUser : null }); if (m.role === "user") lastUser = m.text; });
  if (!h.messages.length) emptyState();
  scroll();
}
async function openChat(id) {
  drawer(false); if (PRIVATE) setPrivate(false);
  try { renderHistory(await api(`/api/chats/${id}/open`, { json: {} })); } catch (e) { return add("bot", "⚠️ " + e.message); }
  loadChats();
}
async function newChat(keepDrawer) {
  if (PRIVATE) setPrivate(false);
  if (keepDrawer !== true) drawer(false);
  try { await api("/api/chats/new", { json: {} }); } catch (e) { return add("bot", "⚠️ " + e.message); }
  CUR = null; msgs.innerHTML = ""; emptyState(); loadChats();
}
let PRIVATE = false; window.__INC = `<svg viewBox="0 0 24 24"><path d="M7.5 4.5 6 10H3v1.6h18V10h-3l-1.5-5.5c-.2-.7-.9-1-1.5-.8L12 4.8l-3-1.1c-.6-.2-1.3.1-1.5.8zM7 13a3.5 3.5 0 1 0 3.4 4.3c.5-.3 1-.4 1.6-.4s1.1.1 1.6.4A3.5 3.5 0 1 0 17 13a3.5 3.5 0 0 0-3.2 2.1 5 5 0 0 0-3.6 0A3.5 3.5 0 0 0 7 13zm0 1.8a1.7 1.7 0 1 1 0 3.4 1.7 1.7 0 0 1 0-3.4zm10 0a1.7 1.7 0 1 1 0 3.4 1.7 1.7 0 0 1 0-3.4z"/></svg>`;
function privClear(keep) { return fetch("/api/private/clear", { method: "POST", credentials: "same-origin", keepalive: !!keep, headers: { "X-KairoAI": "1", "Content-Type": "application/json" }, body: "{}" }).catch(() => {}); }
function setPrivate(on) {
  PRIVATE = on; privClear(); document.documentElement.classList.toggle("private", on);
  $("#privBtn").classList.toggle("on", on); $("#privBtn").setAttribute("aria-pressed", on);
  CUR = null; msgs.innerHTML = ""; emptyState();
}
$("#privBtn").onclick = async () => { if (PRIVATE) { await newChat(); } else { drawer(false); setPrivate(true); } toast(PRIVATE ? "Private Chat on" : "Private Chat off"); };
addEventListener("pagehide", () => { if (PRIVATE) privClear(true); });
$("#newChat2").onclick = () => newChat();
function emptyState() {
  const e = document.createElement("div"); e.id = "empty"; e.className = "empty-state";
  const nm = ME.owner ? "Owner" : (ME.name || "");
  if (PRIVATE) { e.classList.add("priv-empty"); e.innerHTML = `<span class="priv-ico">${window.__INC}</span><h2>Private Chat</h2><p>This chat won't appear in history and will be fully erased</p>`; msgs.appendChild(e); return; }
  e.classList.add("bg-logo"); e.innerHTML = '<span class="bglogo" aria-label="KairoAI"></span>';
  msgs.appendChild(e);
}
$("#voiceOn").onchange = e => save({ voice: e.target.checked });
$("#modelTask").onchange = e => $("#modelName").value = S.models[e.target.value];
$("#modelSave").onclick = () => save({ model_task: $("#modelTask").value, model: $("#modelName").value.trim() });
$("#cap").onchange = e => save({ cap: parseInt(e.target.value || "0", 10) });
$("#accessMode").onchange = e => save({ access_mode: e.target.value });
$("#userCap").onchange = e => save({ user_cap: parseInt(e.target.value || "0", 10) });
$("#globalCap").onchange = e => save({ global_cap: parseInt(e.target.value || "0", 10) });
$("#factAdd").onclick = () => { const v = $("#factIn").value.trim(); if (v) { $("#factIn").value = ""; save({ remember: v }); } };
$("#logout").onclick = async () => { await api("/api/logout", { json: {} }).catch(() => {}); closeSheets(); showLogin(); };

// --- auth & boot ---
function showLogin() { $("#app").hidden = true; $("#login").hidden = false; $("#pw").focus(); }
let ME = {};
async function showApp() {
  ME = await api("/api/me");
  if (ME.locked) { showLock(); return; }
  document.body.classList.toggle("is-owner", !!ME.owner);
  const nm = ME.name || "You"; $("#acctName").textContent = nm; $("#avatar").textContent = nm.trim().charAt(0).toUpperCase() || "K";
  $("#status").innerHTML = ME.mock ? 'online <span class="demo-badge">KairoAI demo</span>' : "online";
  $("#login").hidden = true; $("#app").hidden = false; msgs.innerHTML = "";
  let h = await api("/api/history");
  // every fresh app open starts on a new chat (old chats stay in the drawer); reloads in the same session keep the current one
  if (!sessionStorage.getItem("kOpened") && !/[?&]chat=\d/.test(location.search) && h.messages.length) {
    try { await api("/api/chats/new", { json: {} }); CUR = null; h = await api("/api/history"); } catch {}
  }
  sessionStorage.setItem("kOpened", "1");
  renderHistory(h); loadChats(); loadMode();
  if (ME.status === "pending") add("bot", "Thanks for signing up! Your account is waiting for approval.");
  sync(); loadSettings().catch(() => {});
  if (location.hash === "#admin" && ME.owner) openAdmin();
  loadAppearance(); presence(); pushState().catch(() => {}); lockState();
  { const m = /[?&]chat=(\d+)/.exec(location.search); if (m) openChat(+m[1]); }
}
let signupMode = false;
$("#modeToggle").onclick = () => {
  signupMode = !signupMode;
  $("#loginGo").textContent = signupMode ? "Create account" : "Sign in";
  $("#loginSub").textContent = signupMode ? "Create your free KairoAI account" : "Sign in to KairoAI";
  $("#modeToggle").textContent = signupMode ? "Already have an account? Sign in" : "New here? Create an account";
  $("#inv").hidden = $("#em").hidden = $("#pw2").hidden = !signupMode; $("#em").required = $("#pw2").required = signupMode; pwCheck();
  $("#pw").placeholder = signupMode ? "Password (8+ characters)" : "Password"; $("#pw").autocomplete = signupMode ? "new-password" : "current-password"; $("#loginErr").textContent = "";
};
function pwCheck() {
  const a = $("#pw").value, b = $("#pw2").value, h = $("#pwHint");
  if (!signupMode || (!b && a.length >= 8) || (!a && !b)) { h.hidden = true; $("#pw2").classList.remove("bad", "good"); return true; }
  const msg = a.length < 8 ? "Password needs at least 8 characters" : !b ? "" : a !== b ? "Passwords don't match" : "Passwords match ✓";
  h.hidden = !msg; h.textContent = msg; h.classList.toggle("ok", a.length >= 8 && a === b);
  $("#pw2").classList.toggle("bad", !!b && a !== b); $("#pw2").classList.toggle("good", !!b && a === b);
  return a.length >= 8 && a === b;
}
$("#pw").oninput = $("#pw2").oninput = pwCheck;
let codeEmail = "", cdT = 0;
function cooldown(sec) {
  const btn = $("#codeResend"); clearInterval(cdT); let n = sec;
  const tick = () => { btn.disabled = n > 0; btn.textContent = n > 0 ? `Resend code in ${n}s` : "Resend code"; n--; if (n < -1) clearInterval(cdT); };
  tick(); cdT = setInterval(tick, 1000);
}
function showCode(email) { codeEmail = email; $("#codeTo").textContent = email; $("#loginForm").hidden = true; $("#codeForm").hidden = false; $("#codeErr").textContent = ""; $("#code").value = ""; cooldown(60); setTimeout(() => $("#code").focus(), 50); }
$("#codeBack").onclick = () => { $("#codeForm").hidden = true; $("#loginForm").hidden = false; };
$("#code").oninput = e => { e.target.value = e.target.value.replace(/\D/g, "").slice(0, 6); if (e.target.value.length === 6) $("#codeForm").requestSubmit(); };
$("#codeForm").onsubmit = async e => {
  e.preventDefault(); $("#codeErr").textContent = ""; const btn = $("#codeGo"); btn.disabled = true;
  try { await api("/api/signup/verify", { json: { email: codeEmail, code: $("#code").value } }); $("#pw").value = $("#pw2").value = ""; $("#codeForm").hidden = true; $("#loginForm").hidden = false; await showApp(); }
  catch (err) { $("#codeErr").textContent = err.message; $("#code").select(); }
  finally { btn.disabled = false; }
};
$("#codeResend").onclick = async () => {
  $("#codeErr").textContent = "";
  try { await api("/api/signup/resend", { json: { email: codeEmail } }); toast("New code sent"); cooldown(60); }
  catch (err) { $("#codeErr").textContent = err.message; const m = /Wait (\d+)s/.exec(err.message); if (m) cooldown(+m[1]); }
};
$("#loginForm").onsubmit = async e => {
  e.preventDefault(); $("#loginErr").textContent = "";
  if (signupMode) {
    const em = $("#em").value.trim().toLowerCase();
    if (!/^[^\s@]+@(gmail|googlemail)\.com$/.test(em)) { $("#loginErr").textContent = "Enter a valid Gmail address (name@gmail.com)."; return; }
    if (!pwCheck()) { $("#loginErr").textContent = $("#pw").value.length < 8 ? "Password must be at least 8 characters." : "Passwords don't match."; return; }
    const btn = $("#loginGo"); btn.disabled = true;
    try { await api("/api/signup", { json: { username: $("#un").value.trim(), email: em, password: $("#pw").value, confirm: $("#pw2").value, invite: $("#inv").value.trim() } }); showCode(em); }
    catch (err) { $("#loginErr").textContent = err.message; }
    finally { btn.disabled = false; }
    return;
  }
  const body = { username: $("#un").value.trim(), password: $("#pw").value };
  try { await api("/api/login", { json: body }); $("#pw").value = ""; await showApp(); }
  catch (err) { $("#loginErr").textContent = err.message; }
};
(async () => {
  try { await api("/api/me"); await showApp(); } catch (e) { if ($("#login").hidden) showLogin(); }
  const s = $("#splash"); s.style.opacity = 0; setTimeout(() => s.remove(), 300);
})();
if ("serviceWorker" in navigator) {
  const hadCtl = !!navigator.serviceWorker.controller;
  navigator.serviceWorker.register("/sw.js").then(reg => { setInterval(() => reg.update().catch(() => {}), 30 * 60e3); document.addEventListener("visibilitychange", () => { if (!document.hidden) reg.update().catch(() => {}); }); }).catch(() => {});
  navigator.serviceWorker.addEventListener("controllerchange", () => { if (!hadCtl) return; const b = $("#updBar"); if (b) b.hidden = false; });
}

// --- Apps / Connections ---
let APPS = null;
async function loadApps() {
  APPS = await api("/api/apps"); const g = $("#appGrid"); g.innerHTML = "";
  APPS.apps.forEach(x => {
    const b = document.createElement("button"); b.className = "app" + (x.connected ? " on" : "");
    b.innerHTML = '<span class="dot"></span><span class="tile"></span><span class="n"></span><small></small>';
    b.querySelector(".tile").textContent = x.glyph; b.querySelector(".n").textContent = x.name;
    b.querySelector("small").textContent = x.auth === "native" ? "Built in" : x.connected ? "Connected" : "Connect";
    b.onclick = () => openApp(x.id); g.appendChild(b);
  });
  const add = document.createElement("button"); add.className = "app add";
  add.innerHTML = '<span class="dot" style="opacity:0"></span><span class="tile">+</span><span class="n">MCP server</span><small>Add any</small>';
  add.onclick = () => openApp("__mcp"); g.appendChild(add);
}
function field(key, label, secret, value = "") {
  const w = document.createElement("div"); w.innerHTML = '<label></label><input>';
  w.querySelector("label").textContent = label; const i = w.querySelector("input"); i.name = key; i.type = secret ? "password" : "text"; i.value = value; i.autocomplete = "off"; i.spellcheck = false;
  return w;
}
function submitBtn(text, fn) { const b = document.createElement("button"); b.type = "submit"; b.textContent = text; $("#appForm").onsubmit = async e => { e.preventDefault(); b.disabled = true; try { await fn(Object.fromEntries(new FormData($("#appForm")))); } finally { b.disabled = false; } }; return b; }
function note(msg, err) { let p = $("#appNote"); if (!p) { p = document.createElement("p"); p.id = "appNote"; p.className = "small"; $("#appForm").after(p); } p.textContent = msg; p.style.color = err ? "var(--danger)" : "var(--accent)"; }
async function openApp(id) {
  $("#appsSheet").hidden = true; $("#appSheet").hidden = false; $("#appNote")?.remove();
  const f = $("#appForm"); f.innerHTML = ""; $("#appTools").hidden = true; $("#appDisconnect").hidden = true;
  if (id === "__mcp") {
    $("#appGlyph").textContent = "+"; $("#appName").textContent = "Add MCP server"; $("#appState").textContent = "Remote MCP (streamable HTTP)";
    $("#appHelp").textContent = "Paste the server URL and its access token. KairoAI discovers its tools; read-only tools are switched on, others stay off until you enable them, and always ask for confirmation.";
    f.append(field("name", "Name", false), field("url", "Server URL (https://…)", false), field("token", "Access token (optional)", true));
    f.append(submitBtn("Discover tools", async v => { try { const r = await api("/api/apps/mcp", { json: v }); note(r.message); await loadApps(); const m = APPS.apps.find(a => a.name === v.name) || APPS.apps[APPS.apps.length - 1]; openApp(m.id); note(r.message); } catch (e) { note(e.message, true); } }));
    return;
  }
  const x = APPS.apps.find(a => a.id === id);
  $("#appGlyph").textContent = x.glyph; $("#appName").textContent = x.name;
  $("#appState").textContent = x.auth === "native" ? "Built in · always on" : x.connected ? "Connected" : "Not connected";
  $("#appHelp").textContent = x.help || x.desc;
  if (!x.connected && x.auth === "keys") {
    x.fields.forEach(fl => f.append(field(fl.key, fl.label, fl.secret)));
    f.append(submitBtn("Connect", async v => { try { const r = await api(`/api/apps/${id}/connect`, { json: { fields: v } }); await loadApps(); await openApp(id); note(r.message); } catch (e) { note(e.message, true); } }));
  }
  if (!x.connected && x.auth === "oauth_google") {
    const red = document.createElement("div"); red.innerHTML = '<label>Redirect URL to add in Google Cloud</label><div class="code"></div>';
    red.querySelector(".code").textContent = APPS.redirect || "Not set yet – needs a domain (OAUTH_REDIRECT_BASE in .env)"; f.append(red);
    if (!x.client_saved) {
      f.append(field("client_id", "OAuth client ID", false), field("client_secret", "OAuth client secret", true));
      f.append(submitBtn("Save client", async v => { try { const r = await api("/api/apps/google/client", { json: v }); await loadApps(); await openApp(id); note(r.message); } catch (e) { note(e.message, true); } }));
    } else {
      f.append(submitBtn("Sign in with Google", async () => { try { const r = await api("/api/apps/google/start", { json: {} }); location.href = r.url; } catch (e) { note(e.message, true); } }));
    }
  }
  if (x.connected && x.tools.length) {
    $("#appTools").hidden = false; const ul = $("#toolList"); ul.innerHTML = "";
    x.tools.forEach(t => {
      const li = document.createElement("li");
      li.innerHTML = '<span><b></b><span class="badge"></span><span class="td"></span></span><label class="switch"><input type="checkbox"><i></i></label>';
      li.querySelector("b").textContent = t.name.replace(/_/g, " "); const bd = li.querySelector(".badge"); bd.textContent = t.write ? "asks first" : "read"; if (t.write) bd.classList.add("w");
      li.querySelector(".td").textContent = t.desc; const cb = li.querySelector("input"); cb.checked = t.enabled;
      cb.disabled = x.auth === "native";
      cb.onchange = async () => { try { await api(`/api/apps/${id}/tool`, { json: { tool: t.name, enabled: cb.checked } }); await loadApps(); } catch (e) { cb.checked = !cb.checked; note(e.message, true); } };
      ul.appendChild(li);
    });
  }
  if (x.connected && x.auth !== "native") {
    $("#appDisconnect").hidden = false;
    $("#appDisconnect").onclick = async () => { if (!confirm(`Disconnect ${x.name}? Its saved token will be deleted.`)) return; try { const r = await api(`/api/apps/${id}/disconnect`, { json: {} }); await loadApps(); await openApp(id); note(r.message); } catch (e) { note(e.message, true); } };
  }
}
async function openApps() { drawer(false); closeSheets(); openSheet("#appsSheet"); await loadApps(); }
$("#appsBtn").onclick = openApps;
$("#appBack").onclick = () => { $("#appSheet").hidden = true; $("#appsSheet").hidden = false; };
if (new URLSearchParams(location.search).get("apps")) {
  const st = new URLSearchParams(location.search).get("apps"); history.replaceState(null, "", "/");
  setTimeout(async () => { try { await openApps(); if (st === "google") await openApp("google"); if (st === "error") alert("Google sign-in failed or expired. Please try again."); } catch (e) {} }, 800);
}

// --- knowledge base ---
const KIND = { web: "🔗", youtube: "▶️", file: "📄" };
async function loadKB() {
  const k = await api("/api/kb");
  $("#accOn").checked = k.accuracy; $("#kbEngine").textContent = "· " + k.engine;
  const ul = $("#kbList"); ul.innerHTML = "";
  if (!k.docs.length) ul.innerHTML = "<li class='muted'><span>No sources yet – add a link or a file above.</span></li>";
  k.docs.forEach(d => {
    const li = document.createElement("li"); li.innerHTML = "<span><b></b><br><small class='muted'></small></span>";
    li.querySelector("b").textContent = `${KIND[d.kind] || "📄"} ${d.title}`;
    li.querySelector("small").textContent = `${d.shared ? "shared · " : ""}${d.chunks} passages${d.source ? " · " + d.source.replace(/^https?:\/\//, "").slice(0, 48) : ""}`;
    if (!d.shared || k.owner) { const b = document.createElement("button"); b.setAttribute("aria-label", "Forget"); b.textContent = "✕";
      b.onclick = async () => { if (confirm(`Forget “${d.title}”?`)) { await api("/api/kb/forget", { json: { id: d.id, shared: d.shared } }); loadKB(); } }; li.appendChild(b); }
    ul.appendChild(li);
  });
  const rl = $("#ruleList"); rl.innerHTML = "";
  if (!k.rules.length) rl.innerHTML = "<li class='muted'><span>No rules yet</span></li>";
  k.rules.forEach((r, i) => { const li = document.createElement("li"); li.innerHTML = "<span></span><button aria-label='Delete'>✕</button>"; li.firstChild.textContent = r;
    li.lastChild.onclick = async () => { await api("/api/kb/rules", { json: { delete: i + 1 } }); loadKB(); }; rl.appendChild(li); });
}
const kbMsg = (r) => { $("#kbMsg").textContent = (r.replies || []).map(x => x.text).join(" ").replace(/[*_]/g, ""); };
async function openKB() { drawer(false); closeSheets(); openSheet("#kbSheet"); await loadKB(); }
$("#kbBtn").onclick = openKB; $("#kbOpen").onclick = openKB;
$("#accOn").onchange = async e => { await api("/api/kb/accuracy", { json: { on: e.target.checked } }); };
$("#kbLearn").onclick = async () => {
  const url = $("#kbUrl").value.trim(); if (!url) return;
  $("#kbMsg").textContent = "Learning… (sites can take a minute)"; $("#kbLearn").disabled = true;
  try { kbMsg(await api("/api/kb/url", { json: { url, site: $("#kbSite").checked, shared: $("#kbShared").checked } })); $("#kbUrl").value = ""; }
  catch (e) { $("#kbMsg").textContent = "⚠️ " + e.message; }
  $("#kbLearn").disabled = false; loadKB();
};
$("#kbFileBtn").onclick = () => $("#kbFile").click();
$("#kbFile").onchange = async e => {
  const f = e.target.files[0]; e.target.value = ""; if (!f) return;
  $("#kbMsg").textContent = "Reading " + f.name + "…";
  const fd = new FormData(); fd.append("file", f, f.name); fd.append("shared", $("#kbShared").checked ? "1" : "");
  try { kbMsg(await api("/api/kb/upload", { method: "POST", body: fd })); } catch (err) { $("#kbMsg").textContent = "⚠️ " + err.message; }
  loadKB();
};
$("#ruleAdd").onclick = async () => { const v = $("#ruleIn").value.trim(); if (!v) return; $("#ruleIn").value = ""; await api("/api/kb/rules", { json: { add: v } }); loadKB(); };

// --- Grok-style live "Thinking / Searching" panel + source chips ---
const fav = d => d && d.includes(".") ? `/api/favicon/${encodeURIComponent(d)}` : "";
function favImg(s) {
  const i = document.createElement("img"); i.className = "fav"; i.alt = ""; i.loading = "lazy";
  if (s.url) { i.src = fav(s.domain); i.onerror = () => { i.replaceWith(letterFav(s)); }; return i; }
  return letterFav(s);
}
function letterFav(s) { const b = document.createElement("span"); b.className = "fav letter"; b.textContent = s.url ? (s.domain || "?")[0].toUpperCase() : "📚"; return b; }
function fmtS(x) { return x < 10 ? x.toFixed(1).replace(/\.0$/, "") + "s" : Math.round(x) + "s"; }
function tracePanel() {
  const el = document.createElement("div"); el.className = "trace live open";
  el.innerHTML = '<button class="trace-head" type="button"><span class="spin"></span><span class="tlabel">Thinking</span><span class="favs"></span><span class="ttime">0s</span><svg class="chev" viewBox="0 0 24 24"><path d="M7 10l5 5 5-5z"/></svg></button><ol class="steps"></ol>';
  el.querySelector(".trace-head").onclick = () => el.classList.toggle("open");
  const t0 = performance.now(); let last = "", srcN = 0, done = false;
  const tick = setInterval(() => { if (!done) el.querySelector(".ttime").textContent = fmtS((performance.now() - t0) / 1000); }, 200);
  return {
    el,
    update(ev) {
      if (ev.text && ev.text !== last) {
        last = ev.text; const li = document.createElement("li"); li.textContent = ev.text.replace(/…$/, "");
        const steps = el.querySelector(".steps"); steps.querySelectorAll("li.cur").forEach(x => x.classList.remove("cur")); li.className = "cur"; steps.appendChild(li);
        el.querySelector(".tlabel").textContent = /search|read|check|get|look/i.test(ev.text) ? "Searching" : "Thinking";
      }
      const src = ev.sources || [];
      if (src.length > srcN) {
        const f = el.querySelector(".favs");
        src.slice(srcN).forEach(s => { if (f.children.length < 6) f.appendChild(favImg(s)); });
        srcN = src.length;
      }
    },
    finish(ev) {
      done = true; clearInterval(tick); el.classList.remove("live", "open");
      const n = (ev.sources || []).length, secs = fmtS(ev.elapsed || (performance.now() - t0) / 1000);
      el.querySelector(".tlabel").textContent = n ? `Searched ${n} source${n > 1 ? "s" : ""}` : "Thought";
      el.querySelector(".ttime").textContent = "· " + secs;
      el.querySelectorAll("li.cur").forEach(x => x.classList.remove("cur"));
      if (!el.querySelector(".steps li")) el.classList.add("empty");
      return el;
    }
  };
}
function sourceChips(src) {
  const row = document.createElement("button"); row.type = "button"; row.className = "srcchips";
  const icons = document.createElement("span"); icons.className = "favs"; src.slice(0, 4).forEach(s => icons.appendChild(favImg(s)));
  const lab = document.createElement("span"); lab.textContent = `${src.length} source${src.length > 1 ? "s" : ""}`;
  row.append(icons, lab); row.onclick = () => openSources(src); return row;
}
function openSources(src) {
  const ul = $("#srcList"); ul.innerHTML = "";
  src.forEach((s, i) => {
    const li = document.createElement("li"); const a = document.createElement(s.url ? "a" : "div"); a.className = "srcitem";
    if (s.url) { a.href = s.url; a.target = "_blank"; a.rel = "noopener noreferrer"; }
    const t = document.createElement("div"); t.className = "st"; t.textContent = s.title || s.domain;
    const m = document.createElement("div"); m.className = "sm"; m.append(favImg(s), document.createTextNode(` ${s.domain} · fetched ${s.fetched}`));
    a.append(t, m); li.appendChild(a); ul.appendChild(li);
  });
  closeSheets(); openSheet("#srcSheet");
}
async function streamChat(text) {
  typing(false); $("#empty")?.remove();
  const row = document.createElement("div"); row.className = "row-msg bot pending"; row.id = "typing";
  const mk = document.createElement("span"); mk.className = "mark"; const box = document.createElement("div"); box.className = "msg";
  const tp = tracePanel(); box.appendChild(tp.el); row.append(mk, box); msgs.appendChild(row); scroll();
  $("#status").textContent = "searching…";
  let final = null;
  const ac = new AbortController(); let idle = null;
  const arm = () => { clearTimeout(idle); idle = setTimeout(() => ac.abort(), 30000); };   // server pings every 5s; 30s of silence = dead
  const hard = setTimeout(() => ac.abort(), 120000);
  try {
    arm();
    const r = await fetch("/api/chat/stream", { method: "POST", credentials: "same-origin", signal: ac.signal, headers: { "X-KairoAI": "1", "Content-Type": "application/json" }, body: JSON.stringify(PRIVATE ? { text, private: true, think: THINK, space: SPACE } : { text, cid: CUR, think: THINK, space: SPACE }) }); if (THINK) { THINK = false; showThink(); }
    if (r.status === 401) { showLogin(); throw new Error("login required"); }
    if (!r.ok || !r.body) { const d = await r.json().catch(() => ({})); throw new Error(d.detail || d.error || friendlyHttp(r.status)); }
    const rd = r.body.getReader(), dec = new TextDecoder(); let buf = "";
    for (;;) {
      const { value, done } = await rd.read(); if (done) break; arm();
      buf += dec.decode(value, { stream: true }); let i;
      while ((i = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, i).trim(); buf = buf.slice(i + 1); if (!line) continue;
        const ev = JSON.parse(line);
        if (ev.type === "status") { tp.update(ev); scroll(); }
        else if (ev.type === "error") throw new Error(ev.error);
        else if (ev.type === "done") final = ev;
      }
    }
    if (!final) throw new Error("connection closed");
  } catch (e) { clearTimeout(idle); clearTimeout(hard); row.remove(); typing(false); return add("bot", "⚠️ " + friendlyErr(e)); }
  clearTimeout(idle); clearTimeout(hard);
  row.remove(); typing(false);
  if (!PRIVATE && final.cid && final.cid !== CUR) { CUR = final.cid; } if (!PRIVATE) loadChats();
  const trace = tp.finish(final), src = final.sources || [];
  const showTrace = src.length || trace.querySelectorAll(".steps li").length > 1;
  const reps = final.replies.length ? final.replies : [{ text: "" }];
  let lastText = -1; reps.forEach((r, i) => { if (r.text) lastText = i; });
  reps.forEach((r, i) => add("bot", r.text, { audio: r.audio, buttons: r.buttons, files: r.files, autoplay: !!r.audio,
    trace: i === 0 && showTrace ? trace : null, sources: i === (lastText < 0 ? 0 : lastText) ? src : null,
    prompt: i === lastText ? text : null, elapsed: i === lastText ? final.elapsed : null, followups: i === lastText ? r.followups : null }));
}


// ================= hands-free voice mode =================
{ const h = document.getElementById("hdVoice"); if (h) { h.checked = localStorage.vHD !== "off"; h.onchange = () => { localStorage.vHD = h.checked ? "on" : "off"; }; } }
const VM = (() => {
  const scr = $("#voiceScreen"), SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  let spkOn = localStorage.vSpk !== "off", on = false, muted = false, phase = "idle", recog = null, mrec = null, stream = null, actx = null, raf = 0;
  let player = new Audio(), queue = [], speakId = 0, turnAC = null, langPref = localStorage.vLang || "auto", lastLang = "en";
  player.setAttribute("playsinline", "");
  let useBrowser = !!SR && localStorage.vEngine !== "server" && localStorage.vSRbroken !== "1";
  const HD = () => localStorage.vHD !== "off", SS = window.speechSynthesis;
  let dvVoice = null;
  function pickVoice() {
    const vs = (SS && SS.getVoices()) || [], ok = v => /^en[-_](US|GB)/i.test(v.lang) && !/NG|Nigeria/i.test(v.lang + v.name);
    const pref = ["Ava (Premium)", "Ava (Enhanced)", "Zoe (Premium)", "Samantha (Enhanced)", "Evan (Enhanced)", "Serena (Premium)", "Daniel (Enhanced)", "Ava", "Samantha", "Allison", "Daniel", "Google US English"];
    for (const n of pref) { const v = vs.find(v => ok(v) && v.name.startsWith(n)); if (v) return dvVoice = v; }
    return dvVoice = vs.find(v => ok(v) && v.localService) || vs.find(ok) || null;
  }
  if (SS) { pickVoice(); SS.onvoiceschanged = pickVoice; }
  // speak one chunk on the device (instant, no network); resolves when finished or cancelled
  function devSay(text, id) {
    return new Promise(res => {
      if (!SS) return res();
      const u = new SpeechSynthesisUtterance(text); if (!dvVoice) pickVoice(); if (dvVoice) { u.voice = dvVoice; u.lang = dvVoice.lang; } else u.lang = "en-US";
      if (lastLang === "fr") { const f = SS.getVoices().find(v => /^fr/i.test(v.lang)); if (f) { u.voice = f; u.lang = f.lang; } }
      u.rate = 1.05; let done = false; const fin = () => { if (!done) { done = true; clearInterval(w); res(); } };
      u.onend = u.onerror = fin; const w = setInterval(() => { if (id !== speakId || (!SS.speaking && !SS.pending)) fin(); }, 250);
      SS.speak(u);
    });
  }
  const setState = (p, label) => { phase = p; scr.className = p; $("#vState").textContent = label; };
  const langCode = () => langPref === "fr" ? "fr-FR" : langPref === "en" ? "en-US" : (lastLang === "fr" || /^fr/i.test(navigator.language) ? "fr-FR" : "en-US");
  function showLang() { $("#vLang").textContent = { auto: "🌐 Auto", en: "🇬🇧 English", fr: "🇫🇷 Français" }[langPref]; }
  $("#vLang").onclick = () => { langPref = { auto: "en", en: "fr", fr: "auto" }[langPref]; localStorage.vLang = langPref; showLang(); if (phase === "listening") { stopListening(); listen(); } };

  function micError(e) {
    const n = e && (e.name || e.error);
    if (n === "NotAllowedError" || n === "not-allowed" || n === "service-not-allowed" || n === "SecurityError")
      return "Microphone is blocked. Allow mic access for this site in your browser settings, then tap the orb.";
    if (n === "NotFoundError" || n === "audio-capture") return "No microphone found on this device.";
    if (!window.isSecureContext) return "Voice needs a secure (https) link.";
    return "Microphone problem: " + (e && (e.message || e.error) || e);
  }
  function fail(msg) { stopListening(); setState("idle", "⚠️ " + msg.replace(/^⚠️\s*/, "")); }

  // ---------- listening ----------
  async function listen() {
    if (!on || muted) return;
    $("#vYou").textContent = ""; setState("listening", "Listening…");
    if (useBrowser) return listenBrowser();
    return listenServer();
  }
  function listenBrowser() {
    recog = new SR(); recog.lang = langCode(); recog.interimResults = true; recog.continuous = false; recog.maxAlternatives = 1;
    let final = "", got = false;
    recog.onresult = ev => {
      let interim = ""; final = "";
      for (const r of ev.results) (r.isFinal ? (final += r[0].transcript) : (interim += r[0].transcript));
      got = true; $("#vYou").textContent = (final + interim).trim();
      if (window.__vt0) window.__vt0.lastWord = performance.now();
      clearTimeout(silT); silT = setTimeout(() => { try { recog && recog.stop(); } catch {} }, 600);   // end of speech → send fast
    };
    let silT = 0;
    recog.onerror = ev => { clearTimeout(silT); if (ev.error === "no-speech" || ev.error === "aborted") return; const early = !got; got = "err";
      if (early && ev.error !== "not-allowed" || ev.error === "service-not-allowed" || ev.error === "network" || ev.error === "language-not-supported") { useBrowser = false; localStorage.vSRbroken = "1"; recog = null; return listenServer(); }
      fail(micError(ev)); };
    recog.onend = () => {
      recog = null; if (!on || got === "err" || phase !== "listening") return;
      const t = (final || $("#vYou").textContent).trim();
      if (t) turn(t, langPref === "auto" ? null : langPref); else listen();   // silence → keep listening
    };
    window.__vt0 = {};
    try { recog.start(); } catch (e) { useBrowser = false; recog = null; listenServer(); }
  }
  async function listenServer() {
    try { stream = stream || await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } }); }
    catch (e) { return fail(micError(e)); }
    const type = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4", "audio/webm"].find(t => window.MediaRecorder && MediaRecorder.isTypeSupported(t)) || "";
    const chunks = []; mrec = new MediaRecorder(stream, type ? { mimeType: type } : {});
    mrec.ondataavailable = e => e.data.size && chunks.push(e.data);
    // simple voice-activity detection: stop after ~0.7s of silence following speech (max 20s)
    actx = actx || new (window.AudioContext || window.webkitAudioContext)();
    const src = actx.createMediaStreamSource(stream), an = actx.createAnalyser(); an.fftSize = 1024; src.connect(an);
    const buf = new Uint8Array(an.fftSize); let spoke = false, quietSince = 0; const t0 = Date.now();
    const tick = () => {
      if (!mrec || mrec.state !== "recording") return;
      an.getByteTimeDomainData(buf); let sum = 0; for (const v of buf) sum += (v - 128) ** 2;
      const rms = Math.sqrt(sum / buf.length) / 128; scr.style.setProperty("--lvl", Math.min(1, rms * 6).toFixed(2));
      const now = Date.now();
      if (rms > 0.04) { spoke = true; quietSince = 0; $("#vState").textContent = "Listening… (I hear you)"; }
      else if (spoke) { quietSince = quietSince || now; if (now - quietSince > 700) return mrec.stop(); }
      if (now - t0 > 20000 || (!spoke && now - t0 > 12000)) return mrec.stop();
      raf = requestAnimationFrame(tick);
    };
    mrec.onstop = async () => {
      cancelAnimationFrame(raf); src.disconnect(); const r = mrec; mrec = null;
      if (!on || phase !== "listening") return;
      if (!spoke) return listen();
      const mime = (r.mimeType || "audio/webm").split(";")[0], blob = new Blob(chunks, { type: mime });
      setState("thinking", "Transcribing…");
      try {
        const fd = new FormData(); fd.append("file", new File([blob], "speech." + (mime.split("/")[1] || "webm"), { type: mime }));
        const res = await fetch("/api/voice/stt", { method: "POST", body: fd, credentials: "same-origin", headers: { "X-KairoAI": "1" } });
        const d = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(d.detail || friendlyHttp(res.status));
        if (!d.text) return listen();
        $("#vYou").textContent = d.text; turn(d.text, d.lang);
      } catch (e) { $("#vBot").textContent = "⚠️ " + friendlyErr(e); setTimeout(listen, 1500); }
    };
    mrec.start(250); tick();
  }
  function stopListening() {
    if (recog) { try { recog.abort(); } catch {} recog = null; }
    if (mrec && mrec.state === "recording") { try { mrec.stop(); } catch {} }
    cancelAnimationFrame(raf);
  }

  // ---------- one turn: text → KairoAI → speech ----------
  async function turn(text, lang, typed) {
    if (lang) lastLang = lang; else lastLang = /\b(je|vous|est|c'est|bonjour|merci|pourquoi|comment|les|une)\b/i.test(text) ? "fr" : lastLang;
    stopListening(); hush(); setState("thinking", "Thinking…"); window.__vt = { t0: performance.now() };
    add("user", typed ? text : "🎙 " + text);
    turnAC = new AbortController(); const ac = turnAC; let final = null, streamed = 0; const sid = ++speakId;
    bargeWatch(true);
    const kill = setTimeout(() => ac.abort(), 75000);
    try {
      const r = await fetch("/api/chat/stream", { method: "POST", credentials: "same-origin", signal: ac.signal, headers: { "X-KairoAI": "1", "Content-Type": "application/json" }, body: JSON.stringify(PRIVATE ? { text, voice: true, private: true, space: SPACE } : { text, voice: true, cid: CUR, space: SPACE }) });
      if (r.status === 401) { stop(); showLogin(); return; }
      if (!r.ok || !r.body) { const d = await r.json().catch(() => ({})); throw new Error(d.detail || d.error || friendlyHttp(r.status)); }
      const rd = r.body.getReader(), dec = new TextDecoder(); let buf = "";
      for (;;) {
        const { value, done } = await rd.read(); if (done) break;
        buf += dec.decode(value, { stream: true }); let i;
        while ((i = buf.indexOf("\n")) >= 0) {
          const line = buf.slice(0, i).trim(); buf = buf.slice(i + 1); if (!line) continue;
          const ev = JSON.parse(line);
          if (ev.type === "status" && ev.text) $("#vState").textContent = ev.text.replace(/…$/, "") + "…";
          else if (ev.type === "error") throw new Error(ev.error);
          else if (ev.type === "sentence" && ev.text && ac === turnAC) { if (!streamed) window.__vt.firstSentence = performance.now() - window.__vt.t0; streamed++; if (spkOn) say(ev.text, sid); }
          else if (ev.type === "done") final = ev;
        }
      }
      if (!final) throw new Error("connection closed");
    } catch (e) {
      clearTimeout(kill); if (!on || ac !== turnAC) return;
      const msg = "⚠️ " + friendlyErr(e); $("#vState").textContent = msg; add("bot", msg); return setTimeout(listen, 1800);
    }
    clearTimeout(kill); if (!PRIVATE && final && final.cid) CUR = final.cid; if (!PRIVATE) loadChats(); if (!on || ac !== turnAC) return;
    const reply = final.replies.map(r => r.text || "").filter(Boolean).join("\n").trim() || "Sorry, I didn't get that.";
    add("bot", reply, { sources: final.sources || null, files: final.replies.flatMap(r => r.files || []) });
    if (!spkOn) { bargeWatch(false); setState("idle", ""); return listen(); }
    if (streamed) { sayEnd(sid); return; }
    speak(reply);
  }

  // ---------- speaking (sentence-chunked so playback starts fast) ----------
  function chunksOf(t) {
    t = t.replace(/\[([^\]]+)\]\([^)]*\)/g, "$1").replace(/https?:\/\/\S+/g, "").replace(/[*_#`>|]/g, "");
    const parts = t.match(/[^.!?…\n]+[.!?…]*\s*/g) || [t], out = []; let cur = "";
    for (const p of parts) { if ((cur + p).length > 220 && cur) { out.push(cur.trim()); cur = ""; } cur += p; if (!out.length && cur.length > 60) { out.push(cur.trim()); cur = ""; } }
    if (cur.trim()) out.push(cur.trim());
    return out.filter(s => /\w/.test(s)).slice(0, 8);
  }
  const tts = (text, lang) => fetch("/api/voice/tts", { method: "POST", credentials: "same-origin", headers: { "X-KairoAI": "1", "Content-Type": "application/json" }, body: JSON.stringify({ text, lang }) })
    .then(r => { if (!r.ok) throw new Error("tts " + r.status); return r.blob(); });
  // streaming speech queue: each sentence is synthesised as soon as it arrives and played in order
  let sq = [], sqBusy = false, sqEnded = false, sqId = 0;
  function say(text, id) {
    if (id !== speakId || !on) return;
    if (id !== sqId) { sq = []; sq.streamed = false; sqEnded = false; sqId = id; }
    for (const p of chunksOf(text)) sq.push(!HD() ? { t: p } : sq.streamed ? { t: p, p: tts(p, null).catch(() => null) }   // later chunks: prefetched in parallel right away
      : (sq.streamed = true, { t: p, url: "/api/voice/tts.mp3?text=" + encodeURIComponent(p) }));                   // first chunk: streamed mp3, plays as bytes arrive
    if (phase !== "speaking") setState("speaking", "Speaking… talk or tap to interrupt");
    if (!sqBusy) pump(id);
  }
  function sayEnd(id) { if (id !== sqId) return; sqEnded = true; if (!sqBusy && !sq.length && id === speakId && on) { bargeWatch(false); listen(); } }
  async function pump(id) {
    sqBusy = true;
    while (sq.length && id === speakId && on) {
      const it = sq.shift();
      // HD voice (edge-tts) is the default; device speech is only used if the HD audio fails
      const b = it.url || (it.p ? await it.p : null);
      if (id !== speakId || !on) break;
      if (!b) { await devSay(it.t, id); continue; }
      const ok = await new Promise(res => { player.onended = () => res(true); player.onerror = () => res(false); player.onpause = () => { if (id !== speakId) res(true); };
        player.onplaying = () => { if (window.__vt && !window.__vt.firstAudio) window.__vt.firstAudio = performance.now() - window.__vt.t0; };
        player.src = typeof b === "string" ? b : URL.createObjectURL(b); player.play().catch(() => res(false)); });
      if (!ok && id === speakId && on) await devSay(it.t, id);
    }
    sqBusy = false;
    if (id === speakId && on && sqEnded && !sq.length) { bargeWatch(false); listen(); }
  }
  async function speak(text) {
    const id = ++speakId; say(text, id); sayEnd(id);
  }
  function hush() { speakId++; sq = []; sq.streamed = false; sqEnded = false; try { player.pause(); } catch {} try { SS && SS.cancel(); } catch {} }

  // ---------- barge-in: keep the mic open while thinking/speaking; sustained voice above the echo level interrupts ----------
  let bw = { on: false, raf: 0, an: null, src: null, floor: 0, since: 0, t0: 0 };
  async function bargeWatch(enable) {
    if (!enable) { bw.on = false; cancelAnimationFrame(bw.raf); return; }
    if (localStorage.vBarge === "off") return;
    try {
      stream = stream || await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
      actx = actx || new (window.AudioContext || window.webkitAudioContext)(); if (actx.state === "suspended") actx.resume().catch(() => {});
      if (!bw.an || bw.stream !== stream) { bw.src = actx.createMediaStreamSource(stream); bw.an = actx.createAnalyser(); bw.an.fftSize = 512; bw.src.connect(bw.an); bw.stream = stream; }
    } catch { return; }
    bw.on = true; bw.floor = 0.02; bw.since = 0; bw.t0 = performance.now(); const buf = new Uint8Array(bw.an.fftSize);
    const tick = () => {
      if (!bw.on || !on) return;
      bw.an.getByteTimeDomainData(buf); let sum = 0; for (const v of buf) sum += (v - 128) ** 2;
      const rms = Math.sqrt(sum / buf.length) / 128, now = performance.now(), playing = !player.paused || !!(SS && SS.speaking);
      // learn the residual echo level while audio plays (slow rise, fast follow down)
      if (playing) bw.floor = rms > bw.floor ? bw.floor * 0.995 + rms * 0.005 : bw.floor * 0.97 + rms * 0.03;
      const thr = Math.max(0.045, bw.floor * (playing ? 3 : 2));
      if (rms > thr && now - bw.t0 > 250) { bw.since = bw.since || now; if (now - bw.since > 200) { bw.on = false; return interrupt("voice"); } }
      else bw.since = 0;
      bw.raf = requestAnimationFrame(tick);
    };
    cancelAnimationFrame(bw.raf); tick();
  }
  function interrupt(why) {
    bargeWatch(false); hush(); if (turnAC) { turnAC.abort(); turnAC = null; }
    if (on) { navigator.vibrate?.(10); listen(); }
  }
  window.__vm = { interrupt, get phase() { return phase; } };

  // ---------- controls ----------
  async function start() {
    if (!window.isSecureContext) { add("bot", "⚠️ Voice mode needs a secure (https) link."); return; }
    on = true; muted = false; scr.hidden = false; document.body.classList.add("voice-on"); scroll(); $("#vSpk").classList.toggle("off", !spkOn); showLang(); $("#vMute").classList.remove("off");
    $("#vEngine").textContent = (useBrowser ? "On-device listening" : "Server listening") + " · " + (HD() ? "HD voice" : "Device voice"); $("#vBot").textContent = ""; $("#vYou").textContent = "";
    // unlock audio playback on iOS/Safari inside the tap gesture
    player.src = "data:audio/mpeg;base64,SUQzBAAAAAAAI1RTU0UAAAAPAAADTGF2ZjU4Ljc2LjEwMAAAAAAAAAAAAAAA//tQxAADB8AhSmxhIIEVCSiJrDCQBTcu3UrAIwUdkRgQbFAZC1CQEwTJ9mjRvBA4UOLD8nKVOWfh+UlK3z/177OXrfOdKl7pyn3Xf//WreyTRUoAWgBgkOAGbZHBgG1OF6zM82DWbZaUmMBptgQhGjsyYqc9ae9XFz280948NMBWInljyzsNRFLPWdnZGWrddDsjK1unuSrVN9jJsK8KuQtQCtMBjCEtImISdNKJOopIpBFpNSMbIHCSRpRR5iakjTiyzLhchUUBwCgyKiweBv/7UsQbg8isVNoMPMjAAAA0gAAABEVFGmgqK////9bP/6XCykxBTUUzLjEwMKqqqqqqqqqqqqqqqqqqqqqqqqqq";
    player.play().catch(() => {});
    try { if (SS) { SS.cancel(); const u = new SpeechSynthesisUtterance(" "); u.volume = 0; SS.speak(u); pickVoice(); } } catch {}
    fetch("/api/me", { credentials: "same-origin", headers: { "X-KairoAI": "1" } }).catch(() => {});   // pre-warm the connection
    if (!useBrowser) { try { stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } }); } catch (e) { return fail(micError(e)); } }
    listen();
  }
  function stop() {
    on = false; bargeWatch(false); hush(); stopListening(); if (turnAC) turnAC.abort(); turnAC = null;
    if (stream) { stream.getTracks().forEach(t => t.stop()); stream = null; }
    scr.hidden = true; document.body.classList.remove("voice-on"); setState("idle", "");
  }
  $("#voiceBtn").onclick = start;
  $("#vStop").onclick = $("#vClose").onclick = stop;
  $("#vOrb").onclick = () => {
    if (phase === "speaking" || phase === "thinking") interrupt("tap");          // tap-to-interrupt
    else if (phase === "idle") { muted = false; $("#vMute").classList.remove("off"); listen(); }
    else if (phase === "listening" && useBrowser && recog) { try { recog.stop(); } catch {} }   // tap = "I'm done talking"
    else if (phase === "listening" && mrec) { try { mrec.stop(); } catch {} }
  };
  $("#vSpk").onclick = () => { spkOn = !spkOn; localStorage.vSpk = spkOn ? "on" : "off"; $("#vSpk").classList.toggle("off", !spkOn); if (!spkOn && phase === "speaking") { hush(); listen(); } toast(spkOn ? "Speaker on" : "Speaker off"); };
  $("#vSet").onclick = () => openSettings();
  // typing inside voice mode: pause the mic while typing, send → same chat, reply is spoken + shown; mic resumes after the reply
  let typing = false;
  const vIn = $("#vInput"), vSend = $("#vSend");
  const pauseMic = () => { if (typing || !on) return; typing = true; if (phase === "listening") { stopListening(); setState("idle", "Typing… mic paused"); } };
  const sendTyped = () => { const t = vIn.value.trim(); if (!t) return; vIn.value = ""; vSend.hidden = true; typing = false; vIn.blur(); hush(); turn(t, null, true); };
  vIn.onfocus = pauseMic;
  vIn.oninput = () => { pauseMic(); vSend.hidden = !vIn.value.trim(); };
  vIn.onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); sendTyped(); } };
  vSend.onpointerdown = e => e.preventDefault();   // keep focus so blur doesn't resume the mic first
  vSend.onclick = sendTyped;
  vIn.onblur = () => setTimeout(() => { if (typing && !vIn.value.trim() && on && phase === "idle") { typing = false; listen(); } }, 150);
  const sendFile = f => { if (!f) return; const img = /^image\//.test(f.type || ""), ref = {}; hush(); stopListening();
    if (img) add("user", "", { image: URL.createObjectURL(f), imgRef: ref }); else add("user", `📎 ${f.name}`);
    send({ text: img ? "What's in this photo?" : "", file: f, ref }).then(() => listen()); };
  $("#vCam").onclick = () => $("#vCamFile").click(); $("#vPlus").onclick = () => $("#vAnyFile").click();
  $("#vCamFile").onchange = e => { sendFile(e.target.files[0]); e.target.value = ""; };
  $("#vAnyFile").onchange = e => { sendFile(e.target.files[0]); e.target.value = ""; };
  function toast(t) { const el = $("#vState"), prev = el.textContent; el.textContent = t; setTimeout(() => { if (el.textContent === t) el.textContent = prev === t ? "" : prev; }, 1600); }
  $("#vMute").onclick = () => {
    muted = !muted; $("#vMute").classList.toggle("off", muted);
    if (muted) { stopListening(); hush(); setState("idle", "Mic muted"); } else listen();
  };
  return { start, stop };
})();

// --- owner admin ---
const fmtD = t => t ? new Date(t * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "Africa/Lagos" }) : "—";
const fmtAgo = t => { if (!t) return "never"; const s = Date.now() / 1000 - t; return s < 3600 ? Math.max(1, Math.round(s / 60)) + "m ago" : s < 86400 ? Math.round(s / 3600) + "h ago" : Math.round(s / 86400) + "d ago"; };
async function openAdmin() { if (!ME.owner) return; drawer(false); closeSheets(); openSheet("#adminSheet"); await loadAdmin(); }
async function loadAdmin() {
  let d; try { d = await api("/api/admin/overview"); } catch (e) { $("#aErr").textContent = e.message; return; }
  $("#aErr").textContent = ""; const t = d.totals, s = d.settings;
  const pct = t.global_cap ? Math.min(100, Math.round(100 * t.msgs_today / t.global_cap)) : 0;
  $("#aStats").innerHTML = `<div><b>${t.users}</b><span>Users</span></div><div><b>${t.msgs_today}</b><span>Messages today</span></div><div><b>${t.images_today}</b><span>Images today</span></div>
    <div class="wide"><span>Usage vs overall cap</span><b>${t.msgs_today} / ${t.global_cap || "∞"}</b><i class="bar"><i style="width:${pct}%"></i></i><span class="muted small">${t.tokens_today.toLocaleString()} tokens today${t.token_cap ? " of " + t.token_cap.toLocaleString() : ""}</span></div>`;
  $("#aSignup").checked = s.signup_open; $("#aDefault").value = s.default_limit; $("#aGlobal").value = s.global_cap;
  $("#aUsersLabel").textContent = `Users (${t.active} active · ${t.banned} banned)`;
  const box = $("#aUsers"); box.innerHTML = d.users.length ? "" : '<div class="muted small">No users yet</div>';
  d.users.forEach(u => {
    const c = document.createElement("div"); c.className = "ucard";
    const lim = u.limit ?? u.default_limit;
    c.innerHTML = `<div class="uhead"><b>${esc(u.username || u.name || String(u.uid))}</b><span class="pill ${esc(u.status)}">${esc(u.status)}</span></div>
      <div class="umeta muted small">Joined ${fmtD(u.created)} · active ${fmtAgo(u.last)} · ${esc(u.source || "")}</div>
      <div class="ustats"><span><b>${u.today}</b>/${lim || "∞"} today</span><span><b>${u.total}</b> total</span><span><b>${u.images}</b> images</span></div>
      <div class="uact"><button data-a="${u.status === "banned" ? "unban" : "ban"}">${u.status === "banned" ? "Unban" : "Ban"}</button><button data-a="limit">Limit</button><button data-a="reset">Reset today</button><button data-a="delete" class="danger-t">Delete</button></div>`;
    c.querySelectorAll("button").forEach(b => b.onclick = async () => {
      const a = b.dataset.a, nm = u.username || u.uid, body = { action: a };
      if (a === "delete" && !confirm(`Delete ${nm} and all their chats and memory? This can't be undone.`)) return;
      if (a === "ban" && !confirm(`Ban ${nm}? They'll be logged out.`)) return;
      if (a === "limit") { const v = prompt(`Daily message limit for ${nm} (empty = default ${u.default_limit}, 0 = unlimited)`, u.limit ?? ""); if (v === null) return; body.limit = v.trim(); }
      try { await api(`/api/admin/user/${u.uid}`, { json: body }); } catch (e) { $("#aErr").textContent = e.message; } loadAdmin();
    });
    box.appendChild(c);
  });
}
const aSave = async b => { try { await api("/api/admin/settings", { json: b }); } catch (e) { $("#aErr").textContent = e.message; } loadAdmin(); };
$("#aSignup").onchange = e => aSave({ signup_open: e.target.checked });
$("#aDefault").onchange = e => aSave({ default_limit: parseInt(e.target.value || "0", 10) });
$("#aGlobal").onchange = e => aSave({ global_cap: parseInt(e.target.value || "0", 10) });
$("#adminBtn").onclick = openAdmin;

// --- fullscreen viewer + document cards ---
function openFull(src, kind) {
  const o = document.createElement("div"); o.className = "fullview";
  o.innerHTML = '<button class="fvx" aria-label="Close">✕</button><div class="fvbody"></div>';
  const b = o.querySelector(".fvbody");
  if (kind === "img") { const im = document.createElement("img"); im.src = src; b.appendChild(im); } else { b.innerHTML = `<div class="tscroll">${src}</div>`; b.classList.add("tcard"); }
  o.querySelector(".fvx").onclick = () => o.remove(); document.body.appendChild(o);
}
function docCard(f) {
  const c = document.createElement("div"); c.className = "doccard";
  const ext = f.name.split(".").pop().toLowerCase();
  c.innerHTML = `<div class="dchead"><span class="dcicon ${ext}"></span><span class="dcname"></span>
    <button class="dcb share" aria-label="Share or download"><svg viewBox="0 0 24 24"><path d="M12 2 7 7l1.4 1.4L11 5.8V16h2V5.8l2.6 2.6L17 7zM4 14h2v6h12v-6h2v6a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z"/></svg></button>
    <button class="dcb exp" aria-label="Expand"><svg viewBox="0 0 24 24"><path d="M14 3h7v7h-2V6.4l-4.3 4.3-1.4-1.4L17.6 5H14zM3 14h2v3.6l4.3-4.3 1.4 1.4L6.4 19H10v2H3z"/></svg></button></div>`;
  c.querySelector(".dcname").textContent = f.name;
  const dl = () => { const a = document.createElement("a"); a.href = f.url; a.download = f.name; document.body.appendChild(a); a.click(); a.remove(); };
  c.querySelector(".share").onclick = async () => {
    if (navigator.share && navigator.canShare) { try { const bl = await (await fetch(f.url, { credentials: "same-origin" })).blob(); const file = new File([bl], f.name, { type: bl.type }); if (navigator.canShare({ files: [file] })) { await navigator.share({ files: [file] }); return; } } catch (e) { if (e.name === "AbortError") return; } }
    dl();
  };
  if (f.docpreview) {
    const im = document.createElement("img"); im.className = "dcprev"; im.alt = "Preview of " + f.name; im.hidden = true;
    im.onload = () => { if (im.naturalWidth > 20) { im.hidden = false; scroll(); } else im.remove(); };
    im.onerror = () => im.remove(); im.onclick = () => openFull(im.src, "img"); im.src = f.docpreview; c.appendChild(im);
    c.querySelector(".exp").onclick = () => im.isConnected && !im.hidden ? openFull(im.src, "img") : dl();
  } else c.querySelector(".exp").onclick = dl;
  return c;
}

// ===== PWA: viewport/keyboard, swipe drawer, install prompts =====
(() => {
  const vv = window.visualViewport, root = document.documentElement;
  const fit = () => { const h = vv ? vv.height : innerHeight; root.style.setProperty("--vvh", h + "px"); document.body.classList.toggle("kb-open", innerHeight - h > 120); if (vv && vv.offsetTop) scrollTo(0, 0); };
  fit(); (vv || window).addEventListener("resize", fit); vv && vv.addEventListener("scroll", fit);
  input.addEventListener("focus", () => setTimeout(() => { fit(); scroll(); }, 250));
  // swipe from the left edge opens the chat drawer; swipe left closes it
  const app = $("#app"), dr = $("#drawer"); let sx = 0, sy = 0, tracking = false, opening = false, w = 0;
  addEventListener("touchstart", e => {
    if (matchMedia("(min-width:861px)").matches || !$("#voiceScreen").hidden) return;
    const t = e.touches[0], open = app.classList.contains("open"); sx = t.clientX; sy = t.clientY; w = dr.offsetWidth || 320;
    if ((!open && sx < 28) || open) { tracking = true; opening = !open; }
  }, { passive: true });
  addEventListener("touchmove", e => {
    if (!tracking) return; const t = e.touches[0], dx = t.clientX - sx, dy = t.clientY - sy;
    if (Math.abs(dy) > Math.abs(dx) && Math.abs(dx) < 12) { tracking = false; return; }
    app.classList.add("dragging");
    const x = opening ? Math.min(0, -w + Math.max(0, dx)) : Math.min(0, dx);
    dr.style.transform = `translateX(${x}px)`;
  }, { passive: true });
  addEventListener("touchend", e => {
    if (!tracking) return; tracking = false; app.classList.remove("dragging"); dr.style.transform = "";
    const dx = (e.changedTouches[0] || {}).clientX - sx;
    if (opening && dx > 60) drawer(true); else if (!opening && dx < -60) drawer(false);
  });
  // ?new=1 shortcut
  if (/[?&]new=1/.test(location.search)) setTimeout(() => { if (!$("#app").hidden) newChat(); }, 1200);
  // install: Android/desktop prompt, iOS Safari hint
  const standalone = matchMedia("(display-mode: standalone)").matches || navigator.standalone;
  const bar = $("#installBar"), dismissed = () => +localStorage.installX > Date.now();
  $("#installX").onclick = () => { bar.hidden = true; localStorage.installX = Date.now() + 7 * 864e5; };
  let deferred = null;
  addEventListener("beforeinstallprompt", e => { e.preventDefault(); deferred = e; if (!standalone && !dismissed()) { $("#installTxt").textContent = "Install KairoAI for the full app experience"; $("#installGo").hidden = false; bar.hidden = false; } });
  $("#installGo").onclick = async () => { if (!deferred) return; bar.hidden = true; deferred.prompt(); await deferred.userChoice.catch(() => {}); deferred = null; };
  addEventListener("appinstalled", () => bar.hidden = true);
  const iOS = /iPhone|iPad|iPod/.test(navigator.userAgent) && !/CriOS|FxiOS|EdgiOS/.test(navigator.userAgent);
  if (iOS && !standalone && !dismissed()) setTimeout(() => { $("#installTxt").innerHTML = 'Install KairoAI: tap <b>Share</b> <svg viewBox="0 0 24 24" style="width:16px;height:16px;vertical-align:-3px"><path d="M12 2 7 7l1.4 1.4L11 5.8V16h2V5.8l2.6 2.6L17 7zM4 14h2v6h12v-6h2v6a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z"/></svg> then <b>Add to Home Screen</b>'; $("#installGo").hidden = true; bar.hidden = false; }, 2500);
})();

// ===== long documents written in the background: show progress, then the finished file =====
const JOBS = { seen: new Set(JSON.parse(sessionStorage.jobsSeen || "[]")), t: 0 };
async function pollJobs() {
  clearTimeout(JOBS.t);
  let d; try { d = await api("/api/jobs"); } catch { return; }
  let running = false;
  for (const j of d.jobs) {
    let card = document.getElementById("job" + j.id);
    if (j.status === "running") {
      running = true;
      if (!card && (!CUR || j.cid === CUR)) { card = document.createElement("div"); card.id = "job" + j.id; card.className = "jobcard"; card.innerHTML = '<span class="jspin"></span><div><b></b><span></span></div>'; msgs.appendChild(card); scroll(); }
      if (card) { card.querySelector("b").textContent = j.title; card.querySelector("span:last-child").textContent = j.progress; }
    } else if (!JOBS.seen.has(j.id)) {
      JOBS.seen.add(j.id); sessionStorage.jobsSeen = JSON.stringify([...JOBS.seen]);
      if (card) { card.remove(); if (!CUR || j.cid === CUR) { const h = await api(`/api/history?cid=${j.cid}`).catch(() => null); const last = h && h.messages.filter(m => m.role === "bot").pop(); if (last) add("bot", last.text, { ts: last.ts }); } }
      loadChats();
    }
  }
  if (running) JOBS.t = setTimeout(pollJobs, 4000);
}
setTimeout(pollJobs, 3000);

// ===== pull-to-refresh (installed app has no reload button) =====
(() => {
  const ptr = $("#ptr"); let y0 = null, dy = 0;
  const can = () => msgs.scrollTop <= 0 && $("#voiceScreen").hidden && !$("#app").classList.contains("open") && $("#scrim").hidden;
  msgs.addEventListener("touchstart", e => { y0 = can() ? e.touches[0].clientY : null; dy = 0; }, { passive: true });
  msgs.addEventListener("touchmove", e => {
    if (y0 === null) return; dy = e.touches[0].clientY - y0;
    if (dy <= 0 || msgs.scrollTop > 0) { ptr.style.transform = ""; ptr.classList.remove("show", "ready"); return; }
    const d = Math.min(dy * .5, 90); ptr.classList.add("show"); ptr.classList.toggle("ready", d >= 60); ptr.style.transform = `translate(-50%, ${d}px) rotate(${d * 4}deg)`;
  }, { passive: true });
  msgs.addEventListener("touchend", () => {
    if (y0 === null) return; y0 = null;
    if (ptr.classList.contains("ready")) { ptr.classList.add("spin"); setTimeout(() => location.reload(), 250); }
    else { ptr.style.transform = ""; ptr.classList.remove("show", "ready"); }
  });
  $("#updBar").onclick = () => location.reload();
})();

// ===== appearance: background colour + wallpaper (saved per user on the server) =====
const AP = { a: {} };
const SWATCHES = [["Default", ""], ["White", "#FFFFFF"], ["Black", "#000000"], ["Sand", "#EADBC8"], ["Sage", "#DCE5D5"], ["Sky", "#DCE8F2"], ["Blush", "#F3DEDA"], ["Lavender", "#E4E0F2"], ["Midnight", "#1C2230"]];
const WALLS = ["dunes", "dusk", "sage", "paper", "night"];
function lum(hex) { const n = parseInt(hex.slice(1), 16); const [r, g, b] = [n >> 16, (n >> 8) & 255, n & 255].map(v => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; }
function applyAppearance(a) {
  AP.a = a || {}; const r = document.documentElement, w = $("#wall");
  const bg = AP.a.bg;
  r.classList.toggle("ap-bg", !!bg); r.classList.remove("ap-light", "ap-dark");
  if (bg) { r.style.setProperty("--bg", bg); r.classList.add(lum(bg) > .35 ? "ap-light" : "ap-dark"); } else r.style.removeProperty("--bg");
  const wp = AP.a.wallpaper, url = wp === "custom" ? `/api/wallpaper?v=${AP.a.v || 0}` : wp ? `/wallpapers/${wp}.jpg` : "";
  document.body.classList.toggle("has-wall", !!url);
  w.style.backgroundImage = url ? `url("${url}")` : "";
  r.style.setProperty("--wblur", (AP.a.blur ?? 0) + "px"); r.style.setProperty("--wdim", ((AP.a.dim ?? 35) / 100).toFixed(2));
  renderApUI();
}
function renderApUI() {
  const sw = $("#apSw"); if (!sw) return; sw.innerHTML = "";
  SWATCHES.forEach(([n, c]) => { const b = document.createElement("button"); b.className = "swatch" + ((AP.a.bg || "") === c ? " on" : ""); b.title = n; b.setAttribute("aria-label", n); b.style.background = c || "linear-gradient(135deg,#fff 50%,#000 50%)"; b.onclick = () => saveAp({ bg: c || null }); sw.appendChild(b); });
  const cu = document.createElement("label"); cu.className = "swatch custom"; cu.title = "Custom colour"; cu.innerHTML = '<input type="color">+'; const ci = cu.querySelector("input"); ci.value = AP.a.bg || "#2f6bff"; ci.onchange = () => saveAp({ bg: ci.value }); sw.appendChild(cu);
  const wl = $("#apWall"); wl.innerHTML = "";
  const none = document.createElement("button"); none.className = "wthumb none" + (!AP.a.wallpaper ? " on" : ""); none.textContent = "None"; none.onclick = () => saveAp({ wallpaper: null }); wl.appendChild(none);
  WALLS.forEach(n => { const b = document.createElement("button"); b.className = "wthumb" + (AP.a.wallpaper === n ? " on" : ""); b.style.backgroundImage = `url(/wallpapers/${n}-thumb.jpg)`; b.setAttribute("aria-label", n); b.onclick = () => saveAp({ wallpaper: n }); wl.appendChild(b); });
  const up = document.createElement("button"); up.className = "wthumb up" + (AP.a.wallpaper === "custom" ? " on" : ""); up.textContent = "Your photo"; if (AP.a.wallpaper === "custom") up.style.backgroundImage = `url(/api/wallpaper?v=${AP.a.v || 0})`; up.onclick = () => $("#apFile").click(); wl.appendChild(up);
  $("#apBlur").value = AP.a.blur ?? 0; $("#apDim").value = AP.a.dim ?? 35;
}
async function saveAp(b) { applyAppearance({ ...AP.a, ...b }); try { applyAppearance(await api("/api/appearance", { json: b })); } catch (e) { alert(e.message); } }
$("#apBlur").oninput = e => { document.documentElement.style.setProperty("--wblur", e.target.value + "px"); }; $("#apBlur").onchange = e => saveAp({ blur: +e.target.value });
$("#apDim").oninput = e => { document.documentElement.style.setProperty("--wdim", (e.target.value / 100).toFixed(2)); }; $("#apDim").onchange = e => saveAp({ dim: +e.target.value });
$("#apReset").onclick = async () => { try { applyAppearance(await api("/api/appearance", { json: { reset: true } })); } catch (e) { alert(e.message); } };
$("#apFile").onchange = async e => { const f = e.target.files[0]; e.target.value = ""; if (!f) return; const fd = new FormData(); fd.append("file", f); try { applyAppearance(await api("/api/appearance/wallpaper", { method: "POST", body: fd })); } catch (er) { alert(er.message); } };
async function loadAppearance() { try { applyAppearance(await api("/api/appearance")); } catch {} }

// ===== presence (so the server only pushes when you're away) + web push =====
const presence = () => { try { navigator.sendBeacon ? fetch("/api/presence", { method: "POST", keepalive: true, credentials: "same-origin", headers: { "X-KairoAI": "1", "Content-Type": "application/json" }, body: JSON.stringify({ visible: !document.hidden }) }).catch(() => {}) : 0; } catch {} };
document.addEventListener("visibilitychange", presence); addEventListener("pagehide", () => { try { fetch("/api/presence", { method: "POST", keepalive: true, credentials: "same-origin", headers: { "X-KairoAI": "1", "Content-Type": "application/json" }, body: JSON.stringify({ visible: false }) }); } catch {} });
setInterval(() => { if (!document.hidden && !$("#app").hidden) presence(); }, 30000);
const b64u = s => { s = s.replace(/-/g, "+").replace(/_/g, "/"); const r = atob(s + "===".slice((s.length + 3) % 4)); return Uint8Array.from(r, c => c.charCodeAt(0)); };
const isIOS = /iPhone|iPad|iPod/.test(navigator.userAgent), standaloneApp = matchMedia("(display-mode: standalone)").matches || navigator.standalone;
async function pushState() {
  const ok = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  const hint = $("#pushHint"), sw = $("#pushOn");
  if (!ok) { sw.disabled = true; sw.checked = false; hint.textContent = isIOS && !standaloneApp ? "On iPhone, first add KairoAI to your Home Screen (Share → Add to Home Screen), open it from there, then turn this on. Needs iOS 16.4 or later." : "This browser doesn't support notifications."; return; }
  const reg = await navigator.serviceWorker.ready; const sub = await reg.pushManager.getSubscription();
  sw.disabled = false; sw.checked = !!sub && Notification.permission === "granted";
  hint.textContent = Notification.permission === "denied" ? "Notifications are blocked for this site. Allow them in your browser/phone settings." : (sw.checked ? "On for this device. You'll get a notification when a reply or file is ready while you're away." : "");
}
$("#pushOn").onchange = async e => {
  const want = e.target.checked;
  try {
    // iOS: ask for permission first, directly inside the tap (any await before this loses the user gesture)
    const perm = want ? Notification.requestPermission() : null;
    const reg = await navigator.serviceWorker.ready; let sub = await reg.pushManager.getSubscription();
    if (want) {
      if ((await perm) !== "granted") throw new Error(Notification.permission === "denied" ? "Notifications are blocked. iPhone: Settings → Notifications → KairoAI → Allow." : "Permission was not granted.");
      const { key } = await api("/api/push/key");
      sub = sub || await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64u(key) });
      await api("/api/push/subscribe", { json: { sub: sub.toJSON() } }); pushTest();
    } else if (sub) { await api("/api/push/unsubscribe", { json: { endpoint: sub.endpoint } }).catch(() => {}); await sub.unsubscribe(); }
  } catch (er) { alert(er.message); }
  pushState();
};
async function pushTest() {
  const out = $("#pushTestRes"); out.textContent = "Sending…";
  try {
    const reg = "serviceWorker" in navigator ? await navigator.serviceWorker.ready : null, sub = reg && reg.pushManager ? await reg.pushManager.getSubscription() : null;
    if (sub) await api("/api/push/subscribe", { json: { sub: sub.toJSON() } });   // re-register this device in case the server dropped it
    const r = await api("/api/push/test", { json: {} });
    if (!r.devices) out.textContent = sub ? "This device isn't registered on the server. Turn notifications off and on again." : "No device is set up yet. Turn on the switch above first.";
    else if (r.sent) out.textContent = `✅ Sent to ${r.sent} of ${r.devices} device(s). Lock your phone or leave the app to see it.`;
    else out.textContent = "❌ Failed: " + r.results.map(x => (x.status ? x.status + " " : "") + (x.error || "")).join("; ") + (r.remaining ? "" : " Turn the switch off and on to subscribe again.");
  } catch (e) { out.textContent = "❌ " + e.message; }
  pushState();
}
$("#pushTestBtn") && ($("#pushTestBtn").onclick = pushTest);
if ("serviceWorker" in navigator) navigator.serviceWorker.addEventListener("message", e => { if (e.data && e.data.type === "open") { const m = /[?&]chat=(\d+)/.exec(e.data.url); if (m) openChat(+m[1]); } });
// admin: test / broadcast
const aPush = async all => { try { const r = await api("/api/admin/push", { json: { title: $("#aPushTitle").value, body: $("#aPushBody").value || "Test notification from KairoAI", all } }); $("#aPushRes").textContent = `Sent to ${r.sent} device(s) for ${r.users} user(s).`; } catch (e) { $("#aPushRes").textContent = e.message; } };
$("#aPushTest").onclick = () => aPush(false); $("#aPushAll").onclick = () => { if (confirm("Send this notification to every user who turned notifications on?")) aPush(true); };

// ===== privacy: app lock (WebAuthn), background blur, account actions =====
const b64uEnc = buf => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const toCreate = o => ({ ...o, challenge: b64u(o.challenge), user: { ...o.user, id: b64u(o.user.id) }, excludeCredentials: (o.excludeCredentials || []).map(c => ({ ...c, id: b64u(c.id) })) });
const toGet = o => ({ ...o, challenge: b64u(o.challenge), allowCredentials: (o.allowCredentials || []).map(c => ({ ...c, id: b64u(c.id) })) });
const credJSON = c => ({ id: c.id, rawId: b64uEnc(c.rawId), type: c.type, clientExtensionResults: c.getClientExtensionResults ? c.getClientExtensionResults() : {}, authenticatorAttachment: c.authenticatorAttachment,
  response: Object.fromEntries(["clientDataJSON", "attestationObject", "authenticatorData", "signature", "userHandle"].filter(k => c.response[k]).map(k => [k, b64uEnc(c.response[k])]).concat(c.response.getTransports ? [["transports", c.response.getTransports()]] : [])) });
function showLock() { $("#lockScreen").hidden = false; $("#app").hidden = true; $("#login").hidden = true; $("#lkErr").textContent = ""; $("#lkFace").hidden = !window.PublicKeyCredential; }
async function unlocked() { $("#lockScreen").hidden = true; $("#lkPw").value = ""; await showApp(); }
$("#lkFace").onclick = async () => {
  try { const o = await api("/api/lock/auth/options", { json: {} }); const c = await navigator.credentials.get({ publicKey: toGet(o) }); await api("/api/lock/auth", { json: { credential: credJSON(c) } }); await unlocked(); }
  catch (e) { $("#lkErr").textContent = e.name === "NotAllowedError" ? "Cancelled. Try again or use your password." : e.message; }
};
$("#lkPwForm").onsubmit = async e => { e.preventDefault(); try { await api("/api/lock/password", { json: { password: $("#lkPw").value } }); await unlocked(); } catch (er) { $("#lkErr").textContent = er.message; } };
async function lockState() {
  try { const s = await api("/api/lock/status"); $("#lockOn").checked = s.lock; $("#lockAfter").value = String(s.after); $("#hidePrev").checked = s.hide_previews; $("#lockAfter").disabled = !s.lock;
    $("#lockHint").textContent = !window.PublicKeyCredential ? "This browser doesn't support Face ID / fingerprint lock." : s.lock ? `On – ${s.passkeys} device(s) set up. Password always works as a backup.` : ""; } catch {}
}
$("#lockOn").onchange = async e => {
  try {
    if (e.target.checked) { const o = await api("/api/lock/register/options", { json: {} }); const c = await navigator.credentials.create({ publicKey: toCreate(o) }); await api("/api/lock/register", { json: { credential: credJSON(c) } }); }
    else await api("/api/lock/settings", { json: { lock: false } });
  } catch (er) { alert(er.name === "NotAllowedError" ? "Face ID / fingerprint setup was cancelled." : er.message); }
  lockState();
};
$("#lockAfter").onchange = e => api("/api/lock/settings", { json: { after: +e.target.value } }).then(lockState).catch(er => alert(er.message));
$("#hidePrev").onchange = e => api("/api/lock/settings", { json: { hide_previews: e.target.checked } }).then(lockState).catch(er => alert(er.message));
$("#outAll").onclick = async () => { if (!confirm("Sign out of KairoAI on all devices, including this one?")) return; await api("/api/account/logout-all", { json: {} }).catch(() => {}); closeSheets(); showLogin(); };
$("#delChats").onclick = async () => { if (!confirm("Delete ALL your chats? This can't be undone.")) return; try { await api("/api/account/delete-chats", { json: {} }); closeSheets(); CUR = null; msgs.innerHTML = ""; emptyState(); loadChats(); } catch (e) { alert(e.message); } };
$("#delAcct").onclick = async () => { const pw = prompt("This permanently deletes your account, chats, memory and files. Enter your password to confirm:"); if (!pw) return; try { await api("/api/account/delete", { json: { password: pw } }); closeSheets(); showLogin(); alert("Your account has been deleted."); } catch (e) { alert(e.message); } };
// blur content when the app goes to the background; re-check the lock on resume
document.addEventListener("visibilitychange", () => {
  document.body.classList.toggle("bg-blur", document.hidden);
  if (document.hidden) { if (!$("#app").hidden) fetch("/api/lock/relock", { method: "POST", keepalive: true, credentials: "same-origin", headers: { "X-KairoAI": "1" } }).catch(() => {}); }
  else if (!$("#app").hidden) api("/api/me").then(m => { if (m.locked) showLock(); }).catch(() => {});
});
addEventListener("pagehide", () => document.body.classList.add("bg-blur")); addEventListener("pageshow", () => document.body.classList.remove("bg-blur"));

// resuming after 30+ min in the background also starts a fresh chat
let hiddenAt = 0;
document.addEventListener("visibilitychange", () => { if (document.hidden) hiddenAt = Date.now(); else if (hiddenAt && Date.now() - hiddenAt > 30 * 60e3 && !$("#app").hidden && !document.querySelector(".typing") && msgs.querySelector(".row-msg")) newChat(); });

// ===== Claude-style top bar: "..." menu for the current chat =====
const topMore = $("#moreMenu");
$("#moreBtn").onclick = e => { e.stopPropagation(); const has = !!CUR && !!msgs.querySelector(".row-msg"); ["mmRename", "mmShare", "mmDelete"].forEach(id => $("#" + id).hidden = !has); topMore.hidden = !topMore.hidden; };
document.addEventListener("click", e => { if (!topMore.hidden && !e.target.closest("#moreMenu")) topMore.hidden = true; });
topMore.addEventListener("click", () => setTimeout(() => topMore.hidden = true));
const curTitle = () => { const li = document.querySelector(`#chatList li[data-id="${CUR}"] .ct`); return li ? li.textContent : "This chat"; };
$("#mmRename").onclick = () => { chatMenu({ id: CUR, title: curTitle() }); $("#cmRename").click(); };
$("#mmDelete").onclick = () => { chatMenu({ id: CUR, title: curTitle() }); $("#cmDelete").click(); };
$("#mmShare").onclick = async () => {
  const text = [...msgs.querySelectorAll(".row-msg")].map(r => (r.classList.contains("user") ? "Me: " : "KairoAI: ") + (r.querySelector(".msg") || r).innerText.trim()).join("\n\n");
  try { if (navigator.share) await navigator.share({ title: curTitle(), text }); else { await navigator.clipboard.writeText(text); toast("Chat copied to clipboard"); } } catch {}
};

// ---- image generator ----
function imageAsk(t) {
  const m = t.match(/^(?:hey\s+)?(?:please\s+)?(?:can|could|would) you\s+|^/i), s = t.slice(m[0].length);
  const r = s.match(/^(?:please\s+)?(?:generate|draw|make|create|paint|render|produce|design)\s+(?:me\s+|us\s+)?(?:an?\s+|another\s+|some\s+)?(?:(?:realistic|photorealistic|hd|high[- ]quality|square|portrait|landscape|vertical|horizontal|wide)\s+)*(?:image|picture|photo|photograph|pic|drawing|illustration|portrait|wallpaper)s?\s+(?:of|showing|with|for)\s+(.{3,})$/i);
  if (!r) return null;
  const size = /\b(portrait|vertical|phone wallpaper|9:16|tall)\b/i.test(t) ? "portrait" : /\b(landscape|horizontal|wide|16:9|banner)\b/i.test(t) ? "landscape" : "square";
  return { prompt: r[1].replace(/[.?!]+$/, "").trim(), size };
}
let IGS = "square";
function igOpen(p) { const s = $("#igSheet"); s.hidden = false; requestAnimationFrame(() => s.classList.add("open")); if (p) $("#igPrompt").value = p; setTimeout(() => $("#igPrompt").focus(), 50); }
function igClose() { const s = $("#igSheet"); s.classList.remove("open"); setTimeout(() => { if (!s.classList.contains("open")) s.hidden = true; }, 200); }
$("#igX").onclick = igClose; $("#igSheet").onclick = e => { if (e.target.id === "igSheet") igClose(); };
document.querySelectorAll("#igSheet .igsizes button").forEach(b => b.onclick = () => { IGS = b.dataset.s; document.querySelectorAll("#igSheet .igsizes button").forEach(x => x.classList.toggle("on", x === b)); });
$("#igGo").onclick = () => { const p = $("#igPrompt").value.trim(); if (p.length < 3) return toast("Describe the image first"); igClose(); $("#igPrompt").value = "";
  add("user", `🎨 Create image (${IGS}): ${p}`); genImage(p, IGS); };
async function genImage(prompt, size, slot) {
  if (!slot) { const e = $("#empty"); if (e) e.remove(); slot = document.createElement("div"); slot.className = "row-msg bot"; slot.innerHTML = '<span class="mark"></span><div class="msg igmsg"></div>'; msgs.appendChild(slot); }
  const box = slot.querySelector(".igmsg"), ar = { square: "1/1", portrait: "9/16", landscape: "16/9" }[size] || "1/1";
  box.innerHTML = `<div class="igload" style="aspect-ratio:${ar}"><div class="igshim"></div><span>🎨 Creating your image…</span></div>`; scroll();
  const t0 = Date.now(), tick = setInterval(() => { const s = box.querySelector(".igload span"); if (s) s.textContent = `🎨 Creating your image… ${Math.round((Date.now() - t0) / 1000)}s`; }, 1000);
  try {
    const d = await api("/api/image", { json: PRIVATE ? { prompt, size, private: true } : { prompt, size, cid: CUR } });
    if (d.refused) { box.textContent = d.refused; return; }
    const src = d.data || d.url, name = d.name || ("kairo-image-" + Date.now() + ".png");
    box.innerHTML = `<div class="igwrap"><img class="igimg" alt="" style="aspect-ratio:${ar}"><div class="igbar"><a class="igbtn igdl">⬇︎ Download</a><button class="igbtn igre">↻ Regenerate</button></div></div>`;
    const im = box.querySelector("img"); im.src = src; im.alt = prompt; im.onclick = () => openFull(src, "img"); im.onload = scroll;
    const dl = box.querySelector(".igdl"); dl.href = src; dl.setAttribute("download", name.replace(/^\d+-/, ""));
    box.querySelector(".igre").onclick = () => genImage(prompt, size, slot);
    if (!PRIVATE && d.cid) CUR = d.cid;
    if (!PRIVATE && typeof loadChats === "function") setTimeout(() => loadChats().catch(() => {}), 300);
  } catch (e) { box.innerHTML = ""; const p = document.createElement("p"); p.textContent = "⚠️ " + (e.message || "Image failed"); const b = document.createElement("button"); b.className = "igbtn"; b.textContent = "↻ Try again"; b.onclick = () => genImage(prompt, size, slot); box.append(p, b); }
  finally { clearInterval(tick); scroll(); }
}
