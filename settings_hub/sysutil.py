"""Small helpers the backends share: running a command, writing a file, paths.

No GTK. Each used to be copied into several backends.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

Result = tuple[int, str, str]  # returncode, stdout, stderr


def c_locale() -> dict[str, str]:
    """The environment for a command whose output is parsed: English words (they
    must not depend on the session's language), UTF-8 names (a network or a
    device may be called anything). Read at call time: tests and the session
    change the environment."""
    return {**os.environ, "LC_ALL": "C.UTF-8"}


def run(argv: list[str], timeout: float) -> Result:
    """A short command, its output as text; never raises (127 when it cannot
    start or times out). Odd bytes in a name are replaced, not an error."""
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                              check=False, stdin=subprocess.DEVNULL, errors="replace",
                              env=c_locale())
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, "", str(exc)
    return done.returncode, done.stdout, done.stderr


def read_text(path: str | Path) -> str:
    """A small file, stripped; "" when it cannot be read."""
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config"))


def hypr_dir() -> Path:
    return config_home() / "hypr"


def write_atomic(path: Path, text: str, mode: int | None = None,
                 follow_links: bool = True) -> None:
    """Write text to path through a temporary file and a rename: a reader never
    sees half a file. mode None keeps the old file's mode (0644 for a new one).
    follow_links: a symlinked file (dotfiles) is written where it points and
    stays a link; False replaces the link itself."""
    if follow_links:
        path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode is None:
        try:
            mode = path.stat().st_mode & 0o777
        except FileNotFoundError:
            mode = 0o644
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
