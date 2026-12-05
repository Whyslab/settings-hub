"""The «Рама» page in the real window: switches write ~/.config/rama/settings.json.

    python3 gui_rama.py REPO STATE_DIR OUT.json [SHOTS_DIR]

Run by test_gui_rama.py on a private Xvfb with HOME in a temporary folder.
Not collected by pytest.
"""

import json
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
repo, state_dir, out_path = (Path(a) for a in sys.argv[1:4])
shots = Path(sys.argv[4]) if len(sys.argv) > 4 else None
sys.path.insert(0, str(repo))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from settings_hub import settings  # noqa: E402
from settings_hub.backends import rama_look as rb  # noqa: E402
from settings_hub.history import History  # noqa: E402
from settings_hub.window import Window  # noqa: E402
from settings_hub.workers import Workers  # noqa: E402


def spin(seconds: float) -> None:
    end = time.monotonic() + seconds
    ctx = GLib.MainContext.default()
    while time.monotonic() < end:
        ctx.iteration(False)


def shoot(name: str) -> None:
    if shots is not None:
        spin(0.6)
        subprocess.run(["magick", "import", "-window", "root", str(shots / f"{name}.png")],
                       check=False)


errors = []
sys.excepthook = lambda kind, value, tb: errors.append(f"{kind.__name__}: {value}")

app = Gtk.Application(application_id="io.github.whyslab.SettingsHubRama",
                      flags=Gio.ApplicationFlags.NON_UNIQUE)
app.register(None)
workers = Workers()
history = History(state_dir / "history.jsonl")
backend = rb.register(history, rb.Backend(workers))
win = Window(app, history, workers, state_dir, {rb.BACKEND: backend},
             settings=settings.Settings(state_dir / "settings.json"))
win.set_default_size(920, 1100)
win.present()
out: dict = {}

win.show_page("rama")
spin(2.0)
page = win._pages["rama"]
out["shown"] = {k: s.get_active() for k, s in page.switches.items()}
out["sensitive"] = page.switches["glow"].get_sensitive()
out["banner"] = page.banner.get_visible()
shoot("rama-1")
page.switches["glow"].set_active(False)
spin(1.0)
page.switches["spring"].set_active(False)
spin(1.0)
out["after_off"] = json.loads(backend.path.read_text())
shoot("rama-2")
win.undo_last()
spin(1.5)
out["after_undo"] = json.loads(backend.path.read_text())
out["shown_after_undo"] = {k: s.get_active() for k, s in page.switches.items()}
out["history"] = [[e.key for e in g.entries] for g in history.groups()]
out["errors"] = errors
out_path.write_text(json.dumps(out, ensure_ascii=False))
workers.stop() if hasattr(workers, "stop") else None
