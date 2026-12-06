import json
from pathlib import Path

import pytest

from settings_hub import registry, strings
from settings_hub.backends import rama_look as rb

SCHEMA = {"version": 1, "groups": [
    {"id": "frame", "title": "Рама", "items": [
        {"key": "glow", "kind": "bool", "default": True, "title": "Свечение"},
        {"key": "frame", "kind": "int", "default": 6, "lo": 0, "hi": 20, "title": "Толщина"},
        {"key": "glowStrength", "kind": "float", "default": 0.5, "lo": 0.1, "hi": 1.0,
         "step": 0.05, "unit": "%", "title": "Яркость"},
        {"key": "spring", "kind": "bool", "default": True, "title": "Пружина"},
        {"key": "amber", "kind": "bool", "default": True, "title": "Янтарь"},
        {"key": "flash", "kind": "bool", "default": False, "title": "Блик"},
    ]},
    {"id": "colors", "title": "Цвета", "note": "пусто — от темы", "items": [
        {"key": "color.bg", "kind": "color", "default": "", "title": "Фон"},
        {"key": "color.rec", "kind": "color", "default": "#ff4b3e", "title": "Запись"},
        {"key": "bad", "kind": "weird", "default": 1, "title": "не годится"},
        {"key": "glow", "kind": "bool", "default": False, "title": "повтор"},
    ]},
    {"id": "desk", "title": "Стол", "items": [
        {"key": "widgets", "kind": "bool", "default": True, "title": "Виджеты"},
        {"key": "side", "kind": "choice", "default": "rb", "title": "Сторона",
         "choices": [["rb", "Справа внизу"], ["top", "Сверху"], ["top", "повтор"], [1, "x"]]},
        {"key": "noChoices", "kind": "choice", "default": "a", "title": "без вариантов"},
        {"key": "badDefault", "kind": "choice", "default": "z", "title": "не из списка",
         "choices": [["a", "А"]]},
    ]},
]}


@pytest.fixture
def backend(tmp_path):
    schema = tmp_path / "settings-schema.json"
    schema.write_text(json.dumps(SCHEMA, ensure_ascii=False))
    return rb.Backend(path=tmp_path / "rama" / "settings.json", schema=schema)


def test_schema_is_read_and_bad_items_dropped(backend):
    groups = backend.groups()
    assert [g.id for g in groups] == ["frame", "colors", "desk"]
    assert [i.key for i in groups[1].items] == ["color.bg", "color.rec"]  # weird and repeat out
    assert groups[1].note == "пусто — от темы"


def test_choice_is_read_written_and_checked(backend):
    side = backend.items()["side"]
    assert side.choices == (("rb", "Справа внизу"), ("top", "Сверху"))  # repeat and non-text out
    assert "noChoices" not in backend.items() and "badDefault" not in backend.items()
    assert backend.values()["side"] == "rb"
    backend.write({"side": "top"})
    assert json.loads(backend.path.read_text()) == {"side": "top"}
    assert backend.values()["side"] == "top"
    with pytest.raises(ValueError):
        backend.write({"side": "left"})
    backend.path.write_text(json.dumps({"side": "nowhere"}))
    assert backend.values()["side"] == "rb"  # unknown word: the default, as the shell reads it
    backend.write({"side": "rb"})
    assert json.loads(backend.path.read_text()) == {}


def test_missing_file_means_defaults(backend):
    v = backend.values()
    assert v["glow"] is True and v["flash"] is False and v["frame"] == 6
    assert v["color.bg"] == "" and v["color.rec"] == "#ff4b3e"


def test_default_is_left_out_and_other_keys_kept(backend):
    backend.path.parent.mkdir(parents=True)
    backend.path.write_text(json.dumps({"keep": "me"}))
    backend.write({"glow": False, "frame": 10, "glowStrength": 0.75, "color.bg": "#112233"})
    assert json.loads(backend.path.read_text()) == {
        "keep": "me", "glow": False, "frame": 10, "glowStrength": 0.75, "color.bg": "#112233"}
    backend.write({"glow": True, "frame": 6, "color.bg": ""})
    assert json.loads(backend.path.read_text()) == {"keep": "me", "glowStrength": 0.75}


