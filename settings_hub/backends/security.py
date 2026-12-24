"""Protection: the ufw firewall, who listens on the network, SSH.

Everything shown is read without root:

* the firewall is on when /etc/ufw/ufw.conf says ENABLED=yes (what ufw itself
  checks at boot) and ufw.service is active;
* its rules are the "### tuple ###" lines ufw keeps in /etc/ufw/user.rules and
  user6.rules (world-readable on Arch; unreadable = "cannot tell");
* listening sockets are `ss -tulnpH`: TCP in LISTEN and UDP bound to every
  address, loopback left out; the program is named for our own processes only;
* SSH is sshd.service's state and the PasswordAuthentication line of
  sshd_config (and sshd_config.d, the first value wins, like sshd).

Actions are short-lived commands, never D-Bus from this long-running process
(polkit's auth_admin_keep would then cover the whole window):

* firewall on/off: one `pkexec /bin/sh -c SCRIPT` -- a fixed script, nothing
  from the page in it -- that runs ufw and then restarts tailscaled if it runs:
  ufw rebuilds INPUT and can drop the jump tailscaled put above ufw's chains,
  which would cut Tailscale; tailscaled puts it back when it starts.
* SSH now / at boot: /usr/bin/systemctl start|stop|enable|disable sshd.service,
  polkit asks.

Rules are never added or removed here (Tailscale's least of all).

No GTK.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

WORKER = "security"
UFW_CONF = Path("/etc/ufw/ufw.conf")
UFW_DEFAULTS = Path("/etc/default/ufw")
RULE_FILES = (Path("/etc/ufw/user.rules"), Path("/etc/ufw/user6.rules"))
SSHD_CONFIG = Path("/etc/ssh/sshd_config")
SSHD_UNIT = "sshd.service"
SYSTEMCTL = "/usr/bin/systemctl"
PKEXEC = "/usr/bin/pkexec"
UFW = "/usr/bin/ufw"
ASK_TIMEOUT_S = 180  # the password dialog may stay open a while

# Fixed scripts: the page chooses which one, never what is in it.
# A machine without Tailscale must not see a failure after ufw did switch.
_TAILSCALE = (f"if {SYSTEMCTL} -q is-active tailscaled.service; then "
              f"{SYSTEMCTL} try-restart tailscaled.service; fi")
SCRIPTS = {
    True: f"set -e; {UFW} --force enable; {_TAILSCALE}",
    False: f"set -e; {UFW} disable; {_TAILSCALE}",
}

TAILNET_V4 = ipaddress.ip_network("100.64.0.0/10")
TAILNET_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")

Runner = Callable[..., subprocess.CompletedProcess]


class NoAgent(PermissionError):
    """No polkit agent is running to ask for the password."""


class NoUfw(FileNotFoundError):
    """/usr/bin/ufw is not there (only this is "ufw is not installed")."""


@dataclass(frozen=True)
class Rule:
    action: str  # allow, deny, reject, limit
    proto: str  # tcp, udp, any
    port: str  # "4533", "any", "8000:8100"
    src: str  # "0.0.0.0/0", "192.168.1.0/24"
    direction: str  # in, out, in_lo ...
    comment: str = ""
    dst: str = "0.0.0.0/0"  # "to 100.101.102.103": one address of this machine only
    sport: str = "any"  # "from any port 53": only some senders


@dataclass(frozen=True)
class Listener:
    proto: str  # tcp, udp
    port: int
    scope: str  # all, lan, tailscale
    program: str  # "" when not ours to see


@dataclass
class Info:
    ufw: bool = False  # installed
    firewall: bool | None = None  # None: cannot tell
    rules: list[Rule] | None = None  # None: unreadable
    listeners: list[Listener] = field(default_factory=list)
    sshd: bool = False  # installed
    ssh_running: bool = False
    ssh_boot: bool = False
    ssh_password: bool = True  # sshd's default
    input_accept: bool = False  # DEFAULT_INPUT_POLICY="ACCEPT": no rule needed to come in


# ---- parsing ------------------------------------------------------------------------

def parse_enabled(text: str) -> bool | None:
    m = re.search(r"^\s*ENABLED\s*=\s*(\S+)", text, re.M)
    if not m:
        return None
    return m.group(1).strip("'\"").lower() == "yes"


def _comment(token: str) -> str:
    raw = token.partition("=")[2]
    try:
        return bytes.fromhex(raw).decode("utf-8", "replace")
    except ValueError:
        return raw


def parse_rules(text: str) -> list[Rule]:
    """ufw's "### tuple ###" lines: action proto dport dst sport src [dapp sapp] dir
    [comment=HEX]."""
    out: list[Rule] = []
    for line in text.splitlines():
        if not line.startswith("### tuple ###"):
            continue
        tokens = line[len("### tuple ###"):].split()
        comment = ""
        if tokens and tokens[-1].startswith("comment="):
            comment = _comment(tokens.pop())
        if len(tokens) not in (7, 9):
            continue
        action, proto, dport, dst, sport, src = tokens[:6]
        direction = tokens[-1]
        out.append(Rule(action, proto, dport, src, direction, comment, dst, sport))
    return out


def scope_of(address: str) -> str | None:
    """all / lan / tailscale for a listening address; None for loopback."""
    host, _pct, iface = address.partition("%")
    host = host.strip("[]")
    if iface == "tailscale0":
        return "tailscale"
    if host in ("*", "0.0.0.0", "::", ""):
        return "all"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "all"
    if ip.is_loopback:
        return None
    if ip in TAILNET_V4 or ip in TAILNET_V6:
        return "tailscale"
    if ip.is_private or ip.is_link_local:
        return "lan"
    return "all"


_PROGRAM = re.compile(r'users:\(\("([^"]+)"')
# Services whose process is not ours to see, by port.
KNOWN = {("udp", 41641): "Tailscale", ("udp", 5353): "mDNS", ("tcp", 22): "SSH",
         ("udp", 5355): "LLMNR", ("tcp", 631): "CUPS", ("udp", 631): "CUPS"}


def ephemeral_range() -> tuple[int, int]:
    try:
        lo, hi = Path("/proc/sys/net/ipv4/ip_local_port_range").read_text().split()
        return int(lo), int(hi)
    except (OSError, ValueError):
        return 32768, 60999


def parse_ss(text: str, ephemeral: tuple[int, int] = (32768, 60999)) -> list[Listener]:
    """`ss -tulnpH` -> listeners, one per (proto, port, scope), sorted by port.

    A program of ours with a UDP socket on a random (ephemeral) port is a client
    (a browser's WebRTC or QUIC), not something that waits for others: left out."""
    seen: dict[tuple[str, int, str], Listener] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 6:
            continue
        netid, state, local = parts[0], parts[1], parts[4]
        if netid == "tcp" and state != "LISTEN":
            continue
        if netid not in ("tcp", "udp"):
            continue
        address, _colon, port_text = local.rpartition(":")
        if not port_text.isdigit():
            continue
        scope = scope_of(address)
        if scope is None:
            continue
        if netid == "udp" and scope != "all":
            continue  # UDP bound to one address: a client's socket, not a service
        m = _PROGRAM.search(line)
        port = int(port_text)
        if netid == "udp" and m and ephemeral[0] <= port <= ephemeral[1]:
            continue
        program = m.group(1) if m else KNOWN.get((netid, port), "")
        if not program and scope == "tailscale":
            program = "Tailscale"
        listener = Listener(netid, port, scope, program)
        key = (netid, listener.port, scope)
        if key not in seen or (not seen[key].program and listener.program):
            seen[key] = listener
    return sorted(seen.values(), key=lambda li: (li.port, li.proto, li.scope))


def _port_in(spec: str, port: int) -> bool:
    if spec == "any":
        return True
    for part in spec.split(","):
        lo, _sep, hi = part.partition(":")
        if lo.isdigit() and (hi.isdigit() if hi else True):
            if int(lo) <= port <= int(hi or lo):
                return True
    return False


ANYWHERE = ("0.0.0.0/0", "::/0")


def allowed_by(listener: Listener, rules: list[Rule]) -> str | None:
    """"open" when an allow (or limit) rule lets anyone in, "limited" when only
    some network card or addresses (`allow in on tailscale0`, `from 192.168...`,
    `to 100.x`), None when no rule does. ufw takes the first rule that matches, so
    a deny for everyone above every allow closes the port."""
    found = None
    narrowed = False  # a deny for some came first: an allow for all is then partial
    for rule in rules:
        if not rule.direction.startswith("in") or rule.direction == "in_lo":
            continue
        if rule.proto not in ("any", listener.proto) or not _port_in(rule.port, listener.port):
            continue
        everyone = (rule.direction == "in" and rule.src in ANYWHERE
                    and rule.dst in ANYWHERE and rule.sport == "any")
        if rule.action in ("deny", "reject"):
            if everyone and found is None:
                return None
            narrowed = True
            continue
        if rule.action not in ("allow", "limit"):
            continue
        if everyone:
            return "limited" if narrowed else "open"
        found = "limited"
    return found


def parse_input_accept(text: str) -> bool:
    m = re.search(r"^\s*DEFAULT_INPUT_POLICY\s*=\s*\"?(\w+)", text, re.M)
    return bool(m) and m.group(1).upper() == "ACCEPT"


def password_auth(texts: list[str]) -> bool:
    """Whether some connection may log in with a password. Outside Match blocks
    sshd takes the first value it reads (Include'd sshd_config.d files come
    first on Arch: the Include line is at the top); default yes. A Match block
    that says yes counts too: it is a password login for someone."""
    first: bool | None = None
    some_match = False
    for text in texts:
        in_match = False
        for line in text.splitlines():
            if re.match(r"^\s*Match\s", line, re.I):
                in_match = True
                continue
            m = re.match(r"^\s*PasswordAuthentication\s+(\S+)", line, re.I)
            if not m:
                continue
            yes = m.group(1).lower() == "yes"
            if in_match:
                some_match = some_match or yes
            elif first is None:
                first = yes
    return (True if first is None else first) or some_match


# ---- the backend --------------------------------------------------------------------

def run(argv: list[str], timeout: float = 5) -> subprocess.CompletedProcess:
    env = {**os.environ, "LC_ALL": "C.UTF-8"}  # English messages, UTF-8 program names
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False,
                          stdin=subprocess.DEVNULL, errors="replace", env=env)


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


