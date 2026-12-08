"""Knowledge base: per-user private docs + owner-managed shared docs (uid 0).
Chunks live in SQLite FTS5 (BM25 ranking, works with no API key). If an embedder is configured
(Gemini text embeddings), chunk vectors are stored too and results are fused (reciprocal-rank)."""
import io, re, time, json, socket, ipaddress, urllib.parse, struct, math
import httpx

SHARED = 0
CHUNK, OVERLAP = 1100, 150
USER_MAX_DOCS, USER_MAX_CHARS = 60, 3_000_000          # non-owner caps
OWNER_MAX_DOCS, OWNER_MAX_CHARS = 2000, 60_000_000
DOC_MAX_CHARS = 400_000
CRAWL_MAX_USER, CRAWL_MAX_OWNER = 5, 25
LEARN_PER_HOUR = 12
UA = {"User-Agent": "Mozilla/5.0 (compatible; KairoAI/1.0; personal knowledge base)"}
STOP = set("right now today current currently latest trending trend new news please tell know want need like make get give show find what's whats where's how's ".split()) | set("the and for are but not you your with this that from have has was were what when where which who how why can could would should will about into than then them they their there here also just any all our out use using its it's is of to in on at by as an a or be do does did i me my we us he she his her".split())

SCHEMA = """
create table if not exists kb_docs(id integer primary key, uid integer, title text, source text, kind text, chars integer, chunks integer, created integer);
create virtual table if not exists kb_fts using fts5(text, title, doc_id unindexed, uid unindexed, tokenize='porter unicode61');
create table if not exists kb_vec(rowid integer primary key, doc_id integer, uid integer, vec blob);
create table if not exists rules(id integer primary key, uid integer, rule text, ts integer);
"""

# ---------- safe fetching (no private/internal addresses) ----------
def _public_host(host):
    try: infos = socket.getaddrinfo(host, None)
    except Exception: raise ValueError(f"Can't resolve {host}")
    for i in infos:
        ip = ipaddress.ip_address(i[4][0].split("%")[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            raise ValueError("That address points to a private/internal network; not allowed.")
    return True

def safe_get(url, http=None, max_bytes=8_000_000, check=True):
    c = http or httpx.Client(timeout=20)
    for _ in range(5):
        u = urllib.parse.urlparse(url)
        if u.scheme not in ("http", "https") or not u.hostname: raise ValueError("Only http(s) links are supported.")
        if check: _public_host(u.hostname)
        r = c.get(url, headers=UA, follow_redirects=False, timeout=8)
        if r.is_redirect and r.headers.get("location"):
            url = urllib.parse.urljoin(url, r.headers["location"]); continue
        if r.status_code >= 400: raise ValueError(f"{url} returned HTTP {r.status_code}")
        if len(r.content) > max_bytes: raise ValueError("Page/file too large (max 8 MB).")
        return r, url
    raise ValueError("Too many redirects")

# ---------- extraction ----------
def html_title_text_links(html, base):
    from bs4 import BeautifulSoup
    s = BeautifulSoup(html, "html.parser")
    title = (s.title.get_text(strip=True) if s.title else "") or base
    links = []
    for a in s.find_all("a", href=True):
        h = urllib.parse.urljoin(base, a["href"]).split("#")[0]
        if h.startswith("http"): links.append(h)
    for t in s(["script", "style", "noscript", "svg", "nav", "footer", "header", "form"]): t.decompose()
    main = s.find("main") or s.find("article") or s.body or s
    txt = re.sub(r"\n\s*\n+", "\n", main.get_text("\n")).strip()
    return title[:200], txt, links

def extract_bytes(data, mime, name="", ocr=None):
    n = (name or "").lower()
    if mime == "application/pdf" or n.endswith(".pdf"):
        from pypdf import PdfReader
        return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages[:300])
    if n.endswith(".docx") or "wordprocessingml" in mime:
        import docx
        d = docx.Document(io.BytesIO(data))
        rows = [p.text for p in d.paragraphs]
        for t in d.tables:
            for r in t.rows: rows.append(" | ".join(c.text for c in r.cells))
        return "\n".join(rows)
    if n.endswith((".xlsx", ".xls", ".csv")) or "spreadsheet" in mime or mime in ("text/csv", "application/vnd.ms-excel"):
        import pandas as pd
        if n.endswith(".csv") or "csv" in mime: sheets = {"csv": pd.read_csv(io.BytesIO(data), nrows=20000)}
        else: sheets = pd.read_excel(io.BytesIO(data), sheet_name=None, nrows=20000)
        return "\n\n".join(f"Sheet {k}:\n" + v.to_csv(index=False) for k, v in sheets.items())
    if mime.startswith("image/"):
        if not ocr: raise ValueError("Image OCR needs an AI model.")
        return ocr(data, mime)
    if mime.startswith("text/") or n.endswith((".txt", ".md", ".json", ".html", ".htm")):
        t = data.decode("utf-8", "replace")
        return html_title_text_links(t, name)[1] if ("html" in mime or n.endswith((".html", ".htm"))) else t
    raise ValueError(f"Can't learn from {mime} files (PDF, docx, xlsx/csv, txt/md, html and images work).")

YT = re.compile(r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|embed/|live/)|youtu\.be/)([A-Za-z0-9_-]{11})")
def youtube_transcript(url):
    m = YT.search(url)
    if not m: raise ValueError("Not a YouTube video link")
    from youtube_transcript_api import YouTubeTranscriptApi
    api = YouTubeTranscriptApi()
    try: tr = api.fetch(m.group(1), languages=["en", "en-US", "en-GB", "fr", "es"])
    except Exception:
        tl = api.list(m.group(1)); tr = next(iter(tl)).fetch()
    return m.group(1), " ".join(s.text for s in tr).replace("\n", " ")

