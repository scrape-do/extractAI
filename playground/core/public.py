"""Public mode of the playground: the extractAI demo, safe to open on the internet behind RunPod's HTTPS proxy
(server.py --public, or PG_PUBLIC=1). Private mode never runs any of this: every hook is installed by enable().

What public mode adds (the operator's view: playground/deploy/runpod/README.md):
  password    one shared password (its scrypt hash in the secrets file, never the password), a signed session cookie
              (HttpOnly, Secure, SameSite=Lax, host-only, 7 days); every route needs it but the login page and its
              assets, robots.txt and /healthz; wrong passwords from one IP lock that IP out for a while
  routes      an explicit allowlist (server.py PUBLIC_ROUTES); every other path answers 404
  visitors    the session carries an unguessable visitor id; each run belongs to the visitor who started it; events,
              /pg/state, the site inspector and screenshots are served only for that visitor's runs and sites (another
              visitor's URLs never reach the page). What the system learns (minimal's keys: a parser per site and
              template) is shared: that is the product.
  load        no usage limits (the owner, 18 Dec): runs wait in one queue served by N workers; in-process GPU mode reads one
              page at a time (live.PARSE_LOCK), remote mode sends work to the endpoints as fast as they take it
  URLs        http(s), public host names, standard ports, a length cap; pages come through Scrape.do (minimal's fetcher,
              SCRAPE_DO_TOKEN), never a direct fetch from this machine; every second fetch (a backend endpoint, the
              CSS and images of a screenshot) stays on public addresses, and the screenshot browser runs no page script
  secrets     SCRAPE_DO_TOKEN, DEMO_LLM_KEY (the writer's endpoint), DEMO_LAYA_KEY (remote Laya), DEMO_PASSWORD_HASH,
              DEMO_SESSION_SECRET: from a 600 secrets file (PG_SECRETS_FILE) or the environment (then removed from it),
              never from data/keys.json, never sent to the browser, scrubbed from every response, event, log and error
  writer      provider local (OpenAI-compatible): base URL and model from the environment, the config locked
  logs        one line per page: time, host, page type, route, timings, outcome; never page content, IPs or values
"""
import base64
import collections
import concurrent.futures
import hashlib
import hmac
import html as htmllib
import ipaddress
import json
import os
import re
import secrets
import socket
import sys
import threading
import time
import urllib.parse

from . import state

HERE = state.HERE                                   # playground/
DEPLOY = os.path.join(HERE, "deploy", "runpod")

ENABLED = False
MOCK = False
REMOTE = False
CFG = {}

DEFAULTS = {
    "PG_PRODUCT_NAME": "extractAI",
    "PG_PUBLIC_MAX_URLS": 100,            # a sanity bound on one run's list (no usage limit: the owner, 18 Dec)
    "PG_PUBLIC_MAX_REPEAT": 10,
    "PG_PUBLIC_URL_MAX": 2000,            # characters per URL
    "PG_PUBLIC_RUN_WORKERS": 0,           # runs read at once; 0 = 4 in-process (Laya reads one page at a time), 64 remote
    "PG_PUBLIC_WRITER_PARALLEL": 0,       # writer jobs at once; 0 = 3 in-process, 32 remote
    "PG_PUBLIC_SHOTS_PARALLEL": 0,        # screenshot browsers; 0 = 2 in-process, 4 remote
    "PG_PUBLIC_N_LEARN": 3,               # pages of a site before the writer starts
    "PG_PUBLIC_K_START": 5,
    "PG_PUBLIC_K_LADDER": "5,10,25,50",
    "PG_PUBLIC_SHOTS": 2,                 # screenshots the writer judges per job (0 = no screenshot review)
    "PG_PUBLIC_VISITORS_MAX": 2000,       # visitors kept in memory (the least recent idle one goes first)
    "PG_PUBLIC_VISITOR_TTL": 2 * 86400,   # an idle visitor's view is dropped after this (the session itself lasts)
    "PG_PUBLIC_EVENTS_PER_VISITOR": 500,
    "PG_LLM_BASE_URL": "http://127.0.0.1:8000/v1",
    "PG_LLM_MODEL": "qwen3.5-27b",
    "PG_LLM_MAX_TOKENS": 12000,
    "PG_SECRETS_FILE": "",
    "PG_TRUST_PROXY": "",                 # addresses (CIDRs) of the proxy whose forwarding headers are trusted
    "PG_PUBLIC_HOSTS": "",                # the public host names a POST's Origin may name (besides the Host header)
    "PG_CLIENT_IP_HEADERS": "cf-connecting-ip,x-real-ip,x-forwarded-for",
    "PG_COOKIE_SECURE": True,
    "PG_SESSION_DAYS": 7,
    "PG_LOGIN_FAILS": 8,                  # wrong passwords from one IP within PG_LOGIN_WINDOW before a lockout
    "PG_LOGIN_WINDOW": 900,
    "PG_LOGIN_LOCK_S": 900,
    "PG_PUBLIC_EXAMPLES": "",             # a JSON file of one-click examples (default: deploy/runpod/examples.json)
    "PG_PUBLIC_LOG": "",                  # the request log (default: <PG_DATA_DIR>/public/requests.log)
    "PG_REMOTE": False,                   # remote mode: Laya on the endpoint (core/remote_laya.py), no model loads here
    "PG_LAYA_REMOTE": "",                 # the Laya endpoint's id (lane S); set = remote mode
    "PG_WRITER_REMOTE": "",               # the Qwen endpoint's id: the writer goes through /run + /status (long calls)
    "PG_PUBLIC_DIAG": False,              # log the proxy's address and the names (not values) of forwarding headers
    "PG_PUBLIC_PRELOAD": True,            # in-process mode: load every installed model at start (no slow first page)
}


def _coerce(d, raw):
    if isinstance(d, bool):
        return str(raw).strip().lower() in ("1", "true", "yes", "on")
    if isinstance(d, int):
        return int(str(raw).strip())
    return str(raw)


def configure(env=None):
    """Read the settings (environment, else DEFAULTS). -> the settings dict."""
    env = os.environ if env is None else env
    c = {}
    for k, d in DEFAULTS.items():
        raw = env.get(k)
        c[k] = d if raw is None or str(raw).strip() == "" else _coerce(d, raw)
    remote = c["PG_REMOTE"] = bool(c["PG_REMOTE"] or c["PG_LAYA_REMOTE"])
    c["PG_PUBLIC_RUN_WORKERS"] = c["PG_PUBLIC_RUN_WORKERS"] or (64 if remote else 4)
    c["PG_PUBLIC_WRITER_PARALLEL"] = c["PG_PUBLIC_WRITER_PARALLEL"] or (32 if remote else 3)
    c["PG_PUBLIC_SHOTS_PARALLEL"] = c["PG_PUBLIC_SHOTS_PARALLEL"] or (4 if remote else 2)
    CFG.clear()
    CFG.update(c)
    return c


def product_name():
    return CFG.get("PG_PRODUCT_NAME") or "extractAI"


