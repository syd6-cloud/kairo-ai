"""Built-in tools for every KairoAI user: files (charts, diagrams, documents, spreadsheets, slides, web pages, calendar
events), free web search, nearby places, spreadsheet analysis, HEIC conversion, and an owner-only Python sandbox.
All outputs go to a per-user folder, with size and rate limits."""
import os, re, io, json, time, uuid, html, shutil, subprocess, datetime as dt
import httpx

MAX_FILE = 10 * 1024 * 1024        # 10 MB per generated file
MAX_USER_BYTES = 60 * 1024 * 1024  # per-user folder quota (oldest files are pruned)
FILES_PER_HOUR = 15                # non-owner rate limit
UA = {"User-Agent": "KairoAI/1.0 (personal assistant; contact via Telegram)"}
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"

class Files:
    def __init__(self, base):
        self.base = base; os.makedirs(base, exist_ok=True)
    def dir(self, uid):
        d = os.path.join(self.base, str(int(uid))); os.makedirs(d, exist_ok=True); return d
    def new(self, uid, name):
        stem, ext = os.path.splitext(name); ext = re.sub(r"[^A-Za-z0-9.]", "", ext)[:8]
        safe = (re.sub(r"[^A-Za-z0-9._-]+", "_", stem)[:60].strip("._") or "file") + ext   # keep the extension even for long titles
        return os.path.join(self.dir(uid), f"{uuid.uuid4().hex[:10]}-{safe}")
    def path(self, uid, fname):
        """Resolve a file name inside the user's own folder only (no traversal)."""
        p = os.path.realpath(os.path.join(self.dir(uid), os.path.basename(fname)))
        return p if p.startswith(os.path.realpath(self.dir(uid)) + os.sep) and os.path.isfile(p) else None
    def finish(self, uid, p):
        if os.path.getsize(p) > MAX_FILE:
            os.remove(p); raise ValueError("Generated file is too big (max 10 MB).")
        fs = sorted((os.path.join(self.dir(uid), f) for f in os.listdir(self.dir(uid))), key=os.path.getmtime)
        while fs and sum(os.path.getsize(f) for f in fs) > MAX_USER_BYTES: os.remove(fs.pop(0))
        return p

# ---------------- free web search (DuckDuckGo HTML) ----------------
def ddg_search(q, n=6, http=None):
    from bs4 import BeautifulSoup
    r = (http or httpx).post("https://html.duckduckgo.com/html/", data={"q": q}, headers=UA, timeout=8)
    soup = BeautifulSoup(r.text, "html.parser"); out = []
    for res in soup.select(".result")[:n]:
        a = res.select_one(".result__a"); s = res.select_one(".result__snippet")
        if not a: continue
        href = a.get("href", "")
        m = re.search(r"uddg=([^&]+)", href)
        if m: href = httpx.URL("https://x/?u=" + m.group(1)).params.get("u")
        out.append({"title": a.get_text(" ", strip=True), "url": href, "snippet": s.get_text(" ", strip=True) if s else ""})
    return out

# ---------------- places (OpenStreetMap) ----------------
def geocode(place, http=None):
    r = (http or httpx).get("https://nominatim.openstreetmap.org/search", params={"q": place, "format": "json", "limit": 1}, headers=UA, timeout=8)
    j = r.json()
    if not j: raise ValueError(f"Couldn't find the location '{place}'.")
    return float(j[0]["lat"]), float(j[0]["lon"]), j[0].get("display_name", place)

