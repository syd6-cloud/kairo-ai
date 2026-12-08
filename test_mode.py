"""Offline test: runs every handler against mocks (fake Gemini, fake systemctl, temp DBs). No network, no secrets.
Run: KAIRO_HOME=/tmp/x venv/bin/python test_mode.py"""
import os, re, json, sqlite3, tempfile, time, datetime as dt
tmp = tempfile.mkdtemp(); os.environ["KAIRO_HOME"] = tmp
open(os.path.join(tmp, "HANDOVER.md"), "w").write("# Handover\nTest handover.")
from core import Core, TZ

class FakeLLM:
    def __init__(self): self.calls = []
    def generate(self, model, contents, system=None, search=False, json_mode=False):
        self.calls.append(dict(model=model, search=search, json=json_mode, system=system, contents=contents))
        if model == "bad-model": raise Exception("404 model not found")
        last = contents[-1]["parts"]
        txt = " ".join(p.get("text", "") for p in last)
        if json_mode:
            when = (dt.datetime.now(TZ) + dt.timedelta(minutes=5)).isoformat()
            return json.dumps({"is_reminder": "remind" in txt.lower(), "when": when, "text": "call mum"}), {"prompt": 10, "output": 5, "total": 15}
        if any("inline_data" in p for p in last) and "Transcribe" in txt: return "what is the price of iphone 15", {"total": 20, "prompt": 15, "output": 5}
        return f"ANSWER(search={search})", {"prompt": 100, "output": 50, "total": 150}
    script = []
    def generate_tools(self, model, contents, system=None, decls=()):
        if "bad" in model: raise RuntimeError("404 model not found")
        self.calls.append(dict(model=model, decls=[d["name"] for d in decls], contents=contents, system=system))
        last = contents[-1]["parts"]
        if any("function_response" in p for p in last): return "TOOLS_DONE " + json.dumps(last[0]["function_response"]["response"]), {"total": 10}, []
        if self.script: return "", {"total": 10}, [self.script.pop(0)]
        txt, u = self.generate(model, contents, system); self.calls[-1]["decls"] = [d["name"] for d in decls]
        return txt, u, []

runs = []; tts_calls = []
def fake_run(cmd): runs.append(cmd); return "active\n" if "is-active" in cmd else "2026-10-18 log line password=abc\n"
import connectors as C
from cryptography.fernet import Fernet
vault = C.Vault(Fernet.generate_key())
calls_made = []
mock_app = C.Connector("mockapp", "Mock App", "MA", "test connector", [("token", "Token", True)], tools=[
    C.Tool("read_stuff", "Read stuff", C.obj(), False, lambda c, a, x: (calls_made.append(("read", c["token"])), {"items": [1, 2]})[1]),
    C.Tool("send_stuff", "Send stuff", C.obj({"to": C.S("to")}, ["to"]), True, lambda c, a, x: (calls_made.append(("send", a["to"])), {"sent": True})[1]),
])
mock_app.test = lambda cfg: "mockuser" if cfg["token"] == "good-token-123" else (_ for _ in ()).throw(RuntimeError("401 bad token good-token-123"))
class FakeMCP:
    def __init__(self, url, token): self.token = token
    def list_tools(self): return [{"name": "lookup", "description": "Look up", "annotations": {"readOnlyHint": True}}, {"name": "delete_all", "description": "Delete"}]
    def call(self, name, args): calls_made.append(("mcp", name, self.token)); return {"text": "mcp ok"}

llm = FakeLLM(); OWNER = 111
open("/tmp/fake.mp3", "wb").write(b"\xff" * 2000)
core = Core(OWNER, llm, runner=fake_run, fetcher=lambda u: "Example page text about perfume", tts=lambda t, v: (tts_calls.append(v), "/tmp/fake.mp3")[1],
            backup_dir=os.path.join(tmp, "bk"), vault=vault, registry={"mockapp": mock_app, "telegram": C.telegram}, mcp_factory=FakeMCP)
ok = 0
def check(name, cond):
    global ok; print(("PASS " if cond else "FAIL ") + name); ok += bool(cond); assert cond, name

check("stranger refused", core.handle_text(999, "hi")[0].text == core.REFUSAL)
check("stranger cmd refused", core.cmd(999, "restart", "caddy")[0].text == core.REFUSAL)
check("chat works", core.handle_text(OWNER, "hello")[0].text.startswith(("ANSWER(search=False)", "PLAIN")))
check("price triggers search", "search=True" in core.handle_text(OWNER, "price of iphone 15 in naira")[0].text)
core.cmd(OWNER, "remember", "My business is Example Bakery")
check("fact in system prompt", "Example Bakery" in (core.handle_text(OWNER, "who am i") and llm.calls[-1]["system"]))
check("handover in prompt", "Test handover" in llm.calls[-1]["system"])
check("history sent", len(llm.calls[-1]["contents"]) > 2)
check("forget", "Forgot" in core.cmd(OWNER, "forget", "1")[0].text and core.facts(OWNER) == [])
check("link fetched", "perfume" in json.dumps(core.handle_text(OWNER, "summarise https://example.com") and llm.calls[-1]["contents"][-1]))
check("photo", core.handle_media(OWNER, b"\xff\xd8", "image/jpeg", "what is this")[0].text.startswith("ANSWER"))
check("pdf", core.handle_media(OWNER, b"%PDF", "application/pdf")[0].text.startswith("ANSWER"))
v = core.handle_media(OWNER, b"OggS", "audio/ogg")
check("voice transcribed + answered", "iphone" in v[0].text and "search=True" in v[1].text)
core.cmd(OWNER, "voice", "on")
check("voice reply", any(r.voice_path for r in core.handle_text(OWNER, "hi")))
check("default voice A", tts_calls[-1] == "en-US-AndrewNeural")
check("set voice E", "French" in core.cmd(OWNER, "voice", "e")[0].text)
core.handle_text(OWNER, "salut"); check("voice E used", tts_calls[-1] == "fr-FR-DeniseNeural")
check("voice persists", Core(OWNER, llm, runner=fake_run, vault=vault, registry={}).uget(OWNER, "voice_id") == "E")
check("voices list", "▶ E" in core.cmd(OWNER, "voices", "")[0].text)
core.cmd(OWNER, "voice", "off")
check("remind 2h", "Reminder #" in core.cmd(OWNER, "remind", "2h drink water")[0].text)
check("bad remind usage", "Usage" in core.cmd(OWNER, "remind", "")[0].text)
check("natural reminder", "Reminder #" in core.handle_text(OWNER, "remind me in 5 minutes to call mum")[0].text)
core.db.execute("update reminders set due=0 where text='drink water'"); core.db.commit()
check("due reminder fires", core.due_reminders() == [(OWNER, "⏰ Reminder: drink water")])
check("reminders persist", "call mum" in Core(OWNER, llm, runner=fake_run, vault=vault, registry={}).cmd(OWNER, "reminders", "")[0].text)
check("tr", core.cmd(OWNER, "tr", "fr good morning")[0].text.startswith("ANSWER") and "French" in json.dumps(llm.calls[-1]["contents"]))
check("model set", "set to" in core.cmd(OWNER, "model", "website gemini-3.8-flash")[0].text and core.models()["website"] == "gemini-3.8-flash")
core.cmd(OWNER, "model", "chat bad-model")
check("model fallback", core.handle_text(OWNER, "hello")[0].text.startswith("ANSWER") and llm.calls[-1]["model"] != "bad-model")
core.cmd(OWNER, "model", "reset")
check("usage", "tokens" in core.cmd(OWNER, "usage", "")[0].text)
core.cmd(OWNER, "usage", "cap 10")
check("cap enforced", "cap reached" in core.handle_text(OWNER, "hello")[0].text)
core.cmd(OWNER, "usage", "cap 0")
st = core.cmd(OWNER, "status", "")[0].text
check("status is KairoAI-only", "kairo" in st and not any(s in st.lower() for s in ("otherapp", "othershop", "othersite", "caddy")))
for svc in ("caddy", "othersite-bot", "othersite-web", "othershop", "otherapp", "sshd"):
    check(f"restart {svc} refused", "Allowed" in core.cmd(OWNER, "restart", svc)[0].text)
    check(f"logs {svc} refused", "Allowed" in core.cmd(OWNER, "logs", svc)[0].text)
