"""Copy the demo's serving files (and nothing else) to the demo host, as one tar stream over ssh.

  python push_files.py --list                                         # print the files that would go
  python push_files.py --ssh "root@<ip> -p <port> -i ~/.ssh/<key>" [--dest /workspace/extractai/app]
  python push_files.py --local <folder>                               # the same tree, locally (a dry run)

What goes (SERVE): the playground's server, core and page files, its deploy scripts; minimal's service code (core,
engine, listing, smoke pages, requirement files); scripts/serve.py and models/serving.json. What never goes: .env
files, .git, data folders, training data, evaluation sets, reports, the story, tests, fixtures, caches, weights.
"""
import argparse
import fnmatch
import io
import os
import re
import shlex
import subprocess
import sys
import tarfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))

SERVE = [
    "playground/server.py", "playground/core/*.py", "playground/ui/play/*", "playground/ui/shared/**",
    "playground/ui/_shared/*", "playground/deploy/runpod/*",
    "minimal/core/*.py", "minimal/engine/**", "minimal/listing/*.py", "minimal/smoke/*",
    "minimal/requirements.txt", "minimal/requirements-builder.txt", "minimal/requirements-cuda.txt",
    "minimal/requirements-cpu.txt",
    "scripts/serve.py", "models/serving.json",
]
NEVER = re.compile(r"(^|/)(\.env[^/]*|\.git|__pycache__|data|tests?|fixtures|story|reports?|training|.*\.pyc|.*\.log|"
                   r".*\.safetensors|.*\.zip|.*\.db(\.gz)?|keys\.json|secrets?(\.env)?)(/|$)", re.I)


def files():
    out = []
    for root, dirs, names in os.walk(REPO):
        rel_root = os.path.relpath(root, REPO).replace(os.sep, "/")
        dirs[:] = [d for d in dirs if not NEVER.search(f"{rel_root}/{d}/".lstrip("./"))]
        for n in names:
            rel = f"{rel_root}/{n}".lstrip("./") if rel_root != "." else n
            if NEVER.search(rel):
                continue
            if any(fnmatch.fnmatch(rel, pat.replace("/**", "/*")) or (pat.endswith("/**") and rel.startswith(pat[:-2]))
                   for pat in SERVE):
                out.append(rel)
    return sorted(set(out))


def tar_bytes(paths):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for rel in paths:
            info = t.gettarinfo(os.path.join(REPO, *rel.split("/")), arcname=rel)
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            info.mode = 0o755 if rel.endswith(".sh") else 0o644
            with open(os.path.join(REPO, *rel.split("/")), "rb") as f:
                t.addfile(info, f)
    return buf.getvalue()


def inside(path, root):
    """Is path inside root? (False across Windows drives)"""
    try:
        return os.path.commonpath([os.path.abspath(path), os.path.abspath(root)]) == os.path.abspath(root)
    except ValueError:
        return False


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--ssh")
    ap.add_argument("--dest", default="/workspace/extractai/app")
    ap.add_argument("--local")
    a = ap.parse_args()
    paths = files()
    if a.list:
        print("\n".join(paths))
        print(f"{len(paths)} files", file=sys.stderr)
        return
    data = tar_bytes(paths)
    if a.local:
        dest = os.path.abspath(a.local)
        if inside(dest, REPO):
            sys.exit("push_files.py: --local must be outside the repo")
        os.makedirs(dest, exist_ok=True)
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
            t.extractall(dest, filter="data")
        print(f"{len(paths)} files ({len(data) // 1024} KB packed) into {dest}")
        return
    if not a.ssh:
        sys.exit("push_files.py: give --ssh, --local or --list")
    if not re.fullmatch(r"/[A-Za-z0-9._/-]+", a.dest):
        sys.exit("push_files.py: --dest must be a plain absolute path")
    d = shlex.quote(a.dest)
    # a fresh tree each time (the old one moves aside, then goes): no stale file stays behind
    remote = (f"set -e; mkdir -p {d}.new && tar -xzf - -C {d}.new && rm -rf {d}.old && "
              f"(test -d {d} && mv {d} {d}.old || true) && mv {d}.new {d} && rm -rf {d}.old && "
              f"find {d} -name '*.sh' -exec chmod 755 {{}} + && echo ok")
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new"] + shlex.split(a.ssh) + [remote]
    r = subprocess.run(cmd, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=600)
    if r.returncode != 0 or b"ok" not in r.stdout:
        sys.exit(f"push_files.py: ssh failed (exit {r.returncode}): {r.stderr.decode('utf-8', 'replace')[:300]}")
    print(f"{len(paths)} files ({len(data) // 1024} KB packed) to {a.dest}")


if __name__ == "__main__":
    main()
