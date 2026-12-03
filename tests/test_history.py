"""History: the journal format, groups, undo and "return to a moment"."""

import json
from datetime import datetime

import pytest

from settings_hub.history import KEEP, History


class FakeBackend:
    """An applier over a dict, counting reads and applies."""

    def __init__(self, values=None):
        self.values = dict(values or {})
        self.reads = 0
        self.applies = []

    def read(self, keys):
        self.reads += 1
        return {k: self.values.get(k) for k in keys}

    def apply(self, values):
        self.applies.append(dict(values))
        self.values.update(values)


class FailingBackend(FakeBackend):
    def apply(self, values):
        raise RuntimeError("hypridle did not restart")


def clock():
    return datetime(2026, 10, 29, 14, 3, 12)


@pytest.fixture
def hist(tmp_path):
    return History(tmp_path / "history.jsonl", clock=clock)


def change(history, name, backend, items):
    """Do what a page does: read fresh, change, then log one group."""
    before = backend.read([k for k, _l, _v in items])
    backend.values.update({k: v for k, _l, v in items})
    return history.record((name, k, label, before[k], v) for k, label, v in items)


# ---- journal ---------------------------------------------------------------

def test_entry_has_exactly_the_planned_fields(hist):
    ss = FakeBackend({"idle.ac.dim": 5})
    gid = change(hist, "screen-sleep", ss, [("idle.ac.dim", "dim", 3)])
    lines = hist.path.read_text().splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert set(entry) == {"id", "group", "ts", "backend", "key", "label", "before", "after"}
    assert entry["group"] == gid
    assert entry["ts"] == "2026-10-29T14:03:12"
    assert (entry["backend"], entry["key"], entry["before"], entry["after"]) == (
        "screen-sleep", "idle.ac.dim", 5, 3)


def test_unchanged_items_are_not_logged(hist):
    assert hist.record([("screen-sleep", "k", "l", 1, 1)]) is None
    assert not hist.path.exists()
    gid = hist.record([("screen-sleep", "a", "l", 1, 1), ("screen-sleep", "b", "l", 1, 2)])
    assert [e.key for e in hist.groups()[0].entries] == ["b"]
    assert hist.groups()[0].id == gid


def test_journal_is_append_only(hist):
    ss = FakeBackend({"a": 1})
    change(hist, "screen-sleep", ss, [("a", "a", 2)])
    first = hist.path.read_text()
    change(hist, "screen-sleep", ss, [("a", "a", 3)])
    assert hist.path.read_text().startswith(first)


def test_keeps_the_last_entries_dropping_whole_groups(tmp_path):
    hist = History(tmp_path / "h.jsonl", keep=5, clock=clock)
    ss = FakeBackend({"a": 0, "b": 0})
    ids = [change(hist, "screen-sleep", ss, [("a", "a", i), ("b", "b", i)])
           for i in range(1, 5)]
    groups = hist.groups()
    assert [g.id for g in groups] == ids[-2:]  # 8 entries -> whole groups until <= 5
    assert all(len(g.entries) == 2 for g in groups)
    assert KEEP == 1000


def test_torn_lines_do_not_hide_the_rest(hist):
    ss = FakeBackend({"a": 1})
    change(hist, "screen-sleep", ss, [("a", "a", 2)])
    with hist.path.open("a") as fh:
        fh.write('{"id": "half\n')
    change(hist, "screen-sleep", ss, [("a", "a", 3)])
    assert len(hist.groups()) == 2


# ---- undo of one group -----------------------------------------------------

