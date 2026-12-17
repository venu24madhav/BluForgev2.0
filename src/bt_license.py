"""bt_license.py - how many Bluetooth radios this LANforge system is licensed to run at once.

The count comes from btserver, never from the license file: the keys are encrypted and only btserver can tell a valid key
from a made-up line. BluForge asks btserver itself, on its text CLI port (4001), with the `licenses` command. btserver
answers with the licenses it has validated, for example (LANforge 5.5.4):

    Version: 5.5.4  Compiled on: Wed Dec 16 12:45:42 PM PST 2026
    Licenses: Shelves: 2  Cards: 999  Ports: 20000 ...
      WEBGUI-ROBOT: 0 LF-WEBGUI: 1 WEBGUI-FRAMEGEN: 0 Bluetooth-Radios: 8
    LANforge Licenses expire in: 280 days.

`Bluetooth-Radios` is the validated sum of the APortsBT keys. The JSON API on port 8080 is not used: its /misc/license
answer is empty on 5.5.3 and 5.5.4, and /cli-json/licenses returns only the command's result code, not the text.

LANforge builds before MIN_LF_VERSION (5.5.4) do not know the APortsBT key: their `licenses` answer has no
Bluetooth-Radios field. On such a build the check reports "not supported by this LANforge build" and, in enforce mode,
refuses every job with that reason.

The rule follows how LANforge licenses Layer-3 traffic: a radio counts against the license only while a job runs on it.
Starting a job on one more radio than the license allows is refused; idle or reserved radios do not count.

Modes (server.py --license-mode):
  enforce  refuse a job that would exceed the licensed count. Bluetooth-Radios: 0 means no radio. When btserver cannot be
           reached, the last count read within GRACE_S is used; without one, jobs are refused with the reason.
  warn     never refuse; the page shows a warning when a job runs past the licensed count or the license cannot be read.
  off      no license check at all (the default for imports, so the hardware-free tests and tools are unaffected).

The CLI port, the command and the field name are constants here.
"""
import re
import socket
import threading
import time

FEATURE = "APortsBT"              # the per-radio Bluetooth license key, as installed in LANforge
FIELD = "Bluetooth-Radios"        # how btserver's `licenses` answer reports the validated APortsBT count
CLI_PORT = 4001                   # btserver's text CLI
CLI_COMMAND = "licenses"
MODES = ("enforce", "warn", "off")
MIN_LF_VERSION = (5, 5, 4)        # first LANforge build whose btserver knows the APortsBT key
REFRESH_S = 60.0                  # how often the count is read again
GRACE_S = 3600.0                  # how long a count read earlier stays in force while btserver cannot be reached
TIMEOUT_S = 5.0


def parse_lf_version(text):
    """'5.5.3.1  64bit' -> (5, 5, 3, 1); None when there is no version number in it."""
    m = re.match(r"\s*(\d+(?:\.\d+)+)", str(text or ""))
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def version_text(v):
    return ".".join(str(x) for x in v) if v else "?"


def parse_licenses_answer(text):
    """btserver `licenses` answer -> {'version', 'has_licenses', 'bt_radios', 'expire_days'}.

    bt_radios is None when the answer has no Bluetooth-Radios field (a build that does not know the key)."""
    text = text or ""
    m = re.search(r"Version:\s*(\d+(?:\.\d+)+)", text)
    version = parse_lf_version(m.group(1)) if m else None
    m = re.search(r"\b%s:\s*(\d+)" % re.escape(FIELD), text)
    bt = int(m.group(1)) if m else None
    m = re.search(r"Licenses expire in:\s*(-?\d+)\s*day", text)
    days = int(m.group(1)) if m else None
    return {"version": version, "has_licenses": "Licenses:" in text, "bt_radios": bt, "expire_days": days}


