"""KairoAI web app API + PWA (sibling service 'kairo-web', 127.0.0.1:49490). Shares kairo.db with the Telegram bot."""
import os, re, sys, time, json, secrets, shutil, threading, asyncio, tempfile, datetime as dt
BASE = os.environ.get("KAIRO_HOME") or os.path.dirname(os.path.abspath(__file__))   # data folder (default: this folder)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bot_env import load_env
load_env(os.path.join(BASE, ".env"))
MOCK = os.environ.get("KAIRO_MOCK") == "1"
missing = [k for k in ("OWNER_ID", "WEB_PASSWORD_HASH") if not os.environ.get(k)]
if not MOCK and not any(os.environ.get(k) for k in ("XAI_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY")): missing.append("XAI_API_KEY, GEMINI_API_KEY or GROQ_API_KEY (or KAIRO_MOCK=1 for demo replies)")
if missing:
    print(f"Missing {', '.join(missing)} in {BASE}/.env – web app not starting. See README.md.", flush=True); sys.exit(0)

import bcrypt
from fastapi import FastAPI, Request, Response, HTTPException, UploadFile, File, Form
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from core import Core, VOICES, TZ
import connectors
from fastapi.responses import RedirectResponse, HTMLResponse

OWNER = int(os.environ["OWNER_ID"])
PW_HASH = os.environ["WEB_PASSWORD_HASH"].encode()
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
AUDIO = os.path.join(BASE, "audio"); os.makedirs(AUDIO, exist_ok=True)
SESSION_DAYS, MAX_FAILS, LOCK_MIN = 30, 5, 15
COOKIE = "kairo_session"

def make_tts():
    def tts(text, voice):
        out = os.path.join(AUDIO, secrets.token_urlsafe(18) + ".mp3")
        if MOCK:
            shutil.copy(os.path.join(STATIC, "sample.mp3"), out) if os.path.exists(os.path.join(STATIC, "sample.mp3")) else open(out, "wb").close()
            return out
        import edge_tts
        asyncio.run(asyncio.wait_for(edge_tts.Communicate(text, voice).save(out), timeout=20))   # never let TTS hang a reply
        return out
    return tts

if MOCK:
    class MockLLM:
        def generate(self, model, contents, system=None, search=False, json_mode=False):
            txt = " ".join(p.get("text", "") for p in contents[-1]["parts"])
            if json_mode:
                when = (dt.datetime.now(TZ) + dt.timedelta(hours=1)).isoformat()
                return json.dumps({"is_reminder": "remind" in txt.lower(), "when": when, "text": "your reminder (demo)"}), {"total": 30}
            if any("inline_data" in p for p in contents[-1]["parts"]) and "Transcribe" in txt: return "What's the price of an iPhone 15 in Lagos?", {"total": 40}
            q = txt.strip().splitlines()[0][:160] if txt.strip() else "your message"
            return (f"**Demo reply** – KairoAI isn't connected to an AI model yet, so this is a sample answer.\n\nYou asked: *{q}*\n\n"
                    "When it's live I can:\n- answer questions and check prices on the web\n- read photos, PDFs, links and voice notes\n"
                    "- set reminders and remember things for you\n- translate (Spanish, French and more)\n\n```text\nExample: /remind 2h call mum\n```"), {"prompt": 300, "output": 80, "total": 380}
        def generate_tools(self, model, contents, system=None, decls=()):
            last = contents[-1]["parts"]
            if any("function_response" in p for p in last):
                fr = last[0]["function_response"]; r = fr["response"]
                res = r.get("result", {}) if isinstance(r, dict) else {}
                if fr["name"] == "find_places": return "**Demo reply** – places are real OpenStreetMap data.\n\n" + (res.get("formatted") or ("⚠️ " + str(res.get("error", "no results")))), {"total": 80}, []
                if fr["name"].startswith("make_"): return ("**Demo reply** – done, your file is attached below. " if res.get("file") else "⚠️ " + str(res.get("error", ""))), {"total": 60}, []
                return "Your most recently updated repos:\n\n" + "\n".join(f"- **{x['name']}**" for x in r.get("result", [])), {"total": 300}, []
            txt = " ".join(p.get("text", "") for p in last).lower()
            demo = "_(demo reply)_ "
            if any("function_response" in p for p in last): pass
            if "chart" in txt or "graph" in txt:
                return "", {"total": 120}, [{"name": "make_chart", "args": {"title": "Monthly sales (demo data)", "chart_type": "bar", "labels": ["Jan", "Feb", "Mar", "Apr", "May", "Jun"],
                        "series": [{"name": "2025", "values": [120, 150, 170, 160, 210, 240]}, {"name": "2026", "values": [140, 180, 200, 230, 260, 300]}], "ylabel": "Orders"}}]
            if any(k in txt for k in ("near", "nearby", "places", "pharmacy", "restaurant", "atm")):
                import re as _re
                m = _re.search(r"(?:near|in|around)\s+(.+?)[?.!]*$", txt)
                what = next((k for k in ("pharmacy", "restaurant", "atm", "hospital", "hotel", "supermarket", "cafe") if k in txt), "restaurant")
                return "", {"total": 100}, [{"name": "find_places", "args": {"what": what, "near": (m.group(1) if m else "Ikeja, Lagos")}}]
            if any(k in txt for k in ("document", "docx", "resume", "cv", "essay", "letter")):
                return "", {"total": 150}, [{"name": "make_document", "args": {"title": "Cover letter (demo)", "fmt": "docx", "content": "# Cover letter\n\nDear Hiring Manager,\n\nI am excited to apply...\n\n## Highlights\n- Built two online shops with admin panels\n- Fast learner, strong communicator\n\nKind regards,\nAda"}}]
            if "slides" in txt or "pptx" in txt or "presentation" in txt:
                return "", {"total": 150}, [{"name": "make_slides", "args": {"title": "Demo deck", "slides": [{"title": "Problem", "bullets": ["Small shops sell only on WhatsApp"]}, {"title": "Solution", "bullets": ["Simple online shop", "Online payments"]}]}}]
            if "spreadsheet" in txt or "xlsx" in txt or "budget" in txt:
                return "", {"total": 120}, [{"name": "make_spreadsheet", "args": {"title": "Budget (demo)", "headers": ["Item", "Cost (₦)"], "rows": [["Rent", 150000], ["Food", 80000], ["Transport", 30000]]}}]
            if "calendar" in txt or "event" in txt or ".ics" in txt:
                import datetime as _d
                st = (_d.datetime.now(core.TZ) + _d.timedelta(days=1)).replace(hour=15, minute=0, second=0, microsecond=0).isoformat()
                return "", {"total": 80}, [{"name": "make_calendar_event", "args": {"title": "Meeting (demo)", "start": st, "location": "Ikeja"}}]
            if "issue" in txt: return "", {"total": 200}, [{"name": "github__create_issue", "args": {"repo": "demo/kairo", "title": "Add dark mode toggle"}}]
            if "repo" in txt: return "", {"total": 200}, [{"name": "github__list_repos", "args": {}}]
            t, u = self.generate(model, contents, system); return t, u, []
    llm = MockLLM(); runner = lambda cmd: "active\n" if "is-active" in cmd else "(mock) ok\n"
else:
    from llm import make_llm
    llm, DEFAULT_MODEL, PROVIDER = make_llm(os.environ); runner = None

vault = connectors.Vault(connectors.ensure_connector_key(os.path.join(BASE, ".env")))
mcp_factory = None
if MOCK:   # fake connectors so the UI can be previewed without real keys
    connectors.github.test = lambda cfg: "demo-user"
    connectors.paystack.test = lambda cfg: True
    for t in connectors.github.tools:
        if t.name == "list_repos": t.fn = lambda c, a, x: [{"name": "demo/kairo"}, {"name": "demo/portfolio"}]
        if t.name == "create_issue": t.fn = lambda c, a, x: {"url": "https://github.com/demo/kairo/issues/1"}
    class FakeMCP:
        def __init__(self, url, token): pass
        def list_tools(self): return [{"name": "search_docs", "description": "Search docs", "annotations": {"readOnlyHint": True}}, {"name": "create_page", "description": "Create a page"}]
        def call(self, name, args): return {"text": "ok"}
    mcp_factory = FakeMCP
TTS = make_tts()
core = Core(OWNER, llm, runner=runner, tts=TTS, vault=vault, mcp_factory=mcp_factory, default_model=None if MOCK else DEFAULT_MODEL)
core.db.execute("pragma busy_timeout=10000")
core.db.executescript("""create table if not exists websessions(token text primary key, created int, expires int, ua text);
create table if not exists weblogin(ip text primary key, fails int, locked_until int);
create table if not exists websignup(ip text, ts int);""")
if "uid" not in [r[1] for r in core.db.execute("pragma table_info(websessions)")]:
    core.db.execute("alter table websessions add column uid integer"); core.db.execute("delete from websessions"); core.db.commit()
lock = threading.Lock()
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

def client_ip(req: Request):
    cf = req.headers.get("cf-connecting-ip", "")   # set by the Cloudflare tunnel
    if cf: return cf.strip()
    xff = req.headers.get("x-forwarded-for", "")
    return (xff.split(",")[0].strip() if xff else req.client.host) or "?"

def authed(req: Request):
    """Returns the session's user id (owner = OWNER_ID, web users negative ids) or None."""
    tok = req.cookies.get(COOKIE)
    if not tok: return None
    with lock:
        r = core.db.execute("select expires,uid from websessions where token=?", (tok,)).fetchone()
        if not (r and r[0] > time.time()): return None
        if r[1] != OWNER:
            u = core.user(r[1])
            if not u or u[2] == "banned": return None
    return r[1]
def uid_of(req): return req.state.uid
def owner_only(req):
    if req.state.uid != OWNER: raise HTTPException(403, "Only the bot owner can do that.")

