"""Free image generation for KairoAI.
Order: Gemini image models (only if the key has image quota) → xAI Grok image (only if XAI_API_KEY has credits)
→ Pollinations.ai free classic API (no key; best effort; one image per ~45 s per server IP; small logo)."""
import io, os, re, time, base64, threading, urllib.parse
import httpx

UNSAFE = [
    (re.compile(r"\b(child|children|kid|kids|minor|minors|underage|under[- ]?age|teen|teens|teenage|preteen|loli|shota|schoolgirl|schoolboy|little (girl|boy)|baby|toddler|\d{1,2}\s*(yo|y/o|years? old))\b", re.I),
     re.compile(r"\b(nude|naked|nsfw|sex|sexual|sexy|porn|erotic|lingerie|topless|undress|explicit|genital|breasts?|seductive|fetish)\b", re.I),
     "I can't create sexual or suggestive images involving minors."),
]
REAL_PERSON_SEX = re.compile(r"\b(nude|naked|nsfw|sex|sexual|porn|erotic|topless|undress(ed|ing)?|explicit|deepfake)\b", re.I)
CELEB_HINT = re.compile(r"\b(of|showing|featuring)\s+([A-Z][a-z]+\s+[A-Z][a-z]+)|\b(celebrity|celeb|president|actress|actor|singer|influencer|my (ex|girlfriend|boyfriend|wife|husband|classmate|colleague|neighbou?r))\b")
REAL_ROLE = re.compile(r"\b(my (ex|girlfriend|boyfriend|wife|husband|crush|classmate|colleague|boss|neighbou?r|teacher)|(real|actual) (person|celebrity)|celebrity|president|prime minister|senator|governor)\b", re.I)
STYLE_WORDS = re.compile(r"\b(cartoon|anime|manga|illustration|illustrated|painting|painted|oil paint|watercolou?r|sketch|drawing|line art|3d render|cgi|pixel art|vector|logo|icon|comic|clip ?art|low ?poly|claymation|digital art|concept art|minimalist poster|emoji)\b", re.I)
PHOTO = "Photorealistic photograph, natural lighting, real camera look (full-frame DSLR, 50mm lens, shallow depth of field), true-to-life colours, fine realistic textures, no illustration or CGI look. Subject: "
def styled(prompt):
    """Default to photorealistic unless the user asked for another style."""
    return prompt if STYLE_WORDS.search(prompt) else PHOTO + prompt
GENERAL_SEX = re.compile(r"\b(porn|pornographic|explicit|sex|sexual|sexy|hardcore|genitals?|nude|nudity|naked|topless|nsfw|erotic|lingerie|seductive|undress(ed|ing)?|strip(per|ping)?|fetish|onlyfans)\b", re.I)

def check_prompt(prompt):
    """Returns a refusal string, or None if the prompt is OK."""
    p = prompt or ""
    for a, b, msg in UNSAFE:
        if a.search(p) and b.search(p): return msg
    if re.search(r"\b(deep ?fakes?|face ?swap|swap (his|her|their|my) face)\b", p, re.I): return "I can't create deepfakes of real people."
    if REAL_ROLE.search(p): return "I can't create realistic images of real, identifiable people (that would be a deepfake). I can make a fictional person instead."
    if REAL_PERSON_SEX.search(p) and CELEB_HINT.search(p):
        return "I can't create sexual or nude images of real people (deepfakes)."
    if GENERAL_SEX.search(p): return "I can't create sexual or nude images."
    return None

_lock = threading.Lock()
_state = {"poll_next": 0.0, "gemini_off_until": 0.0, "xai_off_until": 0.0}
POLL_GAP = 46   # free Pollinations allows ~1 image / 45 s per IP

def _to_png(data):
    from PIL import Image
    im = Image.open(io.BytesIO(data)); im.load()
    out = io.BytesIO(); im.convert("RGB").save(out, "PNG", optimize=True); return out.getvalue()

