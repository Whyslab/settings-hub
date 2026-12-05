"""«Рама» (a Quickshell shell, github-less project ~/Projects/rama) can own
org.freedesktop.Notifications instead of HyprPanel. Then Do Not Disturb, the
stored notifications and clearing are hers, asked over `rama ipc call notif ...`,
and HyprPanel still runs (the bar) without owning the name. No GTK."""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from pathlib import Path

Runner = Callable[[list[str]], tuple[int, str]]
_PID = re.compile(r"^PID=(\d+)$", re.M)


def owner_pid(run: Runner) -> int | None:
    rc, out = run(["busctl", "--user", "status", "org.freedesktop.Notifications"])
    m = _PID.search(out) if rc == 0 else None
    return int(m.group(1)) if m else None


def kind_of(cmdline: bytes) -> str:
    """'hyprpanel', 'rama' or 'other', from a /proc/PID/cmdline."""
    low = cmdline.lower()
    if b"hyprpanel" in low:
        return "hyprpanel"
    args = low.split(b"\0")
    argv0 = args[0].rsplit(b"/", 1)[-1]
    # her config dir: …/rama/shell (installed copy or the project), or a dir named rama
    if argv0 in (b"qs", b"quickshell") and any(
            a.rstrip(b"/").endswith((b"/rama/shell", b"/rama")) for a in args[1:]):
        return "rama"
    return "other"


def owner(run: Runner) -> str | None:
    """Who takes the notifications now: 'hyprpanel', 'rama', 'other' or None."""
    pid = owner_pid(run)
    if pid is None:
        return None
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return None
    return kind_of(cmdline)


def command() -> str:
    return shutil.which("rama") or str(Path.home() / ".local" / "bin" / "rama")


def call(run: Runner, *args: str) -> tuple[int, str]:
    """`rama ipc call notif <args>`; the answer without the trailing newline."""
    rc, out = run([command(), "ipc", "call", "notif", *args])
    return rc, out.strip()