def test_undo_preset_restores_all_four_fields_in_one_apply(hist):
    old = {f"idle.ac.{s}": {"enabled": True, "minutes": m}
           for s, m in (("dim", 3), ("lock", 5), ("dpms", 8), ("suspend", 15))}
    ss = FakeBackend(old)
    hist.register("screen-sleep", ss)
    preset = [(k, "preset", {"enabled": True, "minutes": 1}) for k in old]
    change(hist, "screen-sleep", ss, preset)
    plan = hist.plan_undo_last("undo")
    assert plan.flagged == [] and plan.missing == []
    result = hist.execute(plan)
    assert ss.values == old
    assert len(ss.applies) == 1 and set(ss.applies[0]) == set(old)
    assert result.errors == {}
    undo_group = hist.groups()[-1]
    assert undo_group.id == result.group
    assert len(undo_group.entries) == 4
    assert all(e.label == "undo: preset" for e in undo_group.entries)


def test_undo_slider_restores_temperature_and_override_together(hist):
    night = FakeBackend({"night.current_temp": 6500, "night.manual_override": False})
    hist.register("night", night)
    change(hist, "night", night, [("night.current_temp", "now", 4200),
                                  ("night.manual_override", "now", True)])
    hist.execute(hist.plan_undo_last())
    assert night.values == {"night.current_temp": 6500, "night.manual_override": False}
    assert night.applies == [{"night.current_temp": 6500, "night.manual_override": False}]


def test_undo_rebind_reverts_unbind_and_bind_together(hist):
    binds = FakeBackend({"SUPER SHIFT, T": [], "SUPER SHIFT, K": []})
    hist.register("binds", binds)
    change(hist, "binds", binds, [
        ("SUPER SHIFT, T", "rebind timer", ["unbind = SUPER SHIFT, T"]),
        ("SUPER SHIFT, K", "rebind timer", ["bind = SUPER SHIFT, K, exec, timer"]),
    ])
    hist.execute(hist.plan_undo_last())
    assert binds.values == {"SUPER SHIFT, T": [], "SUPER SHIFT, K": []}
    assert len(binds.applies) == 1 and len(binds.applies[0]) == 2


def test_undo_twice_goes_two_steps_back(hist):
    ss = FakeBackend({"a": 1, "b": 10})
    hist.register("screen-sleep", ss)
    change(hist, "screen-sleep", ss, [("a", "a", 2)])
    change(hist, "screen-sleep", ss, [("b", "b", 20)])
    hist.execute(hist.plan_undo_last())
    assert ss.values == {"a": 2, "b": 10}
    hist.execute(hist.plan_undo_last())  # not a redo: the change before it
    assert ss.values == {"a": 1, "b": 10}
    assert hist.plan_undo_last() is None  # both changes are reverted
    assert len(hist.groups()) == 4


def test_redo_puts_back_in_reverse_order(hist):
    ss = FakeBackend({"a": 1, "b": 10})
    hist.register("screen-sleep", ss)
    change(hist, "screen-sleep", ss, [("a", "a", 2)])
    change(hist, "screen-sleep", ss, [("b", "b", 20)])
    hist.execute(hist.plan_undo_last())
    hist.execute(hist.plan_undo_last())
    assert hist.plan_redo_last().link.startswith("redo:")
    hist.execute(hist.plan_redo_last())
    assert ss.values == {"a": 2, "b": 10}  # the older change comes back first
    hist.execute(hist.plan_redo_last())
    assert ss.values == {"a": 2, "b": 20}
    assert hist.plan_redo_last() is None
    hist.execute(hist.plan_undo_last())  # a redone change can be undone again
    assert ss.values == {"a": 2, "b": 10}


def test_a_new_change_empties_the_redo_stack(hist):
    ss = FakeBackend({"a": 1, "b": 10})
    hist.register("screen-sleep", ss)
    change(hist, "screen-sleep", ss, [("a", "a", 2)])
    hist.execute(hist.plan_undo_last())
    assert hist.plan_redo_last() is not None
    change(hist, "screen-sleep", ss, [("b", "b", 20)])
    assert hist.plan_redo_last() is None
    hist.execute(hist.plan_undo_last())  # undoes b; "a" stays reverted
    assert ss.values == {"a": 1, "b": 10}
    assert hist.plan_undo_last() is None


