"""settings-shot: a screenshot the way the Screenshots page set it up.

    python3 -m settings_hub.shot area|screen|window

Hyprland's Print keys run this (settings-hub.lua binds them to bin/settings-shot).
The options are in ~/.config/settings-hub/screenshots.json, written by the
page; a missing or broken file means the defaults, which do what the old
script did: ~/Pictures/Screenshots/2026-12-03_14-05-09.png, copied, a
notification.

* area: the pixels are taken first (grim of every output) and only then the
  screen is frozen (hyprpicker -r -z, only a backdrop) and a region picked
  (slurp); the region is cut out of the first capture. Taking it after slurp
  would lose tooltips and menus: slurp's full-screen layer makes them close.
* screen: every output at once.
* window: the focused window (hyprctl activewindow), at its place on screen.

grim captures all outputs at the largest scale, with the image's top left at
the layout's top left; slurp answers in layout (logical) coordinates, so the
cut is (x - left) * scale.

No GTK, standard library only: it must start fast on a key press.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import strings

MODES = ("area", "screen", "window")
DELAYS = (0, 3, 5, 10)
EDITORS = ("", "satty", "swappy")
NAME_DEFAULT = "%Y-%m-%d_%H-%M-%S"
NAME_MAX = 120


def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "settings-hub" / "screenshots.json"


def pictures_dir() -> Path:
    """XDG_PICTURES_DIR from user-dirs.dirs, else ~/Pictures."""
    home = Path.home()
    base = os.environ.get("XDG_CONFIG_HOME") or str(home / ".config")
    try:
        text = (Path(base) / "user-dirs.dirs").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        text = ""
    m = re.search(r'^XDG_PICTURES_DIR="([^"\n]*)"', text, re.M)
    if m and m.group(1).startswith("$HOME/"):
        return home / m.group(1)[len("$HOME/"):]
    if m and m.group(1).startswith("/"):
        return Path(m.group(1))
    return home / "Pictures"


def default_folder() -> str:
    return str(pictures_dir() / "Screenshots")


@dataclass
class Options:
    folder: str = ""  # "" = default_folder()
    name: str = NAME_DEFAULT
    copy: bool = True
    notify: bool = True
    editor: str = ""
    delay: int = 0

    def to_json(self) -> dict[str, Any]:
        return dict(self.__dict__)


DEFAULTS = Options()
KEYS = tuple(DEFAULTS.to_json())


def clean(key: str, value: Any) -> Any:
    """value as the options keep it, or ValueError."""
    if key == "folder":
        if not isinstance(value, str) or "\0" in value or len(value) > 4096:
            raise ValueError(key)
        value = value.strip()
        if value and not (value.startswith("/") or value.startswith("~/")):
            raise ValueError(key)  # never relative to wherever the key press runs
        return value
    if key == "name":
        if not isinstance(value, str):
            raise ValueError(key)
        value = value.strip()
        if not value or len(value) > NAME_MAX or "\0" in value or "\n" in value:
            raise ValueError(key)
        return value
    if key in ("copy", "notify"):
        if not isinstance(value, bool):
            raise ValueError(key)
        return value
    if key == "editor":
        if value not in EDITORS:
            raise ValueError(key)
        return value
    if key == "delay":
        if isinstance(value, bool) or value not in DELAYS:
            raise ValueError(key)
        return int(value)
    raise KeyError(key)


def load(path: Path | None = None) -> Options:
    """The options; a key that is missing or bad keeps its default."""
    path = path or config_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    out = Options()
    for key in KEYS:
        if key in raw:
            try:
                setattr(out, key, clean(key, raw[key]))
            except (KeyError, ValueError):
                pass
    return out


def folder_of(opts: Options) -> Path:
    folder = opts.folder or default_folder()
    return Path(os.path.expanduser(folder))


def file_name(template: str, when: time.struct_time | None = None) -> str:
    """The file name (without .png) for this moment: strftime, no slashes."""
    when = when or time.localtime()
    try:
        text = time.strftime(template, when)
    except ValueError:
        text = ""
    text = text.replace("/", "-").replace("\0", "").strip().strip(".")
    if not text:
        text = time.strftime(NAME_DEFAULT, when)
    return text[:NAME_MAX]


def place(tmp: Path, folder: Path, stem: str) -> Path:
    """Give tmp the name folder/stem.png, or stem-2.png, stem-3.png ... if taken.

    os.link fails on an existing name, so two presses in the same second never
    overwrite each other's picture (checking first and renaming would race)."""
    n = 1
    while True:
        path = folder / (f"{stem}.png" if n == 1 else f"{stem}-{n}.png")
        try:
            os.link(tmp, path)
        except FileExistsError:
            n += 1
            if n > 1000:
                raise
            continue
        except OSError:  # no hard links there (FAT, some network disks)
            try:  # claim the name first: replacing our own empty file races with no one
                os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            except FileExistsError:
                n += 1
                if n > 1000:
                    raise
                continue
            os.replace(tmp, path)
            return path
        tmp.unlink(missing_ok=True)
        return path


