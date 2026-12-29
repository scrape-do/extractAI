"""The parser writer's AI providers, selected in the config (llm.provider):

  local      the default: plain HTTP (httpx), any OpenAI-compatible server (Ollama, vLLM, LM Studio),
             POST {base_url}/chat/completions (default model qwen3.5-27b at http://127.0.0.1:11434/v1, no key)
  openai     plain HTTP (httpx): the Responses API, POST /v1/responses, json_schema output
  google     plain HTTP (httpx): Gemini generateContent, responseJsonSchema output

minimal/core/writer.py calls PROVIDER(kw, page_type=, phase=) where kw is its request (system blocks, messages of text
and image blocks, output_config.format.schema); install() sets that hook to writer(cfg). The key comes
from playground/data/keys.json (never from our .env); it is sent to the chosen provider only, never logged, and every
error text is scrubbed of it. Request shapes and prices: the providers' docs, December 2026 (skills/parser-writer/SKILL.md).
"""
import base64
import json
import time
from types import SimpleNamespace

import httpx

from . import state

# $ per million tokens (input, output); cached input is not modelled (local: your own hardware, no price)
PRICES = {
    "openai": {"gpt-6.3-astra": (8.00, 40.00), "gpt-6.2-sol": (2.00, 10.00), "gpt-6-luna": (0.10, 0.50)},
    "google": {"gemini-4-carbon": (4.00, 20.00), "gemini-4-hydrogen": (1.50, 7.50), "gemini-3.8-flash": (0.75, 3.75),
               "gemini-3.1-flash-lite": (0.25, 1.50)},
}
OPENAI_URL = "https://api.openai.com/v1"
GOOGLE_URL = "https://generativelanguage.googleapis.com/v1beta"
TIMEOUT = httpx.Timeout(900.0, connect=20.0)


class ProviderError(RuntimeError):
    pass


def _price(provider, model, tin, tout):
    table = PRICES.get(provider) or {}
    p = table.get(model) or next((v for k, v in table.items() if model and model.startswith(k)), None)
    if not p:
        return 0.0
    return round((tin * p[0] + tout * p[1]) / 1e6, 5)


def _usage(provider, model, tin, tout, cache_read=0):
    return {"tokens_in": int(tin or 0), "tokens_out": int(tout or 0), "cache_write": 0, "cache_read": int(cache_read or 0),
            "cost_usd": _price(provider, model, int(tin or 0), int(tout or 0))}


def _msg(model, text, stop):
    return SimpleNamespace(model=model, stop_reason=stop, content=[SimpleNamespace(type="text", text=text)])


# ---------------------------------------------------------------- the writer's request -> neutral parts

def _text_of_system(kw):
    sysb = kw.get("system")
    if isinstance(sysb, str):
        return sysb
    return "\n\n".join(b.get("text", "") for b in sysb or [] if isinstance(b, dict))


def _blocks(content):
    """-> [("text", str) | ("image", media_type, b64)] for one message's content (dicts or SDK/namespace objects)."""
    if isinstance(content, str):
        return [("text", content)]
    out = []
    for b in content or []:
        t = b.get("type") if isinstance(b, dict) else getattr(b, "type", None)
        if t == "text":
            out.append(("text", b.get("text") if isinstance(b, dict) else b.text))
        elif t == "image":
            src = b.get("source") if isinstance(b, dict) else getattr(b, "source", None)
            src = src if isinstance(src, dict) else vars(src) if src is not None else {}
            if src.get("type") == "base64":
                out.append(("image", src.get("media_type") or "image/png", src.get("data")))
        # thinking / redacted blocks of an earlier answer carry no output: dropped
    return out


def _neutral(kw, max_images=None):
    """(system text, [(role, parts)]) with at most max_images images, the latest kept (older ones become a note)."""
    msgs = [(m["role"], _blocks(m["content"])) for m in kw["messages"]]
    if max_images is not None:
        seen = 0
        for i in range(len(msgs) - 1, -1, -1):
            role, parts = msgs[i]
            new = []
            for p in reversed(parts):
                if p[0] == "image":
                    seen += 1
                    if seen > max_images:
                        new.append(("text", "[screenshot omitted: this model takes at most "
                                            f"{max_images} images per request]"))
                        continue
                new.append(p)
            msgs[i] = (role, list(reversed(new)))
    return _text_of_system(kw), msgs


def _schema(kw):
    fmt = ((kw.get("output_config") or {}).get("format") or {})
    return fmt.get("schema")


JSON_RULE = ("\n\nAnswer with one JSON object only, no prose and no code fence, matching this JSON schema exactly "
             "(every property present; null where it has no value):\n")


def _parse_json_text(text):
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        t = t.rsplit("```", 1)[0]
    i, j = t.find("{"), t.rfind("}")
    return t[i:j + 1] if i >= 0 and j > i else t


# ---------------------------------------------------------------- the three providers