def test_redo_flags_a_value_changed_since_the_undo(hist):
    ss = FakeBackend({"a": 1})
    hist.register("screen-sleep", ss)
    change(hist, "screen-sleep", ss, [("a", "a", 2)])
    hist.execute(hist.plan_undo_last())
    ss.values["a"] = 7  # changed outside the window
    plan = hist.plan_redo_last()
    assert [g.id for g in plan.flagged] == [plan.groups[0].id]
    hist.execute(plan, skip=[plan.groups[0].id])
    assert ss.values["a"] == 7


def test_journal_written_before_links_reads_as_plain_changes(hist):
    """Old undo groups have no link: they are ordinary changes, so Ctrl+Z reverts them."""
    ss = FakeBackend({"a": 1})
    hist.register("screen-sleep", ss)
    change(hist, "screen-sleep", ss, [("a", "a", 2)])
    old = [json.loads(line) for line in hist.path.read_text().splitlines()]
    old.append(dict(old[0], id="u1", group="g-undo", before=2, after=1, label="Отмена: a"))
    hist.path.write_text("".join(json.dumps(e) + "\n" for e in old))
    ss.values["a"] = 1
    undo, redo = hist.stacks()
    assert [g.id for g in undo] == [old[0]["group"], "g-undo"] and redo == []
    hist.execute(hist.plan_undo_last())
    assert ss.values["a"] == 2


def test_link_to_a_trimmed_group_is_ignored(tmp_path):
    hist = History(tmp_path / "h.jsonl", keep=2, clock=clock)
    ss = FakeBackend({"a": 1, "b": 1})
    hist.register("screen-sleep", ss)
    change(hist, "screen-sleep", ss, [("a", "a", 2)])
    hist.execute(hist.plan_undo_last())  # undo group links to the first
    change(hist, "screen-sleep", ss, [("b", "b", 2)])  # the first is trimmed now
    undo, redo = hist.stacks()
    assert [g.label for g in undo] == ["b"] and redo == []


def test_link_is_stored_only_when_set(hist):
    ss = FakeBackend({"a": 1})
    hist.register("screen-sleep", ss)
    change(hist, "screen-sleep", ss, [("a", "a", 2)])
    hist.execute(hist.plan_undo_last())
    first, second = (json.loads(line) for line in hist.path.read_text().splitlines())
    assert "link" not in first
    assert second["link"] == f"undo:{first['group']}"


def test_nothing_to_undo(hist):
    assert hist.plan_undo_last() is None


def test_missing_applier_is_reported_not_guessed(hist):
    ss = FakeBackend({"a": 1})
    change(hist, "screen-sleep", ss, [("a", "a", 2)])
    plan = hist.plan_undo_last()
    assert plan.missing == ["screen-sleep"]
    result = hist.execute(plan)
    assert result.errors == {"screen-sleep": "no applier"}
    assert result.group is None
    assert len(hist.groups()) == 1


def test_a_failing_backend_does_not_stop_the_others(hist):
    ok = FakeBackend({"x": 1})
    bad = FailingBackend({"y": 1})
    hist.register("screen-sleep", ok)
    hist.register("binds", bad)
    hist.record([("screen-sleep", "x", "x", 1, 2), ("binds", "y", "y", 1, 2)])
    ok.values["x"], bad.values["y"] = 2, 2
    result = hist.execute(hist.plan_undo_last())
    assert ok.values["x"] == 1
    assert "binds" in result.errors and "screen-sleep" in result.applied
    logged = hist.groups()[-1]
    assert [e.backend for e in logged.entries] == ["screen-sleep"]  # only what happened


# ---- return to a moment ----------------------------------------------------

