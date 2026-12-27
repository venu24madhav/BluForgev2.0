#!/usr/bin/env python3
"""
dut_control.py - how the actions that belong to the DEVICE UNDER TEST are carried out during a profile validation.

Some checks need the device itself to act: open the connection, send "next track", answer a call. There are two kinds of
device and BluForge treats them alike as far as the verdict is concerned:

    product   a speaker, headset or earbuds: a person presses its buttons, guided by the page
    board     a prototype or development board that runs only the Bluetooth software, with no buttons and no speaker: the
              same action is started by a command on the device. BluForge runs it over SSH ("ssh"), or shows it to the
              engineer who types it on the device's console ("console")

The command only STARTS the action. Every verdict still comes from what the device then sends over Bluetooth, so a command
that returns "ok" but sends nothing is never a PASS, and a command that fails is NOT RUN, never a FAIL of the device.

Commands run on the device under test, never on this unit: the local side is a fixed `ssh` argument list, no shell.
SSH uses this unit's own key (no password is asked for or stored); the customer adds the public key to the device.
"""
import json
import os
import re
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))

# action -> what it makes the device do (shown in the page and the report)
ACTIONS = {
    "connect": "Connect to BluForge", "disconnect": "Disconnect from BluForge",
    "play": "Play / Pause", "next": "Next track", "previous": "Previous track",
    "volume_up": "Volume up", "volume_down": "Volume down",
    "call_volume": "Change the call volume", "answer": "Answer the call", "hangup": "End the call", "reject": "Reject the call",
    "redial": "Redial the last number",
}
DBUS = "dbus-send --system --print-reply --reply-timeout=20000 --dest=org.bluez /org/bluez/{adapter}/dev_{tester_} "
# A device that runs BlueZ, the standard Linux Bluetooth software. HFP call control has no standard command on Linux (it
# belongs to the telephony software of the product), so those stay empty until the user enters them.
BLUEZ_COMMANDS = {
    "connect": DBUS + "org.bluez.Device1.{connect}",
    "disconnect": DBUS + "org.bluez.Device1.Disconnect",
    "play": DBUS + "org.bluez.MediaControl1.Play",
    "next": DBUS + "org.bluez.MediaControl1.Next",
    "previous": DBUS + "org.bluez.MediaControl1.Previous",
    "volume_up": DBUS + "org.bluez.MediaControl1.VolumeUp",
    "volume_down": DBUS + "org.bluez.MediaControl1.VolumeDown",
}
TYPES = ("product", "board")
MODES = ("person", "ssh", "console", "none")
HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,252})$")
USER_RE = re.compile(r"^[a-z_][a-z0-9_.-]{0,31}$", re.I)
ADAPTER_RE = re.compile(r"^hci\d{1,2}$")
ADDR_RE = re.compile(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$", re.I)
MAX_COMMAND = 400
LOST = "lost"                # a detect() result: the connection ended while waiting, so the action can no longer be seen


def key_dir():
    return os.environ.get("BLUFORGE_KEYS") or os.path.join(os.path.dirname(HERE), "keys")


def key_path():
    return os.path.join(key_dir(), "dut_ed25519")


def public_key():
    """This unit's public key for devices under test; the key pair is made on first use."""
    p = key_path()
    if not os.path.exists(p):
        os.makedirs(key_dir(), mode=0o700, exist_ok=True)
        r = subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "bluforge-device-control", "-f", p],
                           capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
        if r.returncode:
            raise RuntimeError("could not create the SSH key: %s" % (r.stderr or r.stdout).strip())
    with open(p + ".pub", encoding="utf-8") as f:
        return f.read().strip()


