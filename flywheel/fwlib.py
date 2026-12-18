"""Shared helpers for the per-domain parser flywheel experiment (25 Oct 2026).

Paths, polite HTTP (direct first, Scrape.do only when blocked, credits counted against a hard cap), the writer call
(an AI model behind any OpenAI-compatible server: WRITER_BASE_URL, WRITER_MODEL, WRITER_API_KEY optional) with a
usage/$ ledger, page loading. Secrets are read from the environment or this repo's .env and never printed.
"""
import base64
import gzip
import hashlib
import json
import os
import re
import sys
import threading
import time
import types
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)  # scrape-ai
AI = os.path.join(ROOT, "ai")
BENCH = os.path.join(ROOT, "bench")
for p in (AI, BENCH):
    if p not in sys.path:
        sys.path.insert(0, p)
RUN = os.environ.get("SCRAPE_AI_RUN") or os.path.join(ROOT, "data", "run")   # the run folder (SCRAPE_AI_RUN), else <repo>/data/run (git-ignored)
DATA = os.path.join(RUN, "flywheel")
HTML_DIR = os.path.join(DATA, "html")
SHOTS = os.path.join(DATA, "shots")
OUT = os.path.join(HERE, "data")  # small results (specs, labels, verdicts, ledgers)
os.makedirs(OUT, exist_ok=True)
os.makedirs(HTML_DIR, exist_ok=True)
os.makedirs(SHOTS, exist_ok=True)

ENV = os.path.join(ROOT, ".env")   # this repo's .env (the environment wins, _env_key)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0 Safari/537.36"
CREDIT_CAP = 1000
CREDIT_LEDGER = os.path.join(OUT, "credits.jsonl")
WRITER_LEDGER = os.path.join(OUT, "writer_ledger.jsonl")
WRITER_CAP_USD = 15.0
BASE_URL = (os.environ.get("WRITER_BASE_URL") or "http://127.0.0.1:11434/v1").rstrip("/")  # OpenAI-compatible
MODEL = os.environ.get("WRITER_MODEL") or "qwen3.5-27b"
_PIN, _POUT = float(os.environ.get("WRITER_PRICE_IN") or 0), float(os.environ.get("WRITER_PRICE_OUT") or 0)
PRICES = (_PIN, _POUT, _PIN, _PIN)  # $/M: input, output, cache write, cache read (default 0: your own hardware)

_lock = threading.Lock()


def _env_key(name):
    v = os.environ.get(name)
    if v:
        return v
    try:
        text = open(ENV, encoding="utf-8").read()
    except FileNotFoundError:
        return None
    val = None
    for line in text.splitlines():
        m = re.match(r"^[ \t]*(?:export[ \t]+)?" + re.escape(name) + r"[ \t]*=[ \t]*(.*?)[ \t]*$", line.rstrip("\r"))
        if m:
            v = m.group(1)
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            val = v or None
    return val


def redact(s):
    s = str(s)
    for k in ("SCRAPE_DO_TOKEN", "WRITER_API_KEY"):
        v = _env_key(k)
        if v and len(v) >= 8:
            s = s.replace(v, "<secret>")
    return re.sub(r"(token=)[^&\s\"']+", r"\1<secret>", s)


# ---------------------------------------------------------------- credits

def credits_used():
    tot = 0
    try:
        for l in open(CREDIT_LEDGER, encoding="utf-8"):
            tot += json.loads(l).get("credits", 0)
    except FileNotFoundError:
        pass
    return tot


def _log_credit(url, status, credits):
    with _lock:
        with open(CREDIT_LEDGER, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.time(), "url": url, "status": status, "credits": credits}) + "\n")


BLOCK_RX = re.compile(r"cf-chl|challenge-platform|Just a moment\.\.\.|captcha-delivery|px-captcha|Attention Required|"
                      r"Access Denied</title>|<title>403|perimeterx|_Incapsula_Resource|distil_r_captcha", re.I)


def blocked(status, body):
    if status in (401, 403, 405, 429, 503) or (520 <= status <= 530):
        return True
    if status == 200 and body and len(body) < 60000 and BLOCK_RX.search(body[:60000].decode("utf-8", "replace")):
        return True
    return False