r = core.cmd(OWNER, "restart", "kairo-web")[0]
check("restart asks confirmation", r.buttons and not any("restart" in x for x in runs))
check("stranger cannot press", core.callback(999, r.buttons[0][1])[0].text == core.REFUSAL)
check("confirm restarts", "Restarting kairo-web" in core.callback(OWNER, r.buttons[0][1])[0].text and ["systemctl", "--no-block", "restart", "kairo-web"] in runs)
check("button single-use", "expired" in core.callback(OWNER, r.buttons[0][1])[0].text)
r = core.cmd(OWNER, "restart", "kairo")[0]
check("cancel", core.callback(OWNER, r.buttons[1][1])[0].text == "Cancelled.")
check("logs redacted", "password=***" in core.cmd(OWNER, "logs", "kairo")[0].text)
r = core.cmd(OWNER, "backup", "")[0]
check("backup", "Backup saved" in core.callback(OWNER, r.buttons[0][1])[0].text)
import tarfile, glob
names = tarfile.open(sorted(glob.glob(os.path.join(tmp, "bk", "backup-*.tgz")))[-1]).getnames()
check("backup only KairoAI data", names and all(n.startswith(("db", "files" + tmp)) for n in names) and not any(s in " ".join(names) for s in ("othershop", "otherapp", "othersite", "www", "caddy")))
import inspect, core as coremod
src = inspect.getsource(coremod)
check("core never references site paths", not any(s in src for s in ("/opt/othershop", "/opt/otherapp", "/opt/othersite", "/var/www", "/etc/caddy", "mon_checks")))

# ---------- connected apps ----------
check("no tools before connecting", core.tool_decls() == [])
check("stranger cannot use /apps", core.cmd(999, "apps", "")[0].text == core.REFUSAL)
bad = core.cmd(OWNER, "apps", "connect mockapp token=wrong")[0].text
check("bad token rejected", "Could not connect" in bad)
check("connected", "connected as mockuser" in core.cmd(OWNER, "apps", "connect mockapp token=good-token-123")[0].text)
raw = core.db.execute("select enc from connections where id='mockapp'").fetchone()[0]
check("token encrypted at rest", "good-token-123" not in raw and vault.dec(raw)["token"] == "good-token-123")
check("apps list shows connected", any(a["id"] == "mockapp" and a["connected"] for a in core.apps_list()))
check("apps list never returns secrets", "good-token-123" not in json.dumps(core.apps_list()))
check("tools exposed to model", sorted(d["name"] for d in core.tool_decls()) == ["mockapp__read_stuff", "mockapp__send_stuff"])
llm.script = [{"name": "mockapp__read_stuff", "args": {}}]
out = core.handle_text(OWNER, "what stuff do I have?")
check("read tool runs without confirmation", out[0].text.startswith("TOOLS_DONE") and ("read", "good-token-123") in calls_made)
llm.script = [{"name": "mockapp__send_stuff", "args": {"to": "tunde"}}]
out = core.handle_text(OWNER, "send stuff to tunde")
check("write tool asks confirmation", out[0].buttons and "send_stuff" in out[0].text and ("send", "tunde") not in calls_made)
try: core.run_tool("mockapp__send_stuff", {"to": "x"}); check("write blocked without confirm", False)
except PermissionError: check("write blocked without confirm", True)
check("stranger cannot confirm tool", core.callback(999, out[0].buttons[0][1])[0].text == core.REFUSAL)
check("confirm runs write tool", "Done" in core.callback(OWNER, out[0].buttons[0][1])[0].text and ("send", "tunde") in calls_made)
check("tool confirm single-use", "expired" in core.callback(OWNER, out[0].buttons[0][1])[0].text)
llm.script = [{"name": "mockapp__send_stuff", "args": {"to": "bola"}}]
out = core.handle_text(OWNER, "send stuff to bola")
check("cancel write tool", core.callback(OWNER, out[0].buttons[1][1])[0].text == "Cancelled." and ("send", "bola") not in calls_made)
core.cmd(OWNER, "apps", "disable mockapp read_stuff")
check("disabled tool hidden", "mockapp__read_stuff" not in [d["name"] for d in core.tool_decls()])
llm.script = [{"name": "mockapp__read_stuff", "args": {}}]
n = len(calls_made); core.handle_text(OWNER, "read stuff")
check("disabled tool not run", len(calls_made) == n)
core.cmd(OWNER, "apps", "enable mockapp read_stuff")
mock_app.tools[0].fn = lambda c, a, x: (_ for _ in ()).throw(RuntimeError("server said token good-token-123 invalid"))
try: core.run_tool("mockapp__read_stuff", {}); check("errors redact tokens", False)
except RuntimeError as e: check("errors redact tokens", "good-token-123" not in str(e))
# MCP
msg = core.cmd(OWNER, "apps", "mcp Docs https://mcp.example.com/mcp sekret-token-999")[0].text
check("mcp discovered", "found 2 tools" in msg)
names = [d["name"] for d in core.tool_decls()]
check("mcp read tool on, write tool off by default", "mcp_docs__lookup" in names and "mcp_docs__delete_all" not in names)
check("mcp http url rejected", "https" in core.cmd(OWNER, "apps", "mcp Bad http://evil.example/mcp")[0].text)
check("mcp read runs", core.run_tool("mcp_docs__lookup", {}) == {"text": "mcp ok"} and ("mcp", "lookup", "sekret-token-999") in calls_made)
core.cmd(OWNER, "apps", "enable mcp_docs delete_all")
llm.script = [{"name": "mcp_docs__delete_all", "args": {}}]
out = core.handle_text(OWNER, "delete everything in docs")
check("mcp write needs confirmation", bool(out[0].buttons) and ("mcp", "delete_all", "sekret-token-999") not in calls_made)
core.callback(OWNER, out[0].buttons[1][1])
check("google login needs client + domain", "client" in core.cmd(OWNER, "apps", "google login")[0].text)
check("disconnect deletes token", "Disconnected" in core.cmd(OWNER, "apps", "disconnect mockapp")[0].text and not core.db.execute("select 1 from connections where id='mockapp'").fetchone())
check("tools gone after disconnect", not any(d["name"].startswith("mockapp") for d in core.tool_decls()))
check("no vault -> connect refused", "CONNECTOR_KEY" in Core(OWNER, llm, runner=fake_run, registry={"mockapp": mock_app}).cmd(OWNER, "apps", "connect mockapp token=good-token-123")[0].text)



# ---------- multi-user (default OPEN self-signup) ----------
check("default access mode is open", core.access_mode() == "open")
st, reps = core.register(500, "Ada", "telegram")
check("open signup active immediately", st == "active" and reps == [])
check("new user can chat straight away", core.handle_text(500, "hello from ada")[0].text.startswith(("ANSWER", "PLAIN")))
check("user prompt has no owner context", "Test handover" not in llm.calls[-1]["system"] and "owner's personal" not in llm.calls[-1]["system"])
check("user gets no connector tools", not any("__" in d or d == "run_python" for d in llm.calls[-1].get("decls", [])) and "make_chart" in llm.calls[-1].get("decls", []))
core.cmd(500, "remember", "I like jollof")
check("memory is per-user", "I like jollof" not in json.dumps(core.facts(OWNER)) and core.facts(500) == ["I like jollof"])
check("history is per-user", all(u == 500 for (u,) in core.db.execute("select uid from history where text='hello from ada'")))
for c_ in ("restart", "logs", "backup", "apps", "model", "users", "ban", "access", "invite", "cap", "status"):
    check(f"user blocked from /{c_}", "only for the bot owner" in core.cmd(500, c_, "kairo")[0].text)
core.cmd(500, "voice", "B")
check("voice choice per-user", core.uget(500, "voice_id") == "B" and core.uget(OWNER, "voice_id") == "E")
check("user usage shows own count", "of 30 messages" in core.cmd(500, "usage", "")[0].text)
core._rate.clear()

