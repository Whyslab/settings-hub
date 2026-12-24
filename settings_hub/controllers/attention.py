"""What needs a look right now, for the strip on the home screen. No GTK.

    notes = attention.collect(attention.sources())

Each source reads one thing locally (no network, no password) and returns its
notes, or an empty list when all is well. A source that fails is left out: "could
not tell" is not a problem to show. The strip is empty on a healthy system.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from .. import strings
from ..backends import backups as bk
from ..backends import disk_space, security, sysinfo, updates
from . import backups as backups_ctl

log = logging.getLogger(__name__)

WORKER = "attention"
UPGRADE_OLD_DAYS = 30  # a rolling release this far behind gets hard to upgrade
GB = 1024 ** 3


@dataclass(frozen=True)
class Note:
    page_id: str
    row_id: str  # where the click leads
    title: str
    detail: str = ""


Source = Callable[[], list[Note]]


def backup_notes(info: bk.Info) -> list[Note]:
    if not info.configured or not info.units or not info.installed:
        return []  # no backup-manager here, or systemctl did not answer: unknown, not broken
    title, hint, level = backups_ctl.verdict(info, "")
    if not level:
        return []
    return [Note("backups", "state", strings.ATT_BACKUPS.format(
        state=title[:1].lower() + title[1:]), hint)]


def unit_notes(units: list[str]) -> list[Note]:
    # A failed backup has its own note, with its own words.
    own = {f"{name}.service" for name in bk.UNITS.values()}
    units = [u for u in units if u not in own]
    if not units:
        return []
    shown = ", ".join(units[:3]) + (", …" if len(units) > 3 else "")
    return [Note("system", "failed", strings.SYS_FAILED_BAD.format(count=len(units)), shown)]


def disk_notes(mounts: tuple[disk_space.Mount, ...]) -> list[Note]:
    return [Note("system", "disk", strings.ATT_DISK.format(path=m.path),
                 strings.ATT_DISK_HINT.format(free=strings.decimal(m.free / GB, 1)))
            for m in mounts if m.low and not m.path.startswith(("/boot", "/efi"))]


def kernel_notes(running: str, needed: bool) -> list[Note]:
    if not needed:
        return []
    return [Note("updates", "reboot", strings.ATT_REBOOT,
                 strings.ATT_REBOOT_HINT.format(running=running))]


def upgrade_notes(last: date | None, today: date) -> list[Note]:
    if last is None or (today - last).days < UPGRADE_OLD_DAYS:
        return []
    return [Note("updates", "upgrade", strings.ATT_UPGRADE,
                 strings.UPD_LAST_DAYS.format(date=last.strftime("%d.%m.%Y"),
                                              days=(today - last).days))]


def firewall_notes(enabled: bool | None) -> list[Note]:
    if enabled is not False:  # None: no ufw here, or it cannot be read
        return []
    return [Note("security", "firewall", strings.ATT_FIREWALL, strings.ATT_FIREWALL_HINT)]


def _firewall() -> bool | None:
    if not os.access(security.UFW, os.X_OK):
        return None
    return security.Backend().firewall()


def sources() -> tuple[Source, ...]:
    """The worst first: this is the order on the screen."""
    kernel = os.uname().release
    return (
        lambda: backup_notes(bk.Backend(None).probe()),
        lambda: disk_notes(disk_space.mounts()),
        lambda: unit_notes(sysinfo.failed_units()),
        lambda: firewall_notes(_firewall()),
        lambda: kernel_notes(kernel, updates.reboot_needed(kernel)),
        lambda: upgrade_notes(updates.last_full_upgrade(), date.today()),
    )


def collect(from_sources: tuple[Source, ...]) -> list[Note]:
    notes: list[Note] = []
    for source in from_sources:
        try:
            notes += source()
        except Exception as exc:  # noqa: BLE001 - one broken source must not hide the rest
            log.warning("attention: %s", exc)
    return notes