def test_return_to_folds_per_key_and_applies_once_per_backend(hist):
    ss = FakeBackend({"a": 1, "b": "x"})
    binds = FakeBackend({"K": []})
    hist.register("screen-sleep", ss)
    hist.register("binds", binds)
    g1 = change(hist, "screen-sleep", ss, [("a", "a", 2)])
    change(hist, "screen-sleep", ss, [("a", "a", 3), ("b", "b", "y")])
    change(hist, "binds", binds, [("K", "k", ["bind = K"])])
    change(hist, "screen-sleep", ss, [("a", "a", 4)])
    ss.reads = binds.reads = 0

    plan = hist.plan_return_to(g1)
    assert plan.targets == {("screen-sleep", "a"): 2, ("screen-sleep", "b"): "x",
                            ("binds", "K"): []}
    assert plan.flagged == []
    assert ss.reads == 1 and binds.reads == 1  # one read per backend for the whole plan
    hist.execute(plan)
    assert ss.values == {"a": 2, "b": "x"} and binds.values == {"K": []}
    assert ss.applies == [{"a": 2, "b": "x"}]  # one hypridle restart, not three
    assert binds.applies == [{"K": []}]  # one reload
    logged = hist.groups()[-1]
    assert sorted((e.key, json.dumps(e.before), json.dumps(e.after)) for e in logged.entries) == [
        ("K", '["bind = K"]', "[]"), ("a", "4", "2"), ("b", '"y"', '"x"')]


def test_external_change_is_one_question_decided_per_group(hist):
    ss = FakeBackend({"x": 1, "y": 1})
    binds = FakeBackend({"OLD": ["bind = OLD"], "NEW": []})
    hist.register("screen-sleep", ss)
    hist.register("binds", binds)
    moment = change(hist, "screen-sleep", ss, [("x", "x", 2)])
    change(hist, "screen-sleep", ss, [("x", "x", 3)])
    pair = change(hist, "binds", binds, [("OLD", "rebind", ["unbind = OLD"]),
                                         ("NEW", "rebind", ["bind = NEW"])])
    change(hist, "screen-sleep", ss, [("y", "y", 5)])
    binds.values["NEW"] = ["bind = NEW, edited by hand"]  # changed outside the window

    plan = hist.plan_return_to(moment)
    assert [g.id for g in plan.flagged] == [pair]  # the one question lists one group

    result = hist.execute(plan, skip=[pair])  # "keep it": the whole pair stays
    assert result.skipped == [pair]
    assert binds.applies == []
    assert binds.values == {"OLD": ["unbind = OLD"], "NEW": ["bind = NEW, edited by hand"]}
    assert ss.values == {"x": 2, "y": 1}
    assert ss.applies == [{"x": 2, "y": 1}]


def test_external_change_reverted_anyway_when_user_says_so(hist):
    binds = FakeBackend({"OLD": ["bind = OLD"], "NEW": []})
    hist.register("binds", binds)
    change(hist, "binds", binds, [("OLD", "rebind", ["unbind = OLD"]),
                                  ("NEW", "rebind", ["bind = NEW"])])
    binds.values["NEW"] = ["bind = NEW, edited"]
    plan = hist.plan_undo_last()
    assert len(plan.flagged) == 1
    hist.execute(plan)  # nothing skipped
    assert binds.values == {"OLD": ["bind = OLD"], "NEW": []}
    assert len(binds.applies) == 1


def test_skipping_a_group_also_skips_groups_sharing_its_items(hist):
    ss = FakeBackend({"a": 0, "b": 0})
    hist.register("screen-sleep", ss)
    moment = change(hist, "screen-sleep", ss, [("b", "b", 1)])
    first = change(hist, "screen-sleep", ss, [("a", "a", 1), ("b", "b", 2)])
    second = change(hist, "screen-sleep", ss, [("a", "a", 2)])
    result = hist.execute(hist.plan_return_to(moment), skip=[second])
    # reverting `first` alone would rewrite `a`, which `second` must keep
    assert sorted(result.skipped) == sorted([first, second])
    assert ss.applies == []
    assert result.group is None