def unsupported_message(version, feature=FEATURE):
    if version and version < MIN_LF_VERSION:
        head = "Bluetooth radio licenses (%s) are not supported by LANforge %s on this system" % (feature, version_text(version))
    else:
        head = ("This LANforge build (%s) does not report a Bluetooth radio license (%s)"
                % (version_text(version), feature))
    return ("%s: the keys work from LANforge %s on. Upgrade LANforge to %s or later and install the %s key; until then "
            "no Bluetooth job can start." % (head, version_text(MIN_LF_VERSION), version_text(MIN_LF_VERSION), feature))


def host_of(api_url):
    """'http://192.168.204.10:8080' -> '192.168.204.10'."""
    u = str(api_url or "").split("://", 1)[-1]
    return u.partition("/")[0].rpartition(":")[0] or u.partition("/")[0] or "127.0.0.1"


def read_btserver_licenses(host, port=CLI_PORT, timeout=TIMEOUT_S):
    """Run `licenses` on btserver's CLI and return the text it printed."""
    out = b""
    with socket.create_connection((host, port), timeout=timeout) as s:
        s.settimeout(timeout)
        s.sendall(("%s\n" % CLI_COMMAND).encode())
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                d = s.recv(65536)
            except socket.timeout:
                break
            if not d:
                break
            out += d
            # btserver ends each command's answer with a result line: ' >>RSLT: 0  Cmd: 'licenses''
            if re.search(rb">>RSLT:[^\n]*Cmd:\s*'%s'" % CLI_COMMAND.encode(), out):
                break
    text = out.decode("utf-8", "replace")
    if "Cmd: '%s'" % CLI_COMMAND not in text:
        raise RuntimeError("no answer to '%s' from btserver" % CLI_COMMAND)
    return text


