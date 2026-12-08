"""Free, read-only data sources the model can call. Every call is cached (TTL) and globally rate-limited per host.
Each result includes 'source' so answers can cite it."""
import time, threading, re, json, urllib.parse, httpx
import kb as KB

UA = {"User-Agent": "KairoAI/1.0 (personal assistant; read-only)"}
_cache, _lock, _host_last = {}, threading.Lock(), {}
HOST_INTERVAL = 1.0

def _get(url, params=None, ttl=600, http=None, kind="json", headers=None):
    key = (url, json.dumps(params, sort_keys=True), kind)
    with _lock:
        hit = _cache.get(key)
        if hit and hit[0] > time.time(): return hit[1]
        h = urllib.parse.urlparse(url).hostname
        d = _host_last.get(h, 0) + HOST_INTERVAL - time.time()
        _host_last[h] = time.time() + max(d, 0)
    if d > 0: time.sleep(d)
    r = (http or httpx).get(url, params=params, headers={**UA, **(headers or {})}, timeout=8, follow_redirects=True)
    if r.status_code == 429: raise RuntimeError(f"{h} is rate-limiting; try again shortly.")
    r.raise_for_status()
    val = r.json() if kind == "json" else r.text
    with _lock:
        _cache[key] = (time.time() + ttl, val)
        if len(_cache) > 2000: [_cache.pop(k) for k in list(_cache)[:500]]
    return val

def wikipedia(topic, lang="en", http=None):
    s = _get(f"https://{lang}.wikipedia.org/w/api.php", {"action": "opensearch", "search": topic, "limit": 1, "format": "json"}, 86400, http)
    if not s[1]: raise ValueError(f"No Wikipedia article for '{topic}'")
    title = s[1][0]
    j = _get(f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(title.replace(" ", "_")), None, 86400, http)
    return {"title": j.get("title"), "summary": j.get("extract"), "source": j.get("content_urls", {}).get("desktop", {}).get("page", f"https://{lang}.wikipedia.org/wiki/{title}")}

def _rss_items(xml, n=10):
    import xml.etree.ElementTree as ET, html as H
    root = ET.fromstring(xml.encode() if isinstance(xml, str) else xml); out = []
    A = "{http://www.w3.org/2005/Atom}"
    for it in (root.iter("item") if root.find(".//item") is not None else root.iter(A + "entry")):
        g = lambda t: (it.findtext(t) or it.findtext(A + t) or "").strip()
        link = g("link") or (it.find(A + "link").get("href") if it.find(A + "link") is not None else "")
        desc = re.sub(r"\s+", " ", H.unescape(re.sub(r"<[^>]+>", " ", g("description") or g("summary") or g("content")))).strip()
        out.append({"title": H.unescape(g("title")), "url": link, "date": g("pubDate") or g("updated") or g("published"), "summary": desc[:300],
                    "publisher": (it.findtext("source") or "")})
        if len(out) >= n: break
    return out

def news(query, n=8, http=None):
    x = _get("https://news.google.com/rss/search", {"q": query, "hl": "en", "gl": "NG", "ceid": "NG:en"}, 900, http, "text")
    items = _rss_items(x, n)
    if not items:   # GDELT fallback
        j = _get("https://api.gdeltproject.org/api/v2/doc/doc", {"query": query, "mode": "artlist", "maxrecords": n, "format": "json", "sort": "datedesc"}, 900, http)
        items = [{"title": a["title"], "url": a["url"], "date": a.get("seendate"), "publisher": a.get("domain"), "summary": ""} for a in j.get("articles", [])]
    return {"query": query, "articles": items, "source": "https://news.google.com", "title": "Google News"}

def rss(url, n=10, http=None):
    r, final = KB.safe_get(url, http)
    return {"feed": final, "items": _rss_items(r.text, n), "source": final}

WMO = {0: "clear", 1: "mainly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "fog", 51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain",
       65: "heavy rain", 71: "light snow", 73: "snow", 75: "heavy snow", 80: "rain showers", 81: "rain showers", 82: "violent showers", 95: "thunderstorm", 96: "thunderstorm, hail", 99: "thunderstorm, hail"}