@app.middleware("http")
async def guard(req: Request, call_next):
    p = req.url.path
    if p.startswith("/api/") and req.method != "GET":
        # CSRF: SameSite=Strict cookie + custom header (cannot be sent cross-site without CORS preflight) + Origin check
        if req.headers.get("x-kairo") != "1": return JSONResponse({"error": "bad request"}, 403)
        origin = req.headers.get("origin")
        if origin and origin.split("://", 1)[-1] != req.headers.get("host"): return JSONResponse({"error": "bad origin"}, 403)
    req.state.uid = authed(req) if p.startswith("/api/") else None
    if p.startswith("/api/") and p not in ("/api/login", "/api/signup", "/api/signup/verify", "/api/signup/resend") and req.state.uid is None:
        return JSONResponse({"error": "login required"}, 401)
    if req.state.uid is not None and p.startswith("/api/") and not p.startswith(LOCK_FREE) and is_locked(req):
        return JSONResponse({"error": "locked", "locked": True}, 423)   # app lock is enforced here, not just in the UI
    resp = await call_next(req)
    keep = resp.headers.get("content-security-policy", "").startswith("sandbox")   # generated-page previews keep their sandbox CSP
    resp.headers.update({"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY"})
    if not keep: resp.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; script-src 'self'"
    if p == "/admin" or p.startswith("/admin."): resp.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; script-src 'self' https://cdn.jsdelivr.net; font-src https://cdn.jsdelivr.net data:"
    if p.startswith("/api/") and not p.startswith("/api/favicon/"): resp.headers["Cache-Control"] = "no-store"
    return resp

@app.post("/api/login")
async def login(req: Request, resp: Response):
    ip = client_ip(req); now = int(time.time())
    with lock: r = core.db.execute("select fails,locked_until from weblogin where ip=?", (ip,)).fetchone()
    if r and r[1] > now: raise HTTPException(429, f"Too many attempts. Try again in {(r[1]-now+59)//60} min.")
    body = await req.json(); pw = str(body.get("password", ""))[:200].encode()
    uname = str(body.get("username", "")).strip().lower()[:40]
    if uname in ("", "owner"):
        target, h = OWNER, PW_HASH
    else:
        with lock: row = core.db.execute("select uid,pw_hash,status from users where username=?", (uname,)).fetchone()
        target, h = (row[0], row[1].encode()) if row and row[1] and row[2] != "banned" else (None, DUMMY_HASH)
    ok = await asyncio.get_running_loop().run_in_executor(None, bcrypt.checkpw, pw, h) and target is not None
    with lock:
        if not ok:
            fails = 1 if (not r or r[1]) else r[0] + 1   # r[1] set = old lock expired -> start over
            core.db.execute("insert or replace into weblogin values(?,?,?)", (ip, 0 if fails >= MAX_FAILS else fails, now + LOCK_MIN*60 if fails >= MAX_FAILS else 0))
            core.db.commit()
            raise HTTPException(401, "Wrong password." + (f" Locked for {LOCK_MIN} min." if fails >= MAX_FAILS else f" {MAX_FAILS-fails} tries left."))
        core.db.execute("delete from weblogin where ip=?", (ip,))
        tok = secrets.token_urlsafe(32)
        core.db.execute("insert into websessions(token,created,expires,ua,uid) values(?,?,?,?,?)", (tok, now, now + SESSION_DAYS*86400, req.headers.get("user-agent", "")[:200], target))
        core.db.execute("delete from websessions where expires<?", (now,)); core.db.commit()
    resp.set_cookie(COOKIE, tok, max_age=SESSION_DAYS*86400, httponly=True, secure=True, samesite="strict", path="/")
    return {"ok": True}

DUMMY_HASH = bcrypt.hashpw(b"x", bcrypt.gensalt(12))   # equal timing for unknown usernames
USERNAME = __import__("re").compile(r"^[a-z0-9_]{3,20}$")
RESERVED = {"owner", "admin", "root", "kairo", "support"}

def notify_owner(replies):
    """Approval-mode requests from web sign-ups go to the owner's Telegram (if the bot token is set)."""
    tok = os.environ.get("TELEGRAM_BOT_TOKEN")
    for r in replies:
        if not (tok and r.to): continue
        kb = {"inline_keyboard": [[{"text": l, "callback_data": d} for l, d in r.buttons]]} if r.buttons else None
        try:
            import httpx
            httpx.post(f"https://api.telegram.org/bot{tok}/sendMessage", json={"chat_id": r.to, "text": r.text, **({"reply_markup": kb} if kb else {})}, timeout=10)
        except Exception: pass

# ---------- sign-up email verification (6-digit code, 10 min, 5 tries, 60s resend cooldown) ----------
import smtplib, ssl, hashlib, hmac
from email.message import EmailMessage
EMAIL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9._%+-]{0,62}[a-z0-9])?@(gmail\.com|googlemail\.com)$")
def _smtp_cfg():
    c = {k: os.environ.get("SMTP_" + k.upper(), "") for k in ("host", "port", "user", "password", "from", "security")}
    if c["user"].endswith("@gmail.com") and not c["host"]: c["host"] = "smtp.gmail.com"
    if not c["from"] and c["user"]: c["from"] = f"KairoAI <{c['user']}>"
    return c
def _send_code(to, code):
    c = _smtp_cfg()
    if not (c["host"] and c["from"]):
        print(f"[signup-mail MOCK] SMTP not configured; code for {to[:2]}***: {code}", flush=True); return "mock"
    m = EmailMessage(); m["From"], m["To"], m["Subject"] = c["from"], to, f"Your KairoAI code: {code}"
    m.set_content(f"Your KairoAI verification code is {code}\n\nIt expires in 10 minutes. If you didn't try to sign up, ignore this email.")
    port, sec = int(c["port"] or 587), (c["security"] or ("ssl" if c["port"] == "465" else "starttls")).lower()
    s = smtplib.SMTP_SSL(c["host"], port, context=ssl.create_default_context(), timeout=20) if sec == "ssl" else smtplib.SMTP(c["host"], port, timeout=20)
    try:
        if sec != "ssl": s.starttls(context=ssl.create_default_context())
        if c["user"]: s.login(c["user"], c["password"])
        s.send_message(m)
    finally:
        try: s.quit()
        except Exception: pass
    return "sent"
def _code_hash(email, code): return hmac.new(SIGNUP_KEY, f"{email}:{code}".encode(), hashlib.sha256).hexdigest()
SIGNUP_KEY = secrets.token_bytes(32)
with lock:
    core.db.executescript("""create table if not exists signup_pending(email text primary key, uname text, pw_hash text, invite text, code_hash text, expires int, tries int, last_sent int, ip text);
create table if not exists signup_sends(ip text, email text, ts int);""")
    try: core.db.execute("alter table users add column email text")
    except Exception: pass
    core.db.commit()
PENDING_CODES = {}   # email -> (code, expires); RAM only, for the owner's Admin view
def _rate(ip, email, now):
    q = core.db.execute
    if q("select count(*) from signup_sends where ip=? and ts>?", (ip, now - 3600)).fetchone()[0] >= 10: raise HTTPException(429, "Too many codes requested from your network. Try again in an hour.")
    if q("select count(*) from signup_sends where email=? and ts>?", (email, now - 3600)).fetchone()[0] >= 5: raise HTTPException(429, "Too many codes sent to this email. Try again in an hour.")
async def _deliver(email, code, ip, now):
    try: how = await asyncio.to_thread(_send_code, email, code)
    except Exception as e:
        print(f"[signup-mail] send failed: {type(e).__name__}", flush=True); raise HTTPException(502, "Couldn't send the code email right now. Try again in a minute.")
    with lock: core.db.execute("insert into signup_sends values(?,?,?)", (ip, email, now)); core.db.commit()
    return how

@app.post("/api/signup")
async def signup(req: Request, resp: Response):
    """Step 1: validate, then email a 6-digit code. The account is only created in /api/signup/verify."""
    ip = client_ip(req); now = int(time.time())
    b = await req.json()
    uname = str(b.get("username", "")).strip().lower(); pw = str(b.get("password", "")); email = str(b.get("email", "")).strip().lower()
    if not USERNAME.match(uname) or uname in RESERVED: raise HTTPException(400, "Username: 3–20 letters, numbers or _.")
    if not EMAIL_RE.match(email): raise HTTPException(400, "Enter a valid Gmail address (name@gmail.com).")
    if len(pw) < 8 or len(pw) > 200: raise HTTPException(400, "Password must be at least 8 characters.")
    if "confirm" in b and str(b.get("confirm")) != pw: raise HTTPException(400, "Passwords don't match.")
    if not core.get("signup_open", True): raise HTTPException(403, "Sign-ups are closed right now.")
    with lock:
        if core.db.execute("select count(*) from websignup where ip=? and ts>?", (ip, now - 3600)).fetchone()[0] >= 5:
            raise HTTPException(429, "Too many sign-ups from your network. Try again later.")
        if core.db.execute("select 1 from users where username=?", (uname,)).fetchone(): raise HTTPException(409, "That username is taken.")
        if core.db.execute("select 1 from users where lower(email)=?", (email,)).fetchone(): raise HTTPException(409, "That email already has an account. Sign in instead.")
        if core.db.execute("select 1 from signup_pending where uname=? and email<>? and expires>?", (uname, email, now)).fetchone(): raise HTTPException(409, "That username is taken.")
        row = core.db.execute("select last_sent from signup_pending where email=?", (email,)).fetchone()
        if row and now - row[0] < 60: raise HTTPException(429, f"Wait {60 - (now - row[0])}s before requesting another code.")
        _rate(ip, email, now)
    h = (await asyncio.get_running_loop().run_in_executor(None, bcrypt.hashpw, pw.encode(), bcrypt.gensalt(12))).decode()
    code = f"{secrets.randbelow(10**6):06d}"
    how = await _deliver(email, code, ip, now)
    PENDING_CODES[email] = (code, now + 600)
    with lock:
        core.db.execute("insert or replace into signup_pending values(?,?,?,?,?,?,?,?,?)", (email, uname, h, str(b.get("invite", "")).strip(), _code_hash(email, code), now + 600, 0, now, ip)); core.db.commit()
    return {"ok": True, "pending": True, "email": email, "mock": how == "mock"}

@app.post("/api/signup/resend")
async def signup_resend(req: Request):
    ip = client_ip(req); now = int(time.time()); email = str((await req.json()).get("email", "")).strip().lower()
    with lock:
        row = core.db.execute("select last_sent from signup_pending where email=?", (email,)).fetchone()
        if not row: raise HTTPException(400, "Start sign-up again.")
        if now - row[0] < 60: raise HTTPException(429, f"Wait {60 - (now - row[0])}s before requesting another code.")
        _rate(ip, email, now)
    code = f"{secrets.randbelow(10**6):06d}"; await _deliver(email, code, ip, now); PENDING_CODES[email] = (code, now + 600)
    with lock: core.db.execute("update signup_pending set code_hash=?, expires=?, tries=0, last_sent=? where email=?", (_code_hash(email, code), now + 600, now, email)); core.db.commit()
    return {"ok": True}

