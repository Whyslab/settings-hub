"""Screenshots: the options of bin/settings-shot (settings_hub/shot.py).

They live in ~/.config/settings-hub/screenshots.json; settings-shot reads the
file on every key press, so a change counts from the next screenshot and
nothing is reloaded. The file is written whole and atomically; a key at its
default is left out. A broken file is never overwritten: the page says so.

History keys are the option names (folder, name, copy, notify, editor, delay).

No GTK.
"""

from __future__ import annotations

import json
import shutil
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import shot
from .appearance import write_atomic

BACKEND = "screenshots"  # History backend name
WORKER = "screenshots"
INSTALL = {"satty": "sudo pacman -S --needed satty", "swappy": "sudo pacman -S --needed swappy"}


@dataclass
class Info:
    values: dict[str, Any] = field(default_factory=dict)
    broken: bool = False  # the file is there but cannot be read: nothing is written
    editors: dict[str, bool] = field(default_factory=dict)  # installed or not
    tools: dict[str, bool] = field(default_factory=dict)  # grim, slurp, magick, wl-copy
    folder: str = ""  # where pictures go now, expanded


class Backend:
    def __init__(self, workers=None, path: Path | None = None) -> None:
        self.workers = workers
        self.path = path or shot.config_path()
        self._lock = threading.Lock()

    def _load(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        if not isinstance(raw, dict):
            raise ValueError(f"{self.path}: not an object")
        return raw

    def values(self) -> dict[str, Any]:
        return shot.load(self.path).to_json()

    def write(self, changes: dict[str, Any]) -> None:
        cleaned = {k: shot.clean(k, v) for k, v in changes.items()}
        defaults = shot.DEFAULTS.to_json()
        with self._lock:
            raw = self._load()  # a broken file raises: never overwrite what we cannot read
            for key, value in cleaned.items():
                if value == defaults[key]:
                    raw.pop(key, None)
                else:
                    raw[key] = value
            write_atomic(self.path, json.dumps(raw, ensure_ascii=False, indent=1) + "\n",
                         mode=0o644)

    # ---- History's Applier -------------------------------------------------

    def read(self, keys: list[str]) -> dict[str, Any]:
        values = self.values()
        return {k: values[k] for k in keys if k in values}

    def apply(self, values: dict[str, Any]) -> None:
        self.write({k: v for k, v in values.items() if k in shot.KEYS})

    # ---- the page ------------------------------------------------------------

    def probe(self) -> Info:
        info = Info()
        try:
            self._load()
        except (OSError, ValueError):
            info.broken = True
        opts = shot.load(self.path)
        info.values = opts.to_json()
        info.folder = str(shot.folder_of(opts))
        info.editors = {e: bool(shutil.which(e)) for e in shot.EDITORS if e}
        info.tools = {t: bool(shutil.which(t)) for t in ("grim", "slurp", "magick", "wl-copy")}
        return info


def register(history, backend: Backend) -> Backend:
    history.register(BACKEND, backend)
    return backend