class LicenseCheck:
    def __init__(self, api_url="http://127.0.0.1:8080", mode="off", feature=FEATURE, fetch=None, clock=time.time,
                 cli_port=CLI_PORT):
        """api_url names the LANforge manager (its JSON API URL, as --manager-api); only its host is used: the license is
        read from btserver's CLI on that host. fetch() may be given instead and must return the `licenses` text."""
        if mode not in MODES:
            raise ValueError("license mode must be one of %s" % ", ".join(MODES))
        self.api_url, self.mode, self.feature = api_url, mode, feature
        self.host, self.cli_port = host_of(api_url), cli_port
        self.source = "btserver %s:%d '%s'" % (self.host, cli_port, CLI_COMMAND)
        self._fetch = fetch or (lambda: read_btserver_licenses(self.host, self.cli_port))
        self._clock = clock
        self._lock = threading.Lock()
        self._refreshing = False
        self.count = None           # licensed radios from the last good read, None until one succeeds
        self.read_at = None         # when that read happened
        self.tried_at = None
        self.error = ""
        self.notes = []
        self.lf_version = None      # LANforge version tuple btserver reported, None when unknown
        self.unsupported = ""       # set when that build does not know the Bluetooth key

    # ------------------------------------------------------------ reading
    def refresh(self):
        """Read the license from btserver now. Never raises."""
        now = self._clock()
        try:
            got = parse_licenses_answer(self._fetch())
            if not got["has_licenses"]:
                raise RuntimeError("btserver's '%s' answer has no license list" % CLI_COMMAND)
            notes = []
            if got["expire_days"] is not None and got["expire_days"] <= 30:
                notes.append("LANforge licenses expire in %d day(s)." % got["expire_days"])
            with self._lock:
                self.lf_version, self.tried_at, self.error = got["version"], now, ""
                if got["bt_radios"] is None:
                    self.unsupported = unsupported_message(got["version"], self.feature)
                    self.count, self.read_at, self.notes = None, None, []
                else:
                    self.unsupported = ""
                    self.count, self.read_at, self.notes = got["bt_radios"], now, notes
        except Exception as e:
            with self._lock:
                self.tried_at, self.error = now, "%s: %s" % (self.source, e)

    def _stale(self):
        return self.tried_at is None or self._clock() - self.tried_at >= REFRESH_S

    def refresh_in_background(self):
        """Used by status polls: they must never wait on the network."""
        with self._lock:
            if self._refreshing or not self._stale():
                return
            self._refreshing = True

        def run():
            try:
                self.refresh()
            finally:
                with self._lock:
                    self._refreshing = False
        threading.Thread(target=run, daemon=True).start()

    def licensed(self):
        """Licensed radio count to use now, or None when it is not known. Reads btserver first when the value is stale."""
        if self.mode == "off":
            return None
        if self._stale():
            self.refresh()
        with self._lock:
            if self.count is not None and self._clock() - self.read_at <= GRACE_S:
                return self.count
            return None

    # ------------------------------------------------------------ decisions
    def check_start(self, dev, busy_devs):
        """May a job start on radio `dev` while jobs run on `busy_devs`? -> (ok, message). Message is '' when nothing to say."""
        if self.mode == "off":
            return True, ""
        n = self.licensed()
        with self._lock:
            unsupported = self.unsupported
        if unsupported:
            return (False, unsupported) if self.mode == "enforce" else (True, "")
        in_use = len(set(busy_devs) - {dev})
        if n is None:
            msg = ("cannot read the Bluetooth radio license from btserver (%s), so BluForge cannot tell how many radios "
                   "it may use. Check that LANforge is running on this system." % (self.error or "no answer yet"))
            return (False, msg) if self.mode == "enforce" else (True, "")
        if in_use + 1 > n:
            msg = ("this LANforge system is licensed for %d Bluetooth radio%s (%s) and %d already run%s a job. Stop a job "
                   "first, or add radio licenses." % (n, "" if n == 1 else "s", self.feature, in_use, "s" if in_use == 1 else ""))
            if n == 0:
                msg = ("this LANforge system has no Bluetooth radio license (%s). Ask Candela for a license key and install "
                       "it in LANforge." % self.feature)
            return (False, msg) if self.mode == "enforce" else (True, "")
        return True, ""

    def status(self, busy_devs=()):
        """For the page and /api/health: never blocks on the network."""
        if self.mode != "off":
            self.refresh_in_background()
        with self._lock:
            known = self.count is not None and self.read_at is not None and self._clock() - self.read_at <= GRACE_S
            return {"mode": self.mode, "feature": self.feature, "source": self.source,
                    "licensed_radios": self.count if known else None, "radios_in_use": len(set(busy_devs)),
                    "read_at": self.read_at, "error": self.error, "notes": list(self.notes),
                    "lanforge_version": version_text(self.lf_version) if self.lf_version else None,
                    "min_lanforge_version": version_text(MIN_LF_VERSION),
                    "supported": not self.unsupported, "unsupported": self.unsupported}

    def warnings(self, busy_devs=()):
        """Lines for the page's warning banner."""
        if self.mode == "off":
            return []
        st = self.status(busy_devs)
        out = []
        if st["unsupported"]:
            out.append(st["unsupported"] if self.mode == "enforce"
                       else st["unsupported"].replace("; until then no Bluetooth job can start", ""))
            return out
        if st["licensed_radios"] is None:
            if st["error"]:
                out.append("Bluetooth radio license could not be read from btserver (%s)%s." % (
                    st["error"], ": no new job can start" if self.mode == "enforce" else ""))
        else:
            if st["radios_in_use"] > st["licensed_radios"]:
                out.append("%d radios run jobs but this system is licensed for %d (%s)."
                           % (st["radios_in_use"], st["licensed_radios"], self.feature))
            elif st["licensed_radios"] == 0:
                out.append("This LANforge system has no Bluetooth radio license (%s)%s."
                           % (self.feature, ": no job can start" if self.mode == "enforce" else ""))
            if st["error"]:
                out.append("btserver did not answer the last license check (%s); using the count read earlier." % st["error"])
        out.extend(st["notes"])
        return out
