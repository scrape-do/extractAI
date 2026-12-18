"""Label factory through an AI model's API: the writer and the judge of listing/factory.py as API conversations.

The same process as route 1 (coding agents, listing/FACTORY.md): one conversation per site, the factory's writer / judge
brief plus the gold rules as the system prompt, and the factory's own commands as tools (each tool runs
`listing/factory.py <command>` in a subprocess, so the checks, the claims and the file layout are exactly the factory's).

  python -I listing/factory_api.py run [--model qwen3.5-27b] [--sites 4] [--max-sites 0] [--usd-cap 100]
                                       [--max-rounds 40] [--run <id>] [--approved]
  python -I listing/factory_api.py calibrate [--model ...] [--usd-cap 25] [--approved]
                                       -> fresh FACTORY_ROOT OUT/factory_calib/api-<model>, the 20 calibration sites,
                                          writer + judge, then pages fully right vs the eval1 gold and $ per site
  python -I listing/factory_api.py spend [--run <id>]   -> dollars and tokens of a run from the ledger

The model: any OpenAI-compatible server (Ollama, vLLM, LM Studio or a hosted API), one POST
{WRITER_BASE_URL}/chat/completions per round with the factory's commands as function tools. WRITER_BASE_URL defaults
to http://127.0.0.1:11434/v1 and WRITER_MODEL to qwen3.5-27b; WRITER_API_KEY is optional (no key: no Authorization
header). The conversation keeps its content blocks (text, image, tool_use, tool_result); ChatClient maps them to chat
messages and the answer back (tool_calls -> tool_use blocks, finish_reason -> stop_reason, usage -> token counts).
Money control: prices from WRITER_PRICE_IN / WRITER_PRICE_OUT ($ per 1M tokens; default 0, a model on your own
hardware) or --price; a hard USD cap per run id (the ledger is the record, so a resumed run counts what it already
spent); before each call the worst case of that call (input estimate + max_tokens of output) is reserved, and no call
starts that could pass the cap. A cap of tool rounds per site. One ledger line per call (common.ledger_add, kind
"writer").
Resume: every finished round (assistant turn + its tool results) is saved to <FACTORY_ROOT>/api/convos/; a run with the
same --run id continues those conversations first.

No call is made without --approved (or FACTORY_API_APPROVED=1): an explicit opt-in. The key is read through
autoparser/core/secrets_env.py and never printed. Tests (scripted fake client): listing/tests/test_factory_api.py.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import argparse  # noqa: E402
import base64  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import types  # noqa: E402
import urllib.error  # noqa: E402
import urllib.request  # noqa: E402

import common as C  # noqa: E402

REPO = os.path.dirname(HERE)
PY = sys.executable
BRIEFS = os.path.join(HERE, "factory_briefs")

DEFAULT_BASE_URL = "http://127.0.0.1:11434/v1"   # WRITER_BASE_URL: any OpenAI-compatible server (Ollama's port here)
DEFAULT_MODEL = "qwen3.5-27b"                     # WRITER_MODEL
MAX_TOKENS = 32000
IMG_TOKENS = 1600          # worst-case tokens of one downscaled image, for the pre-call reservation
OUT_CHARS = 12000          # tool output cap (text)


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def factory_root():
    return os.environ.get("FACTORY_ROOT", os.path.join(C.OUT, "factory"))


# ---------------------------------------------------------------- money

class BudgetExceeded(Exception):
    pass


def price_of(override=None):
    """$ per 1M tokens (input, output, cached input): --price in,out[,cached_in], else WRITER_PRICE_IN and
    WRITER_PRICE_OUT (default 0: a model on your own hardware). Cached input costs what input costs unless given."""
    p = tuple(float(x) for x in override) if override else (float(os.environ.get("WRITER_PRICE_IN") or 0),
                                                             float(os.environ.get("WRITER_PRICE_OUT") or 0))
    return p[:3] if len(p) >= 3 else (p[0], p[1], p[0])


def call_cost(usage, price):
    """Dollars of one response from its usage block."""
    pin, pout, pread = price[:3]
    g = (lambda k: int(getattr(usage, k, 0) or (usage.get(k, 0) if isinstance(usage, dict) else 0) or 0))
    return (g("input_tokens") * pin + g("cache_creation_input_tokens") * pin + g("cache_read_input_tokens") * pread
            + g("output_tokens") * pout) / 1e6


def run_spend(run_id):
    """Dollars and tokens the ledger holds for a run id (tolerant of torn lines from concurrent writers)."""
    tot = {"usd": 0.0, "calls": 0, "input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0,
           "cache_creation_input_tokens": 0, "by_site": {}}
    if not os.path.exists(C.LEDGER):
        return tot
    for line in open(C.LEDGER, encoding="utf-8", errors="replace"):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict) or r.get("kind") != "writer" or r.get("run") != run_id:
            continue
        tot["usd"] += float(r.get("cost") or 0)
        tot["calls"] += 1
        for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
            tot[k] += int(r.get(k) or 0)
        s = tot["by_site"].setdefault(r.get("site") or "?", {"usd": 0.0, "calls": 0})
        s["usd"] += float(r.get("cost") or 0)
        s["calls"] += 1
    tot["usd"] = round(tot["usd"], 4)
    return tot


class Budget:
    """Hard cap for a run: spent (ledger, this run id) + reserved worst cases of calls in flight never passes cap."""
    def __init__(self, run_id, cap_usd, price):
        self.run_id, self.cap, self.price = run_id, float(cap_usd), price
        self.spent = run_spend(run_id)["usd"]
        self.reserved = 0.0
        self.lock = threading.Lock()
        self.stopped = False

    def reserve(self, est_in_tokens, max_tokens):
        worst = (est_in_tokens * self.price[0] + max_tokens * self.price[1]) / 1e6
        with self.lock:
            if self.stopped or self.spent + self.reserved + worst > self.cap:
                self.stopped = True
                raise BudgetExceeded(f"cap ${self.cap:.2f}: spent ${self.spent:.2f}, in flight ${self.reserved:.2f}, "
                                     f"next call up to ${worst:.2f}")
            self.reserved += worst
        return worst

    def settle(self, worst, actual):
        with self.lock:
            self.reserved -= worst
            self.spent += actual


def est_tokens(system, tools, messages):
    """Upper-bound input tokens: characters / 3 for text, IMG_TOKENS per image (base64 is not counted as text)."""
    n_img, chars = 0, 0

    def walk(x):
        nonlocal n_img, chars
        if isinstance(x, dict):
            if x.get("type") == "image":
                n_img += 1
                return
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
        elif isinstance(x, str):
            chars += len(x)
        elif x is not None:
            chars += len(str(x))
    walk(system)
    walk(tools)
    walk(messages)
    return chars // 3 + n_img * IMG_TOKENS


# ---------------------------------------------------------------- prompts

def gold_rules():
    t = open(os.path.join(HERE, "README.md"), encoding="utf-8").read()
    a = t.index("## Eval gold: how it is written")
    b = t.index("## How to re-run")
    return t[a:b].strip()


API_PREAMBLE = """You work through tools, not a shell. The brief below was written for agents with a shell; here:
- every `factory.py <command>` in the brief is a tool of the same name (propose, outline, find, xpath, apply, unusable,
  submit, giveup; for the judge also shot, write_verdict, unresolved). The site is fixed for this conversation: no
  tool takes a brand, and `next` is done for you (its output is the first message).
