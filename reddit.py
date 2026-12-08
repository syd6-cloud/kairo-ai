"""Read-only Reddit access: public JSON endpoints (old.reddit.com) or app-only OAuth if REDDIT_CLIENT_ID/SECRET are set.
Never posts. Globally rate-limited."""
import time, threading, re, os, httpx
UA = "linux:kairo:1.0 (read-only personal assistant)"
MIN_INTERVAL = 2.0
_lock, _last, _tok = threading.Lock(), [0.0], {"t": None, "exp": 0}

def _wait():
    with _lock:
        d = _last[0] + MIN_INTERVAL - time.time()
        if d > 0: time.sleep(d)
        _last[0] = time.time()

def _token(http, cid, sec):
    if _tok["t"] and _tok["exp"] > time.time() + 60: return _tok["t"]
    r = http.post("https://www.reddit.com/api/v1/access_token", data={"grant_type": "client_credentials"}, auth=(cid, sec), headers={"User-Agent": UA}, timeout=8)
    r.raise_for_status(); j = r.json(); _tok.update(t=j["access_token"], exp=time.time() + j.get("expires_in", 3600)); return _tok["t"]

def get(path, params=None, http=None, env=os.environ):
    http = http or httpx.Client(timeout=8)
    _wait()
    cid, sec = env.get("REDDIT_CLIENT_ID"), env.get("REDDIT_CLIENT_SECRET")
    params = dict(params or {}, raw_json=1)
    if cid and sec:
        r = http.get("https://oauth.reddit.com" + path, params=params, headers={"User-Agent": UA, "Authorization": "Bearer " + _token(http, cid, sec)}, timeout=8)
    else:
        r = http.get("https://old.reddit.com" + path + ".json", params=params, headers={"User-Agent": UA}, timeout=8, follow_redirects=True)
    if r.status_code == 429: raise RuntimeError("Reddit is rate-limiting us; try again in a minute.")
    if r.status_code in (401, 403): raise RuntimeError(f"Reddit refused the request (HTTP {r.status_code}). Public JSON is often blocked from servers; set REDDIT_CLIENT_ID/REDDIT_CLIENT_SECRET for app-only access.")
    if r.status_code == 404: raise RuntimeError("Not found on Reddit.")
    r.raise_for_status()
    try: return r.json()
    except Exception: raise RuntimeError("Reddit returned a non-JSON page (probably blocked).")

def _post(d):
    return {"title": d.get("title", ""), "sub": d.get("subreddit", ""), "score": d.get("score", 0), "comments": d.get("num_comments", 0),
            "url": "https://www.reddit.com" + d.get("permalink", ""), "text": (d.get("selftext") or "")[:1500], "author": d.get("author", ""), "created": d.get("created_utc", 0)}

def _comments(children, out, depth=0, limit=40):
    for c in children:
        if len(out) >= limit: return
        d = c.get("data", {})
        if c.get("kind") != "t1" or not d.get("body"): continue
        out.append({"author": d.get("author"), "score": d.get("score", 0), "body": d["body"][:800], "depth": depth})
        rep = d.get("replies")
        if isinstance(rep, dict) and depth < 2: _comments(rep["data"]["children"], out, depth + 1, limit)

THREAD = re.compile(r"reddit\.com/(r/[\w]+/comments/\w+[^\s?#]*)")
def read(query, http=None, env=os.environ, limit=10):
    """query: 'r/sub', 'r/sub top', a thread URL, or a search."""
    q = query.strip()
    m = THREAD.search(q)
    if m:
        j = get("/" + m.group(1).rstrip("/"), {"limit": 60, "sort": "top"}, http, env)
        post = _post(j[0]["data"]["children"][0]["data"]); com = []
        _comments(j[1]["data"]["children"], com)
        return {"kind": "thread", "post": post, "comments": com}
    m = re.fullmatch(r"/?r/(\w+)(?:\s+(hot|new|top|rising))?(?:\s+(.+))?", q, re.I)
    if m and not m.group(3):
        sort = (m.group(2) or "hot").lower()
        j = get(f"/r/{m.group(1)}/{sort}", {"limit": limit, "t": "week"}, http, env)
        return {"kind": "subreddit", "sub": m.group(1), "sort": sort, "posts": [_post(c["data"]) for c in j["data"]["children"] if not c["data"].get("stickied")][:limit]}
    if m and m.group(3):
        j = get(f"/r/{m.group(1)}/search", {"q": m.group(3), "restrict_sr": 1, "limit": limit, "sort": "relevance", "t": "year"}, http, env)
    else:
        j = get("/search", {"q": q, "limit": limit, "sort": "relevance", "t": "year"}, http, env)
    return {"kind": "search", "query": q, "posts": [_post(c["data"]) for c in j["data"]["children"]][:limit]}