core._rate[500] = [time.time()] * 8
check("rate limit", "too fast" in core.handle_text(500, "spam")[0].text)
core._rate.clear()
core.db.execute("update usage_user set msgs=30 where uid=500"); core.db.commit()
check("per-user daily cap 30", "limit of 30" in core.handle_text(500, "more")[0].text)
check("owner not capped by message caps", not core.gate(OWNER))
core.register(502, "Bee", "telegram"); core.cmd(OWNER, "cap", "global 1")
check("global cap", "daily limit" in core.handle_text(502, "hi")[0].text)
core.cmd(OWNER, "cap", "global 1000")
check("ban", "Banned" in core.cmd(OWNER, "ban", "502")[0].text and "removed" in core.handle_text(502, "hi")[0].text)
check("owner can't be banned", "No such" in core.cmd(OWNER, "ban", str(OWNER))[0].text)
check("unban", "Unbanned" in core.cmd(OWNER, "unban", "502")[0].text and core.allowed(502))
core.cmd(OWNER, "access", "approval")
st, reps = core.register(503, "Cy", "telegram")
check("approval mode -> pending + owner notified", st == "pending" and reps and reps[0].to == OWNER and reps[0].buttons)
check("pending user can't chat", "waiting for approval" in core.handle_text(503, "hi")[0].text)
check("non-owner can't approve", core.callback(500, reps[0].buttons[0][1])[0].text in (core.REFUSAL,))
r = core.callback(OWNER, reps[0].buttons[0][1])
check("owner approves via button", "Approved" in r[0].text and any(x.to == 503 for x in r) and core.allowed(503))
core.cmd(OWNER, "access", "invite")
check("invite mode needs code", core.register(504, "Di")[0] == "needs_invite" and not core.user(504))
code = core.cmd(OWNER, "invite", "")[0].text.split(": ")[1].split()[0]
check("valid invite works", core.register(504, "Di", invite=code)[0] == "active")
check("invite single-use", core.register(505, "Ed", invite=code)[0] == "needs_invite")
core.cmd(OWNER, "access", "open")
core.db.execute("insert into reminders(uid,due,text,created) values(-7,0,'web ping',0)"); core.db.commit()
core.due_reminders()
check("web user reminder lands in history", core.db.execute("select 1 from history where uid=-7 and text like '%web ping%'").fetchone())


# ---------- xAI (Grok) provider, mocked HTTP ----------
import httpx, llm as L
seen = []
def xai_handler(req):
    seen.append(req)
    if req.url.path.endswith("/stt"):
        return httpx.Response(200, json={"text": "bonjour KairoAI", "language": "fr"})
    body = json.loads(req.content)
    tools = [t.get("type") for t in body.get("tools", [])]
    if "function" in tools and not any(i.get("type") == "function_call_output" for i in body["input"] if isinstance(i, dict)):
        return httpx.Response(200, json={"output": [{"type": "function_call", "name": body["tools"][0]["name"], "arguments": "{\"to\": \"tunde\"}", "call_id": "call_1"}], "usage": {"input_tokens": 50, "output_tokens": 5, "total_tokens": 55}})
    txt = "grok says hi" + (" (searched)" if "web_search" in tools else "")
    ann = [{"type": "url_citation", "url": "https://jiji.ng/x"}] if "web_search" in tools else []
    return httpx.Response(200, json={"output": [{"type": "message", "content": [{"type": "output_text", "text": txt, "annotations": ann}]}], "usage": {"input_tokens": 40, "output_tokens": 10, "total_tokens": 50}})
xai = L.XaiLLM("xai-test-key", http=httpx.Client(transport=httpx.MockTransport(xai_handler)))
t_, u_ = xai.generate("grok-4.20-0309-non-reasoning", [{"role": "user", "parts": [{"text": "hi"}]}], system="sys")
check("xai chat", t_ == "grok says hi" and u_["total"] == 50 and seen[-1].headers["authorization"] == "Bearer xai-test-key" and seen[-1].url.path == "/v1/responses")
t_, _ = xai.generate("grok-4.20-0309-non-reasoning", [{"role": "user", "parts": [{"text": "price of iphone"}]}], search=True)
check("xai web search + sources", "(searched)" in t_ and "jiji.ng" in t_)
xai.generate("m", [{"role": "user", "parts": [{"inline_data": {"mime_type": "image/jpeg", "data": b"\xff\xd8"}}, {"text": "what is this"}]}])
check("xai vision sends input_image", "input_image" in seen[-1].content.decode() and "data:image/jpeg;base64" in seen[-1].content.decode())
_, _, calls_ = xai.generate_tools("m", [{"role": "user", "parts": [{"text": "send"}]}], decls=[{"name": "mockapp__send_stuff", "description": "d", "parameters": C.obj()}])
check("xai function call parsed", calls_ == [{"name": "mockapp__send_stuff", "args": {"to": "tunde"}, "id": "call_1"}])
t_, _, c2 = xai.generate_tools("m", [{"role": "user", "parts": [{"text": "send"}]}, {"role": "model", "parts": [{"function_call": calls_[0]}]},
                                      {"role": "user", "parts": [{"function_response": {"name": "mockapp__send_stuff", "id": "call_1", "response": {"ok": 1}}}]}], decls=[{"name": "mockapp__send_stuff", "description": "d", "parameters": C.obj()}])
check("xai function result round-trip", c2 == [] and t_ == "grok says hi" and "call_1" in seen[-1].content.decode())
check("xai STT", xai.transcribe(b"OggS", "audio/ogg") == "bonjour KairoAI" and seen[-1].url.path == "/v1/stt")
class Boom:
    def generate(self, *a, **k): raise RuntimeError("xai down")
    def generate_tools(self, *a, **k): raise RuntimeError("xai down")
fb = L.FallbackLLM(Boom(), FakeLLM(), "gemini-3.5-flash-lite")
check("fallback to Gemini when Grok fails", fb.generate("grok-x", [{"role": "user", "parts": [{"text": "hi"}]}])[0].startswith("ANSWER"))
env = {"XAI_API_KEY": "k", "GEMINI_API_KEY": "g"}
_, dm, prov = L.make_llm(env); check("default provider xai when key set", prov == "xai" and dm == L.XAI_DEFAULT_MODEL)
_, dm, prov = L.make_llm({**env, "LLM_PROVIDER": "gemini"}); check("LLM_PROVIDER=gemini honoured", prov == "gemini")
_, dm, prov = L.make_llm({"GEMINI_API_KEY": "g"}); check("gemini when no xai key", prov == "gemini")
xcore = Core(OWNER, L.FallbackLLM(xai), runner=fake_run, vault=vault, registry={}, default_model=L.XAI_DEFAULT_MODEL, db_path=os.path.join(tmp, "x.db"))
check("core uses grok model by default", xcore.models()["chat"] == L.XAI_DEFAULT_MODEL and xcore.fallbacks == [])
v = xcore.handle_media(OWNER, b"OggS", "audio/ogg")
check("voice note via xAI STT", "bonjour KairoAI" in v[0].text and any(r.url.path == "/v1/stt" for r in seen))

# ---------------- makers / builtin tools ----------------
import makers as MK, io, shutil as _sh
F = MK.Files(os.path.join(tmp, "files_t"))
p = MK.make_chart(F, 7, "Sales", "bar", ["a", "b"], [{"name": "x", "values": [1, 2]}]); check("chart png", open(p, "rb").read(4) == b"\x89PNG")
for ct in ("line", "pie", "scatter"): MK.make_chart(F, 7, "c", ct, ["a", "b"], [{"values": [1, 2]}])
check("chart types ok", True)
for fmt, sig in (("docx", b"PK"), ("pdf", b"%PDF"), ("txt", b"# H"), ("md", b"# H")):
    p = MK.make_document(F, 7, "Doc ñ", "# Hello ₦\n- point\nText", fmt); check(f"document {fmt}", open(p, "rb").read()[:len(sig)] == sig[:len(sig)] if fmt in ("docx", "pdf") else open(p, "rb").read().startswith(b"# H") or b"Hello" in open(p, "rb").read())
p = MK.make_spreadsheet(F, 7, "S", ["a", "b"], [[1, 2], [3, 4]]); check("xlsx", open(p, "rb").read(2) == b"PK")
p = MK.make_spreadsheet(F, 7, "S", ["a", "b"], [[1, 2]], "csv"); check("csv", open(p).read().startswith("a,b"))
p = MK.make_slides(F, 7, "Deck", [{"title": "One", "bullets": ["x"], "notes": "n"}]); check("pptx", open(p, "rb").read(2) == b"PK")
p = MK.make_webpage(F, 7, "Page", "<p>hi</p>"); check("html page", "<p>hi</p>" in open(p).read())
p = MK.make_ics(F, 7, "Meet", "2026-10-20T15:00:00+01:00", location="Ikeja"); check("ics", "BEGIN:VEVENT" in open(p).read() and "Meet" in open(p).read())
p = MK.make_diagram(F, 7, "Flow", "mermaid", "graph TD; A-->B"); check("mermaid diagram html", "A--&gt;B" in open(p).read() or "A-->B" in open(p).read())
if _sh.which("dot"):
    p = MK.make_diagram(F, 7, "G", "graphviz", "digraph{a->b}"); check("graphviz png", open(p, "rb").read(4) == b"\x89PNG")
