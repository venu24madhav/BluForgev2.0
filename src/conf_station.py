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
import sys
import time

import bluforge_classic as bc
import conf_catalog as cat
import conf_report
import conf_runner as cr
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
        rc, txt = bc._run(["sdptool", "-i", "hci%d" % self.hci, "records", "--raw", self.addr], 45)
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
            sys.stdout.write("\n[?] %s\n    answer (%s): " % (prompt["text"], " / ".join(prompt["choices"])))
            sys.stdout.flush()
        end = time.time() + prompt["timeout"]
        while time.time() < end and not station.stopped():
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
                    return msg.get("answer")
                continue
            if interactive:
                return line.lower()
        return None
    return ask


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
    ask = None
    if a.operator == "gui":
        ask = stdin_asker(st, interactive=False)
    elif a.operator == "tty":
        ask = stdin_asker(st, interactive=sys.stdin.isatty())
    op = cr.Operator(ask, emit=bc.emit)
    bc.say("*", "conformance run on %s via hci%d: %s; operator: %s" % (
        addr, bz.hci, ", ".join(procs) if procs else "all procedures", a.operator))
    try:
        result = cr.run(st, op, procs, declared, say=bc.say, emit=bc.emit)
    finally:
        st.close()
    t_end = time.time()
    meta = {"stamp": stamp, "addr": addr, "hci": bz.hci, "host": socket.gethostname(), "kernel": os.uname().release,
            "started": datetime.datetime.fromtimestamp(t_start, datetime.timezone.utc).isoformat(timespec="seconds"),
            "finished": datetime.datetime.fromtimestamp(t_end, datetime.timezone.utc).isoformat(timespec="seconds"),
            "duration_s": round(t_end - t_start, 1), "operator": a.operator, "procedures_selected": procs,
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
    ask = None
    if a.operator == "gui":
        ask = stdin_asker(st, interactive=False)
    elif a.operator == "tty":
        ask = stdin_asker(st, interactive=sys.stdin.isatty())
    op = cr.Operator(ask, emit=bc.emit)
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
            "duration_s": round(t_end - t_start, 1), "operator": a.operator, "procedures_selected": procs,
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
    q.add_argument("--scan", type=int, default=20)
    return q