class Refused(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status = status


class SetupError(RuntimeError):
    pass


# ---------------------------------------------------------------- secrets

SECRET_NAMES = ("SCRAPE_DO_TOKEN", "DEMO_LLM_KEY", "DEMO_LAYA_KEY", "DEMO_PASSWORD_HASH", "DEMO_SESSION_SECRET")
SECRETS = {}


def read_secrets_file(path):
    """NAME=value lines (# comments). The file must be readable by its owner only (600) where the OS has modes."""
    st = os.stat(path)
    if os.name == "posix" and st.st_mode & 0o077:
        raise SetupError(f"the secrets file must be mode 600 (chmod 600 {path})")
    out = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip().removeprefix("export ").strip(), v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            if k in SECRET_NAMES and v:
                out[k] = v
    return out


def load_secrets(path=None, env=None):
    """The secrets file first, then the environment; the environment's copies are removed (no child process inherits
    them). Every value is registered with state.scrub. -> the names found (never the values)."""
    env = os.environ if env is None else env
    vals = {}
    path = path if path is not None else CFG.get("PG_SECRETS_FILE")
    if path:
        vals.update(read_secrets_file(path))
    for k in SECRET_NAMES:
        v = env.get(k)
        if v and k not in vals:
            vals[k] = v
        if k in env:
            env.pop(k, None)
    SECRETS.clear()
    SECRETS.update(vals)
    for v in vals.values():
        state.add_secret(v)
    return sorted(vals)


def secret(name):
    return SECRETS.get(name)


# ---------------------------------------------------------------- the password and the session

SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 14, 8, 1
WORDS = """
able acid acorn actor adult agent air album alley amber angle ankle apple april arch arena armor arrow atlas
autumn bacon badge baker bamboo banjo barn basil basin beach beacon bean beard bell berry bike bingo birch bison
blade blanket bloom blue board boat bolt bonus boot brass bread brick bridge brook brush bucket buffalo bunny
butter button cabin cable cactus camel camera canal candle canoe canvas canyon carbon cargo carpet carrot castle
cedar cello chalk charm cherry chess chili cider circle citrus clay cliff clock cloud clover coast cobalt cocoa
comet copper coral cotton cougar cove crane crayon cricket crystal cube cup curry daisy dawn delta desert diamond
dingo dolphin domino donut dove dragon drum dune eagle echo elbow elm ember engine falcon fern ferry fiddle field
fig finch fire flag flint flute fog forest fossil fox frost fudge galaxy garden garlic gecko gem giant ginger
glacier globe goat gold grape gravel guitar gull hammer harbor hazel heron hill honey hopper horizon hornet
iceberg igloo indigo island ivory jacket jade jaguar jasmine jelly jetty jewel jungle kayak kettle kiwi koala
ladder lagoon lake lantern laser lava lemon lily lime linen lion lizard llama lobster locket lotus lunar lynx
magnet mango maple marble meadow melon meteor mint mirror mocha monkey moon mosaic moss motor mountain muffin
nectar needle nickel noodle north nutmeg oak oasis ocean olive onion opal orange orbit orchid otter owl oyster
paddle palm panda paper parrot pasta peach pearl pebble pecan pencil pepper piano pickle pigeon pilot pine pixel
planet plum pocket polar pony poppy prism puffin pumpkin quartz quill rabbit radio rain raven reef ribbon river
robin rocket rose ruby saddle saffron sail salmon sand satin scarf seal shadow shell silver sketch sky slate sloth
snow socket sofa solar sparrow spice spider spoon spring spruce squid star stone storm sugar summit sun swan
table tango teapot tiger timber toast tomato topaz torch tower trail tulip tundra turtle twig umbrella valley
velvet violet volcano waffle walnut wave whale willow window winter wolf yacht yarrow zebra zephyr zinc
anchor apron attic avenue banner barrel beetle blossom bobcat bonnet bottle bramble breeze bronze bubble buckle
cabbage cannon caramel cashew cavern chapel cinder clam cobble compass cookie corner cradle crater crumb cupboard
dancer denim dimple dinner dragonfly drizzle eclipse elder emerald fairway fender fiber fiesta flannel flipper
fountain freckle gadget gallon garnet gazebo glimmer goblet granite gravy griddle hamlet harvest hedge helmet
hermit hollow hornbill husky icicle jigsaw jockey juniper kernel kitten lagoon latch lemur lilac lobby lumber
mantle marsh meadowlark mitten molasses mustang napkin nebula nugget oatmeal orchard paddock pantry parsley
pebble pelican pepperoni petal pinwheel pistachio plaza pollen porch potato pretzel puddle quiver raft raisin
ranch relish riddle rooster rubble saucer scallop seashell sequoia shamrock sherbet shovel shutter sierra
""".split()


def make_password():
    """Three words and two digits, e.g. maple-river-candle-47 (Python's secrets; about 32 bits)."""
    return "-".join(secrets.choice(WORDS) for _ in range(3)) + "-" + f"{secrets.randbelow(100):02d}"


def _b64(b):
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


def _unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def hash_password(pw, salt=None):
    salt = salt or secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32, maxmem=64 << 20)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${_b64(salt)}${_b64(h)}"


def check_password(pw, stored):
    """Constant-time check of a password against its stored scrypt hash. False on any malformed input."""
    try:
        algo, n, r, p, salt, want = str(stored).split("$")
        n, r, p = int(n), int(r), int(p)
        salt, want = _unb64(salt), _unb64(want)
    except (ValueError, TypeError):
        return False
    if algo != "scrypt" or not (2 ** 10 <= n <= 2 ** 17) or not (1 <= r <= 16) or not (1 <= p <= 4) or len(want) < 16:
        return False
    if not isinstance(pw, str) or not pw or len(pw) > 256:
        hashlib.scrypt(b"x", salt=salt, n=n, r=r, p=p, dklen=len(want), maxmem=64 << 20)  # the same time either way
        return False
    got = hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=len(want), maxmem=64 << 20)
    return hmac.compare_digest(got, want)


def cookie_name():
    return "__Host-xai_session" if CFG.get("PG_COOKIE_SECURE", True) else "xai_session"


def _skey():
    s = SECRETS.get("DEMO_SESSION_SECRET")
    if not s:
        raise SetupError("DEMO_SESSION_SECRET is missing from the secrets")
    return hashlib.sha256(b"extractai-session|" + s.encode("utf-8")).digest()


def make_session(now=None):
    """-> (cookie value, payload). The payload carries a new visitor id (128 random bits)."""
    now = int(now if now is not None else time.time())
    payload = {"v": 1, "vid": secrets.token_hex(16), "iat": now, "exp": now + int(CFG.get("PG_SESSION_DAYS", 7)) * 86400}
    body = _b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = _b64(hmac.new(_skey(), body.encode("ascii"), hashlib.sha256).digest())
    return f"{body}.{sig}", payload


def read_session(value, now=None):
    """The session's payload, or None (missing, malformed, a bad signature, expired)."""
    if not value or not isinstance(value, str) or len(value) > 800 or "." not in value:
        return None
    body, sig = value.rsplit(".", 1)
    try:
        want = _b64(hmac.new(_skey(), body.encode("ascii"), hashlib.sha256).digest())
    except (UnicodeEncodeError, SetupError):
        return None
    if not hmac.compare_digest(want.encode("ascii"), sig.encode("ascii", "replace")):
        return None
    try:
        p = json.loads(_unb64(body))
    except (ValueError, TypeError):
        return None
    if not isinstance(p, dict) or p.get("v") != 1 or not re.fullmatch(r"[0-9a-f]{32}", str(p.get("vid", ""))):
        return None
    if not isinstance(p.get("exp"), int) or p["exp"] < (now if now is not None else time.time()):
        return None
    return p


class LoginGuard:
    """Wrong passwords per IP: PG_LOGIN_FAILS within PG_LOGIN_WINDOW seconds lock the IP out for PG_LOGIN_LOCK_S.
    Right passwords never count. In memory only (no IP on disk)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.fails = {}     # ip -> deque of times
        self.locked = {}    # ip -> until
        self.inflight = {}  # ip -> sign-ins being checked now

    def begin(self, ip):
        """One sign-in at a time per address (a parallel burst would get its guesses in before the lockout)."""
        with self.lock:
            if self.inflight.get(ip, 0) >= 1:
                return False
            self.inflight[ip] = self.inflight.get(ip, 0) + 1
            return True

    def end(self, ip):
        with self.lock:
            n = self.inflight.get(ip, 0) - 1
            if n > 0:
                self.inflight[ip] = n
            else:
                self.inflight.pop(ip, None)

    def locked_for(self, ip, now=None):
        now = now if now is not None else time.time()
        with self.lock:
            until = self.locked.get(ip)
            if until and until > now:
                return int(until - now) + 1
            self.locked.pop(ip, None)
            return 0

    def failed(self, ip, now=None):
        now = now if now is not None else time.time()
        win, n, lock_s = CFG.get("PG_LOGIN_WINDOW", 900), CFG.get("PG_LOGIN_FAILS", 8), CFG.get("PG_LOGIN_LOCK_S", 900)
        with self.lock:
            dq = self.fails.setdefault(ip, collections.deque())
            dq.append(now)
            while dq and dq[0] < now - win:
                dq.popleft()
            if len(dq) >= n:
                self.locked[ip] = now + lock_s
                dq.clear()
            if len(self.fails) > 50000:  # a flood of addresses: keep memory bounded
                for k in list(self.fails)[:25000]:
                    self.fails.pop(k, None)

    def reset(self):
        with self.lock:
            self.fails.clear()
            self.locked.clear()
            self.inflight.clear()


LOGIN = LoginGuard()


# ---------------------------------------------------------------- the client's address (for the login lockout only)

def _nets(spec):
    out = []
    for part in (spec or "").replace(";", ",").split(","):
        part = part.strip()
        if part:
            try:
                out.append(ipaddress.ip_network(part, strict=False))
            except ValueError:
                pass
    return out


def _ip_of(s):
    try:
        return ipaddress.ip_address(str(s).strip().strip("[]"))
    except ValueError:
        return None


def trusted_proxy(peer):
    ip = _ip_of(peer)
    return bool(ip) and any(ip in n for n in _nets(CFG.get("PG_TRUST_PROXY")))


_DIAG = {"n": 0}


def client_ip(peer, headers):
    """The visitor's address: the forwarding header the proxy sets, read only when the connection comes from the proxy
    (PG_TRUST_PROXY); else the connection's own address."""
    if CFG.get("PG_PUBLIC_DIAG") and _DIAG["n"] < 5:
        _DIAG["n"] += 1
        names = sorted(k for k in headers.keys() if k.lower().startswith(("x-", "cf-", "forwarded", "true-client")))
        ip = _ip_of(peer)
        log_line("diag", peer=str(ip) if ip and not ip.is_global else "(a public address)", headers=",".join(names))
    if trusted_proxy(peer):
        for h in [x.strip().lower() for x in CFG.get("PG_CLIENT_IP_HEADERS", "").split(",") if x.strip()]:
            v = headers.get(h)
            if not v:
                continue
            if h == "x-forwarded-for":
                for x in reversed([p.strip() for p in v.split(",") if p.strip()]):
                    if _ip_of(x) and not trusted_proxy(x):
                        return str(_ip_of(x))
                continue
            if _ip_of(v):
                return str(_ip_of(v))
    return str(peer or "")