class Backend:
    def __init__(self, workers=None, runner: Runner | None = None,
                 read: Callable[[Path], str | None] = _read) -> None:
        self.workers = workers
        self.run = runner or run
        self.read_file = read

    def _unit(self, unit: str) -> dict[str, str]:
        try:
            done = self.run([SYSTEMCTL, "show", unit, "-p", "LoadState,ActiveState,UnitFileState"])
        except (OSError, subprocess.SubprocessError):
            return {}
        out = {}
        for line in done.stdout.splitlines():
            key, _eq, value = line.partition("=")
            out[key] = value
        return out

    def firewall(self) -> bool | None:
        """Is ufw on: its config says so and its service runs. None: cannot tell."""
        conf = self.read_file(UFW_CONF)
        enabled = parse_enabled(conf) if conf is not None else None
        if enabled is None:
            return None
        return enabled and self._unit("ufw.service").get("ActiveState") in ("active", None)

    def probe(self) -> Info:
        info = Info(ufw=os.access(UFW, os.X_OK))  # the same one the switch runs
        if info.ufw:
            firewall = self.firewall()
            if firewall is not None:
                info.firewall = firewall
            defaults = self.read_file(UFW_DEFAULTS)
            info.input_accept = parse_input_accept(defaults) if defaults is not None else False
            rule_texts = [self.read_file(p) for p in RULE_FILES]
            if all(t is not None for t in rule_texts):
                info.rules = [r for t in rule_texts if t is not None for r in parse_rules(t)]
        try:
            done = self.run(["ss", "-tulnpH"])
            if done.returncode == 0:
                info.listeners = parse_ss(done.stdout, ephemeral_range())
        except (OSError, subprocess.SubprocessError) as exc:
            log.info("ss: %s", exc)
        unit = self._unit(SSHD_UNIT)
        info.sshd = unit.get("LoadState") == "loaded"
        info.ssh_running = unit.get("ActiveState") in ("active", "activating", "reloading")
        info.ssh_boot = unit.get("UnitFileState") in ("enabled", "enabled-runtime")
        texts = []
        main = self.read_file(SSHD_CONFIG)
        conf_d = SSHD_CONFIG.parent / "sshd_config.d"
        try:
            names = sorted(p for p in conf_d.glob("*.conf"))
        except OSError:
            names = []
        texts += [t for t in (self.read_file(p) for p in names) if t is not None]
        if main is not None:
            texts.append(main)
        info.ssh_password = password_auth(texts)
        return info

    # ---- actions --------------------------------------------------------------------

    def _admin(self, argv: list[str]) -> None:
        try:
            done = self.run(argv, timeout=ASK_TIMEOUT_S)
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError(str(exc)) from exc
        if done.returncode == 0:
            return
        said = ((done.stderr or "") + "\n" + (done.stdout or "")).strip().splitlines()
        reason = said[-1] if said else f"exit {done.returncode}"
        low = " ".join(said).lower()
        if "no authentication agent" in low or "interactive authentication" in low:
            raise NoAgent(reason)
        if argv[0] == PKEXEC and done.returncode in (126, 127):
            raise PermissionError(reason)  # dismissed or wrong password
        if "access denied" in low or "not authorized" in low:
            raise PermissionError(reason)
        raise RuntimeError(reason)

    def set_firewall(self, on: bool) -> None:
        # before the password: sh's own 127/126 would read as "not authorized"
        if not os.access(UFW, os.X_OK):
            raise NoUfw(UFW)
        self._admin([PKEXEC, "/bin/sh", "-c", SCRIPTS[bool(on)]])

    def set_ssh(self, on: bool) -> None:
        self._admin([SYSTEMCTL, "start" if on else "stop", SSHD_UNIT])

    def set_ssh_boot(self, on: bool) -> None:
        self._admin([SYSTEMCTL, "enable" if on else "disable", SSHD_UNIT])