def parse(obj):
    """Validate the device description from the page or the command line. Raises ValueError with a message for the user."""
    if obj is None or obj == "":
        return None
    if isinstance(obj, str):
        try:
            obj = json.loads(obj)
        except ValueError:
            raise ValueError("the device description is not valid JSON")
    if not isinstance(obj, dict):
        raise ValueError("the device description must be an object")
    typ, mode = obj.get("type", "product"), obj.get("control", "person")
    if typ not in TYPES:
        raise ValueError("device type must be product or board")
    if mode not in MODES:
        raise ValueError("device control must be one of: " + ", ".join(MODES))
    out = {"type": typ, "control": mode}
    if mode in ("ssh", "console"):
        ad = str(obj.get("adapter") or "hci0").strip()
        if not ADAPTER_RE.match(ad):
            raise ValueError("the Bluetooth adapter on the device must look like hci0")
        out["adapter"] = ad
        cmds = obj.get("commands")
        cmds = {} if cmds is None else cmds
        if not isinstance(cmds, dict):
            raise ValueError("commands must be an object")
        clean = {}
        for k, v in cmds.items():
            if k not in ACTIONS:
                raise ValueError("unknown device action %r" % k)
            if not isinstance(v, str) or len(v) > MAX_COMMAND or not v.isprintable():
                raise ValueError("the command for '%s' must be one line of at most %d characters" % (ACTIONS[k], MAX_COMMAND))
            clean[k] = v.strip()                          # an empty text means: the device has no command for this
        out["commands"] = clean
    if mode == "ssh":
        host, user = str(obj.get("host") or "").strip(), str(obj.get("user") or "root").strip()
        if not HOST_RE.match(host):
            raise ValueError("enter the IP address or host name of the device")
        if not USER_RE.match(user):
            raise ValueError("the SSH user name is not valid")
        try:
            port = int(22 if obj.get("port") in (None, "") else obj["port"])
        except (TypeError, ValueError):
            raise ValueError("the SSH port must be a number")
        if not 1 <= port <= 65535:
            raise ValueError("the SSH port must be between 1 and 65535")
        out.update(host=host, user=user, port=port)
    return out


def ssh_argv(cfg, command):
    return ["ssh", "-i", key_path(), "-p", str(cfg["port"]), "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
            "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=3",
            "-o", "StrictHostKeyChecking=accept-new", "-o", "UserKnownHostsFile=" + os.path.join(key_dir(), "known_hosts"),
            "-o", "LogLevel=ERROR", "-l", cfg["user"], "--", cfg["host"], command]


def explain(rc, text):
    """One short line for the user from an ssh / remote command failure."""
    t = " ".join((text or "").split())
    if "REMOTE HOST IDENTIFICATION HAS CHANGED" in t or "Host key verification failed" in t:
        return ("the device's SSH identity has changed since the last test (normal after it was re-flashed). Remove its line from "
                "%s on the BluForge unit and check again" % os.path.join(key_dir(), "known_hosts"))
    if "Permission denied" in t and rc == 255:
        return "the device refused BluForge's SSH key: add the key to ~/.ssh/authorized_keys of this user on the device"
    if rc == 255:
        return "no SSH connection to the device (%s)" % (t[-160:] or "no answer")
    if rc == 127:
        return "the command does not exist on the device (%s)" % t[-160:]
    return "the command failed on the device with exit code %s (%s)" % (rc, t[-200:] or "no output")


class Control:
    """The device under test as the runners see it. tester = the address of BluForge's radio."""

    def __init__(self, cfg, tester):
        self.cfg = cfg or {"type": "product", "control": "person"}
        self.tester = (tester or "").upper()
        self.connect_uuid = None                      # the service of this unit the profile under test connects to
        self.log = []                                 # what was run on the device, for the report

    @property
    def mode(self):
        return self.cfg["control"]

    @property
    def board(self):
        return self.cfg["type"] == "board"

    def command(self, action):
        """The command that makes the device do `action`, or "" when none is known."""
        if self.mode not in ("ssh", "console"):
            return ""
        c = self.cfg["commands"].get(action)
        if c is None:
            c = BLUEZ_COMMANDS.get(action, "")
        c = c.replace("{connect}", "ConnectProfile string:%s" % self.connect_uuid if self.connect_uuid else "Connect")
        return (c.replace("{tester_}", self.tester.replace(":", "_")).replace("{tester}", self.tester)
                .replace("{adapter}", self.cfg["adapter"]))

    def start(self, action):
        """Start the command over SSH. Returns a Run."""
        return Run(self, action, self.command(action))


