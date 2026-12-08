"""KairoAI connectors: plugin framework, encrypted token vault, built-in connectors and a generic MCP client.
Every tool declares read vs write. Write tools are NEVER run without the owner's confirmation button (enforced in core)."""
import os, re, json, time, base64, hmac, hashlib, secrets, urllib.parse
from dataclasses import dataclass, field
import httpx

# ---------------- vault ----------------
class Vault:
    """Fernet encryption at rest. Key comes from CONNECTOR_KEY in .env."""
    def __init__(self, key):
        from cryptography.fernet import Fernet
        self.f = Fernet(key.encode() if isinstance(key, str) else key)
    def enc(self, obj): return self.f.encrypt(json.dumps(obj).encode()).decode()
    def dec(self, tok): return json.loads(self.f.decrypt(tok.encode()))

def ensure_connector_key(env_path):
    """Create CONNECTOR_KEY in .env (chmod 600) the first time, if missing. File-locked so bot and web app agree."""
    if os.environ.get("CONNECTOR_KEY"): return os.environ["CONNECTOR_KEY"]
    import fcntl
    from cryptography.fernet import Fernet
    with open(env_path, "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX); f.seek(0)
        m = re.search(r"^CONNECTOR_KEY=(\S+)", f.read(), re.M)
        k = m.group(1) if m else Fernet.generate_key().decode()
        if not m: f.write(f"\nCONNECTOR_KEY={k}\n")
        fcntl.flock(f, fcntl.LOCK_UN)
    os.chmod(env_path, 0o600)
    os.environ["CONNECTOR_KEY"] = k
    return k

def redact(text, cfg):
    s = str(text)
    for v in (cfg or {}).values():
        if isinstance(v, str) and len(v) >= 6: s = s.replace(v, "***")
    return re.sub(r"(?i)(bearer\s+|token=|key=|secret=)[^\s&\"']+", r"\1***", s)

# ---------------- framework ----------------
@dataclass
class Tool:
    name: str
    description: str
    params: dict
    write: bool
    fn: object = None            # fn(cfg, args, ctx) -> json-able

def obj(props=None, req=None):
    return {"type": "object", "properties": props or {}, "required": req or []}
S = lambda d: {"type": "string", "description": d}
I = lambda d: {"type": "integer", "description": d}

@dataclass
class Connector:
    id: str
    name: str
    glyph: str                   # 1–2 letters shown in a monochrome tile (no logos)
    desc: str
    fields: list = field(default_factory=list)   # [(key, label, secret)]
    auth: str = "keys"           # keys | oauth_google | native | mcp
    tools: list = field(default_factory=list)
    help: str = ""
    def test(self, cfg): return True

def _http(method, url, cfg=None, **kw):
    kw.setdefault("timeout", 30)
    r = httpx.request(method, url, **kw)
    if r.status_code >= 400: raise RuntimeError(redact(f"HTTP {r.status_code}: {r.text[:400]}", cfg))
    try: return r.json()
    except Exception: return {"text": r.text[:4000]}

def _trim(x, n=6000):
    s = json.dumps(x, ensure_ascii=False, default=str)
    return json.loads(s) if len(s) <= n else {"truncated": True, "data": s[:n]}

# ---------- GitHub ----------
def _gh(cfg, m, path, **kw):
    return _http(m, "https://api.github.com" + path, cfg, headers={"Authorization": f"Bearer {cfg['token']}", "Accept": "application/vnd.github+json", "User-Agent": "KairoAI"}, **kw)
github = Connector("github", "GitHub", "GH", "Repos, issues and files", [("token", "Personal access token", True)],
    help="github.com → Settings → Developer settings → Personal access tokens → Fine-grained → choose repos → copy token.", tools=[
    Tool("list_repos", "List the user's GitHub repositories", obj(), False, lambda c, a, x: _trim([{"name": r["full_name"], "private": r["private"], "updated": r["updated_at"]} for r in _gh(c, "GET", "/user/repos?per_page=50&sort=updated")])),
    Tool("list_issues", "List open issues of a repo", obj({"repo": S("owner/name")}, ["repo"]), False, lambda c, a, x: _trim([{"n": i["number"], "title": i["title"]} for i in _gh(c, "GET", f"/repos/{a['repo']}/issues?state=open&per_page=30")])),
    Tool("get_file", "Read a file from a repo", obj({"repo": S("owner/name"), "path": S("file path")}, ["repo", "path"]), False, lambda c, a, x: _trim({"content": base64.b64decode(_gh(c, "GET", f"/repos/{a['repo']}/contents/{a['path']}").get("content", "")).decode("utf-8", "ignore")})),
    Tool("create_issue", "Create an issue in a repo", obj({"repo": S("owner/name"), "title": S("title"), "body": S("body")}, ["repo", "title"]), True, lambda c, a, x: {"url": _gh(c, "POST", f"/repos/{a['repo']}/issues", json={"title": a["title"], "body": a.get("body", "")})["html_url"]}),
])
github.test = lambda cfg: _gh(cfg, "GET", "/user")["login"]

# ---------- Notion ----------
def _no(cfg, m, path, **kw):
    return _http(m, "https://api.notion.com/v1" + path, cfg, headers={"Authorization": f"Bearer {cfg['token']}", "Notion-Version": "2022-06-28"}, **kw)
notion = Connector("notion", "Notion", "N", "Search and write pages", [("token", "Internal integration secret", True)],
    help="notion.so/my-integrations → New integration → copy secret. Then in Notion open each page → ••• → Connections → add the integration.", tools=[
    Tool("search", "Search Notion pages", obj({"query": S("text")}, ["query"]), False, lambda c, a, x: _trim([{"id": r["id"], "url": r.get("url")} for r in _no(c, "POST", "/search", json={"query": a["query"], "page_size": 10})["results"]])),
    Tool("get_page_text", "Read the text blocks of a Notion page", obj({"page_id": S("page id")}, ["page_id"]), False, lambda c, a, x: _trim([" ".join(t["plain_text"] for t in b.get(b["type"], {}).get("rich_text", [])) for b in _no(c, "GET", f"/blocks/{a['page_id']}/children?page_size=100")["results"]])),
    Tool("append_text", "Append a paragraph to a Notion page", obj({"page_id": S("page id"), "text": S("text")}, ["page_id", "text"]), True, lambda c, a, x: (_no(c, "PATCH", f"/blocks/{a['page_id']}/children", json={"children": [{"object": "block", "type": "paragraph", "paragraph": {"rich_text": [{"type": "text", "text": {"content": a["text"][:1900]}}]}}]}), {"ok": True})[1]),
])
notion.test = lambda cfg: _no(cfg, "GET", "/users/me")["name"] or "ok"

# ---------- Paystack ----------
def _ps(cfg, m, path, **kw):
    return _http(m, "https://api.paystack.co" + path, cfg, headers={"Authorization": f"Bearer {cfg['secret_key']}"}, **kw)
paystack = Connector("paystack", "Paystack", "P", "Balance, transactions, payment links", [("secret_key", "Secret key (sk_live_… or sk_test_…)", True)],
    help="dashboard.paystack.com → Settings → API Keys & Webhooks → copy Secret Key. Use the test key first.", tools=[
    Tool("balance", "Get Paystack balance", obj(), False, lambda c, a, x: _trim(_ps(c, "GET", "/balance")["data"])),
    Tool("list_transactions", "List recent Paystack transactions", obj({"status": S("success|failed|abandoned (optional)")}), False,
         lambda c, a, x: _trim([{"ref": t["reference"], "amount": t["amount"] / 100, "cur": t["currency"], "status": t["status"], "email": (t.get("customer") or {}).get("email"), "date": t["paid_at"] or t["created_at"]} for t in _ps(c, "GET", "/transaction?perPage=20" + (f"&status={a['status']}" if a.get("status") else ""))["data"]])),
    Tool("verify_transaction", "Verify a transaction by reference", obj({"reference": S("reference")}, ["reference"]), False, lambda c, a, x: _trim(_ps(c, "GET", "/transaction/verify/" + urllib.parse.quote(a["reference"]))["data"])),
    Tool("create_payment_link", "Create a Paystack payment page/link", obj({"name": S("title"), "amount_naira": I("amount in naira"), "description": S("description")}, ["name", "amount_naira"]), True,
         lambda c, a, x: {"url": "https://paystack.com/pay/" + _ps(c, "POST", "/page", json={"name": a["name"], "amount": int(a["amount_naira"]) * 100, "description": a.get("description", "")})["data"]["slug"]}),
])
paystack.test = lambda cfg: bool(_ps(cfg, "GET", "/balance")["status"])

# ---------- WhatsApp Business Cloud ----------
def _wa(cfg, m, path, **kw):
    return _http(m, "https://graph.facebook.com/v21.0" + path, cfg, headers={"Authorization": f"Bearer {cfg['token']}"}, **kw)
whatsapp = Connector("whatsapp", "WhatsApp Business", "WA", "Send WhatsApp messages (Cloud API)", [("token", "Permanent access token", True), ("phone_id", "Phone number ID", False)],
    help="developers.facebook.com → My Apps → Create app (Business) → add WhatsApp → API Setup: copy Phone number ID; create a permanent token via a System User in Business Settings.", tools=[
    Tool("phone_info", "Show the connected WhatsApp business number", obj(), False, lambda c, a, x: _trim(_wa(c, "GET", f"/{c['phone_id']}"))),
    Tool("send_message", "Send a WhatsApp text message (only works within 24h of the customer's last message, otherwise use a template)", obj({"to": S("phone in international format, e.g. 2348012345678"), "text": S("message")}, ["to", "text"]), True,
         lambda c, a, x: _trim(_wa(c, "POST", f"/{c['phone_id']}/messages", json={"messaging_product": "whatsapp", "to": re.sub(r"\D", "", a["to"]), "type": "text", "text": {"body": a["text"]}}))),
    Tool("send_template", "Send an approved WhatsApp template message", obj({"to": S("phone"), "template": S("template name"), "lang": S("language code, e.g. en_US")}, ["to", "template"]), True,
         lambda c, a, x: _trim(_wa(c, "POST", f"/{c['phone_id']}/messages", json={"messaging_product": "whatsapp", "to": re.sub(r"\D", "", a["to"]), "type": "template", "template": {"name": a["template"], "language": {"code": a.get("lang", "en_US")}}}))),
])
whatsapp.test = lambda cfg: _wa(cfg, "GET", f"/{cfg['phone_id']}").get("display_phone_number", "ok")

# ---------- X ----------
def _oauth1(cfg, method, url, params=None):
    p = {"oauth_consumer_key": cfg["api_key"], "oauth_nonce": secrets.token_hex(16), "oauth_signature_method": "HMAC-SHA1",
         "oauth_timestamp": str(int(time.time())), "oauth_token": cfg["access_token"], "oauth_version": "1.0"}
    q = lambda s: urllib.parse.quote(str(s), safe="")
    allp = {**p, **(params or {})}
    base = "&".join([method.upper(), q(url), q("&".join(f"{q(k)}={q(v)}" for k, v in sorted(allp.items())))])
    key = f"{q(cfg['api_secret'])}&{q(cfg['access_secret'])}"
    p["oauth_signature"] = base64.b64encode(hmac.new(key.encode(), base.encode(), hashlib.sha1).digest()).decode()
    return "OAuth " + ", ".join(f'{q(k)}="{q(v)}"' for k, v in sorted(p.items()))
def _x_get(cfg, path, params):
    url = "https://api.x.com/2" + path
    return _http("GET", url, cfg, params=params, headers={"Authorization": _oauth1(cfg, "GET", url, params)})
xconn = Connector("x", "X", "X", "Read-only: your account and recent-post search (no posting)", [("api_key", "API key", True), ("api_secret", "API key secret", True), ("access_token", "Access token", True), ("access_secret", "Access token secret", True)],
    help="developer.x.com → Projects & Apps → your app → User authentication: Read and write → Keys and tokens: copy API key/secret and generate Access token/secret.", tools=[
    Tool("me", "Get the connected X account", obj(), False, lambda c, a, x: _trim(_x_get(c, "/users/me", {}))),
    Tool("search_recent", "Search recent posts on X", obj({"query": S("search query")}, ["query"]), False, lambda c, a, x: _trim(_x_get(c, "/tweets/search/recent", {"query": a["query"], "max_results": "10"}))),
])
xconn.test = lambda cfg: _x_get(cfg, "/users/me", {})["data"]["username"]

# ---------- Webhook / HTTP ----------
def _wh(cfg, m, path, body=None):
    h = {}
    if cfg.get("auth_header"): k, _, v = cfg["auth_header"].partition(":"); h[k.strip()] = v.strip()
    url = cfg["base_url"].rstrip("/") + "/" + (path or "").lstrip("/")
    if not url.startswith("https://") and not url.startswith("http://"): raise RuntimeError("bad URL")
    return _trim(_http(m, url, cfg, headers=h, json=body) if body is not None else _http(m, url, cfg, headers=h))
webhook = Connector("webhook", "Webhook / HTTP", "{}", "Call your own URL or automation (Zapier, Make, n8n…)", [("base_url", "Base URL (https://…)", False), ("auth_header", "Auth header, e.g. Authorization: Bearer xyz (optional)", True)],
    help="Paste the webhook URL from Zapier/Make/n8n or your API base URL. GET calls are reads; POST calls need confirmation.", tools=[
    Tool("http_get", "GET a path under the configured base URL", obj({"path": S("path, e.g. /status")}), False, lambda c, a, x: _wh(c, "GET", a.get("path", ""))),
    Tool("http_post", "POST JSON to a path under the configured base URL (e.g. trigger an automation)", obj({"path": S("path"), "json": {"type": "object", "description": "JSON body"}}), True, lambda c, a, x: _wh(c, "POST", a.get("path", ""), a.get("json") or {})),
])
webhook.test = lambda cfg: bool(cfg["base_url"].startswith(("https://", "http://")))

# ---------- Google (Gmail, Calendar, Drive) ----------
GOOGLE_SCOPES = ["https://www.googleapis.com/auth/gmail.modify", "https://www.googleapis.com/auth/gmail.send",
                 "https://www.googleapis.com/auth/calendar", "https://www.googleapis.com/auth/drive.readonly", "openid", "email"]
def google_auth_url(client_id, redirect, state):
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({"client_id": client_id, "redirect_uri": redirect, "response_type": "code",
        "scope": " ".join(GOOGLE_SCOPES), "access_type": "offline", "prompt": "consent", "state": state})
def google_exchange(client_id, client_secret, redirect, code):
    return _http("POST", "https://oauth2.googleapis.com/token", {"s": client_secret}, data={"code": code, "client_id": client_id, "client_secret": client_secret, "redirect_uri": redirect, "grant_type": "authorization_code"})
def _gtoken(cfg, ctx):
    if cfg.get("access_token") and cfg.get("expires", 0) > time.time() + 60: return cfg["access_token"]
    r = _http("POST", "https://oauth2.googleapis.com/token", cfg, data={"client_id": cfg["client_id"], "client_secret": cfg["client_secret"], "refresh_token": cfg["refresh_token"], "grant_type": "refresh_token"})
    cfg["access_token"], cfg["expires"] = r["access_token"], time.time() + r.get("expires_in", 3600)
    if ctx and ctx.get("save"): ctx["save"](cfg)
    return cfg["access_token"]
def _g(cfg, ctx, m, url, **kw): return _http(m, url, cfg, headers={"Authorization": "Bearer " + _gtoken(cfg, ctx)}, **kw)
def _gmail_search(c, a, x):
    ids = _g(c, x, "GET", "https://gmail.googleapis.com/gmail/v1/users/me/messages", params={"q": a.get("query", ""), "maxResults": min(int(a.get("max", 10)), 20)}).get("messages", [])
    out = []
    for i in ids:
        m = _g(c, x, "GET", f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{i['id']}", params={"format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]})
        h = {k["name"]: k["value"] for k in m["payload"]["headers"]}; out.append({"id": i["id"], "from": h.get("From"), "subject": h.get("Subject"), "date": h.get("Date"), "snippet": m.get("snippet")})
    return _trim(out)
