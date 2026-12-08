"use strict";
const $ = s => document.querySelector(s), esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const toast = m => { const t = $("#toast"); t.textContent = m; t.classList.add("on"); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("on"), 2200); };
async function api(path, json, method) {
  const r = await fetch(path, { method: method || (json ? "POST" : "GET"), credentials: "same-origin", headers: { "X-KairoAI": "1", "Content-Type": "application/json" }, body: json ? JSON.stringify(json) : undefined });
  const d = await r.json().catch(() => ({}));
  if (r.status === 401 && d.detail === "reauth") { await reauth(); return api(path, json, method); }
  if (r.status === 403 || r.status === 401) { if (!d.detail) location.href = "/"; }
  if (!r.ok) throw new Error(d.detail || d.error || "Error " + r.status);
  return d;
}
function reauth() {
  return new Promise((res, rej) => {
    const dlg = $("#reauth"); $("#raPw").value = ""; $("#raErr").textContent = ""; dlg.showModal(); setTimeout(() => $("#raPw").focus(), 50);
    $("#raGo").onclick = async e => { e.preventDefault();
      try { await api("/api/admin2/reauth", { password: $("#raPw").value }); dlg.close(); res(); } catch (err) { $("#raErr").textContent = err.message; } };
    dlg.onclose = () => { if (dlg.returnValue === "cancel") rej(new Error("Cancelled")); };
  });
}
// tabs
const loaders = {};
document.querySelectorAll("#tabs button").forEach(b => b.onclick = () => {
  document.querySelectorAll("#tabs button").forEach(x => x.classList.toggle("on", x === b));
  document.querySelectorAll(".tab").forEach(x => x.classList.toggle("on", x.id === "t-" + b.dataset.t));
  location.hash = b.dataset.t; loaders[b.dataset.t] && loaders[b.dataset.t]();
});