# ---- geometry -------------------------------------------------------------------

def layout_box(monitors: list[dict], image_w: int = 0) -> tuple[float, float, float]:
    """(left, top, scale) of what grim captures: the layout's top left in
    logical coordinates, and pixels per logical point.

    The scale is read off the picture when its width is given: grim's own
    choice (an integer scale on some versions, the fractional one on others)
    then cannot shift the crop. Without it, the largest output scale."""
    left = min(float(m.get("x", 0)) for m in monitors)
    top = min(float(m.get("y", 0)) for m in monitors)
    scale = max(float(m.get("scale", 1) or 1) for m in monitors)
    if image_w > 0:
        right = left
        for m in monitors:
            s = float(m.get("scale", 1) or 1)
            turned = int(m.get("transform", 0) or 0) % 2 == 1  # 90 or 270 degrees
            pixels = float(m.get("height" if turned else "width", 0) or 0)
            # Hyprland's logical sizes are whole; hyprctl rounds the scale (1.33)
            right = max(right, float(m.get("x", 0)) + round(pixels / s))
        if right > left:
            scale = image_w / (right - left)
    return left, top, scale


_GEOM = re.compile(r"^\s*(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)\s*$")


def crop_box(geom: str, box: tuple[float, float, float],
             image: tuple[int, int]) -> tuple[int, int, int, int] | None:
    """slurp's "X,Y WxH" -> (w, h, x, y) in the capture's pixels, clipped;
    None when nothing is left."""
    m = _GEOM.match(geom)
    if not m:
        return None
    gx, gy, gw, gh = (float(v) for v in m.groups())
    left, top, scale = box
    x = int((gx - left) * scale)
    y = int((gy - top) * scale)
    w = int(gw * scale + 0.999)
    h = int(gh * scale + 0.999)
    if x < 0:
        w, x = w + x, 0
    if y < 0:
        h, y = h + y, 0
    w = min(w, image[0] - x)
    h = min(h, image[1] - y)
    if w <= 0 or h <= 0:
        return None
    return w, h, x, y


def window_geom(active: dict) -> str | None:
    """hyprctl activewindow -j -> grim's "X,Y WxH", or None without a window."""
    at, size = active.get("at"), active.get("size")
    if not (isinstance(at, list) and isinstance(size, list) and len(at) == 2
            and len(size) == 2):
        return None
    try:
        x, y, w, h = (int(v) for v in (*at, *size))
    except (TypeError, ValueError):
        return None
    if w <= 0 or h <= 0:
        return None
    return f"{x},{y} {w}x{h}"


def png_size(path: Path) -> tuple[int, int]:
    """Width and height from a PNG's IHDR (grim writes PNG)."""
    with open(path, "rb") as fh:
        head = fh.read(24)
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")


# ---- running ----------------------------------------------------------------------

