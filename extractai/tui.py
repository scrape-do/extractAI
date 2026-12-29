"""The terminal side: menus with arrow keys, a hidden prompt, progress bars. Standard library only, because it runs
before anything else is installed.

Works in any terminal: without arrow keys (a dumb terminal, a very small window) the menus become numbered questions.
"""
from __future__ import annotations

import getpass
import os
import shutil
import sys
import time
from typing import Any, List, NamedTuple, Optional, Sequence, TextIO

_ansi: Optional[bool] = None


class Option(NamedTuple):
    value: Any
    label: str
    about: str = ""


def interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def ansi(stream: Optional[TextIO] = None) -> bool:
    """Colors and cursor movement: on a real terminal, switched on for the Windows console, off with NO_COLOR."""
    global _ansi
    stream = stream or sys.stdout
    if not stream.isatty() or os.environ.get("TERM") == "dumb":
        return False
    if _ansi is None:
        _ansi = True
        if os.name == "nt":
            import ctypes
            kernel = ctypes.windll.kernel32
            mode = ctypes.c_ulong()
            handle = kernel.GetStdHandle(-11)
            _ansi = bool(kernel.GetConsoleMode(handle, ctypes.byref(mode)) and kernel.SetConsoleMode(handle, mode.value | 4))
    return _ansi


def paint(text: str, *styles: str, stream: Optional[TextIO] = None) -> str:
    if os.environ.get("NO_COLOR") or not ansi(stream):
        return text
    codes = {"bold": "1", "dim": "2", "green": "32", "red": "31", "yellow": "33", "violet": "35"}
    return "\x1b[%sm%s\x1b[0m" % (";".join(codes[s] for s in styles), text)


def width() -> int:
    return max(40, min(100, shutil.get_terminal_size((80, 24)).columns))


def cut(text: str, room: int) -> str:
    return text if len(text) <= room else text[:max(0, room - 3)].rstrip() + "..."


def heading(title: str, about: str = "") -> None:
    print("\n" + paint(title, "bold") + ("\n" + paint(about, "dim") if about else ""))


def done(text: str) -> None:
    print(paint("  ok ", "green") + " " + text)


def problem(text: str, hint: str = "") -> None:
    print(paint("  !! ", "red") + " " + text + ("\n      " + hint if hint else ""), file=sys.stderr)


# ---------------------------------------------------------------- keys

def _key() -> str:
    """One key press: up, down, space, enter, all, none, quit, or the character."""
    names = {" ": "space", "\r": "enter", "\n": "enter", "k": "up", "j": "down", "a": "all", "n": "none", "\x03": "quit",
             "q": "quit", "\x1b": "quit"}
    if os.name == "nt":
        import msvcrt
        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):
            return {"H": "up", "P": "down"}.get(msvcrt.getwch(), "")
        return names.get(ch, ch)
    import select
    import termios
    import tty
    fd = sys.stdin.fileno()
    before = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        ch = os.read(fd, 1).decode("latin-1")
        if ch == "\x1b" and select.select([fd], [], [], 0.05)[0]:       # an arrow key is three characters
            return {"[A": "up", "OA": "up", "[B": "down", "OB": "down"}.get(os.read(fd, 2).decode("latin-1"), "")
        return names.get(ch, ch)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, before)


def _menu(question: str, about: str, options: Sequence[Option], chosen: List[int], many: bool) -> List[int]:
    if not ansi() or shutil.get_terminal_size((80, 24)).lines < len(options) + 6:
        return _numbered(question, about, options, chosen, many)
    heading(question, about)
    keys = "arrows move, space chooses, a = all, enter continues" if many else "arrows move, enter chooses"
    at = chosen[0] if chosen else 0
    label = max(len(o.label) for o in options)
    sys.stdout.write("\x1b[?25l\n")
    try:
        while True:
            for i, o in enumerate(options):
                box = ("[x] " if i in chosen else "[ ] ") if many else ""
                line = cut("%s %s%-*s  %s" % (">" if i == at else " ", box, label, o.label, o.about), width() - 1)
                sys.stdout.write("\x1b[2K" + (paint(line, "bold", "violet") if i == at else line) + "\n")
            sys.stdout.write("\n\x1b[2K" + paint(cut(keys, width() - 1), "dim") + "\r")
            sys.stdout.flush()
            key = _key()
            if key == "quit":
                raise KeyboardInterrupt
            if key == "enter" and (chosen or not many):
                break
            if key in ("up", "down"):
                at = (at + (1 if key == "down" else -1)) % len(options)
            elif many and key == "space":
                chosen = [i for i in chosen if i != at] if at in chosen else sorted(chosen + [at])
            elif many and key == "all":
                chosen = list(range(len(options)))
            elif many and key == "none":
                chosen = []
            sys.stdout.write("\x1b[%dA\r" % (len(options) + 1))
    finally:
        sys.stdout.write("\x1b[2K\r\x1b[?25h")
        sys.stdout.flush()
    return chosen if many else [at]


