#!/usr/bin/env python3
"""
conf_station.py - the real "tester" for the conformance runner: BlueZ (D-Bus) + PipeWire on one reserved radio, with
the HCI monitor recorder running for the whole run. Also the `conformance` job entry point used by bluforge_classic.py.

Operator prompts (assisted procedures):
    --operator gui   prompts are emitted as {"m":"prompt",...} lines; answers arrive on stdin as JSON lines
                     {"prompt": "p3", "answer": "yes"} (the web server writes them there)
    --operator tty   prompts are asked on the terminal (type the answer)
    --operator none  nobody at the bench: assisted procedures are NOT RUN
"""
import datetime
import json
import os
import select
import shutil
import socket
import struct
import sys
import time

import bluforge_classic as bc
import conf_catalog as cat
import conf_report
import conf_runner as cr
import dut_control
import conf_trace as tr
import conf_ts_import


class Station:
    def __init__(self, bz, addr, audio_user=None, use_trace=True, latency_ms=100):
        self.bz = bz
        self.addr = addr
        self.hci = bz.hci
        self.dp = bz.dev_path(addr)
        self.au = bc.Audio(audio_user)
        self.latency = latency_ms
        self.streamer = None
        self.recorder = None
        self.trace_error = None
        if use_trace:
            try:
                self.recorder = tr.MonitorRecorder(self.hci).open()
                self.recorder.start()
            except OSError as e:
                self.recorder = None
                self.trace_error = "HCI monitor unavailable (%s): run as root for protocol evidence" % e
        else:
            self.trace_error = "HCI trace disabled (--no-trace)"

    # ---- time / loop
    def now(self):
        return time.time()

    def stopped(self):
        return bc.STOP.is_set()

    def pump(self, seconds):
        bc.pump(seconds)

    def wait(self, pred, timeout, step=0.25):
        end = time.time() + timeout
        while time.time() < end and not bc.STOP.is_set():
            try:
                if pred():
                    return True
            except bc.ClassicError:
                pass
            bc.pump(step)
        try:
            return bool(pred())
        except bc.ClassicError:
            return False

    # ---- trace
    def trace_available(self):
        return self.recorder is not None

    def trace_count(self):
        return len(self.recorder.frames) if self.recorder else 0

    def decode(self):
        return self.recorder.decode() if self.recorder else None

    # ---- device state
    def alias(self):
        return self.bz.get(self.dp, bc.IF_DEVICE, "Alias")

    def connected(self):
        return bool(self.bz.get(self.dp, bc.IF_DEVICE, "Connected"))

    def transport(self):
        return bc.transport_info(self.bz, self.addr)

    def remote_endpoints(self):
        out = []
        for path, ifs in self.bz.device_objects(self.addr).items():
            p = ifs.get(bc.IF_ENDPOINT)
            if p:
                out.append({"path": path, "uuid": str(p.get("UUID", "")), "codec": p.get("Codec"),
                            "capabilities": bytes(p.get("Capabilities", b"")),
                            "delay_reporting": p.get("DelayReporting")})
        return out

    def sdp_text(self):
        if not shutil.which("sdptool"):
            return False, "sdptool is not installed (bluez-deprecated): the SDP record cannot be read"
        rc, txt = bc._run(["sdptool", "-i", "hci%d" % self.hci, "records", self.addr], 45)
        if "Service RecHandle" in txt:
            return True, txt
        return False, "sdptool could not read the DUT's records: %s" % (txt.strip().splitlines() or ["no output"])[-1]

    # ---- actions
    def _call(self, method, uuid=None, timeout=30):
        args = bc.GLib.Variant("(s)", (uuid,)) if uuid else None
        try:
            self.bz.call_loop(self.dp, bc.IF_DEVICE, method, args, int(timeout * 1000))
        except bc.ClassicError as e:
            if "AlreadyConnected" in str(e) or "NotConnected" in str(e):
                return
            raise cr.StationError("%s: %s" % (method, e))

    def connect_a2dp(self, timeout=30):
        if not self.bz.get(self.dp, bc.IF_DEVICE, "Paired"):
            raise cr.StationError("%s is not paired on hci%d - pair it first" % (self.addr, self.hci))
        self._call("ConnectProfile", bc.A2DP_SINK_UUID, timeout)

    def disconnect_a2dp(self, timeout=20):
        self.stop_audio()
        self._call("DisconnectProfile", bc.A2DP_SINK_UUID, timeout)

    def disconnect_link(self, timeout=20):
        self.stop_audio()
        self._call("Disconnect", None, timeout)

    def ensure_sbc(self):
        """Select PipeWire's SBC profile for this DUT (SBC is the codec the A2DP conformance checks are about)."""
        if not self.au.ok:
            raise cr.StationError("no PipeWire user session: A2DP audio cannot be streamed")
        card = bc.wait_for(lambda: self.au.card_for(self.addr), 15)
        if not card:
            raise cr.StationError("the sound server created no audio card for the DUT")
        names = [n for n in (card.get("profiles") or {}) if n.startswith("a2dp-sink")]
        want = "a2dp-sink-sbc" if "a2dp-sink-sbc" in names else next(
            (n for n in names if "sbc" in n and "xq" not in n), None)
        if want is None:
            want = "a2dp-sink" if "a2dp-sink" in names else (names[0] if names else None)
        if want is None:
            raise cr.StationError("the DUT's audio card has no A2DP profile")
        if card.get("active_profile") != want:
            rc, txt = self.au.set_profile(card, want)
            if rc != 0:
                raise cr.StationError("could not select %s: %s" % (want, txt.strip()))
            self.pump(2.0)
        if not bc.wait_for(lambda: self.au.sink_for(self.addr), 15):
            raise cr.StationError("no A2DP sink node appeared for the DUT")
        return want

    def start_audio(self, pcm):
        self.stop_audio()
        sink = self.au.sink_for(self.addr)
        if not sink:
            self.ensure_sbc()
            sink = self.au.sink_for(self.addr)
        if not sink:
            raise cr.StationError("no A2DP sink node for the DUT")
        self.streamer = bc.Streamer(self.au, sink["name"], pcm, 48000, 2, self.latency,
                                    "bluforge-conformance-%d" % os.getpid())
        self.streamer.start()

    def stop_audio(self):
        if self.streamer is not None:
            self.streamer.stop()
            self.streamer = None

    def close(self):
        self.stop_audio()
        if self.recorder:
            self.recorder.stop()

    # ---- AVRCP (avrcp_conf.py)
    def sdp_raw(self):
        """Every attribute of every SDP record (`sdptool records --raw`): the AVRCP checks need Supported Features."""
        if not shutil.which("sdptool"):
            return False, "sdptool is not installed (bluez-deprecated): the SDP records cannot be read"
        t0, silent = time.time(), True
        for _attempt in range(3):            # a DUT can miss one page (it listens only in short windows)
            rc, txt = bc._run(["sdptool", "-i", "hci%d" % self.hci, "records", "--raw", self.addr], 45)
            silent = "Host is down" in txt or "timed out" in txt      # no answer, or a link that went silent
            if not silent or time.time() - t0 > 60:
                break
        if silent:
            return False, "the DUT did not answer (%d attempts): switch it on, bring it closer, and check it is not connected to another device" % (_attempt + 1)
        if "Attribute 0x" in txt:
            return True, txt
        return False, "sdptool could not read the DUT's records: %s" % (txt.strip().splitlines() or ["no output"])[-1]

    def connect_device(self, timeout=30):
        if not self.bz.get(self.dp, bc.IF_DEVICE, "Paired"):
            raise cr.StationError("%s is not paired on hci%d - pair it first" % (self.addr, self.hci))
        self._call("Connect", None, timeout)

    def _avrcp_uuid(self):
        """BlueZ's AVRCP profile to (dis)connect: the controller side if the DUT has a Target record, else the target
        side. Both use the one AVCTP control channel of the link."""
        uuids = [str(u).lower() for u in (self.bz.get(self.dp, bc.IF_DEVICE, "UUIDs") or [])]
        return AVRCP_TG_UUID if any(u.startswith("0000110c") for u in uuids) else AVRCP_CT_UUID

    def avrcp_connected(self):
        return bool(self.bz.get(self.dp, IF_MEDIA_CONTROL, "Connected"))

    def connect_avrcp(self, timeout=20):
        self._call("ConnectProfile", self._avrcp_uuid(), timeout)

    def disconnect_avrcp(self, timeout=15):
        self._call("DisconnectProfile", self._avrcp_uuid(), timeout)

    def avctp_open(self, timeout=10):
        """BluForge's own control channel to the DUT (avctp_raw.py); BlueZ's AVRCP must be released first."""
        import avctp_raw
        try:
            return avctp_raw.connect(self.bz.get(self.bz.adapter, bc.IF_ADAPTER, "Address"), self.addr, timeout)
        except OSError as e:
            raise cr.StationError("control channel (PSM 23): %s" % e)

    def passthrough(self, key):
        """Send one PASS THROUGH press + release through BlueZ (org.bluez.MediaControl1)."""
        method = PASSTHROUGH_METHODS.get(key)
        if method is None:
            raise cr.StationError("BlueZ cannot send %s" % key)
        try:
            self.bz.call(self.dp, IF_MEDIA_CONTROL, method, None, 5000)
        except bc.ClassicError as e:
            raise cr.StationError("MediaControl1.%s: %s" % (method, e))

    def transport_volume(self):
        tp, p = self.bz.transport(self.addr)
        return int(p["Volume"]) if tp and p and p.get("Volume") is not None else None

    def set_volume(self, v):
        tp, _p = self.bz.transport(self.addr)
        if not tp:
            raise cr.StationError("no A2DP transport")
        try:
            self.bz.set(tp, bc.IF_TRANSPORT, "Volume", bc.GLib.Variant("q", int(v)))
        except bc.ClassicError as e:
            raise cr.StationError("set Volume: %s" % e)