AMENITY = {"restaurant": '["amenity"~"restaurant|fast_food"]', "food": '["amenity"~"restaurant|fast_food|cafe"]', "cafe": '["amenity"="cafe"]',
           "hospital": '["amenity"~"hospital|clinic"]', "pharmacy": '["amenity"="pharmacy"]', "atm": '["amenity"="atm"]', "bank": '["amenity"="bank"]',
           "hotel": '["tourism"~"hotel|guest_house"]', "fuel": '["amenity"="fuel"]', "petrol": '["amenity"="fuel"]', "supermarket": '["shop"="supermarket"]',
           "bar": '["amenity"~"bar|pub"]', "school": '["amenity"="school"]', "church": '["amenity"="place_of_worship"]["religion"="christian"]',
           "mosque": '["amenity"="place_of_worship"]["religion"="muslim"]', "gym": '["leisure"="fitness_centre"]', "salon": '["shop"~"hairdresser|beauty"]',
           "police": '["amenity"="police"]', "market": '["amenity"="marketplace"]', "park": '["leisure"="park"]'}

OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter", "https://overpass.private.coffee/api/interpreter"]

def _nominatim_places(what, lat, lon, radius, http, errs):
    """Fallback when every Overpass mirror is down: Nominatim keyword search inside a bounding box (Overpass-shaped result)."""
    import math
    dy = radius / 111000; dx = dy / max(0.2, math.cos(math.radians(lat)))
    try:
        r = (http or httpx).get("https://nominatim.openstreetmap.org/search", params={"q": what, "format": "jsonv2", "limit": 20, "bounded": 1, "addressdetails": 1,
                                "viewbox": f"{lon-dx},{lat+dy},{lon+dx},{lat-dy}"}, headers=UA, timeout=8)
        items = r.json()
    except Exception as e:
        raise RuntimeError("OpenStreetMap place search is busy right now (" + ", ".join(errs + [type(e).__name__]) + "). Try again in a minute.")
    els = []
    for it in items if isinstance(items, list) else []:
        a = it.get("address", {})
        els.append({"lat": float(it["lat"]), "lon": float(it["lon"]), "tags": {"name": it.get("name") or it.get("display_name", "").split(",")[0], it.get("category", "amenity"): it.get("type"),
                    "addr:street": a.get("road", ""), "addr:city": a.get("city") or a.get("town") or a.get("suburb", "")}})
    return {"elements": els}

def find_places(what, near=None, lat=None, lon=None, radius=2500, http=None):
    import math
    label = near or "your location"
    if lat is None:
        if not near: raise ValueError("Tell me where (a town or address), or share your location.")
        lat, lon, label = geocode(near, http)
    key = next((k for k in AMENITY if k in what.lower()), None)
    flt = AMENITY[key] if key else f'["name"~"{re.sub(r"[^A-Za-z0-9 ]", "", what)[:40]}",i]'
    radius = max(300, min(int(radius), 10000))
    q = f'[out:json][timeout:20];(node{flt}(around:{radius},{lat},{lon});way{flt}(around:{radius},{lat},{lon}););out center 40;'
    data, errs = None, []
    for url in OVERPASS:   # public mirrors; the main one sometimes rejects or times out
        try:
            r = (http or httpx).post(url, data={"data": q}, headers=UA, timeout=10)
            if r.status_code == 200: data = r.json(); break
            errs.append(f"{r.status_code}")
        except Exception as e: errs.append(type(e).__name__)
    if data is None: data = _nominatim_places(what, lat, lon, radius, http, errs)
    res = []
    for e in data.get("elements", []):
        t = e.get("tags", {}); la = e.get("lat") or e.get("center", {}).get("lat"); lo = e.get("lon") or e.get("center", {}).get("lon")
        if not la or not t.get("name"): continue
        d = 6371000 * 2 * math.asin(math.sqrt(math.sin(math.radians(la - lat) / 2) ** 2 + math.cos(math.radians(lat)) * math.cos(math.radians(la)) * math.sin(math.radians(lo - lon) / 2) ** 2))
        addr = ", ".join(x for x in (t.get("addr:housenumber", "") + " " + t.get("addr:street", ""), t.get("addr:city")) if x and x.strip())
        res.append({"name": t["name"], "type": t.get("amenity") or t.get("shop") or t.get("tourism") or t.get("leisure"), "distance_m": int(d),
                    "address": addr.strip(), "phone": t.get("phone") or t.get("contact:phone"), "map": f"https://www.openstreetmap.org/?mlat={la}&mlon={lo}#map=18/{la}/{lo}"})
    res.sort(key=lambda x: x["distance_m"])
    return {"near": label, "radius_m": radius, "results": res[:10], "source": "OpenStreetMap contributors"}

