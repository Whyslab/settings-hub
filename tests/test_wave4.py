"""Wave 4: screenshots (settings-shot and its options), clipboard, protection."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import time
from pathlib import Path

import pytest

from settings_hub import shot
from settings_hub.backends import clipboard as cb
from settings_hub.backends import screenshots as sb
from settings_hub.backends import security as sec
from settings_hub.binds import writer

# ---- settings-shot ------------------------------------------------------------------


def test_options_load_defaults_and_bad_values(tmp_path):
    path = tmp_path / "screenshots.json"
    assert shot.load(path) == shot.Options()
    path.write_text("not json")
    assert shot.load(path) == shot.Options()
    path.write_text(json.dumps({"delay": 7, "copy": "yes", "editor": "gimp", "name": "",
                                "folder": "relative/dir", "notify": False}))
    opts = shot.load(path)
    assert (opts.delay, opts.copy, opts.editor, opts.name, opts.folder, opts.notify) == \
        (0, True, "", shot.NAME_DEFAULT, "", False)


def test_clean_refuses_what_settings_shot_cannot_use():
    with pytest.raises(ValueError):
        shot.clean("delay", True)  # bool is an int in Python
    with pytest.raises(ValueError):
        shot.clean("name", "a\nb")
    with pytest.raises(ValueError):
        shot.clean("folder", "pics")
    assert shot.clean("folder", " ~/Pics ") == "~/Pics"
    with pytest.raises(KeyError):
        shot.clean("colour", 1)


def test_file_name_never_has_a_slash_and_falls_back():
    when = time.struct_time((2026, 12, 3, 14, 5, 9, 3, 337, 0))
    assert shot.file_name("%Y-%m-%d_%H-%M-%S", when) == "2026-12-03_14-05-09"
    assert "/" not in shot.file_name("%Y/%m/%d", when)
    assert shot.file_name("...", when) == "2026-12-03_14-05-09"


def test_place_never_overwrites(tmp_path):
    first = tmp_path / ".a.png"
    first.write_bytes(b"one")
    second = tmp_path / ".b.png"
    second.write_bytes(b"two")
    p1 = shot.place(first, tmp_path, "shot")
    p2 = shot.place(second, tmp_path, "shot")
    assert (p1.name, p2.name) == ("shot.png", "shot-2.png")
    assert p1.read_bytes() == b"one" and p2.read_bytes() == b"two"
    assert not first.exists() and not second.exists()


def test_crop_box_scales_and_offsets_from_the_layout():
    monitors = [{"x": -1920, "y": 0, "scale": 1}, {"x": 0, "y": 0, "scale": 1.5}]
    box = shot.layout_box(monitors)
    assert box == (-1920.0, 0.0, 1.5)
    # 100,50 100x20 on the second monitor -> (100+1920)*1.5
    assert shot.crop_box("100,50 100x20", box, (6000, 2000)) == (150, 30, 3030, 75)
    assert shot.crop_box("garbage", box, (10, 10)) is None
    assert shot.crop_box("5000,0 10x10", (0, 0, 1), (100, 100)) is None
    assert shot.crop_box("-10,-10 30x30", (0, 0, 1), (100, 100)) == (20, 20, 0, 0)


def test_window_geom():
    assert shot.window_geom({"at": [10, 20], "size": [300, 200]}) == "10,20 300x200"
    assert shot.window_geom({}) is None
    assert shot.window_geom({"at": [0, 0], "size": [0, 5]}) is None


def test_pictures_dir_follows_user_dirs(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    (tmp_path / "user-dirs.dirs").write_text('XDG_PICTURES_DIR="$HOME/Bilder"\n')
    assert shot.pictures_dir() == Path.home() / "Bilder"


def test_editor_argv_keeps_the_file_and_copies(monkeypatch, tmp_path):
    monkeypatch.setattr(shot.shutil, "which", lambda name: f"/usr/bin/{name}")
    argv = shot.editor_argv("satty", tmp_path / "a.png", copy=True)
    assert argv[:3] == ["satty", "--filename", str(tmp_path / "a.png")]
    assert "--copy-command" in argv and "--early-exit" in argv
    assert "--copy-command" not in shot.editor_argv("satty", tmp_path / "a.png", copy=False)
    monkeypatch.setattr(shot.shutil, "which", lambda name: None)
    assert shot.editor_argv("satty", tmp_path / "a.png", copy=True) is None


def test_lua_binds_print_keys_to_settings_shot():
    text = writer.lua_text("/d", "/b")
    assert 'hl.unbind("Print")' in text
    assert 'hl.bind("ALT + Print", hl.dsp.exec_cmd("/b/settings-shot window"))' in text
    assert 'hl.bind("SUPER + SHIFT + S", hl.dsp.exec_cmd("/b/settings-shot area"))' in text


def test_settings_shot_wrapper_keeps_cwd_off_the_path():
    text = (Path(__file__).resolve().parent.parent / "bin" / "settings-shot").read_text()
    assert "python3 -P -m settings_hub.shot" in text


# ---- the Screenshots backend --------------------------------------------------------


def test_screenshots_write_keeps_only_changes_and_round_trips(tmp_path):
    path = tmp_path / "s.json"
    backend = sb.Backend(path=path)
    backend.write({"delay": 5, "copy": True})
    assert json.loads(path.read_text()) == {"delay": 5}  # copy is the default: left out
    assert backend.read(["delay", "copy"]) == {"delay": 5, "copy": True}
    backend.apply({"delay": 0})
    assert json.loads(path.read_text()) == {}


def test_screenshots_never_overwrite_a_broken_file(tmp_path):
    path = tmp_path / "s.json"
    path.write_text("{oops")
    backend = sb.Backend(path=path)
    with pytest.raises(ValueError):
        backend.write({"delay": 3})
    assert path.read_text() == "{oops"
    assert backend.probe().broken


def test_screenshots_refuse_bad_values(tmp_path):
    backend = sb.Backend(path=tmp_path / "s.json")
    with pytest.raises(ValueError):
        backend.write({"editor": "rm -rf"})
    assert not (tmp_path / "s.json").exists()


# ---- Clipboard -------------------------------------------------------------------------


def test_parse_list_texts_and_pictures():
    text = ("12\thello world\n11\t[[ binary data 120 KiB png 1920x1080 ]]\n"
            "bad line\n10\ttab\tinside\n")
    items = cb.parse_list(text)
    assert [i.id for i in items] == ["12", "11", "10"]
    assert items[1].image == "png 1920x1080, 120 KiB"
    assert items[2].preview == "tab\tinside" and items[2].line == "10\ttab\tinside"


def test_config_set_keeps_other_lines():
    text = "# mine\npreview-width 50\nmax-items 100\n"
    assert cb.parse_config(text) == {"preview-width": "50", "max-items": "100"}
    new = cb.set_config(text, "max-items", "300")
    assert new == "# mine\npreview-width 50\nmax-items 300\n"
    assert cb.set_config(new, "max-items", None) == "# mine\npreview-width 50\n"
    assert cb.set_config("", "max-items", "40") == "max-items 40\n"
    assert cb.parse_config("max-items=20") == {"max-items": "20"}


def test_max_items_round_trip_and_clamp(tmp_path):
    config = tmp_path / "cliphist" / "config"
    backend = cb.Backend(config=config)
    assert backend.max_items() == cb.MAX_DEFAULT
    backend.apply({cb.MAX_ITEMS: 99999})
    assert config.read_text() == f"max-items {cb.MAX_HI}\n"
    assert backend.read([cb.MAX_ITEMS]) == {cb.MAX_ITEMS: cb.MAX_HI}
    backend.set_max_items(cb.MAX_DEFAULT)
    assert config.read_text() == ""
    with pytest.raises(ValueError):
        backend.set_max_items(True)


def _fake_proc(root: Path, pid: int, argv: list[str]) -> None:
    d = root / str(pid)
    d.mkdir()
    (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")


def test_watchers_match_wl_paste_cliphist_store_only(tmp_path):
    _fake_proc(tmp_path, 10, ["/usr/bin/wl-paste", "--type", "text", "--watch", "cliphist",
                              "store"])
    _fake_proc(tmp_path, 11, ["wl-paste", "--type", "image", "--watch", "cliphist", "store"])
    _fake_proc(tmp_path, 12, ["sh", "-c", "wl-paste --type text --watch cliphist store"])
    _fake_proc(tmp_path, 13, ["wl-paste", "--type", "text", "--watch", "other"])
    _fake_proc(tmp_path, 14, ["wl-paste", "--watch", "/usr/bin/cliphist", "store"])
    _fake_proc(tmp_path, 15, ["wl-paste", "-t", "image/png", "--watch", "cliphist", "store"])
    _fake_proc(tmp_path, 16, ["grep", "--watch", "cliphist", "store"])
    (tmp_path / "self").mkdir()
    got = cb.watchers(tmp_path)
    assert sorted(got["text"]) == [10, 14] and sorted(got["image"]) == [11, 15]


def test_pause_kills_only_watchers_and_resume_starts_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(cb.shutil, "which", lambda name: f"/usr/bin/{name}")
    _fake_proc(tmp_path, 21, ["wl-paste", "--type", "text", "--watch", "cliphist", "store"])
    killed, sent = [], []
    backend = cb.Backend(proc=tmp_path, kill=lambda pid, sig: killed.append((pid, sig)),
                         dispatch=sent.append)
    backend.pause()
    assert killed == [(21, signal.SIGTERM)]
    backend.resume()  # text runs (in the fake /proc), image does not
    assert len(sent) == 1
    assert "wl-paste --type image --watch cliphist store" in sent[0][4]


def test_delete_sends_the_whole_line_on_stdin():
    calls = []

    def runner(argv, stdin=None, timeout=5):
        calls.append((argv, stdin))
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    backend = cb.Backend(runner=runner)
    backend.delete(cb.Item("7", "secret\tx", "7\tsecret\tx"))
    assert calls == [(["cliphist", "delete"], b"7\tsecret\tx\n")]


# ---- Protection --------------------------------------------------------------------------

RULES = """\
### tuple ### allow any any 0.0.0.0/0 any 0.0.0.0/0 in_lo
### tuple ### allow tcp 4533 0.0.0.0/0 any 192.168.1.0/24 in comment=4e61766964726f6d65
### tuple ### allow tcp 22 0.0.0.0/0 any 0.0.0.0/0 OpenSSH - in
### tuple ### deny udp 8000:8100 0.0.0.0/0 any 0.0.0.0/0 in
-A ufw-user-input -p tcp --dport 4533 -j ACCEPT
"""

SS = """\
tcp LISTEN 0 4096 127.0.0.1:631 0.0.0.0:* users:(("cupsd",pid=1,fd=3))
tcp LISTEN 0 4096 0.0.0.0:4533 0.0.0.0:* users:(("navidrome",pid=2,fd=3))
tcp LISTEN 0 4096 [::]:4533 [::]:* users:(("navidrome",pid=2,fd=4))
tcp LISTEN 0 4096 100.91.1.2%tailscale0:50730 0.0.0.0:*
tcp ESTAB 0 0 10.0.0.5:22 10.0.0.9:5555
udp UNCONN 0 0 0.0.0.0:41641 0.0.0.0:*
udp UNCONN 0 0 0.0.0.0:45000 0.0.0.0:* users:(("firefox",pid=3,fd=9))
udp UNCONN 0 0 10.0.0.5:5353 0.0.0.0:* users:(("avahi",pid=4,fd=9))
tcp LISTEN 0 4096 192.168.1.4:8080 0.0.0.0:* users:(("python3",pid=5,fd=3))
"""


def test_parse_enabled():
    assert sec.parse_enabled("# x\nENABLED=yes\n") is True
    assert sec.parse_enabled("ENABLED=no") is False
    assert sec.parse_enabled("nothing") is None


def test_parse_rules_and_comments():
    rules = sec.parse_rules(RULES)
    assert [(r.action, r.proto, r.port, r.src, r.direction) for r in rules] == [
        ("allow", "any", "any", "0.0.0.0/0", "in_lo"),
        ("allow", "tcp", "4533", "192.168.1.0/24", "in"),
        ("allow", "tcp", "22", "0.0.0.0/0", "in"),
        ("deny", "udp", "8000:8100", "0.0.0.0/0", "in"),
    ]
    assert rules[1].comment == "Navidrome"


def test_parse_ss_keeps_services_only():
    got = [(li.proto, li.port, li.scope, li.program) for li in sec.parse_ss(SS)]
    assert got == [
        ("tcp", 4533, "all", "navidrome"),
        ("tcp", 8080, "lan", "python3"),
        ("udp", 41641, "all", "Tailscale"),
        ("tcp", 50730, "tailscale", "Tailscale"),
    ]


def test_allowed_by_ports_ranges_and_loopback():
    rules = sec.parse_rules(RULES)
    assert sec.allowed_by(sec.Listener("tcp", 4533, "all", ""), rules) == "limited"  # from LAN
    assert sec.allowed_by(sec.Listener("tcp", 22, "all", ""), rules) == "open"
    assert sec.allowed_by(sec.Listener("tcp", 8080, "all", ""), rules) is None  # in_lo: no
    assert sec.allowed_by(sec.Listener("udp", 8050, "all", ""), rules) is None  # deny
    on_card = sec.parse_rules(
        "### tuple ### allow any any 0.0.0.0/0 any 0.0.0.0/0 in_tailscale0\n")
    assert sec.allowed_by(sec.Listener("tcp", 8080, "all", ""), on_card) == "limited"


def test_default_input_policy():
    assert sec.parse_input_accept('DEFAULT_INPUT_POLICY="ACCEPT"\n')
    assert not sec.parse_input_accept('DEFAULT_INPUT_POLICY="DROP"\n')
    assert not sec.parse_input_accept("# DEFAULT_INPUT_POLICY=ACCEPT\n")


def test_password_auth_first_value_wins_default_yes():
    assert sec.password_auth([]) is True
    assert sec.password_auth(["PasswordAuthentication no\n", "PasswordAuthentication yes"]) \
        is False
    assert sec.password_auth(["#PasswordAuthentication no\n"]) is True


@pytest.mark.parametrize(("rc", "err", "kind"), [
    (126, "Not authorized", PermissionError),
    (127, "Error executing command as another user: No authentication agent found.",
     sec.NoAgent),
    (1, "ERROR: problem running", RuntimeError),
])
def test_firewall_errors(rc, err, kind, monkeypatch):
    monkeypatch.setattr(sec.os, "access", lambda *a: True)  # CI has no /usr/bin/ufw
    calls = []

    def runner(argv, timeout=5):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, rc, "", err)

    with pytest.raises(kind):
        sec.Backend(runner=runner).set_firewall(False)
    assert calls == [[sec.PKEXEC, "/bin/sh", "-c", sec.SCRIPTS[False]]]


def test_firewall_scripts_are_fixed_and_restart_tailscale():
    for on, script in sec.SCRIPTS.items():
        assert script.startswith("set -e; /usr/bin/ufw ")
        # only a running tailscaled is restarted: no failure on a machine without it
        assert script.endswith("is-active tailscaled.service; then /usr/bin/systemctl "
                               "try-restart tailscaled.service; fi")
        assert ("--force enable" in script) == on


def test_ssh_uses_systemctl_by_full_path():
    calls = []

    def runner(argv, timeout=5):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    backend = sec.Backend(runner=runner)
    backend.set_ssh(True)
    backend.set_ssh_boot(False)
    assert calls == [["/usr/bin/systemctl", "start", "sshd.service"],
                     ["/usr/bin/systemctl", "disable", "sshd.service"]]


def test_probe_reads_files_without_root(tmp_path, monkeypatch):
    files = {sec.UFW_CONF: "ENABLED=yes\n", sec.RULE_FILES[0]: RULES, sec.RULE_FILES[1]: ""}

    def runner(argv, timeout=5):
        if argv[0] == "ss":
            return subprocess.CompletedProcess(argv, 0, SS, "")
        if argv[2] == "ufw.service":
            return subprocess.CompletedProcess(argv, 0, "ActiveState=active\n", "")
        return subprocess.CompletedProcess(
            argv, 0, "LoadState=loaded\nActiveState=inactive\nUnitFileState=disabled\n", "")

    monkeypatch.setattr(sec.os, "access", lambda *a: True)  # CI has no /usr/bin/ufw
    info = sec.Backend(runner=runner, read=files.get).probe()
    assert info.firewall is True and len(info.rules) == 4
    assert info.sshd and not info.ssh_running and not info.ssh_boot
    assert os.path.basename(sec.SSHD_CONFIG) == "sshd_config"


def _fake_capture(monkeypatch, slurp_rc=0, geom="0,0 10x10"):
    png = b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + (100).to_bytes(4, "big") * 2

    def run(argv, timeout=15, **kw):
        if argv[0] == "grim":
            Path(argv[-1]).write_bytes(png)
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[0] == "slurp":
            return subprocess.CompletedProcess(argv, slurp_rc, geom if slurp_rc == 0 else "", "")
        if argv[0] == "magick":
            Path(argv[-1]).write_bytes(png)
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(argv)

    monkeypatch.setattr(shot, "run", run)
    monkeypatch.setattr(shot.shutil, "which", lambda name: None)  # no hyprpicker
    monkeypatch.setattr(shot, "hyprctl_json", lambda what: [{"x": 0, "y": 0, "scale": 1}])


@pytest.mark.parametrize(("mode", "slurp_rc", "kept"), [
    ("screen", 0, 1), ("area", 0, 1), ("area", 1, 0)])
def test_take_leaves_only_the_picture(tmp_path, monkeypatch, mode, slurp_rc, kept):
    _fake_capture(monkeypatch, slurp_rc)
    opts = shot.Options(folder=str(tmp_path), name="pic")
    path = shot.take(mode, opts)
    assert sorted(p.name for p in tmp_path.iterdir()) == (["pic.png"] if kept else [])
    assert (path is not None) == bool(kept)
    if path is not None:
        assert path.stat().st_mode & 0o777 == 0o600  # may show secrets


def test_resume_without_wl_paste_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(cb.shutil, "which", lambda name: None if name == "wl-paste" else name)
    sent = []
    with pytest.raises(FileNotFoundError):
        cb.Backend(proc=tmp_path, dispatch=sent.append).resume()
    assert sent == []


def test_crop_scale_comes_from_the_picture():
    # 1920x1080 panel at 150 %: 1280x720 points. grim may give 1920 or 2560 wide.
    mons = [{"x": 0, "y": 0, "width": 1920, "height": 1080, "scale": 1.5}]
    assert shot.layout_box(mons, 1920) == (0.0, 0.0, 1.5)
    assert shot.layout_box(mons, 2560) == (0.0, 0.0, 2.0)
    assert shot.crop_box("100,100 200x100", shot.layout_box(mons, 2560), (2560, 1440)) == (
        400, 200, 200, 200)
    # two side by side, the second turned on its side
    two = mons + [{"x": 1280, "y": 0, "width": 1920, "height": 1080, "scale": 1,
                   "transform": 1}]
    assert shot.layout_box(two, 2360)[2] == 1.0  # 1280 + 1080 points


def test_place_without_hard_links_never_overwrites(tmp_path, monkeypatch):
    def no_link(src, dst):
        raise OSError("no hard links")

    monkeypatch.setattr(shot.os, "link", no_link)
    (tmp_path / "a.png").write_bytes(b"old")
    tmp = tmp_path / "t.tmp"
    tmp.write_bytes(b"new")
    got = shot.place(tmp, tmp_path, "a")
    assert got.name == "a-2.png" and got.read_bytes() == b"new"
    assert (tmp_path / "a.png").read_bytes() == b"old" and not tmp.exists()


def test_firewall_without_ufw_says_so(monkeypatch):
    monkeypatch.setattr(sec.os, "access", lambda *a: False)
    with pytest.raises(sec.NoUfw):
        sec.Backend(runner=lambda *a, **k: None).set_firewall(True)


def test_allowed_by_destination_and_deny_first():
    one_ip = sec.parse_rules("### tuple ### allow tcp 22 100.101.102.103 any 0.0.0.0/0 in\n")
    assert sec.allowed_by(sec.Listener("tcp", 22, "all", ""), one_ip) == "limited"
    deny_first = sec.parse_rules("### tuple ### deny tcp 22 0.0.0.0/0 any 0.0.0.0/0 in\n"
                                 "### tuple ### allow tcp 22 0.0.0.0/0 any 0.0.0.0/0 in\n")
    assert sec.allowed_by(sec.Listener("tcp", 22, "all", ""), deny_first) is None
    allow_first = sec.parse_rules("### tuple ### allow tcp 22 0.0.0.0/0 any 0.0.0.0/0 in\n"
                                  "### tuple ### deny tcp 22 0.0.0.0/0 any 0.0.0.0/0 in\n")
    assert sec.allowed_by(sec.Listener("tcp", 22, "all", ""), allow_first) == "open"


def test_password_auth_counts_a_match_block_that_allows():
    assert sec.password_auth(["PasswordAuthentication no\nMatch Address 192.168.0.0/16\n"
                              "  PasswordAuthentication yes\n"])
    assert not sec.password_auth(["PasswordAuthentication no\nMatch User git\n"
                                  "  PasswordAuthentication no\n"])
    assert not sec.password_auth(["PasswordAuthentication no\n", "PasswordAuthentication yes\n"])


@pytest.mark.parametrize(("argv", "kind"), [
    (["wl-paste", "-t", "text", "-w", "cliphist", "store"], "text"),
    (["wl-paste", "--watch", "cliphist", "-max-items", "100", "store"], "text"),
    (["wl-paste", "--primary", "--watch", "cliphist", "store"], "primary"),
    (["wl-paste", "--type=image", "--watch", "cliphist", "store"], "image"),
    (["wl-paste", "--watch", "cliphist", "list"], None),
    (["wl-copy", "--watch", "cliphist", "store"], None),
])
def test_watch_kind_forms(argv, kind):
    assert cb.watch_kind(argv) == kind


def test_sweep_removes_only_old_leftovers(tmp_path):
    old = tmp_path / ".settings-shot-abc.png"
    new = tmp_path / ".settings-shot-def.png"
    mine = tmp_path / "2026-12-03_10-00-00.png"
    for p in (old, new, mine):
        p.write_bytes(b"x")
    os.utime(old, (1, 1))
    os.utime(mine, (1, 1))
    shot.sweep(tmp_path)
    assert not old.exists() and new.exists() and mine.exists()


def test_allowed_by_source_port_and_partial_deny():
    sport = sec.parse_rules("### tuple ### allow udp 5353 0.0.0.0/0 53 0.0.0.0/0 in\n")
    assert sec.allowed_by(sec.Listener("udp", 5353, "all", ""), sport) == "limited"
    card_deny = sec.parse_rules("### tuple ### deny tcp 22 0.0.0.0/0 any 0.0.0.0/0 in_eth0\n"
                                "### tuple ### allow tcp 22 0.0.0.0/0 any 0.0.0.0/0 in\n")
    assert sec.allowed_by(sec.Listener("tcp", 22, "all", ""), card_deny) == "limited"


def test_pause_and_resume_bring_back_a_primary_watcher(tmp_path, monkeypatch):
    monkeypatch.setattr(cb.shutil, "which", lambda name: f"/usr/bin/{name}")
    argv = ["wl-paste", "--primary", "--watch", "cliphist", "store"]
    _fake_proc(tmp_path, 31, argv)
    sent = []
    backend = cb.Backend(proc=tmp_path, kill=lambda pid, sig: None, dispatch=sent.append)
    backend.pause()
    (tmp_path / "31" / "cmdline").unlink()  # it exited
    backend.resume()
    assert any("wl-paste --primary --watch cliphist store" in " ".join(c) for c in sent)
    sent.clear()
    backend.resume()  # only once
    assert not any("--primary" in " ".join(c) for c in sent)
