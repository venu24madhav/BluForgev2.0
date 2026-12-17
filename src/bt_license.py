"""bt_license.py - how many Bluetooth radios this LANforge system is licensed to run at once.

The count comes from btserver, never from the license file: the keys are encrypted and only btserver can tell a valid key
from a made-up line. BluForge asks the LANforge JSON API (served for btserver on port 8080) for the license list, the same
list lanforge-scripts reads in LFCliBase.check_connect (GET /misc/license -> {"license": "<one license per line>"}), and
looks for the Bluetooth radio feature:

    APortsBT 8 LF3oc4SLpMO7E ben-test 1828665976
    FEATURE  N KEY           NAME     EXPIRY (unix time, or "forever")   [NODELOCK_MAC]

The rule follows how LANforge licenses Layer-3 traffic: a radio counts against the license only while a job runs on it.
Starting a job on one more radio than the license allows is refused; idle or reserved radios do not count.

Modes (server.py --license-mode):
  enforce  refuse a job that would exceed the licensed count. No APortsBT line means 0 radios. When btserver cannot be
           reached, the last count read within GRACE_S is used; without one, jobs are refused with the reason.
  warn     never refuse; the page shows a warning when a job runs past the licensed count or the license cannot be read.
  off      no license check at all (the default for imports, so the hardware-free tests and tools are unaffected).

LANforge builds older than MIN_LF_VERSION (5.5.4) cannot validate APortsBT keys at all, so on such a build the check does not
read the license list: it reports "not supported by this LANforge build" and, in enforce mode, refuses every job with that
reason. The version comes from the manager's resource record (GET /resource/1/1, field 'sw version'). When the version
cannot be read, the license list is read as usual.

Everything that may need changing when the btserver API is confirmed is a constant or an argument here: the URL path
(LICENSE_PATH), the JSON key (LICENSE_KEY) and the feature name (FEATURE).
"""
import http.client
import json
import re
import threading
import time

FEATURE = "APortsBT"            # the per-radio Bluetooth license feature
LICENSE_PATH = "/misc/license"  # JSON API path that returns the license list btserver accepted
LICENSE_KEY = "license"         # key of the license text in that answer
MODES = ("enforce", "warn", "off")
REFRESH_S = 60.0                # how often the count is read again
GRACE_S = 3600.0                # how long a count read earlier stays in force while btserver cannot be reached
TIMEOUT_S = 3.0
MIN_LF_VERSION = (5, 5, 4)      # first LANforge build whose btserver knows the APortsBT key
VERSION_PATH = "/resource/1/1?fields=sw%20version"   # the manager's own resource record


def parse_lf_version(text):
    """'5.5.3.1  64bit' -> (5, 5, 3, 1); None when there is no version number in it."""
    m = re.match(r"\s*(\d+(?:\.\d+)+)", str(text or ""))
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def version_text(v):
    return ".".join(str(x) for x in v)


def unsupported_message(version, feature=FEATURE):
    return ("Bluetooth radio licenses (%s) are not supported by LANforge %s on this system: the keys work from LANforge %s "
            "on. Upgrade LANforge to %s or later and install the %s key; until then no Bluetooth job can start."
            % (feature, version_text(version), version_text(MIN_LF_VERSION), version_text(MIN_LF_VERSION), feature))


def parse_license_text(text, feature=FEATURE, now=None):
    """License text -> (count, notes). Sums every unexpired line for `feature`. Lines that cannot be read are skipped."""
    now = time.time() if now is None else now
    count, notes = 0, []
    # the API has been seen to return the newlines escaped ("\\n"), as lanforge-scripts also handles
    for line in re.split(r"\\n|\\r|\r|\n", text or ""):
        hunks = line.split()
        if not hunks or hunks[0] != feature:
            continue
        try:
            n = int(hunks[1])
        except (IndexError, ValueError):
            notes.append("unreadable %s line ignored" % feature)
            continue
        expiry = hunks[4] if len(hunks) > 4 else "forever"
        if expiry != "forever":
            try:
                if int(expiry) < now:
                    notes.append("%s license for %d radio(s) expired on %s"
                                 % (feature, n, time.strftime("%Y-%m-%d", time.localtime(int(expiry)))))
                    continue
            except ValueError:
                notes.append("%s line with an unreadable expiry ignored" % feature)
                continue
        count += n
    return count, notes