@app.post("/api/signup/verify")
async def signup_verify(req: Request, resp: Response):
    ip = client_ip(req); now = int(time.time()); b = await req.json()
    email = str(b.get("email", "")).strip().lower(); code = re.sub(r"\D", "", str(b.get("code", "")))
    if len(code) != 6: raise HTTPException(400, "Enter the 6-digit code from the email.")
    with lock:
        row = core.db.execute("select uname,pw_hash,invite,code_hash,expires,tries from signup_pending where email=?", (email,)).fetchone()
        if not row: raise HTTPException(400, "No pending sign-up for that email. Start again.")
        uname, h, invite, ch, exp, tries = row
        if now > exp: raise HTTPException(400, "That code has expired. Tap Resend code.")
        if tries >= 5: raise HTTPException(429, "Too many wrong codes. Tap Resend code for a new one.")
        if not hmac.compare_digest(ch, _code_hash(email, code)):
            core.db.execute("update signup_pending set tries=tries+1 where email=?", (email,)); core.db.commit()
            left = 4 - tries; raise HTTPException(400, f"Wrong code. {left} tr{'y' if left == 1 else 'ies'} left." if left else "Wrong code. Tap Resend code for a new one.")
        if core.db.execute("select 1 from users where username=?", (uname,)).fetchone(): raise HTTPException(409, "That username was just taken. Start again with another.")
        uid = min(-1, (core.db.execute("select min(uid) from users").fetchone()[0] or 0) - 1)
        status, reps = core.register(uid, uname, "web", invite or None)
        if status == "needs_invite": raise HTTPException(403, "KairoAI is invite-only right now. Enter a valid invite code.")
        core.db.execute("update users set username=?, pw_hash=?, email=? where uid=?", (uname, h, email, uid))
        core.db.execute("delete from signup_pending where email=?", (email,)); PENDING_CODES.pop(email, None)
        core.db.execute("insert into websignup values(?,?)", (ip, now))
        tok = secrets.token_urlsafe(32)
        core.db.execute("insert into websessions(token,created,expires,ua,uid) values(?,?,?,?,?)", (tok, now, now + SESSION_DAYS*86400, req.headers.get("user-agent", "")[:200], uid))
        core.db.commit()
    await asyncio.to_thread(notify_owner, reps)
    resp.set_cookie(COOKIE, tok, max_age=SESSION_DAYS*86400, httponly=True, secure=True, samesite="strict", path="/")
    return {"ok": True, "status": status}

async def _legacy_signup_unused(req: Request, resp: Response):
    ip = client_ip(req); now = int(time.time())
    b = await req.json()
    uname = str(b.get("username", "")).strip().lower(); pw = str(b.get("password", ""))
    if not USERNAME.match(uname) or uname in RESERVED: raise HTTPException(400, "Username: 3–20 letters, numbers or _.")
    if len(pw) < 8 or len(pw) > 200: raise HTTPException(400, "Password must be at least 8 characters.")
    if not core.get("signup_open", True): raise HTTPException(403, "Sign-ups are closed right now.")
    with lock:
        if core.db.execute("select count(*) from websignup where ip=? and ts>?", (ip, now - 3600)).fetchone()[0] >= 5:
            raise HTTPException(429, "Too many sign-ups from your network. Try again later.")
        if core.db.execute("select 1 from users where username=?", (uname,)).fetchone(): raise HTTPException(409, "That username is taken.")
    h = (await asyncio.get_running_loop().run_in_executor(None, bcrypt.hashpw, pw.encode(), bcrypt.gensalt(12))).decode()
    with lock:
        uid = min(-1, (core.db.execute("select min(uid) from users").fetchone()[0] or 0) - 1)
        status, reps = core.register(uid, uname, "web", str(b.get("invite", "")).strip() or None)
        if status == "needs_invite": raise HTTPException(403, "KairoAI is invite-only right now. Enter a valid invite code.")
        core.db.execute("update users set username=?, pw_hash=? where uid=?", (uname, h, uid))
        core.db.execute("insert into websignup values(?,?)", (ip, now))
        tok = secrets.token_urlsafe(32)
        core.db.execute("insert into websessions(token,created,expires,ua,uid) values(?,?,?,?,?)", (tok, now, now + SESSION_DAYS*86400, req.headers.get("user-agent", "")[:200], uid))
        core.db.commit()
    await asyncio.to_thread(notify_owner, reps)
    resp.set_cookie(COOKIE, tok, max_age=SESSION_DAYS*86400, httponly=True, secure=True, samesite="strict", path="/")
    return {"ok": True, "status": status}

@app.post("/api/logout")
def logout(req: Request, resp: Response):
    with lock: core.db.execute("delete from websessions where token=?", (req.cookies.get(COOKIE),)); core.db.commit()
    resp.delete_cookie(COOKIE, path="/"); return {"ok": True}

def out(replies, sources=None, elapsed=None):
    r_ = _out(replies)
    if sources is not None: r_["sources"] = sources; r_["elapsed"] = elapsed
    return r_

_ulocks = {}
def user_lock(uid):
    with lock: return _ulocks.setdefault(uid, threading.Lock())

def run_traced(fn, *a, progress=None):
    """Chat work runs concurrently across users (one request at a time per user) so one slow
    search can't block everyone else. SQLite is in serialized threading mode."""
    with user_lock(a[0] if a and isinstance(a[0], int) else 0):
        core.begin_trace(progress)
        try: reps = fn(*a)
        finally:
            src, el = core.take_sources(), core.elapsed(); core.end_trace()
    return reps, src, el

def _out(replies):
    res = []
    for r in replies:
        if r.file_path:
            name = os.path.basename(r.file_path)
            f = {"url": f"/api/files/{name}", "name": name.split("-", 1)[-1], "size": os.path.getsize(r.file_path), "image": name.endswith(".png"), "preview": name.endswith(".html")}
            pv = os.path.splitext(r.file_path)[0] + ".preview.png"
            if os.path.exists(pv): f["docpreview"] = f"/api/files/{os.path.basename(pv)}"
            if res: res[-1].setdefault("files", []).append(f)
            else: res.append({"text": "", "files": [f]})
            continue
        if r.voice_path:
            name = os.path.basename(r.voice_path)
            if res: res[-1]["audio"] = f"/api/audio/{name}"
            else: res.append({"text": "", "audio": f"/api/audio/{name}"})
        else:
            txt, fu = core.split_fu(r.text); fu = list(r.followups or []) or fu
            res.append({"text": txt, "buttons": [{"label": l, "data": d} for l, d in r.buttons], **({"followups": fu} if fu else {})})
    return {"replies": res}

def privately(fn, on, space=""):
    def w(*a):
        core.tl.private = bool(on); core.tl.space = "assistant" if space == "assistant" else ""
        try: return fn(*a)
        finally: core.tl.private = False; core.tl.space = ""
    return w

def run(fn, *a):
    with user_lock(a[0] if a and isinstance(a[0], int) else 0): return fn(*a)

@app.post("/api/private/clear")
def private_clear(req: Request):
    core.PRIV.pop(uid_of(req), None); return {"ok": True}

@app.get("/api/me")
def me(req: Request):
    uid = uid_of(req)
    with lock: u = core.user(uid)
    locked = is_locked(req)
    return {"ok": True, "locked": locked, "owner": uid == OWNER, "name": "Owner" if uid == OWNER else (u[1] if u else ""), "status": "active" if uid == OWNER else (u[2] if u else "unknown"), "mode": core.access_mode(), "mock": MOCK}

@app.get("/api/history")
def history(req: Request, limit: int = 200, cid: int = 0):
    uid = uid_of(req)
    with lock:
        cid = cid or core.current_chat(uid) or 0
        rows = core.chat_messages(uid, cid, min(limit, 400)) if cid else []
    return {"cid": cid or None, "messages": [{"role": "user" if r == "user" else "bot", "text": t, "ts": ts} for r, t, ts in rows]}

@app.get("/api/chats")
def chats(req: Request, q: str = "", space: str = ""):
    with lock: return {"chats": core.list_chats(uid_of(req), q=q, space="assistant" if space == "assistant" else ""), "current": core.current_chat(uid_of(req))}

@app.post("/api/chats/new")
def chats_new(req: Request):
    with lock: core.new_chat(uid_of(req))
    return {"ok": True}

@app.post("/api/chats/{cid}/open")
def chats_open(cid: int, req: Request):
    with lock:
        if not core.open_chat(uid_of(req), cid): raise HTTPException(404, "Chat not found")
    return history(req, cid=cid)

@app.post("/api/chats/{cid}/delete")
def chats_delete(cid: int, req: Request):
    with lock:
        if not core.delete_chat(uid_of(req), cid): raise HTTPException(404, "Chat not found")
        if core.get(f"cur_chat:{uid_of(req)}") == cid: core.new_chat(uid_of(req))
    return {"ok": True}

@app.post("/api/chats/{cid}/rename")
async def chats_rename(cid: int, req: Request):
    title = str((await req.json()).get("title", "")).strip()[:80]
    if not title: raise HTTPException(400, "empty")
    with lock:
        if not core.rename_chat(uid_of(req), cid, title): raise HTTPException(404, "Chat not found")
    return {"ok": True}

@app.post("/api/chat")
async def chat(req: Request):
    text = str((await req.json()).get("text", "")).strip()[:8000]
    if not text: raise HTTPException(400, "empty")
    if text.startswith("/"):
        name, _, args = text[1:].partition(" ")
        return out(await asyncio.to_thread(run, core.cmd, uid_of(req), name.lower(), args))
    reps, src, el = await asyncio.to_thread(run_traced, core.handle_text, uid_of(req), text)
    return out(reps, src, el)

