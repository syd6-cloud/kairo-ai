// KairoAI Grok-style settings shell. Wraps the existing #sheet groups into sub-pages.
(function () {
  const sh = document.getElementById("sheet"); if (!sh) return;
  const LS = (k, d) => { try { const v = localStorage.getItem("k2_" + k); return v === null ? d : JSON.parse(v); } catch { return d; } };
  const SV = (k, v) => { try { localStorage.setItem("k2_" + k, JSON.stringify(v)); } catch {} };
  const I = p => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${p}</svg>`;
  const IC = {
    app: I('<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>'),
    hap: I('<rect x="7" y="3" width="10" height="18" rx="2"/><path d="M3 8v8M21 8v8"/>'),
    bell: I('<path d="M6 8a6 6 0 1 1 12 0c0 7 3 8 3 8H3s3-1 3-8"/><path d="M10 20a2 2 0 0 0 4 0"/>'),
    wid: I('<rect x="3" y="3" width="7" height="7" rx="2"/><rect x="14" y="3" width="7" height="7" rx="2"/><rect x="3" y="14" width="7" height="7" rx="2"/><rect x="14" y="14" width="7" height="7" rx="2"/>'),
    lang: I('<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>'),
    cust: I('<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>'),
    bot: I('<rect x="4" y="8" width="16" height="12" rx="3"/><path d="M12 4v4M9 14h.01M15 14h.01"/>'),
    sk: I('<path d="M12 3l2.5 5 5.5.8-4 3.9.9 5.5L12 15.6 7.1 18.2 8 12.7 4 8.8 9.5 8z"/>'),
    con: I('<path d="M9 7V3M15 7V3M6 7h12v4a6 6 0 0 1-12 0zM12 17v4"/>'),
    mem: I('<path d="M12 3a7 7 0 0 0-4 12.7V19h8v-3.3A7 7 0 0 0 12 3zM9 22h6"/>'),
    adv: I('<path d="M4 6h16M4 12h16M4 18h16"/><circle cx="8" cy="6" r="2"/><circle cx="16" cy="12" r="2"/><circle cx="10" cy="18" r="2"/>'),
    kid: I('<circle cx="12" cy="8" r="4"/><path d="M5 21a7 7 0 0 1 14 0"/>'),
    shield: I('<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/>'),
    voice: I('<path d="M4 10v4M8 7v10M12 4v16M16 7v10M20 10v4"/>'),
    mic: I('<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>'),
    open: I('<circle cx="12" cy="12" r="9"/><path d="M8 12h8"/>'),
    share: I('<path d="M4 12v7a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-7M16 6l-4-4-4 4M12 2v13"/>'),
    data: I('<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>'),
    sto: I('<path d="M3 7l9-4 9 4-9 4zM3 12l9 4 9-4M3 17l9 4 9-4"/>'),
    star: I('<path d="M12 3l2.8 5.7 6.2.9-4.5 4.4 1 6.2L12 17.3 6.5 20.2l1-6.2L3 9.6l6.2-.9z"/>'),
    doc: I('<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9zM14 3v6h6M8 13h8M8 17h6"/>'),
    lock: I('<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>'),
    bug: I('<path d="M12 9v4M12 17h.01"/><path d="M10.3 3.9L2 18a2 2 0 0 0 1.7 3h16.6A2 2 0 0 0 22 18L13.7 3.9a2 2 0 0 0-3.4 0z"/>'),
    out: I('<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/>'),
    chev: '<svg class="k2chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M9 6l6 6-6 6"/></svg>',
    x: I('<path d="M6 6l12 12M18 6L6 18"/>'), back: I('<path d="M15 6l-6 6 6 6"/>'),
    search: I('<circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/>')
  };
  // tag existing groups by content
  const groups = [...sh.querySelectorAll(":scope > .group")];
  const pageOf = g => {
    if (g.querySelector("#voices")) return "voice"; if (g.querySelector("#apSw")) return "appearance";
    if (g.querySelector("#lockOn")) return "data"; if (g.querySelector("#pushOn")) return "notifications";
    if (g.querySelector("#myUsage")) return "storage"; if (g.querySelector("#kbOpen")) return "customize";
    if (g.querySelector("#facts")) return "memory"; if (g.classList.contains("owner-only")) return "advanced"; return "advanced";
  };
  groups.forEach(g => g.dataset.k2 = pageOf(g));
  const oldH = sh.querySelector(":scope > h2"); if (oldH) oldH.hidden = true;
  const lo = document.getElementById("logout"); if (lo) lo.dataset.k2 = "none";
  sh.classList.add("k2");
  const theme = () => LS("theme", "system");
  const applyTheme = () => { const t = theme(); document.documentElement.classList.toggle("th-light", t === "light"); document.documentElement.classList.toggle("th-dark", t === "dark"); };
  applyTheme();
  const row = (id, ic, label, right = "", extra = "") => `<button class="k2row" data-go="${id}" ${extra}><span class="k2ic">${IC[ic]}</span><span class="k2lb">${label}</span><span class="k2rt">${right}</span>${IC.chev}</button>`;
  const tog = (key, ic, label) => `<div class="k2row"><span class="k2ic">${IC[ic]}</span><span class="k2lb">${label}</span><label class="switch"><input type="checkbox" data-pref="${key}" ${LS(key, false) ? "checked" : ""}><i></i></label></div>`;
  const sec = (t, inner) => `${t ? `<div class="k2sh">${t}</div>` : ""}<div class="k2card">${inner}</div>`;
  const top = document.createElement("div"); top.className = "k2top";
  top.innerHTML = `<button class="k2x" aria-label="Close">${IC.x}</button><div class="k2title">Settings</div><span></span>`;
  sh.prepend(top);
  const main = document.createElement("div"); main.className = "k2main"; top.after(main);
  const sub = document.createElement("div"); sub.className = "k2sub"; sub.hidden = true; main.after(sub);
  const search = document.createElement("div"); search.className = "k2search";
  search.innerHTML = `${IC.search}<input id="k2q" placeholder="Search settings" autocomplete="off">`; sh.append(search);
  const VER = "1.4.1";
  const BRIEF = "You're my everyday task bot. Work on this end to end, and only come back to me when you need a decision or approval.\n\nGoal: [what you want done]\nContext: [relevant background, tools, or accounts]\nConstraints: [deadline, budget, things not to touch]\nOutput: [what the finished result should look like]\n\nHow to work:\n1. Restate the goal in one line and list your plan.\n2. Do the steps yourself, and note any assumptions you make.\n3. Ask me before anything irreversible, like sending, deleting, or spending.\n4. Finish with a short summary: what you did, what's left, what you need from me.";
  const dr = document.getElementById("drawer"); if (dr) dr.addEventListener("scroll", () => dr.classList.toggle("k2scrolled", dr.scrollTop > 40), { passive: true });
  function drawMain() {
    const nm = (window.ME && ME.name) || (typeof ME !== "undefined" && ME.name) || "You";
    const voice = (typeof S !== "undefined" && S && S.voice_id) || "";
    const tl = { system: "System", dark: "Dark", light: "Light" }[theme()];
    main.innerHTML =
      `<div class="k2prof"><div class="k2av">${(nm.trim()[0] || "K").toUpperCase()}</div><div><div class="k2nm"></div><div class="k2em">${(typeof ME !== "undefined" && ME.owner) ? "Owner · KairoAI" : "KairoAI account"}</div></div></div>` +
      sec("App", row("appearance", "app", "Appearance", tl) + tog("haptics", "hap", "Haptics") + row("notifications", "bell", "Notifications") + row("widget", "wid", "Widget") + row("language", "lang", "App Language", "English")) +
      sec("Kairo", row("customize", "cust", "Customize Kairo") + row("bot", "bot", "Bot") + row("skills", "sk", "Skills") + row("connectors", "con", "Connectors") + row("memory", "mem", "Memory") + row("advanced", "adv", "Advanced")) +
      sec("Safety", tog("kids", "kid", "Kids Mode") + row("nsfw", "shield", "NSFW Preferences")) +
      sec("Voice", row("voice", "voice", "Voice", voice) + row("dictation", "mic", "Dictation") + tog("openvoice", "open", "Open App in Voice Mode")) +
      sec("Data &amp; information", row("shared", "share", "Shared Conversations") + row("data", "data", "Data Controls") + row("storage", "sto", "Storage")) +
      sec("About", row("rate", "star", "Rate the App") + row("terms", "doc", "Terms of Use") + row("privacy", "lock", "Privacy Policy")) +
      sec("", row("report", "bug", "Report a Problem")) +
      sec("", `<button class="k2row k2red" data-go="signout"><span class="k2ic">${IC.out}</span><span class="k2lb">Sign Out</span></button>`) +
      `<div class="k2ver">VERSION ${VER}</div>`;
    main.querySelector(".k2nm").textContent = nm;
  }
  const TITLES = { appearance: "Appearance", notifications: "Notifications", widget: "Widget", language: "App Language", customize: "Customize Kairo", bot: "Bot", skills: "Skills", connectors: "Connectors", memory: "Memory", advanced: "Advanced", nsfw: "NSFW Preferences", voice: "Voice", dictation: "Dictation", shared: "Shared Conversations", data: "Data Controls", storage: "Storage", report: "Report a Problem" };
  const soon = t => `<div class="k2card k2note">${t}</div>`;
  let page = null;
  function show(p) {
    page = p; const isMain = !p;
    main.hidden = !isMain; sub.hidden = isMain; search.hidden = !isMain;
    top.querySelector(".k2title").textContent = isMain ? "Settings" : TITLES[p] || "";
    top.querySelector(".k2x").innerHTML = isMain ? IC.x : IC.back;
    groups.forEach(g => g.hidden = g.dataset.k2 !== p);
    sub.innerHTML = "";
    const extra = {
      appearance: `<div class="k2sh">Theme</div><div class="k2card">${["system", "dark", "light"].map(t => `<button class="k2row" data-theme="${t}"><span class="k2lb">${t[0].toUpperCase() + t.slice(1)}</span><span class="k2rt">${theme() === t ? "✓" : ""}</span></button>`).join("")}</div>`,
      widget: soon("Home-screen widgets are coming soon. For now, add KairoAI to your home screen from your browser's Share menu."),
      language: `<div class="k2card"><div class="k2row"><span class="k2lb">English</span><span class="k2rt">✓</span></div></div>` + soon("More languages coming soon. You can already chat with Kairo in any language."),
      bot: `<div class="k2sh">Assistant brief</div><div class="k2card"><pre class="k2pre" id="k2brief"></pre></div><div class="k2card"><button class="k2row" data-act="copybrief"><span class="k2lb">Copy brief</span></button><button class="k2row" data-act="usebrief"><span class="k2lb">Use as starter message</span>${IC.chev}</button></div>` + soon("Chats in the Assistant space already follow this way of working."),
      skills: soon("Kairo can search the web, read files and photos, make documents and images, and set reminders. Custom skills are coming soon."),
      connectors: `<div class="k2card"><button class="k2row" data-act="apps"><span class="k2lb">Manage connected apps</span>${IC.chev}</button></div>`,
      customize: "", memory: `<div class="k2card"><button class="k2row" data-act="rems"><span class="k2lb">Reminders</span>${IC.chev}</button></div>`,
      advanced: (typeof ME !== "undefined" && ME.owner) ? "" : soon("No advanced options for your account yet."),
      nsfw: soon("Explicit content is off for all KairoAI accounts." + (LS("kids", false) ? " Kids Mode is on." : "")),
      dictation: soon("Tap the mic in the chat bar to dictate. Dictation uses your device's speech recognition."),
      shared: soon("You haven't shared any conversations."),
      data: "", storage: `<div class="k2card"><div class="k2row"><span class="k2lb">Saved on this device</span><span class="k2rt" id="k2sto">…</span></div></div>`,
      report: `<div class="k2card"><button class="k2row" data-act="mail"><span class="k2lb">Email a problem report</span>${IC.chev}</button></div>`
    }[p];
    if (extra) sub.innerHTML = extra;
    const bp = document.getElementById("k2brief"); if (bp) bp.textContent = BRIEF;
    if (p === "storage" && navigator.storage && navigator.storage.estimate) navigator.storage.estimate().then(e => { const el = document.getElementById("k2sto"); if (el) el.textContent = (e.usage / 1048576).toFixed(1) + " MB"; });
    sh.scrollTop = 0;
  }
  const kairoMail = "mailto:?subject=" + encodeURIComponent("KairoAI problem report");
  sh.addEventListener("click", async e => {
    const x = e.target.closest(".k2x"); if (x) { page ? show(null) : closeSheets(); return; }
    const th = e.target.closest("[data-theme]"); if (th) { SV("theme", th.dataset.theme); applyTheme(); show("appearance"); drawMain(); return; }
    const a = e.target.closest("[data-act]");
    if (a) { const k = a.dataset.act; if (k === "apps" && typeof openApps === "function") openApps(); else if (k === "rems") { closeSheets(); openSheet("#remSheet"); loadSettings(); } else if (k === "copybrief") { navigator.clipboard && navigator.clipboard.writeText(BRIEF).then(() => { a.querySelector(".k2lb").textContent = "Copied ✓"; }); } else if (k === "usebrief") { closeSheets(); const ia = document.getElementById("segAsst"); if (ia && !ia.classList.contains("on")) ia.click(); const t = document.getElementById("input"); if (t) { t.value = BRIEF; t.dispatchEvent(new Event("input", { bubbles: true })); t.focus(); } } else if (k === "mail") location.href = kairoMail; return; }
    const r = e.target.closest("[data-go]"); if (!r) return;
    const g = r.dataset.go;
    if (navigator.vibrate && LS("haptics", false)) navigator.vibrate(8);
    if (g === "signout") { document.getElementById("logout").click(); return; }
    if (g === "terms") { window.open("/terms.html", "_blank"); return; }
    if (g === "privacy") { window.open("/privacy.html", "_blank"); return; }
    if (g === "rate") { location.href = "mailto:?subject=" + encodeURIComponent("KairoAI feedback"); return; }
    show(g);
  });
  sh.addEventListener("change", e => { const k = e.target.dataset && e.target.dataset.pref; if (k) { SV(k, e.target.checked); if (k === "haptics" && e.target.checked && navigator.vibrate) navigator.vibrate(10); } });
  document.addEventListener("input", e => {
    if (e.target.id !== "k2q") return; const q = e.target.value.trim().toLowerCase();
    main.querySelectorAll(".k2row").forEach(r => r.style.display = !q || r.textContent.toLowerCase().includes(q) ? "" : "none");
    main.querySelectorAll(".k2card").forEach(c => c.style.display = [...c.querySelectorAll(".k2row")].some(r => r.style.display !== "none") ? "" : "none");
    main.querySelectorAll(".k2sh").forEach(h => { const c = h.nextElementSibling; h.style.display = c && c.style.display === "none" ? "none" : ""; });
  });
  // re-render each time the sheet opens
  new MutationObserver(() => { if (!sh.hidden) { drawMain(); show(null); const q = document.getElementById("k2q"); if (q) q.value = ""; } }).observe(sh, { attributes: true, attributeFilter: ["hidden"] });
  // refresh voice name after settings load
  const ls = window.loadSettings; setInterval(() => { if (!sh.hidden && !page) { const v = typeof S !== "undefined" && S && S.voice_id; const el = main.querySelector('[data-go="voice"] .k2rt'); if (el && v && el.textContent !== v) el.textContent = v; } }, 600);
  // open in voice mode
  if (LS("openvoice", false)) window.addEventListener("load", () => setTimeout(() => { const b = document.getElementById("voiceBtn") || document.querySelector("[data-voice-open]"); if (b && !document.getElementById("app").hidden) b.click(); }, 1500));
})();
