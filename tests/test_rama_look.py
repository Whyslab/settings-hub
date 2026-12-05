import json

import pytest

from settings_hub import registry, strings
from settings_hub.backends import rama_look as rb


def test_missing_file_means_everything_on(tmp_path):
    b = rb.Backend(path=tmp_path / "rama" / "settings.json")
    assert b.values() == {k: True for k in rb.SWITCHES}
    assert not b.broken()


def test_off_is_written_on_is_left_out_and_other_keys_kept(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"future": 1, "glow": False}))
    b = rb.Backend(path=path)
    b.write({"glow": True, "flash": False, "spring": False, "amber": False})
    raw = json.loads(path.read_text())
    assert raw == {"future": 1, "flash": False, "motion": "calm", "colors": "one"}
    assert b.values()["spring"] is False and b.values()["glow"] is True
    b.write({"spring": True, "amber": True, "flash": True})
    assert json.loads(path.read_text()) == {"future": 1}


def test_a_broken_file_is_never_overwritten(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{not json")
    b = rb.Backend(path=path)
    assert b.broken() and b.values()["glow"] is True
    with pytest.raises(ValueError):
        b.write({"glow": False})
    assert path.read_text() == "{not json"


def test_unknown_switch_is_refused(tmp_path):
    with pytest.raises(KeyError):
        rb.Backend(path=tmp_path / "s.json").write({"nope": False})


def test_history_reads_and_applies(tmp_path):
    b = rb.Backend(path=tmp_path / "s.json")
    b.apply({"widgets": False, "junk": 1})
    assert b.read(["widgets", "junk"]) == {"widgets": False}


def test_the_shell_reads_the_same_words():
    """Theme.qml: settings[key] !== false; motion !== "calm"; colors === "one"."""
    theme = (registry.ROOT.parent / "rama" / "shell" / "Theme.qml")
    if not theme.exists():
        pytest.skip("rama project is not next to settings-hub")
    text = theme.read_text()
    for key in rb.SWITCHES:
        if key in rb.WORDS:
            name, _on, off = rb.WORDS[key]
            assert f'settings.{name}' in text and f'"{off}"' in text
        else:
            assert f'on("{key}")' in text


def test_every_switch_has_words_and_a_search_row():
    for key in rb.SWITCHES:
        title, hint = strings.RAMA_SWITCHES[key]
        assert title and hint
        assert key in strings.PAGES["rama"]["rows"]


def test_an_empty_file_is_all_on_and_a_foreign_word_is_kept(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("")
    b = rb.Backend(path=path)
    assert not b.broken() and b.values()["glow"] is True
    path.write_text(json.dumps({"motion": "fast"}))
    b.write({"spring": True})
    assert json.loads(path.read_text()) == {"motion": "fast"}


def test_edit_widgets_reports_an_old_or_missing_shell(tmp_path, monkeypatch):
    import subprocess as sp
    answers = iter([(0, "Target not found.\n", ""), (255, "", "No running instances for x"),
                    (0, "", "")])

    def fake(argv, **kw):
        rc, out, err = next(answers)
        return sp.CompletedProcess(argv, rc, out, err)

    monkeypatch.setattr(rb, "rama_command", lambda: "/bin/rama")
    monkeypatch.setattr(rb.subprocess, "run", fake)
    b = rb.Backend(path=tmp_path / "s.json")
    with pytest.raises(RuntimeError, match="not found"):
        b.edit_widgets()
    with pytest.raises(RuntimeError, match="не запущена"):
        b.edit_widgets()
    b.edit_widgets()
