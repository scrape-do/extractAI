"""Shared-PC guard: wait before a heavy step until commit headroom, disk space and the GPU pause file allow it.

  wait_ok(gpu=False)  blocks (re-checking every 30 s) while free virtual memory (commit) < 4 GB, a guarded disk is
                      under its floor (Windows: C: free < 1.5 GB, D: free < 3 GB), or (gpu=True) the pause file exists.
  gpu_lock(label)     context manager: ONE GPU job at a time for the scrape-ai work on this PC. A second job waits.
  python listing/guard.py gpu-run <label> -- <command ...>   run a command while holding that lock (after wait_ok)

Settings, from the environment. Unset, Windows keeps the values the models were built with, other systems use /tmp:
  SCRAPE_AI_GPU_LOCK       the lock file      Windows %SystemDrive%/tmp/gpu.scrape-ai.lock, else /tmp/gpu.scrape-ai.lock
  SCRAPE_AI_GPU_PAUSE      the pause file     Windows %SystemDrive%\\tmp\\gpu.pause, else /tmp/gpu.pause
  SCRAPE_AI_DISK_FLOORS    free-space floors in GB, "<disk>=<GB>,...": Windows "C:=1.5,D:=3", else "/=1.5"; a disk
                           that does not exist is skipped, an empty value checks no disk
  SCRAPE_AI_MIN_COMMIT_GB  the free-commit floor in GB, 4 (Windows only: other systems have no commit check)
  SCRAPE_AI_LISTING_OUT    the list-page output folder run_size() measures: Windows %SystemDrive%/tmp/scrape-ai-listing, else
                           /tmp/scrape-ai-listing
Every job on one machine must see the same lock and pause file: set those two machine-wide, or not at all.

Why the lock (12 Nov 2026): a chain script that was thought stopped started a second training next to the first; the
graphics driver logged an error and the PC hard-reset five minutes later. Every GPU job goes through gpu-run or gpu_lock.
"""
import ctypes
import json
import os
import shutil
import subprocess
import sys
import time

WIN = os.name == "nt"
_SYSDRIVE = os.environ.get("SystemDrive", "C:")   # Windows: the defaults below sit in %SystemDrive%\tmp, shared by every job
PAUSE = os.environ.get("SCRAPE_AI_GPU_PAUSE") or (_SYSDRIVE + r"\tmp\gpu.pause" if WIN else "/tmp/gpu.pause")
MIN_COMMIT = float(os.environ.get("SCRAPE_AI_MIN_COMMIT_GB") or 4) * 1024 ** 3
# 12 Nov 05:45 (coordinator): OUT moved to the data disk (D:), so C: only needs room for Windows and Temp
_FLOORS_RAW = os.environ.get("SCRAPE_AI_DISK_FLOORS")
if _FLOORS_RAW is None:
    _FLOORS_RAW = "C:=1.5,D:=3" if WIN else "/=1.5"


def _floors(raw):
    """'C:=1.5,D:=3' -> [(name, path, GB), ...]; a bare drive letter means its root."""
    out = []
    for part in (x for x in raw.split(",") if x.strip()):
        name, _, gb = part.partition("=")
        name = name.strip()
        out.append((name, name + "\\" if len(name) == 2 and name[1] == ":" else name, float(gb)))
    return out


FLOORS = _floors(_FLOORS_RAW)
# On the PC these models were built on, OUT is a junction (since 12 Nov 2026) into the run folder on the data disk: every
# path still works and every write lands there. No size budget (the 1 GB cap of 10 Nov is gone); the disk floors decide.
OUT = os.environ.get("SCRAPE_AI_LISTING_OUT") or (_SYSDRIVE + "/tmp/scrape-ai-listing" if WIN else "/tmp/scrape-ai-listing")