- the Write tool for the spec file is `write_spec` (pass the whole spec as JSON; it replaces the file).
- tile images come back inside the result of `apply` / `shot` (downscaled: the overview sheet and the kept tiles).
- `--model` on submit / verdict is filled in for you.
When the site is written out (DONE / SUBMITTED), given up, or your verdict is recorded with nothing left to fix, stop
calling tools and answer with the one-line final message the brief asks for."""


def system_prompt(role):
    parts = [API_PREAMBLE]
    if role == "writer":
        parts.append(open(os.path.join(BRIEFS, "WRITER.md"), encoding="utf-8").read())
    else:
        parts.append(open(os.path.join(BRIEFS, "JUDGE.md"), encoding="utf-8").read())
        parts.append(open(os.path.join(BRIEFS, "WRITER.md"), encoding="utf-8").read())
    parts.append("# Gold rules (listing/README.md)\n\n" + gold_rules())
    # one block, the same bytes for every site of a role (no dates, no site names in it): a server's prompt cache
    # can reuse it
    return [{"type": "text", "text": "\n\n---\n\n".join(parts)}]


# ---------------------------------------------------------------- tools

S_STR, S_INT = {"type": "string"}, {"type": "integer"}
S_PIDS = {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 3}
TOOL_DEFS = {
    "propose": ("Page facts, candidate repeated groups (container, item signature, first/last text, item lids), embedded lists.",
                {"pid": S_STR}, ["pid"]),
    "outline": ("DOM outline under an element (tags, classes, texts).",
                {"pid": S_STR, "lid": S_INT, "depth": S_INT, "kids": S_INT}, ["pid", "lid"]),
    "find": ("Elements whose text / alt / aria-label contains the text.", {"pid": S_STR, "text": S_STR}, ["pid", "text"]),
    "xpath": ("Match count and first matches of an XPath on a stored page.", {"pid": S_STR, "xpath": S_STR}, ["pid", "xpath"]),
    "write_spec": ("Write (replace) this site's spec file. `spec` is the whole spec object (format in the brief).",
                   {"spec": {"type": "object"}}, ["spec"]),
    "apply": ("Run the spec on every page of the site: items, types, field samples, code checks; outlined tiles of the "
              "named pages come back as images (max 3 pages).", {"pids": S_PIDS}, ["pids"]),
    "unusable": ("Mark a page unusable (rule 1).", {"pid": S_STR, "why": S_STR}, ["pid", "why"]),
    "submit": ("Final checks and submit. `tiles`: the pages whose tiles you looked at after your last spec edit (2+). "
               "`fix`: true when you submit a fix after a judge verdict.",
               {"tiles": {"type": "array", "items": S_STR, "minItems": 2}, "fix": {"type": "boolean"}}, ["tiles"]),
    "giveup": ("The site cannot be labelled.", {"why": S_STR}, ["why"]),
    "shot": ("Judge: outlined A/B tiles of one disputed page.", {"pid": S_STR}, ["pid"]),
    "write_verdict": ("Judge: record the blind verdict for every disputed page.",
                      {"pages": {"type": "object", "additionalProperties": {
                          "type": "object", "properties": {"right": {"type": "string", "enum": ["A", "B", "neither"]},
                                                           "problems": S_STR}, "required": ["right", "problems"]}}},
                      ["pages"]),
    "unresolved": ("A disputed page that cannot be made right.", {"pid": S_STR, "why": S_STR}, ["pid", "why"]),
}
ROLE_TOOLS = {"writer": ["propose", "outline", "find", "xpath", "write_spec", "apply", "unusable", "submit", "giveup"],
              "judge": ["propose", "outline", "find", "xpath", "shot", "write_verdict", "write_spec", "apply", "submit",
                        "unresolved", "giveup"]}


def tool_schemas(role):
    out = []
    for name in ROLE_TOOLS[role]:
        desc, props, req = TOOL_DEFS[name]
        out.append({"name": name, "description": desc,
                    "input_schema": {"type": "object", "properties": props, "required": req, "additionalProperties": False}})
    return out


def validate(name, inp):
    """Tool input against its schema (a model's tool arguments may not follow it). -> error text or None."""
    if name not in TOOL_DEFS:
        return f"unknown tool {name!r}"
    if not isinstance(inp, dict):
        return "input must be an object"
    _, props, req = TOOL_DEFS[name]
    miss = [k for k in req if k not in inp]
    if miss:
        return f"missing required field(s): {miss}"
    extra = [k for k in inp if k not in props]
    if extra:
        return f"unknown field(s): {extra}"
    for k, v in inp.items():
        t = props[k].get("type")
        ok = {"string": isinstance(v, str), "integer": isinstance(v, int) and not isinstance(v, bool),
              "boolean": isinstance(v, bool), "object": isinstance(v, dict), "array": isinstance(v, list)}.get(t, True)
        if not ok:
            return f"field {k!r} must be {t}"
        if t == "array":
            if any(not isinstance(x, str) for x in v):
                return f"field {k!r} must be a list of strings"
            if len(v) < props[k].get("minItems", 0) or len(v) > props[k].get("maxItems", 10 ** 6):
                return f"field {k!r} needs {props[k].get('minItems', 0)}-{props[k].get('maxItems', 'any')} items"
        if t == "string" and not v.strip():
            return f"field {k!r} is empty"
    if name == "write_verdict":
        for pid, d in inp["pages"].items():
            if not isinstance(d, dict) or d.get("right") not in ("A", "B", "neither") or not isinstance(d.get("problems"), str):
                return f"page {pid}: needs right A|B|neither and problems (text)"
    if name == "write_spec" and not isinstance(inp["spec"].get("lists"), list):
        return "spec.lists must be a list"
    return None


def shrink_image(path, width=640, quality=55):
    from PIL import Image
    im = Image.open(path).convert("RGB")
    if im.width > width:
        im = im.resize((width, max(1, int(im.height * width / im.width))))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality)
    return base64.standard_b64encode(buf.getvalue()).decode("ascii")


