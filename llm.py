"""Gemini wrapper using the official google-genai SDK."""
import base64, re
from google import genai
from google.genai import types

GEMINI_ROTATE = ["gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.1-flash-lite", "gemini-3.5-flash", "gemini-flash-latest"]

TEMP_FN = None   # set by webapp: admin-console temperature (None = model default)
def _temp():
    try: v = TEMP_FN() if TEMP_FN else None; return None if v in (None, "") else float(v)
    except Exception: return None

class GeminiLLM:
    """Free-tier quotas are per model, so on 429 RESOURCE_EXHAUSTED the call is retried on the next free model."""
    def __init__(self, api_key):
        self.client = genai.Client(api_key=api_key)

    def _rot(self, fn, model, *a, **k):
        order = [model] + [m for m in GEMINI_ROTATE if m != model]
        for i, m in enumerate(order):
            try: return fn(m, *a, **k)
            except Exception as e:
                if i == len(order) - 1 or not re.search(r"429|RESOURCE_EXHAUSTED|503|UNAVAILABLE|overloaded", str(e)): raise

    @staticmethod
    def _parts(parts):
        out = []
        for p in parts:
            if "text" in p: out.append(types.Part.from_text(text=p["text"]))
            elif "function_call" in p:
                fc = p["function_call"]; part = types.Part.from_function_call(name=fc["name"], args=fc.get("args") or {})
                if fc.get("thought_signature"): part.thought_signature = fc["thought_signature"]   # Gemini 3 needs it echoed back
                out.append(part)
            elif "function_response" in p: out.append(types.Part.from_function_response(name=p["function_response"]["name"], response=p["function_response"]["response"]))
            else:
                d = p["inline_data"]; data = d["data"]
                if isinstance(data, str): data = base64.b64decode(data)
                out.append(types.Part.from_bytes(data=data, mime_type=d["mime_type"]))
        return out

    STT_SYS = "You are a speech-to-text engine. Output only the exact words spoken, in the spoken language (usually English or French). Never answer, translate or comment. If there is no speech, output nothing."
    def transcribe(self, data, mime):
        part = types.Part.from_bytes(data=bytes(data), mime_type=mime)
        for m, cfg in (("gemini-3.5-flash-lite", types.GenerateContentConfig(system_instruction=self.STT_SYS, temperature=0, thinking_config=types.ThinkingConfig(thinking_level="minimal"))),
                       ("gemini-3.5-flash", types.GenerateContentConfig(system_instruction=self.STT_SYS, temperature=0, thinking_config=types.ThinkingConfig(thinking_level="minimal"))),
                       ("gemini-flash-latest", types.GenerateContentConfig(system_instruction=self.STT_SYS, temperature=0))):
            try:
                r = self.client.models.generate_content(model=m, contents=[part, "(audio above: write down exactly what is said)"], config=cfg)
                t = re.sub(r"^\s*thought\s*\n", "", r.text or "").strip(); return re.sub(r"\s*\(?(Transcribe|audio above)[^)]*\)?\.?\s*$", "", t, flags=re.I).strip()
            except Exception as e: err = e
        raise err
    def generate(self, model, *a, **k): return self._rot(self._generate, model, *a, **k)
    def _generate(self, model, contents, system=None, search=False, json_mode=False):
        cs = [types.Content(role=c["role"], parts=self._parts(c["parts"])) for c in contents]
        cfg = types.GenerateContentConfig(system_instruction=system, max_output_tokens=65536)
        _t = _temp()
        if _t is not None: cfg.temperature = _t
        if search: cfg.tools = [types.Tool(google_search=types.GoogleSearch())]
        if json_mode: cfg.response_mime_type = "application/json"
        r = self.client.models.generate_content(model=model, contents=cs, config=cfg)
        try: text = "".join(pt.text for pt in (r.candidates[0].content.parts or []) if getattr(pt, "text", None) and not getattr(pt, "thought", False))
        except Exception: text = r.text or ""
        # append sources from Google Search grounding
        try:
            chunks = r.candidates[0].grounding_metadata.grounding_chunks or []
            srcs = [f"{c.web.title}: {c.web.uri}" for c in chunks[:4] if c.web]
            if srcs: text += "\n\nSources:\n" + "\n".join(srcs)
        except Exception: pass
        u = r.usage_metadata
        usage = {"prompt": u.prompt_token_count or 0, "output": (u.candidates_token_count or 0) + (getattr(u, "thoughts_token_count", 0) or 0),
                 "total": u.total_token_count or 0} if u else {}
        return text or "(no answer)", usage

    def generate_tools(self, model, *a, **k): return self._rot(self._generate_tools, model, *a, **k)
    def _generate_tools(self, model, contents, system=None, decls=()):
        """Function calling with connector tools. Returns (text, usage, calls)."""
        cs = [types.Content(role=c["role"], parts=self._parts(c["parts"])) for c in contents]
        fds = [types.FunctionDeclaration(name=d["name"], description=d["description"][:1000], parameters_json_schema=d["parameters"]) for d in decls]
        cfg = types.GenerateContentConfig(system_instruction=system, max_output_tokens=65536, tools=[types.Tool(function_declarations=fds)],
                                          automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True))
        r = self.client.models.generate_content(model=model, contents=cs, config=cfg)
        calls = []
        try: cparts = r.candidates[0].content.parts or []
        except Exception: cparts = []
        for pt in cparts:
            if getattr(pt, "function_call", None):
                d = {"name": pt.function_call.name, "args": dict(pt.function_call.args or {})}
                if getattr(pt, "thought_signature", None): d["thought_signature"] = pt.thought_signature
                calls.append(d)
        if not calls: calls = [{"name": fc.name, "args": dict(fc.args or {})} for fc in (r.function_calls or [])]
        u = r.usage_metadata
        usage = {"prompt": u.prompt_token_count or 0, "output": (u.candidates_token_count or 0) + (getattr(u, "thoughts_token_count", 0) or 0), "total": u.total_token_count or 0} if u else {}
        text = "" if calls else (r.text or "(no answer)")
        return text, usage, calls