// (1) settings
let SET = [];
loaders.settings = async () => {
  const d = await api("/api/admin2/settings"); SET = d.settings;
  $("#setList").innerHTML = SET.map(s => `<label class="fld"><span>${esc(s.label)}${s.note ? `<small class="muted"> · ${esc(s.note)}</small>` : ""}</span>${
    s.type === "bool" ? `<input type="checkbox" class="sw" data-k="${s.k}" ${s.v ? "checked" : ""}>` :
    s.type === "select" ? `<select data-k="${s.k}" ${s.readonly ? "disabled" : ""}>${s.options.map(o => `<option ${o === s.v ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>` :
    `<input data-k="${s.k}" type="${s.type === "number" ? "number" : "text"}" ${s.step ? `step="${s.step}"` : ""} ${s.min != null ? `min="${s.min}"` : ""} ${s.max != null ? `max="${s.max}"` : ""} value="${esc(s.v ?? "")}">`}</label>`).join("");
  $("#envList").innerHTML = d.env.map(e => `<div class="fld env"><span class="mono">${esc(e.k)}</span>${e.secret
    ? `<span class="tag ${e.set ? "ok" : ""}">${e.set ? "•••••••• set" : "not set"}</span><input type="password" autocomplete="new-password" placeholder="New value" data-env="${e.k}"><button class="btn sm" data-envsave="${e.k}">Replace</button>`
    : `<input type="text" value="${esc(e.v || "")}" data-env="${e.k}"><button class="btn sm" data-envsave="${e.k}">Save</button>`}</div>`).join("");
  document.querySelectorAll("[data-envsave]").forEach(b => b.onclick = async () => { const k = b.dataset.envsave, inp = document.querySelector(`[data-env="${k}"]`);
    if (inp.type === "password" && !inp.value) return toast("Type a new value first");
    try { const r = await api("/api/admin2/env", { k, v: inp.value }); toast(r.note); loaders.settings(); } catch (e) { toast(e.message); } });
};
$("#setSave").onclick = async () => { const values = {};
  document.querySelectorAll("#setList [data-k]").forEach(i => { if (!i.disabled) values[i.dataset.k] = i.type === "checkbox" ? i.checked : i.value; });
  try { await api("/api/admin2/settings", { values }); toast("Settings saved"); loaders.settings(); } catch (e) { toast(e.message); } };

// (2) instructions
let BL = { chats: [], assistant: [] }, SP = "chats", BUILTIN = {};
document.querySelectorAll(".seg button").forEach(b => b.onclick = () => { readBlocks(); SP = b.dataset.sp; document.querySelectorAll(".seg button").forEach(x => x.classList.toggle("on", x === b)); drawBlocks(); preview(); });
function readBlocks() { BL[SP] = [...document.querySelectorAll("#blkList .blk")].map(el => ({ id: el.dataset.id, title: el.querySelector(".bt").value, text: el.querySelector(".bx").value, on: el.querySelector(".bo").checked })); }
function drawBlocks() {
  $("#blkList").innerHTML = BL[SP].length ? BL[SP].map((b, i) => `<div class="blk" data-id="${esc(b.id || "")}"><div class="bh"><input class="bt" placeholder="Title" value="${esc(b.title)}">
    <label class="mini"><input type="checkbox" class="bo" ${b.on !== false ? "checked" : ""}> on</label>
    <button class="ic" data-mv="${i},-1" aria-label="Move up">↑</button><button class="ic" data-mv="${i},1" aria-label="Move down">↓</button><button class="ic del" data-del="${i}" aria-label="Delete">✕</button></div>
    <textarea class="bx" rows="4" placeholder="Rule text…">${esc(b.text)}</textarea></div>`).join("") : `<p class="muted">No custom blocks for ${SP === "chats" ? "Chats" : "Assistant"} yet.</p>`;
  $("#blkList").querySelectorAll("[data-mv]").forEach(b => b.onclick = () => { readBlocks(); const [i, d] = b.dataset.mv.split(",").map(Number), a = BL[SP], j = i + d; if (j < 0 || j >= a.length) return; [a[i], a[j]] = [a[j], a[i]]; drawBlocks(); });
  $("#blkList").querySelectorAll("[data-del]").forEach(b => b.onclick = () => { if (!confirm("Delete this block?")) return; readBlocks(); BL[SP].splice(+b.dataset.del, 1); drawBlocks(); });
  $("#builtin").textContent = SP === "assistant" ? BUILTIN.assistant : "Core rules (never fabricate, persona, corrections, creator line) + Accuracy mode when on:\n\n" + BUILTIN.accuracy;
}
$("#blkAdd").onclick = () => { readBlocks(); BL[SP].push({ title: "", text: "", on: true }); drawBlocks(); $("#blkList .blk:last-child .bx").focus(); };
$("#blkSave").onclick = async () => { readBlocks(); try { await api("/api/admin2/prompt", { blocks: BL }); toast("Instructions saved"); const d = await api("/api/admin2/prompt"); BL = d.blocks; drawBlocks(); preview(); } catch (e) { toast(e.message); } };
async function preview() { const d = await api("/api/admin2/prompt/preview?space=" + SP); $("#pv").textContent = d.prompt; $("#pvLen").textContent = `(${d.chars.toLocaleString()} chars)`; }
$("#pvBtn").onclick = preview;
loaders.prompt = async () => { const d = await api("/api/admin2/prompt"); BL = { chats: [], assistant: [], ...d.blocks }; BUILTIN = d.builtin; drawBlocks(); preview(); };

// (3) learning
function list(el, items, kind) {
  el.innerHTML = items.length ? items.map(x => `<div class="item" data-id="${x.id}"><span class="txt">${esc(x.text || `${x.title} · ${x.kind} · ${(x.chars || 0).toLocaleString()} chars`)}</span>
    ${kind !== "doc" ? `<button class="ic" data-ed aria-label="Edit">✎</button>` : ""}<button class="ic del" data-rm aria-label="Delete">✕</button></div>`).join("") : `<p class="muted">Nothing yet.</p>`;
  el.querySelectorAll("[data-rm]").forEach(b => b.onclick = async () => { if (!confirm("Delete?")) return; await api("/api/admin2/memory", { kind, action: "delete", id: +b.parentNode.dataset.id }).catch(e => toast(e.message)); loaders.memory(); });
  el.querySelectorAll("[data-ed]").forEach(b => b.onclick = async () => { const cur = b.parentNode.querySelector(".txt").textContent, t = prompt("Edit", cur); if (t == null || t.trim() === cur) return;
    await api("/api/admin2/memory", { kind, action: "edit", id: +b.parentNode.dataset.id, text: t }).catch(e => toast(e.message)); loaders.memory(); });
}
loaders.memory = async () => { const d = await api("/api/admin2/memory"); list($("#factList"), d.facts, "fact"); list($("#ruleList"), d.rules, "rule"); list($("#docList"), d.docs, "doc"); };
const addMem = (kind, inp) => async () => { if (!inp.value.trim()) return; await api("/api/admin2/memory", { kind, action: "add", text: inp.value }).catch(e => toast(e.message)); inp.value = ""; loaders.memory(); };
$("#factAdd").onclick = addMem("fact", $("#factNew")); $("#ruleAdd").onclick = addMem("rule", $("#ruleNew"));
$("#tGo").onclick = async () => { try { await api("/api/admin2/teach", { title: $("#tTitle").value, text: $("#tText").value }); $("#tText").value = $("#tTitle").value = ""; toast("Learned"); loaders.memory(); } catch (e) { toast(e.message); } };

// (4) connectors (existing owner-only /api/apps endpoints)
loaders.apps = async () => {
  const d = await api("/api/apps");
  $("#appList").innerHTML = d.apps.map(a => `<div class="app" data-id="${esc(a.id)}"><div class="ah"><span class="glyph">${esc(a.glyph)}</span><div><b>${esc(a.name)}</b><small class="muted">${esc(a.desc)}</small></div>
    <span class="tag ${a.connected ? "ok" : ""}">${a.connected ? "Connected" : "Off"}</span></div>
    ${a.auth === "keys" && !a.connected ? a.fields.map(f => `<input data-f="${esc(f.key)}" type="${f.secret ? "password" : "text"}" autocomplete="off" placeholder="${esc(f.label)}">`).join("") + `<button class="btn sm" data-conn>Connect</button>` : ""}
    ${a.connected && a.auth !== "native" ? `<button class="btn sm ghost" data-disc>Disconnect</button>` : ""}
    ${a.auth === "oauth_google" && !a.connected ? `<p class="muted">Connect Google from the Apps screen in the main app.</p>` : ""}
    ${a.tools.length ? `<details><summary>${a.tools.length} tools</summary>${a.tools.map(t => `<div class="tool">${esc(t.name)} ${t.write ? '<span class="tag">write · asks first</span>' : ""}</div>`).join("")}</details>` : ""}</div>`).join("");
  $("#appList").querySelectorAll("[data-conn]").forEach(b => b.onclick = async () => { const el = b.closest(".app"), fields = {}; el.querySelectorAll("[data-f]").forEach(i => fields[i.dataset.f] = i.value);
    try { const r = await api(`/api/apps/${el.dataset.id}/connect`, { fields }); toast(r.message); loaders.apps(); } catch (e) { toast(e.message); } });
  $("#appList").querySelectorAll("[data-disc]").forEach(b => b.onclick = async () => { if (!confirm("Disconnect?")) return; const el = b.closest(".app");
    try { const r = await api(`/api/apps/${el.dataset.id}/disconnect`, {}); toast(r.message); loaders.apps(); } catch (e) { toast(e.message); } });
};

// (5) code
let cm = null, curFile = "";
const modeFor = p => /\.py$/.test(p) ? "python" : /\.js$/.test(p) ? "javascript" : /\.json$/.test(p) ? { name: "javascript", json: true } : /\.css$/.test(p) ? "css" : /\.html?$/.test(p) ? "htmlmixed" : /\.md$/.test(p) ? "markdown" : /\.sh$/.test(p) ? "shell" : "text/plain";
async function openFile(p) {
  const d = await api("/api/admin2/file?path=" + encodeURIComponent(p)); curFile = d.path;
  if (!cm) cm = window.CodeMirror ? CodeMirror.fromTextArea($("#editor"), { lineNumbers: true, theme: "material-darker", indentUnit: 4, lineWrapping: false, viewportMargin: 50 }) : null;
  if (cm) { cm.setOption("mode", modeFor(p)); cm.setValue(d.text); cm.clearHistory(); } else $("#editor").value = d.text;
  const b = await api("/api/admin2/file/backups?path=" + encodeURIComponent(p));
  $("#bkSel").innerHTML = `<option value="">Revert to backup… (${b.backups.length})</option>` + b.backups.map(x => `<option>${esc(x)}</option>`).join("");
  $("#codeMsg").textContent = "";
}
loaders.code = async () => { if ($("#fileSel").options.length) return; const d = await api("/api/admin2/files");
  $("#fileSel").innerHTML = d.files.map(f => `<option value="${esc(f.path)}">${esc(f.path)}</option>`).join(""); $("#fileSel").value = d.files.some(f => f.path === "core.py") ? "core.py" : d.files[0]?.path; openFile($("#fileSel").value); };
$("#fileSel").onchange = e => openFile(e.target.value);
$("#saveBtn").onclick = async () => { const text = cm ? cm.getValue() : $("#editor").value;
  try { const r = await api("/api/admin2/file", { path: curFile, text }); $("#codeMsg").textContent = `✓ ${r.note} Backup: ${r.backup}`; toast("Saved"); openFile(curFile); } catch (e) { $("#codeMsg").textContent = "⚠️ " + e.message; } };
$("#bkSel").onchange = async e => { const b = e.target.value; if (!b) return; if (!confirm(`Revert ${curFile} to ${b}? (current version is backed up first)`)) { e.target.value = ""; return; }
  try { await api("/api/admin2/file/revert", { path: curFile, backup: b }); toast("Reverted"); openFile(curFile); } catch (err) { toast(err.message); e.target.value = ""; } };
$("#restartBtn").onclick = async () => { if (!confirm("Restart KairoAI now? If it doesn't come back healthy, recent edits are reverted automatically.")) return;
  try { const t0 = Date.now() / 1000; await api("/api/admin2/restart", {}); $("#codeMsg").textContent = "Restarting…";
    for (let i = 0; i < 40; i++) { await new Promise(r => setTimeout(r, 1500)); try { const r = await api("/api/admin2/restart/result"); if (r.mtime >= t0 - 1 && r.result) { $("#codeMsg").textContent = r.result === "ok" ? "✓ Restarted and healthy." : "⚠️ Health check failed: edits reverted and restarted."; return; } } catch {} }
    $("#codeMsg").textContent = "Still restarting… check Logs.";
  } catch (e) { toast(e.message); } };

// (6) logs
loaders.logs = async () => { const d = await api("/api/admin2/logs?n=200"); const el = $("#logs"); el.textContent = d.text; el.scrollTop = el.scrollHeight; };
$("#logBtn").onclick = loaders.logs;

const start = (location.hash || "#settings").slice(1); (document.querySelector(`#tabs [data-t="${start}"]`) || document.querySelector("#tabs button")).click();

// pending sign-up codes
async function loadSignups() {
  const el = document.getElementById("suList"); if (!el) return;
  try { const r = await fetch("/api/admin2/signups", { credentials: "same-origin", headers: { "X-KairoAI": "1" } }); const d = await r.json();
    el.innerHTML = d.pending && d.pending.length ? "" : '<p class="muted">No pending sign-ups.</p>';
    (d.pending || []).forEach(p => { const row = document.createElement("div"); row.className = "surow";
      row.innerHTML = '<div><b class="su-e"></b><span class="muted su-u"></span></div><div class="su-r"><code class="su-c"></code><span class="muted su-x"></span></div>';
      row.querySelector(".su-e").textContent = p.email; row.querySelector(".su-u").textContent = " @" + p.username;
      row.querySelector(".su-c").textContent = p.code || "expired"; row.querySelector(".su-x").textContent = p.code ? ` ${Math.ceil(p.expires_in / 60)} min left · ${p.tries} wrong` : " ask them to resend";
      el.appendChild(row); });
  } catch { el.textContent = "Couldn't load."; }
}
document.getElementById("suBtn").onclick = loadSignups; loadSignups();