def places_text(r):
    if not r["results"]: return f"I couldn't find any within {r['radius_m']/1000:.1f} km of {r['near']} on OpenStreetMap. Try a wider area or a different word."
    lines = [f"📍 Near {r['near'][:80]}:"]
    for i, p in enumerate(r["results"], 1):
        km = f"{p['distance_m']/1000:.1f} km" if p["distance_m"] >= 1000 else f"{p['distance_m']} m"
        lines.append(f"{i}. **{p['name']}** – {km}" + (f", {p['address']}" if p["address"] else "") + (f" · {p['phone']}" if p.get("phone") else "") + f" · [Map]({p['map']})")
    return "\n".join(lines) + "\n\nData: © OpenStreetMap contributors"

# ---------------- file makers ----------------
def make_chart(F, uid, title, chart_type, labels, series, xlabel="", ylabel=""):
    import matplotlib; matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    labels = [str(x)[:30] for x in labels][:60]
    fig, ax = plt.subplots(figsize=(8, 5), dpi=120)
    if chart_type == "pie":
        s = series[0]; ax.pie([float(v) for v in s["values"][:len(labels)]], labels=labels, autopct="%1.0f%%", startangle=90); ax.axis("equal")
    else:
        import numpy as np
        x = np.arange(len(labels)); w = 0.8 / max(1, len(series))
        for i, s in enumerate(series[:6]):
            v = [float(y) for y in s["values"][:len(labels)]]
            if chart_type == "line": ax.plot(labels[:len(v)], v, marker="o", label=s.get("name", ""))
            elif chart_type == "scatter": ax.scatter(labels[:len(v)], v, label=s.get("name", ""))
            else: ax.bar(x[:len(v)] + i * w - 0.4 + w / 2, v, w, label=s.get("name", ""))
        if chart_type not in ("line", "scatter"): ax.set_xticks(x, labels, rotation=30 if len(labels) > 6 else 0, ha="right" if len(labels) > 6 else "center")
        ax.set_xlabel(xlabel); ax.set_ylabel(ylabel); ax.grid(alpha=.25)
        if len(series) > 1 or series[0].get("name"): ax.legend()
    ax.set_title(title); fig.tight_layout()
    p = F.new(uid, (title or "chart") + ".png"); fig.savefig(p); plt.close(fig)
    return F.finish(uid, p)

def make_diagram(F, uid, title, kind, source):
    if kind == "graphviz":
        if not shutil.which("dot"): raise ValueError("Graphviz isn't installed on the server.")
        p = F.new(uid, (title or "diagram") + ".png")
        r = subprocess.run(["dot", "-Tpng", "-o", p], input=source.encode()[:20000], capture_output=True, timeout=20)
        if r.returncode: raise ValueError("Graphviz error: " + r.stderr.decode()[:300])
        return F.finish(uid, p)
    # mermaid: standalone HTML that renders in any browser
    p = F.new(uid, (title or "diagram") + ".html")
    open(p, "w", encoding="utf-8").write(f"""<!doctype html><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>body{{font-family:system-ui;margin:24px}}</style><h2>{html.escape(title)}</h2><pre class="mermaid">{html.escape(source[:20000])}</pre>
<script type="module">import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";mermaid.initialize({{startOnLoad:true}});</script>""")
    return F.finish(uid, p)

def _md_blocks(text):
    lines = text.splitlines(); i = 0
    while i < len(lines):
        line = lines[i]
        if line.strip().startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c): rows.append(cells)
                i += 1
            if rows: yield ("table", 0, rows)
            continue
        i += 1
        m = re.match(r"^(#{1,3})\s+(.*)", line)
        if m: yield ("h", len(m.group(1)), m.group(2))
        elif re.match(r"^\s*[-*•]\s+", line): yield ("li", 0, re.sub(r"^\s*[-*•]\s+", "", line))
        elif re.match(r"^\s*\d+[.)]\s+", line): yield ("ol", 0, re.sub(r"^\s*\d+[.)]\s+", "", line))
        elif line.strip(): yield ("p", 0, line)
        else: yield ("br", 0, "")