else: print("SKIP graphviz (dot not installed)")
check("files stay in per-user folder", os.path.dirname(p) == F.dir(7) and F.path(8, os.path.basename(p)) is None)
check("traversal guard", F.path(7, "../8/x") is None and F.path(7, "/etc/passwd") is None)
big = F.new(7, "big.bin"); open(big, "wb").write(b"0" * (MK.MAX_FILE + 1))
try: F.finish(7, big); check("size limit", False)
except ValueError: check("size limit", not os.path.exists(big))
old = MK.MAX_USER_BYTES; MK.MAX_USER_BYTES = 1000
a1 = F.new(9, "a.txt"); open(a1, "w").write("x" * 800); F.finish(9, a1); time.sleep(0.01)
a2 = F.new(9, "b.txt"); open(a2, "w").write("x" * 800); F.finish(9, a2); MK.MAX_USER_BYTES = old
check("per-user quota prunes oldest", not os.path.exists(a1) and os.path.exists(a2))
csvt = MK.analyze_table(b"city,sales\nLagos,10\nAbuja,20\n", "text/csv", "d.csv"); check("analyze csv", "2 rows" in csvt and "sales" in csvt)
xl = MK.make_spreadsheet(F, 7, "S", ["n"], [[1], [2], [3]]); check("analyze xlsx", "3 rows" in MK.analyze_table(open(xl, "rb").read(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "s.xlsx"))
try:
    from PIL import Image; from pillow_heif import register_heif_opener; register_heif_opener()
    bb = io.BytesIO(); Image.new("RGB", (20, 20), "red").save(bb, "HEIF")
    check("heic → jpeg", MK.heic_to_jpeg(bb.getvalue())[:3] == b"\xff\xd8\xff")
    hc = core.handle_media(OWNER, bb.getvalue(), "image/heic", "what is this")
    check("heic photo accepted by core", hc and "⚠️" not in hc[0].text and any("image/jpeg" in json.dumps(c, default=str) for c in [llm.calls[-1]["contents"]]))
except Exception as e: print("SKIP heic encode:", e)
mt = core.handle_media(OWNER, b"city,sales\nLagos,10\nAbuja,20\n", "text/csv", "which city sold most?")
check("csv analysed via pandas", "Spreadsheet" in json.dumps(llm.calls[-1]["contents"]) and mt)

def osm_handler(req):
    if "nominatim" in req.url.host: return httpx.Response(200, json=[{"lat": "6.6", "lon": "3.35", "display_name": "Ikeja, Lagos"}])
    if "overpass" in req.url.host: return httpx.Response(200, json={"elements": [{"lat": 6.601, "lon": 3.351, "tags": {"name": "HealthPlus Pharmacy", "amenity": "pharmacy", "addr:street": "Allen Ave"}},
                                                                              {"lat": 6.62, "lon": 3.36, "tags": {"name": "Far Pharmacy", "amenity": "pharmacy"}}]})
    if "duckduckgo" in req.url.host: return httpx.Response(200, text='<div class="result"><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fp">iPhone price</a><a class="result__snippet">₦1.2m</a></div>')
    return httpx.Response(404)
mh = httpx.Client(transport=httpx.MockTransport(osm_handler))
pc = Core(OWNER, llm, runner=fake_run, vault=vault, registry={}, db_path=os.path.join(tmp, "p.db"), files_dir=os.path.join(tmp, "pf"), http=mh)
pr = pc.cmd(OWNER, "places", "pharmacy near Ikeja")[0].text
check("places by typed location", "HealthPlus Pharmacy" in pr and pr.index("HealthPlus") < pr.index("Far Pharmacy") and "openstreetmap.org" in pr)
check("places needs a location", "share your location" in pc.cmd(OWNER, "places", "pharmacy")[0].text.lower() or "where" in pc.cmd(OWNER, "places", "pharmacy")[0].text.lower())
check("shared location stored", "Got your location" in pc.handle_location(OWNER, 6.6, 3.35)[0].text)
check("places by shared location", "HealthPlus" in pc.cmd(OWNER, "places", "pharmacy")[0].text)
check("ddg search parses", MK.ddg_search("iphone", http=mh)[0]["url"] == "https://example.com/p")

class BoomSearch(FakeLLM):
    def generate(self, model, contents, system=None, search=False, json_mode=False):
        if search: raise RuntimeError("search unsupported")
        return super().generate(model, contents, system, search, json_mode)
bl = BoomSearch(); bl.script = []
bc = Core(OWNER, bl, runner=fake_run, vault=vault, registry={}, db_path=os.path.join(tmp, "b.db"), files_dir=os.path.join(tmp, "bf"), http=mh)
bc.handle_text(OWNER, "what is the price of iphone 15 today")
check("DuckDuckGo fallback when model search fails", "example.com/p" in json.dumps(bl.calls[-1]["contents"]))

# builtins through the agent, per-user folders + limits
llm.script = [{"name": "make_chart", "args": {"title": "T", "chart_type": "bar", "labels": ["a"], "series": [{"values": [3]}]}}]
rr = pc.handle_text(OWNER, "chart this")
fp = [x.file_path for x in rr if x.file_path]
check("agent makes chart and attaches it", fp and fp[0].endswith(".png") and f"{os.sep}{OWNER}{os.sep}" in fp[0])
pc.cmd(OWNER, "access", "open"); pc.register(700, "ada", "telegram")
llm.script = [{"name": "make_document", "args": {"title": "CV", "content": "# Ada\n- skills", "fmt": "docx"}}]
ru = pc.handle_text(700, "make my cv as docx"); fu = [x.file_path for x in ru if x.file_path]
check("user file goes to their own folder", fu and f"{os.sep}700{os.sep}" in fu[0] and pc.files.path(OWNER, os.path.basename(fu[0])) is None)
check("run_python hidden from users", "run_python" not in pc.builtin_specs(700) and "run_python" in pc.builtin_specs(OWNER))
try: pc.run_builtin(700, "run_python", {"code": "print(1)"}); check("run_python refused for user", False)
except PermissionError: check("run_python refused for user", True)
rp, rf = pc.run_builtin(OWNER, "run_python", {"code": "open('o.txt','w').write('hi'); print(6*7)"})
check("owner sandbox runs python", "42" in rp["stdout"] and rf and open(rf[0]).read() == "hi")
pc._file_rate[700] = [time.time()] * MK.FILES_PER_HOUR
try: pc.run_builtin(700, "make_webpage", {"title": "x", "html": "y"}); check("file rate limit", False)
except RuntimeError as e: check("file rate limit", "limit" in str(e))
pc._file_rate[700] = []
ex = pc.cmd(700, "export", "pdf"); check("export last answer", any(x.file_path and x.file_path.endswith(".pdf") for x in ex))
check("reminders are per-user", (pc.cmd(700, "remind", "10m stretch") and "stretch" not in pc.cmd(OWNER, "reminders", "")[0].text and "stretch" in pc.cmd(700, "reminders", "")[0].text))

# Groq backup (mocked OpenAI-compatible API)
gseen = []
def groq_handler(req):
    if "duckduckgo" in req.url.host: return osm_handler(req)
    gseen.append(req); body = json.loads(req.content)
    if body.get("tools"): return httpx.Response(200, json={"choices": [{"message": {"content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "make_chart", "arguments": "{\"title\":\"x\"}"}}]}}], "usage": {"total_tokens": 9}})
    return httpx.Response(200, json={"choices": [{"message": {"content": "groq says hi"}}], "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}})
gq = L.GroqLLM("gsk-test", http=httpx.Client(transport=httpx.MockTransport(groq_handler)))
gt, gu = gq.generate("llama-3.3-70b-versatile", [{"role": "user", "parts": [{"text": "hi"}]}], system="s")
check("groq chat", gt == "groq says hi" and gu["total"] == 8 and gseen[-1].url.path == "/openai/v1/chat/completions" and gseen[-1].headers["authorization"] == "Bearer gsk-test")
_, _, gc = gq.generate_tools("m", [{"role": "user", "parts": [{"text": "chart"}]}], decls=[{"name": "make_chart", "description": "d", "parameters": {"type": "object", "properties": {}}}])
check("groq tool calls", gc == [{"name": "make_chart", "args": {"title": "x"}, "id": "c1"}])
gq.generate("m", [{"role": "user", "parts": [{"text": "iphone price"}]}], search=True)
check("groq search uses DuckDuckGo", "example.com/p" in gseen[-1].content.decode())
_, dm, pv = L.make_llm({"GROQ_API_KEY": "g"}); check("groq alone works", pv == "groq" and dm == L.GROQ_DEFAULT_MODEL)
fl, dm, pv = L.make_llm({"GEMINI_API_KEY": "x", "GROQ_API_KEY": "g", "LLM_PROVIDER": "gemini"})
check("gemini primary with groq backup", pv == "gemini" and isinstance(fl, L.FallbackLLM) and isinstance(fl.backups[0][0], L.GroqLLM))
fb = L.FallbackLLM(Boom(), more=[(gq, "llama-3.3-70b-versatile")]) if "Boom" in globals() else None
if fb: check("chain falls through to groq", fb.generate("gemini-x", [{"role": "user", "parts": [{"text": "hi"}]}])[0] == "groq says hi")
import subprocess as _sp, sys
wr = _sp.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_web.py")], capture_output=True, text=True)
print(wr.stdout.strip().splitlines()[-1] if wr.stdout.strip() else wr.stderr[-2000:])
check("web app suite", wr.returncode == 0)
llm.script = [{"name": "make_chart", "args": {"title": "T", "chart_type": "line", "labels": ["2025", "2026"], "series": [{"values": [1, 2]}]}}]
check("make request with a year still uses tools (not search)", any(x.file_path for x in pc.handle_text(OWNER, "chart my sales for 2025 vs 2026")))
def flaky(req):
    if req.url.host == "overpass-api.de": return httpx.Response(406, text="no")
    return osm_handler(req)
check("overpass mirror fallback", MK.find_places("pharmacy", lat=6.6, lon=3.35, http=httpx.Client(transport=httpx.MockTransport(flaky)))["results"][0]["name"] == "HealthPlus Pharmacy")
def overpass_down(req):
    if "overpass" in req.url.host: return httpx.Response(500, text="down")
    if "nominatim" in req.url.host and "viewbox" in str(req.url): return httpx.Response(200, json=[{"lat": "6.627", "lon": "3.354", "name": "Alausa Pharmacy", "category": "amenity", "type": "pharmacy", "address": {"road": "Lateef Jakande Rd", "city": "Ikeja"}}])
    return osm_handler(req)
nf = MK.find_places("pharmacy", near="Ikeja", http=httpx.Client(transport=httpx.MockTransport(overpass_down)))
check("nominatim fallback when overpass is down", nf["results"][0]["name"] == "Alausa Pharmacy" and "Lateef" in nf["results"][0]["address"])
class NoCredits(FakeLLM):
    def generate(self, *a, **k): raise RuntimeError('xAI HTTP 403: {"code":"permission denied","error":"Your team has no credits. Purchase credits at console.x.ai"}')
    def generate_tools(self, *a, **k): raise RuntimeError('xAI HTTP 403: {"error":"Your team has no credits"}')
ncc = Core(OWNER, NoCredits(), runner=fake_run, vault=vault, registry={}, db_path=os.path.join(tmp, "nc.db"), files_dir=os.path.join(tmp, "ncf"))
check("friendly AI-credits message", "AI credits needed" in ncc.handle_text(OWNER, "hello")[0].text)

# ---------------- knowledge base ----------------
import kb as KBm, reddit as RD, datatools as DT
RD.MIN_INTERVAL = 0; DT.HOST_INTERVAL = 0
kc = Core(OWNER, llm, runner=fake_run, vault=vault, registry={}, db_path=os.path.join(tmp, "kb.db"), files_dir=os.path.join(tmp, "kbf"), kb_embedder=False)
kc.cmd(OWNER, "access", "open"); kc.register(801, "kim", "telegram"); kc.register(802, "lee", "telegram")
check("chunking overlaps and covers text", len(KBm.chunk_text("word " * 2000)) > 5 and all(len(c) <= KBm.CHUNK + 5 for c in KBm.chunk_text("word " * 2000)))
d1 = kc.kb.add(801, "Kim's shop policy", "", "file", "Returns are accepted within 14 days with receipt. Delivery in Lagos takes 2 days. " * 5)
check("kb add", d1["chunks"] >= 1)
h = kc.kb.search(801, "how many days for returns?")
check("bm25 retrieval finds passage", h and "14 days" in h[0]["text"])
check("kb is private per user", kc.kb.search(802, "returns days receipt") == [] and not any(d["id"] == d1["id"] for d in kc.kb.list(802)))
check("other user cannot forget it", kc.kb.forget(802, d1["id"]) is False)
kc.kb.add(KBm.SHARED, "KairoAI FAQ", "https://example.com/faq", "web", "KairoAI support hours are 9am to 5pm Lagos time, Monday to Friday. " * 3)
check("shared kb visible to all users", kc.kb.search(802, "support hours")[0]["shared"] and kc.kb.search(801, "support hours"))
check("non-owner cannot add shared", "Only the owner" in kc.cmd(801, "learn", "shared https://example.com")[0].text)
llm.script = []
kc.handle_text(801, "What is the returns window for my shop?")
cx = json.dumps(llm.calls[-1]["contents"])
check("kb passages injected with citation markers", "knowledge base" in cx and "14 days" in cx and "[1]" in cx)
kc.handle_text(802, "What is the returns window for my shop?")
kc.handle_text(801, "What's trending on X in Nigeria right now?")
check("irrelevant kb passages are not injected", "knowledge base" not in json.dumps(llm.calls[-1]["contents"]))
check("no leakage into other user's prompt", "14 days" not in json.dumps(llm.calls[-1]["contents"]))
check("/kb list", "Kim's shop policy" in kc.cmd(801, "kb", "list")[0].text and "shared" in kc.cmd(801, "kb", "list")[0].text)
check("/kb forget", "Forgotten" in kc.cmd(801, "kb", f"forget {d1['id']}")[0].text and kc.kb.search(801, "returns receipt") == [] or all(not x["text"].startswith("Returns") for x in kc.kb.search(801, "returns receipt")))
old = KBm.USER_MAX_DOCS; KBm.USER_MAX_DOCS = 1
kc.kb.add(802, "a", "", "file", "x" * 100)
try: kc.kb.add(802, "b", "", "file", "y" * 100); check("kb doc cap", False)
except ValueError: check("kb doc cap", True)
KBm.USER_MAX_DOCS = old; kc.kb.forget_all(802)
kc.kb._rate[802] = [time.time()] * KBm.LEARN_PER_HOUR
check("learn rate limit", "limit" in kc.cmd(802, "learn", "https://example.com/x")[0].text.lower()); kc.kb._rate[802] = []
# extraction
docp = MK.make_document(F, 7, "D", "# Title\nThe secret ingredient is ginger.", "docx")
check("docx extraction", "ginger" in KBm.extract_bytes(open(docp, "rb").read(), "", "x.docx"))
pdfp = MK.make_document(F, 7, "D", "Pepper soup needs uziza.", "pdf")
check("pdf extraction", "uziza" in KBm.extract_bytes(open(pdfp, "rb").read(), "application/pdf", "x.pdf"))
xl = MK.make_spreadsheet(F, 7, "S", ["item", "price"], [["rice", 5000]])
check("xlsx extraction", "rice" in KBm.extract_bytes(open(xl, "rb").read(), "", "s.xlsx"))
check("image OCR via model", KBm.extract_bytes(b"img", "image/png", ocr=lambda d, m: "OCR TEXT") == "OCR TEXT")
r_ = kc.handle_media(801, b"Our opening hours: 8am-8pm daily. Closed on public holidays. " * 3, "text/plain", "/learn Opening hours")
check("file with /learn caption goes into kb", "Learned" in r_[0].text and kc.kb.search(801, "opening hours")[0]["title"] == "Opening hours")
# URL learning with mocked web
PAGES = {"/": '<html><title>Acme Home</title><body><main>Acme sells solar panels in Abuja and Lagos. <a href="/about">About</a> <a href="https://other.com/x">x</a></main></body></html>',
         "/about": '<html><title>About Acme</title><body><main>Acme was founded in 2019 by Ngozi. It has 40 staff.</main></body></html>'}
def site(req):
    if req.url.host == "acme.test" and req.url.path in PAGES: return httpx.Response(200, html=PAGES[req.url.path])
    return httpx.Response(404)
sh = httpx.Client(transport=httpx.MockTransport(site))
docs = kc.kb.learn_url(801, "https://acme.test/", http=sh, crawl=True, check=False)
check("small-site crawl stays on domain", len(docs) == 2 and kc.kb.search(801, "who founded acme")[0]["title"] == "About Acme")
check("crawl cap for users", KBm.CRAWL_MAX_USER <= 5)
try: KBm.safe_get("http://127.0.0.1:49490/api/me"); check("SSRF guard blocks localhost", False)
except ValueError as e: check("SSRF guard blocks localhost", "private" in str(e))
try: KBm.safe_get("file:///etc/passwd"); check("SSRF guard blocks file://", False)
except ValueError: check("SSRF guard blocks file://", True)
_yt = KBm.youtube_transcript; KBm.youtube_transcript = lambda u: ("dQw4w9WgXcQ", "In this video we explain how to make jollof rice with smoky flavour. " * 3)
check("youtube transcript learned", "Learned 1" in kc.cmd(801, "learn", "https://youtu.be/dQw4w9WgXcQ")[0].text and "jollof" in kc.kb.search(801, "jollof rice")[0]["text"])
KBm.youtube_transcript = _yt
check("youtube id parsing", KBm.YT.search("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=1").group(1) == "dQw4w9WgXcQ")
emb_calls = []
def fake_emb(texts, task="RETRIEVAL_DOCUMENT"):
    emb_calls.append(task); return [[1.0 if "solar" in t.lower() else 0.0, 1.0 if "food" in t.lower() or "rice" in t.lower() else 0.0, 0.1] for t in texts]
ek = KBm.KB(sqlite3.connect(":memory:"), OWNER, fake_emb)
ek.add(5, "energy", "", "file", "We install solar panels and inverters for homes. " * 3); ek.add(5, "menu", "", "file", "Our kitchen serves rice and stew daily. " * 3)
check("embeddings stored + semantic search", ek.search(5, "photovoltaic solar")[0]["title"] == "energy" and "RETRIEVAL_QUERY" in emb_calls)

# ---------------- feedback rules ----------------
kc.remember_turn(801, "hi", "Here is a very long answer with lots of emojis 🎉🎉🎉")
fr = kc.handle_text(801, "don't do that again")
check("feedback rule saved", "rule saved" in fr[0].text and len(kc.kb.rules(801)) == 1)
kc.handle_text(801, "from now on reply in French")
check("rules injected into system prompt", "reply in French" in kc.system_prompt(801) and "Standing rules" in kc.system_prompt(801))
check("rules are per-user", "reply in French" not in kc.system_prompt(802))
check("/rules list", "reply in French" in kc.cmd(801, "rules", "")[0].text)
check("/rules delete", "Deleted" in kc.cmd(801, "rules", "delete 2")[0].text and len(kc.kb.rules(801)) == 1)
check("questions are not rules", kc.feedback_rule(801, "always this hot in Lagos?") is None and kc.feedback_rule(801, "never mind") is None)

# ---------------- accuracy mode ----------------
check("accuracy mode on by default", "ACCURACY MODE" in kc.system_prompt(802) and "Confidence:" in kc.ACCURACY_RULES)
check("accuracy rules forbid fixed percentages", "Never state a numeric accuracy percentage" in kc.ACCURACY_RULES and "%" not in kc.ACCURACY_RULES)
check("accuracy rules: cross-check, cite with time, admit uncertainty", all(s in kc.ACCURACY_RULES for s in ("two independent sources", "fetched", "sources disagree", "not sure")))
check("/accuracy off", "OFF" in kc.cmd(802, "accuracy", "off")[0].text and "ACCURACY MODE" not in kc.system_prompt(802))
kc.cmd(802, "accuracy", "on")
check("accuracy prompt reaches the model", (kc.handle_text(802, "what is the capital of Nigeria"), "ACCURACY MODE" in llm.calls[-1]["system"])[1])

# ---------------- reddit (read-only) ----------------
RJ = {"data": {"children": [{"kind": "t3", "data": {"title": "Best laptop under 500k?", "subreddit": "Nigeria", "score": 120, "num_comments": 45, "permalink": "/r/Nigeria/comments/abc/best_laptop/", "selftext": "Need advice"}}]}}
reddit_seen = []
def rjson(req):
    reddit_seen.append(req)
    if req.method != "GET": return httpx.Response(405)
    if req.url.path.endswith(".json"): return httpx.Response(200, json=RJ)
    return httpx.Response(404)
rr_ = RD.fetch("r/Nigeria", http=httpx.Client(transport=httpx.MockTransport(rjson)), env={})
check("reddit subreddit via public JSON", rr_["posts"][0]["title"] == "Best laptop under 500k?" and reddit_seen[-1].url.host == "old.reddit.com" and "kairo" in reddit_seen[-1].headers["user-agent"])
check("reddit is GET-only", all(r.method == "GET" for r in reddit_seen))
ATOM = '<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Fuel price in Abuja</title><link href="https://www.reddit.com/r/Nigeria/comments/x1/fuel/"/><category term="Nigeria"/><content type="html">&lt;p&gt;Now 1200 per litre&lt;/p&gt;</content><author><name>/u/ada</name></author></entry></feed>'
def rblocked(req):
    if req.url.path.endswith(".json"): return httpx.Response(403, text="<title>Blocked</title>")
    if req.url.path.endswith(".rss"): return httpx.Response(200, text=ATOM)
    return httpx.Response(404)
rb = RD.fetch("fuel price r/Nigeria", http=httpx.Client(transport=httpx.MockTransport(rblocked)), env={})
rb2 = RD.fetch("r/Nigeria new", http=httpx.Client(transport=httpx.MockTransport(rblocked)), env={})
check("reddit falls back to RSS when JSON is blocked", rb2["posts"][0]["title"] == "Fuel price in Abuja" and "1200" in rb2["posts"][0]["text"])
check("reddit context has links", "reddit.com/r/Nigeria/comments/x1" in RD.as_context(rb2))
tok_seen = []
def roauth(req):
    tok_seen.append((req.method, req.url.host, req.url.path))
    if req.url.path == "/api/v1/access_token": return httpx.Response(200, json={"access_token": "T", "expires_in": 3600})
    return httpx.Response(200, json=RJ)
RD._tok.update(t=None, exp=0)
RD.fetch("laptop", http=httpx.Client(transport=httpx.MockTransport(roauth)), env={"REDDIT_CLIENT_ID": "i", "REDDIT_CLIENT_SECRET": "s"})
check("reddit app-only OAuth when configured", ("GET", "oauth.reddit.com", "/search") in tok_seen and all(m == "GET" for m, h, p in tok_seen if h == "oauth.reddit.com"))
kc.http = httpx.Client(transport=httpx.MockTransport(rjson))
check("/reddit summarises", kc.cmd(OWNER, "reddit", "r/Nigeria")[0].text.startswith("ANSWER") and "Best laptop" in json.dumps(llm.calls[-1]["contents"]))
check("reddit tool available to agent", "reddit_read" in kc.builtin_specs(801))

# ---------------- X ----------------
xai_search_body = []
def xh(req):
    xai_search_body.append(json.loads(req.content)); return httpx.Response(200, json={"output": [{"type": "message", "content": [{"type": "output_text", "text": "trends"}]}], "usage": {}})
L.XaiLLM("k", http=httpx.Client(transport=httpx.MockTransport(xh))).generate("m", [{"role": "user", "parts": [{"text": "what's trending on X in Nigeria"}]}], search=True)
check("xAI search enables x_search", {"type": "x_search"} in xai_search_body[-1]["tools"] and {"type": "web_search"} in xai_search_body[-1]["tools"])
check("live-data questions use tools, not plain search", not (kc.SEARCH_HINT.search("usd to ngn rate today") and not kc.DATA_HINT.search("usd to ngn rate today")))
check("X trend questions route to search", bool(kc.SEARCH_HINT.search("what's trending on X today")))
check("X connector is read-only (no post tool)", not any(t.write for t in C.xconn.tools) and not any(t.name == "post" for t in C.xconn.tools))

# ---------------- free data tools ----------------
calls_dt = []
def dt_handler(req):
    calls_dt.append(str(req.url)); h, p = req.url.host, req.url.path
    if "wikipedia" in h and p.endswith("api.php"): return httpx.Response(200, json=["lagos", ["Lagos"], [""], ["https://en.wikipedia.org/wiki/Lagos"]])
    if "wikipedia" in h: return httpx.Response(200, json={"title": "Lagos", "extract": "Lagos is the largest city in Nigeria.", "content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Lagos"}}})
    if h == "news.google.com": return httpx.Response(200, text='<rss><channel><item><title>Naira gains</title><link>https://n.example/1</link><pubDate>Sun, 18 Oct 2026</pubDate><source>Punch</source></item></channel></rss>')
    if "geocoding-api" in h: return httpx.Response(200, json={"results": [{"latitude": 6.45, "longitude": 3.39, "name": "Lagos", "country": "Nigeria"}]})
    if h == "api.open-meteo.com": return httpx.Response(200, json={"current": {"temperature_2m": 30, "apparent_temperature": 35, "relative_humidity_2m": 80, "weather_code": 61, "wind_speed_10m": 10, "precipitation": 1},
                                                                    "daily": {"time": ["2026-10-18"], "temperature_2m_min": [24], "temperature_2m_max": [31], "precipitation_probability_max": [70], "weather_code": [63]}})
    if h == "open.er-api.com": return httpx.Response(200, json={"result": "success", "rates": {"NGN": 1500.5, "EUR": 0.9}, "time_last_update_utc": "Sun, 18 Oct 2026"})
    if h == "api.coingecko.com": return httpx.Response(200, json={"bitcoin": {"usd": 100000, "ngn": 150000000}})
    if "finance.yahoo.com" in h: return httpx.Response(200, json={"chart": {"result": [{"meta": {"symbol": "AAPL", "regularMarketPrice": 253.0, "chartPreviousClose": 250.0, "currency": "USD", "regularMarketTime": 1792180801}}]}})
    if h == "hacker-news.firebaseio.com" and "topstories" in p: return httpx.Response(200, json=[1])
    if h == "hacker-news.firebaseio.com": return httpx.Response(200, json={"id": 1, "title": "Show HN: thing", "score": 100, "descendants": 5, "url": "https://t.example"})
    if h == "api.github.com" and p.endswith("/readme"): return httpx.Response(200, text="# KairoAI\nA bot.")
    if h == "api.github.com": return httpx.Response(200, json={"description": "desc", "stargazers_count": 7, "html_url": "https://github.com/a/b"})
    if h == "feeds.test": return httpx.Response(200, text='<rss><channel><item><title>Post 1</title><link>https://feeds.test/1</link></item></channel></rss>')
    if h == "page.test": return httpx.Response(200, html="<html><title>Page</title><nav>menu</nav><main>The real article body.</main></html>")
    return httpx.Response(404)
