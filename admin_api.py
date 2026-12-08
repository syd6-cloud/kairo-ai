"""Owner-only admin console API (/admin). Every route checks the owner server-side (403 otherwise)."""
import os, re, json, time, shutil, secrets, subprocess, py_compile, tempfile, asyncio
import bcrypt
from fastapi import Request, HTTPException
from fastapi.responses import FileResponse, RedirectResponse

SRC_EXCLUDE_DIRS = {"venv", "backups", "__pycache__", "audio", "files", "wallpapers", "favicons", "secrets", ".git", "node_modules"}
SRC_EXCLUDE_RE = re.compile(r"(\.db($|[-.])|\.env|\.bak|\.pem$|\.key$|\.pyc$|\.tgz$|\.zip$|\.png$|\.jpe?g$|\.ico$|\.mp3$|\.wav$|\.woff2?$)", re.I)
SECRET_RE = re.compile(r"(KEY|TOKEN|SECRET|PASS|HASH|OWNER_ID)", re.I)

def mount(app, g):
    core, lock, OWNER, BASE, STATIC = g["core"], g["lock"], g["OWNER"], g["BASE"], g["STATIC"]
    PW_HASH, COOKIE = g["PW_HASH"], g["COOKIE"]
    ENV = os.path.join(BASE, ".env"); CODE_BK = os.path.join(BASE, "backups", "code"); os.makedirs(CODE_BK, exist_ok=True)
    REAUTH = {}   # session token -> expiry (RAM only)

    def owner(req):
        if getattr(req.state, "uid", None) != OWNER: raise HTTPException(403, "Owner only.")
    def need_reauth(req):
        owner(req)
        if REAUTH.get(req.cookies.get(COOKIE, ""), 0) < time.time(): raise HTTPException(401, "reauth")

    @app.get("/admin")
    def admin_page(req: Request):
        if g["authed"](req) != OWNER: return RedirectResponse("/")
        return FileResponse(os.path.join(STATIC, "admin.html"), headers={"Cache-Control": "no-store"})

    @app.post("/api/admin2/reauth")
    async def reauth(req: Request):
        owner(req); pw = str((await req.json()).get("password", ""))[:200].encode()
        ok = await asyncio.get_running_loop().run_in_executor(None, bcrypt.checkpw, pw, PW_HASH)
        if not ok: raise HTTPException(403, "Wrong password.")
        REAUTH[req.cookies.get(COOKIE, "")] = time.time() + 600; return {"ok": True, "minutes": 10}

    # ---------- (1) settings ----------
    def schema():
        m = core.models()
        return [
          {"k": "models.chat", "label": "Chat model", "type": "text", "v": m.get("chat")},
          {"k": "models.search", "label": "Search model", "type": "text", "v": m.get("search")},
          {"k": "models.vision", "label": "Vision model", "type": "text", "v": m.get("vision")},
          {"k": "models.voice", "label": "Voice/transcribe model", "type": "text", "v": m.get("voice")},
          {"k": "models.website", "label": "Website/long-doc model", "type": "text", "v": m.get("website")},
          {"k": "temperature", "label": "Temperature (blank = model default)", "type": "number", "step": 0.1, "min": 0, "max": 2, "v": core.get("temperature")},
          {"k": "voice_temperature", "label": "Voice temperature", "type": "number", "step": 0.1, "min": 0, "max": 2, "v": core.get("voice_temperature", 0.7)},
          {"k": "wc_retries", "label": "Word/line-count retries", "type": "number", "step": 1, "min": 0, "max": 5, "v": core.get("wc_retries", 2)},
          {"k": "search_provider", "label": "Search provider", "type": "select", "options": ["gemini-google-search"], "v": "gemini-google-search", "readonly": True, "note": "Only one provider is installed"},
          {"k": "signup_open", "label": "Sign-ups open", "type": "bool", "v": bool(core.get("signup_open", True))},
          {"k": "access_mode", "label": "Access mode", "type": "select", "options": ["open", "approval", "invite"], "v": core.access_mode()},
          {"k": "user_daily_cap", "label": "Default messages/day per user", "type": "number", "step": 1, "min": 0, "v": core.get("user_daily_cap", core.DEFAULT_USER_CAP)},
          {"k": "global_daily_cap", "label": "Global messages/day", "type": "number", "step": 1, "min": 0, "v": core.get("global_daily_cap", core.DEFAULT_GLOBAL_CAP)},
          {"k": "image_daily_cap", "label": "Images/day per user", "type": "number", "step": 1, "min": 0, "v": core.get("image_daily_cap")},
          {"k": "image_hourly_cap", "label": "Images/hour per user (non-owner)", "type": "number", "step": 1, "min": 1, "v": core.get("image_hourly_cap", 5)},
          {"k": "daily_cap", "label": "Daily token cap (0 = none)", "type": "number", "step": 1000, "min": 0, "v": core.get("daily_cap", 0)},
        ]
    def env_items():
        out = []
        if os.path.exists(ENV):
            for line in open(ENV).read().splitlines():
                if "=" in line and not line.lstrip().startswith("#"):
                    k, v = line.split("=", 1); k = k.strip()
                    sec = bool(SECRET_RE.search(k))
                    out.append({"k": k, "secret": sec, "set": bool(v.strip()), "v": None if sec else v.strip()})
        have = {i["k"] for i in out}
        for k in ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM", "IMAGE_GEMINI_API_KEY"):
            if k not in have: out.append({"k": k, "secret": bool(SECRET_RE.search(k)), "set": False, "v": None if SECRET_RE.search(k) else ""})
        return out

    @app.get("/api/admin2/settings")
    def get_settings(req: Request):
        owner(req)
        with lock: return {"settings": schema(), "env": env_items()}

    @app.post("/api/admin2/settings")
    async def set_settings(req: Request):
        owner(req); b = await req.json(); vals = b.get("values") or {}
        allowed = {s["k"]: s for s in schema() if not s.get("readonly")}
        with lock:
            models = dict(core.get("models", {}))
            for k, v in vals.items():
                s = allowed.get(k)
                if not s: continue
                if s["type"] == "number": v = None if v in ("", None) else float(v); v = int(v) if v is not None and s.get("step", 1) >= 1 else v
                elif s["type"] == "bool": v = bool(v)
                else: v = str(v).strip()[:120]
                if s["type"] == "select" and v not in s["options"]: raise HTTPException(400, f"Bad value for {k}")
                if k.startswith("models."):
                    if v: models[k[7:]] = v
                    else: models.pop(k[7:], None)
                elif v is None: core.db.execute("delete from settings where k=?", (k,))
                else: core.set(k, v)
            core.set("models", models); core.db.commit()
        return {"ok": True}

    @app.post("/api/admin2/env")
    async def set_env(req: Request):
        """Replace one .env value (secrets are write-only). Takes effect after a restart."""
        owner(req); b = await req.json(); k = str(b.get("k", "")).strip(); v = str(b.get("v", "")).replace("\n", "").strip()
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{1,60}", k): raise HTTPException(400, "Bad name")
        if k in ("OWNER_ID", "WEB_PASSWORD_HASH", "CONNECTOR_KEY"): raise HTTPException(400, "That value can't be changed here.")
        lines = open(ENV).read().splitlines() if os.path.exists(ENV) else []
        shutil.copy2(ENV, os.path.join(BASE, "backups", f".env.{time.strftime('%Y%m%d-%H%M%S')}")) if os.path.exists(ENV) else None
        done = False
        for i, l in enumerate(lines):
            if l.split("=", 1)[0].strip() == k: lines[i] = f"{k}={v}"; done = True
        if not done: lines.append(f"{k}={v}")
        fd, tmp = tempfile.mkstemp(dir=BASE); os.write(fd, ("\n".join(lines) + "\n").encode()); os.close(fd); os.chmod(tmp, 0o600); os.replace(tmp, ENV)
        os.environ[k] = v   # live for code that reads os.environ at call time (e.g. SMTP)
        return {"ok": True, "note": "Saved. Some values need a restart."}

    @app.get("/api/admin2/signups")
    def pending_signups(req: Request):
        owner(req); now = int(time.time()); codes = g["PENDING_CODES"]
        def mask(e):
            u, _, d = e.partition("@"); return (u[:2] + "•" * max(1, len(u) - 3) + u[-1:] if len(u) > 3 else u[:1] + "•••") + "@" + d
        with lock: rows = core.db.execute("select email,uname,expires,tries from signup_pending order by last_sent desc limit 50").fetchall()
        out = []
        for e, u, exp, tries in rows:
            c = codes.get(e)
            out.append({"email": mask(e), "username": u, "code": c[0] if c and c[1] > now else None, "expires_in": max(0, exp - now), "tries": tries})
        return {"pending": out}

    # ---------- (2) instructions: rule blocks per space ----------
    def blocks(): return core.get("prompt_blocks", {"chats": [], "assistant": []})
    @app.get("/api/admin2/prompt")
    def get_prompt(req: Request):
        owner(req)
        with lock: return {"blocks": blocks(), "builtin": {"assistant": core.ASSISTANT_RULES.strip(), "accuracy": core.ACCURACY_RULES.strip()}}
    @app.post("/api/admin2/prompt")
    async def set_prompt(req: Request):
        owner(req); b = (await req.json()).get("blocks") or {}
        clean = {}
        for sp in ("chats", "assistant"):
            clean[sp] = [{"id": str(x.get("id") or secrets.token_hex(4))[:16], "title": str(x.get("title", ""))[:80], "text": str(x.get("text", ""))[:6000], "on": bool(x.get("on", True))}
                         for x in (b.get(sp) or [])[:50] if str(x.get("text", "")).strip()]
        with lock: core.set("prompt_blocks", clean)
        return {"ok": True}
    @app.get("/api/admin2/prompt/preview")
    def preview(req: Request, space: str = "chats"):
        owner(req)
        with lock:
            tl = core.tl; old = (getattr(tl, "private", False), getattr(tl, "space", ""))
            try: tl.private, tl.space = True, ("assistant" if space == "assistant" else ""); p = core.system_prompt(OWNER)
            finally: tl.private, tl.space = old
        p = re.sub(r"(Project handover notes:\n)[\s\S]*", r"\1[handover notes omitted in preview]", p)
        return {"prompt": p, "chars": len(p)}

    # ---------- (3) learning: facts, feedback rules, teach ----------
    @app.get("/api/admin2/memory")
    def mem(req: Request):
        owner(req)
        with lock:
            return {"facts": [{"id": i, "text": t} for i, t in core.db.execute("select id,fact from facts where uid=? order by id", (OWNER,))],
                    "rules": [{"id": i, "text": t} for i, t in core.db.execute("select id,rule from rules where uid=? order by id", (OWNER,))],
                    "docs": [{"id": r[0], "title": r[1], "kind": r[2], "chars": r[3]} for r in core.db.execute("select id,title,kind,chars from kb_docs where uid=? order by id desc limit 100", (OWNER,))]}
    @app.post("/api/admin2/memory")
    async def mem_edit(req: Request):
        owner(req); b = await req.json(); kind, act = b.get("kind"), b.get("action"); text = str(b.get("text", "")).strip()[:2000]
        tbl, col = {"fact": ("facts", "fact"), "rule": ("rules", "rule")}.get(kind, (None, None))
        with lock:
            if kind == "doc" and act == "delete": core.kb.forget(OWNER, int(b["id"])); return {"ok": True}
            if not tbl: raise HTTPException(400, "bad kind")
            if act == "add" and text:
                if kind == "fact": core.db.execute("insert into facts(uid,fact) values(?,?)", (OWNER, text))
                else: core.db.execute("insert into rules(uid,rule,ts) values(?,?,?)", (OWNER, text, int(time.time())))
            elif act == "edit" and text: core.db.execute(f"update {tbl} set {col}=? where id=? and uid=?", (text, int(b["id"]), OWNER))
            elif act == "delete": core.db.execute(f"delete from {tbl} where id=? and uid=?", (int(b["id"]), OWNER))
            else: raise HTTPException(400, "Nothing to do")
            core.db.commit()
        return {"ok": True}
    @app.post("/api/admin2/teach")
    async def teach(req: Request):
        owner(req); b = await req.json(); text = str(b.get("text", "")).strip(); title = str(b.get("title", "")).strip()[:80] or text[:40]
        if len(text) < 10: raise HTTPException(400, "Add a bit more text to teach.")
        r = await asyncio.to_thread(lambda: core.kb.add(OWNER, title, "admin", "text", text[:200000]))
        return {"ok": True, "result": str(r)[:200]}

    # ---------- (5) code editor ----------
    def safe(rel):
        rel = str(rel).lstrip("/"); p = os.path.realpath(os.path.join(BASE, rel))
        if not p.startswith(os.path.realpath(BASE) + "/"): raise HTTPException(400, "Bad path")
        parts = os.path.relpath(p, BASE).split(os.sep)
        if any(x in SRC_EXCLUDE_DIRS for x in parts) or SRC_EXCLUDE_RE.search(parts[-1]) or parts[-1].startswith("."): raise HTTPException(403, "That file is excluded.")
        return p, os.path.relpath(p, BASE)
    @app.get("/api/admin2/files")
    def files(req: Request):
        owner(req); out = []
        for root, dirs, fs in os.walk(BASE):
            dirs[:] = sorted(d for d in dirs if d not in SRC_EXCLUDE_DIRS and not d.startswith("."))
            for f in sorted(fs):
                if f.startswith(".") or SRC_EXCLUDE_RE.search(f): continue
                p = os.path.join(root, f)
                if os.path.getsize(p) > 2_000_000: continue
                out.append({"path": os.path.relpath(p, BASE), "size": os.path.getsize(p), "mtime": int(os.path.getmtime(p))})
        return {"files": out}
    @app.get("/api/admin2/file")
    def read_file(req: Request, path: str):
        owner(req); p, rel = safe(path)
        try: return {"path": rel, "text": open(p, encoding="utf-8").read()}
        except UnicodeDecodeError: raise HTTPException(400, "Not a text file.")
    def bk_dir(rel): return os.path.join(CODE_BK, rel.replace("/", "__"))
    @app.get("/api/admin2/file/backups")
    def file_backups(req: Request, path: str):
        owner(req); p, rel = safe(path); d = bk_dir(rel)
        return {"backups": sorted(os.listdir(d), reverse=True)[:50] if os.path.isdir(d) else []}
    def backup(p, rel):
        d = bk_dir(rel); os.makedirs(d, exist_ok=True); name = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)
        if os.path.exists(p): shutil.copy2(p, os.path.join(d, name))
        return os.path.join(d, name)
    def write_checked(p, rel, text):
        if rel.endswith(".py"):
            fd, tmp = tempfile.mkstemp(suffix=".py"); os.write(fd, text.encode()); os.close(fd)
            try: py_compile.compile(tmp, doraise=True)
            except py_compile.PyCompileError as e: raise HTTPException(400, "Python syntax error, not saved:\n" + str(e.msg)[-800:])
            finally: os.remove(tmp)
        if rel.endswith(".json"):
            try: json.loads(text)
            except Exception as e: raise HTTPException(400, f"JSON error, not saved: {e}")
        b = backup(p, rel)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p)); os.write(fd, text.encode()); os.close(fd)
        if os.path.exists(p): shutil.copymode(p, tmp)
        os.replace(tmp, p)
        pend = core.get("admin_pending_edits", []); pend.append({"path": rel, "backup": b}); core.set("admin_pending_edits", pend[-40:])
        return os.path.basename(b)
    @app.post("/api/admin2/file")
    async def save_file(req: Request):
        need_reauth(req); b = await req.json(); p, rel = safe(b.get("path", "")); text = str(b.get("text", ""))
        if len(text) > 2_000_000: raise HTTPException(400, "File too large.")
        with lock: name = write_checked(p, rel, text)
        return {"ok": True, "backup": name, "note": "Saved. Python/server changes take effect after Restart bot." if rel.endswith(".py") else "Saved."}
    @app.post("/api/admin2/file/revert")
    async def revert(req: Request):
        need_reauth(req); b = await req.json(); p, rel = safe(b.get("path", "")); name = os.path.basename(str(b.get("backup", "")))
        src = os.path.join(bk_dir(rel), name)
        if not os.path.isfile(src): raise HTTPException(404, "No such backup.")
        with lock: write_checked(p, rel, open(src, encoding="utf-8").read())
        return {"ok": True}

    # ---------- restart with health check + auto-revert ----------
    @app.post("/api/admin2/restart")
    async def restart(req: Request):
        need_reauth(req)
        with lock: pend = core.get("admin_pending_edits", []); core.set("admin_pending_edits", [])
        try: os.remove(os.path.join(BASE, "backups", "restart-result"))
        except OSError: pass
        plan = os.path.join(BASE, "backups", "restart-plan.json"); json.dump(pend, open(plan, "w"))
        port = os.environ.get("KAIRO_WEB_PORT", "49490")
        script = os.path.join(BASE, "admin_restart.sh")
        open(script, "w").write(f"""#!/bin/sh
# restart kairo-web; if it isn't healthy in 25s, restore the files edited since the last restart and restart again
systemctl restart kairo-web
for i in $(seq 1 25); do sleep 1; c=$(curl -s -o /dev/null -w '%{{http_code}}' http://127.0.0.1:{port}/api/me); [ "$c" = 200 ] || [ "$c" = 401 ] && echo ok > {BASE}/backups/restart-result && exit 0; done
{BASE}/venv/bin/python - <<'PY'
import json, shutil, os
for e in reversed(json.load(open("{plan}"))):
    if os.path.exists(e["backup"]): shutil.copy2(e["backup"], os.path.join("{BASE}", e["path"]))
PY
systemctl restart kairo-web; echo reverted > {BASE}/backups/restart-result
""")
        os.chmod(script, 0o700)
        subprocess.Popen(["systemd-run", "--unit", f"kairo-admin-restart-{int(time.time())}", "--on-active=1", "/bin/sh", script], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True, "edits": len(pend)}
    @app.get("/api/admin2/restart/result")
    def restart_result(req: Request):
        owner(req); f = os.path.join(BASE, "backups", "restart-result")
        return {"result": open(f).read().strip() if os.path.exists(f) else "", "mtime": int(os.path.getmtime(f)) if os.path.exists(f) else 0}

    # ---------- (6) logs ----------
    @app.get("/api/admin2/logs")
    def logs(req: Request, n: int = 200):
        owner(req)
        out = subprocess.run(["journalctl", "-u", "kairo-web", "-n", str(max(10, min(n, 1000))), "--no-pager", "-o", "short-iso"], capture_output=True, text=True, timeout=15).stdout
        out = re.sub(r"(code for \S+: )\d{6}", r"\1******", out)   # never show sign-up codes
        return {"text": out}