class FactoryTools:
    """The factory's commands for one site, each a subprocess of listing/factory.py (same checks, claims and files)."""
    def __init__(self, brand, role, model, worker, root=None, max_images=6):
        self.brand, self.role, self.model, self.worker = brand, role, model, worker
        self.root = root or factory_root()
        self.max_images = max_images

    def _cmd(self, *args, timeout=900):
        env = dict(os.environ, FACTORY_ROOT=self.root, PYTHONIOENCODING="utf-8")
        try:
            p = subprocess.run([PY, "-I", os.path.join(HERE, "factory.py"), *map(str, args)], cwd=REPO, env=env,
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        except subprocess.TimeoutExpired:
            return f"command timed out after {timeout}s", False
        out = (p.stdout or "") + (("\n" + p.stderr.strip().splitlines()[-1]) if p.returncode and p.stderr.strip() else "")
        out = C_redact(out)
        if len(out) > OUT_CHARS:
            out = out[:OUT_CHARS] + f"\n... [{len(out) - OUT_CHARS} more characters cut]"
        return out, p.returncode == 0

    def _images(self, text, prefix="  "):
        blocks = []
        for m in re.finditer(r"^\s*(?:tile )?([A-Za-z]:[\\/][^\s\[]+\.jpg)\s+\[([^\]]*)\]", text, re.M):
            if len(blocks) >= self.max_images:
                break
            path, cap = m.group(1), m.group(2)
            if os.path.exists(path):
                w = 768 if "_sheet" in path else 640
                blocks.append({"type": "text", "text": f"image: {os.path.basename(path)} [{cap}]"})
                blocks.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                            "data": shrink_image(path, w)}})
        return blocks

    def run(self, name, inp):
        """-> (content for tool_result: str or list of blocks, is_error)"""
        import guard
        b = self.brand
        if name in ("propose", "find", "xpath", "outline"):
            args = {"propose": ["propose", inp.get("pid", "")], "find": ["find", inp.get("pid", ""), inp.get("text", "")],
                    "xpath": ["xpath", inp.get("pid", ""), inp.get("xpath", "")],
                    "outline": ["outline", inp.get("pid", ""), inp.get("lid", 0), "--depth", inp.get("depth", 5),
                                "--kids", inp.get("kids", 8)]}[name]
            out, ok = self._cmd(*args)
            return out, not ok
        if name == "write_spec":
            import factory as F
            p = os.path.join(self.root, "wip", b, "spec.json")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                json.dump(inp["spec"], f, ensure_ascii=False, indent=1)
            errs = F.validate_spec(inp["spec"])
            return ("spec written: " + p + ("\nSPEC ERRORS:\n  " + "\n  ".join(errs) if errs else "\nformat ok; run apply")), False
        if name == "apply":
            guard.wait_ok(label="factory_api apply")
            out, ok = self._cmd("apply", b, "--shots", ",".join(inp["pids"]))
            return [{"type": "text", "text": out}] + self._images(out), not ok
        if name == "shot":
            guard.wait_ok(label="factory_api shot")
            out, ok = self._cmd("shot", b, inp["pid"])
            return [{"type": "text", "text": out}] + self._images(out), not ok
        if name == "unusable":
            out, ok = self._cmd("unusable", b, inp["pid"], inp["why"])
            return out, not ok
        if name == "unresolved":
            out, ok = self._cmd("unresolved", b, inp["pid"], inp["why"])
            return out, not ok
        if name == "giveup":
            out, ok = self._cmd("giveup", b, inp["why"])
            return out, not ok
        if name == "submit":
            args = ["submit", b, "--tiles", ",".join(inp["tiles"]), "--model", self.model]
            if inp.get("fix"):
                args.append("--fix")
            out, ok = self._cmd(*args)
            return out, not ok
        if name == "write_verdict":
            p = os.path.join(self.root, "adj", b + ".verdict.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"pages": inp["pages"]}, f, ensure_ascii=False, indent=1)
            out, ok = self._cmd("verdict", b, "--model", self.model)
            return out, not ok
        return f"unknown tool {name}", True

    def site_state(self):
        s = C.jload(os.path.join(self.root, "sites", self.brand + ".json")) or {}
        return s.get("state")

    def claim(self, role):
        """factory.py next for one role -> (brand, first message text, images) or None."""
        env_role = role
        out, ok = self._cmd("next", "--role", env_role, "--worker", self.worker)
        m = re.search(r"^SITE (\S+)", out, re.M)
        if not ok or not m:
            return None
        return m.group(1), out, self._images(out)


def C_redact(text):
    try:
        from core.secrets_env import redact
        return redact(text)
    except Exception:  # noqa
        return text


# ---------------------------------------------------------------- one conversation

def block_dict(b):
    if isinstance(b, dict):
        return b
    if hasattr(b, "model_dump"):
        return b.model_dump(mode="json", exclude_none=True)
    return dict(b)


class Conversation:
    """One site, one role: messages kept on disk after every complete round (assistant turn + its tool results)."""
    def __init__(self, path, role, brand, model, first_content=None):
        self.path, self.role, self.brand, self.model = path, role, brand, model
        d = C.jload(path)
        if d:
            self.messages, self.rounds, self.status = d["messages"], d["rounds"], d.get("status", "open")
        else:
            self.messages, self.rounds, self.status = [{"role": "user", "content": first_content}], 0, "open"
            self.save()

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + f".tmp{threading.get_ident()}"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"role": self.role, "brand": self.brand, "model": self.model, "rounds": self.rounds,
                       "status": self.status, "updated": now(), "messages": self.messages}, f, ensure_ascii=False)
        os.replace(tmp, self.path)