dh = httpx.Client(transport=httpx.MockTransport(dt_handler))
check("wikipedia", DT.wikipedia("lagos", http=dh)["summary"].startswith("Lagos") and "wikipedia.org" in DT.wikipedia("lagos", http=dh)["source"])
check("news (Google News RSS)", DT.news("naira", http=dh)["articles"][0]["title"] == "Naira gains")
w_ = DT.weather("Lagos", http=dh); check("weather (Open-Meteo)", w_["now"]["temp_c"] == 30 and w_["now"]["conditions"] == "light rain" and "open-meteo.com" in w_["source"])
check("exchange rate incl NGN", DT.fx("USD", "NGN", 10, dh)["converted"]["NGN"] == 15005.0)
check("crypto (CoinGecko)", DT.crypto("btc", http=dh)["prices"]["bitcoin"]["ngn"] == 150000000)
sq = DT.stock("AAPL", dh); check("stock quote (Yahoo public)", sq["price"] == 253.0 and sq["change_pct"] == 1.2 and "finance.yahoo.com" in sq["source"])
check("hacker news", DT.hackernews("top", 1, dh)["stories"][0]["points"] == 100)
check("github repo + readme", DT.github_repo("a/b", dh)["readme"].startswith("# KairoAI"))
_ph = KBm._public_host; KBm._public_host = lambda h: True
check("rss feed", DT.rss("https://feeds.test/rss", http=dh)["items"][0]["title"] == "Post 1")
wp = DT.webpage("https://page.test/a", dh); check("read webpage extracts main text", "real article" in wp["text"] and "menu" not in wp["text"])
KBm._public_host = _ph
try: DT.webpage("http://169.254.169.254/latest/meta-data", dh); check("webpage tool blocks metadata IP", False)
except ValueError: check("webpage tool blocks metadata IP", True)
n0 = len(calls_dt); DT.fx("USD", "NGN", 1, dh); check("data tools are cached", len(calls_dt) == n0)
kc.http = dh
res_, _ = kc.run_builtin(801, "exchange_rate", {"base": "USD", "to": "NGN"})
check("data tool results carry source + fetched_at", "open.er-api.com" in res_["source"] and res_["fetched_at"])
kc._data_rate[801] = [time.time()] * kc.DATA_PER_HOUR
try: kc.run_builtin(801, "weather", {"place": "Lagos"}); check("data tool rate limit", False)
except RuntimeError: check("data tool rate limit", True)
kc._data_rate[801] = []
check("owner has no data rate limit", (kc.__setattr__("_data_rate", {OWNER: [time.time()] * 999}), kc.run_builtin(OWNER, "weather", {"place": "Lagos"})[0]["place"])[1] == "Lagos, Nigeria")
check("all data tools offered to users", all(n in kc.builtin_specs(801) for n in DT.SPECS))

