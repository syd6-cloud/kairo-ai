"""Web app checks in demo (MOCK) mode: file downloads are per-user, previews sandboxed, places/chart/doc mock flow."""
import os, sys, tempfile, json
tmp = tempfile.mkdtemp()
os.environ.update(KAIRO_HOME=tmp, KAIRO_MOCK="1", OWNER_ID="111", WEB_PASSWORD_HASH="$2b$04$abcdefghijklmnopqrstuuJ1yKqfL1G7Q6mRWk2z5tI5bTn8xQkqa")
open(os.path.join(tmp, ".env"), "w").close()
import httpx, makers
OVER = {"elements": [{"lat": 6.6, "lon": 3.35, "tags": {"name": "Demo Pharmacy", "amenity": "pharmacy"}}]}
def handler(req):
    if "nominatim" in req.url.host: return httpx.Response(200, json=[{"lat": "6.6", "lon": "3.35", "display_name": "Ikeja, Lagos"}])
    return httpx.Response(200, json=OVER)
_mock = httpx.Client(transport=httpx.MockTransport(handler))
_orig = makers.find_places
makers.find_places = lambda *a, **k: _orig(*a, **{**k, "http": _mock})
from fastapi.testclient import TestClient
import webapp
ok = 0
def check(n, c):
    global ok; print(("PASS " if c else "FAIL ") + n); ok += bool(c); assert c, n
H = {"x-kairo": "1"}
a, b = TestClient(webapp.app, base_url="https://testserver"), TestClient(webapp.app, base_url="https://testserver")
check("signup a", a.post("/api/signup", json={"username": "ada_t", "password": "password123"}, headers=H).status_code == 200)
check("signup b", b.post("/api/signup", json={"username": "bob_t", "password": "password123"}, headers=H).status_code == 200)
r = a.post("/api/chat", json={"text": "make a chart of monthly sales"}, headers=H).json()["replies"]
f = [x for m in r for x in m.get("files", [])]
check("chart reply carries a PNG file", f and f[0]["image"] and f[0]["url"].startswith("/api/files/"))
g = a.get(f[0]["url"])
check("owner of file can download it", g.status_code == 200 and g.content[:4] == b"\x89PNG")
check("other user cannot download it", b.get(f[0]["url"]).status_code == 404)
check("traversal blocked", a.get("/api/files/..%2F..%2Fkairo.db").status_code == 404)
check("logged-out blocked", TestClient(webapp.app, base_url="https://testserver").get(f[0]["url"]).status_code == 401)
r = a.post("/api/chat", json={"text": "write my cover letter as a docx"}, headers=H).json()["replies"]
d = [x for m in r for x in m.get("files", [])][0]
dl = a.get(d["url"])
check("docx served as attachment", d["name"].endswith(".docx") and "attachment" in dl.headers.get("content-disposition", "") and dl.content[:2] == b"PK")
r = a.post("/api/chat", json={"text": "pharmacy near Ikeja"}, headers=H).json()["replies"]
check("places result in web", "Demo Pharmacy" in r[0]["text"] and "openstreetmap.org" in r[0]["text"])
p = webapp.core.files.new(-1, "page.html"); open(p, "w").write("<h1>hi</h1>")
uid_a = webapp.core.db.execute("select uid from users where username='ada_t'").fetchone()[0]
p = webapp.core.files.new(uid_a, "page.html"); open(p, "w").write("<h1>hi</h1>")
v = a.get("/api/files/" + os.path.basename(p) + "?view=1")
check("html preview is sandboxed", v.status_code == 200 and v.headers["content-security-policy"].startswith("sandbox") and "allow-same-origin" not in v.headers["content-security-policy"])
check("html download is attachment without view", "attachment" in a.get("/api/files/" + os.path.basename(p)).headers.get("content-disposition", ""))
check("location endpoint", "Got your location" in a.post("/api/location", json={"lat": 6.6, "lon": 3.35}, headers=H).json()["replies"][0]["text"])
up = a.post("/api/upload", files={"file": ("data.csv", b"a,b\n1,2\n3,4\n", "text/csv")}, headers=H)
check("csv upload accepted", up.status_code == 200)
k = a.get("/api/kb").json()
check("kb page data", k["accuracy"] is True and k["docs"] == [] and "BM25" in k["engine"])
u = a.post("/api/kb/upload", files={"file": ("notes.txt", b"The wifi password for the office guest network is printed on the fridge. " * 3, "text/plain")}, headers=H).json()["replies"][0]["text"]
check("kb upload", "Learned" in u and len(a.get("/api/kb").json()["docs"]) == 1)
check("kb private on web", b.get("/api/kb").json()["docs"] == [])
sh = a.post("/api/kb/upload", files={"file": ("x.txt", b"shared attempt text that is long enough to index " * 3, "text/plain")}, data={"shared": "1"}, headers=H).json()["replies"][0]["text"]
check("user cannot add shared via web", "Only the owner" in sh)
did = a.get("/api/kb").json()["docs"][0]["id"]
check("other user can't forget via web", "No such" in b.post("/api/kb/forget", json={"id": did}, headers=H).json()["replies"][0]["text"])
check("forget via web", "Forgotten" in a.post("/api/kb/forget", json={"id": did}, headers=H).json()["replies"][0]["text"])
a.post("/api/kb/rules", json={"add": "Keep answers short"}, headers=H)
check("rules via web", a.get("/api/kb").json()["rules"] == ["Keep answers short"] and b.get("/api/kb").json()["rules"] == [])
a.post("/api/kb/accuracy", json={"on": False}, headers=H)
check("accuracy toggle via web", a.get("/api/kb").json()["accuracy"] is False and b.get("/api/kb").json()["accuracy"] is True)
check("kb url rejects private address", "private" in a.post("/api/kb/url", json={"url": "http://127.0.0.1:49490/"}, headers=H).json()["replies"][0]["text"])
s = a.post("/api/chat/stream", json={"text": "make a chart of monthly sales"}, headers=H)
evs = [json.loads(l) for l in s.text.splitlines() if l.strip()]
check("stream emits status then done", s.headers["content-type"].startswith("application/x-ndjson") and evs[0]["type"] == "status" and evs[-1]["type"] == "done" and "elapsed" in evs[-1])
check("stream done carries replies + files", any(f for r in evs[-1]["replies"] for f in r.get("files", [])))
s2 = a.post("/api/chat/stream", json={"text": "pharmacy near Ikeja"}, headers=H); ev2 = [json.loads(l) for l in s2.text.splitlines() if l.strip()]
check("stream sources list", any(x["domain"] == "openstreetmap.org" for x in ev2[-1]["sources"]) and any("OpenStreetMap" in e.get("text", "") for e in ev2 if e["type"] == "status"))
check("stream needs login", TestClient(webapp.app, base_url="https://testserver").post("/api/chat/stream", json={"text": "hi"}, headers=H).status_code == 401)
check("favicon proxy validates domain", a.get("/api/favicon/..%2Fetc").status_code in (400, 404) and a.get("/api/favicon/localhost").status_code == 400)
import time as _t
class _Slow:
    def generate(self, *a, **k): _t.sleep(8); return "late", {}
    def generate_tools(self, *a, **k): _t.sleep(8); return "late", {}, []