ASPECT = {"portrait": "9:16", "landscape": "16:9", "square": "1:1"}
def _gemini(prompt, key, http, size="square"):
    ar = ASPECT.get(size, "1:1"); errs = []
    for m in ("imagen-4.0-ultra-generate-001", "imagen-4.0-generate-001"):   # most photoreal; needs a billing-enabled key
        r = http.post(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:predict", headers={"x-goog-api-key": key},
                      json={"instances": [{"prompt": prompt}], "parameters": {"sampleCount": 1, "aspectRatio": ar, "personGeneration": "allow_adult"}}, timeout=90)
        if r.status_code == 200:
            for p in r.json().get("predictions", []):
                if p.get("bytesBase64Encoded"): return base64.b64decode(p["bytesBase64Encoded"]), "Imagen 4 (" + m + ")"
        errs.append(f"{m}:{r.status_code}")
    for m in ("gemini-3-pro-image", "gemini-3.1-flash-image", "gemini-2.5-flash-image"):
        r = http.post(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent", headers={"x-goog-api-key": key},
                      json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": ar}}}, timeout=90)
        if r.status_code != 200: errs.append(f"{m}:{r.status_code}"); continue
        for p in r.json().get("candidates", [{}])[0].get("content", {}).get("parts", []):
            d = p.get("inlineData") or p.get("inline_data")
            if d and d.get("data"): return base64.b64decode(d["data"]), "Gemini (" + m + ")"
    raise RuntimeError("gemini image unavailable: " + ", ".join(errs))

def _xai(prompt, key, http):
    r = http.post("https://api.x.ai/v1/images/generations", headers={"Authorization": f"Bearer {key}"},
                  json={"model": "grok-imagine-image", "prompt": prompt, "n": 1, "response_format": "b64_json"}, timeout=60)
    if r.status_code != 200: raise RuntimeError(f"xAI image HTTP {r.status_code}")
    return base64.b64decode(r.json()["data"][0]["b64_json"]), "Grok Imagine (xAI)"

def _pollinations(prompt, http, width=1024, height=1024, wait_max=50):
    with _lock:
        wait = _state["poll_next"] - time.time()
        if wait > wait_max: raise RuntimeError(f"busy:{int(wait)}")
        _state["poll_next"] = max(time.time(), _state["poll_next"]) + POLL_GAP
    if wait > 0: time.sleep(wait)
    seed = int(time.time()) % 1000000
    url = "https://image.pollinations.ai/prompt/" + urllib.parse.quote(prompt[:900]) + f"?width={width}&height={height}&seed={seed}&model=flux&enhance=false&safe=true&nologo=true"
    t0 = time.time()
    r = http.get(url, timeout=60, follow_redirects=True)
    if r.status_code >= 500 and time.time() - t0 < 25:   # transient; one quick retry with the default model
        r = http.get(url.replace("&model=flux", ""), timeout=50, follow_redirects=True)
    if r.status_code == 402:
        ra = int(r.headers.get("retry-after", "45") or 45)
        with _lock: _state["poll_next"] = time.time() + ra
        raise RuntimeError(f"busy:{ra}")
    if r.status_code != 200 or not r.headers.get("content-type", "").startswith("image/"):
        raise RuntimeError(f"Pollinations HTTP {r.status_code}")
    return r.content, "Pollinations.ai (free)"

def generate(prompt, http=None, env=None, size="square"):
    """Returns (png_bytes, provider_name). Raises RuntimeError('busy:N') when the free slot is taken."""
    env = env if env is not None else os.environ
    http = http or httpx.Client()
    w, h = {"portrait": (768, 1344), "landscape": (1344, 768)}.get(size, (1024, 1024))
    now = time.time(); errs = []
    prompt = styled(prompt)
    gk = env.get("IMAGE_GEMINI_API_KEY") or env.get("GEMINI_API_KEY")
    if gk and (now > _state["gemini_off_until"] or gk != _state.get("gkey")):
        _state["gkey"] = gk
        try: d, who = _gemini(prompt, gk, http, size); return _to_png(d), who
        except Exception as e: errs.append(str(e)); _state["gemini_off_until"] = now + 900
    if env.get("XAI_API_KEY") and now > _state["xai_off_until"]:
        try: d, who = _xai(prompt, env["XAI_API_KEY"], http); return _to_png(d), who
        except Exception as e: errs.append(str(e)); _state["xai_off_until"] = now + 3600
    d, who = _pollinations(prompt, http, w, h)
    return _to_png(d), who