def weather(place=None, lat=None, lon=None, http=None):
    label = place
    if lat is None:
        g = _get("https://geocoding-api.open-meteo.com/v1/search", {"name": place, "count": 1}, 86400, http)
        if not g.get("results"): raise ValueError(f"Unknown place '{place}'")
        g = g["results"][0]; lat, lon, label = g["latitude"], g["longitude"], f"{g['name']}, {g.get('country', '')}"
    j = _get("https://api.open-meteo.com/v1/forecast", {"latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 4,
             "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,precipitation",
             "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"}, 900, http)
    c, d = j["current"], j["daily"]
    return {"place": label, "now": {"temp_c": c["temperature_2m"], "feels_c": c["apparent_temperature"], "humidity": c["relative_humidity_2m"], "wind_kmh": c["wind_speed_10m"],
            "conditions": WMO.get(c["weather_code"], str(c["weather_code"]))},
            "days": [{"date": d["time"][i], "min_c": d["temperature_2m_min"][i], "max_c": d["temperature_2m_max"][i], "rain_chance": d["precipitation_probability_max"][i],
                      "conditions": WMO.get(d["weather_code"][i], "")} for i in range(len(d["time"]))], "source": "https://open-meteo.com", "title": f"Open-Meteo forecast – {label}"}

def fx(base="USD", to="NGN", amount=1.0, http=None):
    base, to = base.upper()[:3], [t.upper()[:3] for t in (to.split(",") if isinstance(to, str) else to)]
    j = _get(f"https://open.er-api.com/v6/latest/{base}", None, 3600, http)
    if j.get("result") != "success": raise ValueError(f"Unknown currency {base}")
    rates = {t: j["rates"][t] for t in to if t in j["rates"]}
    return {"base": base, "amount": amount, "rates": rates, "converted": {t: round(amount * v, 4) for t, v in rates.items()},
            "updated": j.get("time_last_update_utc"), "source": "https://open.er-api.com", "source_name": "ExchangeRate-API", "note": "official CBN and parallel-market NGN rates may differ"}

COINS = {"btc": "bitcoin", "eth": "ethereum", "sol": "solana", "usdt": "tether", "bnb": "binancecoin", "xrp": "ripple", "doge": "dogecoin", "ada": "cardano", "ton": "the-open-network", "trx": "tron", "usdc": "usd-coin"}
def crypto(coins="bitcoin", vs="usd,ngn", http=None):
    ids = ",".join(COINS.get(c.strip().lower(), c.strip().lower()) for c in coins.split(","))
    j = _get("https://api.coingecko.com/api/v3/simple/price", {"ids": ids, "vs_currencies": vs, "include_24hr_change": "true"}, 120, http)
    if not j: raise ValueError("Coin not found (use CoinGecko ids like bitcoin, ethereum)")
    return {"prices": j, "source": "https://www.coingecko.com", "title": "CoinGecko prices"}

