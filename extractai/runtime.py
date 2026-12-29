"""The machine and the engine's Python packages: which processor to use, how much memory there is, installing PyTorch.

The engine needs PyTorch, and PyTorch comes in one build per processor, so it is installed during `extractai setup`,
after the user picked one, and not together with this package.
"""
from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Dict, List, NamedTuple, Optional

from . import config
from .config import SetupError

TORCH = "2.14.1"
CPU_INDEX = "https://download.pytorch.org/whl/cpu"
CUDA_INDEX = "https://download.pytorch.org/whl/cu130"
CUDA_DRIVER = 580                       # the oldest NVIDIA driver that runs CUDA 13
LINUX = platform.system() == "Linux"
PACKAGES_MB = {"cpu": 250, "cuda": 3070 if LINUX else 2050, "mps": 190}          # the engine to download
INSTALLED_MB = {"cpu": 950, "cuda": 5700 if LINUX else 3500, "mps": 800}         # and on the disk


class Gpu(NamedTuple):
    name: str
    memory_mb: int
    driver: str
    usable: bool                        # the driver is new enough


def nvidia() -> Optional[Gpu]:
    """The first NVIDIA GPU, or None."""
    tool = shutil.which("nvidia-smi")
    if not tool:
        return None
    try:
        out = subprocess.run([tool, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=15)
        name, memory, driver = [x.strip() for x in out.stdout.splitlines()[0].split(",")]
        return Gpu(name, int(float(memory)), driver, int(driver.split(".")[0]) >= CUDA_DRIVER)
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        return None


def is_mac() -> bool:
    return platform.system() == "Darwin"


def memory_mb() -> int:
    """Memory of this machine, or of the container when that is less. 0 when it cannot be read."""
    total = 0
    try:
        if hasattr(os, "sysconf") and "SC_PHYS_PAGES" in os.sysconf_names:
            total = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
        elif os.name == "nt":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ("total", "free", "page_total", "page_free", "virt_total",
                                                      "virt_free", "extended")]
            status = Status()
            status.length = ctypes.sizeof(Status)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
            total = status.total
    except (OSError, ValueError, AttributeError):
        pass
    for limit in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            value = int(Path(limit).read_text())
            total = min(total, value) if total else value
        except (OSError, ValueError):
            continue
    return total // 1024 ** 2


def cpu_limit() -> int:
    """The processors a container may use (docker run --cpus 4), 0 without a limit. PyTorch does not look at it, and
    running more threads than that is slower, not faster."""
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()[:2]
        return max(1, round(int(quota) / int(period)))
    except (OSError, ValueError):                       # no such file, or "max"
        return 0