# ---------------------------------------------------------------- URLs: public hosts only

_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
_BAD_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback", "broadcasthost",
              "metadata", "metadata.google.internal", "instance-data"}
_BAD_TLDS = {"localhost", "local", "internal", "intranet", "lan", "home", "corp", "private", "arpa", "onion", "test",
             "invalid", "example", "localdomain", "home-network", "alt"}
_DNS = {}
_DNS_LOCK = threading.Lock()
_DNS_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=8, thread_name_prefix="dns")


def _resolve(host):
    return sorted({ai[4][0] for ai in socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)})


def resolve_public(host, timeout=4.0):
    """True when every address the name resolves to is public (cached 5 minutes). False: no answer, or a private,
    loopback, link-local or reserved address among them."""
    now = time.time()
    with _DNS_LOCK:
        hit = _DNS.get(host)
        if hit and hit[0] > now:
            return hit[1]
    try:
        addrs = _DNS_POOL.submit(_resolve, host).result(timeout=timeout)
        ok = bool(addrs) and all(_ip_of(a.split("%")[0]) and _ip_of(a.split("%")[0]).is_global for a in addrs)
    except Exception:
        ok = False
    with _DNS_LOCK:
        if len(_DNS) > 20000:
            _DNS.clear()
        _DNS[host] = (now + (300 if ok else 60), ok)
    return ok


def _host_problem(host):
    """None for a public host name or a public address literal; else why not."""
    ip = _ip_of(host)
    if ip is not None:
        return None if ip.is_global else "private, loopback, link-local and reserved addresses are not accepted"
    try:
        h = host.encode("idna").decode("ascii")
    except UnicodeError:
        return "the host name is not valid"
    labels = h.split(".")
    if len(labels) < 2 or not all(_LABEL.match(x) for x in labels) or not re.search(r"[a-z]", labels[-1]):
        return "a URL needs a public host name, like shop.example.com"
    if h in _BAD_NAMES or labels[-1] in _BAD_TLDS:
        return "this host name is not on the public internet"
    return None


def check_url(raw):
    """A visitor's URL -> the URL to fetch (normalised); raises Refused(400) with a plain reason."""
    if not isinstance(raw, str):
        raise Refused(400, "a URL must be text")
    u = raw.strip()
    cap = CFG.get("PG_PUBLIC_URL_MAX", 2000)
    if not u:
        raise Refused(400, "the URL is empty")
    if len(u) > cap:
        raise Refused(400, f"URLs are limited to {cap} characters here")
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in u):
        raise Refused(400, "a URL cannot contain spaces or control characters")
    try:
        p = urllib.parse.urlsplit(u)
        port = p.port
    except ValueError:
        raise Refused(400, "the URL cannot be read") from None
    scheme = p.scheme.lower()
    if scheme not in ("http", "https"):
        raise Refused(400, "only http and https URLs are accepted")
    if "@" in p.netloc or p.username is not None or p.password is not None:
        raise Refused(400, "URLs with a user name or password are not accepted")
    if port is not None and port != {"http": 80, "https": 443}[scheme]:
        raise Refused(400, "only the standard ports are accepted (80 for http, 443 for https)")
    host = (p.hostname or "").rstrip(".").lower()
    if not host:
        raise Refused(400, "the URL has no host")
    why = _host_problem(host)
    if why:
        raise Refused(400, why)
    ip = _ip_of(host)
    if ip is None:
        host = host.encode("idna").decode("ascii")
        if not resolve_public(host):
            raise Refused(400, "the host name does not resolve to a public address")
        netloc = host
    else:
        netloc = f"[{ip}]" if ip.version == 6 else str(ip)
    return urllib.parse.urlunsplit((scheme, netloc, p.path or "/", p.query, ""))


def public_fetch_ok(url):
    """For every second fetch (a backend endpoint through Scrape.do, a screenshot's CSS and images): public http(s)
    addresses on standard ports only. data: and blob: never leave the browser."""
    if url.startswith(("data:", "blob:", "about:")):
        return True
    try:
        p = urllib.parse.urlsplit(url)
        port = p.port
    except ValueError:
        return False
    scheme = p.scheme.lower()
    if scheme not in ("http", "https") or "@" in p.netloc:
        return False
    if port is not None and port != {"http": 80, "https": 443}[scheme]:
        return False
    host = (p.hostname or "").rstrip(".").lower()
    if not host or _host_problem(host):
        return False
    return _ip_of(host) is not None or resolve_public(host.encode("idna").decode("ascii"))


def same_site(a, b):
    """Do two host names belong to one site? (the same name, or one inside the other: shop.example.com and
    cdn.shop.example.com; never only a shared public suffix)."""
    a, b = (a or "").lower().removeprefix("www."), (b or "").lower().removeprefix("www.")
    if not a or not b:
        return False
    return a == b or a.endswith("." + b) or b.endswith("." + a)


# ---------------------------------------------------------------- the request log (no content, no IPs, no values)

_LOG_LOCK = threading.Lock()


def log_path():
    return CFG.get("PG_PUBLIC_LOG") or os.path.join(state.DATA, "public", "requests.log")


