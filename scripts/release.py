"""Build the package for a release and pin its checksum in both installers.

    python scripts/release.py                  builds dist/extractai-<version>-py3-none-any.whl from the last commit

The wheel is built from `git archive`, never from the working folder, so nothing that is not committed can end up in it.
Then commit the two installers, tag the commit and attach exactly this wheel to the release v<version>: the installers
refuse any other file.
"""
import hashlib
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def main() -> int:
    version = re.search(r'__version__ = "([^"]+)"', (REPO / "extractai" / "__init__.py").read_text(encoding="utf-8")).group(1)
    dist = REPO / "dist"
    dist.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        tar = Path(tmp) / "source.tar"
        subprocess.run(["git", "-C", str(REPO), "archive", "-o", str(tar), "HEAD"], check=True)
        with tarfile.open(tar) as t:
            t.extractall(Path(tmp) / "src", filter="data")
        subprocess.run([sys.executable, "-m", "pip", "wheel", str(Path(tmp) / "src"), "--no-deps", "-q", "-w", str(dist)], check=True)
    wheel = dist / ("extractai-%s-py3-none-any.whl" % version)
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    for name, version_line, hash_line in (("install.sh", 'VERSION="%s"', 'WHEEL_SHA256="%s"'),
                                          ("install.ps1", "    $Version = '%s'", "    $WheelSha256 = '%s'")):
        path = REPO / name
        text = path.read_text(encoding="utf-8")
        for line, value in ((version_line, version), (hash_line, digest)):
            start = line.split("%s")[0]
            text, n = re.subn("(?m)^" + re.escape(start) + ".*$", lambda _: line % value, text)
            if n != 1:
                raise SystemExit("%s: expected one line starting with %r, found %d" % (name, start, n))
        path.write_text(text, encoding="utf-8", newline="\n")
    print("%s\nsha256 %s, now pinned in install.sh and install.ps1" % (wheel, digest))
    return 0


if __name__ == "__main__":
    sys.exit(main())