def test_return_to_latest_or_unknown(hist):
    ss = FakeBackend({"a": 1})
    last = change(hist, "screen-sleep", ss, [("a", "a", 2)])
    assert hist.plan_return_to(last) is None
    with pytest.raises(KeyError):
        hist.plan_return_to("nope")


def test_values_compare_as_json(hist):
    """Tuples written become lists on reading; that is not an outside change."""
    binds = FakeBackend({"K": ("bind = K",)})
    hist.register("binds", binds)
    hist.record([("binds", "K", "k", [], ("bind = K",))])
    assert hist.plan_undo_last().flagged == []


def test_undo_of_a_value_already_back_moves_on_to_the_change_before(hist):
    ss = FakeBackend({"a": 1, "b": 10})
    hist.register("screen-sleep", ss)
    change(hist, "screen-sleep", ss, [("a", "a", 2)])
    change(hist, "screen-sleep", ss, [("b", "b", 20)])
    ss.values["b"] = 10  # set back outside the window
    plan = hist.plan_undo_last()
    hist.execute(plan)  # nothing to change, but it counts as undone
    following = hist.plan_undo_last()
    assert following is not None and following.link != plan.link
    hist.execute(following)
    assert ss.values == {"a": 1, "b": 10}
    marker = hist.groups()[-2]
    assert len(marker.entries) == 1 and marker.entries[0].before == marker.entries[0].after


def test_a_doubled_undo_link_moves_the_group_once(hist):
    ss = FakeBackend({"a": 1})
    hist.register("screen-sleep", ss)
    group = change(hist, "screen-sleep", ss, [("a", "a", 2)])
    hist.record([("screen-sleep", "a", "a", 2, 1)], link=f"undo:{group}")
    hist.record([("screen-sleep", "a", "a", 2, 1)], link=f"undo:{group}")  # a second window
    undo, redo = hist.stacks()
    assert undo == [] and [g.id for g in redo] == [group]


def test_carrying_out_records_nothing_until_finished(hist):
    """A revert that waits for a password runs on a worker (carry_out) and is
    recorded back on the GTK thread (finish)."""
    slow = FakeBackend({"zone": "A"})
    slow.asks_password = True
    plain = FakeBackend({"x": 1})
    hist.register("slow", slow)
    hist.register("plain", plain)
    change(hist, "slow", slow, [("zone", "Zone", "B")])
    plan = hist.plan_undo_last("Undo")
    assert hist.asks_password(plan)
    before = len(hist.entries())
    result = hist.carry_out(plan)
    assert slow.values["zone"] == "A" and len(hist.entries()) == before
    hist.finish(plan, result)
    assert len(hist.entries()) == before + 1 and result.group
    change(hist, "plain", plain, [("x", "X", 2)])
    assert not hist.asks_password(hist.plan_undo_last("Undo"))


def test_a_split_revert_runs_each_applier_once_and_records_once(hist):
    slow = FakeBackend({"zone": "A"})
    slow.asks_password = True
    plain = FakeBackend({"x": 1})
    hist.register("slow", slow)
    hist.register("plain", plain)
    a = change(hist, "slow", slow, [("zone", "Zone", "B")])
    b = change(hist, "plain", plain, [("x", "X", 2)])
    plan = hist.plan_undo([a, b], "Undo")
    before = len(hist.entries())
    quick = hist.carry_out(plan, slow=False)
    assert plain.applies == [{"x": 1}] and slow.applies == []
    rest = hist.carry_out(plan, slow=True)
    assert slow.applies == [{"zone": "A"}] and plain.applies == [{"x": 1}]
    result = hist.finish(plan, rest, quick)
    assert set(result.applied) == {"slow", "plain"}
    assert len(hist.entries()) == before + 2


# ---- honest results ----------------------------------------------------------