IF_MEDIA_CONTROL = "org.bluez.MediaControl1"
AVRCP_TG_UUID = "0000110c-0000-1000-8000-00805f9b34fb"
AVRCP_CT_UUID = "0000110e-0000-1000-8000-00805f9b34fb"
PASSTHROUGH_METHODS = {"PLAY": "Play", "STOP": "Stop", "PAUSE": "Pause", "FORWARD": "Next", "BACKWARD": "Previous",
                       "VOLUME_UP": "VolumeUp", "VOLUME_DOWN": "VolumeDown"}


# ------------------------------------------------------------------------------------------------ operator I/O
def stdin_asker(station, interactive):
    """Return ask_fn(prompt) reading answers from stdin while keeping D-Bus serviced."""
    def ask(prompt):
        if interactive:
            if prompt.get("command"):
                sys.stdout.write("\n    %s\n" % prompt["command"])
            sys.stdout.write("\n[?] %s\n    answer (%s): " % (prompt["text"], " / ".join(prompt["choices"])))
            sys.stdout.flush()
        end = time.time() + prompt["timeout"]
        detect = prompt.get("detect")
        while time.time() < end and not station.stopped():
            try:
                seen = detect() if detect is not None else None
                if seen:
                    return None if seen == dut_control.LOST else cr.Operator.DETECTED
            except (bc.ClassicError, cr.StationError):
                pass                                         # the DUT may be off for a moment: look again
            try:
                r, _, _ = select.select([sys.stdin], [], [], 0.2)
            except (OSError, ValueError):
                return None
            if not r:
                station.pump(0.05)
                continue
            line = sys.stdin.readline()
            if not line:
                return None                                  # stdin closed: nobody can answer any more
            line = line.strip()
            if not line:
                continue
            if line.startswith("{"):
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if msg.get("prompt") == prompt["id"]:
                    ans = msg.get("answer")
                    return ans if ans in prompt["choices"] else None
                continue
            if interactive:
                return line.lower()
        return None
    return ask