def stock(symbol, http=None):
    """Delayed quote from Yahoo Finance's public chart endpoint (no key). Tickers like AAPL, MTNN.LG (NGX), VOD.L."""
    s = symbol.strip().upper()
    try: j = _get(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(s)}", {"range": "5d", "interval": "1d"}, 300, http, headers={"User-Agent": "Mozilla/5.0"})
    except httpx.HTTPStatusError: raise ValueError(f"No quote for {symbol} (unknown ticker or market not covered)")
    res = (j.get("chart") or {}).get("result")
    if not res: raise ValueError(f"No quote for {symbol}")
    m = res[0]["meta"]; prev = m.get("chartPreviousClose") or m.get("previousClose")
    price = m.get("regularMarketPrice")
    import datetime as _dt
    return {"symbol": m.get("symbol"), "name": m.get("longName") or m.get("shortName"), "price": price, "currency": m.get("currency"), "exchange": m.get("fullExchangeName"),
            "previous_close": prev, "change_pct": round((price - prev) / prev * 100, 2) if price and prev else None,
            "as_of": _dt.datetime.fromtimestamp(m.get("regularMarketTime", 0), _dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "note": "may be delayed", "source": f"https://finance.yahoo.com/quote/{s}"}

def webpage(url, http=None):
    r, final = KB.safe_get(url, http)
    ct = r.headers.get("content-type", "")
    if "html" in ct or "<html" in r.text[:500].lower():
        title, text, _ = KB.html_title_text_links(r.text, final)
    else: title, text = final, KB.extract_bytes(r.content, ct.split(";")[0], final)
    return {"title": title, "text": text[:12000], "truncated": len(text) > 12000, "source": final}

def hackernews(what="top", n=10, http=None):
    if what in ("top", "new", "best", "ask", "show"):
        ids = _get(f"https://hacker-news.firebaseio.com/v0/{what}stories.json", None, 300, http)[:n]
        items = [_get(f"https://hacker-news.firebaseio.com/v0/item/{i}.json", None, 600, http) for i in ids]
        return {"stories": [{"title": i.get("title"), "url": i.get("url") or f"https://news.ycombinator.com/item?id={i['id']}", "points": i.get("score"),
                             "comments": i.get("descendants"), "discussion": f"https://news.ycombinator.com/item?id={i['id']}"} for i in items if i], "source": "https://news.ycombinator.com", "title": "Hacker News"}
    j = _get("https://hn.algolia.com/api/v1/search", {"query": what, "hitsPerPage": n}, 600, http)
    return {"stories": [{"title": h.get("title"), "url": h.get("url"), "points": h.get("points"), "comments": h.get("num_comments"),
                         "discussion": f"https://news.ycombinator.com/item?id={h['objectID']}"} for h in j["hits"]], "source": "https://hn.algolia.com", "title": "Hacker News search"}

def github_repo(repo, http=None):
    m = re.search(r"(?:github\.com/)?([\w.-]+/[\w.-]+)", repo)
    if not m: raise ValueError("Use owner/repo")
    full = m.group(1).removesuffix(".git")
    j = _get(f"https://api.github.com/repos/{full}", None, 1800, http, headers={"Accept": "application/vnd.github+json"})
    try: readme = _get(f"https://api.github.com/repos/{full}/readme", None, 1800, http, "text", headers={"Accept": "application/vnd.github.raw"})[:8000]
    except Exception: readme = ""
    return {"repo": full, "description": j.get("description"), "stars": j.get("stargazers_count"), "forks": j.get("forks_count"), "language": j.get("language"),
            "license": (j.get("license") or {}).get("spdx_id"), "updated": j.get("pushed_at"), "open_issues": j.get("open_issues_count"),
            "readme": readme, "source": j.get("html_url", f"https://github.com/{full}")}

S = lambda d: {"type": "string", "description": d}
def obj(props, req): return {"type": "object", "properties": props, "required": req}
SPECS = {
    "wikipedia": ("Wikipedia summary of a topic/person/place.", obj({"topic": S("topic"), "lang": S("language code, default en")}, ["topic"]), lambda a, h: wikipedia(a["topic"], a.get("lang", "en"), h)),
    "news": ("Latest news headlines on a topic (Google News, Nigeria edition; GDELT fallback).", obj({"query": S("topic")}, ["query"]), lambda a, h: news(a["query"], http=h)),
    "weather": ("Current weather and 4-day forecast (Open-Meteo).", obj({"place": S("city or town")}, ["place"]), lambda a, h: weather(a["place"], http=h)),
    "exchange_rate": ("Currency exchange rates incl. NGN (open.er-api.com).", obj({"base": S("base currency, e.g. USD"), "to": S("comma list, e.g. NGN,EUR"), "amount": {"type": "number", "description": "amount"}}, ["base", "to"]),
                      lambda a, h: fx(a["base"], a["to"], float(a.get("amount") or 1), h)),
    "crypto_price": ("Crypto prices (CoinGecko) in USD and NGN by default.", obj({"coins": S("comma list: bitcoin,eth,sol…"), "vs": S("comma list of currencies, default usd,ngn")}, ["coins"]),
                     lambda a, h: crypto(a["coins"], a.get("vs") or "usd,ngn", h)),
    "stock_quote": ("Delayed stock quote (Yahoo Finance public data). Tickers like AAPL, TSLA, VOD.L. Nigerian Exchange (NGX) stocks are not covered – use web search for those.", obj({"symbol": S("ticker")}, ["symbol"]), lambda a, h: stock(a["symbol"], h)),
    "read_webpage": ("Fetch a public web page and return its main text (readability-style).", obj({"url": S("https URL")}, ["url"]), lambda a, h: webpage(a["url"], h)),
    "rss_feed": ("Read items from an RSS/Atom feed URL.", obj({"url": S("feed URL")}, ["url"]), lambda a, h: rss(a["url"], http=h)),
    "hacker_news": ("Hacker News: 'top', 'new', 'best', 'ask', 'show', or a search query.", obj({"what": S("top|new|best|ask|show or search words")}, ["what"]), lambda a, h: hackernews(a.get("what", "top"), http=h)),
    "github_repo": ("Public GitHub repo info + README.", obj({"repo": S("owner/repo or URL")}, ["repo"]), lambda a, h: github_repo(a["repo"], h)),
}