# ---------- chunking / embedding ----------
def chunk_text(text, size=CHUNK, overlap=OVERLAP):
    text = re.sub(r"[ \t]+", " ", text).strip()
    if not text: return []
    out, i = [], 0
    while i < len(text):
        end = min(len(text), i + size)
        if end < len(text):
            cut = max(text.rfind("\n", i + size // 2, end), text.rfind(". ", i + size // 2, end))
            if cut > i: end = cut + 1
        out.append(text[i:end].strip()); 
        if end >= len(text): break
        i = max(end - overlap, i + 1)
    return [c for c in out if len(c) > 20]

def gemini_embedder(api_key, model="gemini-embedding-001"):
    from google import genai
    from google.genai import types
    cl = genai.Client(api_key=api_key)
    def emb(texts, task="RETRIEVAL_DOCUMENT"):
        out = []
        for i in range(0, len(texts), 90):
            r = cl.models.embed_content(model=model, contents=texts[i:i+90], config=types.EmbedContentConfig(task_type=task, output_dimensionality=768))
            out += [e.values for e in r.embeddings]
        return out
    return emb

def _pack(v): return struct.pack(f"{len(v)}f", *v)
def _unpack(b): return struct.unpack(f"{len(b)//4}f", b)
def _cos(a, b):
    s = sum(x*y for x, y in zip(a, b)); na = math.sqrt(sum(x*x for x in a)); nb = math.sqrt(sum(y*y for y in b))
    return s / (na * nb) if na and nb else 0.0

def fts_query(q):
    toks = [t for t in re.findall(r"[\w']+", q.lower()) if len(t) > 2 and t not in STOP][:24]
    return " OR ".join('"' + t.replace('"', "") + '"' for t in toks)

class KB:
    def __init__(self, db, owner_id, embedder=None):
        self.db, self.owner, self.embed = db, int(owner_id), embedder
        db.executescript(SCHEMA); db.commit()
        self._rate = {}

    def _caps(self, uid):
        return (OWNER_MAX_DOCS, OWNER_MAX_CHARS) if uid in (self.owner, SHARED) else (USER_MAX_DOCS, USER_MAX_CHARS)
    def quota(self, uid):
        if uid in (self.owner, SHARED): return
        now = time.time(); q = [t for t in self._rate.get(uid, []) if now - t < 3600]
        if len(q) >= LEARN_PER_HOUR: raise RuntimeError(f"Learning limit reached ({LEARN_PER_HOUR} sources per hour). Try again later.")
        q.append(now); self._rate[uid] = q

    def add(self, uid, title, source, kind, text):
        text = (text or "").strip()[:DOC_MAX_CHARS]
        if len(text) < 30: raise ValueError("I couldn't find enough readable text there.")
        maxd, maxc = self._caps(uid)
        n, c = self.db.execute("select count(*), coalesce(sum(chars),0) from kb_docs where uid=?", (uid,)).fetchone()
        if n >= maxd: raise ValueError(f"Knowledge base full ({maxd} sources). Use /kb forget <id> first.")
        if c + len(text) > maxc: raise ValueError(f"Knowledge base size limit reached ({maxc//1_000_000} MB of text).")
        old = self.db.execute("select id from kb_docs where uid=? and source=?", (uid, source)).fetchone()
        if old and source: self.forget(uid, old[0])
        chunks = chunk_text(text)
        cur = self.db.execute("insert into kb_docs(uid,title,source,kind,chars,chunks,created) values(?,?,?,?,?,?,?)",
                              (uid, title[:200], source[:500], kind, len(text), len(chunks), int(time.time())))
        did = cur.lastrowid
        rows = []
        for ch in chunks:
            rows.append(self.db.execute("insert into kb_fts(text,title,doc_id,uid) values(?,?,?,?)", (ch, title[:200], did, uid)).lastrowid)
        if self.embed and chunks:
            try:
                for rid, v in zip(rows, self.embed(chunks)):
                    self.db.execute("insert into kb_vec(rowid,doc_id,uid,vec) values(?,?,?,?)", (rid, did, uid, _pack(v)))
            except Exception: pass   # FTS still works
        self.db.commit()
        return {"id": did, "title": title, "chunks": len(chunks), "chars": len(text)}

    def list(self, uid):
        q = "select id,uid,title,source,kind,chars,chunks,created from kb_docs where uid in (?,?) order by uid=0, id desc"
        return [dict(zip(("id", "uid", "title", "source", "kind", "chars", "chunks", "created"), r)) | {"shared": r[1] == SHARED}
                for r in self.db.execute(q, (uid, SHARED)).fetchall()]

    def forget(self, uid, doc_id):
        r = self.db.execute("select uid from kb_docs where id=?", (int(doc_id),)).fetchone()
        if not r or r[0] != uid: return False
        for t in ("kb_fts", "kb_vec"): self.db.execute(f"delete from {t} where doc_id=?", (int(doc_id),))
        self.db.execute("delete from kb_docs where id=?", (int(doc_id),)); self.db.commit()
        return True
    def forget_all(self, uid):
        ids = [r[0] for r in self.db.execute("select id from kb_docs where uid=?", (uid,))]
        for i in ids: self.forget(uid, i)
        return len(ids)

    def search(self, uid, query, k=5, min_overlap=True):
        """Top passages from the user's own docs + shared docs. Never other users' docs."""
        if not self.db.execute("select 1 from kb_docs where uid in (?,?) limit 1", (uid, SHARED)).fetchone(): return []
        ranked, vec_hits = {}, set()
        fq = fts_query(query)
        if fq:
            rows = self.db.execute("select rowid, bm25(kb_fts) from kb_fts where kb_fts match ? and uid in (?,?) order by bm25(kb_fts) limit 20", (fq, uid, SHARED)).fetchall()
            for i, (rid, s) in enumerate(rows): ranked[rid] = ranked.get(rid, 0) + 1 / (60 + i)
        if self.embed and self.db.execute("select 1 from kb_vec where uid in (?,?) limit 1", (uid, SHARED)).fetchone():
            try:
                qv = self.embed([query], "RETRIEVAL_QUERY")[0]
                sims = sorted(((_cos(qv, _unpack(v)), rid) for rid, v in self.db.execute("select rowid, vec from kb_vec where uid in (?,?) limit 20000", (uid, SHARED))), reverse=True)[:20]
                for i, (s, rid) in enumerate(sims):
                    if s > 0.45: ranked[rid] = ranked.get(rid, 0) + 1 / (60 + i); vec_hits.add(rid)
            except Exception: pass
        out = []
        terms = {t for t in re.findall(r"[\w']+", query.lower()) if len(t) > 2 and t not in STOP}
        need = 1 if len(terms) <= 2 else max(2, (len(terms) + 1) // 2)          # relevance gate: at least 2 distinct query words must appear
        for rid, _ in sorted(ranked.items(), key=lambda x: -x[1])[:k]:
            r = self.db.execute("select f.text, d.title, d.source, d.id, d.uid from kb_fts f join kb_docs d on d.id=f.doc_id where f.rowid=? and d.uid in (?,?)", (rid, uid, SHARED)).fetchone()
            if r and min_overlap and sum(1 for t in terms if t[:5] in (r[0] + " " + r[1]).lower()) < need and rid not in vec_hits: continue
            if r: out.append({"text": r[0], "title": r[1], "source": r[2], "doc_id": r[3], "shared": r[4] == SHARED})
        return out

    # ---------- learning from the web ----------
    def learn_url(self, uid, url, http=None, crawl=False, check=True):
        if YT.search(url):
            try:
                vid, text = youtube_transcript(url)
                title = f"YouTube {vid}"
                try: title = (http or httpx).get("https://www.youtube.com/oembed", params={"url": url, "format": "json"}, timeout=10).json().get("title") or title
                except Exception: pass
                return [self.add(uid, title, url, "youtube", text)]
            except Exception as e:
                if "RequestBlocked" not in type(e).__name__ and "IpBlocked" not in type(e).__name__ and "block" not in str(e).lower(): raise
                # transcript blocked from this server: keep title + description so it's still searchable
                o = (http or httpx).get("https://www.youtube.com/oembed", params={"url": url, "format": "json"}, timeout=10).json()
                r, _ = safe_get(url, http, check=check)
                m = re.search(r'"shortDescription":"(.*?)","', r.text)
                desc = json.loads('"' + m.group(1) + '"') if m else ""
                text = f"YouTube video: {o.get('title')} by {o.get('author_name')}.\n(Transcript unavailable – YouTube blocks transcript requests from this server.)\nDescription:\n{desc}"
                return [self.add(uid, o.get("title") or "YouTube video", url, "youtube", text)]
        maxp = (CRAWL_MAX_OWNER if uid in (self.owner, SHARED) else CRAWL_MAX_USER) if crawl else 1
        start = urllib.parse.urlparse(url); seen, queue, added, errs = set(), [url], [], []
        while queue and len(seen) < maxp:
            u = queue.pop(0)
            if u in seen: continue
            seen.add(u)
            try:
                r, final = safe_get(u, http, check=check)
                ct = r.headers.get("content-type", "")
                if "html" in ct or "<html" in r.text[:500].lower():
                    title, text, links = html_title_text_links(r.text, final)
                    if crawl:
                        for l in links:
                            p = urllib.parse.urlparse(l)
                            if p.netloc == start.netloc and l not in seen and not re.search(r"\.(jpg|png|gif|pdf|zip|mp4|css|js)$|/(login|signup|cart|account)", l, re.I): queue.append(l)
                else:
                    title, text = final.rsplit("/", 1)[-1] or final, extract_bytes(r.content, ct.split(";")[0], final)
                added.append(self.add(uid, title, final, "web", text))
            except Exception as e:
                errs.append(f"{u}: {e}")
                if not crawl or len(seen) == 1 and not added: raise
        return added

    # ---------- feedback rules ----------
    def rules(self, uid): return self.db.execute("select id, rule from rules where uid=? order by id", (uid,)).fetchall()
    def add_rule(self, uid, rule):
        if len(self.rules(uid)) >= (200 if uid == self.owner else 40): raise ValueError("Too many rules; delete some with /rules delete <n>.")
        self.db.execute("insert into rules(uid,rule,ts) values(?,?,?)", (uid, rule.strip()[:400], int(time.time()))); self.db.commit()
    def delete_rule(self, uid, n):
        rows = self.rules(uid)
        if n == "all": self.db.execute("delete from rules where uid=?", (uid,)); self.db.commit(); return len(rows)
        if str(n).isdigit() and 1 <= int(n) <= len(rows):
            self.db.execute("delete from rules where id=?", (rows[int(n)-1][0],)); self.db.commit(); return rows[int(n)-1][1]
        return None