ACTIVE_STATES = {"writer": ("writing",), "judge": ("judging", "fixing")}


def converse(client, conv, tools, budget, args, run_id, log=print):
    """The manual tool loop for one site. -> final status text. Raises BudgetExceeded when the cap stops it."""
    system = system_prompt(conv.role)
    schemas = tool_schemas(conv.role)
    price = budget.price
    max_tokens = MAX_TOKENS
    bad_json = 0
    active = ACTIVE_STATES[conv.role]
    while conv.rounds < args.max_rounds:
        st = tools.site_state()
        if conv.rounds > 0 and st not in active:      # submitted, written out, given up: the conversation is over
            conv.status = f"site {st}"
            conv.save()
            return conv.status
        params = dict(model=conv.model, max_tokens=max_tokens, system=system, tools=schemas, messages=conv.messages)
        worst = budget.reserve(est_tokens(system, schemas, conv.messages), max_tokens)
        actual = 0.0
        try:
            with client.beta.messages.stream(**params) as stream:
                msg = stream.get_final_message()
        except ValueError as e:              # tool arguments that are not JSON at all: re-issue (capped)
            budget.settle(worst, 0.0)
            bad_json += 1
            log(f"{conv.brand}: unparseable tool input ({e}); re-issue {bad_json}/2")
            if bad_json > 2:
                conv.status = "stopped: unparseable tool input 3 times"
                conv.save()
                return conv.status
            continue
        except BaseException:
            budget.settle(worst, 0.0)
            raise
        used_model = getattr(msg, "model", conv.model) or conv.model
        actual = call_cost(msg.usage, price)
        budget.settle(worst, actual)
        u = msg.usage
        C.ledger_add("writer", f"api:chat:{conv.role}", round(actual, 6), model=used_model, run=run_id,
                     site=conv.brand, role=conv.role, round=conv.rounds + 1,
                     input_tokens=getattr(u, "input_tokens", 0), output_tokens=getattr(u, "output_tokens", 0),
                     cache_read_input_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
                     cache_creation_input_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0,
                     stop_reason=msg.stop_reason)
        content = [block_dict(b) for b in msg.content]
        if msg.stop_reason == "refusal":
            conv.status = "stopped: refusal"
            conv.save()
            return conv.status
        uses = [b for b in content if b.get("type") == "tool_use"]
        if msg.stop_reason == "max_tokens" and uses:
            if max_tokens < 64000:           # a truncated tool input parses as a valid partial object: never run it
                max_tokens = 64000
                log(f"{conv.brand}: max_tokens with a tool call; re-issue with 64000")
                continue
            conv.status = "stopped: max_tokens twice"
            conv.save()
            return conv.status
        if not uses:
            conv.messages.append({"role": "assistant", "content": content})
            conv.rounds += 1
            conv.status = "finished: " + " ".join(b.get("text", "") for b in content if b.get("type") == "text")[:300]
            conv.save()
            return conv.status
        results = []
        for b in uses:
            err = validate(b["name"], b.get("input"))
            if err:
                results.append({"type": "tool_result", "tool_use_id": b["id"], "is_error": True,
                                "content": json.dumps({"INVALID_INPUT": err, "received": b.get("input")}, ensure_ascii=False)[:4000]})
                continue
            try:
                out, is_err = tools.run(b["name"], b["input"])
            except Exception as e:  # noqa
                out, is_err = f"tool error {type(e).__name__}: {e}"[:2000], True
            results.append({"type": "tool_result", "tool_use_id": b["id"], "content": out, **({"is_error": True} if is_err else {})})
        conv.messages.append({"role": "assistant", "content": content})
        conv.messages.append({"role": "user", "content": results})
        conv.rounds += 1
        conv.save()                         # a complete round is on disk before the next call
    conv.status = f"stopped: {args.max_rounds} tool rounds"
    conv.save()
    if conv.role == "writer" and tools.site_state() == "writing":
        tools.run("giveup", {"why": f"api writer: tool-round cap {args.max_rounds} reached"})
    return conv.status