def device_config(a):
    """--dut JSON -> validated description of the device under test, or None."""
    try:
        return dut_control.parse(a.dut)
    except ValueError as e:
        bc.die("device: %s" % e)


def make_operator(a, bz, st):
    """Who or what makes the device act: a person (page or terminal), commands over SSH, or nobody."""
    cfg = device_config(a)
    ctl = dut_control.Control(cfg, bz.get(bz.adapter, bc.IF_ADAPTER, "Address"))
    ask = None
    if cfg is None or cfg["control"] in ("person", "console"):
        if a.operator == "gui":
            ask = stdin_asker(st, interactive=False)
        elif a.operator == "tty":
            ask = stdin_asker(st, interactive=sys.stdin.isatty())
    if ctl.mode == "ssh":
        r = dut_control.check(cfg, st.addr)
        if not r["ok"]:
            st.close()
            bc.die("device control over SSH: %s" % r["error"])
        bc.say("+", "device control over SSH: %s (%s)" % (cfg["host"], r["system"]))
        if r.get("warning"):
            bc.say("!", r["warning"])
    return cr.Operator(ask, emit=bc.emit, control=ctl)


def device_meta(op):
    """The device description for the report: how its actions were started, without host or user name."""
    c = op.control
    return {"type": c.cfg["type"], "control": c.mode if op.present else "none", "commands": c.log}


def add_dut_argument(q):
    q.add_argument("--dut", default=None, metavar="JSON",
                   help='the device under test: {"type": "product|board", "control": "person|ssh|console|none", "host": ..., "user": ..., '
                        '"port": ..., "adapter": "hci0", "commands": {"next": "..."}} (see dut_control.py)')


def parse_declared(items, ics_path=None):
    """--declare key=yes|no ... and/or an --ics JSON file -> dict for the DUT profile's 'declared' section."""
    keys = ("dut_can_connect", "dut_can_disconnect", "listener", "mono")
    out = {}
    if ics_path:
        with open(ics_path) as f:
            doc = json.load(f)
        if not isinstance(doc, dict):
            raise ValueError("--ics file must be a JSON object")
        for k, v in (doc.get("declared") or doc).items():
            if k in keys and (v is None or isinstance(v, bool)):
                out[k] = v
    for it in items or []:
        k, _, v = it.partition("=")
        if k not in keys or v.lower() not in ("yes", "no", "true", "false"):
            raise ValueError("--declare expects one of %s = yes|no" % ", ".join(keys))
        out[k] = v.lower() in ("yes", "true")
    return out