class Run:
    def __init__(self, control, action, command):
        self.action, self.command, self.rc, self.text = action, command, None, ""
        self.rec = {"action": ACTIONS.get(action, action), "command": command, "exit_code": None, "error": None}
        control.log.append(self.rec)
        try:
            self.p = subprocess.Popen(ssh_argv(control.cfg, command), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, text=True, errors="replace", start_new_session=True)
        except OSError as e:
            self.p, self.rc, self.text = None, 255, str(e)

    def done(self):
        if self.rc is None and self.p.poll() is not None:
            self.rc, self.text = self.p.returncode, (self.p.stdout.read() or "")[-2000:]
            self.p.stdout.close()
        if self.rc is not None:
            self.rec["exit_code"] = self.rc
            self.rec["error"] = self.error()
        return self.rc is not None

    def error(self):
        return explain(self.rc, self.text) if self.rc else None

    def stop(self):
        if not self.done():
            self.p.kill()
            self.p.wait()
            self.p.stdout.close()
            self.rec["error"] = "still running when the check ended"


def check(cfg, dut_addr=None):
    """Is the device reachable, and is it the device that was selected for the test? -> dict for the page."""
    probe = ("uname -srm; echo ==; command -v dbus-send >/dev/null && echo yes || echo no; echo ==; "
             "dbus-send --system --print-reply=literal --dest=org.bluez /org/bluez/%s "
             "org.freedesktop.DBus.Properties.Get string:org.bluez.Adapter1 string:Address 2>&1" % cfg["adapter"])
    try:
        r = subprocess.run(ssh_argv(cfg, probe), capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
        rc, out, err = r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        rc, out, err = 255, "", "no answer within 20 s"
    if rc == 255:
        return {"ok": False, "error": explain(rc, err or out)}
    parts = [p.strip() for p in out.split("==")]
    m = re.search(r"([0-9A-F]{2}:){5}[0-9A-F]{2}", parts[2] if len(parts) > 2 else "", re.I)
    addr = m.group(0).upper() if m else None
    res = {"ok": True, "system": parts[0] if parts else "", "dbus": len(parts) > 1 and parts[1] == "yes", "bt_address": addr}
    if addr and dut_addr and addr != dut_addr.upper():
        return dict(res, ok=False, error="connected, but this is another device: the Bluetooth address of its %s is %s, and the "
                                         "device selected for the test is %s" % (cfg["adapter"], addr, dut_addr.upper()))
    if not addr:
        res["warning"] = ("connected, but BlueZ was not found on it (%s): enter your own commands under 'Commands used on the "
                          "device'" % cfg["adapter"])
    return res


def wait_action(run, detect, now, pump, stopped, grace=10.0, limit=45.0):
    """Poll until detect() is true, or `grace` seconds after the command ended without it, or `limit`.
    -> (seen, error text or None)."""
    t0, ended = now(), None
    try:
        while not stopped():
            d = detect()
            if d:
                return d != LOST, None
            if ended is None and run.done():
                ended = now()
                if run.rc:
                    pump(1.0)                         # the action may have happened although the command reports an error
                    d = detect()
                    return (True, None) if d and d != LOST else (False, run.error())
            if ended is not None and now() - ended > grace:
                return False, None
            if ended is None and now() - t0 > limit:
                return False, "the command was still running on the device after %d s" % limit
            pump(0.2)
        return False, "the run was stopped"
    finally:
        run.stop()