def run(argv: list[str], timeout: float = 15, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(argv, timeout=timeout, check=False, **kw)


def hyprctl_json(what: str) -> Any:
    done = run(["hyprctl", "-j", what], capture_output=True, text=True, errors="replace",
               timeout=5)
    if done.returncode != 0:
        raise RuntimeError(f"hyprctl {what}: {done.returncode}")
    return json.loads(done.stdout)


def notify(summary: str, body: str = "", icon: str = "", expire_ms: int = 0) -> None:
    if not shutil.which("notify-send"):
        return
    argv = ["notify-send", "-a", strings.SHOT_APP]
    if icon:
        argv += ["-i", icon]
    if expire_ms:
        argv += ["-t", str(expire_ms)]
    argv += ["--", summary]
    if body:
        argv.append(body)
    try:
        run(argv, timeout=5, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        pass


def detach(argv: list[str]) -> None:
    """Start a program that outlives us (the editor)."""
    subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def editor_argv(editor: str, path: Path, copy: bool) -> list[str] | None:
    if editor == "satty" and shutil.which("satty"):
        argv = ["satty", "--filename", str(path), "--output-filename", str(path),
                "--early-exit"]
        if copy:
            argv += ["--copy-command", "wl-copy"]
        return argv
    if editor == "swappy" and shutil.which("swappy"):
        return ["swappy", "-f", str(path), "-o", str(path)]
    return None


def capture(mode: str, tmp: Path) -> bool:
    """The picture into tmp; False when the person cancelled (Esc in slurp)."""
    if mode == "window":
        geom = window_geom(hyprctl_json("activewindow") or {})
        if geom is None:
            raise RuntimeError("no focused window")
        if run(["grim", "-g", geom, str(tmp)]).returncode != 0:
            raise RuntimeError("grim failed")
        return True
    if mode == "screen":
        if run(["grim", str(tmp)]).returncode != 0:
            raise RuntimeError("grim failed")
        return True
    # the whole screen waits in the private runtime folder, not in a folder a
    # gallery or a sync tool watches (only tmp must be next to the result)
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    fd, whole_name = tempfile.mkstemp(prefix=".settings-shot-", suffix=".png",
                                      dir=runtime if runtime and os.path.isdir(runtime)
                                      else tmp.parent)
    os.close(fd)
    whole = Path(whole_name)  # never a guessable name, even in a shared folder
    try:
        return _area(whole, tmp)
    finally:
        whole.unlink(missing_ok=True)


def _area(whole: Path, tmp: Path) -> bool:
    if run(["grim", str(whole)]).returncode != 0:
        raise RuntimeError("grim failed")
    picker = None
    try:
        if shutil.which("hyprpicker"):
            picker = subprocess.Popen(["hyprpicker", "-r", "-z"], stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL)
            time.sleep(0.2)
        done = run(["slurp"], capture_output=True, text=True, timeout=600)
        if done.returncode != 0 or not done.stdout.strip():
            return False
        geom = done.stdout.strip()
    finally:
        if picker is not None:
            picker.terminate()
            try:
                picker.wait(timeout=2)
            except subprocess.TimeoutExpired:
                picker.kill()
    monitors = hyprctl_json("monitors")
    size = png_size(whole)
    box = layout_box(monitors, size[0]) if monitors else (0.0, 0.0, 1.0)
    crop = crop_box(geom, box, size)
    if crop is None:
        return False
    w, h, x, y = crop
    if run(["magick", str(whole), "-crop", f"{w}x{h}+{x}+{y}", "+repage",
            str(tmp)]).returncode != 0:
        raise RuntimeError("magick failed")
    return True


def sweep(folder: Path, older_s: float = 3600) -> None:
    """Remove our own temporary files left by a shot that was killed (logout
    while drawing the area: no finally runs on SIGKILL)."""
    cutoff = time.time() - older_s
    for path in folder.glob(".settings-shot-*.png"):
        try:
            if path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            pass


def take(mode: str, opts: Options) -> Path | None:
    """One screenshot; its path, or None when cancelled."""
    if opts.delay:
        notify(strings.SHOT_IN.format(n=opts.delay), expire_ms=min(opts.delay, 3) * 1000)
        time.sleep(opts.delay)
    folder = folder_of(opts)
    folder.mkdir(parents=True, exist_ok=True)
    sweep(folder)
    fd, name = tempfile.mkstemp(prefix=".settings-shot-", suffix=".png", dir=folder)
    os.close(fd)
    tmp = Path(name)  # 0600 from mkstemp, and it stays so: a screenshot may show secrets
    try:
        if not capture(mode, tmp):
            return None
        path = place(tmp, folder, file_name(opts.name))
    finally:
        tmp.unlink(missing_ok=True)
    return path


def main(argv: list[str]) -> int:
    mode = argv[0] if argv else "area"
    if mode not in MODES:
        print(f"usage: settings-shot {{{'|'.join(MODES)}}}", file=sys.stderr)
        return 2
    # logout sends SIGTERM: exit through the finally blocks, temporary files go too
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    opts = load()
    try:
        path = take(mode, opts)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        notify(strings.SHOT_FAILED, str(exc))
        return 1
    if path is None:
        return 0
    edit = editor_argv(opts.editor, path, opts.copy) if opts.editor else None
    if edit is not None:
        try:
            detach(edit)
        except OSError:
            edit = None
    # copied as taken, at once: satty copies only on Enter or Ctrl+C (and then
    # replaces this), swappy not at all, and the editor may not start
    if opts.copy:
        try:
            with open(path, "rb") as fh:
                run(["wl-copy", "--type", "image/png"], stdin=fh, timeout=10)
        except (OSError, subprocess.SubprocessError):
            pass
    if opts.notify:
        notify(strings.SHOT_APP, path.name, icon=str(path))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