# ---------------------------------------------------------------- the run

# ---------------------------------------------------------------- the client: any OpenAI-compatible server

class WriterError(RuntimeError):
    pass


FINISH = {"tool_calls": "tool_use", "function_call": "tool_use", "length": "max_tokens", "stop": "end_turn",
          "content_filter": "refusal"}


def chat_part(b):
    """A text or image block -> a chat content part (None for any other block)."""
    if b.get("type") == "text":
        return {"type": "text", "text": b.get("text", "")}
    if b.get("type") == "image":
        src = b.get("source") or {}
        return {"type": "image_url",
                "image_url": {"url": f"data:{src.get('media_type', 'image/jpeg')};base64,{src.get('data', '')}"}}
    return None


def chat_request(model, max_tokens, system, tools, messages):
    """The loop's request -> a chat/completions body. Text and image blocks become content parts, an assistant's
    tool_use blocks its tool_calls; each tool_result becomes a "tool" message (its text), and the images a result
    carries follow, each after its caption, in one user message (a tool message takes text only)."""
    out = [{"role": "system", "content": "\n\n".join(b.get("text", "") for b in map(block_dict, system))}]
    for m in messages:
        if isinstance(m["content"], str):
            out.append({"role": m["role"], "content": m["content"]})
            continue
        blocks = [block_dict(b) for b in m["content"]]
        if m["role"] == "assistant":
            msg = {"role": "assistant", "content": "".join(b.get("text", "") for b in blocks if b.get("type") == "text")}
            calls = [{"id": b["id"], "type": "function",
                      "function": {"name": b["name"], "arguments": json.dumps(b.get("input") or {}, ensure_ascii=False)}}
                     for b in blocks if b.get("type") == "tool_use"]
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
            continue
        parts = []
        for b in blocks:
            if b.get("type") != "tool_result":
                parts.append(chat_part(b))
                continue
            res = b.get("content")
            res = [block_dict(x) for x in res] if isinstance(res, list) else [{"type": "text", "text": str(res or "")}]
            k = next((i for i, x in enumerate(res) if x.get("type") == "image"), len(res))
            if 1 < k < len(res) and res[k - 1].get("type") == "text":
                k -= 1                                     # an image's caption goes with it
            text = "\n".join(x.get("text", "") for x in res[:k] if x.get("type") == "text")
            if k < len(res):
                text += "\n[the images of this result follow in the next message]"
                parts += [chat_part(x) for x in res[k:]]
            out.append({"role": "tool", "tool_call_id": b["tool_use_id"],
                        "content": ("ERROR: " if b.get("is_error") else "") + text})
        parts = [p for p in parts if p]
        if parts:
            out.append({"role": "user", "content": parts})
    body = {"model": model, "messages": out, "max_tokens": max_tokens}
    if tools:
        body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                                            "parameters": t["input_schema"]}} for t in tools]
    return body