_img_rate = {}
@app.post("/api/image")
async def image_create(req: Request):
    """Direct image generation (+ menu / chat trigger). Private Chat: nothing is saved, the image comes back inline."""
    import imagegen as IG, base64 as _b64
    b = await req.json(); uid = uid_of(req); owner = uid == OWNER
    prompt = re.sub(r"\s+", " ", str(b.get("prompt", ""))).strip()[:900]; size = b.get("size") if b.get("size") in ("square", "portrait", "landscape") else "square"
    priv = bool(b.get("private"))
    if len(prompt) < 3: raise HTTPException(400, "Describe the image you want.")
    bad = IG.check_prompt(prompt)
    if bad: return {"refused": bad}
    now = time.time(); day = core.today(); key = f"img:{day}:{uid}"
    with lock:
        n = core.get(key, 0) or 0; cap = core.get("image_daily_cap", core.IMAGE_DAILY_CAP)
        if not owner:
            recent = [t for t in _img_rate.get(uid, []) if now - t < 3600]
            if cap and n >= cap: raise HTTPException(429, f"Daily image limit reached ({cap} per day). It resets at midnight.")
            if len(recent) >= int(core.get("image_hourly_cap", 5) or 5): raise HTTPException(429, "Hourly image limit reached. Try again later.")
            if recent and now - recent[-1] < 20: raise HTTPException(429, f"Please wait {int(20 - (now - recent[-1]))}s before the next image.")
            recent.append(now); _img_rate[uid] = recent
    try: png, who = await asyncio.to_thread(IG.generate, prompt, core.http, None, size)
    except Exception as e:
        m = str(e)
        if m.startswith("busy:"): raise HTTPException(503, f"The image service is busy. Try again in about {m[5:]} seconds.")
        print(f"[imagegen] failed: {m[:200]}", flush=True); raise HTTPException(502, "Image generation failed. Try again.")
    with lock: core.set(key, n + 1); core.db.commit()
    if priv: return {"ok": True, "data": "data:image/png;base64," + _b64.b64encode(png).decode(), "provider": who, "size": size}
    p = core.files.new(uid, "img-" + (re.sub(r"[^A-Za-z0-9]+", "-", prompt[:40]).strip("-").lower() or "image") + ".png")
    open(p, "wb").write(png); name = os.path.basename(p)
    try: cid = int(b["cid"]) if b.get("cid") else None
    except (TypeError, ValueError): cid = None
    with lock:
        t = int(now)
        if not (cid and core.db.execute("select 1 from chats where id=? and uid=?", (cid, uid)).fetchone()):
            cid = core.db.execute("insert into chats(uid,title,created,updated) values(?,?,?,?)", (uid, ("🎨 " + prompt)[:48], t, t)).lastrowid; core.uset(uid, "cur_chat", cid)
        if True:
            core.db.executemany("insert into history(uid,role,text,ts,cid) values(?,?,?,?,?)", [(uid, "user", f"🎨 Create image ({size}): {prompt}", t, cid), (uid, "model", f"Here's your image.\n[file: {name}]", t, cid)])
            core.db.execute("update chats set updated=? where id=?", (t, cid)); core.db.commit()
    return {"ok": True, "url": f"/api/files/{name}", "name": name, "provider": who, "size": size, "cid": cid}

HARD_LIMIT = 60
@app.post("/api/chat/stream")
async def chat_stream(req: Request):
    """NDJSON stream: {"type":"status",text,elapsed,sources} events while tools run, then {"type":"done",replies,sources,elapsed}."""
    body = await req.json(); text = str(body.get("text", "")).strip()[:8000]; voice = bool(body.get("voice")); think = bool(body.get("think")); priv = bool(body.get("private")); space = "assistant" if body.get("space") == "assistant" else ""
    try: cid = int(body["cid"]) if body.get("cid") else None
    except (TypeError, ValueError): cid = None
    if not text: raise HTTPException(400, "empty")
    uid = uid_of(req); loop = asyncio.get_running_loop(); q = asyncio.Queue()
    def progress(msg, el):
        loop.call_soon_threadsafe(q.put_nowait, {"type": "status", "text": msg, "elapsed": el, "sources": list(core.tl.sources or [])})
    def work():
        try:
            core.tl.cid = cid; core.tl.think = think; core.tl.private = priv; core.tl.space = space
            if text.startswith("/"):
                name, _, args = text[1:].partition(" ")
                reps, src, el = run_traced(core.cmd, uid, name.lower(), args, progress=progress)
            elif voice:
                def emit(sent): loop.call_soon_threadsafe(q.put_nowait, {"type": "sentence", "text": sent})
                reps, src, el = run_traced(core.voice_turn, uid, text, emit, progress=progress)
            else: reps, src, el = run_traced(core.handle_text, uid, text, progress=progress)
            ev = {"type": "done", **out(reps, src, el)}
        except Exception as e: ev = {"type": "error", "error": str(e)[:300]}
        finally: core.tl.cid = None; core.tl.think = False; core.tl.private = False; core.tl.space = ""
        if ev.get("type") == "done":
            ev["cid"] = core.current_chat(uid)
            if not voice and not priv: threading.Thread(target=_notify_reply, args=(uid, ev["cid"], reps), daemon=True).start()
        loop.call_soon_threadsafe(q.put_nowait, ev)
    loop.run_in_executor(None, work)
    t0 = time.time()
    async def gen():
        yield json.dumps({"type": "status", "text": "💭 Thinking…", "elapsed": 0.0, "sources": []}) + "\n"
        last_src = []
        while True:
            try: ev = await asyncio.wait_for(q.get(), timeout=5)
            except asyncio.TimeoutError:   # heartbeat: keeps Cloudflare/proxies from timing out (524) on slow searches
                if time.time() - t0 > HARD_LIMIT:   # absolute guarantee: never leave the user waiting past ~60s
                    msg = ("⏱ Sorry – that's taking much longer than usual, so I stopped waiting. "
                           + ("Here are the sources I found so far; " if last_src else "") + "please try again or ask a more specific question.")
                    yield json.dumps({"type": "done", "replies": [{"text": msg, "buttons": []}], "sources": last_src, "elapsed": round(time.time() - t0, 1), "timeout": True}, ensure_ascii=False) + "\n"
                    break
                yield json.dumps({"type": "ping", "elapsed": round(time.time() - t0, 1)}) + "\n"; continue
            if ev.get("sources"): last_src = ev["sources"]
            yield json.dumps(ev, ensure_ascii=False) + "\n"
            if ev["type"] in ("done", "error"): break
    return StreamingResponse(gen(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

FAVDIR = os.path.join(BASE, "favicons"); os.makedirs(FAVDIR, exist_ok=True)
@app.get("/api/favicon/{domain}")
def favicon(domain: str):
    """Site icons are proxied + cached so the browser never contacts third parties (keeps CSP img-src 'self')."""
    import re as _re, httpx as _hx
    d = domain.lower()
    if not _re.fullmatch(r"[a-z0-9.-]{3,100}", d) or "." not in d: raise HTTPException(400)
    p = os.path.join(FAVDIR, d + ".ico")
    if not os.path.exists(p) or time.time() - os.path.getmtime(p) > 7 * 86400:
        data = b""
        try:
            r = _hx.get(f"https://icons.duckduckgo.com/ip3/{d}.ico", timeout=6, follow_redirects=True)
            if r.status_code == 200 and len(r.content) < 200_000: data = r.content
        except Exception: pass
        with open(p, "wb") as f: f.write(data)
    if os.path.getsize(p) == 0:   # no icon upstream: serve a neutral letter badge instead of a 404
        L = (d.split(".")[-2] if d.count(".") else d)[:1].upper()
        svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="8" fill="#8a8478"/><text x="16" y="22" font-family="sans-serif" font-size="17" font-weight="700" fill="#fff" text-anchor="middle">{L}</text></svg>'
        return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})
    return FileResponse(p, media_type="image/x-icon", headers={"Cache-Control": "public, max-age=604800"})

# ---------- hands-free voice mode ----------
FR_WORDS = re.compile(r"\b(je|tu|vous|nous|est|c'est|les|des|une|pour|avec|bonjour|merci|quoi|comment|pourquoi|oui|non|très|aujourd'hui|qu'|ça|être|avoir|suis|êtes|mon|ma|mes|dans|sur|pas)\b", re.I)
def detect_lang(t):
    w = re.findall(r"[\wàâçéèêëîïôûùüÿœ']+", t or "")
    if not w: return "en"
    fr = len(FR_WORDS.findall(t)) + 2 * len(re.findall(r"[àâçéèêëîïôûùœ]", t))
    return "fr" if fr / max(len(w), 1) > 0.18 else "en"
FR_VOICE = {"A": "fr-FR-HenriNeural", "B": "fr-FR-DeniseNeural", "C": "fr-FR-HenriNeural"}

@app.post("/api/voice/stt")
async def voice_stt(req: Request, file: UploadFile = File(...)):
    data = await file.read()
    if len(data) < 800: return {"text": "", "lang": "en"}
    if len(data) > 8_000_000: raise HTTPException(413, "Recording too long")
    mime = (file.content_type or "audio/webm").split(";")[0]
    if not mime.startswith("audio/"): mime = "audio/webm"
    if MOCK: return {"text": "hello from mock voice", "lang": "en"}
    try: text = await asyncio.wait_for(asyncio.to_thread(core.transcribe, data, mime), 25)
    except asyncio.TimeoutError: raise HTTPException(504, "Transcription took too long")
    if text.startswith("⚠️"): raise HTTPException(503, text)
    return {"text": text[:2000], "lang": detect_lang(text)}

@app.post("/api/voice/tts")
async def voice_tts(req: Request):
    b = await req.json(); text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", str(b.get("text", "")))
    text = re.sub(r"https?://\S+|[*_#`>|~]", "", text); text = re.sub(r"\s+", " ", text).strip()[:600]
    if not text: raise HTTPException(400, "empty")
    lang = b.get("lang") if b.get("lang") in ("en", "fr") else detect_lang(text)
    vid = core.uget(uid_of(req), "voice_id", "A")
    voice = FR_VOICE.get(vid, "fr-FR-HenriNeural") if lang == "fr" else VOICES.get(vid, VOICES["A"])[0]
    if MOCK:
        path = await asyncio.to_thread(TTS, text, voice); return FileResponse(path, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})
    t0 = time.time(); data = await asyncio.to_thread(lambda: asyncio.run(hedged_tts(text, voice)))
    print(f"tts {time.time() - t0:.2f}s {len(text)} chars {len(data or b'')} bytes", flush=True)
    if not data: raise HTTPException(504, "Speech took too long")
    return Response(data, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})