def _openai(kw, cfg, key):
    model = cfg["llm"]["models"].get("openai") or "gpt-6.3-astra"
    system, msgs = _neutral(kw)
    inp = [{"role": "developer", "content": [{"type": "input_text", "text": system}]}]
    for role, parts in msgs:
        if role == "assistant":
            inp.append({"role": "assistant", "content": [{"type": "output_text", "text": "".join(
                p[1] for p in parts if p[0] == "text")}]})
            continue
        c = []
        for p in parts:
            if p[0] == "text":
                c.append({"type": "input_text", "text": p[1]})
            else:
                c.append({"type": "input_image", "image_url": f"data:{p[1]};base64,{p[2]}"})
        inp.append({"role": "user", "content": c})
    body = {"model": model, "input": inp, "max_output_tokens": int(cfg["llm"].get("max_output_tokens") or 32000),
            "reasoning": {"effort": _effort(cfg)}, "store": False,
            "text": {"format": {"type": "json_schema", "name": "parser_spec", "schema": _schema(kw), "strict": True}}}
    r = _post(f"{OPENAI_URL}/responses", body, {"Authorization": f"Bearer {key}"}, "OpenAI")
    text = "".join(c.get("text", "") for o in r.get("output", []) if o.get("type") == "message"
                   for c in o.get("content", []) if c.get("type") == "output_text")
    stop = "max_tokens" if (r.get("status") == "incomplete" and
                            (r.get("incomplete_details") or {}).get("reason") == "max_output_tokens") else "end_turn"
    if any(c.get("type") == "refusal" for o in r.get("output", []) for c in o.get("content", []) or []):
        stop = "refusal"
    u = r.get("usage") or {}
    cached = (u.get("input_tokens_details") or {}).get("cached_tokens", 0)
    return _msg(r.get("model") or model, text, stop), _usage("openai", model, u.get("input_tokens"),
                                                             u.get("output_tokens"), cached)


def _google(kw, cfg, key):
    model = cfg["llm"]["models"].get("google") or "gemini-4-carbon"
    system, msgs = _neutral(kw)
    contents = []
    for role, parts in msgs:
        ps = [{"text": p[1]} if p[0] == "text" else {"inline_data": {"mime_type": p[1], "data": p[2]}} for p in parts]
        contents.append({"role": "model" if role == "assistant" else "user", "parts": ps})
    gen = {"maxOutputTokens": int(cfg["llm"].get("max_output_tokens") or 32000),
           "responseMimeType": "application/json", "responseJsonSchema": _schema(kw)}
    if model.startswith("gemini-4"):
        gen["thinkingConfig"] = {"thinkingLevel": {"xhigh": "high", "max": "high"}.get(_effort(cfg), _effort(cfg))}
    body = {"contents": contents, "systemInstruction": {"parts": [{"text": system}]}, "generationConfig": gen}
    r = _post(f"{GOOGLE_URL}/models/{model}:generateContent", body, {"x-goog-api-key": key}, "Google")
    cand = (r.get("candidates") or [{}])[0]
    text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", []) if not p.get("thought"))
    fr = cand.get("finishReason")
    stop = "max_tokens" if fr == "MAX_TOKENS" else "refusal" if fr in ("SAFETY", "PROHIBITED_CONTENT") else "end_turn"
    u = r.get("usageMetadata") or {}
    tout = (u.get("candidatesTokenCount") or 0) + (u.get("thoughtsTokenCount") or 0)
    return _msg(r.get("modelVersion") or model, text, stop), _usage("google", model, u.get("promptTokenCount"), tout,
                                                                   u.get("cachedContentTokenCount"))