def docx_preview(p):
    """First page of a .docx as PNG (LibreOffice -> PDF -> pdftoppm). Best effort; returns path or None."""
    import subprocess, tempfile, shutil
    if not (shutil.which("soffice") and shutil.which("pdftoppm")): return None
    try:
        with tempfile.TemporaryDirectory() as td:
            subprocess.run(["soffice", "--headless", f"-env:UserInstallation=file://{td}/lo", "--convert-to", "pdf", "--outdir", td, p], capture_output=True, timeout=150)
            pdf = os.path.join(td, os.path.splitext(os.path.basename(p))[0] + ".pdf")
            if not os.path.exists(pdf): return None
            out = os.path.splitext(p)[0] + ".preview"
            subprocess.run(["pdftoppm", "-png", "-r", "90", "-f", "1", "-l", "1", "-singlefile", pdf, out], capture_output=True, timeout=60)
            return out + ".png" if os.path.exists(out + ".png") else None
    except Exception: return None

def _docx_table(d, rows):
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement
    n = max(len(r) for r in rows); t = d.add_table(rows=0, cols=n); t.style = "Table Grid"
    for ri, r in enumerate(rows):
        cells = t.add_row().cells
        total = ri > 0 and r and re.match(r"^\**\s*(grand\s+)?totals?\b", r[0], re.I)
        for ci in range(n):
            txt = re.sub(r"\*\*(.+?)\*\*", r"\1", r[ci] if ci < len(r) else "")
            p = cells[ci].paragraphs[0]; run = p.add_run(txt); run.font.size = Pt(10)
            if ci > 0: p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            if ri == 0 or total:
                run.bold = True
                sh = OxmlElement("w:shd"); sh.set(qn("w:val"), "clear"); sh.set(qn("w:color"), "auto"); sh.set(qn("w:fill"), "DCE6F1" if ri == 0 else "F2F2F2")
                cells[ci]._tc.get_or_add_tcPr().append(sh)
    d.add_paragraph()

def make_document(F, uid, title, content, fmt="docx", subtitle=""):
    fmt = fmt.lower().strip(".")
    content = content[:200000]
    if fmt in ("txt", "md"):
        p = F.new(uid, f"{title}.{fmt}"); open(p, "w", encoding="utf-8").write((f"# {title}\n\n" if fmt == "md" else f"{title}\n\n") + content)
        return F.finish(uid, p)
    if fmt == "docx":
        from docx import Document
        from docx.shared import Pt
        from docx.shared import RGBColor
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        d = Document(); d.styles["Normal"].font.name = "Calibri"; d.styles["Normal"].font.size = Pt(11)
        if title:
            p = d.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            r = p.add_run(title); r.bold = True; r.font.size = Pt(18); r.font.color.rgb = RGBColor(0x1F, 0x3A, 0x5F)
        if subtitle:
            p = d.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            r = p.add_run(subtitle); r.bold = True; r.font.size = Pt(13); r.font.color.rgb = RGBColor(0x2E, 0x5C, 0x8A)
        for k, lvl, t in _md_blocks(content):
            if k == "table": _docx_table(d, t); continue
            t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)
            if k == "h": d.add_heading(t, lvl)
            elif k == "li": d.add_paragraph(t, style="List Bullet")
            elif k == "ol": d.add_paragraph(t, style="List Number")
            elif k == "p": d.add_paragraph(t)
        p = F.new(uid, f"{title}.docx"); d.save(p); F.finish(uid, p); docx_preview(p); return p
    if fmt == "pdf":
        from fpdf import FPDF
        pdf = FPDF(); pdf.set_auto_page_break(True, 15); pdf.add_page()
        uni = os.path.exists(FONT)
        if uni: pdf.add_font("D", "", FONT); pdf.add_font("D", "B", FONT.replace("Sans.ttf", "Sans-Bold.ttf"))
        fam = "D" if uni else "Helvetica"
        clean = (lambda s: s) if uni else (lambda s: s.encode("latin-1", "replace").decode("latin-1"))
        if title: pdf.set_font(fam, "B", 18); pdf.multi_cell(0, 10, clean(title), new_x="LMARGIN", new_y="NEXT"); pdf.ln(2)
        for k, lvl, t in _md_blocks(content):
            if k == "table": t = "\n".join(" | ".join(r) for r in t)
            t = clean(re.sub(r"\*\*(.+?)\*\*", r"\1", t))
            if k == "h": pdf.set_font(fam, "B", {1: 15, 2: 13, 3: 12}[lvl]); pdf.multi_cell(0, 8, t, new_x="LMARGIN", new_y="NEXT")
            elif k in ("li", "ol"): pdf.set_font(fam, "", 11); pdf.multi_cell(0, 6, "• " + t, new_x="LMARGIN", new_y="NEXT")
            elif k == "p": pdf.set_font(fam, "", 11); pdf.multi_cell(0, 6, t, new_x="LMARGIN", new_y="NEXT")
            else: pdf.ln(3)
        p = F.new(uid, f"{title}.pdf"); pdf.output(p); return F.finish(uid, p)
    raise ValueError("Format must be docx, pdf, txt or md.")