def models_that_fit(device: str = "cpu") -> int:
    """How many models may stay loaded at once: one takes about 2.1 GB of memory on a processor, and 1.9 GB of the
    GPU's on a GPU. A third of the memory stays free for everything else."""
    memory = memory_mb()
    fits = int(memory * 0.66 // 2100) if memory else 3
    if device == "cuda":
        gpu = nvidia()
        fits = min(fits, int(gpu.memory_mb * 0.9 // 1900)) if gpu else fits
    return max(1, min(12, fits))


def engine_missing() -> List[str]:
    """The engine packages that are not installed yet (empty: ready to read pages)."""
    return [m for m in ("torch", "laya", "lxml", "numpy", "fastapi", "uvicorn") if importlib.util.find_spec(m) is None]


def torch_build() -> Optional[str]:
    """"cpu", "cuda" or "mac" for the installed PyTorch, without importing it (that takes seconds)."""
    spec = importlib.util.find_spec("torch")
    if spec is None or not spec.origin:
        return None
    try:
        text = (Path(spec.origin).parent / "version.py").read_text(encoding="utf-8")
    except OSError:
        return None
    if is_mac():
        return "mac"
    return "cpu" if "+cpu" in text else "cuda"


def _installer() -> List[str]:
    """uv from the extractAI folder, uv on the PATH, or pip."""
    name = "uv.exe" if os.name == "nt" else "uv"
    own = config.home() / "bin" / name
    uv = str(own) if own.is_file() else shutil.which("uv")
    if uv:
        return [uv, "pip", "install", "--python", sys.executable]
    return [sys.executable, "-m", "pip", "install", "--disable-pip-version-check"]


def install_steps(device: str) -> List[List[str]]:
    """The commands that install the engine for a processor. Everything is pinned, and checked against the sha256 in
    minimal/requirements*.txt, except CUDA on Linux, whose many NVIDIA packages come unlisted from PyTorch's own index."""
    if sys.version_info[:2] != (3, 13):
        raise SetupError("the engine needs Python 3.13, this is Python %d.%d" % sys.version_info[:2],
                         "Use the installer, it brings its own Python: https://github.com/scrape-do/extractAI#install")
    locks = config.app_root() / "minimal"
    pip = _installer()
    hashed = pip + ["--no-deps", "--require-hashes"]
    if is_mac():
        if platform.machine() != "arm64":
            raise SetupError("PyTorch no longer supports Macs with an Intel processor", "Use Docker instead: docs/docker.md")
        torch = hashed + ["-r", str(locks / "requirements-mac.txt")]
    elif device == "cuda" and platform.system() == "Linux":
        torch = pip + ["--index-url", CUDA_INDEX, "torch==%s+cu130" % TORCH]
    elif device == "cuda":
        torch = hashed + ["--index-url", CUDA_INDEX, "-r", str(locks / "requirements-cuda.txt")]
    else:
        torch = hashed + ["--index-url", CPU_INDEX, "-r", str(locks / "requirements-cpu.txt")]
    return [torch, hashed + ["-r", str(locks / "requirements.txt")]]


def install_engine(device: str, progress: Optional[Callable[[str, int, int], None]] = None) -> None:
    """Install what is missing. The package installer's own output goes to logs/install.log; on the screen there is one
    line of progress, measured by how much of the engine is on the disk."""
    want = {"cuda": "cuda", "cpu": "cpu"}.get(device)
    have = torch_build()
    if not engine_missing() and (have == "mac" or have == want):
        return
    cache = config.home() / "cache"             # uv keeps finished downloads here, so a second try continues
    total = INSTALLED_MB.get(device, INSTALLED_MB["cpu"]) * 1000 ** 2
    if shutil.disk_usage(config.home()).free < total * 1.1:
        raise SetupError("not enough disk space for the engine: %.1f GB needed in %s" % (total * 1.1 / 1e9, config.home()),
                         "Free some space, or install elsewhere: set EXTRACTAI_HOME to a folder on another disk.")
    log = config.home() / "logs" / "install.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "UV_CACHE_DIR": str(cache), "UV_NO_CONFIG": "1", "PIP_CACHE_DIR": str(cache)}
    with open(log, "w", encoding="utf-8") as out:
        for step in install_steps(device):
            process = subprocess.Popen(step, env=env, stdout=out, stderr=subprocess.STDOUT)
            try:
                while process.poll() is None:
                    if progress:
                        progress("engine", min(_size(cache), int(total * 0.99)), total)
                    time.sleep(0.5)
            finally:
                if process.poll() is None:          # Ctrl+C: do not leave the installer running
                    process.terminate()
                    process.wait()
            if process.returncode != 0:
                out.flush()
                raise SetupError("installing the engine failed: " + _last_line(log),
                                 "Most often it is the connection: run the same command again. All of it is in %s" % log)
    shutil.rmtree(cache, ignore_errors=True)
    importlib.invalidate_caches()


def _size(folder: Path) -> int:
    total = 0
    for where, _, files in os.walk(folder):
        for name in files:
            try:
                total += os.lstat(os.path.join(where, name)).st_size
            except OSError:                         # moved or finished in the meantime
                pass
    return total


def _last_line(log: Path) -> str:
    lines = [ln.strip() for ln in log.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    errors = [ln for ln in lines if "error" in ln.lower() or "failed" in ln.lower()]
    return (errors or lines or ["no reason given"])[0][:300]


def describe() -> Dict[str, object]:
    gpu = nvidia()
    return {"system": "%s %s" % (platform.system(), platform.machine()), "python": platform.python_version(),
            "memory_gb": round(memory_mb() / 1024, 1), "gpu": gpu._asdict() if gpu else None}