def chat_message(resp, model):
    """A chat/completions answer -> the loop's message (content blocks, stop_reason, usage, model). Tool arguments that
    are not JSON raise ValueError (the loop re-issues the call), except in an answer cut at max_tokens (never run)."""
    ch = (resp.get("choices") or [{}])[0]
    m = ch.get("message") or {}
    stop = "refusal" if m.get("refusal") else FINISH.get(ch.get("finish_reason"), "end_turn")
    content = [{"type": "text", "text": m["content"]}] if isinstance(m.get("content"), str) and m["content"] else []
    for i, tc in enumerate(m.get("tool_calls") or []):
        fn = tc.get("function") or {}
        raw = fn.get("arguments")
        try:
            inp = json.loads(raw) if isinstance(raw, str) and raw.strip() else (raw or {})
        except ValueError:
            if stop != "max_tokens":
                raise ValueError(f"tool {fn.get('name')!r}: its arguments are not JSON") from None
            inp = {}
        content.append({"type": "tool_use", "id": tc.get("id") or f"call_{i}", "name": fn.get("name") or "",
                        "input": inp})
    if stop == "end_turn" and any(b["type"] == "tool_use" for b in content):
        stop = "tool_use"                                  # servers that end a tool call with "stop"
    u = resp.get("usage") or {}
    cached = int((u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
    usage = types.SimpleNamespace(input_tokens=max(0, int(u.get("prompt_tokens") or 0) - cached),
                                  output_tokens=int(u.get("completion_tokens") or 0),
                                  cache_read_input_tokens=cached, cache_creation_input_tokens=0)
    return types.SimpleNamespace(content=content, stop_reason=stop, usage=usage, model=resp.get("model") or model)


class _Answer:
    """What the loop's `with client.beta.messages.stream(**params) as s: s.get_final_message()` gets."""
    def __init__(self, msg):
        self.msg = msg

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.msg


class ChatClient:
    """The default client: POST {base_url}/chat/completions (urllib, no SDK). The loop calls
    client.beta.messages.stream(**params) and get_final_message() on what it returns (the tests fake that seam)."""
    def __init__(self, base_url=DEFAULT_BASE_URL, key=None, timeout=900.0, retries=4):
        self.base_url, self.key, self.timeout, self.retries = base_url.rstrip("/"), key, timeout, retries
        self.beta = types.SimpleNamespace(messages=types.SimpleNamespace(stream=self.stream))

    def headers(self):
        return {"Content-Type": "application/json", **({"Authorization": f"Bearer {self.key}"} if self.key else {})}

    def post(self, body):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        for attempt in range(self.retries + 1):
            req = urllib.request.Request(f"{self.base_url}/chat/completions", data=data, headers=self.headers(),
                                         method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    raw = r.read()
            except urllib.error.HTTPError as e:
                if attempt < self.retries and (e.code in (408, 429) or e.code >= 500):
                    time.sleep(min(60, 2 ** (attempt + 1)))
                    continue
                detail = e.read()[:300].decode("utf-8", "replace")
                raise WriterError(C_redact(f"writer HTTP {e.code}: {detail}")) from None
            except OSError as e:                           # refused, reset, timed out
                if attempt < self.retries:
                    time.sleep(min(60, 2 ** (attempt + 1)))
                    continue
                raise WriterError(C_redact(f"writer connection error: {type(e).__name__}: {e}")) from None
            try:
                return json.loads(raw.decode("utf-8"))
            except ValueError:
                raise WriterError("writer: the answer is not JSON") from None

    def stream(self, **params):
        body = chat_request(params["model"], params["max_tokens"], params["system"], params["tools"],
                            params["messages"])
        return _Answer(chat_message(self.post(body), params["model"]))


def make_client(args):
    if not (args.approved or os.environ.get("FACTORY_API_APPROVED") == "1"):
        raise SystemExit("REFUSED: no writer call without approval (--approved or FACTORY_API_APPROVED=1).")
    try:
        from core.secrets_env import secret
        key = secret("WRITER_API_KEY")
    except ImportError:
        key = os.environ.get("WRITER_API_KEY")
    return ChatClient(os.environ.get("WRITER_BASE_URL") or DEFAULT_BASE_URL, key)


def convo_dir(root, run_id):
    return os.path.join(root, "api", "convos", run_id)


def run(args, client=None, log=print, tools_factory=None):
    """Resume this run's open conversations, then claim sites (judge work first) until none, the cap, or --max-sites."""
    root = factory_root()
    run_id = args.run
    price = price_of(args.price)
    budget = Budget(run_id, args.usd_cap, price)
    client = client or make_client(args)
    cdir = convo_dir(root, run_id)
    os.makedirs(cdir, exist_ok=True)
    tf = tools_factory or (lambda brand, role, worker: FactoryTools(brand, role, args.model, worker, root))
    for f in os.listdir(cdir):                  # a crash can leave a "taken" mark behind: one process per run id
        if f.endswith(".json"):
            d = C.jload(os.path.join(cdir, f))
            if d and d.pop("_taken", None):
                C.jdump(d, os.path.join(cdir, f))
    lock = threading.Lock()
    done_sites = []
    n_taken = [0]

    def next_job(worker):
        with lock:
            for f in sorted(os.listdir(cdir)):          # 1. resume open conversations of this run
                if not f.endswith(".json") or f.startswith("_"):
                    continue
                d = C.jload(os.path.join(cdir, f))
                if d and d.get("status") == "open" and not d.get("_taken"):
                    d["_taken"] = True
                    C.jdump(d, os.path.join(cdir, f))
                    return d["role"], d["brand"], os.path.join(cdir, f), None
            if args.max_sites and n_taken[0] >= args.max_sites:
                return None
            for role in ("judge", "writer"):            # 2. new sites: disputed pages first
                got = tf("", role, worker).claim(role)
                if got:
                    brand, text, imgs = got
                    n_taken[0] += 1
                    first = [{"type": "text", "text": text}] + (imgs or [])
                    return role, brand, os.path.join(cdir, f"{brand}.{role}.json"), first
        return None

    def worker_loop(i):
        worker = f"api-{run_id}-{i}"
        while not budget.stopped:
            job = next_job(worker)
            if not job:
                return
            role, brand, path, first = job
            conv = Conversation(path, role, brand, args.model, first)
            tools = tf(brand, role, worker)
            try:
                st = converse(client, conv, tools, budget, args, run_id, log)
            except BudgetExceeded as e:
                d = C.jload(path)
                d.pop("_taken", None)
                C.jdump(d, path)
                log(f"STOP (budget): {e}. {brand} stays open for resume.")
                return
            except Exception as e:  # noqa  (a crash of one conversation leaves it open for resume)
                d = C.jload(path) or {}
                d.pop("_taken", None)
                if d:
                    C.jdump(d, path)
                log(f"ERROR {brand} {role}: {type(e).__name__}: {str(e)[:200]}")
                raise
            d = C.jload(path)
            d.pop("_taken", None)
            if d.get("status") == "open":
                d["status"] = st
            C.jdump(d, path)
            done_sites.append((brand, role, st))
            log(f"{now()[11:]} {role} {brand}: {st[:120]}  | run spend ${budget.spent:.2f}")

    import concurrent.futures as cf
    with cf.ThreadPoolExecutor(args.sites) as ex:
        futs = [ex.submit(worker_loop, i) for i in range(args.sites)]
        errs = []
        for f in futs:
            try:
                f.result()
            except Exception as e:  # noqa
                errs.append(e)
    sp = run_spend(run_id)
    log(f"run {run_id}: {len(done_sites)} conversations ended, ${sp['usd']:.2f} over {sp['calls']} calls"
        + (" (stopped at the cap)" if budget.stopped else ""))
    if errs:
        raise errs[0]
    return done_sites, sp


def calibrate(args, client=None, log=print):
    """The 20 calibration sites of OUT/factory_calib in a fresh root for this model: writer + judge, then the score."""
    name = "api-" + re.sub(r"[^A-Za-z0-9._-]+", "-", args.model)
    root = os.path.join(C.OUT, "factory_calib", name)
    os.environ["FACTORY_ROOT"] = root
    env = dict(os.environ, FACTORY_ROOT=root, PYTHONIOENCODING="utf-8")
    if not os.path.isdir(os.path.join(root, "sites")):
        if not (client or args.approved or os.environ.get("FACTORY_API_APPROVED") == "1"):
            raise SystemExit("REFUSED: no API call without approval (--approved).")
        subprocess.run([PY, "-I", os.path.join(HERE, "factory_calib.py"), "setup", "--n", "20"], cwd=REPO, env=env, check=True)
    args.run = args.run or name
    run(args, client=client, log=log)
    p = subprocess.run([PY, "-I", os.path.join(HERE, "factory_calib.py"), "score", "--stage", "final"], cwd=REPO, env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    sc = C.jload(os.path.join(root, "calib_score_final.json")) or {}
    rows = sc.get("rows", [])
    right = sum(1 for r in rows if r["exact_typed"] and r["sp_tp"] == r["sp_gold"] == r["sp_pred"])
    sp = run_spend(args.run)
    n_sites = max(1, len(sp["by_site"]))
    rep = {"model": args.model, "root": root, "pages_scored": len(rows), "pages_fully_right": right,
           "usd": sp["usd"], "usd_per_site": round(sp["usd"] / n_sites, 3), "calls": sp["calls"], "ts": now()}
    C.jdump(rep, os.path.join(root, "calib_api_report.json"))
    log(p.stdout[-3000:])
    log(json.dumps(rep))
    return rep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "calibrate", "spend"])
    ap.add_argument("--model", default=os.environ.get("WRITER_MODEL") or DEFAULT_MODEL)
    ap.add_argument("--sites", type=int, default=4, help="sites worked on at once")
    ap.add_argument("--max-sites", type=int, default=0, help="new sites to take in this run (0 = until the queue is empty)")
    ap.add_argument("--usd-cap", type=float, default=100.0)
    ap.add_argument("--max-rounds", type=int, default=40, help="tool rounds per site")
    ap.add_argument("--run", default=None, help="run id (ledger key and resume key); default api-<date>")
    ap.add_argument("--price", default=None,
                    help="in,out[,cached_in] $ per 1M tokens (default: WRITER_PRICE_IN, WRITER_PRICE_OUT, else 0)")
    ap.add_argument("--approved", action="store_true", help="the owner approved API spend for this run")
    a = ap.parse_args()
    a.price = tuple(float(x) for x in a.price.split(",")) if a.price else None
    if a.price and len(a.price) not in (2, 3):
        ap.error("--price takes in,out or in,out,cached_in")
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa
        pass
    if a.cmd == "spend":
        print(json.dumps(run_spend(a.run or "api-" + time.strftime("%Y%m%d")), indent=1))
    elif a.cmd == "calibrate":
        calibrate(a)
    else:
        a.run = a.run or "api-" + time.strftime("%Y%m%d")
        run(a)


if __name__ == "__main__":
    main()
