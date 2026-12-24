"""Rama (Quickshell shell, ~/Projects/rama): all of her variables.

What can be set is described by the shell itself, in settings-schema.json next
to her QML (~/.local/share/rama/shell/): key, kind (bool, int, float, color,
choice), default, limits, choices ([value, label] pairs), title and hint, in
groups. The page is built from it, so a new variable in the shell shows up here
without a change in this program.

Values live in ~/.config/rama/settings.json, the file Theme.qml watches; a
change shows at once, nothing is restarted. A key that is missing means the
default, and a value equal to the default is left out. Keys this page does not
know are kept. A broken file is never overwritten.

Two switches had words before: motion "spring"/"calm", colors "two"/"one". The
shell still reads them; this page writes booleans and clears the old word.

History keys are the variable keys. No GTK.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import strings
from ..sysutil import write_atomic

BACKEND = "rama"  # History backend name
WORKER = "rama"

KINDS = ("bool", "int", "float", "color", "choice")
# Old words of two switches: key -> (word key, its "off" value).
WORDS = {"spring": ("motion", "calm"), "amber": ("colors", "one")}
COLOR = re.compile(r"^#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$")


@dataclass(frozen=True)
class Item:
    key: str
    kind: str
    default: Any
    title: str
    hint: str = ""
    lo: float | None = None
    hi: float | None = None
    step: float | None = None
    unit: str = ""
    choices: tuple[tuple[str, str], ...] = ()  # (value, label) for kind "choice"


@dataclass(frozen=True)
class Group:
    id: str
    title: str
    note: str
    items: tuple[Item, ...]


def config_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "rama" / "settings.json"


def shell_dir() -> Path:
    return Path.home() / ".local/share/rama/shell"


def schema_path() -> Path:
    return shell_dir() / "settings-schema.json"


def installed() -> bool:
    """The shell is installed (her copy and the wrapper are in place)."""
    return (shell_dir() / "shell.qml").exists() and bool(rama_command())


def rama_command() -> str | None:
    found = shutil.which("rama")
    if found:
        return found
    local = Path.home() / ".local/bin/rama"
    return str(local) if local.exists() else None


def _item(raw: Any) -> Item | None:
    """One variable of the schema, or None when it is not usable."""
    if not isinstance(raw, dict):
        return None
    key, kind = raw.get("key"), raw.get("kind")
    if not isinstance(key, str) or not key or kind not in KINDS:
        return None
    default = raw.get("default")
    if kind == "bool" and not isinstance(default, bool):
        return None
    if kind in ("int", "float") and (isinstance(default, bool)
                                     or not isinstance(default, (int, float))):
        return None
    if kind == "color" and not isinstance(default, str):
        return None
    choices: tuple[tuple[str, str], ...] = ()
    if kind == "choice":
        pairs = raw.get("choices")
        if not isinstance(pairs, list):
            return None
        for pair in pairs:
            if isinstance(pair, list) and len(pair) == 2 and all(isinstance(x, str) for x in pair) \
                    and pair[0] not in (v for v, _ in choices):
                choices += ((pair[0], pair[1]),)
        if default not in (v for v, _ in choices):
            return None

    def num(name: str) -> float | None:
        v = raw.get(name)
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    return Item(key=key, kind=kind, default=default, title=str(raw.get("title") or key),
                hint=str(raw.get("hint") or ""), lo=num("lo"), hi=num("hi"),
                step=num("step"), unit=str(raw.get("unit") or ""), choices=choices)


def parse_schema(text: str) -> tuple[Group, ...]:
    data = json.loads(text)
    groups = []
    seen: set[str] = set()
    for g in data.get("groups", []) if isinstance(data, dict) else []:
        if not isinstance(g, dict):
            continue
        items = []
        for raw in g.get("items", []):
            item = _item(raw)
            if item is not None and item.key not in seen:
                seen.add(item.key)
                items.append(item)
        if items:
            groups.append(Group(id=str(g.get("id") or len(groups)),
                                title=str(g.get("title") or ""),
                                note=str(g.get("note") or ""), items=tuple(items)))
    return tuple(groups)


def js_round(n: float) -> int:
    """Math.round of Theme.qml: halves go up (Python's round goes to even)."""
    return math.floor(n + 0.5)


def value_of(raw: dict[str, Any], item: Item) -> Any:
    """What the shell uses for this variable (same rules as Theme.qml)."""
    v = raw.get(item.key)
    if item.kind == "bool":
        if isinstance(v, bool):
            return v
        if item.key in WORDS:
            name, off = WORDS[item.key]
            if raw.get(name) == off:
                return False
        return item.default
    if item.kind in ("int", "float"):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            return item.default
        lo = item.lo if item.lo is not None else -math.inf
        hi = item.hi if item.hi is not None else math.inf
        n = max(lo, min(hi, float(v)))
        return js_round(n) if item.kind == "int" else n
    if item.kind == "choice":
        return v if any(v == c for c, _ in item.choices) else item.default
    return v if isinstance(v, str) and COLOR.match(v) else item.default


class Backend:
    def __init__(self, workers=None, path: Path | None = None,
                 schema: Path | None = None) -> None:
        self.workers = workers
        self.path = path or config_path()
        self.schema_file = schema or schema_path()
        self._lock = threading.Lock()
        self._schema: tuple[float, tuple[Group, ...]] | None = None

    # ---- what can be set ---------------------------------------------------

    def groups(self) -> tuple[Group, ...]:
        """The shell's schema; empty when she is missing or the file is broken."""
        try:
            stamp = self.schema_file.stat().st_mtime
        except OSError:
            return ()
        if self._schema is None or self._schema[0] != stamp:
            try:
                parsed = parse_schema(self.schema_file.read_text(encoding="utf-8"))
            except (OSError, ValueError, AttributeError, TypeError):
                parsed = ()
            self._schema = (stamp, parsed)
        return self._schema[1]

    def items(self) -> dict[str, Item]:
        return {it.key: it for g in self.groups() for it in g.items}

    # ---- the values --------------------------------------------------------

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

    def values(self) -> dict[str, Any]:
        try:
            raw = self._load()
        except (OSError, ValueError):
            raw = {}
        return {k: value_of(raw, it) for k, it in self.items().items()}

    def broken(self) -> bool:
        try:
            self._load()
        except (OSError, ValueError):
            return True
        return False

    @staticmethod
    def check(item: Item, value: Any) -> Any:
        """The value as it is stored, or ValueError."""
        if item.kind == "bool":
            if not isinstance(value, bool):
                raise ValueError(strings.RAMA_NEEDS_BOOL.format(name=item.key))
            return value
        if item.kind in ("int", "float"):
            if isinstance(value, bool) or not isinstance(value, (int, float)) \
                    or not math.isfinite(value):
                raise ValueError(strings.RAMA_NEEDS_NUMBER.format(name=item.title))
            if item.lo is not None and value < item.lo:
                raise ValueError(strings.RAMA_TOO_LOW.format(name=item.title, limit=item.lo))
            if item.hi is not None and value > item.hi:
                raise ValueError(strings.RAMA_TOO_HIGH.format(name=item.title, limit=item.hi))
            return js_round(value) if item.kind == "int" else round(float(value), 4)
        if item.kind == "choice":
            if not any(value == c for c, _ in item.choices):
                raise ValueError(strings.RAMA_NO_CHOICE.format(name=item.title))
            return value
        text = str(value or "").strip()
        if text and not COLOR.match(text):
            raise ValueError(strings.RAMA_NEEDS_COLOR.format(name=item.title))
        return text.lower()

    def write(self, changes: dict[str, Any]) -> None:
        items = self.items()
        with self._lock:
            raw = self._load()  # a broken file raises: never overwrite what we cannot read
            for key, value in changes.items():
                item = items.get(key)
                if item is None:
                    raise KeyError(key)
                value = self.check(item, value)
                if key in WORDS:
                    name, off = WORDS[key]
                    if raw.get(name) == off:  # the old word goes; another word stays
                        raw.pop(name)
                if value == item.default or (item.kind == "color" and value == ""):
                    raw.pop(key, None)  # the default: leave it out
                else:
                    raw[key] = value
            self.path.parent.mkdir(parents=True, exist_ok=True)
            text = json.dumps(raw, ensure_ascii=False, indent=1) + "\n"
            write_atomic(self.path, text, mode=0o644)

    def reset_all(self) -> dict[str, Any]:
        """Every known variable back to its default; returns the values before."""
        before = self.values()
        self.write({k: it.default for k, it in self.items().items()})
        return before

    def edit_widgets(self) -> None:
        """Start (or end) moving the desk widgets: `rama ipc call desk edit`."""
        cmd = rama_command()
        if not cmd:
            raise RuntimeError(strings.RAMA_NO_COMMAND)
        try:
            r = subprocess.run([cmd, "ipc", "call", "desk", "edit"], capture_output=True,
                               text=True, timeout=10)
        except subprocess.TimeoutExpired:
            raise RuntimeError(strings.RAMA_NO_ANSWER) from None
        said = (r.stdout + r.stderr).strip()
        if "No running instances" in said:
            raise RuntimeError(strings.RAMA_NOT_RUNNING)
        # an old shell without the target: qs prints this and exits with 0
        if r.returncode != 0 or "not found" in said.lower():
            raise RuntimeError(said or f"rama: {r.returncode}")

    # ---- History's Applier -------------------------------------------------

    def read(self, keys: list[str]) -> dict[str, Any]:
        values = self.values()
        return {k: values[k] for k in keys if k in values}

    def apply(self, values: dict[str, Any]) -> None:
        items = self.items()
        self.write({k: v for k, v in values.items() if k in items})


def register(history, backend: Backend) -> Backend:
    history.register(BACKEND, backend)
    return backend
