"""What the strip on the home screen says, and that it is silent when all is well."""

from datetime import date, datetime

import pytest

from settings_hub import registry, strings
from settings_hub.backends import backups as bk
from settings_hub.backends import security
from settings_hub.backends.disk_space import Mount
from settings_hub.controllers import attention

GB = 1024 ** 3
WELL = bk.Info(configured=True, last=datetime(2026, 12, 24, 3))


def test_a_healthy_system_says_nothing():
    assert attention.backup_notes(WELL) == []
    assert attention.unit_notes([]) == []
    assert attention.disk_notes((Mount("/", "/dev/a", "ext4", 200 * GB, 99 * GB, 101 * GB),)) == []
    assert attention.kernel_notes("7.3.7", False) == []
    assert attention.firewall_notes(True) == []
    assert attention.upgrade_notes(date(2026, 12, 20), date(2026, 12, 24)) == []


def test_unknown_is_not_a_problem():
    assert attention.backup_notes(bk.Info(configured=False, failed=("backup",))) == []
    assert attention.backup_notes(bk.Info(configured=True, units=False)) == []
    assert attention.backup_notes(  # removed, its last status file left behind
        bk.Info(configured=True, installed=False, schedule_off=True)) == []
    assert attention.firewall_notes(None) == []
    assert attention.upgrade_notes(None, date(2026, 12, 24)) == []


@pytest.mark.parametrize("info", [
    bk.Info(configured=True, failed=("backup",)),
    bk.Info(configured=True, stale=True),
    bk.Info(configured=True, schedule_off=True),
    bk.Info(configured=True, status="unreadable"),
])
def test_a_backup_problem_is_said_in_the_words_of_its_page(info):
    (note,) = attention.backup_notes(info)
    assert (note.page_id, note.row_id) == ("backups", "state")
    assert note.title.startswith("Бэкапы — ") and note.detail


def test_a_running_backup_is_not_a_problem():
    assert attention.backup_notes(
        bk.Info(configured=True, failed=("backup",), running=("backup",))) == []


def test_failed_units_are_named_and_a_failed_backup_is_not_said_twice():
    assert attention.unit_notes(["bm-backup.service"]) == []
    (note,) = attention.unit_notes(["bm-full.service", "a.service", "b.service"])
    assert note.title == strings.SYS_FAILED_BAD.format(count=2)
    assert note.detail == "a.service, b.service"
    (many,) = attention.unit_notes([f"{c}.service" for c in "abcd"])
    assert many.detail == "a.service, b.service, c.service, …"


def test_a_full_disk_is_named_but_not_the_boot_partition():
    full = Mount("/", "/dev/a", "ext4", 200 * GB, 198 * GB, 2 * GB)
    assert full.low
    boot = Mount("/boot", "/dev/b", "vfat", GB, GB - 1024, 1024)
    assert boot.low
    (note,) = attention.disk_notes((full, boot))
    assert note.title == "Мало места: /" and "2" in note.detail


def test_a_long_time_without_an_upgrade_starts_on_the_30th_day():
    assert attention.upgrade_notes(date(2026, 11, 25), date(2026, 12, 24)) == []
    (note,) = attention.upgrade_notes(date(2026, 11, 24), date(2026, 12, 24))
    assert "24.11.2026" in note.detail and "30" in note.detail


def test_every_note_leads_to_a_row_that_exists():
    notes = (attention.backup_notes(bk.Info(configured=True, stale=True))
             + attention.unit_notes(["a.service"])
             + attention.disk_notes((Mount("/", "a", "ext4", 200 * GB, 199 * GB, GB),))
             + attention.kernel_notes("7", True) + attention.firewall_notes(False)
             + attention.upgrade_notes(date(2026, 1, 1), date(2026, 12, 24)))
    assert len(notes) == len(attention.sources())
    for note in notes:
        assert note.row_id in registry.rows(note.page_id), note


def test_one_broken_source_does_not_hide_the_others():
    def broken():
        raise OSError("no")
    note = attention.Note("system", "failed", "x")
    assert attention.collect((broken, lambda: [note])) == [note]


@pytest.mark.parametrize("conf,state,on", [
    ("ENABLED=yes", "active", True),
    ("ENABLED=yes", "inactive", False),  # set to be on, but its service does not run
    ("ENABLED=no", "active", False),
    (None, "active", None),
])
def test_the_firewall_is_on_only_when_its_service_runs(conf, state, on):
    class Done:
        returncode, stdout = 0, f"LoadState=loaded\nActiveState={state}\n"
    backend = security.Backend(runner=lambda _argv: Done, read=lambda _path: conf)
    assert backend.firewall() is on