# ---------------- live status + sources ----------------
ev_ = []
kc.http = dh; kc._data_rate = {}
kc.begin_trace(lambda m, e: ev_.append((m, e)))
llm.script = [{"name": "exchange_rate", "args": {"base": "USD", "to": "NGN"}}]; kc.handle_text(OWNER, "rates please")
llm.script = [{"name": "weather", "args": {"place": "Lagos"}}]; kc.handle_text(OWNER, "and the weather?")
src_ = kc.take_sources()
check("status events stream per tool", any("exchange rates" in m for m, _ in ev_) and any("weather in Lagos" in m for m, _ in ev_) and all(isinstance(e, float) for _, e in ev_))
check("reading-domains status", any(m.startswith("📖 Reading") and "open.er-api.com" in m for m, _ in ev_))
check("sources collected with domain + fetch time", {s["domain"] for s in src_} >= {"open.er-api.com", "open-meteo.com"} or any(s["domain"] == "open.er-api.com" for s in src_))
check("source has fetched time", all(re.fullmatch(r"\d\d:\d\d", s["fetched"]) for s in src_))
class CiteLLM(FakeLLM):
    def generate(self, model, contents, system=None, search=False, json_mode=False):
        if search: return "Naira is 1,500 per dollar [Punch](https://punchng.com/naira) and https://www.reuters.com/markets/x.", {"total": 5}
        return super().generate(model, contents, system, search, json_mode)