# ---------------- xAI (Grok) via the Responses API: https://api.x.ai/v1 ----------------
import json as _json, httpx as _httpx

XAI_DEFAULT_MODEL = "grok-4.20-0309-non-reasoning"   # cheapest general Grok on docs.x.ai (Oct 2026): $1.25 in / $2.50 out per 1M
XAI_STT_MODEL = "grok-voice-transcribe-2.0"

def _pdf_text(data):
    try:
        import io
        from pypdf import PdfReader
        return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages[:40])[:60000]
    except Exception as e:
        return f"(could not read PDF: {e})"

class XaiLLM:
    """Chat, vision, function calling and server-side web search with Grok; speech-to-text with xAI STT."""
    def __init__(self, api_key, base="https://api.x.ai/v1", http=None):
        self.base, self.h = base.rstrip("/"), {"Authorization": f"Bearer {api_key}"}
        self.http = http or _httpx.Client(timeout=120)

    def _input(self, contents, system):
        items = [{"role": "system", "content": system}] if system else []
        for c in contents:
            role = "assistant" if c["role"] == "model" else "user"
            parts = []
            for p in c["parts"]:
                if "text" in p:
                    parts.append({"type": "output_text" if role == "assistant" else "input_text", "text": p["text"]})
                elif "inline_data" in p:
                    d = p["inline_data"]; data = d["data"] if isinstance(d["data"], bytes) else base64.b64decode(d["data"])
                    if d["mime_type"].startswith("image/"):
                        parts.append({"type": "input_image", "image_url": f"data:{d['mime_type']};base64,{base64.b64encode(data).decode()}"})
                    elif d["mime_type"] == "application/pdf":
                        parts.append({"type": "input_text", "text": "[PDF text]\n" + _pdf_text(data)})
                    else:
                        raise ValueError(f"xAI chat can't take {d['mime_type']} directly")
                elif "function_call" in p:
                    fc = p["function_call"]
                    items.append({"type": "function_call", "call_id": fc.get("id") or fc["name"], "name": fc["name"], "arguments": _json.dumps(fc.get("args") or {})})
                elif "function_response" in p:
                    fr = p["function_response"]
                    items.append({"type": "function_call_output", "call_id": fr.get("id") or fr["name"], "output": _json.dumps(fr["response"], default=str)[:20000]})
            if parts: items.append({"role": role, "content": parts})
        return items

    def _post(self, body):
        r = bounded(lambda t: self.http.post(self.base + "/responses", json=body, headers=self.h, timeout=t), 120)
        if r.status_code >= 400: raise RuntimeError(f"xAI HTTP {r.status_code}: {r.text[:300]}")
        return r.json()

    @staticmethod
    def _parse(j):
        text, cites, calls = [], [], []
        for o in j.get("output", []):
            if o.get("type") == "message":
                for c in o.get("content", []):
                    if c.get("type") == "output_text":
                        text.append(c.get("text", ""))
                        for a in c.get("annotations", []) or []:
                            if a.get("type") == "url_citation" and a.get("url") not in cites: cites.append(a.get("url"))
            elif o.get("type") == "function_call":
                try: args = _json.loads(o.get("arguments") or "{}")
                except Exception: args = {}
                calls.append({"name": o["name"], "args": args, "id": o.get("call_id")})
        for u in j.get("citations", []) or []:
            if isinstance(u, str) and u not in cites: cites.append(u)
        u = j.get("usage") or {}
        usage = {"prompt": u.get("input_tokens", 0), "output": u.get("output_tokens", 0), "total": u.get("total_tokens", u.get("input_tokens", 0) + u.get("output_tokens", 0))}
        return "\n".join(t for t in text if t).strip(), cites, calls, usage

    def generate(self, model, contents, system=None, search=False, json_mode=False):
        body = {"model": model, "input": self._input(contents, system), "store": False}
        if search: body["tools"] = [{"type": "web_search"}, {"type": "x_search"}]
        if json_mode: body["text"] = {"format": {"type": "json_object"}}
        text, cites, _, usage = self._parse(self._post(body))
        if cites: text += "\n\nSources:\n" + "\n".join(cites[:5])
        return text or "(no answer)", usage

    def generate_tools(self, model, contents, system=None, decls=()):
        body = {"model": model, "input": self._input(contents, system), "store": False,
                "tools": [{"type": "function", "name": d["name"], "description": d["description"][:1000], "parameters": d["parameters"]} for d in decls]}
        text, _, calls, usage = self._parse(self._post(body))
        return ("" if calls else (text or "(no answer)")), usage, calls

    def transcribe(self, data, mime):
        ext = {"audio/ogg": "ogg", "audio/mpeg": "mp3", "audio/mp4": "m4a", "audio/webm": "webm", "audio/wav": "wav", "audio/x-wav": "wav"}.get(mime, "ogg")
        r = self.http.post(self.base + "/stt", headers=self.h, data={"model": XAI_STT_MODEL}, files={"file": (f"voice.{ext}", data, mime)})
        if r.status_code >= 400: raise RuntimeError(f"xAI STT HTTP {r.status_code}: {r.text[:200]}")
        return (r.json().get("text") or "").strip()