def direct(url, timeout=25):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,*/*",
                                                   "Accept-Language": "en-US,en;q=0.8"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), r.geturl()
    except urllib.error.HTTPError as e:
        try:
            body = e.read()
        except Exception:
            body = b""
        return e.code, body, url
    except Exception as e:
        return 0, str(e).encode()[:200], url


def via_scrapedo(url, timeout=70):
    with _lock:
        if credits_used() + 1 > CREDIT_CAP:
            return -1, b"credit cap", url
    tok = _env_key("SCRAPE_DO_TOKEN")
    api = "https://api.scrape.do/?" + urllib.parse.urlencode({"token": tok, "url": url})
    try:
        with urllib.request.urlopen(api, timeout=timeout) as r:
            cost = int(r.headers.get("Scrape.do-Request-Cost") or r.headers.get("scrape.do-request-cost") or 1)
            body = r.read()
            _log_credit(url, r.status, cost)
            return r.status, body, url
    except urllib.error.HTTPError as e:
        _log_credit(url, e.code, 1)
        return e.code, b"", url
    except Exception as e:
        return 0, redact(e).encode()[:200], url


def get(url, allow_scrapedo=True, timeout=25):
    """-> (status, bytes, via) direct first; Scrape.do when the direct answer looks blocked."""
    st, body, _ = direct(url, timeout)
    if st == 200 and not blocked(st, body):
        return st, body, "direct"
    if st == 404 or st == 410:
        return st, body, "direct"
    if allow_scrapedo and (blocked(st, body) or st == 0):
        st2, body2, _ = via_scrapedo(url)
        return st2, body2, "scrapedo"
    return st, body, "direct"


def page_file(url):
    return hashlib.sha1(url.encode()).hexdigest() + ".html.gz"


def save_html(host, url, body):
    d = os.path.join(HTML_DIR, host)
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, page_file(url))
    with gzip.open(p, "wb") as f:
        f.write(body)
    return p


def load_html(path):
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
        return f.read()


def host_of(url):
    return (urllib.parse.urlparse(url).hostname or "").removeprefix("www.")


# ---------------------------------------------------------------- the writer model (any OpenAI-compatible server)

JSON_RULE = ("\n\nAnswer with one JSON object only, no prose and no code fence, matching this JSON schema exactly "
             "(every property present; null where it has no value):\n")


def _post(body, timeout=900.0, retries=3):
    """POST {BASE_URL}/chat/completions -> the answer (dict). WRITER_API_KEY, when set, goes in the Authorization
    header; 408 / 429 / 5xx and connection errors are retried."""
    key = _env_key("WRITER_API_KEY")
    headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})}
    data = json.dumps(body).encode("utf-8")
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(BASE_URL + "/chat/completions", data=data, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if attempt < retries and (e.code in (408, 429) or e.code >= 500):
                time.sleep(2 ** (attempt + 1))
                continue
            raise RuntimeError(redact(f"writer HTTP {e.code}: {e.read()[:300].decode('utf-8', 'replace')}")) from None
        except OSError as e:
            if attempt < retries:
                time.sleep(2 ** (attempt + 1))
                continue
            raise RuntimeError(redact(f"writer connection error: {type(e).__name__}: {e}")) from None


def _chat_content(role, content):
    """One message's blocks (dicts or objects: text, base64 image) -> chat/completions content."""
    if isinstance(content, str):
        return content
    parts = []
    for b in content:
        get = b.get if isinstance(b, dict) else (lambda k, b=b: getattr(b, k, None))
        if get("type") == "text":
            parts.append({"type": "text", "text": get("text") or ""})
        elif get("type") == "image":
            src = get("source") or {}
            url = f"data:{src.get('media_type', 'image/png')};base64,{src.get('data', '')}"
            parts.append({"type": "image_url", "image_url": {"url": url}})
    return "".join(p["text"] for p in parts if p["type"] == "text") if role == "assistant" else parts


def _json_text(text):
    """The JSON object in a model's answer (a code fence or words around it dropped)."""
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        t = t.rsplit("```", 1)[0]
    i, j = t.find("{"), t.rfind("}")
    return t[i:j + 1] if i >= 0 and j > i else t


def writer_spent():
    tot = 0.0
    try:
        for l in open(WRITER_LEDGER, encoding="utf-8"):
            tot += json.loads(l).get("cost_usd", 0)
    except FileNotFoundError:
        pass
    return tot


def _cost(usage):
    tin = getattr(usage, "input_tokens", 0) or 0
    tout = getattr(usage, "output_tokens", 0) or 0
    cw = getattr(usage, "cache_creation_input_tokens", 0) or 0
    cr = getattr(usage, "cache_read_input_tokens", 0) or 0
    return {"tokens_in": tin, "tokens_out": tout, "cache_write": cw, "cache_read": cr,
            "cost_usd": round((tin * PRICES[0] + tout * PRICES[1] + cw * PRICES[2] + cr * PRICES[3]) / 1e6, 5)}


def writer(system, content, schema, step, shop, max_tokens=48000, messages=None):
    """One structured-output call to the writer model. -> (data, usage, msg). Logs usage and $ to the ledger. Refuses
    past the $ cap. msg.content can go back into `messages` as an assistant turn."""
    if writer_spent() >= WRITER_CAP_USD - 0.25:
        raise RuntimeError(f"writer budget reached ({writer_spent():.2f} USD)")
    chat = [{"role": "system", "content": system + JSON_RULE + json.dumps(schema)}]
    chat += [{"role": m["role"], "content": _chat_content(m["role"], m["content"])}
             for m in messages or [{"role": "user", "content": content}]]
    body = {"model": MODEL, "max_tokens": max_tokens, "messages": chat,
            "response_format": {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema}}}
    t0 = time.time()
    r = _post(body)
    ch = (r.get("choices") or [{}])[0]
    u = r.get("usage") or {}
    cached = int((u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
    msg = types.SimpleNamespace(
        model=r.get("model") or MODEL,
        content=[types.SimpleNamespace(type="text", text=(ch.get("message") or {}).get("content") or "")],
        stop_reason={"length": "max_tokens", "content_filter": "refusal"}.get(ch.get("finish_reason"), "end_turn"),
        usage=types.SimpleNamespace(input_tokens=max(0, int(u.get("prompt_tokens") or 0) - cached),
                                    output_tokens=int(u.get("completion_tokens") or 0),
                                    cache_creation_input_tokens=0, cache_read_input_tokens=cached))
    usage = _cost(msg.usage)
    rec = {"ts": time.time(), "shop": shop, "step": step, "model": msg.model, "stop": msg.stop_reason,
           "secs": round(time.time() - t0, 1), **usage}
    with _lock:
        with open(WRITER_LEDGER, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    if msg.stop_reason == "refusal":
        raise RuntimeError("refusal")
    if msg.stop_reason == "max_tokens":
        raise RuntimeError("max_tokens")
    text = next((b.text for b in msg.content if b.type == "text"), "")
    return json.loads(_json_text(text)), usage, msg


def image_blocks(tiles):
    return [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(t).decode()}}
            for t in tiles]


def jdump(obj, path):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, default=str)


def jload(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


# ---------------------------------------------------------------- decimal-comma fix (experiment only)

def comma_forms(x):
    x = float(x)
    two = f"{x:,.2f}"
    forms = {two.replace(",", "X").replace(".", ",").replace("X", "."), two.replace(",", " ").replace(".", ","),
             two.replace(",", " ").replace(".", ","), f"{x:.2f}".replace(".", ",")}
    if x.is_integer():
        i = int(x)
        forms |= {f"{i:,}".replace(",", "."), f"{i:,}".replace(",", " "), f"{i:,}".replace(",", " ")}
    return [f for f in forms if f]


def patch_visible():
    """eval.visible() reads 14.95 / 1,299.00 but not 14,95 / 1.299,00 / 1 290: accept those too (in this process
    only; the repo's files are not changed)."""
    import eval as ev
    import common
    import multilabel
    orig = ev.visible

    def visible(truth, text):
        if orig(truth, text):
            return True
        if isinstance(truth, (int, float)) and not isinstance(truth, bool) or re.fullmatch(r"-?\d+(\.\d+)?", str(truth)):
            t = text.lower()
            return any(re.search(r"(?<![\d.,])" + re.escape(f) + r"(?![\d])", t) for f in comma_forms(float(truth)))
        return False
    ev.visible = visible
    common.visible = visible
    multilabel.visible = visible