_old_llm, _old_hl = webapp.core.llm, webapp.HARD_LIMIT
webapp.core.llm, webapp.HARD_LIMIT = _Slow(), 1
s3 = a.post("/api/chat/stream", json={"text": "hello slow"}, headers=H); e3 = [json.loads(l) for l in s3.text.splitlines() if l.strip()]
check("hard limit returns friendly timeout instead of hanging", e3[-1]["type"] == "done" and e3[-1].get("timeout") and "longer than usual" in e3[-1]["replies"][0]["text"])
webapp.core.llm, webapp.HARD_LIMIT = _old_llm, _old_hl
_t.sleep(9)
# voice mode
_seen = {}
_orig_sp = webapp.core.system_prompt
webapp.core.system_prompt = lambda uid: (_seen.__setitem__("p", _orig_sp(uid)), _seen["p"])[1]
sv = a.post("/api/chat/stream", json={"text": "tell me a fun fact", "voice": True}, headers=H); ev = [json.loads(l) for l in sv.text.splitlines() if l.strip()]
check("voice turn streams a text reply", ev[-1]["type"] == "done" and any(r.get("text") for r in ev[-1]["replies"]))
check("voice turn uses spoken-style prompt", "VOICE MODE" in _seen.get("p", ""))
webapp.core.system_prompt = _orig_sp
check("voice flag cleared after turn", not getattr(webapp.core.tl, "voice_mode", False))
st = a.post("/api/voice/stt", files={"file": ("s.webm", b"\x1aE" + b"0" * 2000, "audio/webm")}, headers=H)
check("server STT endpoint", st.status_code == 200 and st.json()["text"])
check("STT needs login", TestClient(webapp.app, base_url="https://testserver").post("/api/voice/stt", files={"file": ("s.webm", b"0" * 2000, "audio/webm")}, headers=H).status_code == 401)
tt = a.post("/api/voice/tts", json={"text": "Bonjour, comment allez-vous aujourd'hui ?"}, headers=H)
check("TTS endpoint returns audio", tt.status_code == 200 and tt.headers["content-type"].startswith("audio/mpeg"))
check("French detected", webapp.detect_lang("Bonjour, comment ça va aujourd'hui ?") == "fr" and webapp.detect_lang("What is the weather today?") == "en")
check("TTS rejects empty", a.post("/api/voice/tts", json={"text": "  "}, headers=H).status_code == 400)
# saved chats
c = TestClient(webapp.app, base_url="https://testserver")
check("signup c", c.post("/api/signup", json={"username": "cara_t", "password": "password123"}, headers=H).status_code == 200)
c.post("/api/chat", json={"text": "first chat about pharmacy near Ikeja"}, headers=H)
h1 = c.get("/api/history").json(); cid1 = h1["cid"]
check("chat saved with id", cid1 and len(h1["messages"]) == 2)
check("new chat keeps old chat", c.post("/api/chats/new", json={}, headers=H).status_code == 200 and c.get("/api/history").json()["messages"] == [])
c.post("/api/chat/stream", json={"text": "second chat hello"}, headers=H)
L = c.get("/api/chats").json()["chats"]
check("chat list shows both with titles", len(L) == 2 and L[0]["title"].startswith("second chat") and L[1]["id"] == cid1)
o = c.post(f"/api/chats/{cid1}/open", json={}, headers=H).json()
check("reopen old chat", o["cid"] == cid1 and "first chat" in o["messages"][0]["text"])
c.post("/api/chat/stream", json={"text": "continuing the first one", "cid": cid1}, headers=H)
check("continue old chat", len(c.get(f"/api/history?cid={cid1}").json()["messages"]) == 4)
check("/reset no longer deletes", c.post("/api/chat", json={"text": "/reset"}, headers=H).status_code == 200 and len(c.get("/api/chats").json()["chats"]) == 2)
check("other user cannot open my chat", b.post(f"/api/chats/{cid1}/open", json={}, headers=H).status_code == 404 and b.post(f"/api/chats/{cid1}/delete", json={}, headers=H).status_code == 404)
c.post("/api/logout", json={}, headers=H); c.post("/api/login", json={"username": "cara_t", "password": "password123"}, headers=H)
check("chats survive logout/login", len(c.get("/api/chats").json()["chats"]) == 2)
import core as _core
k2 = _core.Core(webapp.OWNER, webapp.core.llm, db_path=os.path.join(tmp, "kairo.db"))
uid_c = webapp.core.db.execute("select uid from users where username='cara_t'").fetchone()[0]
check("chats survive restart (fresh Core on same DB)", len(k2.list_chats(uid_c)) == 2)
check("search chats by title", [x["title"] for x in c.get("/api/chats?q=second").json()["chats"]] == ["second chat hello"])
check("search chats by content", any(x["id"] == cid1 for x in c.get("/api/chats?q=continuing").json()["chats"]) and c.get("/api/chats?q=zzznomatch").json()["chats"] == [])
c.post("/api/chats/new", json={}, headers=H); c.post("/api/chat/stream", json={"text": "voice hello", "voice": True}, headers=H)
check("voice chats flagged", [x["voice"] for x in c.get("/api/chats").json()["chats"]][:1] == [True] and not any(x["voice"] for x in c.get("/api/chats").json()["chats"][1:]))
check("rename chat", c.post(f"/api/chats/{cid1}/rename", json={"title": "Renamed one"}, headers=H).status_code == 200 and any(x["title"] == "Renamed one" for x in c.get("/api/chats").json()["chats"]))
check("delete chat", c.post(f"/api/chats/{cid1}/delete", json={}, headers=H).status_code == 200 and len(c.get("/api/chats").json()["chats"]) == 2)
check("thumbs up saved", c.post("/api/feedback", json={"up": True, "reply": "x"}, headers=H).json()["ok"])
fb = c.post("/api/feedback", json={"up": False, "reply": "x", "note": "Always answer in bullet points"}, headers=H).json()
check("thumbs down note becomes a rule", fb.get("rule") and any("bullet points" in r for _, r in webapp.core.kb.rules(uid_c)))
check("mode endpoint + toggle", c.post("/api/kb/accuracy", json={"on": False}, headers=H).status_code == 200 and c.get("/api/modes").json()["accurate"] is False and c.post("/api/kb/accuracy", json={"on": True}, headers=H).status_code == 200 and c.get("/api/modes").json()["accurate"] is True)
from core import Reply as _R
o_ = webapp._out([_R("Hi there.\n<<FU: a question | b question>>")])["replies"][0]
check("web output strips follow-up line into chips", o_["text"] == "Hi there." and o_["followups"] == ["a question", "b question"])
print(f"\nAll {ok} web checks passed.")