# ------------------------------------------------------------------------------------------------ job
def job_conformance(a, bz):
    addr = bc.norm_addr(a.addr)
    procs = [p.strip() for p in a.procedures.split(",") if p.strip()] if a.procedures else None
    bad = sorted(set(procs or []) - set(cr.ORDER))
    if bad:                                   # refuse before touching the radio
        bc.die("unknown procedure(s): %s (valid: %s)" % (", ".join(bad), ", ".join(cr.ORDER)))
    try:
        declared = parse_declared(a.declare, a.ics)
    except (OSError, ValueError) as e:
        bc.die("DUT profile: %s" % e)
    device_config(a)
    bc.ensure_powered(bz)
    bc.ensure_device(bz, addr, a.scan)
    dp = bz.dev_path(addr)
    if not bz.get(dp, bc.IF_DEVICE, "Paired"):
        bc.die("%s is not paired on hci%d - pair it first" % (addr, bz.hci))
    titles = conf_ts_import.load()
    if titles:
        n_t, n_a = cat.merge_imported(titles)
        bc.say("*", "test-suite titles: %d matched, %d extra Sink-side IDs listed" % (n_t, n_a))
    if a.overrides:
        try:
            n = cat.load_overrides(a.overrides)
        except (OSError, ValueError) as e:
            bc.die("mapping overrides: %s" % e)
        bc.say("*", "mapping overrides applied: %d" % n)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    t_start = time.time()
    st = Station(bz, addr, a.audio_user, use_trace=not a.no_trace, latency_ms=a.latency)
    if st.trace_error:
        bc.say("!", st.trace_error)
    op = make_operator(a, bz, st)
    bc.say("*", "conformance run on %s via hci%d: %s; operator: %s" % (
        addr, bz.hci, ", ".join(procs) if procs else "all procedures", a.operator))
    try:
        result = cr.run(st, op, procs, declared, say=bc.say, emit=bc.emit, level=a.level)
    finally:
        st.close()
    t_end = time.time()
    meta = {"stamp": stamp, "addr": addr, "hci": bz.hci, "host": socket.gethostname(), "kernel": os.uname().release,
            "started": datetime.datetime.fromtimestamp(t_start, datetime.timezone.utc).isoformat(timespec="seconds"),
            "finished": datetime.datetime.fromtimestamp(t_end, datetime.timezone.utc).isoformat(timespec="seconds"),
            "duration_s": round(t_end - t_start, 1), "operator": a.operator, "device": device_meta(op), "procedures_selected": procs,
            "ts_documents": conf_ts_import.load_meta(), "overrides": a.overrides,
            "trace": {"notes": ([st.trace_error] if st.trace_error else [])
                      + (st.recorder.integrity()["notes"] if st.recorder else [])}}
    report = conf_report.build(result, meta)
    try:
        folder, summary = conf_report.save(report, bc.LOG_DIR, st.recorder)
        bc.say("*", "report: %s" % os.path.join(folder, "report.html"))
    except OSError as e:
        bc.say("!", "could not save the report (%s)" % e)
        summary = {"test": "conformance", "addr": addr, "pass": False, "fail_reasons": ["report not saved: %s" % e]}
    summary["verdicts"] = report["counts"]["testcases"]
    bc.emit(m="summary", **summary)
    c = report["counts"]["testcases"]
    bc.say("+" if summary.get("pass") else "x", "RESULT: %s" % ", ".join("%s %d" % (k, v) for k, v in sorted(c.items())))
    return 0 if summary.get("pass") else 2


def add_parser(sub_fn):
    """Register the `conformance` sub-command on bluforge_classic's parser (addr_parser style factory)."""
    q = sub_fn("conformance", "A2DP Sink / AVDTP conformance run (BluForge procedures linked to SIG test cases)")
    q.add_argument("--procedures", default="", help="comma list (default: all): " + ", ".join(cr.ORDER))
    q.add_argument("--operator", choices=["none", "tty", "gui"], default="none",
                   help="who answers prompts for the assisted procedures")
    q.add_argument("--declare", action="append", default=[], metavar="KEY=yes|no",
                   help="DUT profile facts: dut_can_connect, dut_can_disconnect, listener, mono")
    q.add_argument("--ics", default=None, help="DUT profile JSON file ({\"declared\": {...}})")
    q.add_argument("--overrides", default=None, help="reviewer mapping file (see conf_catalog.load_overrides)")
    q.add_argument("--no-trace", action="store_true", help="do not record the HCI trace (weaker evidence)")
    q.add_argument("--latency", type=int, default=100, help="stream latency ms")
    q.add_argument("--level", type=int, default=100, choices=range(1, 101), metavar="1-100", help="loudness of the test tone, %%")
    add_dut_argument(q)
    q.add_argument("--scan", type=int, default=20)
    return q