cl_ = Core(OWNER, CiteLLM(), runner=fake_run, vault=vault, registry={}, db_path=os.path.join(tmp, "cite.db"), files_dir=os.path.join(tmp, "citef"), kb_embedder=False)
cl_.begin_trace(lambda m, e: None); cl_.handle_text(OWNER, "latest news on naira today"); cs = cl_.take_sources()
check("native-search citations harvested", [s["domain"] for s in cs] == ["punchng.com", "reuters.com"] and cs[0]["title"] == "Punch")
check("sources text for Telegram", "Sources:" in Core.sources_text(cs) and "punchng.com" in Core.sources_text(cs))
check("no trace = no sources (thread-local, no leaks)", kc.take_sources() == [])

# Telegram adapter: status message edited, then replaced; sources appended
import asyncio, types
for _k, _v in {"TELEGRAM_BOT_TOKEN": "1:x", "OWNER_ID": str(OWNER), "XAI_API_KEY": "xai-test"}.items(): os.environ.setdefault(_k, _v)
import importlib
try:
    import bot as B
    B.core = kc
    class Msg:
        def __init__(s, t): s.t, s.edits, s.deleted = t, [], False
        async def edit_text(s, t, **k): s.edits.append(t)
        async def delete(s): s.deleted = True
    class FBot:
        def __init__(s): s.sent = []
        async def send_message(s, chat, t, **k): m = Msg(t); s.sent.append(m); return m
    fctx = types.SimpleNamespace(bot=FBot())
    llm.script = [{"name": "exchange_rate", "args": {"base": "USD", "to": "NGN"}}]
    reps_ = asyncio.run(B.traced(fctx, 1, kc.handle_text, OWNER, "usd to ngn exchange rate"))
    check("telegram status message shown then finalised", fctx.bot.sent and ("Searched" in (fctx.bot.sent[0].edits or [""])[-1]))
    check("telegram answer gets Sources list", "Sources:" in reps_[-1].text and "open.er-api.com" in reps_[-1].text)
except ImportError as e: print("SKIP telegram adapter test:", e)
# ---------------- time budget (no more 524s) ----------------
import llm as _LL
class SlowSearch(FakeLLM):
    def generate(self, model, contents, system=None, search=False, json_mode=False):
        if search: _LL.time_left(120); raise TimeoutError("read timed out")
        return super().generate(model, contents, system, search, json_mode)
