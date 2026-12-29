"""Where things live and what the user chose.

    ~/.extractai/            the home folder (EXTRACTAI_HOME moves it)
        config.json          the choices made in `extractai setup`
        .env                 the Scrape.do token, readable by you only
        models/              the downloaded models
        logs/                one log per running model

An environment variable always wins over config.json, so a container needs no file at all.
"""
from __future__ import annotations

import json
import os
import re
import stat
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DEFAULTS: Dict[str, Any] = {
    "types": [],              # installed page types, by short name
    "device": "auto",         # auto, cpu, cuda or mps
    "fetch": "auto",          # auto: Scrape.do when there is a token, else a plain request from this machine
    "country": None,          # two letters, for Scrape.do
    "host": "127.0.0.1",
    "port": 8080,
    "max_loaded": None,       # models kept in memory at once; None: worked out from the memory of the machine
    "threads": None,          # CPU threads per model; None: all of them
    "timeout": 120,           # seconds a page may take, download and reading each
}
ENV = {"device": "EXTRACTAI_DEVICE", "fetch": "EXTRACTAI_FETCH", "country": "EXTRACTAI_COUNTRY", "host": "EXTRACTAI_HOST",
       "port": "EXTRACTAI_PORT", "max_loaded": "EXTRACTAI_MAX_LOADED", "threads": "EXTRACTAI_THREADS",
       "timeout": "EXTRACTAI_TIMEOUT"}
NUMBERS = ("port", "max_loaded", "threads", "timeout")
TOKEN = "SCRAPE_DO_TOKEN"
REPORT = "This should not happen. Please report it: https://github.com/scrape-do/extractAI/issues"


class SetupError(Exception):
    """Something the user can fix. `hint` says how."""

    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.message, self.hint = message, hint


def app_root() -> Path:
    """The folder with the engine code: inside the installed package, or the clone this file sits in."""
    here = Path(__file__).resolve().parent
    for root in (here / "_app", here.parent):
        if (root / "models" / "serving.json").is_file():
            return root
    raise SetupError("this copy of extractAI has no engine, only the Python client",
                     "Install the full version: https://github.com/scrape-do/extractAI#install")


def home() -> Path:
    env = os.environ.get("EXTRACTAI_HOME")
    if env:
        return Path(env).expanduser().resolve()
    beside = Path(sys.prefix).parent            # the installer puts its Python environment inside the home folder
    if (beside / "install.json").is_file():
        return beside
    return Path.home() / ".extractai"


def models_dir() -> Path:
    env = os.environ.get("EXTRACTAI_MODELS") or os.environ.get("SCRAPE_AI_MODELS")
    return Path(env).expanduser().resolve() if env else home() / "models"


def own(page_type: str) -> Tuple[Optional[Dict[str, Any]], Optional[Path]]:
    """What the user added to a page type, from <home>/own/<page type>/: (own_fields.json, the folder of a model).

    With only own_fields.json, the installed model answers the new questions too. When the folder also holds a trained
    model (training/train_own.py writes such a folder), that model reads the page type instead of the installed one."""
    folder = home() / "own" / page_type
    path, spec = folder / "own_fields.json", None
    if path.is_file():
        try:
            spec = json.loads(path.read_text(encoding="utf-8-sig"))
            names = [f["name"] for f in spec["fields"] if f["question"] and re.compile(f["pattern"])]
            if not names:
                raise ValueError("no fields in it")
        except KeyError as e:
            raise SetupError("%s: a field needs a name, a question and a pattern, and %s is missing" % (path, e)) from None
        except (OSError, ValueError, TypeError, re.error) as e:
            raise SetupError("%s is not usable: %s" % (path, e)) from None
    return spec, folder if (folder / "model.safetensors").is_file() else None


def own_fields(page_type: str) -> List[str]:
    """The names of the user's own fields; none when the file cannot be used (extractai doctor says why)."""
    try:
        return [f["name"] for f in (own(page_type)[0] or {"fields": []})["fields"]]
    except SetupError:
        return []


def load() -> Dict[str, Any]:
    """The settings in force: defaults, then config.json, then the environment."""
    cfg = dict(DEFAULTS)
    try:
        saved = json.loads((home() / "config.json").read_text(encoding="utf-8"))
        cfg.update({k: v for k, v in saved.items() if k in DEFAULTS})
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:
        raise SetupError("%s is not readable: %s" % (home() / "config.json", e), "Run: extractai setup") from None
    for key, name in ENV.items():
        value = os.environ.get(name)
        if value and not (key == "port" and "://" in value):        # Kubernetes sets EXTRACTAI_PORT=tcp://... by itself
            if key in NUMBERS:
                try:
                    cfg[key] = int(value)
                except ValueError:
                    raise SetupError("%s must be a whole number, not %r" % (name, value)) from None
            else:
                cfg[key] = value
    return cfg


def save(**changes: Any) -> None:
    path = home() / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    saved.update(changes)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(saved, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _env_file(path: Path, name: str) -> Optional[str]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        key, eq, value = line.strip().partition("=")
        if eq and not key.startswith("#") and key.replace("export ", "").strip() == name:
            return value.strip().strip("\"'") or None
    return None


def token() -> Optional[str]:
    """The Scrape.do token: the environment, then ~/.extractai/.env, then the .env of a clone. Never printed."""
    value = os.environ.get(TOKEN) or _env_file(home() / ".env", TOKEN)
    if value:
        return value
    clone = Path(__file__).resolve().parent.parent
    return _env_file(clone / ".env", TOKEN) if (clone / "models" / "serving.json").is_file() else None


def save_token(value: Optional[str]) -> Path:
    """Write (or, with None, remove) the token in ~/.extractai/.env, readable by the current user only."""
    path = home() / ".env"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if not ln.startswith(TOKEN + "=")]
    except OSError:
        lines = []
    if value:
        lines.append("%s=%s" % (TOKEN, value))
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("".join(ln + "\n" for ln in lines))
    if os.name != "nt":
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    return path


def find_certificates() -> None:
    """Python outside a Linux distribution's own packages does not always know where that system keeps its web
    certificates. Point it there, so https works everywhere. SSL_CERT_FILE set by the user wins."""
    if os.name == "nt" or os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR"):
        return
    import ssl
    if ssl.create_default_context().cert_store_stats()["x509_ca"]:
        return
    folder = ssl.get_default_verify_paths().capath
    if folder and any(re.fullmatch(r"[0-9a-f]{8}\.\d", name) for name in os.listdir(folder)):
        return
    for path in ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/ca-bundle.pem",
                 "/etc/ssl/cert.pem", "/usr/local/share/certs/ca-root-nss.crt"):
        if os.path.isfile(path):
            os.environ["SSL_CERT_FILE"] = path
            return
    try:
        import certifi
        os.environ["SSL_CERT_FILE"] = certifi.where()
    except ImportError:
        pass


def hide_token(text: str) -> str:
    """Any message on its way to a person or a log, without the token in it."""
    value = token()
    return text.replace(value, "<token>") if value and value in text else text