import threading as _th, time as _time
TL = _th.local()   # per-request deadline set by Core.begin_trace (keeps every model call inside the answer budget)
def time_left(default):
    d = getattr(TL, "deadline", None)
    if not d: return default
    left = d - _time.time()
    if left < 3: raise TimeoutError("answer time budget used up")
    return min(default, left)

import concurrent.futures as _cf
_pool = _cf.ThreadPoolExecutor(max_workers=16, thread_name_prefix="llm")
def bounded(call, default):
    """httpx timeouts are per read, not total; enforce a hard wall-clock limit from the request budget."""
    t = time_left(default)
    fut = _pool.submit(call, t)
    try: return fut.result(timeout=t)
    except _cf.TimeoutError: raise TimeoutError(f"model call exceeded the {t:.0f}s time budget")

class GroqLLM:
    """Groq (OpenAI-compatible chat completions; free tier). Text + function calling; web lookups via DuckDuckGo."""
    def __init__(self, api_key, base="https://api.groq.com/openai/v1", http=None):
        self.base, self.h = base.rstrip("/"), {"Authorization": f"Bearer {api_key}"}
        self.http = http or _httpx.Client(timeout=90)
    def _msgs(self, contents, system):
        m = [{"role": "system", "content": system}] if system else []
        for c in contents:
            role = "assistant" if c["role"] == "model" else "user"
            txt = []
            for p in c["parts"]:
                if "text" in p: txt.append(p["text"])
                elif "inline_data" in p:
                    d = p["inline_data"]
                    if d["mime_type"] == "application/pdf": txt.append("[PDF text]\n" + _pdf_text(d["data"] if isinstance(d["data"], bytes) else base64.b64decode(d["data"])))
                    else: raise ValueError("Groq backup handles text only")
                elif "function_call" in p:
                    fc = p["function_call"]
                    m.append({"role": "assistant", "content": None, "tool_calls": [{"id": fc.get("id") or fc["name"], "type": "function", "function": {"name": fc["name"], "arguments": _json.dumps(fc.get("args") or {})}}]})
                elif "function_response" in p:
                    fr = p["function_response"]
                    m.append({"role": "tool", "tool_call_id": fr.get("id") or fr["name"], "content": _json.dumps(fr["response"], default=str)[:20000]})
            if txt: m.append({"role": role, "content": "\n".join(txt)})
        return m
    def _post(self, body):
        r = bounded(lambda t: self.http.post(self.base + "/chat/completions", json=body, headers=self.h, timeout=t), 90)
        if r.status_code >= 400: raise RuntimeError(f"Groq HTTP {r.status_code}: {r.text[:300]}")
        j = r.json(); msg = j["choices"][0]["message"]; u = j.get("usage") or {}
        return msg, {"prompt": u.get("prompt_tokens", 0), "output": u.get("completion_tokens", 0), "total": u.get("total_tokens", 0)}
    def generate(self, model, contents, system=None, search=False, json_mode=False):
        if search:
            import makers
            q = " ".join(p.get("text", "") for p in contents[-1]["parts"])[:300]
            res = makers.ddg_search(q, http=self.http)
            contents = contents[:-1] + [{"role": "user", "parts": [{"text": q + "\n\n[Web results]\n" + "\n".join(f"- {r['title']}: {r['snippet']} ({r['url']})" for r in res) + "\nAnswer using these and cite URLs."}]}]
        body = {"model": model, "messages": self._msgs(contents, system)}
        if json_mode: body["response_format"] = {"type": "json_object"}
        msg, usage = self._post(body)
        return msg.get("content") or "(no answer)", usage
    def generate_tools(self, model, contents, system=None, decls=()):
        body = {"model": model, "messages": self._msgs(contents, system), "tools": [{"type": "function", "function": {"name": d["name"], "description": d["description"][:1000], "parameters": d["parameters"]}} for d in decls]}
        msg, usage = self._post(body)
        calls = []
        for tc in msg.get("tool_calls") or []:
            try: args = _json.loads(tc["function"].get("arguments") or "{}")
            except Exception: args = {}
            calls.append({"name": tc["function"]["name"], "args": args, "id": tc.get("id")})
        return ("" if calls else (msg.get("content") or "(no answer)")), usage, calls