def _http_get_json(base_url, path, timeout=TIMEOUT_S):
    u = base_url.split("://", 1)[-1]
    host, _, port = u.partition("/")[0].partition(":")
    c = http.client.HTTPConnection(host, int(port or 80), timeout=timeout)
    try:
        # the LANforge JSON API answers HTTP 500 to a request that has no Accept header
        c.request("GET", path, headers={"Accept": "application/json"})
        r = c.getresponse()
        raw = r.read()
    finally:
        c.close()
    if r.status != 200:
        raise RuntimeError("HTTP %d" % r.status)
    return json.loads(raw)


class LicenseCheck:
    def __init__(self, api_url="http://127.0.0.1:8080", mode="off", feature=FEATURE, path=LICENSE_PATH,
                 fetch=None, clock=time.time, fetch_version=None):
        if mode not in MODES:
            raise ValueError("license mode must be one of %s" % ", ".join(MODES))
        self.api_url, self.mode, self.feature, self.path = api_url, mode, feature, path
        self._fetch = fetch or (lambda: _http_get_json(self.api_url, self.path))
        # an injected license fetch without a version fetch (the tests) skips the build check
        self._fetch_version = fetch_version or (None if fetch else (lambda: _http_get_json(self.api_url, VERSION_PATH)))
        self._clock = clock
        self._lock = threading.Lock()
        self._refreshing = False
        self.count = None           # licensed radios from the last good read, None until one succeeds
        self.read_at = None         # when that read happened
        self.tried_at = None
        self.error = ""
        self.notes = []
        self.lf_version = None      # LANforge version tuple of the manager, None when unknown
        self.unsupported = ""       # set when that build is too old for APortsBT keys

    # ------------------------------------------------------------ reading
    def refresh(self):
        """Read the license list from btserver now. Never raises."""
        now = self._clock()
        version = self._read_version()
        if version is not None and version < MIN_LF_VERSION:
            with self._lock:
                self.lf_version, self.unsupported = version, unsupported_message(version, self.feature)
                self.count, self.read_at, self.tried_at, self.error, self.notes = None, None, now, "", []
            return
        try:
            data = self._fetch()
            text = data.get(LICENSE_KEY) if isinstance(data, dict) else None
            if not isinstance(text, str):
                raise RuntimeError("no '%s' field in the answer from %s%s" % (LICENSE_KEY, self.api_url, self.path))
            if not text.strip():
                # btserver always lists some license once it has loaded them, so an empty list is not 'no BT license'
                raise RuntimeError("btserver returned an empty license list")
            count, notes = parse_license_text(text, self.feature, now)
            with self._lock:
                self.count, self.read_at, self.tried_at, self.error, self.notes = count, now, now, "", notes
                self.lf_version, self.unsupported = version, ""
        except Exception as e:
            with self._lock:
                self.tried_at, self.error = now, "%s%s: %s" % (self.api_url, self.path, e)
                self.lf_version, self.unsupported = version, ""

    def _read_version(self):
        """LANforge version of the manager, or None when it cannot be read (then the license list decides)."""
        if self._fetch_version is None:
            return None
        try:
            data = self._fetch_version()
            rec = data.get("resource") if isinstance(data, dict) else None
            return parse_lf_version((rec or {}).get("sw version"))
        except Exception:
            return None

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
            return {"mode": self.mode, "feature": self.feature, "source": self.api_url + self.path,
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