# ------------------------------------------------------------------------------------------------ AVRCP job
def job_avrcp_conformance(a, bz):
    """AVRCP profile validation (avrcp_conf.py): same flow, operator prompts and report as the A2DP run."""
    import avrcp_conf as av
    addr = bc.norm_addr(a.addr)
    procs = [p.strip() for p in a.procedures.split(",") if p.strip()] if a.procedures else None
    bad = sorted(set(procs or []) - set(av.ORDER))
    if bad:
        bc.die("unknown procedure(s): %s (valid: %s)" % (", ".join(bad), ", ".join(av.ORDER)))
    declared = {}
    for it in a.declare or []:
        k, _, v = it.partition("=")
        if k not in ("dut_can_connect", "dut_can_disconnect") or v.lower() not in ("yes", "no", "true", "false"):
            bc.die("--declare expects dut_can_connect or dut_can_disconnect = yes|no")
        declared[k] = v.lower() in ("yes", "true")
    device_config(a)
    bc.ensure_powered(bz)
    bc.ensure_device(bz, addr, a.scan)
    if not bz.get(bz.dev_path(addr), bc.IF_DEVICE, "Paired"):
        bc.die("%s is not paired on hci%d - pair it first" % (addr, bz.hci))
    titles = conf_ts_import.load()
    if titles:
        n, _ = av.merge_imported(titles)
        bc.say("*", "test-suite titles: %d AVRCP test cases matched" % n)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    t_start = time.time()
    st = Station(bz, addr, a.audio_user, use_trace=not a.no_trace)
    if st.trace_error:
        bc.say("!", st.trace_error)
    op = make_operator(a, bz, st)
    bc.say("*", "AVRCP validation on %s via hci%d: %s; operator: %s" % (
        addr, bz.hci, ", ".join(procs) if procs else "all procedures", a.operator))
    try:
        result = av.run(st, op, procs, declared, say=bc.say, emit=bc.emit)
    finally:
        st.close()
    t_end = time.time()
    meta = {"stamp": stamp, "addr": addr, "hci": bz.hci, "host": socket.gethostname(), "kernel": os.uname().release,
            "started": datetime.datetime.fromtimestamp(t_start, datetime.timezone.utc).isoformat(timespec="seconds"),
            "finished": datetime.datetime.fromtimestamp(t_end, datetime.timezone.utc).isoformat(timespec="seconds"),
            "duration_s": round(t_end - t_start, 1), "operator": a.operator, "device": device_meta(op), "procedures_selected": procs,
            "ts_documents": conf_ts_import.load_meta(),
            "trace": {"notes": ([st.trace_error] if st.trace_error else [])
                      + (st.recorder.integrity()["notes"] if st.recorder else [])}}
    report = conf_report.build(result, meta, "avrcp")
    try:
        folder, summary = conf_report.save(report, bc.LOG_DIR, st.recorder)
        bc.say("*", "report: %s" % os.path.join(folder, "report.html"))
    except OSError as e:
        bc.say("!", "could not save the report (%s)" % e)
        summary = {"test": "avrcp-conformance", "addr": addr, "pass": False, "fail_reasons": ["report not saved: %s" % e]}
    summary["verdicts"] = report["counts"]["testcases"]
    bc.emit(m="summary", **summary)
    c = report["counts"]["testcases"]
    bc.say("+" if summary.get("pass") else "x", "RESULT: %s" % ", ".join("%s %d" % (k, v) for k, v in sorted(c.items())))
    return 0 if summary.get("pass") else 2


def add_avrcp_parser(sub_fn):
    import avrcp_conf as av
    q = sub_fn("avrcp-conformance", "AVRCP profile validation (BluForge procedures linked to SIG AVRCP test cases)")
    q.add_argument("--procedures", default="", help="comma list (default: all): " + ", ".join(av.ORDER))
    q.add_argument("--operator", choices=["none", "tty", "gui"], default="none",
                   help="who answers prompts for the assisted procedures")
    q.add_argument("--declare", action="append", default=[], metavar="KEY=yes|no",
                   help="DUT profile facts: dut_can_connect, dut_can_disconnect")
    q.add_argument("--no-trace", action="store_true", help="do not record the HCI trace (most checks need it)")
    add_dut_argument(q)
    q.add_argument("--scan", type=int, default=20)
    return q


# ------------------------------------------------------------------------------------------------ HFP station
HFP_HF_UUID = "0000111e-0000-1000-8000-00805f9b34fb"
HFP_AG_UUID = "0000111f-0000-1000-8000-00805f9b34fb"
AG_PROFILE_PATH = "/org/bluforge/hfp_ag"
PROFILE_XML = """<node><interface name='org.bluez.Profile1'>
<method name='Release'/>
<method name='NewConnection'><arg type='o' direction='in'/><arg type='h' direction='in'/><arg type='a{sv}' direction='in'/></method>
<method name='RequestDisconnection'><arg type='o' direction='in'/></method></interface></node>"""
# AG SupportedFeatures in its SDP record: three-way calling (bit 0), wide band speech (5), super wide band speech (8)
AG_SDP_FEATURES = 0x0121


SOL_BLUETOOTH = 274
BT_PKT_STATUS = 16            # setsockopt: deliver the controller's packet status flag with each received SCO packet
BT_SCM_PKT_STATUS = 0x03      # its control message type