def _local(kw, cfg, key, post=None):
    """post: another transport for the same request body (public mode's remote writer, core/remote_laya.py);
    None = the HTTP POST below, as always."""
    llm = cfg["llm"]
    model = llm["models"].get("local") or "qwen3.5-27b"
    base = (llm.get("base_url") or "http://127.0.0.1:11434/v1").rstrip("/")
    system, msgs = _neutral(kw, max_images=int(llm.get("max_images", 2)))
    if len(msgs) > 3:  # a small context: the samples turn, the last answer and the latest turn are what the model needs
        dropped = len(msgs) - 3
        role, parts = msgs[-1]
        note = ("text", f"[{dropped} earlier turns of this job were left out to fit the model's context; your last "
                        "spec is the answer above]")
        msgs = [msgs[0], msgs[-2], (role, [note] + parts)]
    schema = _schema(kw)
    out = [{"role": "system", "content": system + JSON_RULE + json.dumps(schema)}]
    for role, parts in msgs:
        if role == "assistant":
            out.append({"role": "assistant", "content": "".join(p[1] for p in parts if p[0] == "text")})
            continue
        c = [{"type": "text", "text": p[1]} if p[0] == "text" else
             {"type": "image_url", "image_url": {"url": f"data:{p[1]};base64,{p[2]}"}} for p in parts]
        out.append({"role": "user", "content": c})
    body = {"model": model, "messages": out, "max_tokens": int(llm.get("max_output_tokens") or 32000),
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": "parser_spec", "schema": schema, "strict": True}}}
    if not llm.get("local_thinking", False):
        body["chat_template_kwargs"] = {"enable_thinking": False}  # Qwen3-family templates; others ignore it
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    r = (post or _post)(f"{base}/chat/completions", body, headers, "local model")
    ch = (r.get("choices") or [{}])[0]
    text = ((ch.get("message") or {}).get("content")) or ""
    stop = "max_tokens" if ch.get("finish_reason") == "length" else "end_turn"
    u = r.get("usage") or {}
    return _msg(r.get("model") or model, _parse_json_text(text), stop), _usage("local", model, u.get("prompt_tokens"),
                                                                              u.get("completion_tokens"))


def _effort(cfg):
    e = (cfg["llm"].get("effort") or "high").lower()
    return e if e in ("low", "medium", "high", "xhigh", "max") else "high"


def _post(url, body, headers, who):
    try:
        with httpx.Client(timeout=TIMEOUT) as c:
            r = c.post(url, json=body, headers={"Content-Type": "application/json", **headers})
    except httpx.HTTPError as e:
        raise ProviderError(state.scrub(f"{who}: connection failed ({type(e).__name__}: {e})")[:400]) from None
    if r.status_code >= 400:
        raise ProviderError(state.scrub(f"{who} {r.status_code}: {r.text[:300]}"))
    try:
        return r.json()
    except ValueError:
        raise ProviderError(f"{who}: the answer is not JSON") from None


CALLS = {"openai": _openai, "google": _google, "local": _local}


def writer(cfg, on_call=None):
    """-> the PROVIDER callable for minimal's writer, bound to this config and the stored key."""
    provider = cfg["llm"]["provider"]
    fn = CALLS[provider]

    def call(kw, page_type=None, phase=None):
        key = state.read_key(provider)
        if not key and provider != "local":
            raise ProviderError(f"no {provider} key stored: paste one in the settings (POST /pg/keys)")
        t0 = time.time()
        msg, usage = fn(kw, cfg, key)
        if on_call:
            on_call(provider, msg, usage, phase, round(time.time() - t0, 1))
        return msg, usage
    return call


def install(cfg, on_call=None):
    """Make minimal's writer use the configured provider (never minimal's .env key)."""
    from mcore import writer as mwriter  # minimal's writer module; writer() above is the hook it gets
    mwriter.PROVIDER = writer(cfg, on_call)
    mwriter.secret = lambda name: None  # belt and braces: the playground never reads our .env keys
    return mwriter.PROVIDER


# ---------------------------------------------------------------- the test button

def test(provider, cfg, model=None, base_url=None):
    """One free call (the provider's model list). -> {ok, provider, model, latency_ms, error, model_listed}"""
    model = model or cfg["llm"]["models"].get(provider)
    key = state.read_key(provider)
    out = {"ok": False, "provider": provider, "model": model, "latency_ms": None, "error": None, "model_listed": None,
           "simulated": False}
    if not key and provider != "local":
        out["error"] = f"no {provider} key stored (POST /pg/keys)"
        return out
    if provider == "openai":
        url, headers = f"{OPENAI_URL}/models", {"Authorization": f"Bearer {key}"}
    elif provider == "google":
        url, headers = f"{GOOGLE_URL}/models?pageSize=1000", {"x-goog-api-key": key}
    else:
        base = (base_url or cfg["llm"].get("base_url") or "").rstrip("/")
        if not base.startswith(("http://", "https://")):
            out["error"] = "set llm.base_url (http://...)"
            return out
        url, headers = f"{base}/models", ({"Authorization": f"Bearer {key}"} if key else {})
    t0 = time.time()
    try:
        with httpx.Client(timeout=httpx.Timeout(20.0)) as c:
            r = c.get(url, headers=headers)
    except httpx.HTTPError as e:
        out["latency_ms"] = int((time.time() - t0) * 1000)
        out["error"] = state.scrub(f"could not connect: {type(e).__name__}")
        return out
    out["latency_ms"] = int((time.time() - t0) * 1000)
    if r.status_code in (401, 403):
        out["error"] = f"the key was refused ({r.status_code})"
        return out
    if r.status_code >= 400:
        out["error"] = state.scrub(f"HTTP {r.status_code}: {r.text[:200]}")
        return out
    try:
        j = r.json()
    except ValueError:
        out["error"] = "the answer is not JSON"
        return out
    ids = [m.get("id") or (m.get("name") or "").removeprefix("models/") for m in (j.get("data") or j.get("models") or [])]
    out["ok"] = True
    out["model_listed"] = (model in ids) if ids and model else None
    if out["model_listed"] is False:
        out["note"] = f"the key works, but {model!r} is not in the provider's model list"
    return out


def image_b64(png_bytes):
    return base64.b64encode(png_bytes).decode("ascii")
