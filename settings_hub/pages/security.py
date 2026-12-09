"""The "Protection" page: the firewall, its rules, who listens, SSH.

Shown without a password; the three switches ask for one (polkit) and are not
History entries: the same switch turns a thing back. Turning the firewall off
asks first; so does turning it on (it closes ports that answer now).
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from .. import strings  # noqa: E402
from ..backends import security as sec  # noqa: E402
from ..widgets.rows import Group, Row  # noqa: E402
from .base import Page  # noqa: E402


def rule_text(rule: sec.Rule) -> tuple[str, str]:
    """(title, subtitle) of a rule row."""
    action = strings.SEC_RULE_ACTIONS.get(rule.action, rule.action)
    if rule.direction == "in_lo":
        return strings.SEC_RULE.format(action=action, what=strings.SEC_RULE_LOOPBACK), ""
    if rule.port == "any":
        what = strings.SEC_RULE_ALL
    else:
        what = strings.SEC_RULE_PORT.format(port=rule.port)
        if rule.proto != "any":
            what += f"/{rule.proto}"
    src = strings.SEC_RULE_ANY if rule.src in sec.ANYWHERE else rule.src
    subtitle = strings.SEC_RULE_FROM.format(src=src)
    if rule.sport != "any":
        subtitle += " " + strings.SEC_RULE_SPORT.format(port=rule.sport)
    if rule.dst not in sec.ANYWHERE:  # shown so a narrow rule never hides behind a wide one
        subtitle += " · " + strings.SEC_RULE_TO.format(dst=rule.dst)
    if rule.direction.startswith("in_"):
        subtitle += " · " + strings.SEC_RULE_ON.format(iface=rule.direction[3:])
    if rule.comment:
        subtitle = f"{rule.comment} · {subtitle}"
    return strings.SEC_RULE.format(action=action, what=what), subtitle


def first_up(text: str) -> str:
    """str.capitalize() lowercases the rest ("Tailscale" -> "tailscale")."""
    return text[:1].upper() + text[1:]


def port_state(listener: sec.Listener, info: sec.Info) -> str:
    scope = strings.SEC_PORT_SCOPE[listener.scope]
    if listener.scope == "tailscale":
        return first_up(scope)
    if info.firewall is False:
        state = strings.SEC_PORT_NO_FW
    elif info.firewall and info.input_accept:
        state = strings.SEC_PORT_ACCEPT_ALL
    elif info.firewall and info.rules is not None:
        state = {"open": strings.SEC_PORT_OPEN, "limited": strings.SEC_PORT_LIMITED}.get(
            sec.allowed_by(listener, info.rules) or "", strings.SEC_PORT_CLOSED)
    else:
        return first_up(scope)
    return f"{state} · {scope}"


class SecurityPage(Page):
    def build(self) -> None:
        backend = self.ctx.backends.get("security")
        if backend is None:
            backend = sec.Backend(self.ctx.workers)
            self.ctx.backends["security"] = backend
        self.backend = backend
        self.info: sec.Info | None = None
        self._quiet = False
        self._busy = False
        titles = {k: v[0] for k, v in strings.PAGES["security"]["rows"].items()}

        fw = self.add_group(Group())
        self.fw_switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.fw_switch.connect("notify::active", lambda *_: self._fw_flipped())
        self.rows["firewall"] = self.fw_row = fw.add(Row(titles["firewall"], "",
                                                         suffix=self.fw_switch,
                                                         row_id="firewall"))

        self.rules_group = self.add_group(Group(strings.SEC_RULES_GROUP, strings.SEC_RULES_NOTE))
        self.rows["rules"] = self.rules_group.add(Row("…", row_id="rules"))

        self.ports_group = self.add_group(Group(strings.SEC_PORTS_GROUP, strings.SEC_PORTS_NOTE))
        self.rows["ports"] = self.ports_group.add(Row("…", row_id="ports"))

        ssh = self.add_group(Group(strings.SEC_SSH_GROUP, strings.SEC_ASK_PASSWORD))
        self.ssh_switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.ssh_switch.connect("notify::active", lambda *_: self._ssh_flipped())
        self.rows["ssh"] = self.ssh_row = ssh.add(Row(titles["ssh"], "", suffix=self.ssh_switch,
                                                      row_id="ssh"))
        self.boot_switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.boot_switch.connect("notify::active", lambda *_: self._boot_flipped())
        self.rows["ssh-boot"] = ssh.add(Row(strings.SEC_SSH_BOOT, strings.SEC_SSH_BOOT_HINT,
                                            suffix=self.boot_switch, row_id="ssh-boot"))

    # ---- page protocol --------------------------------------------------

    def refresh(self) -> None:
        self.ctx.workers.submit(sec.WORKER, self.backend.probe, self._show, key="probe")

    def _show(self, info: sec.Info | None, error: BaseException | None) -> None:
        if error is not None or info is None:
            self.set_summary("")
            self.ctx.status(strings.SEC_READ_FAILED.format(error=error))
            return
        self.info = info
        if info.ufw and info.firewall is not None:
            text = strings.SUM_FIREWALL_ON if info.firewall else strings.SUM_FIREWALL_OFF
            if info.ssh_running:
                text += ", " + strings.SUM_SSH_ON
            self.set_summary(text, "" if info.firewall else "sh-warning")
        else:
            self.set_summary("")
        self._quiet = True
        try:
            self.fw_switch.set_active(bool(info.firewall))
            self.ssh_switch.set_active(info.ssh_running)
            self.boot_switch.set_active(info.ssh_boot)
        finally:
            self._quiet = False

        if not info.ufw:
            fw_hint = strings.SEC_FW_NONE
        elif info.firewall is None:
            fw_hint = strings.SEC_FW_UNKNOWN
        else:
            fw_hint = strings.SEC_FW_ON if info.firewall else strings.SEC_FW_OFF
        self._subtitle(self.fw_row, fw_hint, warn=info.ufw and info.firewall is False)
        self.fw_switch.set_sensitive(info.ufw and info.firewall is not None and not self._busy)

        self.rules_group.clear()
        if info.rules is None:
            self.rows["rules"] = self.rules_group.add(Row(strings.SEC_RULES_UNREADABLE,
                                                          row_id="rules"))
        elif not info.rules:
            self.rows["rules"] = self.rules_group.add(Row(strings.SEC_RULES_NONE,
                                                          row_id="rules"))
        else:
            shown: set[tuple[str, str]] = set()  # IPv4 and IPv6 copies of one rule
            for index, rule in enumerate(info.rules):
                title, subtitle = rule_text(rule)
                if (title, subtitle) in shown:
                    continue
                shown.add((title, subtitle))
                row = self.rules_group.add(Row(title, subtitle or None))
                if index == 0:
                    self.rows["rules"] = row
        self.rules_group.set_visible(info.ufw)

        self.ports_group.clear()
        if not info.listeners:
            self.rows["ports"] = self.ports_group.add(Row(strings.SEC_PORTS_NONE,
                                                          row_id="ports"))
        for index, listener in enumerate(info.listeners):
            who = listener.program or strings.SEC_PORT_SYSTEM
            row = Row(strings.SEC_PORT_TITLE.format(proto=listener.proto.upper(),
                                                    port=listener.port, who=who),
                      port_state(listener, info))
            self.ports_group.add(row)
            if index == 0:
                self.rows["ports"] = row

        if not info.sshd:
            ssh_hint = strings.SEC_SSH_NONE
        elif info.ssh_running:
            ssh_hint = strings.SEC_SSH_ON
        else:
            ssh_hint = strings.SEC_SSH_OFF
        if info.sshd:
            ssh_hint += "\n" + strings.SEC_SSH_PASSWORD.format(
                state=strings.SEC_SSH_PASSWORD_ON if info.ssh_password
                else strings.SEC_SSH_PASSWORD_OFF)
        self._subtitle(self.ssh_row, ssh_hint, warn=info.ssh_running and info.ssh_password)
        for switch in (self.ssh_switch, self.boot_switch):
            switch.set_sensitive(info.sshd and not self._busy)

    @staticmethod
    def _subtitle(row: Row, text: str, warn: bool = False) -> None:
        row.subtitle_label.set_label(text)
        row.subtitle_label.set_visible(bool(text))
        if warn:
            row.subtitle_label.add_css_class("sh-warning")
        else:
            row.subtitle_label.remove_css_class("sh-warning")

    # ---- actions --------------------------------------------------------

    def _put_back(self) -> None:
        """A switch flipped but not done: show the real state again."""
        if self.info is not None:
            self._show(self.info, None)

    def _fw_flipped(self) -> None:
        if self._quiet or self.info is None:
            return
        on = self.fw_switch.get_active()
        if on:
            self.confirm(strings.SEC_FW_ASK_ON, strings.SEC_FW_ASK_ON_DETAIL,
                         strings.SEC_FW_ON_BUTTON,
                         lambda: self._act(lambda: self.backend.set_firewall(True)),
                         self._put_back)
        else:
            self.confirm(strings.SEC_FW_ASK_OFF, strings.SEC_FW_ASK_OFF_DETAIL,
                         strings.SEC_FW_OFF_BUTTON,
                         lambda: self._act(lambda: self.backend.set_firewall(False)),
                         self._put_back)

    def _ssh_flipped(self) -> None:
        if self._quiet or self.info is None:
            return
        on = self.ssh_switch.get_active()
        if on and self.info.ssh_password:  # a password login reachable from the network
            self.confirm(strings.SEC_SSH_ASK, strings.SEC_SSH_ASK_DETAIL, strings.SEC_SSH_ON_BUTTON,
                         lambda: self._act(lambda: self.backend.set_ssh(True)), self._put_back)
            return
        self._act(lambda: self.backend.set_ssh(on))

    def _boot_flipped(self) -> None:
        if self._quiet or self.info is None:
            return
        on = self.boot_switch.get_active()
        if on and self.info.ssh_password:  # the same exposure, from the next boot on
            self.confirm(strings.SEC_SSH_ASK, strings.SEC_SSH_ASK_DETAIL, strings.SEC_SSH_ON_BUTTON,
                         lambda: self._act(lambda: self.backend.set_ssh_boot(True)),
                         self._put_back)
            return
        self._act(lambda: self.backend.set_ssh_boot(on))

    def _act(self, job) -> None:
        if self._busy:
            self._put_back()
            return
        self._busy = True
        for switch in (self.fw_switch, self.ssh_switch, self.boot_switch):
            switch.set_sensitive(False)

        def done(_result, error: BaseException | None) -> None:
            self._busy = False
            if isinstance(error, sec.NoAgent):
                self.ctx.status(strings.SEC_NO_AGENT)
            elif isinstance(error, PermissionError):
                self.ctx.status(strings.SEC_DENIED)
            elif isinstance(error, sec.NoUfw):
                self.ctx.status(strings.SEC_FW_NONE)
            elif error is not None:
                self.ctx.status(strings.SEC_FAILED.format(error=error))
            else:
                self.ctx.status(strings.SEC_DONE)
            self.refresh()

        # its own worker: the password dialog may stay open while the page reads
        self.ctx.workers.submit("security-act", job, done, key="act")


PAGE = SecurityPage