@app.get("/api/voice/tts.mp3")
async def voice_tts_stream(req: Request, text: str = "", lang: str = ""):
    """Progressive MP3: Safari starts playing after the first ~0.6s instead of waiting for the whole clip."""
    uid = uid_of(req)
    text = re.sub(r"https?://\S+|[*_#`>|~]", "", text); text = re.sub(r"\s+", " ", text).strip()[:600]
    if not text: raise HTTPException(400, "empty")
    lang = lang if lang in ("en", "fr") else detect_lang(text)
    vid = core.uget(uid, "voice_id", "A")
    voice = FR_VOICE.get(vid, "fr-FR-HenriNeural") if lang == "fr" else VOICES.get(vid, VOICES["A"])[0]
    return StreamingResponse(hedged_stream(text, voice), media_type="audio/mpeg", headers={"Cache-Control": "no-store"})

async def hedged_stream(text, voice, hedge_after=0.9, max_tries=3, limit=20):
    """edge-tts sometimes stalls 4-12s or sends no audio: race a fresh request when the first is slow, stream the winner."""
    import edge_tts
    loop = asyncio.get_running_loop(); qs, tasks = [], []
    async def run(q):
        try:
            async for c in edge_tts.Communicate(text, voice).stream():
                if c["type"] == "audio": await q.put(c["data"])
        except Exception: pass
        await q.put(None)
    def launch():
        q = asyncio.Queue(); qs.append(q); tasks.append(asyncio.create_task(run(q)))
    launch(); start = loop.time(); winner = None
    try:
        while winner is None and loop.time() - start < limit:
            for q in list(qs):
                if not q.empty():
                    x = q.get_nowait()
                    if x is None:
                        qs.remove(q)
                        if len(tasks) < max_tries and not qs: launch()
                    else: winner = q; print(f"tts-stream {voice} {len(text)}c first audio {loop.time()-start:.2f}s try {qs.index(q)+1}/{len(tasks)}", flush=True); yield x; break
            if winner is None:
                if not qs and len(tasks) >= max_tries: return
                if len(tasks) < max_tries and loop.time() - start > hedge_after * len(tasks): launch()
                await asyncio.sleep(0.03)
        if winner is None: return
        for t, q in zip(tasks, qs):
            pass
        while True:
            x = await asyncio.wait_for(winner.get(), limit)
            if x is None: break
            yield x
    finally:
        for t in tasks:
            if not t.done(): t.cancel()

async def _tts_once(text, voice, first_evt):
    import edge_tts
    out = bytearray()
    async for c in edge_tts.Communicate(text, voice).stream():
        if c["type"] == "audio":
            out += c["data"]
            if not first_evt.is_set(): first_evt.set()
    return bytes(out)
async def hedged_tts(text, voice, hedge_after=1.1, limit=15):
    """edge-tts usually answers in ~0.6s but sometimes stalls 5-10s: start a second request if the first is slow, keep whichever finishes first."""
    e1, e2 = asyncio.Event(), asyncio.Event()
    t1 = asyncio.create_task(_tts_once(text, voice, e1)); tasks = [t1]
    try:
        try: await asyncio.wait_for(e1.wait(), hedge_after)
        except asyncio.TimeoutError: tasks.append(asyncio.create_task(_tts_once(text, voice, e2)))
        end = asyncio.get_running_loop().time() + limit
        pending = set(tasks)
        while pending:
            done, pending = await asyncio.wait(pending, timeout=max(0.1, end - asyncio.get_running_loop().time()), return_when=asyncio.FIRST_COMPLETED)
            if not done: break
            for d in done:
                if not d.exception() and d.result(): return d.result()
        return b""
    finally:
        for t in tasks:
            if not t.done(): t.cancel()

