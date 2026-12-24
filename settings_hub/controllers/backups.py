"""What a backup state means in words. No GTK: the page and the home screen share it."""

from __future__ import annotations

from datetime import datetime

from .. import strings
from ..backends import backups as bk


def date_only(value: datetime | None) -> str:
    return value.strftime(strings.BK_DATE) if value is not None else "—"


def verdict(info: bk.Info, expecting: str) -> tuple[str, str, str]:
    """The state row: title, hint and a CSS class ("" for fine)."""
    if not info.units:
        return strings.BK_UNKNOWN, strings.BK_NO_UNITS, "sh-warning"
    # a new run of the same kind clears its old failure; another kind's stays first
    starting = (*info.running, expecting) if expecting else info.running
    failed = [k for k in info.failed if k not in starting]
    if failed:
        return (strings.BK_FAILED.format(kinds=", ".join(strings.BK_KIND[k] for k in failed)),
                strings.BK_FAILED_HINT.format(
                    units=" -u ".join(bk.UNITS[k] for k in failed)), "sh-warning")
    if info.running:
        return strings.BK_RUNNING[info.running[0]], strings.BK_RUNNING_HINT, ""
    if expecting:
        return strings.BK_RUNNING[expecting], strings.BK_RUNNING_HINT, ""
    skipped = [k for k in info.skipped if k in bk.STARTABLE]
    if skipped:
        dates = [info.skipped_at[k] for k in skipped if k in info.skipped_at]
        hint = strings.BK_SKIPPED_HINT.format(date=date_only(max(dates))) if dates else \
            strings.BK_SKIPPED_HINT.format(date="—")
        return (strings.BK_SKIPPED.format(kinds=", ".join(strings.BK_KIND[k]
                                                          for k in skipped)),
                hint, "sh-warning")
    if info.status == "unreadable":
        return strings.BK_UNREADABLE, strings.BK_UNREADABLE_HINT, "sh-warning"
    if info.schedule_off:
        return strings.BK_SCHEDULE_OFF, strings.BK_SCHEDULE_OFF_HINT, "sh-warning"
    if info.status == "missing":
        return strings.BK_FIRST, strings.BK_FIRST_HINT, ""
    if info.stale:
        return strings.BK_STALE, strings.BK_STALE_HINT, "sh-warning"
    if info.check_old:
        return strings.BK_CHECK_OLD, strings.BK_CHECK_OLD_HINT, "sh-warning"
    return strings.BK_OK, strings.BK_OK_HINT, ""