def make_spreadsheet(F, uid, title, headers, rows, fmt="xlsx"):
    rows = [list(r)[:50] for r in rows[:5000]]; headers = [str(h) for h in headers][:50]
    if fmt == "csv":
        import csv
        p = F.new(uid, f"{title}.csv")
        with open(p, "w", newline="", encoding="utf-8") as f: w = csv.writer(f); w.writerow(headers); w.writerows(rows)
        return F.finish(uid, p)
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook(); ws = wb.active; ws.title = (title or "Sheet")[:30]
    ws.append(headers)
    for c in ws[1]: c.font = Font(bold=True)
    for r in rows: ws.append(r)
    for i, h in enumerate(headers, 1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = min(40, max(10, len(h) + 2, *(len(str(r[i-1])) + 2 for r in rows[:200] if len(r) >= i)))
    p = F.new(uid, f"{title}.xlsx"); wb.save(p); return F.finish(uid, p)

def make_slides(F, uid, title, slides):
    from pptx import Presentation
    from pptx.util import Pt
    pr = Presentation()
    s = pr.slides.add_slide(pr.slide_layouts[0]); s.shapes.title.text = title
    if len(s.placeholders) > 1: s.placeholders[1].text = "Made with KairoAI"
    for sl in slides[:40]:
        x = pr.slides.add_slide(pr.slide_layouts[1]); x.shapes.title.text = str(sl.get("title", ""))[:120]
        tf = x.placeholders[1].text_frame; tf.clear()
        for i, b in enumerate((sl.get("bullets") or [])[:10]):
            para = tf.paragraphs[0] if i == 0 else tf.add_paragraph(); para.text = str(b)[:300]; para.font.size = Pt(20)
        if sl.get("notes"): x.notes_slide.notes_text_frame.text = str(sl["notes"])[:2000]
    p = F.new(uid, f"{title}.pptx"); pr.save(p); return F.finish(uid, p)

def make_webpage(F, uid, title, html_body):
    doc = html_body if "<html" in html_body.lower() else f"<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>{html.escape(title)}</title></head><body>{html_body}</body></html>"
    p = F.new(uid, f"{title}.html"); open(p, "w", encoding="utf-8").write(doc[:500000]); return F.finish(uid, p)

def make_ics(F, uid, title, start, end=None, location="", description=""):
    s = dt.datetime.fromisoformat(start); e = dt.datetime.fromisoformat(end) if end else s + dt.timedelta(hours=1)
    if s.tzinfo is None:
        from zoneinfo import ZoneInfo
        s = s.replace(tzinfo=ZoneInfo("Africa/Lagos")); e = e.replace(tzinfo=s.tzinfo) if e.tzinfo is None else e
    f = lambda d: d.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    esc = lambda t: str(t).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
    ics = "\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//KairoAI//EN", "BEGIN:VEVENT", f"UID:{uuid.uuid4()}@kairo", f"DTSTAMP:{f(dt.datetime.now(dt.timezone.utc))}",
                       f"DTSTART:{f(s)}", f"DTEND:{f(e)}", f"SUMMARY:{esc(title)}", f"LOCATION:{esc(location)}", f"DESCRIPTION:{esc(description)}",
                       "BEGIN:VALARM", "TRIGGER:-PT30M", "ACTION:DISPLAY", "DESCRIPTION:Reminder", "END:VALARM", "END:VEVENT", "END:VCALENDAR", ""])
    p = F.new(uid, f"{title}.ics"); open(p, "w", encoding="utf-8", newline="").write(ics); return F.finish(uid, p)