@app.post("/api/upload")
async def upload(req: Request, file: UploadFile = File(...), caption: str = Form(""), private: str = Form(""), space: str = Form("")):
    data = await file.read()
    if len(data) > 19_000_000: raise HTTPException(413, "File too big (max 19 MB)")
    mime = (file.content_type or "application/octet-stream").split(";")[0]
    fn = (file.filename or "").lower()
    if fn.endswith((".heic", ".heif")): mime = "image/heic"
    elif fn.endswith(".csv"): mime = "text/csv"
    elif fn.endswith(".xlsx"): mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    elif fn.endswith(".docx"): mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    if caption.strip().lower().startswith(("/learn", "learn this")):
        return out(await asyncio.to_thread(run, lambda: [core.learn_file(uid_of(req), data, mime, caption, file.filename or "", caption.lower().startswith("/learn shared"))]))
    if mime.startswith("text/") and mime != "text/csv":
        return out(await asyncio.to_thread(run, privately(core.handle_text, private, space), uid_of(req), (caption or "Summarise this file:") + "\n\n" + data.decode("utf-8", "ignore")[:30000]))
    if not (mime.startswith(("image/", "audio/")) or mime in ("application/pdf", "text/csv", "application/vnd.ms-excel", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")):
        raise HTTPException(415, f"I can read photos (incl. HEIC), PDFs, spreadsheets, text files and voice notes, not {mime}.")
    uid = uid_of(req); img = None
    if mime.startswith("image/") and not private:
        img = await asyncio.to_thread(save_upload_image, uid, data, mime, fn)
    res = out(await asyncio.to_thread(run, privately(core.handle_media, private, space), uid, data, mime, caption))
    if img:
        with lock:
            row = core.db.execute("select id,text from history where uid=? and role='user' order by id desc limit 1", (uid,)).fetchone()
            if row and not row[1].startswith("[image:"):
                core.db.execute("update history set text=? where id=?", (f"[image:{img}]\n" + row[1], row[0])); core.db.commit()
        res["user_image"] = f"/api/files/{img}"
    return res

def save_upload_image(uid, data, mime, fn):
    """Keep the user's photo (in their own files folder) so it shows as a thumbnail in their chat."""
    try:
        from PIL import Image, ImageOps
        import io
        if mime == "image/heic":
            try: import pillow_heif; pillow_heif.register_heif_opener()
            except Exception: return None
        im = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB"); im.thumbnail((1600, 1600))
        p = core.files.new(uid, "upload.jpg"); im.save(p, "JPEG", quality=85); core.files.finish(uid, p)
        return os.path.basename(p)
    except Exception: return None

# ---------- knowledge base, rules, accuracy ----------
@app.get("/api/kb")
def kb_get(req: Request):
    uid = uid_of(req)
    with lock:
        return {"docs": core.kb.list(uid), "rules": [r for _, r in core.kb.rules(uid)], "accuracy": core.accuracy_on(uid), "owner": uid == OWNER,
                "engine": "Gemini embeddings + BM25" if core.kb.embed else "BM25 keyword search (add GEMINI_API_KEY for semantic search)",
                "limits": {"docs": core.KBm.USER_MAX_DOCS, "per_hour": core.KBm.LEARN_PER_HOUR, "crawl": core.KBm.CRAWL_MAX_USER} if uid != OWNER else None}

@app.post("/api/kb/url")
async def kb_url(req: Request):
    b = await req.json(); url = str(b.get("url", "")).strip()[:500]
    arg = ("shared " if b.get("shared") else "") + ("site " if b.get("site") else "") + url
    return out(await asyncio.to_thread(run, core.cmd, uid_of(req), "learn", arg))

@app.post("/api/kb/upload")
async def kb_upload(req: Request, file: UploadFile = File(...), shared: str = Form(""), title: str = Form("")):
    data = await file.read()
    if len(data) > 19_000_000: raise HTTPException(413, "File too big (max 19 MB)")
    fn = file.filename or "upload"; mime = (file.content_type or "application/octet-stream").split(";")[0]
    low = fn.lower()
    for ext, m in ((".heic", "image/heic"), (".csv", "text/csv"), (".xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
                   (".docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"), (".pdf", "application/pdf"), (".md", "text/markdown"), (".txt", "text/plain")):
        if low.endswith(ext): mime = m
    def go():
        g = core.gate(uid_of(req), count=False)
        return [g] if g else [core.learn_file(uid_of(req), data, mime, title or fn, fn, shared == "1")]
    return out(await asyncio.to_thread(run, go))

@app.post("/api/kb/forget")
async def kb_forget(req: Request):
    b = await req.json()
    return out(await asyncio.to_thread(run, core.cmd, uid_of(req), "kb", f"forget {'shared ' if b.get('shared') else ''}{int(b['id'])}"))

@app.post("/api/kb/rules")
async def kb_rules(req: Request):
    b = await req.json()
    if b.get("add"): return out(await asyncio.to_thread(run, core.cmd, uid_of(req), "rules", "add " + str(b["add"])[:400]))
    return out(await asyncio.to_thread(run, core.cmd, uid_of(req), "rules", f"delete {int(b['delete'])}"))

@app.post("/api/feedback")
async def feedback(req: Request):
    """👍/👎 on a reply. Saved; a 👎 with a note becomes a standing rule (same as the feedback-rules feature)."""
    b = await req.json(); uid = uid_of(req)
    up = bool(b.get("up")); note = str(b.get("note", "")).strip()[:300]
    with lock:
        core.db.execute("create table if not exists feedback(id integer primary key, uid integer, up integer, reply text, note text, ts integer)")
        core.db.execute("insert into feedback(uid,up,reply,note,ts) values(?,?,?,?,?)", (uid, int(up), str(b.get("reply", ""))[:2000], note, int(time.time()))); core.db.commit()
    if note and not up:
        await asyncio.to_thread(run, core.cmd, uid, "rules", "add " + note)
        return {"ok": True, "rule": note}
    return {"ok": True}

@app.get("/api/modes")
def modes(req: Request):
    with lock: return {"accurate": bool(core.accuracy_on(uid_of(req)))}

@app.post("/api/kb/accuracy")
async def kb_accuracy(req: Request):
    b = await req.json()
    return out(await asyncio.to_thread(run, core.cmd, uid_of(req), "accuracy", "on" if b.get("on") else "off"))

@app.post("/api/confirm")
async def confirm(req: Request):
    return out(await asyncio.to_thread(run, core.callback, uid_of(req), str((await req.json()).get("data", ""))))

@app.get("/api/files/{name}")
def get_file(name: str, req: Request, view: int = 0):
    p = core.files.path(uid_of(req), name)          # only inside the caller's own folder
    if not p: raise HTTPException(404)
    nice = os.path.basename(p).split("-", 1)[-1]
    if p.endswith((".jpg", ".jpeg")): return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})
    if p.endswith(".png") or (view and p.endswith(".html")):
        resp = FileResponse(p, media_type="image/png" if p.endswith(".png") else "text/html")
        if p.endswith(".html"):   # preview in an opaque, sandboxed origin: can't reach KairoAI's cookies or API
            resp.headers["Content-Security-Policy"] = "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline' https://cdn.jsdelivr.net; style-src 'unsafe-inline' https:; img-src data: https:; font-src https: data:"
        return resp
    return FileResponse(p, filename=nice, media_type="application/octet-stream")

@app.post("/api/location")
async def location(req: Request):
    b = await req.json()
    return out(await asyncio.to_thread(run, core.handle_location, uid_of(req), float(b["lat"]), float(b["lon"])))

@app.get("/api/audio/{name}")
def audio(name: str):
    p = os.path.join(AUDIO, os.path.basename(name))
    if not os.path.exists(p): raise HTTPException(404)
    return FileResponse(p, media_type="audio/mpeg")

@app.get("/api/settings")
def settings(req: Request):
    uid = uid_of(req); own = uid == OWNER
    with lock:
        usage = [dict(model=m, prompt=p, output=o, total=t, calls=c) for m, p, o, t, c in
                 core.db.execute("select model,prompt,output,total,calls from usage where day=?", (core.today(),))]
        rem = [dict(id=i, due=d, when=core.fmt_time(d), text=t) for i, d, t in
               core.db.execute("select id,due,text from reminders where uid=? and done=0 order by due", (uid,))]
        mine = (core.db.execute("select msgs from usage_user where day=? and uid=?", (core.today(), uid)).fetchone() or [0])[0]
        base = {"owner": own, "voice": core.uget(uid, "voice", False), "voice_id": core.uget(uid, "voice_id", "A"),
                "voices": [dict(id=k, name=n, desc=d) for k, (n, d) in VOICES.items()], "facts": core.facts(uid), "reminders": rem}
        if not own:
            return {**base, "my_msgs": mine, "my_cap": core.get(f"user_cap:{uid}", core.get("user_daily_cap", core.DEFAULT_USER_CAP))}
        return {**base, "voice": core.uget(uid, "voice", False), "voice_id": core.uget(uid, "voice_id", "A"),
                "voices": [dict(id=k, name=n, desc=d) for k, (n, d) in VOICES.items()],
                "models": core.models(), "usage": usage, "tokens_today": core.tokens_today(), "cap": core.get("daily_cap", 0),
                "facts": core.facts(uid), "reminders": rem, "access_mode": core.access_mode(),
                "user_cap": core.get("user_daily_cap", core.DEFAULT_USER_CAP), "global_cap": core.get("global_daily_cap", core.DEFAULT_GLOBAL_CAP),
                "users": core.db.execute("select count(*) from users where status='active'").fetchone()[0]}

@app.post("/api/settings")
async def set_settings(req: Request):
    b = await req.json(); msgs = []; uid = uid_of(req)
    if uid != OWNER and any(k in b for k in ("model_task", "cap", "access_mode", "user_cap", "global_cap")): raise HTTPException(403, "Only the bot owner can change that.")
    with lock:
        if b.get("access_mode"): msgs += core.cmd(OWNER, "access", str(b["access_mode"]))
        if "user_cap" in b: msgs += core.cmd(OWNER, "cap", f"user {int(b['user_cap'])}")
        if "global_cap" in b: msgs += core.cmd(OWNER, "cap", f"global {int(b['global_cap'])}")
        if "voice" in b: msgs += core.cmd(uid, "voice", "on" if b["voice"] else "off")
        if b.get("voice_id"): msgs += core.cmd(uid, "voice", str(b["voice_id"]))
        if b.get("model_task") and b.get("model"): msgs += core.cmd(uid, "model", f"{b['model_task']} {b['model']}")
        if "cap" in b: msgs += core.cmd(uid, "usage", f"cap {int(b['cap'])}")
        if b.get("remember"): msgs += core.cmd(uid, "remember", str(b["remember"])[:500])
        if b.get("forget"): msgs += core.cmd(uid, "forget", str(b["forget"]))
        if b.get("cancel_reminder"): msgs += core.cmd(uid, "cancel", str(b["cancel_reminder"]))
    return {"messages": [m.text for m in msgs]}

# ---------- connected apps ----------
def _guard(fn):
    try: return {"ok": True, "message": fn()}
    except Exception as e: raise HTTPException(400, str(e))

@app.get("/api/apps")
def apps(req: Request):
    owner_only(req)
    with lock: return {"apps": core.apps_list(), "redirect": core.oauth_redirect()}
@app.post("/api/apps/mcp")
async def apps_mcp(req: Request):
    owner_only(req)
    b = await req.json()
    return await asyncio.to_thread(lambda: _guard(lambda: run(core.mcp_add, str(b.get("name", "")).strip()[:40] or "MCP", str(b.get("url", "")).strip(), str(b.get("token", "")).strip())[1]))
@app.post("/api/apps/google/client")
async def apps_gclient(req: Request):
    owner_only(req)
    b = await req.json(); return _guard(lambda: run(core.google_client, str(b.get("client_id", "")), str(b.get("client_secret", ""))))
@app.post("/api/apps/google/start")
def apps_gstart(req: Request):
    owner_only(req)
    try: return {"url": run(core.google_start)}
    except Exception as e: raise HTTPException(400, str(e))
@app.post("/api/apps/{cid}/connect")
async def apps_connect(cid: str, req: Request):
    owner_only(req)
    b = await req.json(); return await asyncio.to_thread(lambda: _guard(lambda: run(core.app_connect, cid, b.get("fields") or {})))
@app.post("/api/apps/{cid}/disconnect")
async def apps_disconnect(cid: str, req: Request):
    owner_only(req); return await asyncio.to_thread(lambda: _guard(lambda: run(core.app_disconnect, cid)))
@app.post("/api/apps/{cid}/tool")
async def apps_tool(cid: str, req: Request):
    owner_only(req)
    b = await req.json(); return _guard(lambda: run(core.app_toggle, cid, str(b.get("tool", "")), bool(b.get("enabled"))))

@app.get("/oauth/google/callback")
def google_callback(state: str = "", code: str = "", error: str = ""):
    if error or not code: return RedirectResponse("/?apps=error")
    try: run(core.google_finish, state, code)
    except Exception: return RedirectResponse("/?apps=error")
    return RedirectResponse("/?apps=google")

# cleanup old audio
def _cleanup():
    while True:
        for f in os.listdir(AUDIO):
            p = os.path.join(AUDIO, f)
            if time.time() - os.path.getmtime(p) > 7*86400: os.remove(p)
        time.sleep(3600)
threading.Thread(target=_cleanup, daemon=True).start()

# ---------------- privacy: Face ID / fingerprint app lock (WebAuthn passkeys) ----------------
LOCK_FREE = ("/api/me", "/api/lock/", "/api/logout", "/api/presence", "/api/appearance", "/api/wallpaper", "/api/favicon/")
with lock:
    try: core.db.execute("alter table websessions add column unlocked_until integer default 0")
    except Exception: pass
    core.db.execute("create table if not exists passkeys(cred_id text primary key, uid integer, pubkey blob, sign_count integer, ts integer)"); core.db.commit()
_CHAL = {}   # session token -> (challenge, kind, ts)
def lock_cfg(uid):
    with lock: c = core.uget(uid, "privacy", {}) or {}
    return {"lock": bool(c.get("lock")), "after": int(c.get("after", 5)), "hide_previews": bool(c.get("hide_previews"))}
def is_locked(req):
    uid = req.state.uid; cfg = lock_cfg(uid)
    if not cfg["lock"]: return False
    tok = req.cookies.get(COOKIE); now = int(time.time())
    with lock:
        r = core.db.execute("select unlocked_until from websessions where token=?", (tok,)).fetchone()
        if not r or (r[0] or 0) < now: return True
        core.db.execute("update websessions set unlocked_until=? where token=?", (now + max(60, cfg["after"] * 60), tok)); core.db.commit()   # idle timer
    return False
def _unlock(req):
    cfg = lock_cfg(req.state.uid)
    with lock: core.db.execute("update websessions set unlocked_until=? where token=?", (int(time.time()) + max(60, cfg["after"] * 60), req.cookies.get(COOKIE))); core.db.commit()
def _rp(req):
    host = req.headers.get("host", "").split(":")[0]; return host, f"https://{host}"
@app.get("/api/lock/status")
def lock_status(req: Request):
    uid = uid_of(req); cfg = lock_cfg(uid)
    with lock: n = core.db.execute("select count(*) from passkeys where uid=?", (uid,)).fetchone()[0]
    return {**cfg, "passkeys": n, "locked": is_locked(req) if cfg["lock"] else False}
@app.post("/api/lock/relock")
def lock_relock(req: Request):
    if lock_cfg(uid_of(req))["after"] == 0:
        with lock: core.db.execute("update websessions set unlocked_until=0 where token=?", (req.cookies.get(COOKIE),)); core.db.commit()
    return {"ok": True}
@app.post("/api/lock/register/options")
def lock_reg_opts(req: Request):
    from webauthn import generate_registration_options, options_to_json
    from webauthn.helpers.structs import AuthenticatorSelectionCriteria, UserVerificationRequirement, AuthenticatorAttachment, ResidentKeyRequirement, PublicKeyCredentialDescriptor
    from webauthn.helpers import base64url_to_bytes
    uid = uid_of(req)
    if lock_cfg(uid)["lock"] and is_locked(req): raise HTTPException(423, "locked")
    rp_id, _ = _rp(req)
    with lock:
        u = core.user(uid); creds = [r[0] for r in core.db.execute("select cred_id from passkeys where uid=?", (uid,)).fetchall()]
    name = "Owner" if uid == OWNER else ((u[1] if u else "") or "user")
    o = generate_registration_options(rp_id=rp_id, rp_name="KairoAI", user_id=str(uid).encode(), user_name=name, user_display_name=name,
        authenticator_selection=AuthenticatorSelectionCriteria(authenticator_attachment=AuthenticatorAttachment.PLATFORM, user_verification=UserVerificationRequirement.REQUIRED, resident_key=ResidentKeyRequirement.PREFERRED),
        exclude_credentials=[PublicKeyCredentialDescriptor(id=base64url_to_bytes(c)) for c in creds])
    _CHAL[req.cookies.get(COOKIE)] = (o.challenge, "reg", time.time())
    return JSONResponse(json.loads(options_to_json(o)))
@app.post("/api/lock/register")
async def lock_register(req: Request):
    from webauthn import verify_registration_response
    from webauthn.helpers import bytes_to_base64url
    uid = uid_of(req); b = await req.json(); ch = _CHAL.pop(req.cookies.get(COOKIE), None)
    if not ch or ch[1] != "reg" or time.time() - ch[2] > 300: raise HTTPException(400, "Expired, please try again.")
    rp_id, origin = _rp(req)
    try: v = verify_registration_response(credential=b["credential"], expected_challenge=ch[0], expected_origin=origin, expected_rp_id=rp_id, require_user_verification=True)
    except Exception as e: raise HTTPException(400, f"Face ID / fingerprint setup failed: {str(e)[:120]}")
    with lock:
        core.db.execute("insert or replace into passkeys values(?,?,?,?,?)", (bytes_to_base64url(v.credential_id), uid, v.credential_public_key, v.sign_count, int(time.time())))
        c = core.uget(uid, "privacy", {}) or {}; c["lock"] = True; core.uset(uid, "privacy", c); core.db.commit()
    _unlock(req); return {"ok": True}
@app.post("/api/lock/auth/options")
def lock_auth_opts(req: Request):
    from webauthn import generate_authentication_options, options_to_json
    from webauthn.helpers.structs import UserVerificationRequirement, PublicKeyCredentialDescriptor
    from webauthn.helpers import base64url_to_bytes
    uid = uid_of(req); rp_id, _ = _rp(req)
    with lock: creds = [r[0] for r in core.db.execute("select cred_id from passkeys where uid=?", (uid,)).fetchall()]
    if not creds: raise HTTPException(404, "No Face ID / fingerprint set up on this account. Use your password.")
    o = generate_authentication_options(rp_id=rp_id, allow_credentials=[PublicKeyCredentialDescriptor(id=base64url_to_bytes(c)) for c in creds], user_verification=UserVerificationRequirement.REQUIRED)
    _CHAL[req.cookies.get(COOKIE)] = (o.challenge, "auth", time.time())
    return JSONResponse(json.loads(options_to_json(o)))
@app.post("/api/lock/auth")
async def lock_auth(req: Request):
    from webauthn import verify_authentication_response
    uid = uid_of(req); b = await req.json(); ch = _CHAL.pop(req.cookies.get(COOKIE), None)
    if not ch or ch[1] != "auth" or time.time() - ch[2] > 300: raise HTTPException(400, "Expired, please try again.")
    cid = str((b.get("credential") or {}).get("id", ""))
    with lock: row = core.db.execute("select pubkey,sign_count from passkeys where uid=? and cred_id=?", (uid, cid)).fetchone()
    if not row: raise HTTPException(400, "Unknown passkey.")
    rp_id, origin = _rp(req)
    try: v = verify_authentication_response(credential=b["credential"], expected_challenge=ch[0], expected_rp_id=rp_id, expected_origin=origin, credential_public_key=row[0], credential_current_sign_count=row[1], require_user_verification=True)
    except Exception as e: raise HTTPException(401, f"Couldn't verify: {str(e)[:100]}")
    with lock: core.db.execute("update passkeys set sign_count=? where cred_id=?", (v.new_sign_count, cid)); core.db.commit()
    _unlock(req); return {"ok": True}
_LOCKFAIL = {}
@app.post("/api/lock/password")
async def lock_password(req: Request):
    uid = uid_of(req); b = await req.json(); f = _LOCKFAIL.get(uid, [0, 0])
    if f[0] >= 5 and time.time() - f[1] < LOCK_MIN * 60: raise HTTPException(429, "Too many attempts. Try again later.")
    pw = str(b.get("password", ""))[:200].encode()
    if uid == OWNER: h = PW_HASH
    else:
        with lock: r = core.db.execute("select pw_hash from users where uid=?", (uid,)).fetchone()
        h = r[0].encode() if r and r[0] else DUMMY_HASH
    if not await asyncio.get_running_loop().run_in_executor(None, bcrypt.checkpw, pw, h):
        _LOCKFAIL[uid] = [f[0] + 1, time.time()]; raise HTTPException(401, "Wrong password.")
    _LOCKFAIL.pop(uid, None); _unlock(req); return {"ok": True}
@app.post("/api/lock/settings")
async def lock_settings(req: Request):
    uid = uid_of(req); b = await req.json()
    if lock_cfg(uid)["lock"] and is_locked(req): raise HTTPException(423, "locked")
    with lock:
        c = core.uget(uid, "privacy", {}) or {}
        if "after" in b and int(b["after"]) in (0, 1, 5, 15): c["after"] = int(b["after"])
        if "hide_previews" in b: c["hide_previews"] = bool(b["hide_previews"])
        if b.get("lock") is False:
            c["lock"] = False; core.db.execute("delete from passkeys where uid=?", (uid,))
        core.uset(uid, "privacy", c); core.db.commit()
    return lock_cfg(uid)
@app.post("/api/account/logout-all")
def logout_all(req: Request, resp: Response):
    uid = uid_of(req)
    with lock: core.db.execute("delete from websessions where uid=?", (uid,)); core.db.commit()
    resp.delete_cookie(COOKIE, path="/"); return {"ok": True}
@app.post("/api/account/delete-chats")
def delete_my_chats(req: Request):
    uid = uid_of(req)
    with lock:
        core.db.execute("delete from history where uid=?", (uid,)); core.db.execute("delete from chats where uid=?", (uid,))
        core.db.execute("delete from settings where k=?", (f"cur_chat:{uid}",)); core.db.commit()
    return {"ok": True}
@app.post("/api/account/delete")
async def delete_my_account(req: Request, resp: Response):
    uid = uid_of(req); b = await req.json()
    if uid == OWNER: raise HTTPException(400, "The owner account can't be deleted here.")
    with lock: r = core.db.execute("select pw_hash from users where uid=?", (uid,)).fetchone()
    if not (r and r[0] and await asyncio.get_running_loop().run_in_executor(None, bcrypt.checkpw, str(b.get("password", ""))[:200].encode(), r[0].encode())):
        raise HTTPException(401, "Wrong password.")
    with lock:
        for t in _uid_tables(): core.db.execute(f"delete from {t} where uid=?", (uid,))
        core.db.execute("delete from settings where k like ?", (f"%:{uid}",)); core.db.execute("delete from users where uid=?", (uid,)); core.db.commit()
    for p in (_wall_path(uid),):
        try: os.remove(p)
        except OSError: pass
    shutil.rmtree(core.files.dir(uid), ignore_errors=True)
    resp.delete_cookie(COOKIE, path="/"); return {"ok": True}

# ---------------- appearance (per user) ----------------
WALLDIR = os.path.join(BASE, "wallpapers"); os.makedirs(WALLDIR, exist_ok=True)
BUILTIN_WALLS = {"dunes", "dusk", "sage", "paper", "night"}
def _wall_path(uid): return os.path.join(WALLDIR, f"{int(uid)}.jpg")
@app.get("/api/appearance")
def appearance_get(req: Request):
    uid = uid_of(req)
    with lock: a = core.uget(uid, "appearance", {}) or {}
    if a.get("wallpaper") == "custom" and not os.path.exists(_wall_path(uid)): a["wallpaper"] = None
    return a
@app.post("/api/appearance")
async def appearance_set(req: Request):
    uid = uid_of(req); b = await req.json()
    if b.get("reset"):
        with lock: core.db.execute("delete from settings where k=?", (f"appearance:{uid}",)); core.db.commit()
        try: os.remove(_wall_path(uid))
        except OSError: pass
        return {}
    with lock: a = core.uget(uid, "appearance", {}) or {}
    if "bg" in b:
        bg = b["bg"]; a["bg"] = bg if isinstance(bg, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", bg) else None
    if "wallpaper" in b:
        w = b["wallpaper"]; a["wallpaper"] = w if w in BUILTIN_WALLS or (w == "custom" and os.path.exists(_wall_path(uid))) else None
    for k, hi in (("blur", 24), ("dim", 85)):
        if k in b:
            try: a[k] = max(0, min(hi, int(b[k])))
            except (TypeError, ValueError): pass
    with lock: core.uset(uid, "appearance", a)
    return a
@app.post("/api/appearance/wallpaper")
async def appearance_upload(req: Request, file: UploadFile = File(...)):
    uid = uid_of(req); data = await file.read()
    if len(data) > 8_000_000: raise HTTPException(413, "Wallpaper too big (max 8 MB).")
    def conv():
        from PIL import Image, ImageOps
        import io
        try: import pillow_heif; pillow_heif.register_heif_opener()
        except Exception: pass
        try: im = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
        except Exception: raise HTTPException(415, "Please choose a JPG, PNG, WEBP or HEIC photo.")
        im.thumbnail((1600, 1600)); im.save(_wall_path(uid), "JPEG", quality=82)
    await asyncio.to_thread(conv)
    with lock:
        a = core.uget(uid, "appearance", {}) or {}; a["wallpaper"] = "custom"; a["v"] = int(time.time()); core.uset(uid, "appearance", a)
    return a
@app.get("/api/wallpaper")
def wallpaper(req: Request):
    p = _wall_path(uid_of(req))   # only the caller's own wallpaper
    if not os.path.exists(p): raise HTTPException(404)
    return FileResponse(p, media_type="image/jpeg")

# ---------------- Web Push notifications ----------------
def _vapid():
    with lock:
        k = core.get("vapid_keys")
        if k: return k
        from py_vapid import Vapid01
        from cryptography.hazmat.primitives import serialization
        import base64
        v = Vapid01(); v.generate_keys()
        pem = v.private_pem().decode()
        raw = v.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        k = {"private_pem": pem, "public": base64.urlsafe_b64encode(raw).decode().rstrip("=")}
        core.set("vapid_keys", k); return k
with lock: core.db.execute("create table if not exists push_subs(endpoint text primary key, uid integer, sub text, ua text, ts integer)"); core.db.commit()
PRESENCE = {}   # uid -> (visible, ts) from the open tab
def user_away(uid):
    v, ts = PRESENCE.get(uid, (False, 0))
    return not v or time.time() - ts > 75
_VAPID_OBJ = None
def _vapid_obj():
    global _VAPID_OBJ
    if _VAPID_OBJ is None:
        from py_vapid import Vapid02
        _VAPID_OBJ = Vapid02.from_pem(_vapid()["private_pem"].encode())   # pywebpush can't parse a PEM *string*; give it a key object
    return _VAPID_OBJ
def push_notify(uid, title, body, url="/", only_if_away=True, report=None):
    """Send a push to every device this user enabled. Returns number delivered (details appended to report)."""
    if only_if_away and not user_away(uid): return 0
    try: from pywebpush import webpush, WebPushException
    except Exception as e:
        if report is not None: report.append({"ok": False, "error": "pywebpush missing: " + str(e)[:100]})
        return 0
    n = 0
    if lock_cfg(uid)["hide_previews"]: title, body = "KairoAI", "You have a new message"
    with lock: subs = core.db.execute("select endpoint,sub from push_subs where uid=?", (uid,)).fetchall()
    for ep, sub in subs:
        host = ep.split("/")[2] if ep.count("/") >= 2 else ep
        try:
            r = webpush(json.loads(sub), json.dumps({"title": title[:80], "body": body[:180], "url": url}), vapid_private_key=_vapid_obj(),
                        vapid_claims={"sub": "mailto:admin@kairoai.app"}, ttl=3600, timeout=10); n += 1
            if report is not None: report.append({"ok": True, "host": host, "status": getattr(r, "status_code", 201)})
        except Exception as e:
            code = getattr(getattr(e, "response", None), "status_code", 0)
            print(f"push fail uid={uid} {host} {code} {str(e)[:160]}", flush=True)
            if report is not None: report.append({"ok": False, "host": host, "status": code, "error": (getattr(getattr(e, "response", None), "text", "") or str(e))[:160]})
            if code in (404, 410):   # expired: the device must subscribe again
                with lock: core.db.execute("delete from push_subs where endpoint=?", (ep,)); core.db.commit()
    return n
core.notify_hook = lambda uid, title, body, url="/": threading.Thread(target=push_notify, args=(uid, title, body, url), daemon=True).start()
@app.get("/api/push/key")
def push_key(req: Request): return {"key": _vapid()["public"]}
@app.post("/api/push/subscribe")
async def push_sub(req: Request):
    uid = uid_of(req); b = await req.json(); sub = b.get("sub") or {}
    ep = str(sub.get("endpoint", ""))
    if not ep.startswith("https://") or len(ep) > 1000 or not (sub.get("keys") or {}).get("p256dh"): raise HTTPException(400, "Bad subscription.")
    with lock:
        core.db.execute("insert or replace into push_subs values(?,?,?,?,?)", (ep, uid, json.dumps(sub)[:4000], req.headers.get("user-agent", "")[:200], int(time.time())))
        core.db.execute("delete from push_subs where uid=? and endpoint not in (select endpoint from push_subs where uid=? order by ts desc limit 10)", (uid, uid)); core.db.commit()
    return {"ok": True}
@app.post("/api/push/unsubscribe")
async def push_unsub(req: Request):
    uid = uid_of(req); b = await req.json()
    with lock: core.db.execute("delete from push_subs where uid=? and endpoint=?", (uid, str(b.get("endpoint", "")))); core.db.commit()
    return {"ok": True}
@app.post("/api/push/test")
async def push_test(req: Request):
    uid = uid_of(req)
    rep = []
    n = await asyncio.to_thread(push_notify, uid, "KairoAI", "Test notification ✅ Notifications are working.", "/", False, rep)
    with lock: devices = core.db.execute("select count(*) from push_subs where uid=?", (uid,)).fetchone()[0]
    return {"sent": n, "devices": len(rep), "results": rep, "remaining": devices}
@app.post("/api/presence")
async def presence(req: Request):
    try: b = await req.json()
    except Exception: b = {}
    PRESENCE[uid_of(req)] = (bool(b.get("visible")), time.time()); return {"ok": True}

def _notify_reply(uid, cid, reps):
    try:
        if not user_away(uid) or not reps: return
        txt = next((r.text for r in reps if getattr(r, "text", "")), "") or ("📎 " + os.path.basename(next((r.file_path for r in reps if getattr(r, "file_path", "")), "")).split("-", 1)[-1])
        txt = core.split_fu(core.FILE_MARK.sub("", txt))[0].strip().split("\n")[0][:160] or "New reply"
        with lock: t = (core.db.execute("select title from chats where id=?", (cid,)).fetchone() or ["KairoAI"])[0] if cid else "KairoAI"
        push_notify(uid, t or "KairoAI", txt, f"/?chat={cid}" if cid else "/")
    except Exception: pass

@app.get("/api/jobs")
def jobs(req: Request):
    uid = uid_of(req)
    with lock:
        try: rows = core.db.execute("select id,cid,title,status,progress,file,ts from longjobs where uid=? and ts>? order by id desc limit 5", (uid, int(time.time()) - 3600)).fetchall()
        except Exception: rows = []
    return {"jobs": [{"id": r[0], "cid": r[1], "title": r[2], "status": r[3], "progress": r[4], "file": r[5]} for r in rows]}

# ---------------- Owner admin (every endpoint checks owner server-side) ----------------
def _uid_tables():
    out = []
    for (t,) in core.db.execute("select name from sqlite_master where type='table'").fetchall():
        cols = [c[1] for c in core.db.execute(f"pragma table_info({t})").fetchall()]
        if "uid" in cols and t != "users": out.append(t)
    return out


@app.get("/api/admin/overview")
def admin_overview(req: Request):
    owner_only(req)
    day = core.today()
    start = int(dt.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=TZ).timestamp())
    with lock:
        rows = core.db.execute("""select u.uid,u.username,u.name,u.status,u.source,u.created,
            coalesce((select msgs from usage_user x where x.uid=u.uid and x.day=?),0),
            coalesce((select sum(msgs) from usage_user x where x.uid=u.uid),0),
            (select max(ts) from history h where h.uid=u.uid)
            from users u order by u.created desc""", (day,)).fetchall()
        users = []; img_total = 0
        dflt = core.get("user_daily_cap", core.DEFAULT_USER_CAP)
        for r in rows:
            img = core.get(f"img:{day}:{r[0]}", 0) or 0; img_total += img
            users.append({"uid": r[0], "username": r[1] or "", "name": r[2] or "", "status": r[3], "source": r[4], "created": r[5],
                          "today": r[6], "total": r[7], "last": r[8], "images": img, "limit": core.get(f"user_cap:{r[0]}", None), "default_limit": dflt})
        msgs_today = core.db.execute("select coalesce(sum(msgs),0) from usage_user where day=?", (day,)).fetchone()[0]
        img_total += core.get(f"img:{day}:{OWNER}", 0) or 0
        gcap = core.get("global_daily_cap", core.DEFAULT_GLOBAL_CAP)
        return {"users": users, "totals": {"users": len(users), "active": sum(u["status"] == "active" for u in users),
                "banned": sum(u["status"] == "banned" for u in users), "msgs_today": msgs_today, "images_today": img_total,
                "tokens_today": core.tokens_today(), "token_cap": core.get("daily_cap", 0), "global_cap": gcap},
                "settings": {"default_limit": dflt, "global_cap": gcap, "signup_open": bool(core.get("signup_open", True)), "access_mode": core.access_mode()}}

@app.post("/api/admin/user/{uid}")
async def admin_user(uid: int, req: Request):
    owner_only(req)
    b = await req.json(); act = b.get("action")
    if uid == OWNER: raise HTTPException(400, "That's you.")
    with lock:
        if not core.db.execute("select 1 from users where uid=?", (uid,)).fetchone(): raise HTTPException(404, "No such user.")
        if act in ("ban", "unban"):
            core.db.execute("update users set status=? where uid=?", ("banned" if act == "ban" else "active", uid))
            if act == "ban": core.db.execute("delete from websessions where uid=?", (uid,))
        elif act == "limit":
            v = b.get("limit")
            if v in (None, ""): core.db.execute("delete from settings where k=?", (f"user_cap:{uid}",))
            else: core.set(f"user_cap:{uid}", max(0, int(v)))
        elif act == "reset":
            core.db.execute("delete from usage_user where uid=? and day=?", (uid, core.today()))
            core.db.execute("delete from settings where k=?", (f"img:{core.today()}:{uid}",))
        elif act == "delete":
            for t in _uid_tables(): core.db.execute(f"delete from {t} where uid=?", (uid,))
            core.db.execute("delete from settings where k=? or k like ?", (f"user_cap:{uid}", f"img:%:{uid}"))
            core.db.execute("delete from users where uid=?", (uid,))
            try: os.remove(_wall_path(uid))
            except OSError: pass
        else: raise HTTPException(400, "Unknown action.")
        core.db.commit()
    return {"ok": True}

@app.post("/api/admin/push")
async def admin_push(req: Request):
    owner_only(req); b = await req.json()
    title = str(b.get("title") or "KairoAI")[:80]; body = str(b.get("body") or "")[:180]
    if not body: raise HTTPException(400, "Write a message.")
    with lock: uids = [r[0] for r in core.db.execute("select distinct uid from push_subs" + ("" if b.get("all") else " where uid=?"), () if b.get("all") else (OWNER,)).fetchall()]
    n = 0
    for u in uids: n += await asyncio.to_thread(push_notify, u, title, body, "/", False)
    return {"sent": n, "users": len(uids)}

@app.post("/api/admin/settings")
async def admin_settings(req: Request):
    owner_only(req)
    b = await req.json()
    with lock:
        if "default_limit" in b: core.set("user_daily_cap", max(0, int(b["default_limit"])))
        if "global_cap" in b: core.set("global_daily_cap", max(0, int(b["global_cap"])))
        if "signup_open" in b: core.set("signup_open", bool(b["signup_open"]))
    return {"ok": True}

@app.get("/sw.js")
def sw(): return FileResponse(os.path.join(STATIC, "sw.js"), media_type="text/javascript", headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"})
import admin_api; admin_api.mount(app, globals())
import llm as _llm_mod; _llm_mod.TEMP_FN = lambda: core.get("temperature")
app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("KAIRO_WEB_PORT", "49490")), proxy_headers=False)
