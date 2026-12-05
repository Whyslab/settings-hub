"""«Рама» (Quickshell shell, ~/Projects/rama): which of her effects are on.

The switches live in ~/.config/rama/settings.json, the same file Theme.qml
watches; a change shows at once, nothing is restarted. A key that is missing
means "on" (the shell's default). Other keys of the file (motion, colors and
whatever comes later) are kept. A broken file is never overwritten.

History keys are the switch names below. No GTK.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

from ..sysutil import write_atomic

BACKEND = "rama"  # History backend name
WORKER = "rama"

# Switches of the page, in its order. True = the shell's default.
SWITCHES = ("glow", "flash", "timerLine", "batteryLine", "widgets", "toasts", "osd",
            "edgeTools", "spring", "amber")
# Two of them are stored as words: motion "spring"/"calm", colors "two"/"one".
WORDS = {"spring": ("motion", "spring", "calm"), "amber": ("colors", "two", "one")}


def config_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "rama" / "settings.json"


def installed() -> bool:
    """The shell is installed (her copy and the wrapper are in place)."""
    home = Path.home()
    return (home / ".local/share/rama/shell/shell.qml").exists() and bool(rama_command())


def rama_command() -> str | None:
    found = shutil.which("rama")
    if found:
        return found
    local = Path.home() / ".local/bin/rama"
    return str(local) if local.exists() else None


def value_of(raw: dict[str, Any], key: str) -> bool:
    if key in WORDS:
        name, on, _off = WORDS[key]
        return raw.get(name, on) != _off
    return raw.get(key) is not False


class Backend:
    def __init__(self, workers=None, path: Path | None = None) -> None:
        self.workers = workers
        self.path = path or config_path()
        self._lock = threading.Lock()

    def _load(self) -> dict[str, Any]:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        if not text.strip():
            return {}  # empty: the shell reads it as {} too
        raw = json.loads(text)
        if not isinstance(raw, dict):
            raise ValueError(f"{self.path}: not an object")
        return raw

    def values(self) -> dict[str, bool]:
        try:
            raw = self._load()
        except (OSError, ValueError):
            raw = {}
        return {k: value_of(raw, k) for k in SWITCHES}

    def broken(self) -> bool:
        try:
            self._load()
        except (OSError, ValueError):
            return True
        return False

    def write(self, changes: dict[str, bool]) -> None:
        with self._lock:
            raw = self._load()  # a broken file raises: never overwrite what we cannot read
            for key, on in changes.items():
                if key not in SWITCHES:
                    raise KeyError(key)
                on = bool(on)
                if key in WORDS:
                    name, _yes, no = WORDS[key]
                    if on:
                        if raw.get(name) == no:  # a word the shell may learn later stays
                            raw.pop(name)
                    else:
                        raw[name] = no
                elif on:
                    raw.pop(key, None)  # the default: leave it out
                else:
                    raw[key] = False
            self.path.parent.mkdir(parents=True, exist_ok=True)
            text = json.dumps(raw, ensure_ascii=False, indent=1) + "\n"
            write_atomic(self.path, text, mode=0o644)

    def edit_widgets(self) -> None:
        """Start (or end) moving the desk widgets: `rama ipc call desk edit`."""
        cmd = rama_command()
        if not cmd:
            raise RuntimeError("rama не установлена")
        try:
            r = subprocess.run([cmd, "ipc", "call", "desk", "edit"], capture_output=True,
                               text=True, timeout=10)
        except subprocess.TimeoutExpired:
            raise RuntimeError("«Рама» не ответила за 10 секунд") from None
        said = (r.stdout + r.stderr).strip()
        if "No running instances" in said:
            raise RuntimeError("«Рама» не запущена")
        # an old shell without the target: qs prints this and exits with 0
        if r.returncode != 0 or "not found" in said.lower():
            raise RuntimeError(said or f"rama: {r.returncode}")

    # ---- History's Applier -------------------------------------------------

    def read(self, keys: list[str]) -> dict[str, Any]:
        values = self.values()
        return {k: values[k] for k in keys if k in values}

    def apply(self, values: dict[str, Any]) -> None:
        self.write({k: bool(v) for k, v in values.items() if k in SWITCHES})


def register(history, backend: Backend) -> Backend:
    history.register(BACKEND, backend)
    return backend