class _MS(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def free_commit():
    if not WIN:
        return float("inf")   # no commit limit to watch outside Windows
    m = _MS()
    m.dwLength = ctypes.sizeof(_MS)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.ullAvailPageFile  # = commit limit - commit charge (what wmic FreeVirtualMemory reports)


def run_size(root=OUT):
    tot = 0
    for dp, _, fs in os.walk(root):
        for f in fs:
            try:
                tot += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return tot


def status(gpu=False):
    """-> (reasons to wait, free commit, free space of the first guarded disk: C: on Windows; inf when none is)."""
    c, d = free_commit(), None
    why = []
    if c < MIN_COMMIT:
        why.append(f"commit free {c / 1e9:.1f} GB < {MIN_COMMIT / 1024 ** 3:g}")
    for name, path, gb in FLOORS:
        try:
            free = shutil.disk_usage(path).free
        except OSError:
            continue                          # a disk this machine does not have
        d = free if d is None else d
        if free < gb * 1024 ** 3:
            why.append(f"{name} free {free / 1e9:.1f} GB < {gb:g}")
    if gpu and os.path.exists(PAUSE):
        why.append("gpu.pause present")
    return why, c, (float("inf") if d is None else d)


def wait_ok(gpu=False, label="", max_wait_s=None):
    t0 = time.time()
    while True:
        why, c, d = status(gpu)
        if not why:
            return True
        print(f"[guard] {label} waiting: {'; '.join(why)}", flush=True)
        if max_wait_s and time.time() - t0 > max_wait_s:
            return False
        time.sleep(30)


GPU_LOCK = os.environ.get("SCRAPE_AI_GPU_LOCK") or (_SYSDRIVE + "/tmp/gpu.scrape-ai.lock" if WIN else "/tmp/gpu.scrape-ai.lock")


def _pid_alive(pid):
    if not WIN:
        try:
            if int(pid) <= 0:
                return False
            os.kill(int(pid), 0)              # signal 0: only asks whether the process exists
        except PermissionError:
            return True                       # it exists, under another user
        except (ValueError, TypeError, OSError):
            return False
        return True
    try:
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
    except (ValueError, TypeError):
        return False
    if not h:
        return False
    code = ctypes.c_ulong()
    ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(h)
    return bool(ok) and code.value == 259   # STILL_ACTIVE


class gpu_lock:
    """One GPU job at a time. The lock file holds the owner's PID; a lock whose owner is dead is taken over."""

    def __init__(self, label="", max_wait_s=None):
        self.label, self.max_wait_s, self.mine = label, max_wait_s, False

    def __enter__(self):
        t0, said = time.time(), 0.0
        try:
            os.makedirs(os.path.dirname(GPU_LOCK) or ".", exist_ok=True)   # a machine without the lock's folder yet
        except OSError:
            pass
        while True:
            try:
                fd = os.open(GPU_LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, json.dumps({"pid": os.getpid(), "label": self.label,
                                         "ts": time.strftime("%Y-%m-%d %H:%M:%S")}).encode("utf-8"))
                os.close(fd)
                self.mine = True
                return self
            except FileExistsError:
                try:
                    info = json.load(open(GPU_LOCK, encoding="utf-8"))
                except (OSError, ValueError):
                    info = None                      # being written right now: look again
                if info is not None and not _pid_alive(info.get("pid")):
                    try:
                        os.remove(GPU_LOCK)          # the owner died without cleaning up
                    except OSError:
                        pass
                    continue
                if self.max_wait_s is not None and time.time() - t0 > self.max_wait_s:
                    raise TimeoutError(f"GPU lock held by {info}")
                if time.time() - said > 120:
                    print(f"[guard] {self.label} waits for the GPU lock: {info}", flush=True)
                    said = time.time()
                time.sleep(5)

    def __exit__(self, *exc):
        if self.mine:
            try:
                os.remove(GPU_LOCK)
            except OSError:
                pass
        return False


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "gpu-run":
        if "--" not in sys.argv:
            sys.exit("usage: guard.py gpu-run <label> -- <command ...>")
        k = sys.argv.index("--")
        label, cmd = " ".join(sys.argv[2:k]) or "gpu job", sys.argv[k + 1:]
        if not cmd:
            sys.exit("usage: guard.py gpu-run <label> -- <command ...>")
        # "python" means this interpreter; a relative path (".venv/Scripts/python.exe") is made absolute for CreateProcess
        if cmd[0] in ("python", "python.exe"):
            cmd[0] = sys.executable
        elif os.path.exists(cmd[0]):
            cmd[0] = os.path.abspath(cmd[0])
        else:
            cmd[0] = shutil.which(cmd[0]) or cmd[0]
        with gpu_lock(label):
            wait_ok(gpu=True, label=label)
            sys.exit(subprocess.call(cmd))
    why, c, d = status(True)
    disk = f"{FLOORS[0][0]} free {d / 1e9:.1f} GB" if FLOORS and d != float("inf") else "no disk floor"
    print(f"commit free {c / 1e9:.1f} GB, {disk}, out {run_size() / 1e9:.2f} GB, blockers: {why or 'none'}")