class FallbackLLM:
    """Provider chain: the primary uses the configured model; on error each backup is tried with its own default model."""
    def __init__(self, primary, secondary=None, secondary_model=None, more=()):
        self.p = primary
        self.backups = ([(secondary, secondary_model)] if secondary else []) + list(more)
        if any(hasattr(x, "transcribe") for x in [primary] + [b for b, _ in self.backups]): self.transcribe = self._transcribe
    def _try(self, name, model, *a, **k):
        errs = []
        for llm, m in [(self.p, model)] + self.backups:
            if not hasattr(llm, name): continue
            try: return getattr(llm, name)(m, *a, **k)
            except Exception as e: errs.append(str(e)[:200])
        raise RuntimeError("all providers failed: " + " | ".join(errs))
    def generate(self, model, contents, **k): return self._try("generate", model, contents, **k)
    def generate_tools(self, model, contents, **k): return self._try("generate_tools", model, contents, **k)
    def _transcribe(self, data, mime):
        for x in [self.p] + [b for b, _ in self.backups]:
            if hasattr(x, "transcribe"):
                try: return x.transcribe(data, mime)
                except Exception: continue
        raise RuntimeError("no STT available")

GROQ_DEFAULT_MODEL = "llama-3.3-70b-versatile"

def make_llm(env):
    """LLM_PROVIDER=xai|gemini|groq picks the primary (default: xai if XAI_API_KEY, else gemini, else groq).
    Every other configured provider becomes an automatic backup. Returns (llm, primary_default_model, provider)."""
    avail = {}
    if env.get("XAI_API_KEY"): avail["xai"] = (XaiLLM(env["XAI_API_KEY"]), env.get("XAI_MODEL", XAI_DEFAULT_MODEL))
    if env.get("GEMINI_API_KEY"): avail["gemini"] = (GeminiLLM(env["GEMINI_API_KEY"]), env.get("GEMINI_MODEL", "gemini-3.5-flash-lite"))
    if env.get("GROQ_API_KEY"): avail["groq"] = (GroqLLM(env["GROQ_API_KEY"]), env.get("GROQ_MODEL", GROQ_DEFAULT_MODEL))
    if not avail: raise RuntimeError("Set XAI_API_KEY, GEMINI_API_KEY or GROQ_API_KEY in .env")
    want = (env.get("LLM_PROVIDER") or "").lower()
    prov = want if want in avail else next(p for p in ("xai", "gemini", "groq") if p in avail)
    order = [prov] + [p for p in ("gemini", "xai", "groq") if p in avail and p != prov]
    primary, model = avail[prov]
    if len(order) == 1 and prov == "gemini": return primary, model, prov
    return FallbackLLM(primary, more=[avail[p] for p in order[1:]]), model, prov
