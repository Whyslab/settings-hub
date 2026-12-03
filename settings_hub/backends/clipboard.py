"""Clipboard history: cliphist and the two `wl-paste --watch cliphist store`.

* The history is cliphist's database; `cliphist list` gives "ID<TAB>preview"
  newest first, `decode` the item, `delete` one item (its line on stdin),
  `wipe` all. Contents are never logged and never go to History.
* "How many to keep" is cliphist's own config file ($XDG_CONFIG_HOME/cliphist/
  config, lines "flag value"): `max-items N`. Every `cliphist store` reads it,
  so it counts from the next copy. Other lines are kept as they are.
* Recording is the two watchers the config starts at login (text and image).
  Pausing stops our own user's watchers (wl-paste ... --watch cliphist store,
  read from /proc);
  resuming starts the missing ones through Hyprland, so they are its children
  and not this window's. The pause lasts until the next login: the login lines
  are the config's to change.

No GTK.
"""

from __future__ import annotations

import logging
import os
import re
import shlex
import shutil
import signal
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import hypr
from .appearance import write_atomic

log = logging.getLogger(__name__)

BACKEND = "clipboard"  # History backend name
WORKER = "clipboard"
MAX_ITEMS = "max-items"
MAX_DEFAULT = 750  # cliphist's own default
MAX_LO, MAX_HI = 20, 5000
KINDS = ("text", "image")
WATCH = {kind: ["wl-paste", "--type", kind, "--watch", "cliphist", "store"] for kind in KINDS}
LIST_TIMEOUT_S = 10

Runner = Callable[..., subprocess.CompletedProcess]


def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "cliphist" / "config"


@dataclass(frozen=True)
class Item:
    id: str
    preview: str
    line: str  # the whole list line: what `cliphist delete` and `decode` take
    image: str = ""  # "png 1920x1080, 120 KiB" for a picture


@dataclass
class Info:
    installed: bool = False
    items: list[Item] = field(default_factory=list)
    max_items: int = MAX_DEFAULT
    recording: dict[str, bool] = field(default_factory=dict)  # kind -> a watcher runs


_BINARY = re.compile(r"^\[\[ binary data (?P<size>[\d.]+ \w+) (?P<fmt>\w+)"
                     r"(?: (?P<dim>\d+x\d+))? \]\]$")


def parse_list(text: str) -> list[Item]:
    out: list[Item] = []
    for line in text.split("\n"):
        ident, sep, preview = line.partition("\t")
        if not sep or not ident.isdigit():
            continue
        m = _BINARY.match(preview.strip())
        image = ""
        if m:
            image = " ".join(v for v in (m["fmt"], m["dim"]) if v) + f", {m['size']}"
        out.append(Item(ident, preview, line, image))
    return out


def parse_config(text: str) -> dict[str, str]:
    """cliphist's config: one "flag value" (or flag=value) per line."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = re.split(r"\s+|=", line, maxsplit=1)
        out[parts[0].strip()] = parts[1].strip() if len(parts) > 1 else ""
    return out


def set_config(text: str, key: str, value: str | None) -> str:
    """text with key's line replaced (or added, or removed for None)."""
    lines = text.splitlines()
    out: list[str] = []
    done = False
    for line in lines:
        stripped = line.strip()
        name = re.split(r"\s+|=", stripped, maxsplit=1)[0] if stripped else ""
        if name == key and not stripped.startswith("#"):
            if value is not None and not done:
                out.append(f"{key} {value}")
            done = True
            continue
        out.append(line)
    if value is not None and not done:
        out.append(f"{key} {value}")
    return "\n".join(out) + ("\n" if out else "")