def test_a_partial_undo_leaves_the_group_on_the_undo_stack(hist):
    a, b = FakeBackend({"x": 1}), FailingBackend({"y": 1})
    hist.register("a", a)
    hist.register("b", b)
    hist.partial_prefix = "partly"
    a.values["x"], b.values["y"] = 2, 2
    gid = hist.record([("a", "x", "X", 1, 2), ("b", "y", "Y", 1, 2)])
    result = hist.execute(hist.plan_undo_last("undo"))
    assert result.errors and result.applied == {"a": {"x": 1}}
    undo, redo = hist.stacks()
    # the half-revert is a change of its own; the original group is not "undone"
    assert [g.id for g in undo] == [gid, result.group] and redo == []
    assert hist.groups()[-1].label == "partly: X"
    # Ctrl+Z puts back what the half-revert did, then the whole change again
    hist.execute(hist.plan_undo_last("undo"))
    assert a.values["x"] == 2


def test_a_full_undo_still_moves_the_group_to_redo(hist):
    a = FakeBackend({"x": 1})
    hist.register("a", a)
    a.values["x"] = 2
    gid = hist.record([("a", "x", "X", 1, 2)])
    hist.execute(hist.plan_undo_last("undo"))
    undo, redo = hist.stacks()
    assert undo == [] and [g.id for g in redo] == [gid]


class QueuedBackend(FakeBackend):
    """apply() only queues, like the file-writing appliers; fail() plays the worker."""

    late = None

    def apply(self, values):
        self.queued = dict(values)

    def fail(self):
        self.late(set(self.queued), "disk full")


def test_a_queued_write_that_fails_later_is_logged_and_said(hist):
    q = QueuedBackend({"x": 2})
    hist.register("q", q)
    said = []
    hist.on_late = lambda backend, error: said.append((backend, error))
    hist.late_prefix = "not back"
    gid = hist.record([("q", "x", "X", 1, 2)])
    hist.execute(hist.plan_undo_last("undo"))  # counted done: the write is only queued
    q.fail()  # x is still 2
    assert said == [("q", "disk full")]
    last = hist.groups()[-1]
    assert last.label == "not back: X"
    assert (last.entries[0].before, last.entries[0].after) == (1, 2)
    # the next Ctrl+Z tries the value again
    plan = hist.plan_undo_last("undo")
    assert plan.targets == {("q", "x"): 1} and plan.groups[0].id != gid


def test_a_late_failure_after_the_value_arrived_logs_nothing(hist):
    q = QueuedBackend({"x": 2})
    hist.register("q", q)
    hist.record([("q", "x", "X", 1, 2)])
    hist.execute(hist.plan_undo_last("undo"))
    q.values["x"] = 1  # it did get there (a second write, say)
    n = len(hist.groups())
    q.fail()
    assert len(hist.groups()) == n


def test_a_settled_write_leaves_nothing_for_a_later_failure(hist):
    """A mode or a page writes through the same applier later: its failure is
    not a revert's, so History neither logs nor tells anything."""
    q = QueuedBackend({"x": 2})
    hist.register("q", q)
    said = []
    hist.on_late = lambda backend, error: said.append(error)
    hist.record([("q", "x", "X", 1, 2)])
    hist.execute(hist.plan_undo_last("undo"))
    q.late({"x"}, None)  # the revert's write went fine
    n = len(hist.groups())
    q.values["x"] = 5
    q.fail()  # a mode's write failing afterwards
    assert said == [] and len(hist.groups()) == n


def test_a_partial_return_to_is_said_and_prefixed(hist):
    a, b = FakeBackend({"x": 1}), FailingBackend({"y": 1})
    hist.register("a", a)
    hist.register("b", b)
    hist.partial_prefix = "partly"
    first = hist.record([("a", "x", "X", 0, 1)])
    a.values["x"], b.values["y"] = 2, 2
    hist.record([("a", "x", "X", 1, 2), ("b", "y", "Y", 1, 2)])
    result = hist.execute(hist.plan_return_to(first, "back"))
    assert result.errors and result.applied
    assert hist.groups()[-1].label == "partly: X"
