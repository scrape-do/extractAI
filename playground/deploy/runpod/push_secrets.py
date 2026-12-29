"""Send the demo host its secrets file over ssh stdin (or write it locally for a test server). Prints no value, puts no
value on a command line, writes the file with mode 600 (umask 077, then chmod) and replaces it in one move.

  python push_secrets.py --ssh "root@<ip> -p <port> -i ~/.ssh/<key>" [--dest /workspace/extractai/secrets.env]
  python push_secrets.py --local-file <path outside the repo>              # a local test server's secrets file

Where each value comes from (parsed here, never printed):
  SCRAPE_DO_TOKEN      the SCRAPE_DO_TOKEN= line of --dotenv (default: $SCRAPE_DO_DOTENV)
  DEMO_LLM_KEY         --llm-key-file (default: <secrets folder>/vllm_api_key), when it exists
  DEMO_LAYA_KEY        --laya-key-file (default: <secrets folder>/laya_api_key), when it exists (remote mode)
  DEMO_PASSWORD_HASH,  --auth-file (default: <secrets folder>/demo_auth, written by make_password.py)
  DEMO_SESSION_SECRET
The secrets folder: --secrets-dir, else $EXTRACTAI_SECRETS_DIR, else ~/.extractai-secrets (never inside the repo).
Rotate: make_password.py, then this script, then restart the demo (README.md).
"""
import argparse
import os
import re
import shlex
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
SECRETS_DIR = os.environ.get("EXTRACTAI_SECRETS_DIR") or os.path.join(os.path.expanduser("~"), ".extractai-secrets")


def env_line(path, name):
    """The value of NAME= in a .env-style file (quotes stripped), or None. Never printed."""
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                m = re.match(r"^[ \t]*(?:export[ \t]+)?" + re.escape(name) + r"[ \t]*=[ \t]*(.*?)[ \t]*$", line.rstrip("\r\n"))
                if m:
                    v = m.group(1)
                    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                        v = v[1:-1]
                    return v or None
    except FileNotFoundError:
        return None
    return None


def first_line(path):
    try:
        with open(path, encoding="utf-8") as f:
            return (f.readline() or "").strip() or None
    except FileNotFoundError:
        return None


def build(a):
    vals = {"SCRAPE_DO_TOKEN": env_line(a.dotenv, "SCRAPE_DO_TOKEN"),
            "DEMO_LLM_KEY": first_line(a.llm_key_file),
            "DEMO_LAYA_KEY": first_line(a.laya_key_file),
            "DEMO_PASSWORD_HASH": env_line(a.auth_file, "DEMO_PASSWORD_HASH"),
            "DEMO_SESSION_SECRET": env_line(a.auth_file, "DEMO_SESSION_SECRET")}
    need = ["SCRAPE_DO_TOKEN", "DEMO_PASSWORD_HASH", "DEMO_SESSION_SECRET"]
    missing = [k for k in need if not vals[k]]
    if missing:
        sys.exit("push_secrets.py: missing " + ", ".join(missing) + " (see the docstring for where each comes from)")
    for k, v in vals.items():
        if v and any(c in v for c in "\r\n"):
            sys.exit(f"push_secrets.py: {k} has a line break")
    text = "# extractAI demo secrets (push_secrets.py); mode 600; never print this file\n"
    text += "".join(f"{k}={v}\n" for k, v in vals.items() if v)
    return text, sorted(k for k, v in vals.items() if v)


def inside(path, root):
    """Is path inside root? (False across Windows drives)"""
    try:
        return os.path.commonpath([os.path.abspath(path), os.path.abspath(root)]) == os.path.abspath(root)
    except ValueError:
        return False


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--ssh", help='the ssh target and options, e.g. "root@1.2.3.4 -p 22022 -i ~/.ssh/key"')
    ap.add_argument("--dest", default="/workspace/extractai/secrets.env")
    ap.add_argument("--local-file", help="write the file here instead (a local test server)")
    ap.add_argument("--dotenv", default=os.environ.get("SCRAPE_DO_DOTENV"), help="a .env file with SCRAPE_DO_TOKEN=")
    ap.add_argument("--secrets-dir", default=SECRETS_DIR)
    ap.add_argument("--llm-key-file")
    ap.add_argument("--laya-key-file")
    ap.add_argument("--auth-file")
    a = ap.parse_args()
    if not a.dotenv:
        sys.exit("push_secrets.py: give --dotenv (or set SCRAPE_DO_DOTENV): the .env file that holds SCRAPE_DO_TOKEN")
    a.llm_key_file = a.llm_key_file or os.path.join(a.secrets_dir, "vllm_api_key")
    a.laya_key_file = a.laya_key_file or os.path.join(a.secrets_dir, "laya_api_key")
    a.auth_file = a.auth_file or os.path.join(a.secrets_dir, "demo_auth")
    if bool(a.ssh) == bool(a.local_file):
        sys.exit("push_secrets.py: give --ssh or --local-file")
    text, names = build(a)
    if a.local_file:
        path = os.path.abspath(a.local_file)
        if inside(path, REPO):
            sys.exit("push_secrets.py: the local secrets file must be outside the repo")
        tmp = path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
        print(f"wrote {path}: {', '.join(names)}")
        return
    dest = a.dest
    if not re.fullmatch(r"/[A-Za-z0-9._/-]+", dest):
        sys.exit("push_secrets.py: --dest must be a plain absolute path")
    remote = (f"umask 077 && mkdir -p {shlex.quote(os.path.dirname(dest))} && cat > {shlex.quote(dest)}.tmp && "
              f"chmod 600 {shlex.quote(dest)}.tmp && mv {shlex.quote(dest)}.tmp {shlex.quote(dest)}")
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new"] + shlex.split(a.ssh) + [remote]
    r = subprocess.run(cmd, input=text.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    if r.returncode != 0:
        sys.exit(f"push_secrets.py: ssh failed (exit {r.returncode}): {r.stderr.decode('utf-8', 'replace')[:300]}")
    print(f"sent {dest} (mode 600): {', '.join(names)}")


if __name__ == "__main__":
    main()