# ---------------- input helpers ----------------
def heic_to_jpeg(data):
    from pillow_heif import register_heif_opener
    from PIL import Image
    register_heif_opener()
    im = Image.open(io.BytesIO(data)).convert("RGB"); im.thumbnail((2400, 2400))
    b = io.BytesIO(); im.save(b, "JPEG", quality=88); return b.getvalue()

def analyze_table(data, mime, name=""):
    import pandas as pd
    if "csv" in mime or name.lower().endswith(".csv"): df = pd.read_csv(io.BytesIO(data), nrows=200000)
    else: df = pd.read_excel(io.BytesIO(data), nrows=200000)
    desc = df.describe(include="all").transpose().head(40).to_string(max_cols=12)[:6000]
    return (f"[Spreadsheet {name}: {df.shape[0]} rows × {df.shape[1]} columns]\nColumns: {', '.join(map(str, df.columns[:60]))}\n"
            f"First rows:\n{df.head(15).to_string(max_cols=20)[:5000]}\n\nSummary statistics:\n{desc}\n"
            f"Missing values per column: {df.isna().sum().to_dict()}")

# ---------------- owner-only Python sandbox ----------------
def run_python(F, uid, code, timeout=15):
    d = F.dir(uid); work = os.path.join(d, "sandbox"); os.makedirs(work, exist_ok=True)
    before = set(os.listdir(work))
    def limits():
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (timeout, timeout))
        resource.setrlimit(resource.RLIMIT_AS, (1024 * 1024 * 1024, 1024 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_FILE, MAX_FILE))
        resource.setrlimit(resource.RLIMIT_NPROC, (64, 64))
        os.setsid()
    cmd = ["/usr/bin/unshare", "-n", "--"] if os.path.exists("/usr/bin/unshare") and os.geteuid() == 0 else []
    py = os.environ.get("KAIRO_SANDBOX_PY", shutil.which("python3"))
    try:
        r = subprocess.run(cmd + [py, "-I", "-c", code[:50000]], cwd=work, capture_output=True, text=True, timeout=timeout + 5,
                           env={"PATH": "/usr/bin:/bin", "MPLBACKEND": "Agg", "HOME": work}, preexec_fn=limits)
        out, err, rc = r.stdout[-6000:], r.stderr[-3000:], r.returncode
    except subprocess.TimeoutExpired:
        out, err, rc = "", f"Timed out after {timeout}s", -1
    new = [os.path.join(work, f) for f in sorted(set(os.listdir(work)) - before)][:5]
    moved = []
    for f in new:
        if os.path.isfile(f) and os.path.getsize(f) <= MAX_FILE:
            dst = F.new(uid, os.path.basename(f)); shutil.move(f, dst); moved.append(dst)
    return {"stdout": out, "stderr": err, "exit_code": rc, "files": moved, "network": "off" if cmd else "not isolated"}