def test_values_out_of_range_or_wrong_are_refused(backend):
    for change in ({"frame": 99}, {"frame": "6"}, {"frame": True}, {"glow": 1},
                   {"color.bg": "red"}, {"glowStrength": float("nan")}):
        with pytest.raises(ValueError):
            backend.write(change)
    with pytest.raises(KeyError):
        backend.write({"nope": 1})
    assert not backend.path.exists()


def test_read_clamps_like_the_shell(backend):
    backend.path.parent.mkdir(parents=True)
    backend.path.write_text(json.dumps({"frame": 500, "glowStrength": "x", "color.bg": "#zz"}))
    v = backend.values()
    assert v["frame"] == 20 and v["glowStrength"] == 0.5 and v["color.bg"] == ""


def test_old_words_read_as_off_and_are_cleared(backend):
    backend.path.parent.mkdir(parents=True)
    backend.path.write_text(json.dumps({"motion": "calm", "colors": "one"}))
    v = backend.values()
    assert v["spring"] is False and v["amber"] is False
    backend.write({"spring": True})
    assert json.loads(backend.path.read_text()) == {"colors": "one"}
    backend.path.write_text(json.dumps({"motion": "fast"}))  # a word she may learn later
    backend.write({"spring": True})
    assert json.loads(backend.path.read_text()) == {"motion": "fast"}


def test_a_broken_file_is_never_overwritten(backend):
    backend.path.parent.mkdir(parents=True)
    backend.path.write_text("{oops")
    assert backend.broken()
    with pytest.raises(ValueError):
        backend.write({"glow": False})
    assert backend.path.read_text() == "{oops"


def test_an_empty_file_is_defaults(backend):
    backend.path.parent.mkdir(parents=True)
    backend.path.write_text("")
    assert not backend.broken() and backend.values()["glow"] is True


def test_reset_puts_defaults_back_and_keeps_foreign_keys(backend):
    backend.path.parent.mkdir(parents=True)
    backend.path.write_text(json.dumps({"glow": False, "frame": 3, "keep": 1}))
    before = backend.reset_all()
    assert before["glow"] is False and before["frame"] == 3
    assert json.loads(backend.path.read_text()) == {"keep": 1}


def test_rounding_matches_the_shell(backend):
    backend.path.parent.mkdir(parents=True)
    backend.path.write_text(json.dumps({"frame": 2.5}))
    assert backend.values()["frame"] == 3  # Math.round, not round-half-even
    backend.write({"frame": 4.5})
    assert json.loads(backend.path.read_text())["frame"] == 5


def test_history_reads_and_applies(backend):
    backend.apply({"widgets": False, "junk": 1})
    assert backend.read(["widgets", "junk"]) == {"widgets": False}


def test_no_schema_means_nothing_to_set(tmp_path):
    b = rb.Backend(path=tmp_path / "s.json", schema=tmp_path / "missing.json")
    assert b.groups() == () and b.values() == {}
    (tmp_path / "broken.json").write_text("[1, 2")
    assert rb.Backend(path=tmp_path / "s.json", schema=tmp_path / "broken.json").groups() == ()


def _real_schema() -> Path:
    for path in (registry.ROOT.parent / "rama" / "shell" / "settings-schema.json",
                 rb.schema_path()):
        if path.exists():
            return path
    pytest.skip("rama's settings-schema.json is not here")
    raise AssertionError  # unreachable: skip raises


def test_every_variable_of_the_real_shell_has_a_search_row():
    groups = rb.parse_schema(_real_schema().read_text())
    rows = strings.PAGES["rama"]["rows"]
    keys = [i.key for g in groups for i in g.items]
    assert len(keys) > 30
    for g in groups:
        for i in g.items:
            assert i.key in rows, i.key
            assert rows[i.key][0] == i.title, i.key


def test_the_shell_reads_every_variable():
    """Each key of the schema is used somewhere in her QML or scripts."""
    path = _real_schema()
    shell = path.parent
    text = "".join(p.read_text(errors="replace") for p in shell.rglob("*.qml"))
    system = shell.parent / "system"
    if system.exists():
        text += "".join(p.read_text(errors="replace") for p in system.glob("*.sh"))
    for g in rb.parse_schema(path.read_text()):
        for i in g.items:
            name = i.key.split(".", 1)[1] if i.key.startswith("color.") else i.key
            assert f'"{i.key}"' in text or f'"{name}"' in text or f"{name} " in text, i.key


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