def clean_max(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{MAX_ITEMS}: {value!r}")
    return max(MAX_LO, min(MAX_HI, int(value)))


def watchers(proc: Path = Path("/proc")) -> dict[str, list[int]]:
    """Our own user's running watchers, by kind: exact argv, the program by name."""
    uid = os.getuid()
    out: dict[str, list[int]] = {kind: [] for kind in (*KINDS, "primary")}
    try:
        entries = list(proc.iterdir())
    except OSError:
        return out
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            if entry.stat().st_uid != uid:
                continue
            argv = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        argv = [a.decode("utf-8", "replace") for a in argv if a]
        if not argv:
            continue
        kind = watch_kind(argv)
        if kind is not None:
            out[kind].append(int(entry.name))
    return out


def watch_kind(argv: list[str]) -> str | None:
    """"text", "image" or "primary" for a `wl-paste [--type T|-t T|--primary]
    --watch|-w cliphist [flags] store`, with paths; None for anything else.
    Without a type wl-paste watches whatever is copied, counted as text. The
    primary selection is its own kind: paused with the rest, never started."""
    if not argv or os.path.basename(argv[0]) != "wl-paste":
        return None
    at = next((i for i, a in enumerate(argv) if a in ("--watch", "-w")), None)
    if at is None:
        return None
    rest = argv[at + 1:]
    if len(rest) < 2 or os.path.basename(rest[0]) != "cliphist" or rest[-1] != "store":
        return None
    head = argv[1:at]
    if "--primary" in head or "-p" in head:
        return "primary"
    kind = "text"
    for i, arg in enumerate(head):
        if arg in ("--type", "-t") and i + 1 < len(head):
            kind = head[i + 1]
        elif arg.startswith("--type="):
            kind = arg.split("=", 1)[1]
    return "image" if kind.startswith("image") else "text"


def run(argv: list[str], stdin: bytes | None = None,
        timeout: float = 5) -> subprocess.CompletedProcess:
    return subprocess.run(argv, input=stdin, capture_output=True, timeout=timeout, check=False)


class Backend:
    def __init__(self, workers=None, runner: Runner | None = None, config: Path | None = None,
                 proc: Path = Path("/proc"), dispatch: Callable[[list[str]], None] | None = None,
                 kill: Callable[[int, int], None] = os.kill) -> None:
        self.workers = workers
        self.run = runner or run
        self.config = config or config_path()
        self.proc = proc
        self.dispatch = dispatch or self._dispatch
        self.kill = kill
        self._lock = threading.Lock()
        self._paused_primary: list[list[str]] = []  # started again as they were

    # ---- config -------------------------------------------------------------

    def _config_text(self) -> str:
        try:
            return self.config.read_text(encoding="utf-8")
        except FileNotFoundError:
            return ""

    def max_items(self) -> int:
        try:
            raw = parse_config(self._config_text()).get(MAX_ITEMS)
            return clean_max(int(raw)) if raw else MAX_DEFAULT
        except (OSError, ValueError, UnicodeDecodeError):
            return MAX_DEFAULT

    def set_max_items(self, value: Any) -> None:
        number = clean_max(value)
        with self._lock:
            text = self._config_text()  # unreadable raises: never overwrite it
            new = set_config(text, MAX_ITEMS, None if number == MAX_DEFAULT else str(number))
            write_atomic(self.config, new, mode=0o644)

    # ---- History's Applier -----------------------------------------------------

    def read(self, keys: list[str]) -> dict[str, Any]:
        return {MAX_ITEMS: self.max_items()} if MAX_ITEMS in keys else {}

    def apply(self, values: dict[str, Any]) -> None:
        if MAX_ITEMS in values:
            self.set_max_items(values[MAX_ITEMS])

    # ---- the list -------------------------------------------------------------

    def probe(self) -> Info:
        info = Info(installed=bool(shutil.which("cliphist")), max_items=self.max_items())
        running = watchers(self.proc)
        info.recording = {kind: bool(pids) for kind, pids in running.items()}
        if not info.installed:
            return info
        done = self.run(["cliphist", "list"], timeout=LIST_TIMEOUT_S)
        said = done.stderr.decode("utf-8", "replace")
        if done.returncode != 0 and "store something first" in said:
            return info  # no database yet: nothing was ever copied
        if done.returncode != 0:
            raise RuntimeError(done.stderr.decode("utf-8", "replace").strip()
                               or f"cliphist list: {done.returncode}")
        info.items = parse_list(done.stdout.decode("utf-8", "replace"))
        return info

    def decode(self, item: Item) -> bytes:
        done = self.run(["cliphist", "decode"], stdin=(item.line + "\n").encode())
        if done.returncode != 0:
            raise RuntimeError(f"cliphist decode: {done.returncode}")
        return done.stdout

    def copy(self, item: Item) -> None:
        data = self.decode(item)
        argv = ["wl-copy"]
        if item.image:
            argv += ["--type", f"image/{item.image.split()[0]}"]
        # wl-copy stays behind to serve the paste; it must not hold our pipes
        proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
        proc.communicate(data, timeout=5)
        if proc.returncode != 0:
            raise RuntimeError(f"wl-copy: {proc.returncode}")

    def delete(self, item: Item) -> None:
        done = self.run(["cliphist", "delete"], stdin=(item.line + "\n").encode())
        if done.returncode != 0:
            raise RuntimeError(f"cliphist delete: {done.returncode}")

    def wipe(self) -> None:
        done = self.run(["cliphist", "wipe"])
        if done.returncode != 0:
            raise RuntimeError(f"cliphist wipe: {done.returncode}")

    # ---- recording ------------------------------------------------------------

    def pause(self) -> None:
        for kind, pids in watchers(self.proc).items():
            for pid in pids:
                if kind == "primary":  # not ours to start from scratch: remember it
                    argv = self._argv(pid)
                    if argv and argv not in self._paused_primary:
                        self._paused_primary.append(argv)
                try:
                    self.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass

    def _argv(self, pid: int) -> list[str]:
        try:
            raw = (self.proc / str(pid) / "cmdline").read_bytes()
        except OSError:
            return []
        return [a.decode("utf-8", "replace") for a in raw.split(b"\0") if a]

    def resume(self) -> None:
        # Hyprland's exec says nothing when the program is missing
        for program in ("wl-paste", "cliphist"):
            if not shutil.which(program):
                raise FileNotFoundError(program)
        running = watchers(self.proc)
        for kind in KINDS:
            if not running[kind]:
                command = " ".join(WATCH[kind])
                self.dispatch(hypr.dual_dispatch(f"hl.dsp.exec_cmd({hypr.lua_str(command)})",
                                                 "exec", command))
        if not running.get("primary"):
            for argv in self._paused_primary:
                command = shlex.join(argv)
                self.dispatch(hypr.dual_dispatch(f"hl.dsp.exec_cmd({hypr.lua_str(command)})",
                                                 "exec", command))
        self._paused_primary = []

    @staticmethod
    def _dispatch(argv: list[str]) -> None:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=5, check=False,
                              stdin=subprocess.DEVNULL, errors="replace")
        if done.returncode != 0:
            raise RuntimeError(done.stderr.strip() or f"hyprctl: {done.returncode}")


def register(history, backend: Backend) -> Backend:
    history.register(BACKEND, backend)
    return backend