def _gmail_read(c, a, x):
    m = _g(c, x, "GET", f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{a['id']}", params={"format": "full"})
    def walk(p):
        if p.get("mimeType") == "text/plain" and p.get("body", {}).get("data"): return base64.urlsafe_b64decode(p["body"]["data"] + "==").decode("utf-8", "ignore")
        for q in p.get("parts", []) or []:
            t = walk(q)
            if t: return t
        return ""
    return _trim({"snippet": m.get("snippet"), "body": walk(m["payload"])[:5000]})
def _gmail_send(c, a, x):
    from email.mime.text import MIMEText
    msg = MIMEText(a["body"]); msg["To"] = a["to"]; msg["Subject"] = a["subject"]
    return {"id": _g(c, x, "POST", "https://gmail.googleapis.com/gmail/v1/users/me/messages/send", json={"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode()})["id"]}
google = Connector("google", "Google", "G", "Gmail, Calendar and Drive", [("client_id", "OAuth client ID", False), ("client_secret", "OAuth client secret", True)], auth="oauth_google",
    help="Needs your own Google Cloud OAuth client (see README) and a domain for the redirect URL.", tools=[
    Tool("gmail_search", "Search Gmail (Gmail search syntax, e.g. 'from:paystack newer_than:7d')", obj({"query": S("query"), "max": I("max results (≤20)")}), False, _gmail_search),
    Tool("gmail_read", "Read one Gmail message by id", obj({"id": S("message id")}, ["id"]), False, _gmail_read),
    Tool("gmail_send", "Send an email from Gmail", obj({"to": S("recipient"), "subject": S("subject"), "body": S("plain text body")}, ["to", "subject", "body"]), True, _gmail_send),
    Tool("calendar_events", "List upcoming Google Calendar events", obj({"days": I("how many days ahead (default 7)")}), False,
         lambda c, a, x: _trim([{"when": e["start"].get("dateTime") or e["start"].get("date"), "title": e.get("summary")} for e in _g(c, x, "GET", "https://www.googleapis.com/calendar/v3/calendars/primary/events", params={"timeMin": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "timeMax": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 86400 * int(a.get("days", 7)))), "singleEvents": "true", "orderBy": "startTime", "maxResults": 25}).get("items", [])])),
    Tool("calendar_create", "Create a Google Calendar event", obj({"title": S("title"), "start": S("ISO 8601 start with offset"), "end": S("ISO 8601 end with offset")}, ["title", "start", "end"]), True,
         lambda c, a, x: {"url": _g(c, x, "POST", "https://www.googleapis.com/calendar/v3/calendars/primary/events", json={"summary": a["title"], "start": {"dateTime": a["start"]}, "end": {"dateTime": a["end"]}}).get("htmlLink")}),
    Tool("drive_search", "Search Google Drive files by name", obj({"query": S("text in file name")}, ["query"]), False,
         lambda c, a, x: _trim(_g(c, x, "GET", "https://www.googleapis.com/drive/v3/files", params={"q": f"name contains '{a['query'].replace(chr(39), '')}' and trashed=false", "pageSize": 15, "fields": "files(id,name,mimeType,webViewLink,modifiedTime)"}).get("files", []))),
])
def google_revoke(cfg):
    try: httpx.post("https://oauth2.googleapis.com/revoke", data={"token": cfg.get("refresh_token", "")}, timeout=15)
    except Exception: pass

telegram = Connector("telegram", "Telegram", "TG", "Native: this bot is your Telegram chat", auth="native")

BUILTINS = {c.id: c for c in [google, github, telegram, whatsapp, xconn, notion, paystack, webhook]}

# ---------------- generic MCP client (streamable HTTP, JSON-RPC 2.0) ----------------
class MCPClient:
    def __init__(self, url, token="", headers=None, http=None):
        self.url, self.sid = url, None
        self.h = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json", **(headers or {})}
        if token: self.h["Authorization"] = f"Bearer {token}"
        self.http = http or httpx.Client(timeout=40)
        self.n = 0
    def _rpc(self, method, params=None, notify=False):
        self.n += 1
        body = {"jsonrpc": "2.0", "method": method, **({"params": params} if params is not None else {}), **({} if notify else {"id": self.n})}
        h = dict(self.h); 
        if self.sid: h["Mcp-Session-Id"] = self.sid
        r = self.http.post(self.url, json=body, headers=h)
        if r.headers.get("mcp-session-id"): self.sid = r.headers["mcp-session-id"]
        if notify: return None
        if r.status_code >= 400: raise RuntimeError(f"MCP HTTP {r.status_code}: {r.text[:300]}")
        if "text/event-stream" in r.headers.get("content-type", ""):
            msg = None
            for line in r.text.splitlines():
                if line.startswith("data:"):
                    try:
                        j = json.loads(line[5:].strip())
                        if j.get("id") == self.n: msg = j
                    except Exception: pass
        else: msg = r.json()
        if not msg: raise RuntimeError("MCP: empty response")
        if "error" in msg: raise RuntimeError(f"MCP error: {msg['error'].get('message')}")
        return msg.get("result")
    def connect(self):
        res = self._rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "KairoAI", "version": "1.0"}})
        self._rpc("notifications/initialized", notify=True); return res
    def list_tools(self):
        self.connect(); tools, cur = [], None
        while True:
            r = self._rpc("tools/list", {"cursor": cur} if cur else {})
            tools += r.get("tools", []); cur = r.get("nextCursor")
            if not cur: return tools
    def call(self, name, args):
        self.connect(); r = self._rpc("tools/call", {"name": name, "arguments": args})
        txt = "\n".join(c.get("text", "") for c in r.get("content", []) if c.get("type") == "text")
        return _trim({"text": txt[:8000], "isError": r.get("isError", False)} if txt else r)

def slug(s): return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")[:24] or "mcp"