def as_context(r):
    if r["kind"] == "thread":
        p = r["post"]
        return (f"Reddit thread r/{p['sub']}: {p['title']} {p['url']}\n{p['text']}\n\nTop comments:\n" +
                "\n".join(f"{'  '*c['depth']}- {('[' + str(c['score']) + '] ') if c['score'] != '' else ''}{c['body']}" for c in r["comments"]))
    head = f"r/{r['sub']} ({r['sort']})" if r["kind"] == "subreddit" else f"Reddit search: {r['query']}"
    return head + "\n" + "\n".join(f"{i+1}. {p['title']} — r/{p['sub']}, " + (f"score {p['score']}, {p['comments']} comments, " if p.get('score') is not None else "") + f"{p['url']}" + (f"\n   {p['text'][:300]}" if p["text"] else "") for i, p in enumerate(r["posts"]))

# ---------- RSS fallback (public Atom feeds still work from many servers where JSON is blocked) ----------
def _rss(path, params=None, http=None):
    import xml.etree.ElementTree as ET, html as H
    http = http or httpx.Client(timeout=8)
    _wait()
    r = http.get("https://www.reddit.com" + path, params=params, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) KairoAI/1.0"}, timeout=8, follow_redirects=True)
    if r.status_code == 429: raise RuntimeError("Reddit is rate-limiting us; try again in a minute.")
    if r.status_code >= 400: raise RuntimeError(f"Reddit refused the request (HTTP {r.status_code}).")
    ns = {"a": "http://www.w3.org/2005/Atom"}
    root = ET.fromstring(r.content); out = []
    for e in root.findall("a:entry", ns):
        body = H.unescape(re.sub(r"<[^>]+>", " ", e.findtext("a:content", "", ns) or ""))
        body = re.sub(r"\s+", " ", body.replace("submitted by", "").replace("[link] [comments]", "")).strip()
        cat = e.find("a:category", ns)
        out.append({"title": e.findtext("a:title", "", ns), "sub": cat.get("term") if cat is not None else "", "score": None, "comments": None,
                    "url": (e.find("a:link", ns).get("href") if e.find("a:link", ns) is not None else ""), "text": body[:1500],
                    "author": (e.findtext("a:author/a:name", "", ns) or "").replace("/u/", "")})
    return out

def read_rss(query, http=None, limit=10):
    q = query.strip(); m = THREAD.search(q)
    if m:
        items = _rss("/" + m.group(1).rstrip("/") + "/.rss", {"limit": 50}, http)
        if not items: raise RuntimeError("Empty thread feed")
        p = items[0]; p.update(score=None, comments=len(items) - 1)
        return {"kind": "thread", "post": p, "comments": [{"author": c["author"], "score": "", "body": c["text"][:800], "depth": 0} for c in items[1:41]]}
    m = re.fullmatch(r"/?r/(\w+)(?:\s+(hot|new|top|rising))?(?:\s+(.+))?", q, re.I)
    if m and not m.group(3):
        sort = (m.group(2) or "hot").lower()
        return {"kind": "subreddit", "sub": m.group(1), "sort": sort, "posts": _rss(f"/r/{m.group(1)}/{sort}/.rss", {"limit": limit, "t": "week"}, http)[:limit]}
    if m: items = _rss(f"/r/{m.group(1)}/search.rss", {"q": m.group(3), "restrict_sr": 1, "limit": limit, "sort": "relevance", "t": "year"}, http)
    else: items = _rss("/search.rss", {"q": q, "limit": limit, "sort": "relevance", "t": "year"}, http)
    return {"kind": "search", "query": q, "posts": items[:limit]}

def fetch(query, http=None, env=os.environ, limit=10):
    """JSON (or OAuth) first; on a server block fall back to RSS."""
    try: return read(query, http, env, limit)
    except RuntimeError as e:
        if "refused" not in str(e) and "non-JSON" not in str(e): raise
        return read_rss(query, http, limit)
