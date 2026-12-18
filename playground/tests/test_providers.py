"""The provider adapters against recorded responses (no paid call is ever made here): request shapes, answer parsing,
usage and cost, stop reasons, the test button, and the key never in an error text."""
import json
from types import SimpleNamespace

import httpx
import pytest

from conftest import SECRET
from core import providers, state

SCHEMA = {"type": "object", "properties": {"fields": {"type": "array"}}, "required": ["fields"],
          "additionalProperties": False}
PNG = "iVBORw0KGgo="


def kw(images=0):
    content = [{"type": "text", "text": "samples...", "cache_control": {"type": "ephemeral"}}]
    content += [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": PNG}}] * images
    return {"model": "qwen3.5-27b", "max_tokens": 64000,
            "system": [{"type": "text", "text": "You write parser specs.", "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": content},
                         {"role": "assistant", "content": [SimpleNamespace(type="thinking", thinking="..."),
                                                           SimpleNamespace(type="text", text='{"fields": []}')]},
                         {"role": "user", "content": [{"type": "text", "text": "review"}] + content[1:]}],
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": "xhigh", "format": {"type": "json_schema", "schema": SCHEMA}}}


def cfg(provider, **llm):
    c = state.get_config()
    c["llm"].update(provider=provider, **llm)
    return c


@pytest.fixture()
def capture(monkeypatch):
    calls = []

    def fake(answer):
        def post(url, body, headers, who):
            calls.append({"url": url, "body": body, "headers": headers})
            return answer
        monkeypatch.setattr(providers, "_post", post)
    fake.calls = calls
    return fake


def test_openai_responses_shape(fresh, capture):
    fresh.set_key("openai", SECRET)
    capture({"model": "gpt-6.3-astra", "status": "completed",
             "output": [{"type": "reasoning", "summary": []},
                        {"type": "message", "content": [{"type": "output_text", "text": '{"fields": [1]}'}]}],
             "usage": {"input_tokens": 1000000, "output_tokens": 100000, "input_tokens_details": {"cached_tokens": 5}}})
    msg, usage = providers.writer(cfg("openai"))(kw(images=1))
    call = capture.calls[0]
    assert call["url"] == "https://api.openai.com/v1/responses"
    assert call["headers"]["Authorization"] == f"Bearer {SECRET}"
    b = call["body"]
    assert b["model"] == "gpt-6.3-astra" and b["store"] is False and b["reasoning"] == {"effort": "high"}
    assert b["text"]["format"]["type"] == "json_schema" and b["text"]["format"]["schema"] == SCHEMA
    assert b["input"][0]["role"] == "developer" and b["input"][0]["content"][0]["text"] == "You write parser specs."
    assert b["input"][1]["content"][1] == {"type": "input_image", "image_url": f"data:image/png;base64,{PNG}"}
    assert b["input"][2] == {"role": "assistant", "content": [{"type": "output_text", "text": '{"fields": []}'}]}
    assert msg.content[0].text == '{"fields": [1]}' and msg.stop_reason == "end_turn"
    assert usage["tokens_in"] == 1000000 and usage["cost_usd"] == 8.0 + 4.0


def test_openai_incomplete_is_max_tokens(fresh, capture):
    fresh.set_key("openai", SECRET)
    capture({"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}, "output": [], "usage": {}})
    msg, _ = providers.writer(cfg("openai"))(kw())
    assert msg.stop_reason == "max_tokens"


def test_google_generate_content_shape(fresh, capture):
    fresh.set_key("google", SECRET)
    capture({"candidates": [{"content": {"parts": [{"text": "thinking...", "thought": True},
                                                   {"text": '{"fields": []}'}]}, "finishReason": "STOP"}],
             "usageMetadata": {"promptTokenCount": 2000000, "candidatesTokenCount": 50000,
                               "thoughtsTokenCount": 50000}, "modelVersion": "gemini-4-carbon"})
    msg, usage = providers.writer(cfg("google", effort="xhigh"))(kw(images=2))
    call = capture.calls[0]
    assert call["url"].endswith("/v1beta/models/gemini-4-carbon:generateContent")
    assert call["headers"] == {"x-goog-api-key": SECRET}
    b = call["body"]
    assert b["systemInstruction"]["parts"][0]["text"] == "You write parser specs."
    assert [c["role"] for c in b["contents"]] == ["user", "model", "user"]
    assert b["contents"][0]["parts"][1] == {"inline_data": {"mime_type": "image/png", "data": PNG}}
    g = b["generationConfig"]
    assert g["responseMimeType"] == "application/json" and g["responseJsonSchema"] == SCHEMA
    assert g["thinkingConfig"] == {"thinkingLevel": "high"}
    assert msg.content[0].text == '{"fields": []}'  # the thought part is not the answer
    assert usage["tokens_out"] == 100000 and usage["cost_usd"] == 8.0 + 2.0


def test_local_openai_compatible_shape(fresh, capture):
    capture({"model": "qwen3.5-27b", "choices": [{"message": {"content": '```json\n{"fields": []}\n```'},
                                                  "finish_reason": "stop"}],
             "usage": {"prompt_tokens": 30000, "completion_tokens": 2000}})
    c = cfg("local", base_url="http://127.0.0.1:18000/v1/", models={**state.DEFAULT_LLM_MODELS})
    msg, usage = providers.writer(c)(kw(images=3))
    call = capture.calls[0]
    assert call["url"] == "http://127.0.0.1:18000/v1/chat/completions" and call["headers"] == {}
    b = call["body"]
    assert b["model"] == "qwen3.5-27b" and b["response_format"]["type"] == "json_schema"
    assert b["chat_template_kwargs"] == {"enable_thinking": False}
    assert b["messages"][0]["role"] == "system" and json.dumps(SCHEMA) in b["messages"][0]["content"]
    imgs = [p for m in b["messages"] if isinstance(m["content"], list) for p in m["content"] if p["type"] == "image_url"]
    assert len(imgs) == 2  # at most two images per request: the latest kept, the rest become a note
    assert "screenshot omitted" in json.dumps(b["messages"])
    assert msg.content[0].text == '{"fields": []}' and usage["cost_usd"] == 0.0


def test_local_length_is_max_tokens(fresh, capture):
    capture({"choices": [{"message": {"content": "{"}, "finish_reason": "length"}], "usage": {}})
    msg, _ = providers.writer(cfg("local"))(kw())
    assert msg.stop_reason == "max_tokens"


def test_no_key_refused_before_any_call(fresh, capture):
    capture({})
    for p in ("openai", "google"):
        with pytest.raises(providers.ProviderError, match=f"no {p} key"):
            providers.writer(cfg(p))(kw())
    assert capture.calls == []


def test_error_text_never_carries_the_key(fresh, monkeypatch):
    fresh.set_key("openai", SECRET)

    def handler(request):
        return httpx.Response(401, text=f"invalid key {SECRET} for this project")
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **k: real(transport=httpx.MockTransport(handler), **k))
    with pytest.raises(providers.ProviderError) as e:
        providers.writer(cfg("openai"))(kw())
    assert SECRET not in str(e.value) and "sk-t...XYZ" in str(e.value)


def test_writer_uses_the_users_key_not_env(fresh, capture, monkeypatch):
    monkeypatch.setenv("WRITER_API_KEY", "env-key-FROM-ENV-must-not-be-used-000")
    fresh.set_key("openai", SECRET)
    capture({"model": "gpt-6.3-astra", "status": "completed", "output": [], "usage": {}})
    providers.writer(cfg("openai"))(kw())
    fresh.set_key("local", SECRET)  # a local server's own key (vLLM --api-key)
    capture({"choices": [{"message": {"content": '{"fields": []}'}, "finish_reason": "stop"}], "usage": {}})
    providers.writer(cfg("local"))(kw())
    assert [c["headers"]["Authorization"] for c in capture.calls] == [f"Bearer {SECRET}"] * 2
    assert "FROM-ENV" not in json.dumps([c["headers"] for c in capture.calls])


def test_install_hooks_minimal_writer(fresh, capture):
    from core import live
    m = live.boot()
    capture({"choices": [{"message": {"content": '{"fields": [], "verdicts": [], "not_product_pages": [], '
                                                 '"screenshot_requests": [], "notes": "x"}'},
                          "finish_reason": "stop"}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}})
    providers.install(cfg("local"))
    s = m.settings.get()
    msgs = [{"role": "user", "content": [{"type": "text", "text": "x"}]}]
    data, usage, msg = m.writer.call("ecommerce_product", msgs, s, key="t|ecommerce_product|/*")
    assert data["notes"] == "x" and usage["tokens_in"] == 10
    assert m.writer.secret("WRITER_API_KEY") is None  # our .env key is out of reach
    m.writer.PROVIDER = None


@pytest.mark.parametrize("provider,url,status,body,ok", [
    ("openai", "https://api.openai.com/v1/models", 200, {"data": [{"id": "gpt-6.3-astra"}]}, True),
    ("openai", "https://api.openai.com/v1/models", 401, {"error": "bad key"}, False),
    ("google", "https://generativelanguage.googleapis.com/v1beta/models", 200,
     {"models": [{"name": "models/gemini-4-carbon"}]}, True),
    ("local", "http://127.0.0.1:11434/v1/models", 200, {"data": [{"id": "other"}]}, True),
])
def test_test_button(fresh, monkeypatch, provider, url, status, body, ok):
    if provider != "local":
        fresh.set_key(provider, SECRET)
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(status, json=body)
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **k: real(transport=httpx.MockTransport(handler), **k))
    r = providers.test(provider, state.get_config())
    assert r["ok"] is ok and str(seen[0].url).startswith(url)
    assert SECRET not in json.dumps(r)
    if provider == "openai" and ok:
        assert r["model_listed"] is True and seen[0].headers["authorization"] == f"Bearer {SECRET}"
    if provider == "openai" and not ok:
        assert "refused" in r["error"]
    if provider == "local":
        assert r["model_listed"] is False and "not in the provider's model list" in r["note"]


def test_local_long_job_keeps_samples_last_answer_latest_turn(fresh, capture):
    capture({"choices": [{"message": {"content": '{"fields": []}'}, "finish_reason": "stop"}], "usage": {}})
    k = kw()
    k["messages"] = k["messages"] + [{"role": "assistant", "content": [SimpleNamespace(type="text", text='{"v": 2}')]},
                                     {"role": "user", "content": [{"type": "text", "text": "review 2"}]}]
    providers.writer(cfg("local"))(k)
    msgs = capture.calls[0]["body"]["messages"]
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user"]
    assert msgs[1]["content"][0]["text"] == "samples..." and msgs[2]["content"] == '{"v": 2}'
    assert "earlier turns of this job were left out" in msgs[3]["content"][0]["text"]
    assert msgs[3]["content"][1]["text"] == "review 2"