def _numbered(question: str, about: str, options: Sequence[Option], chosen: List[int], many: bool) -> List[int]:
    heading(question, about)
    for i, o in enumerate(options, 1):
        print("  %2d  %s%s" % (i, o.label, "  (%s)" % o.about if o.about else ""))
    default = ",".join(str(i + 1) for i in chosen) or "1"
    while True:
        text = input("%s [%s]: " % ("Numbers, separated by commas" if many else "Number", default)).strip() or default
        if many and text.lower() == "all":
            return list(range(len(options)))
        try:
            picked = sorted({int(x) - 1 for x in text.replace(",", " ").split()})
        except ValueError:
            picked = []
        if picked and all(0 <= i < len(options) for i in picked) and (many or len(picked) == 1):
            return picked
        print("  Type %s from 1 to %d." % ("numbers" if many else "a number", len(options)))


def choose(question: str, options: Sequence[Option], default: Any = None, about: str = "") -> Any:
    start = next((i for i, o in enumerate(options) if o.value == default), 0)
    return options[_menu(question, about, options, [start], many=False)[0]].value


def choose_many(question: str, options: Sequence[Option], defaults: Sequence[Any] = (), about: str = "") -> List[Any]:
    start = [i for i, o in enumerate(options) if o.value in defaults]
    return [options[i].value for i in _menu(question, about, options, start, many=True)]


def confirm(question: str, default: bool = True) -> bool:
    text = input("%s %s " % (paint(question, "bold"), "[Y/n]" if default else "[y/N]")).strip().lower()
    return default if not text else text.startswith("y")


def ask_hidden(question: str) -> str:
    return getpass.getpass(question).strip()


# ---------------------------------------------------------------- progress

class Progress:
    """A bar on a terminal, a line per 10% in a log."""

    def __init__(self, stream: Optional[TextIO] = None):
        self.stream = stream or sys.stdout
        self.live = ansi(self.stream)
        self.label, self.started, self.begin, self.shown, self.last = "", 0.0, 0, -1, 0.0

    def __call__(self, label: str, now: int, total: int) -> None:
        if label != self.label:
            self.close()
            self.label, self.started, self.begin, self.shown, self.last = label, time.time(), now, -1, 0.0
        if not total:
            if self.live:
                self.stream.write("\r\x1b[2K  %s" % label)
                self.stream.flush()
            return
        share = min(1.0, now / total)
        if not self.live:
            if int(share * 10) > self.shown:
                self.shown = int(share * 10)
                print("  %s %d%%" % (label, share * 100), file=self.stream, flush=True)
            return
        if time.time() - self.last < 0.1 and share < 1:
            return
        self.last = time.time()
        speed = (now - self.begin) / max(0.5, self.last - self.started)
        left = (total - now) / speed if speed else 0
        size = max(8, min(30, width() - 56))
        bar = "#" * int(size * share) + "." * (size - int(size * share))
        self.stream.write("\r\x1b[2K  %-12s %s %3d%%  %d of %d MB  %.1f MB/s  %d:%02d left" % (
            label, bar, share * 100, now / 1e6, total / 1e6, speed / 1e6, left // 60, left % 60))
        self.stream.flush()

    def close(self) -> None:
        if self.label and self.live:
            self.stream.write("\r\x1b[2K")
            self.stream.flush()
        self.label = ""


class Status:
    """One line that is replaced by the next: `Loading the product model ...`. Silent when nobody is watching."""

    def __init__(self) -> None:
        self.live = ansi(sys.stderr)

    def __call__(self, text: str) -> None:
        if self.live:
            sys.stderr.write("\r\x1b[2K" + paint(cut(text, width() - 1), "dim", stream=sys.stderr))
            sys.stderr.flush()

    def clear(self) -> None:
        if self.live:
            sys.stderr.write("\r\x1b[2K")
            sys.stderr.flush()
