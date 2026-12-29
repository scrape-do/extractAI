"""Make (or rotate) the public demo's password and session secret, on the operator's machine. Never prints either.

  python playground/deploy/runpod/make_password.py --dir <secrets folder>              # a new password + secret
  python playground/deploy/runpod/make_password.py --dir <secrets folder> --keep-sessions  # new password only

Writes, in --dir:
  demo_password   the password itself (three words and two digits), for the person who hands it to testers
  demo_auth       DEMO_PASSWORD_HASH=<scrypt hash> and DEMO_SESSION_SECRET=<random>, which push_secrets.py sends to
                  the demo host (the host never sees the password)
A new session secret signs everyone out; --keep-sessions keeps the old one (people already signed in stay in).
Then run push_secrets.py and restart the demo (README.md, Rotate).
"""
import argparse
import os
import secrets
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))   # playground/

from core.public import hash_password, make_password  # noqa: E402


def write_private(path, text):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def read_kv(path):
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if "=" in line and not line.lstrip().startswith("#"):
                    k, v = line.strip().split("=", 1)
                    out[k.strip()] = v.strip()
    except FileNotFoundError:
        pass
    return out


def inside(path, root):
    """Is path inside root? (False across Windows drives)"""
    try:
        return os.path.commonpath([os.path.abspath(path), os.path.abspath(root)]) == os.path.abspath(root)
    except ValueError:
        return False


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dir", required=True, help="the secrets folder (never inside the repo)")
    ap.add_argument("--keep-sessions", action="store_true", help="keep the session secret (no one is signed out)")
    a = ap.parse_args()
    d = os.path.abspath(a.dir)
    repo = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
    if inside(d, repo):
        sys.exit("make_password.py: the secrets folder must be outside the repo")
    os.makedirs(d, exist_ok=True)
    pw = make_password()
    old = read_kv(os.path.join(d, "demo_auth"))
    sess = old.get("DEMO_SESSION_SECRET") if a.keep_sessions and old.get("DEMO_SESSION_SECRET") else secrets.token_urlsafe(48)
    write_private(os.path.join(d, "demo_password"), pw + "\n")
    write_private(os.path.join(d, "demo_auth"), f"DEMO_PASSWORD_HASH={hash_password(pw)}\nDEMO_SESSION_SECRET={sess}\n")
    print(f"wrote {os.path.join(d, 'demo_password')} (the password) and {os.path.join(d, 'demo_auth')} (its hash and "
          f"the session secret{', kept' if a.keep_sessions and old.get('DEMO_SESSION_SECRET') else ', new'}); "
          "next: push_secrets.py, then restart the demo")


if __name__ == "__main__":
    main()