class HfpStation(Station):
    """The tester for hfp_conf.py: BluForge's own RFCOMM channel to the DUT (it is the Audio Gateway), the kernel's SCO
    socket for the voice link, and the SCO watcher for the link parameters. The HCI trace runs as for AVRCP."""

    def __init__(self, bz, addr, use_trace=True):
        super().__init__(bz, addr, None, use_trace)
        import sco_watch
        self.local = bz.get(bz.adapter, bc.IF_ADAPTER, "Address")
        self.watch = sco_watch.ScoWatch(self.hci).start()
        self._incoming = []
        self._reg = None

    def close(self):
        self.ag_listen_stop()
        try:
            self.watch.stop()
        except Exception:
            pass
        super().close()

    # ---- RFCOMM (the service level connection)
    def hfp_release_system(self):
        """If the system's HFP Audio Gateway (PipeWire / oFono through BlueZ) holds the DUT's Hands-Free service, release
        it: the DUT accepts one service level connection at a time."""
        try:
            self._call("DisconnectProfile", HFP_HF_UUID, 10)
        except cr.StationError:
            pass
        self.pump(0.5)

    def rfcomm_connect(self, channel, timeout=15):
        s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
        try:
            s.bind((self.local, 0))
            s.settimeout(timeout)
            s.connect((self.addr, channel))
        except OSError:
            s.close()
            raise
        return s

    # ---- RFCOMM from the DUT: BluForge's own Audio Gateway record (org.bluez.ProfileManager1)
    def _profile_method(self, conn, sender, path, iface, method, params, inv):
        if method == "NewConnection":
            try:
                idx = params.unpack()[1]
                fd = inv.get_message().get_unix_fd_list().get(idx)
                self._incoming.append(socket.socket(fileno=fd))
            except Exception as e:                  # noqa: BLE001 - reported as no connection
                bc.say("!", "HFP AG NewConnection: %s" % e)
        inv.return_value(None)

    def ag_listen_start(self):
        if self._reg is not None:
            return
        info = bc.Gio.DBusNodeInfo.new_for_xml(PROFILE_XML).interfaces[0]
        reg = self.bz.conn.register_object(AG_PROFILE_PATH, info, self._profile_method, None, None)
        opts = {"Name": bc.GLib.Variant("s", "BluForge Audio Gateway"), "Role": bc.GLib.Variant("s", "server"),
                "Features": bc.GLib.Variant("q", AG_SDP_FEATURES), "AutoConnect": bc.GLib.Variant("b", False),
                "RequireAuthentication": bc.GLib.Variant("b", True)}
        try:
            self.bz.call("/org/bluez", "org.bluez.ProfileManager1", "RegisterProfile",
                         bc.GLib.Variant("(osa{sv})", (AG_PROFILE_PATH, HFP_AG_UUID, opts)))
        except bc.ClassicError as e:
            self.bz.conn.unregister_object(reg)
            if "AlreadyExists" in str(e) or "Already" in str(e):
                raise cr.StationError("the unit's sound server (PipeWire or oFono) already offers the Hands-Free Audio "
                                      "Gateway, so BluForge cannot offer its own for the device to connect to")
            raise cr.StationError("could not offer an Audio Gateway service: %s" % e)
        self._reg = reg

    def ag_accept(self, timeout):
        end = time.time() + timeout
        while not self._incoming and time.time() < end and not bc.STOP.is_set():
            bc.pump(0.2)
        return self._incoming.pop(0) if self._incoming else None

    def ag_listen_stop(self):
        if self._reg is None:
            return
        try:
            self.bz.call("/org/bluez", "org.bluez.ProfileManager1", "UnregisterProfile",
                         bc.GLib.Variant("(o)", (AG_PROFILE_PATH,)))
        except bc.ClassicError:
            pass
        self.bz.conn.unregister_object(self._reg)
        self._reg = None
        for s in self._incoming:
            s.close()
        self._incoming = []

    # ---- voice link
    def sco_open(self, codec, timeout=10):
        """codec "CVSD", "mSBC" or "LC3-SWB" -> (socket, set-up ms, MTU). Wide band codecs use transparent air coding."""
        sco = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_SCO)
        try:
            if codec != "CVSD":
                sco.setsockopt(bc.SOL_BLUETOOTH, bc.BT_VOICE, struct.pack("H", bc.BT_VOICE_TRANSPARENT))
            sco.bind(self.local.encode())
            sco.settimeout(timeout)
            t = time.time()
            sco.connect(self.addr.encode())
            ms = round((time.time() - t) * 1000)
        except OSError:
            sco.close()
            raise
        try:
            mtu = struct.unpack("H", sco.getsockopt(17, 1, 2))[0] or 48
        except OSError:
            mtu = 48
        return sco, ms, mtu

    def sco_info(self, t0):
        self.pump(0.3)
        recs = [r for r in self.watch.records if r["t"] >= t0 - 0.05]
        req = [r for r in recs if "cmd" in r]
        done = [r for r in recs if r.get("event") == "complete"]
        return {"requested": req[-1] if req else None, "result": done[-1] if done else None, "error": self.watch.error}

    RELEASE_WAIT_S = 5.0                     # on a weak link the release is repeated on the air: 2.2 s seen with a real headset

    def sco_released(self, t1):
        if self.watch.error:
            return True                      # no HCI events to look at: the socket close is all we know
        done = [r for r in self.watch.records if r.get("event") == "complete" and r["status"] == 0]
        h = done[-1]["handle"] if done else None
        end = time.time() + self.RELEASE_WAIT_S
        while True:
            self.pump(0.5)
            if any(r.get("event") == "disconnect" and r["t"] >= t1 - 0.05 and (h is None or r["handle"] == h)
                   for r in self.watch.records):
                return True
            if time.time() >= end or bc.STOP.is_set():
                return False

    def signal(self):
        """Received signal of the device: dB from the radio's ideal range (0 = inside it, not dBm), or None."""
        v = [x for x in (bc.link_stats(self.hci, self.addr)["rssi"] for _ in range(3)) if x is not None]
        return sorted(v)[len(v) // 2] if v else None

    def sco_close(self, sco):
        try:
            sco.close()
        except OSError:
            pass

    def sco_exchange(self, sco, codec, seconds, service=None, stream=None, cap=None):
        """Send the test tone for `seconds` (none for LC3-SWB) and read what the HF sends back. With `stream`, those bytes are
        sent once instead of the tone. With `cap` (a dict), the received bytes and the time of every packet are kept in it
        for hfp_voice.py: rx, rx_marks and tx_marks [(bytes so far, time)], flags [(first byte, end byte, packet status)]."""
        import hfp_audio
        rate = hfp_audio.BYTES_PER_S.get(codec, 8000)
        once = stream is not None
        if not once and codec in ("CVSD", "mSBC"):
            try:
                stream = bc.hfp_stream_bytes(codec, 10)
            except RuntimeError as e:
                bc.say("!", str(e))
        chunk = hfp_audio.H2_FRAME if codec != "CVSD" else 48
        period = chunk / float(rate)
        meter = hfp_audio.RmsMeter()
        rx_buf = bytearray()
        tx = rx = pos = 0
        first = last = None
        gaps = []                                # pauses between received packets once audio flows (seconds)
        pk = {"total": 0, "empty": 0}            # packets received; empty = all zero bytes (no audio in it)
        pst = None                               # the radio's own status of each received packet, where it reports it
        flowing = False
        try:
            sco.setsockopt(SOL_BLUETOOTH, BT_PKT_STATUS, 1)
            pst = {"ok": 0, "possibly_invalid": 0, "no_data": 0, "partially_lost": 0}
        except OSError:
            pass
        if cap is not None:
            cap.update(rx=bytearray(), rx_marks=[], tx_marks=[], flags=[])
        sco.setblocking(False)
        if cap is not None:
            try:                                 # audio that waited in the socket would carry a wrong time
                while sco.recv(1024):
                    pass
            except OSError:
                pass
        t0 = nxt = time.time()
        while time.time() - t0 < seconds and not bc.STOP.is_set():
            now = time.time()
            # with cap, one packet goes out for each one that came in: the radio's own clock paces the sending, so nothing
            # queues up in the radio and the delay measured from these times is not BluForge's own backlog
            if stream and (now >= nxt if cap is None or not cap["rx"] else tx < len(cap["rx"])):
                try:
                    if cap is not None:
                        cap["tx_marks"].append((tx, now))
                    tx += sco.send(stream[pos:pos + chunk].ljust(chunk, b"\0") if once else (stream + stream)[pos:pos + chunk])
                except BlockingIOError:
                    pass
                except OSError:
                    break
                pos = pos + chunk if once else (pos + chunk) % len(stream)
                nxt += period
            try:
                flag = 0
                if pst is not None:
                    got, anc, _fl, _ad = sco.recvmsg(1024, 64)
                    for lvl, typ, dat in anc:
                        if lvl == SOL_BLUETOOTH and typ == BT_SCM_PKT_STATUS and dat:
                            flag = dat[0] & 3
                            if flag == 0 and any(got):
                                flowing = True        # counted from the first good packet with audio: the HF's start-up is not loss
                            if flowing:
                                pst[("ok", "possibly_invalid", "no_data", "partially_lost")[flag]] += 1
                else:
                    got = sco.recv(1024)
                rx += len(got)
                tr = time.time()
                if cap is not None and got:
                    cap["flags"].append((len(cap["rx"]), len(cap["rx"]) + len(got), flag))
                    cap["rx"] += got
                    cap["rx_marks"].append((len(cap["rx"]), tr))
                if got:
                    pk["total"] += 1
                    pk["empty"] += not any(got)
                    if last is not None:
                        gaps.append(tr - last)
                    else:
                        first = tr
                    last = tr
                if codec == "CVSD":
                    if 0 < len(got) <= 96 and len(got) % 2 == 0 and len(got) != chunk:
                        chunk, period = len(got), len(got) / float(rate)
                    meter.add(got)
                elif len(rx_buf) < 1 << 20:
                    rx_buf += got
            except BlockingIOError:
                pass
            except OSError:
                break
            if service:
                try:
                    service()
                except Exception:              # the procedure notices a lost control link itself
                    pass
            time.sleep(0.0005)
        out = {"tx_bytes": tx, "rx_bytes": rx, "tx_pct": round(100.0 * tx / (rate * seconds), 1) if stream else None,
               "seconds": seconds, "packets": pk,
               "packet_status": pst if pst and sum(pst.values()) else None}
        out.update(hfp_audio.gap_stats(gaps, first - t0 if first is not None else None))
        if codec == "CVSD":
            out["rms_dbfs"] = meter.dbfs()
        elif codec == "mSBC":
            out["msbc_frames_ok"], out["msbc_junk"] = hfp_audio.parse_h2(bytes(rx_buf))
            out["msbc"] = hfp_audio.h2_stats(bytes(rx_buf))
        return out


# ------------------------------------------------------------------------------------------------ HFP job
def job_hfp_conformance(a, bz):
    """HFP profile validation (hfp_conf.py): same flow, operator prompts and report as the AVRCP run."""
    import hfp_conf as hf
    addr = bc.norm_addr(a.addr)
    procs = [p.strip() for p in a.procedures.split(",") if p.strip()] if a.procedures else None
    bad = sorted(set(procs or []) - set(hf.ORDER))
    if bad:
        bc.die("unknown procedure(s): %s (valid: %s)" % (", ".join(bad), ", ".join(hf.ORDER)))
    declared = {}
    for it in a.declare or []:
        k, _, v = it.partition("=")
        if k not in ("dut_can_connect", "dut_can_disconnect") or v.lower() not in ("yes", "no", "true", "false"):
            bc.die("--declare expects dut_can_connect or dut_can_disconnect = yes|no")
        declared[k] = v.lower() in ("yes", "true")
    device_config(a)
    bc.ensure_powered(bz)
    bc.ensure_device(bz, addr, a.scan)
    if not bz.get(bz.dev_path(addr), bc.IF_DEVICE, "Paired"):
        bc.die("%s is not paired on hci%d - pair it first" % (addr, bz.hci))
    stamp = time.strftime("%Y%m%d-%H%M%S")
    t_start = time.time()
    st = HfpStation(bz, addr, use_trace=not a.no_trace)
    if st.trace_error:
        bc.say("!", st.trace_error)
    if st.watch.error:
        bc.say("!", "voice link parameters will not be shown: %s" % st.watch.error)
    op = make_operator(a, bz, st)
    bc.say("*", "HFP validation on %s via hci%d: %s; operator: %s" % (
        addr, bz.hci, ", ".join(procs) if procs else "all procedures", a.operator))
    try:
        result = hf.run(st, op, procs, declared, say=bc.say, emit=bc.emit)
    finally:
        st.close()
    t_end = time.time()
    meta = {"stamp": stamp, "addr": addr, "hci": bz.hci, "host": socket.gethostname(), "kernel": os.uname().release,
            "started": datetime.datetime.fromtimestamp(t_start, datetime.timezone.utc).isoformat(timespec="seconds"),
            "finished": datetime.datetime.fromtimestamp(t_end, datetime.timezone.utc).isoformat(timespec="seconds"),
            "duration_s": round(t_end - t_start, 1), "operator": a.operator, "device": device_meta(op), "procedures_selected": procs,
            "ts_documents": conf_ts_import.load_meta(),
            "trace": {"notes": ([st.trace_error] if st.trace_error else [])
                      + (st.recorder.integrity()["notes"] if st.recorder else [])}}
    report = conf_report.build(result, meta, "hfp")
    try:
        folder, summary = conf_report.save(report, bc.LOG_DIR, st.recorder)
        bc.say("*", "report: %s" % os.path.join(folder, "report.html"))
    except OSError as e:
        bc.say("!", "could not save the report (%s)" % e)
        summary = {"test": "hfp-conformance", "addr": addr, "pass": False, "fail_reasons": ["report not saved: %s" % e]}
    summary["verdicts"] = report["counts"]["testcases"]
    bc.emit(m="summary", **summary)
    c = report["counts"]["testcases"]
    bc.say("+" if summary.get("pass") else "x", "RESULT: %s" % ", ".join("%s %d" % (k, v) for k, v in sorted(c.items())))
    return 0 if summary.get("pass") else 2


def add_hfp_parser(sub_fn):
    import hfp_conf as hf
    q = sub_fn("hfp-conformance", "HFP profile validation (BluForge as Audio Gateway; procedures linked to SIG HFP test cases)")
    q.add_argument("--procedures", default="", help="comma list (default: all): " + ", ".join(hf.ORDER))
    q.add_argument("--operator", choices=["none", "tty", "gui"], default="none",
                   help="who answers prompts for the assisted procedures")
    q.add_argument("--declare", action="append", default=[], metavar="KEY=yes|no",
                   help="DUT profile facts: dut_can_connect, dut_can_disconnect")
    q.add_argument("--no-trace", action="store_true", help="do not record the HCI trace")
    add_dut_argument(q)
    q.add_argument("--scan", type=int, default=20)
    return q