def log_line(kind, **fields):
    """One line: UTC time, kind, then key=value pairs (hosts, page types, routes, timings, outcomes only)."""
    parts = [time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), kind]
    for k, v in fields.items():
        if v is None:
            continue
        v = re.sub(r"\s+", " ", str(v))[:200]
        parts.append(f"{k}={v}")
    line = state.scrub(" ".join(parts))
    p = log_path()
    try:
        with _LOG_LOCK:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            if os.path.exists(p) and os.path.getsize(p) > 20 << 20:
                os.replace(p, p + ".1")
            with open(p, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except OSError:
        pass


class ScrubStream:
    """stdout / stderr with every secret scrubbed (tracebacks included)."""

    def __init__(self, inner):
        self.inner = inner

    def write(self, s):
        return self.inner.write(state.scrub(s))

    def flush(self):
        return self.inner.flush()

    def __getattr__(self, n):
        return getattr(self.inner, n)


# ---------------------------------------------------------------- visitors: runs, events, state

GLOBAL_TYPES = {"model.loading", "model.loaded", "model.unloaded"}
OTHER = "(a page another visitor ran)"
_URL_RE = re.compile(r"https?://[^\s\"'<>\\]+")


class Visitor:
    def __init__(self, vid):
        self.vid = vid
        self.runs = set()
        self.urls = set()
        self.hosts = set()
        self.keys = set()
        self.shots = set()
        self.events = collections.deque(maxlen=CFG.get("PG_PUBLIC_EVENTS_PER_VISITOR", 500))
        self.subs = []
        self.tally = state.Tally()
        self.seen = time.time()
        self.lock = threading.RLock()

    def knows_url(self, u):
        return u in self.urls

    def add_url(self, u):
        if isinstance(u, str) and u.startswith(("http://", "https://")):
            self.urls.add(u)
            h = (urllib.parse.urlsplit(u).hostname or "").lower().removeprefix("www.")
            if h:
                self.hosts.add(h)


VIS = collections.OrderedDict()
VLOCK = threading.RLock()
RUN_OWNER = {}


def visitor(vid):
    now = time.time()
    with VLOCK:
        v = VIS.get(vid)
        if v is None:
            v = VIS[vid] = Visitor(vid)
            _evict(now)
        else:
            VIS.move_to_end(vid)
        v.seen = now
        return v


def _evict(now):
    ttl, cap = CFG.get("PG_PUBLIC_VISITOR_TTL", 2 * 86400), CFG.get("PG_PUBLIC_VISITORS_MAX", 2000)
    busy = {j.vid for j in list(QUEUE) + list(RUNNING.values())}
    for vid in list(VIS):
        if len(VIS) <= cap and VIS[vid].seen > now - ttl:
            break
        v = VIS[vid]
        if v.subs or vid in busy:
            continue
        VIS.pop(vid, None)
        for r in v.runs:
            RUN_OWNER.pop(r, None)


def _clean(v, allowed):
    """Another visitor's URLs out of a value (a site-level event, an inspector answer)."""
    if isinstance(v, str):
        if v.startswith(("http://", "https://")):
            return v if v in allowed else OTHER
        if "://" in v:
            return _URL_RE.sub(lambda m: m.group(0) if m.group(0) in allowed else OTHER, v)
        return v
    if isinstance(v, list):
        return [_clean(x, allowed) for x in v]
    if isinstance(v, dict):
        return {k: _clean(x, allowed) for k, x in v.items()}
    return v


def on_event(ev):
    """BUS listener: route one event to the visitors who may see it (the run's owner; for a site-level event, every
    visitor who ran that key, with other visitors' URLs taken out; model loads to everyone)."""
    if not ENABLED:
        return
    rid = ev.get("run_id")
    with VLOCK:
        owner = RUN_OWNER.get(rid) if rid else None
        if owner is not None:
            v = VIS.get(owner)
            targets = [(v, True)] if v is not None else []
        elif ev.get("key"):
            targets = [(v, False) for v in VIS.values() if ev["key"] in v.keys]
        elif ev.get("type") in GLOBAL_TYPES:
            targets = [(v, False) for v in VIS.values() if v.subs]
        else:
            targets = []
    for v, owned in targets:
        _deliver(v, ev, owned)


def _deliver(v, ev, owned):
    with v.lock:
        if owned:
            d = ev.get("data") or {}
            if ev.get("key"):
                v.keys.add(ev["key"])
                v.hosts.add(str(ev["key"]).split("|")[0].lower().removeprefix("www."))
            if ev.get("type") in ("request.start", "result", "run.start"):
                for u in ([d.get("url")] + list(d.get("urls") or [])):
                    v.add_url(u)
            out = ev
        else:
            out = _clean(ev, v.urls)
        v.events.append(out)
        subs = list(v.subs)
    try:
        v.tally(out)
    except Exception:
        pass
    for loop, qu in subs:
        try:
            loop.call_soon_threadsafe(state._put, qu, out)
        except RuntimeError:
            pass


def subscribe(vid, loop, since=None):
    import asyncio
    v = visitor(vid)
    qu = asyncio.Queue()
    with v.lock:
        v.subs.append((loop, qu))
        back = [e for e in v.events if since is not None and e.get("seq", 0) > since]
    return qu, back


def unsubscribe(vid, qu):
    with VLOCK:
        v = VIS.get(vid)
    if v is None:
        return
    with v.lock:
        v.subs[:] = [(lp, x) for lp, x in v.subs if x is not qu]


def recent(vid, n=200):
    v = visitor(vid)
    with v.lock:
        return list(v.events)[-n:]


def state_view(vid):
    v = visitor(vid)
    out = v.tally.view()
    mine = [j for j in list(QUEUE) if j.vid == vid]
    running = [j for j in list(RUNNING.values()) if j.vid == vid]
    out["running"] = bool(mine or running)
    out["run_id"] = (running or mine or [None])[0].id if (running or mine) else None
    out["mock"] = MOCK
    out["public"] = True
    if mine:
        q = list(QUEUE)
        out["queue"] = {"position": q.index(mine[0]) + 1, "waiting": len(q), "running": len(RUNNING)}
    else:
        out["queue"] = {"position": 0, "waiting": len(QUEUE), "running": len(RUNNING)}
    return out


# ---------------------------------------------------------------- the queue

class Job:
    def __init__(self, vid, urls, page_type="auto", repeat=1):
        self.id = f"run-{time.strftime('%H%M%S')}-{secrets.token_hex(6)}"
        self.vid = vid
        self.urls = list(urls)
        self.page_type = page_type or "auto"
        self.repeat = repeat
        self.stop = threading.Event()
        self.created = time.time()


QUEUE = collections.deque()
QCOND = threading.Condition()
RUNNING = {}
WORKERS = []


def submit(job):
    """Queue a run. -> {"position", "ahead"} (position 1 = next to start)."""
    v = visitor(job.vid)
    with VLOCK:
        RUN_OWNER[job.id] = job.vid
        v.runs.add(job.id)
    for u in job.urls:
        v.add_url(u)
    with QCOND:
        QUEUE.append(job)
        pos = len(QUEUE)
        ahead = max(0, pos - 1 - max(0, len(WORKERS) - len(RUNNING)))
        QCOND.notify()
    _ensure_workers()
    return {"position": pos, "ahead": ahead}


def stop_visitor(vid):
    """Stop the visitor's runs: queued ones leave the queue, running ones stop after their current page."""
    stopped = False
    with QCOND:
        for j in [j for j in QUEUE if j.vid == vid]:
            QUEUE.remove(j)
            state.BUS.emit("run.stopped", {"by": "user", "done": 0, "queued": True}, run_id=j.id)
            stopped = True
    for j in list(RUNNING.values()):
        if j.vid == vid:
            j.stop.set()
            stopped = True
    return stopped


def _ensure_workers():
    n = CFG.get("PG_PUBLIC_RUN_WORKERS", 4)
    with QCOND:
        alive = [t for t in WORKERS if t.is_alive()]
        WORKERS[:] = alive
        while len(WORKERS) < n:
            t = threading.Thread(target=_worker, daemon=True, name=f"pub-run-{len(WORKERS)}")
            WORKERS.append(t)
            t.start()


def _worker():
    while True:
        with QCOND:
            while not QUEUE:
                QCOND.wait()
            job = QUEUE.popleft()
            RUNNING[job.id] = job
        try:
            RUNNER(job)
        except Exception as e:  # a run never takes its worker down
            state.BUS.emit("error", {"stage": "run", "message": state.scrub(f"{type(e).__name__}: {e}")[:300]},
                           run_id=job.id)
            state.BUS.emit("run.done", {"requests": len(job.urls) * job.repeat, "ok": 0}, run_id=job.id)
        finally:
            RUNNING.pop(job.id, None)


# ---------------------------------------------------------------- one run

def _mock_run(job):
    from . import mock
    with _MOCK_LOCK:
        state.BUS.emit("run.reset", {"why": "new replay"}, run_id=job.id)
        mock.PLAYER.start(job.id, speed=4.0, loop=False)
        while mock.PLAYER.running:
            if job.stop.is_set():
                mock.PLAYER.stop()
                break
            time.sleep(0.2)


_MOCK_LOCK = threading.Lock()


def fetch(url):
    """One page through Scrape.do (minimal's fetcher: plain, then super when blocked). Raises Refused."""
    from . import live
    m = live.boot()
    t0 = time.time()
    try:
        f = m.fetcher.fetch(url)
    except m.fetcher.FetchError as e:
        raise Refused(502, state.scrub(f"the page could not be fetched: {e}")[:300]) from None
    return {"html": f["html"], "source": "scrape.do", "ms": int((time.time() - t0) * 1000),
            "bytes": len(f["html"].encode("utf-8", "replace")), "level": f.get("level"), "status": f.get("status")}


def list_view(res, url):
    """A small view of a list page's answer for the page: the main lists' first entries."""
    data = res.get("data") or {}
    lists = []
    for L in (data.get("lists") or [])[:4]:
        items = L.get("items") or []
        rows = []
        for it in items[:15]:
            fl = it.get("fields") or {}
            row = {k: fl.get(k) for k in ("title", "price", "currency", "url", "rating", "image") if fl.get(k) not in (None, "", [])}
            if it.get("type"):
                row["type"] = it["type"]
            rows.append(row)
        lists.append({"role": L.get("role"), "n": len(items), "confidence": L.get("confidence"), "items": rows})
    return {"entity": data.get("entity"), "confidence": res.get("confidence"), "engine": res.get("engine"),
            "lists": lists, "pagination": data.get("pagination") or {}}


def parse_listing(html, url, page_type="listing_page"):
    """A list page: minimal's listing engine here (in-process), or the remote Laya endpoint (remote mode)."""
    from . import live
    if REMOTE and live.REMOTE is not None:
        return live.REMOTE.listing(html, url, page_type)
    m = live.boot()
    import importlib
    L = importlib.import_module("mcore.listing")
    live.ensure("listing_page")
    with live.PARSE_LOCK:
        return L.parse(html, url, page_type)


def _listing_live():
    from . import live
    return live.why_not_live("listing_page") is None


def type_name(pt):
    """A page type's name as the page shows it (models list), e.g. vehicle_listing -> "Vehicle ad"."""
    return next((m.get("name") for m in state.MODELS if m["id"] == pt), None) or str(pt).replace("_", " ")


def type_live(pt):
    """True when pages of type `pt` can be read on this host: its pack is installed (remote mode: the endpoint
    decides). A pack that lands later counts at once (the check reads the models folder each time)."""
    from . import live
    return live.why_not_live(pt) is None


def run_job(job):
    """One visitor's run: every URL through Scrape.do, then minimal's tier-2 path (key, route, Laya, stack, writer,
    checks, K) or, for a list page, the listing engine. The events carry the run's id: only its owner sees them."""
    if MOCK:
        return _mock_run(job)
    from . import live
    m = live.boot()
    cfg = state.get_config()
    run_id = job.id
    auto = job.page_type in (None, "auto")
    jobs = [u for _ in range(job.repeat) for u in job.urls]
    hosts = sorted({(urllib.parse.urlsplit(u).hostname or "").removeprefix("www.") for u in job.urls})
    state.BUS.emit("run.start", {"urls": jobs[:200], "requests": len(jobs), "page_type": job.page_type, "sites": hosts,
                                 "config": cfg["autoparser"]}, run_id=run_id)
    listing_ok = _listing_live()

    def served(pt):
        return pt in live.SID and live.why_not_live(pt) is None
    n_by_key, done = {}, 0
    for i, url in enumerate(jobs):
        if job.stop.is_set():
            state.BUS.emit("run.stopped", {"by": "user", "done": done}, run_id=run_id)
            log_line("run", outcome="stopped", pages=len(jobs), done=done)
            return
        rq = f"{run_id}:r{i + 1:03d}"
        live.REQ.run_id, live.REQ.rid, live.REQ.key, live.REQ.mid, live.REQ.router, live.REQ.auto = \
            run_id, rq, None, None, None, auto
        host = (urllib.parse.urlsplit(url).hostname or "").removeprefix("www.")
        t0, outcome, pt, route, tm = time.time(), "ok", None, None, {}
        try:
            state.BUS.emit("request.start", {"url": url, "host": host, "page_type": job.page_type}, run_id=run_id,
                           request_id=rq)
            f = fetch(url)
            tm["fetch"] = f["ms"]
            state.BUS.emit("fetch.done", {k: f[k] for k in ("source", "ms", "bytes", "level")}, run_id=run_id,
                           request_id=rq)
            if not auto and job.page_type == "listing_page":
                if not listing_ok:
                    raise live.Refused(501, "list pages are not in this demo yet")
                status, body = 200, {"listing": "listing_page", "_html": f["html"],
                                     "metadata": {"page_type": "listing_page", "resolution": {"chosen_by": "given"}}}
            elif auto:
                live.CAP.emit = (run_id, rq, None, None)
                try:
                    status, body = m.service.scrape(url, "auto", html=f["html"], served=served,
                                                    listing=(lambda p: p == "listing_page") if listing_ok else None)
                finally:
                    live.CAP.rec, live.CAP.emit = None, None
            else:
                mid = job.page_type
                state.BUS.emit("router.scores", {"used": False, "pick": None, "confidence": None, "scores": {},
                                                 "note": "a page type was given: the router was not asked",
                                                 "page_type": mid}, run_id=run_id, request_id=rq)
                live._check_model(mid, cfg)
                live.ensure(mid)
                live.CAP.emit = (run_id, rq, None, mid)
                try:
                    status, body = m.service.scrape(url, live.ptype(mid), html=f["html"])
                finally:
                    live.CAP.rec, live.CAP.emit = None, None
            meta = (body or {}).get("metadata") or {}
            if status == 200 and (body or {}).get("listing"):
                pt, route = "listing_page", "listing"
                key = f"{host}|listing_page|list"
                r = getattr(live.REQ, "router", None)
                res_meta = meta.get("resolution") or {}
                state.BUS.emit("router.scores", {
                    "used": bool(r), "pick": "listing_page", "page_type": "listing_page",
                    "confidence": (r or {}).get("confidence"), "scores": (r or {}).get("scores") or {},
                    "ms": (r or {}).get("ms"), "chosen_by": res_meta.get("chosen_by") or ("router" if r else "given"),
                    "key": key}, run_id=run_id, request_id=rq, key=key)
                t1 = time.time()
                res = parse_listing(body["_html"], url, body["listing"])
                tm["listing"] = int((time.time() - t1) * 1000)
                n_by_key[key] = n_by_key.get(key, 0) + 1
                lv = list_view(res, url)
                state.BUS.emit("result", {"route": "listing", "page_type": "listing_page", "url": url, "key": key,
                                          "data": {"entity": lv["entity"], "lists": len(lv["lists"]),
                                                   "entries": sum(x["n"] for x in lv["lists"]),
                                                   "confidence": lv["confidence"], "engine": lv["engine"]},
                                          "list_view": lv, "state": "listing", "n": n_by_key[key],
                                          "timings_ms": {"fetch": tm.get("fetch"), "listing": tm["listing"]},
                                          "ms": tm["listing"], "chosen_by": res_meta.get("chosen_by") or "router",
                                          "template": 1}, run_id=run_id, request_id=rq, key=key)
                done += 1
                continue
            key = meta.get("key") or getattr(live.REQ, "key", None)
            view = live._resolution_view(meta)
            pt = meta.get("page_type")
            if status == 422:
                route, outcome = "none", "not a page type"
                state.BUS.emit("result", {"route": "none", "data": {}, "note": "not one of the page types", "url": url,
                                          **view}, run_id=run_id, request_id=rq)
                continue
            if status != 200:
                outcome = f"status {status}"
                msg = (body or {}).get("error")
                if status == 503 and meta.get("looks_like") == "reviews":
                    msg = "the page looks like a reviews page: reviews are not in this demo yet"
                elif status == 503 and meta.get("looks_like"):  # the router's type has no model on this host yet
                    msg = f"the page looks like {type_name(meta['looks_like'])}: not in this demo yet"
                elif isinstance(msg, str) and msg.endswith(": not in this demo yet"):  # the endpoint lacks the pack
                    msg = msg.split("Laya failed: ", 1)[-1]
                state.BUS.emit("error", {"stage": "scrape", "message": msg, "status": status, "url": url, **view},
                               run_id=run_id, request_id=rq, key=key)
                continue
            route = meta.get("route")
            n_by_key[key] = n_by_key.get(key, 0) + 1
            state.BUS.emit("result", {"route": route, "version": meta.get("parser_version"),
                                      "data": body.get("data"), "confidence": meta.get("fieldConfidence"),
                                      "source": meta.get("sources"), "ms": meta.get("ms"), "state": meta.get("state"),
                                      "k": meta.get("K"), "overlap": meta.get("overlap"), "n": n_by_key[key],
                                      "url": url, **view}, run_id=run_id, request_id=rq, key=key)
            ms = meta.get("ms") if isinstance(meta.get("ms"), dict) else {}
            tm.update({k: v for k, v in ms.items() if isinstance(v, (int, float))})
            done += 1
        except (Refused, live.Refused) as e:
            outcome = f"refused {e.status}"
            state.BUS.emit("error", {"stage": "request", "message": state.scrub(str(e))[:300], "status": e.status,
                                     "url": url}, run_id=run_id, request_id=rq, key=getattr(live.REQ, "key", None))
        except Exception as e:
            outcome = f"error {type(e).__name__}"
            state.BUS.emit("error", {"stage": "request", "message": state.scrub(f"{type(e).__name__}: {e}")[:300],
                                     "url": url}, run_id=run_id, request_id=rq, key=getattr(live.REQ, "key", None))
        finally:
            try:
                parts = {f"{k}_ms": round(v) for k, v in tm.items() if k != "total" and isinstance(v, (int, float))}
                log_line("page", host=host, type=pt or job.page_type, route=route, outcome=outcome,
                         total_ms=int((time.time() - t0) * 1000), **parts)
            except Exception:  # the log never takes a run down
                pass
    v = visitor(job.vid)
    state.BUS.emit("run.done", {"requests": len(jobs), "ok": done, **v.tally.view()["counters"]}, run_id=run_id)


RUNNER = run_job


# ---------------------------------------------------------------- the locked config and the writer

def locked_config():
    """The one config public mode runs with (POST /pg/config is not a public route)."""
    lad = [int(x) for x in str(CFG.get("PG_PUBLIC_K_LADDER", "5,10,25,50")).split(",") if x.strip()]
    k = int(CFG.get("PG_PUBLIC_K_START", 5))
    if k not in lad:
        lad = sorted(set(lad + [k]))
    shots = int(CFG.get("PG_PUBLIC_SHOTS", 2))
    return {
        "router": {"enabled": True}, "models": {m["id"]: True for m in state.MODELS}, "use_markup": True,
        "fetch": {"mode": "live"},
        "autoparser": {"n_learn": int(CFG.get("PG_PUBLIC_N_LEARN", 3)), "k_start": k, "k_ladder": lad,
                       "double_check": {"enabled": False, "at_request": None, "method": "both"},
                       "screenshots": {"enabled": shots > 0, "pages": max(1, shots)}},
        "llm": {"provider": "local", "models": {"local": CFG.get("PG_LLM_MODEL")}, "base_url": CFG.get("PG_LLM_BASE_URL"),
                "effort": "high", "max_output_tokens": int(CFG.get("PG_LLM_MAX_TOKENS", 12000)), "local_thinking": False,
                "max_images": 2},
        "replay": {"speed": 1.0, "loop": False},
    }


def public_config_view():
    """GET /pg/config in public mode: what the page needs to draw itself (no URLs of our servers, no keys)."""
    c = locked_config()
    return {"router": c["router"], "models": c["models"], "use_markup": c["use_markup"], "fetch": c["fetch"],
            "autoparser": c["autoparser"], "public": True,
            "llm": {"provider": "local", "models": {"local": c["llm"]["models"]["local"]},
                    "keys": {p: None for p in state.PROVIDERS}}}


WRITER_CALLS = {"n": 0, "secs": 0.0}
_REMOTE_MOD = {"m": None}   # core/remote_laya.py once imported (remote mode, or the remote writer)
_NOT_HERE = re.compile(r"^\s*([a-z_]+): (not installed|no pack yet|no models folder|the models folder)")


class _PublicRemote:
    """live.REMOTE in public mode: lane S's module as it is, except that a refusal for a model whose pack has not
    landed on the endpoint yet (the operator's install hint) reaches the visitor as "<type>: not in this demo yet"."""

    def __init__(self, mod):
        self._m = mod

    def __getattr__(self, name):
        return getattr(self._m, name)

    def _call(self, fn, *a, **k):
        try:
            return fn(*a, **k)
        except Exception as e:
            hit = _NOT_HERE.match(str(e))
            if not hit:
                raise
            msg = f"{type_name(hit.group(1))}: not in this demo yet"
            try:
                err = type(e)(msg)
            except Exception:
                err = RuntimeError(msg)
            raise err from None

    def parse(self, html, url, page_type, use_markup=None):
        return self._call(self._m.parse, html, url, page_type, use_markup=use_markup)

    def router(self, html, url):
        return self._call(self._m.router, html, url)

    def listing(self, html, url, page_type="listing_page"):
        return self._call(self._m.listing, html, url, page_type)


def _writer_call(kw, page_type=None, phase=None):
    from . import live, providers
    cfg = locked_config()
    t0 = time.time()
    post = None
    if CFG.get("PG_WRITER_REMOTE") and _REMOTE_MOD.get("m") is not None:  # the Qwen endpoint's /run + /status
        rl = _REMOTE_MOD["m"]
        post = lambda url, body, headers, who: rl.writer_call(body)  # noqa: E731
    try:
        msg, usage = providers._local(kw, cfg, SECRETS.get("DEMO_LLM_KEY"), post=post)
    except Exception as e:
        log_line("writer", type=page_type, phase=phase, outcome=f"error {type(e).__name__}",
                 secs=round(time.time() - t0, 1))
        raise
    secs = round(time.time() - t0, 1)
    WRITER_CALLS["n"] += 1
    WRITER_CALLS["secs"] += secs
    log_line("writer", type=page_type, phase=phase, outcome="ok", secs=secs, tokens_in=usage.get("tokens_in"),
             tokens_out=usage.get("tokens_out"))
    live._on_writer_call("local", msg, usage, phase, secs)
    return msg, usage


def install_writer(m):
    m.writer.PROVIDER = _writer_call
    m.writer.secret = lambda name: None


def apply_settings(m):
    from . import live
    m.settings.update({**live._settings_from(locked_config()), "BACKEND_CHECK": "off", "ENDPOINT_FIRST": False,
                       "SCRAPEDO_ESCALATE": True}, persist=False)


# ---------------------------------------------------------------- guards on minimal's second fetches

def guard_fetcher(m):
    """minimal's fetcher with the server's token (never this machine's direct fetch), and every Scrape.do call only for
    a public address. A backend endpoint (core/backend.py) is built from a sample page's own scheme and host, so it
    stays on the page's site by construction; this guard holds even if that ever changed."""
    f = m.fetcher
    orig = getattr(f, "_pg_scrapedo_get", None) or f.scrapedo_get

    def scrapedo_get(url, extra=None):
        if not public_fetch_ok(url):
            raise f.FetchError("refused: not a public address")
        return orig(url, extra)
    f.scrapedo_get = scrapedo_get
    f.secret = lambda name: SECRETS.get(name) if name == "SCRAPE_DO_TOKEN" else None
    try:
        from mcore import secrets_env
        for k, v in SECRETS.items():
            secrets_env._cache[("<public secrets>", k)] = v  # minimal's own redact() masks them too
    except Exception:
        pass


class _GuardedContext:
    def __init__(self, ctx):
        self._ctx = ctx

    def route(self, pattern, handler, *a, **k):
        def guarded(route):
            if not public_fetch_ok(route.request.url):
                return route.abort()
            return handler(route)
        return self._ctx.route(pattern, guarded, *a, **k)

    def __getattr__(self, n):
        return getattr(self._ctx, n)


class _GuardedBrowser:
    def __init__(self, b):
        self._b = b

    def new_context(self, *a, **k):
        k["java_script_enabled"] = False  # the page's own scripts never run (outlines are drawn by page.evaluate)
        ctx = self._b.new_context(*a, **k)
        return _GuardedContext(ctx)

    def __getattr__(self, n):
        return getattr(self._b, n)


def guard_screenshots():
    """The screenshot browser (minimal/engine/page_shot.py, used by the writer's review): no page script runs, and its
    CSS, images and fonts load only from public addresses."""
    import page_shot  # minimal/engine, on sys.path once minimal is booted
    if getattr(page_shot.Shooter, "_pg_guarded", False):
        return
    orig_enter = page_shot.Shooter.__enter__

    def __enter__(self):
        r = orig_enter(self)
        self._browser = _GuardedBrowser(self._browser)
        return r
    page_shot.Shooter.__enter__ = __enter__
    page_shot.Shooter._pg_guarded = True


# ---------------------------------------------------------------- the page

# The map's tooltips where public mode differs from the private playground (ui/play/tooltips.json stays the source;
# public_routes serves it with these entries replaced). Each stays 1 to 3 sentences, true to the code, with sources.
TIPS_PUBLIC = {
    "fetch": {"title": "Fetch", "text": "The page's HTML comes in. In this demo every page is fetched through Scrape.do: "
              "one call, and one more with its super proxy when the first answer looks blocked; the demo's own server "
              "never fetches a page directly.",
              "sources": ["playground/core/public.py (fetch, guard_fetcher)", "minimal/core/fetcher.py:82-95"]},
    "writer": {"title": "Parser writer", "text": "A language model writes the site's parser from the samples: each page's "
               "URL, Laya's answers with their confidences, the page's JSON-LD and reduced HTML. It returns a declarative "
               "JSON spec, an ordered list of sources per field; nothing it writes runs as code. In this demo the writer "
               "is the open model Qwen3.5-27B, served by vLLM.",
               "sources": ["minimal/core/writer.py:62-95", "minimal/core/parser_runtime.py:1-22",
                           "playground/core/public.py (locked_config, _writer_call)"]},
    "model.listing_page": {"title": "List pages", "text": "Reads every list on a search, category or results page, entry "
                           "by entry, with ads marked. Rules find the groups of repeated cards and a Laya model decides "
                           "per card whether it is an entry and whether it is an ad. In this demo minimal's listing engine "
                           "reads each list page; no per-site parser is written for them.",
                           "sources": ["minimal/core/listing.py:1-15", "minimal/README.md#Listing pages",
                                       "playground/core/public.py (parse_listing)"]},
    "model.reviews": {"title": "Reviews", "text": "Reads a page of customer reviews: one record per review with author, "
                      "rating, date and text. It has no Laya model, and minimal's service does not call it yet: reviews "
                      "pages are not in this demo.",
                      "sources": ["docs/MODELS.md#What each model reads (fields)", "playground/core/live.py:57-59"]},
    "manual": {"title": "Page type", "text": "The page type you picked reads every request of your run, and the router's "
               "scores stay empty. Page type Auto lets the router decide again."},
}


def tooltips_json(raw):
    """ui/play/tooltips.json with TIPS_PUBLIC's entries in place."""
    d = json.loads(raw)
    entries = d.get("entries") if isinstance(d.get("entries"), dict) else d
    for k, v in TIPS_PUBLIC.items():
        if k in entries:
            entries[k] = {**entries[k], **v}
    return d


def load_examples():
    p = CFG.get("PG_PUBLIC_EXAMPLES") or os.path.join(DEPLOY, "examples.json")
    try:
        with open(p, encoding="utf-8") as f:
            ex = json.load(f)
    except (OSError, ValueError):
        return []
    out = []
    for e in ex.get("examples") or []:
        urls = [u for u in e.get("urls") or [] if isinstance(u, str) and u.startswith("https://")]
        if e.get("model") and not MOCK and not type_live(e["model"]):
            continue  # its model is not on this host (yet): the button would only say "not in this demo yet"
        if urls and e.get("label"):
            out.append({"label": str(e["label"])[:40], "type": str(e.get("type") or "auto"), "site": str(e.get("site") or ""),
                        "urls": urls[:10]})
    return out


def _replace(html, old, new, count=1):
    if old not in html:
        raise SetupError(f"the page changed: {old[:60]!r} is not in index.html any more")
    return html.replace(old, new, count)


# extractAI's brand (direction B "Convert" in Scrape.do colours, ui/shared/brand/extractai/): the -light files are for
# light backgrounds, the -dark ones for dark backgrounds; the page's theme (data-theme) or the system's (login) picks.
FAVICONS = ('<link rel="icon" href="/shared/brand/extractai/mark-light.svg" type="image/svg+xml">\n'
            '<link rel="icon" href="/shared/brand/extractai/mark-dark.svg" type="image/svg+xml" '
            'media="(prefers-color-scheme: dark)">\n'
            '<link rel="icon" href="/shared/brand/extractai/mark-light-32.png" type="image/png" sizes="32x32">\n'
            '<link rel="icon" href="/shared/brand/extractai/mark-light-16.png" type="image/png" sizes="16x16">')
LOCKUP = ('<img class="xai-lockup logo-on-light" src="/shared/brand/extractai/lockup-light.svg" alt="{name}" '
          'width="130" height="28"><img class="xai-lockup logo-on-dark" src="/shared/brand/extractai/lockup-dark.svg" '
          'alt="{name}" width="130" height="28">')


def page_html(raw, nonce):
    """The repo's page (ui/play/index.html) as public mode serves it: the product name, noindex, no settings and no
    reset, the examples, honest words in the footer, and a nonce on each inline script (the CSP allows no other)."""
    name = htmllib.escape(product_name())
    h = raw
    h = _replace(h, '<html lang="en" data-theme="light">', '<html lang="en" data-theme="light" class="pg-public">')
    h = _replace(h, "<title>Laya playground · Scrape.do</title>",
                 f'<title>{name} · Scrape.do</title>\n<meta name="robots" content="noindex, nofollow">'
                 f'\n<meta name="pg-public" content="1">')
    h = _replace(h, '<link rel="icon" href="/shared/brand/mark.svg" type="image/svg+xml">', FAVICONS)
    h = _replace(h, '<a class="top-brand" href="/" title="Laya playground">',
                 f'<a class="top-brand xai-brand" href="/" title="{name} by Scrape.do">{LOCKUP.format(name=name)}'
                 '<span class="xai-by">by</span>')
    h = _replace(h, '<img class="logo logo-on-light" src="/shared/brand/logo.svg" alt="Scrape.do" width="128" height="25">',
                 '<img class="logo xai-sdo logo-on-light" src="/shared/brand/logo.svg" alt="Scrape.do" width="84" height="16">')
    h = _replace(h, '<img class="logo logo-on-dark" src="/shared/brand/logo-light.svg" alt="Scrape.do" width="128" height="24">',
                 '<img class="logo xai-sdo logo-on-dark" src="/shared/brand/logo-light.svg" alt="Scrape.do" width="84" height="16">')
    h = _replace(h, '<span class="top-name">Laya playground</span>', '')
    h = _replace(h, '<button class="btn ghost" id="btn-settings" type="button"',
                 '<button class="btn ghost" id="btn-settings" type="button" hidden')
    h = _replace(h, '<button class="btn icon" id="btn-reset" type="button"', '<button class="btn icon" id="btn-reset" type="button" hidden')
    h = _replace(h, 'title="Laya reads the first URL once, right away; nothing is stacked"',
                 'title="Read the first URL once (it joins the queue like a run)"')
    h = _replace(h, '<input type="number" id="run-repeat" min="1" max="50" value="1" inputmode="numeric">',
                 f'<input type="number" id="run-repeat" min="1" max="{int(CFG.get("PG_PUBLIC_MAX_REPEAT", 10))}" value="1" inputmode="numeric">')
    h = _replace(h, "<span>Local playground: pages, keys and results stay on this machine.</span>",
                 "<span>Live demo: pages are fetched through Scrape.do. Your runs are visible to you only; the "
                 "parsers the system learns for each site are shared.</span>")
    ex = load_examples()
    if ex:
        chips = "".join(
            f'<button type="button" class="btn small ghost exbtn" data-example-urls="{htmllib.escape(" ".join(e["urls"]))}"'
            f' data-example-type="{htmllib.escape(e["type"])}" title="Run {len(e["urls"])} page'
            f'{"s" if len(e["urls"]) > 1 else ""} of {htmllib.escape(e["site"])}">{htmllib.escape(e["label"])}'
            f'<span class="exsite">{htmllib.escape(e["site"])}</span></button>' for e in ex)
        h = _replace(h, '<p class="dock-note hint" id="add-note" aria-live="polite"></p>\n      </div>',
                     '<p class="dock-note hint" id="add-note" aria-live="polite"></p>\n      </div>\n'
                     f'      <div class="examples" id="pub-examples" role="group" aria-label="Examples: one click runs them">'
                     f'<span class="exlbl">Try one:</span>{chips}</div>')
    h = re.sub(r"<script>", f'<script nonce="{nonce}">', h)
    return h


def login_html(error=None, name=None):
    name = htmllib.escape(name or product_name())
    err = f'<p class="err" role="alert">{htmllib.escape(error)}</p>' if error else ""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<meta name="color-scheme" content="light dark">
<title>{name} · sign in</title>
{FAVICONS}
<link rel="stylesheet" href="/shared/sdo.css">
<style>
  body {{ min-height: 100vh; display: grid; place-items: center; padding: 24px; }}
  .card {{ width: min(420px, 100%); background: var(--surface); border: 1px solid var(--line); border-radius: 22px; padding: 28px 28px 24px; box-shadow: var(--shadow); }}
  .brand {{ display: flex; align-items: center; gap: 8px; margin-bottom: 20px; flex-wrap: wrap; }}
  .brand img {{ display: block; }}
  .brand .lockup {{ width: 149px; height: 32px; }}
  .brand .sdo {{ width: 84px; height: 16px; margin-top: 4px; }}
  .brand .by {{ font: 500 13px var(--font); color: var(--ink-2); margin: 4px 0 0 6px; }}
  .logo-dark {{ display: none !important; }}
  @media (prefers-color-scheme: dark) {{ :root {{ --bg: #1E1E1E; --surface: #262626; --ink: #EDEDED; --ink-2: #A8A8A8; --line: #383838; --line-ctl: #7A7A7A; --btn-bg: #AFC0FF; --btn-ink: #0D004B; --focus: #AFC0FF; color-scheme: dark; }} .logo-light {{ display: none !important; }} .logo-dark {{ display: block !important; }} }}
  h1 {{ font: 600 22px/30px var(--font); margin: 0 0 6px; letter-spacing: -.02em; }}
  p.sub {{ margin: 0 0 18px; color: var(--ink-2); }}
  label {{ display: block; font-weight: 600; margin-bottom: 6px; }}
  input {{ width: 100%; height: 44px; border-radius: 12px; border: 1px solid var(--line-ctl); background: var(--surface); padding: 0 14px; font: 15px var(--mono); }}
  input:focus {{ outline: 2px solid var(--focus); outline-offset: 2px; }}
  button {{ margin-top: 14px; width: 100%; height: 44px; border: 0; border-radius: 12px; background: var(--btn-bg); color: var(--btn-ink); font: 600 15px var(--font); cursor: pointer; }}
  button:focus-visible {{ outline: 2px solid var(--focus); outline-offset: 2px; }}
  .err {{ margin: 0 0 14px; padding: 10px 12px; border-radius: 10px; border: 1px solid var(--bad-mark); color: var(--ink); }}
  .foot {{ margin: 16px 0 0; font-size: 13px; color: var(--ink-2); }}
</style>
</head>
<body>
<main class="card">
  <div class="brand"><img class="lockup logo-light" src="/shared/brand/extractai/lockup-light.svg" alt="{name}" width="149" height="32"><img class="lockup logo-dark" src="/shared/brand/extractai/lockup-dark.svg" alt="{name}" width="149" height="32"><span class="by">by</span><img class="sdo logo-light" src="/shared/brand/logo.svg" alt="Scrape.do" width="84" height="16"><img class="sdo logo-dark" src="/shared/brand/logo-light.svg" alt="Scrape.do" width="84" height="16"></div>
  <h1>Try {name}</h1>
  <p class="sub">The live demo is open to invited testers. Enter the password you were given.</p>
  {err}
  <form method="post" action="/login" autocomplete="off">
    <label for="pw">Password</label>
    <input id="pw" name="password" type="password" autocomplete="current-password" required maxlength="256" autofocus>
    <button type="submit">Sign in</button>
  </form>
  <p class="foot">Pages you try are fetched through Scrape.do and read by the {name} models. Your runs are visible to you only.</p>
</main>
</body>
</html>"""


# ---------------------------------------------------------------- the site inspector, per visitor

def inspector_filter(path, data, vid):
    """The inspector's answer for this visitor only: their sites, their requests, the screenshots of their pages.
    -> the filtered data, or None when the visitor may not see it (404)."""
    v = visitor(vid)
    allowed = v.urls
    parts = [p for p in path.split("/") if p]
    if path == "/pg/sites":
        sites = [s for s in (data.get("sites") or []) if str(s.get("host", "")).lower().removeprefix("www.") in v.hosts]
        return _clean({**data, "sites": sites, "recorded": None}, allowed)
    if len(parts) >= 3 and parts[:2] == ["pg", "sites"] and parts[2] != "fold":
        host = urllib.parse.unquote(parts[2]).lower().removeprefix("www.")
        if host not in v.hosts:
            return None
        if len(parts) == 4 and parts[3] == "requests":
            data = {**data, "requests": [r for r in data.get("requests") or [] if r.get("url") in allowed]}
        data = _drop_foreign(data, allowed)
        _note_shots(v, data)
        return _clean(data, allowed)
    if len(parts) == 3 and parts[:2] == ["pg", "requests"]:
        if data.get("url") not in allowed:
            return None
        data = _drop_foreign(data, allowed)
        _note_shots(v, data)
        return _clean(data, allowed)
    return None


def _has_shot(o):
    if isinstance(o, str):
        return o.startswith("/pg/inspect/shots/")
    if isinstance(o, list):
        return any(_has_shot(x) for x in o)
    if isinstance(o, dict):
        return any(_has_shot(x) for x in o.values())
    return False


def _drop_foreign(o, allowed):
    """A record of another visitor's page that carries a screenshot (a dict whose page_url, or url, is outside the
    visitor's pages, with a screenshot file anywhere inside it) leaves its list; a screenshot field of another
    visitor's page becomes null."""
    if isinstance(o, list):
        out = []
        for x in o:
            if isinstance(x, dict):
                pu = x.get("page_url") or (x.get("url") if str(x.get("url", "")).startswith("http") else None)
                if pu and pu not in allowed and _has_shot(x):
                    continue
            out.append(_drop_foreign(x, allowed))
        return out
    if isinstance(o, dict):
        out = {}
        for k, v in o.items():
            if isinstance(v, dict) and _has_shot(v):
                pu = v.get("page_url") or (v.get("url") if str(v.get("url", "")).startswith("http") else None)
                if pu and pu not in allowed:
                    out[k] = None
                    continue
            out[k] = _drop_foreign(v, allowed)
        return out
    return o


def _note_shots(v, o):
    if isinstance(o, str):
        if o.startswith("/pg/inspect/shots/"):
            with v.lock:
                v.shots.add(o.split("?")[0])
    elif isinstance(o, list):
        for x in o:
            _note_shots(v, x)
    elif isinstance(o, dict):
        for x in o.values():
            _note_shots(v, x)


def shot_allowed(vid, path):
    v = visitor(vid)
    return path.split("?")[0] in v.shots


# ---------------------------------------------------------------- start

def enable(mock=False):
    """Turn public mode on (once, at start, before any request)."""
    global ENABLED, MOCK, REMOTE
    if not CFG:
        configure()
    MOCK = bool(mock)
    REMOTE = bool(CFG.get("PG_REMOTE"))
    names = load_secrets()
    need = ["DEMO_PASSWORD_HASH", "DEMO_SESSION_SECRET"] + ([] if MOCK else ["SCRAPE_DO_TOKEN"])
    missing = [n for n in need if n not in names]
    if missing:
        raise SetupError("public mode needs these in the secrets file: " + ", ".join(missing))
    os.environ.setdefault("AP_WRITER_PARALLEL", str(CFG["PG_PUBLIC_WRITER_PARALLEL"]))
    os.environ.setdefault("AP_SHOTS_PARALLEL", str(CFG["PG_PUBLIC_SHOTS_PARALLEL"]))
    os.environ["AP_EVENTS_LOG"] = "0"        # minimal's events.jsonl would hold URLs: events stay in memory
    os.environ["AP_STORE_HTML"] = "0"
    state._config = locked_config()          # the locked config, never read from or written to data/config.json
    state.update_config = _refuse_config     # belt and braces: POST /pg/config is not a public route
    state.BUS.listeners.append(on_event)
    ENABLED = True
    if not MOCK:
        from . import live
        if REMOTE or CFG.get("PG_WRITER_REMOTE"):
            from . import remote_laya     # lane S's client of the Laya endpoint (and of the Qwen endpoint's /run)
            if hasattr(remote_laya, "configure"):
                remote_laya.configure(endpoint=CFG.get("PG_LAYA_REMOTE") or None, key=SECRETS.get("DEMO_LAYA_KEY"),
                                      writer_endpoint=CFG.get("PG_WRITER_REMOTE") or None)
            _REMOTE_MOD["m"] = remote_laya
            if REMOTE:
                live.REMOTE = _PublicRemote(remote_laya)
        serving = live.SERVING["models"]
        lp = next((x for x in serving.values() if x.get("kind") == "list"), None)
        if lp:
            for k, v in (lp.get("env") or {}).items():  # read at import by minimal/listing: set before it loads
                os.environ.setdefault(k, str(v))
            live.NOT_LIVE.pop("listing_page", None)  # list pages are live here: why_not_live() checks the pack
        live.NOT_LIVE["reviews"] = "reviews are not in this demo yet"
        m = live.boot()
        guard_fetcher(m)
        install_writer(m)
        apply_settings(m)
        try:
            guard_screenshots()
        except Exception as e:  # no page_shot: the writer works without screenshots
            log_line("start", note=f"screenshots unguarded: {type(e).__name__}")
            m.settings.update({"VISUAL_CHECK": False}, persist=False)
    _ensure_workers()
    if not MOCK and not REMOTE and CFG.get("PG_PUBLIC_PRELOAD", True):
        threading.Thread(target=_preload, daemon=True, name="pub-preload").start()
    log_line("start", mode=("mock" if MOCK else "remote" if REMOTE else "in-process"),
             workers=CFG["PG_PUBLIC_RUN_WORKERS"], writer_parallel=CFG["PG_PUBLIC_WRITER_PARALLEL"],
             secrets=",".join(names))
    return names


def _preload():
    """In-process mode: every installed model loads at start, the router first (models not installed yet load on first
    use, once their pack is in)."""
    from . import live
    for mid in ["router"] + [m["id"] for m in state.MODELS if m["kind"] != "router"]:
        if live.why_not_live(mid) is not None:
            continue
        t0 = time.time()
        try:
            live.ensure(mid)
            log_line("preload", model=mid, outcome="ok", secs=round(time.time() - t0, 1))
        except Exception as e:  # a model that cannot load says so on its first page
            log_line("preload", model=mid, outcome=f"error {type(e).__name__}", secs=round(time.time() - t0, 1))


def _refuse_config(part):
    raise state.ConfigError("the settings are locked in this demo")


def protect_output():
    sys.stdout = ScrubStream(sys.stdout)
    sys.stderr = ScrubStream(sys.stderr)