ss_ = Core(OWNER, SlowSearch(), runner=fake_run, vault=vault, registry={}, db_path=os.path.join(tmp, "slow.db"), files_dir=os.path.join(tmp, "slowf"), http=mh, kb_embedder=False)
sev = []; ss_.begin_trace(lambda m, e: sev.append(m)); t_ = time.time()
out_ = ss_.handle_text(OWNER, "price of iphone 15 in lagos today")
ss_.end_trace()
check("slow search falls back to DuckDuckGo quickly", "example.com/p" in json.dumps(ss_.llm.calls[-1]["contents"]) and time.time() - t_ < 10 and any("DuckDuckGo" in m for m in sev))
check("deadline cleared after request", getattr(_LL.TL, "deadline", None) is None)
bud = Core(OWNER, llm, runner=fake_run, vault=vault, registry={}, db_path=os.path.join(tmp, "bud.db"), files_dir=os.path.join(tmp, "budf"), http=dh, kb_embedder=False)
bud.BUDGET = 10   # < 12 s left after the first tool round → must wrap up instead of looping
llm.script = [{"name": "web_search", "args": {"query": "x"}}, {"name": "web_search", "args": {"query": "y"}}]
bev = []; bud.begin_trace(lambda m, e: bev.append(m)); rb_ = bud.handle_text(OWNER, "tell me about solar"); bud.end_trace()
check("budget exhausted → best-effort answer, no more tool rounds", any("Wrapping up" in m for m in bev) and rb_[0].text)
llm.script = []
check("search/tool call caps exist", Core.MAX_SEARCHES <= 3 and Core.MAX_TOOL_CALLS <= 6 and Core.BUDGET <= 45)
check("per-source timeouts ≤ 10s", "timeout=8" in open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "datatools.py")).read())
def sleepy(req): time.sleep(6); return httpx.Response(200, json={"output": [], "usage": {}})
_LL.TL.deadline = time.time() + 4; t_ = time.time()
try: L.XaiLLM("k", http=httpx.Client(transport=httpx.MockTransport(sleepy))).generate("m", [{"role": "user", "parts": [{"text": "hi"}]}], search=True); check("hard wall-clock limit on model calls", False)
except TimeoutError: check("hard wall-clock limit on model calls", 3 < time.time() - t_ < 5.5)
_LL.TL.deadline = None
check("generic words don't trigger kb passages", kc.kb.search(801, "what's trending in Nigeria right now?") == [])
spoken_ = []
vt_ = Core(OWNER, llm, runner=fake_run, vault=vault, registry={}, db_path=os.path.join(tmp, "vt.db"), files_dir=os.path.join(tmp, "vtf"), tts=lambda t, v: spoken_.append(t) or os.path.join(tmp, "v.mp3"), kb_embedder=False)
vt_.uset(OWNER, "voice", True); vt_.with_voice(OWNER, "**Price** is ₦650k [[1]](https://cost.ng/x) see https://jiji.ng " + "x" * 3000)
check("voice reply strips links/markdown and is capped", "http" not in spoken_[0] and "*" not in spoken_[0] and len(spoken_[0]) <= 900)
check("TTS has a hard timeout (web + telegram)", all("wait_for(edge_tts" in open(os.path.join(os.path.dirname(os.path.abspath(__file__)), f)).read() for f in ("webapp.py", "bot.py")))
# voice notes are off by default and "don't send voice notes" persists
vd_ = Core(OWNER, llm, runner=fake_run, vault=vault, registry={}, db_path=os.path.join(tmp, "vd.db"), files_dir=os.path.join(tmp, "vdf"), tts=lambda t, v: spoken_.append(t) or os.path.join(tmp, "v.mp3"), kb_embedder=False)
check("no voice note by default", len(vd_.with_voice(OWNER, "hello there")) == 1)
_d = sqlite3.connect(os.path.join(tmp, "vd2.db")); _d.execute("create table settings(k text primary key, v text)"); _d.execute("insert into settings values('voice','true')"); _d.execute("insert into settings values('voice:5','true')"); _d.commit(); _d.close()
vd2_ = Core(OWNER, llm, db_path=os.path.join(tmp, "vd2.db"), kb_embedder=False)
check("existing auto-voice settings switched off once", not vd2_.uget(OWNER, "voice", False) and not vd2_.uget(5, "voice", False))
vd2_.uset(5, "voice", True); vd3_ = Core(OWNER, llm, db_path=os.path.join(tmp, "vd2.db"), kb_embedder=False)
check("user's own choice kept after restart", vd3_.uget(5, "voice", False) is True)
r_ = vd_.handle_text(OWNER, "Don't send voice note")
check("'don't send voice note' saved as preference", "no more voice notes" in r_[0].text and vd_.uget(OWNER, "voice", True) is False)
vd_.handle_text(OWNER, "send voice notes"); check("'send voice notes' turns it on", vd_.uget(OWNER, "voice", False) is True)
vd_.handle_text(OWNER, "stop sending voice replies"); check("'stop sending voice replies' turns it off", vd_.uget(OWNER, "voice", True) is False)
check("normal question is not a voice command", vd_.voice_pref(OWNER, "what is the price of a voice recorder?") is None)
_e = os.path.join(tmp, "empty.mp3"); open(_e, "wb").close()
vd_.tts = lambda t, v: _e; vd_.uset(OWNER, "voice", True)
check("empty audio file never sent as a player", len(vd_.with_voice(OWNER, "hello")) == 1)
# follow-up suggestions
_a, _f = Core.split_fu("Tokyo is the capital.\n<<FU: What's the population? | Best time to visit? | How far is Osaka?>>")
check("follow-ups parsed and stripped", _a == "Tokyo is the capital." and len(_f) == 3 and _f[0] == "What's the population?")
check("no follow-ups leaves text alone", Core.split_fu("plain answer") == ("plain answer", []))
r_ = vd_.with_voice(OWNER, "Answer.\n<<FU: one more q | another q>>"); check("reply carries follow-ups", r_[0].text == "Answer." and r_[0].followups == ["one more q", "another q"])
vd_.remember_turn(OWNER, "q", "Answer.\n<<FU: one more q>>"); check("follow-up line never stored in history", "<<FU" not in vd_.db.execute("select text from history order by id desc limit 1").fetchone()[0])
check("follow-up rule in chat prompt", "<<FU:" in vd_.system_prompt(OWNER))
vd_.tl.voice_mode = True; check("no follow-ups in voice mode", "<<FU:" not in vd_.system_prompt(OWNER)); vd_.tl.voice_mode = False
# image generation
import imagegen as IG_
check("blocks sexual content with minors", IG_.check_prompt("naked teen girl") is not None and IG_.check_prompt("sexy schoolgirl") is not None)
check("blocks real-person nude deepfakes", IG_.check_prompt("nude photo of Taylor Swift") is not None and IG_.check_prompt("deepfake of my ex") is not None)
check("allows normal prompts", IG_.check_prompt("a cute cat astronaut floating in space, digital art") is None and IG_.check_prompt("kids playing football in Lagos, sunny") is None)
import io as _io
from PIL import Image as _Im
_b = _io.BytesIO(); _Im.new("RGB", (8, 8), (200, 30, 30)).save(_b, "PNG")
vd_.image_gen = lambda prompt, http=None, size="square": (_b.getvalue(), "fake")
r_, f_ = vd_.make_image(OWNER, "a red square", "square")
check("image generated + saved as png", r_.get("ok") and f_ and f_[0].endswith(".png") and os.path.getsize(f_[0]) > 0)
r_, f_ = vd_.make_image(OWNER, "naked child")
check("unsafe image prompt refused without generating", "refused" in r_ and f_ == [])
for _i in range(10): vd_.make_image(4242, f"tree {_i}")
r_, f_ = vd_.make_image(4242, "one more tree")
check("per-user daily image cap (10)", "limit" in r_.get("error", "") and f_ == [])
check("owner not capped", vd_.make_image(OWNER, "another")[0].get("ok"))
vd_.image_gen = lambda prompt, http=None, size="square": (_ for _ in ()).throw(RuntimeError("busy:30"))
check("busy free provider gives friendly wait", "30 seconds" in vd_.make_image(OWNER, "x")[0]["error"])
check("generate_image tool offered", "generate_image" in vd_.builtin_specs(OWNER))
# migration of old single-thread history into a saved chat
_p = os.path.join(tmp, "mig.db"); _c = sqlite3.connect(_p)
_c.execute("create table history(id integer primary key, uid integer, role text, text text, ts integer)")
_c.executemany("insert into history(uid,role,text,ts) values(?,?,?,?)", [(9, "user", "old question", 1), (9, "model", "old answer", 2)]); _c.commit(); _c.close()
_k = Core(OWNER, FakeLLM(), db_path=_p)
check("old history migrated into a chat", [c["title"] for c in _k.list_chats(9)] == ["old question"] and len(_k.history(9)) == 2)
print(f"\nAll {ok} checks passed.")
