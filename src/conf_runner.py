#!/usr/bin/env python3
"""
conf_runner.py - A2DP Sink / AVDTP conformance runner (BluForge's own procedures, linked to SIG test-case IDs).

The runner is hardware-independent: every Bluetooth or audio action goes through a *station* object (conf_station.py
on a real unit, a scripted fake in the unit tests). It

  1. builds a DUT profile - BluForge's equivalent of the SIG's ICS: what the DUT supports, discovered from SDP, from
     the AVDTP capabilities it reports, and from what the operator declares (--ics file / GUI fields);
  2. runs the selected procedures (conf_catalog.PROCEDURES) in a fixed order, each producing checks;
  3. turns checks into verdicts: PASS, FAIL, INCONCLUSIVE, NOT APPLICABLE, NOT RUN, ERROR;
  4. maps procedure verdicts onto every SIG test-case ID of the catalogue (signal-specific for 'derived' links).

Verdict rules (deliberately strict):
  * a check is True (met), False (not met) or None (could not be determined - e.g. no trace evidence);
  * a procedure FAILS if any check is False, is INCONCLUSIVE if any check is None, PASSES only if every check is True;
  * a procedure whose precondition is not met is NOT APPLICABLE (DUT profile says the feature is absent) or NOT RUN
    (it needs an operator and none is present, or it was not selected); a tool problem is ERROR, never FAIL.
Checks about BluForge's own behaviour are never counted against the DUT.
"""
import array
import math
import time

import conf_catalog as cat
import conf_sbc as sbc
import conf_sdp
import conf_trace as tr
import dut_control

PASS, FAIL, INCONC, NA, NOT_RUN, ERROR = "PASS", "FAIL", "INCONCLUSIVE", "NOT APPLICABLE", "NOT RUN", "ERROR"
ORDER = ["sdp_record", "avdtp_tester_setup", "sbc_capabilities", "negotiated_config", "delay_reporting",
         "avdtp_tester_start_suspend", "media_transport", "audio_listening", "avdtp_tester_release",
         "dut_initiated_setup", "dut_initiated_release"]
assert set(ORDER) == set(cat.PROCEDURES)

MIN_MEDIA_PKT_RATE = 10.0          # media packets/s the tester must manage to send while a stream is started
SUSPEND_WAIT_S = 25                # PipeWire releases an idle transport after ~5 s; BlueZ then suspends


class StationError(Exception):
    """A Bluetooth/audio action of the tester failed (reported as ERROR, never as a DUT failure)."""


class Skip(Exception):
    def __init__(self, verdict, reason):
        super().__init__(reason)
        self.verdict, self.reason = verdict, reason


# --------------------------------------------------------------------------------------------- audio test signals
def tone_pcm(seconds, left=True, right=True, freq=440.0, rate=48000, level=100):
    """s16le stereo PCM: a sine on the selected channels (silence on the others); level 100 % = -12 dBFS."""
    n = int(rate * seconds)
    amp = 0.25 * 32767 * level / 100.0
    w = 2 * math.pi * freq / rate
    a = array.array("h", bytes(4 * n))
    for i in range(n):
        v = int(amp * math.sin(w * i))
        a[2 * i] = v if left else 0
        a[2 * i + 1] = v if right else 0
    if array.array("h", [1]).tobytes() != b"\x01\x00":
        a.byteswap()
    return a.tobytes()


# --------------------------------------------------------------------------------------------- operator
class Operator:
    """Asks the person at the bench. `ask_fn(prompt) -> answer or None` does the actual I/O (stdin JSON lines from the
    GUI, an interactive terminal, or nothing). Mode "none" answers every prompt with None (not answered)."""

    def __init__(self, ask_fn=None, emit=None, control=None):
        """control: dut_control.Control, how the device's own actions are started (default: by a person at its buttons)."""
        self.control = control or dut_control.Control(None, "")
        self.ask_fn = None if self.control.mode == "ssh" else ask_fn
        self.emit = emit or (lambda **k: None)
        self.n = 0
        self.log = []

    @property
    def person(self):
        """Somebody answers questions."""
        return self.ask_fn is not None

    @property
    def present(self):
        """The device can be made to act: by a person, or by commands over SSH."""
        return self.person or self.control.mode == "ssh"

    @property
    def listener(self):
        """Somebody is there and the device has a speaker to listen to."""
        return self.person and not self.control.board

    DETECTED = "detected"

    def ask(self, text, choices, timeout=180, detect=None, **info):
        """detect: optional function; when it returns True the prompt closes by itself with the answer DETECTED, so the
        person only acts on the device. info: extra fields for the screen (title, hint, labels, step, steps, plan ...)."""
        self.n += 1
        pid = "p%d" % self.n
        prompt = dict(info, id=pid, text=text, choices=list(choices), timeout=timeout, auto=detect is not None,
                      ends_at=round(time.time() + timeout, 1))
        self.emit(m="prompt", **prompt)
        ans = self.ask_fn(dict(prompt, detect=detect)) if self.ask_fn else None
        if ans is not None and ans not in choices and not (detect is not None and ans == self.DETECTED):
            ans = None
        self.emit(m="prompt_done", id=pid, answer=ans)
        self.log.append({"id": pid, "text": text, "answer": ans})
        return ans

    def note(self, text):
        """A short message on the prompt that is open now (for example: another button than the one asked for)."""
        self.emit(m="prompt_note", id="p%d" % self.n, text=text)


# --------------------------------------------------------------------------------------------- run context
class Ctx:
    def __init__(self, station, operator, profile, say, emit):
        self.st = station
        self.op = operator
        self.profile = profile
        self.say = say
        self.emit = emit
        self.windows = {}
        self._dec = None
        self._dec_at = None
        self.selected = []                 # procedures of this run (the step list at the device is made from them)
        self.level = 100                   # loudness of the test tones, % of the normal level
        self.operator_ready = None         # None: not asked yet; True: a person is at the DUT; or the reason nobody is
        self.plan, self.plan_done = [], []

    # ---- actions of the device under test: by hand, by a command shown on the page, or by a command over SSH
    def steps(self):
        """The labels of the steps at the device, in order (each profile has its own)."""
        return []

    def need_operator(self, what):
        """Make sure the device can be made to act. A person is asked once, with the whole list of steps."""
        if not self.op.present:
            raise Skip(NOT_RUN, "needs an operator %s" % what)
        if self.op.control.mode == "ssh":
            return
        if self.operator_ready is None:
            self.plan = self.steps()
            console = self.op.control.mode == "console"
            ans = self.op.ask("Open a terminal on the device and keep this page in view. BluForge shows one command at a time and "
                              "moves on by itself when it sees the action." if console else
                              "Go to the device and keep this page in view. BluForge shows one short step at a time and moves on "
                              "by itself when it sees the action.", ["start", "skip"], timeout=300,
                              title="%d short step%s at the device" % (len(self.plan), "" if len(self.plan) == 1 else "s"),
                              plan=self.plan, done=[], device=self.profile.get("name"),
                              hint="The device must be switched on, within about 1 m, and not connected to a phone.",
                              labels={"start": "I am at the device's terminal - start" if console else "I am at the device - start",
                                      "skip": "Skip these steps"})
            self.operator_ready = True if ans == "start" else "skipped by the operator" if ans == "skip" else "no operator responded"
        if self.operator_ready is not True:
            raise Skip(NOT_RUN, self.operator_ready)

    def step(self, label, text, choices, detect, timeout, hint="", labels=None, **info):
        n = self.plan.index(label) + 1 if label in self.plan else len(self.plan_done) + 1
        ans = self.op.ask(text, choices, timeout=timeout, detect=detect, title=label, hint=hint, labels=labels or {},
                          step=n, steps=max(len(self.plan), n), plan=self.plan, done=list(self.plan_done),
                          device=self.profile.get("name"), **info)
        self.plan_done = [d for d in self.plan_done if d[0] != label]
        self.plan_done.append([label, "ok" if ans == Operator.DETECTED or ans == "yes" else "other"])
        return ans

    def act(self, action, label, text, choices, detect, timeout, hint="", labels=None):
        """One action of the device. `detect` looks at the Bluetooth traffic and decides, whoever starts the action.
        -> DETECTED, one of `choices`, or None (nothing seen). Raises Skip(NOT_RUN) when the action could not be started."""
        c = self.op.control
        if c.mode == "ssh":
            if not c.command(action):
                raise Skip(NOT_RUN, "no command is set for '%s' on the device" % dut_control.ACTIONS[action])
            self.say("*", "device command: %s" % dut_control.ACTIONS[action])
            seen, err = dut_control.wait_action(c.start(action), detect, self.st.now, self.st.pump, self.st.stopped)
            self.op.log.append({"id": "ssh", "text": "%s: %s" % (dut_control.ACTIONS[action], c.command(action)),
                                "answer": "seen on Bluetooth" if seen else err or "nothing seen on Bluetooth"})
            if err:
                self.say("!", err)
                raise Skip(NOT_RUN, "'%s' could not be started: %s" % (dut_control.ACTIONS[action], err))
            return Operator.DETECTED if seen else None
        if c.mode == "console":
            cmd = c.command(action)
            names = {"nothing happened": "I ran it, nothing happened", "no such button": "Not supported by the device",
                     "cannot": "Not supported by the device"}
            return self.step(label, "Run this command on the device." if cmd else
                             "On the device, use its own software to: %s." % dut_control.ACTIONS[action].lower(),
                             choices, detect, timeout, labels={k: names.get(k, k) for k in choices}, command=cmd)
        return self.step(label, text, choices, detect, timeout, hint, labels)

    def step_name(self, by_hand, by_command):
        return by_command if self.op.control.mode in ("ssh", "console") else by_hand

    def released_by_dut(self, t0, channels):
        """The DUT closed the profile's channel, or the link ended for any reason but this unit's own release (0x16)."""
        dec = self.decode()
        hs = set(dec.handles_of(self.st.addr))
        return any(c["closed_t"] and c["closed_t"] >= t0 and c["closed_by"] == "dut" for c in channels(dec)) or \
            any(d["t"] >= t0 and d["handle"] in hs and d["reason"] != 0x16 for d in dec.disconnects)

    def decode(self):
        """Decoder over the WHOLE capture so far (channel state needs the history), or None without a trace."""
        if not self.st.trace_available():
            return None
        n = self.st.trace_count()
        if self._dec is None or self._dec_at != n:
            self._dec = self.st.decode()
            self._dec_at = n
        return self._dec

    def txs(self, t0, t1=None, signal=None, initiator=None):
        dec = self.decode()
        if dec is None:
            return None
        return [x for x in dec.txs(self.st.addr, signal, initiator)
                if x["t_cmd"] >= t0 and (t1 is None or x["t_cmd"] <= t1)]

    def ensure_disconnected(self, timeout=20):
        if self.st.connected():
            self.say("*", "disconnecting the DUT to start from a clean state")
            self.st.disconnect_link(timeout)
            if not self.st.wait(lambda: not self.st.connected(), timeout):
                raise StationError("the DUT stayed connected after the tester disconnected it")
            self.st.pump(1.5)

    def ensure_stream_ready(self, timeout=30):
        """A stream from this unit (source) to the DUT (sink). A device that can be both, such as a Linux board, may have connected
        the other way round: that connection is released first."""
        if str((self.st.transport() or {}).get("uuid") or "").startswith("0000110b"):
            self.ensure_disconnected()
        if self.st.transport() is None:
            self.st.connect_a2dp(timeout)
            if not self.st.wait(lambda: self.st.transport() is not None, 15):
                raise StationError("A2DP connected but no media transport appeared")
        self.st.ensure_sbc()


def new_profile(addr, declared=None):
    return {"addr": addr, "name": None, "a2dp_sink": None, "a2dp_version": None, "avdtp_version": None,
            "sink_seps": None, "codecs": None, "sbc_caps": None, "sbc_caps_source": None, "delay_reporting": None,
            "declared": {"dut_can_connect": None, "dut_can_disconnect": None, "listener": None, "mono": None,
                         **(declared or {})}}


def verdict_of(checks):
    if any(c["ok"] is False for c in checks):
        return FAIL
    if not checks or any(c["ok"] is None for c in checks):
        return INCONC
    return PASS


def chk(checks, name, ok, detail="", signal=None):
    checks.append({"name": name, "ok": ok, "detail": detail, "signal": signal})


def _signal_check(checks, ctx, t0, signal, initiator, label=None, alt=None):
    """Did <initiator> send <signal> after t0, and was it accepted? Adds one check tagged with the signal."""
    names = [signal] + ([alt] if alt else [])
    txs = ctx.txs(t0) if ctx.decode() is not None else None
    who = "tester" if initiator == "tester" else "DUT"
    name = label or ("%s from %s accepted" % (signal, who))
    if txs is None:
        chk(checks, name, None, "no HCI trace", (initiator, signal))
        return None
    found = [x for x in txs if x["signal"] in names and x["initiator"] == initiator]
    if not found:
        chk(checks, name, None, "%s never sent %s" % (who, " / ".join(names)), (initiator, signal))
        return None
    x = found[0]
    tag = (initiator, x["signal"])            # tagged with what was really sent (Get All vs Get Capabilities)
    if x["result"] == "accept":
        chk(checks, name, True, "%s accepted after %.0f ms" % (x["signal"], 1000 * (x["t_rsp"] - x["t_cmd"])), tag)
        return x
    if x["result"] is None:
        chk(checks, name, False, "%s got no response" % x["signal"], tag)
    else:
        chk(checks, name, False, "%s %s (%s)" % (x["signal"], x["result"], (x["rsp"] or {}).get("error", "-")), tag)
    return x


# --------------------------------------------------------------------------------------------- procedures
def p_sdp_record(ctx):
    ok, text = ctx.st.sdp_text()
    if not ok:
        raise Skip(ERROR, text)
    recs = conf_sdp.a2dp_sink_records(text)
    checks, notes = [], []
    chk(checks, "DUT publishes an A2DP Sink service record", bool(recs),
        "%d record(s)" % len(recs) if recs else "no record with service class 0x110B")
    ctx.profile["a2dp_sink"] = bool(recs)
    if recs:
        r = recs[0]
        for name, ok, detail in conf_sdp.check_sink_record(r):
            if ok is None:
                notes.append("%s: %s" % (name, detail))
            else:
                chk(checks, name, ok, detail)
        av = next((p for p in r["protocols"] if p["uuid"] == conf_sdp.AVDTP_UUID), None)
        avv = next((v for k, v in (av or {}).get("params", []) if k in ("uint16", "Version")), None)
        prof = next((p for p in r["profiles"] if p["uuid"] == conf_sdp.ADVANCED_AUDIO), None)
        ctx.profile["avdtp_version"] = conf_sdp.version_str(avv)
        ctx.profile["a2dp_version"] = conf_sdp.version_str(prof["version"]) if prof else None
        if len(recs) > 1:
            notes.append("%d A2DP Sink records published (the first one was checked)" % len(recs))
    return checks, notes, {"records": recs}


def p_avdtp_tester_setup(ctx):
    ctx.ensure_disconnected()
    t0 = ctx.st.now()
    checks, notes = [], []
    try:
        ctx.st.connect_a2dp(30)
        ok = ctx.st.wait(lambda: ctx.st.transport() is not None, 15)
    except StationError as e:
        ok = False
        notes.append("connect: %s" % e)
    ctx.st.pump(1.0)
    chk(checks, "A2DP stream set up from the tester (media transport created)", ok,
        "transport present" if ok else "no media transport")
    dec = ctx.decode()
    if dec is None:
        notes.append("no HCI trace: AVDTP exchanges could not be checked")
        chk(checks, "AVDTP exchanges accepted by the DUT", None, "no HCI trace")
        return checks, notes, {}
    sig = [c for c in dec.avdtp_channels(ctx.st.addr, "signalling") if c["opened_t"] and c["opened_t"] >= t0]
    if sig and sig[0]["initiator"] == "dut":
        notes.append("the DUT opened the AVDTP signalling channel itself, before the tester did")
    chk(checks, "AVDTP signalling channel opened", bool(sig),
        "opened by %s" % sig[0]["initiator"] if sig else "no AVDTP signalling channel in the trace")
    disc = _signal_check(checks, ctx, t0, "DISCOVER", "tester")
    if disc is None and not ctx.txs(t0, signal="DISCOVER"):
        notes.append("BlueZ did not send Discover/Get Capabilities (it reuses endpoints cached at pairing): remove "
                     "and re-pair the DUT before the run to exercise them")
    if disc is not None and disc["result"] == "accept":
        seps = disc["rsp"].get("seps", [])
        snk = [s for s in seps if s["tsep"] == "SNK" and s["media_type"] == 0]
        ctx.profile["sink_seps"] = seps
        chk(checks, "Discover lists at least one audio Sink endpoint", bool(snk),
            ", ".join("SEID %d %s%s" % (s["seid"], s["tsep"], " in use" if s["in_use"] else "") for s in seps) or "none")
    cap = _signal_check(checks, ctx, t0, "GET_CAPABILITIES", "tester", "Get (All) Capabilities accepted",
                        alt="GET_ALL_CAPABILITIES")
    if cap is not None and cap["result"] == "accept":
        names = [c["name"] for c in cap["rsp"].get("capabilities", [])]
        chk(checks, "Capabilities include Media Transport and Media Codec",
            "MEDIA_TRANSPORT" in names and "MEDIA_CODEC" in names, ", ".join(names) or "empty")
        _profile_from_caps(ctx, dec, t0)
    _signal_check(checks, ctx, t0, "SET_CONFIGURATION", "tester")
    _signal_check(checks, ctx, t0, "OPEN", "tester")
    return checks, notes, {"trace": dec.summary()}


def _profile_from_caps(ctx, dec, t0=0):
    """Fill codecs / SBC capability / delay reporting from Get (All) Capabilities answers in the trace."""
    codecs, dr = set(), None
    for x in dec.txs(ctx.st.addr):
        if x["signal"] not in ("GET_CAPABILITIES", "GET_ALL_CAPABILITIES") or x["result"] != "accept":
            continue
        caps = x["rsp"].get("capabilities", [])
        names = {c["name"] for c in caps}
        if x["signal"] == "GET_ALL_CAPABILITIES":
            dr = bool(dr) or "DELAY_REPORTING" in names
        for c in caps:
            cd = c.get("codec")
            if cd and cd["media_type"] == 0:
                codecs.add(cd["codec_type"])
                if cd["codec_type"] == 0 and ctx.profile["sbc_caps"] is None:
                    ctx.profile["sbc_caps"] = sbc.decode(bytes.fromhex(cd["info"]))
                    ctx.profile["sbc_caps_source"] = "AVDTP trace"
    if codecs:
        ctx.profile["codecs"] = sorted({_codec_name(c) for c in codecs} | set(ctx.profile["codecs"] or []))
    if dr is not None and ctx.profile["delay_reporting"] is None:
        ctx.profile["delay_reporting"] = dr


def _codec_name(c):
    return {0: "SBC", 1: "MPEG-1,2", 2: "AAC", 0xFF: "vendor"}.get(c, "0x%02x" % c)


def _profile_from_bluez(ctx):
    for ep in ctx.st.remote_endpoints() or []:
        if ep.get("uuid", "").lower().startswith("0000110b"):
            ctx.profile["codecs"] = sorted(set(ctx.profile["codecs"] or []) | {_codec_name(ep.get("codec"))})
            if ep.get("codec") == 0 and ctx.profile["sbc_caps"] is None and ep.get("capabilities"):
                ctx.profile["sbc_caps"] = sbc.decode(bytes(ep["capabilities"]))
                ctx.profile["sbc_caps_source"] = "BlueZ remote endpoint"
            if ep.get("delay_reporting") is not None and ctx.profile["delay_reporting"] is None:
                ctx.profile["delay_reporting"] = bool(ep["delay_reporting"])


def p_sbc_capabilities(ctx):
    if ctx.profile["sbc_caps"] is None:
        dec = ctx.decode()
        if dec is not None:
            _profile_from_caps(ctx, dec)
    if ctx.profile["sbc_caps"] is None:
        _profile_from_bluez(ctx)
    checks, notes = [], []
    caps = ctx.profile["sbc_caps"]
    if caps is None:
        if ctx.profile["codecs"]:
            chk(checks, "Sink endpoint supports SBC (mandatory codec)", False,
                "codecs offered: %s" % ", ".join(ctx.profile["codecs"]))
        else:
            chk(checks, "SBC capabilities available", None, "neither the trace nor BlueZ exposed the DUT's endpoints")
        return checks, notes, {}
    chk(checks, "Sink endpoint supports SBC (mandatory codec)", True, "source: %s" % ctx.profile["sbc_caps_source"])
    problems, extra = sbc.check_sink_capabilities(caps)
    fields = ("freq", "mode", "blocks", "subbands", "allocation", "bitpool")
    for f in fields:
        mine = [p for p in problems if p.startswith(f)]
        label = {"freq": "sampling frequencies 44.1 and 48 kHz", "mode": "all four channel modes",
                 "blocks": "block lengths 4, 8, 12, 16", "subbands": "4 and 8 subbands",
                 "allocation": "SNR and Loudness allocation", "bitpool": "bitpool range within 2-250"}[f]
        chk(checks, "SBC %s" % label, not mine, "; ".join(mine) or _caps_text(caps, f))
    notes += extra
    if ctx.profile["codecs"]:
        notes.append("codecs offered by the DUT: %s" % ", ".join(ctx.profile["codecs"]))
    return checks, notes, {"sbc_caps": caps}


def _caps_text(caps, f):
    if f == "bitpool":
        return "%d-%d" % (caps["bitpool_min"], caps["bitpool_max"])
    return ", ".join(str(v) for v in caps[f])


def p_negotiated_config(ctx):
    ctx.ensure_stream_ready()
    t = ctx.st.transport() or {}
    checks, notes = [], []
    if t.get("codec") != "SBC":
        chk(checks, "Stream uses SBC", None, "transport codec is %s: SBC could not be selected" % t.get("codec"))
        return checks, notes, {"transport": t}
    conf = sbc.decode(bytes.fromhex(t["config_hex"])) if t.get("config_hex") else None
    if conf is None:
        chk(checks, "SBC configuration readable", None, "the transport did not expose its configuration")
        return checks, notes, {"transport": t}
    probs = sbc.check_configuration(conf, ctx.profile["sbc_caps"])
    chk(checks, "Configuration selects one value per field and lies within the DUT's capabilities", not probs,
        "; ".join(probs) or "%s Hz %s, %s blocks, %s subbands, %s, bitpool %d-%d" % (
            conf["freq"][0], conf["mode"][0], conf["blocks"][0], conf["subbands"][0], conf["allocation"][0],
            conf["bitpool_min"], conf["bitpool_max"]))
    if ctx.profile["sbc_caps"] is None:
        notes.append("DUT capabilities unknown: configuration checked for validity only")
    dec = ctx.decode()
    if dec is not None:
        sets = [x for x in dec.txs(ctx.st.addr, "SET_CONFIGURATION") if x["result"] == "accept"]
        if sets:
            codec = next((c["codec"] for c in sets[-1]["cmd"].get("capabilities", []) if c.get("codec")), None)
            same = codec is not None and codec["info"] == conf["raw"]
            chk(checks, "Configuration in use equals the accepted Set Configuration", same,
                "trace %s / transport %s" % (codec["info"] if codec else "-", conf["raw"]))
        else:
            notes.append("no accepted Set Configuration in the trace (stream configured before the capture)")
    return checks, notes, {"configuration": conf}


def p_delay_reporting(ctx):
    if ctx.profile["delay_reporting"] is None:
        _profile_from_bluez(ctx)
    if ctx.profile["delay_reporting"] is False:
        raise Skip(NA, "the DUT does not offer the Delay Reporting capability")
    ctx.ensure_stream_ready()
    t0 = ctx.windows.get("avdtp_tester_setup", (0, 0))[0]
    checks, notes = [], []
    dec = ctx.decode()
    if dec is None:
        tdelay = (ctx.st.transport() or {}).get("delay_ms")
        chk(checks, "DUT reports its delay", True if tdelay else None,
            "transport delay %s ms (no HCI trace)" % tdelay if tdelay else "no HCI trace and no delay on the transport")
        return checks, notes, {}
    if ctx.profile["delay_reporting"] is None:
        chk(checks, "Delay Reporting capability known", None,
            "the DUT's full capabilities were not seen (Get All Capabilities not in the trace)")
        return checks, notes, {}
    sets = [x for x in dec.txs(ctx.st.addr, "SET_CONFIGURATION") if x["result"] == "accept" and x["t_cmd"] >= t0]
    if sets:
        names = [c["name"] for c in sets[-1]["cmd"].get("capabilities", [])]
        if "DELAY_REPORTING" not in names:
            notes.append("the tester's Set Configuration did not enable Delay Reporting (BlueZ decision)")
    ctx.st.pump(2.0)
    reps = ctx.decode().txs(ctx.st.addr, "DELAYREPORT", initiator="dut")
    chk(checks, "DUT sends Delay Report", bool(reps) or None,
        "%d report(s)" % len(reps) if reps else "no Delay Report seen yet", ("dut", "DELAYREPORT"))
    if reps:
        vals = [x["cmd"].get("delay_ms") for x in reps if x["cmd"].get("delay_ms") is not None]
        chk(checks, "Reported delay is plausible (0-5000 ms)", bool(vals) and all(0 <= v <= 5000 for v in vals),
            ", ".join("%.1f ms" % v for v in vals[:5]) or "undecodable")
        if vals and not any(vals):
            notes.append("the DUT reports a delay of 0 ms: allowed, but a phone then cannot keep video in step with the sound")
    return checks, notes, {"reports": len(reps)}


def p_avdtp_tester_start_suspend(ctx):
    ctx.ensure_stream_ready()
    checks, notes = [], []
    t0 = ctx.st.now()
    ctx.st.start_audio(tone_pcm(2.0, level=ctx.level))
    active = ctx.st.wait(lambda: (ctx.st.transport() or {}).get("state") == "active", 10)
    chk(checks, "Stream started (transport active)", active, "active" if active else "transport never became active")
    _signal_check(checks, ctx, t0, "START", "tester")
    ctx.st.pump(5.0)
    t_run = ctx.st.now()
    dec = ctx.decode()
    if dec is not None and active:
        n = tr.media_packets(dec, ctx.st.addr, t0, t_run)
        rate = n / max(t_run - t0, 0.001)
        chk(checks, "Media packets flow while started", rate >= MIN_MEDIA_PKT_RATE,
            "%d packets, %.1f/s" % (n, rate))
    ctx.st.stop_audio()
    t1 = ctx.st.now()
    idle = ctx.st.wait(lambda: (ctx.st.transport() or {}).get("state") in ("idle", "pending", None), SUSPEND_WAIT_S)
    sus = _signal_check(checks, ctx, t1, "SUSPEND", "tester")
    if sus is None and not idle:
        notes.append("the audio stack kept the stream started after playback stopped (no Suspend to check)")
    dut_sus = ctx.txs(t0, signal="SUSPEND", initiator="dut") or []
    if dut_sus:
        notes.append("the DUT suspended the stream itself %d time(s)" % len(dut_sus))
    t2 = ctx.st.now()
    ctx.st.start_audio(tone_pcm(2.0, level=ctx.level))
    again = ctx.st.wait(lambda: (ctx.st.transport() or {}).get("state") == "active", 10)
    ctx.st.pump(2.0)
    chk(checks, "Stream restarts after suspend", again, "active again" if again else "did not restart")
    if dec is not None:
        x = [t for t in (ctx.txs(t2, signal="START", initiator="tester") or [])]
        if x:
            chk(checks, "Second START accepted", x[0]["result"] == "accept", x[0]["result"] or "no response")
    ctx.st.stop_audio()
    return checks, notes, {}


def p_media_transport(ctx):
    w = ctx.windows.get("avdtp_tester_start_suspend")
    if w is None:
        raise Skip(NOT_RUN, "needs the start/suspend procedure's evidence")
    dec = ctx.decode()
    checks, notes = [], []
    if dec is None:
        chk(checks, "Media channel evidence", None, "no HCI trace")
        return checks, notes, {}
    sig = dec.avdtp_channels(ctx.st.addr, "signalling")
    med = dec.avdtp_channels(ctx.st.addr, "media")
    chk(checks, "A separate L2CAP media channel exists", bool(med), "%d media channel(s)" % len(med))
    if med and sig:
        first_sig = min(c["opened_t"] for c in sig if c["opened_t"])
        chk(checks, "Media channel opened after the signalling channel",
            all(c["opened_t"] and c["opened_t"] > first_sig for c in med), "")
    n = tr.media_packets(dec, ctx.st.addr, w[0], w[1])
    chk(checks, "Media packets carried during the streaming window", n > 0, "%d packets" % n)
    dropped = [c for c in med if c["closed_by"] == "dut" and w[0] <= c["closed_t"] <= w[1]]
    chk(checks, "DUT did not close the media channel while streaming", not dropped,
        "closed by the DUT at t=%.1f" % (dropped[0]["closed_t"] - w[0]) if dropped else "")
    bad = sum(c["media"]["non_rtp"] for c in med)
    if bad:
        notes.append("%d tester media packet(s) without an RTP v2 header" % bad)
    rx = sum(c["media"]["dut_pkts"] for c in med)
    if rx:
        notes.append("the DUT sent %d packet(s) on the media channel" % rx)
    return checks, notes, {"media_channels": len(med)}


STEP_LEFT, STEP_RIGHT, STEP_STEADY = "Tone on the left", "Tone on the right", "Steady tone"
STEP_CONNECT, STEP_RELEASE = "Switch off and on", "Switch off"
CONNECT_TEXT = "Switch the device off, wait 3 seconds, then switch it on. It should connect to BluForge by itself."
CONNECT_HINT = "Earbuds: put both in the case, close it, then take them out. Do not use a phone."
RELEASE_TEXT = "Switch the device off and leave it off."
RELEASE_HINT = "Earbuds: put both in the case and close it. This is the last step."


class A2dpCtx(Ctx):
    def steps(self):
        dec, out = self.profile["declared"], []
        cmd = self.op.control.mode == "console"
        if "audio_listening" in self.selected and self.op.listener and dec.get("listener") is not False:
            out += ([] if dec.get("mono") else [STEP_LEFT, STEP_RIGHT]) + [STEP_STEADY]
        if "dut_initiated_setup" in self.selected and dec.get("dut_can_connect") is not False:
            out.append("Connect" if cmd else STEP_CONNECT)
        if "dut_initiated_release" in self.selected and dec.get("dut_can_disconnect") is not False:
            out.append("Disconnect" if cmd else STEP_RELEASE)
        return out


def p_audio_listening(ctx):
    if ctx.op.control.board:
        raise Skip(NA, "the device has no speaker (entered for this test); the stream itself is checked in 'Media transport'")
    if not ctx.op.person:
        raise Skip(NOT_RUN, "needs an operator to listen to the DUT")
    if ctx.profile["declared"].get("listener") is False:
        raise Skip(NA, "operator declared that nobody can listen to this DUT")
    ctx.need_operator("to listen to the DUT")
    ctx.ensure_stream_ready()
    checks, notes = [], []
    mono = ctx.profile["declared"].get("mono")
    sides = [("left", True, False), ("right", False, True)] if not mono else []
    for side, l, r in sides:
        ctx.st.start_audio(tone_pcm(2.0, left=l, right=r, level=ctx.level))
        ctx.st.pump(1.0)
        ans = ctx.step(STEP_LEFT if l else STEP_RIGHT,
                       "Playing a tone in the %s channel only. Where do you hear it?" % side.upper(),
                       ["left", "right", "both", "none", "single speaker"], None, 180,
                       labels={"left": "Left", "right": "Right", "both": "Both sides", "none": "I hear nothing",
                               "single speaker": "The device has only one speaker"})
        ctx.plan_done[-1][1] = "ok" if ans == side else "other"
        ctx.st.stop_audio()
        if ans == "single speaker":
            ctx.profile["declared"]["mono"] = True
            notes.append("operator: single-speaker DUT, channel checks skipped")
            ctx.plan = [x for x in ctx.plan if x not in (STEP_LEFT, STEP_RIGHT)]
            break
        chk(checks, "Tone in the %s channel is heard on the %s side only" % (side, side),
            None if ans is None else ans == side, "operator answered: %s" % (ans or "no answer"))
        ctx.st.pump(1.0)
    ctx.st.start_audio(tone_pcm(2.0, level=ctx.level))
    ctx.st.pump(1.0)
    ans = ctx.step(STEP_STEADY, "Playing a steady tone on both channels. Is it continuous, with no drop-outs, clicks or "
                   "distortion?", ["yes", "no"], None, 180, hint="Listen for about 10 seconds.",
                   labels={"yes": "Yes, it is clean", "no": "No"})
    ctx.st.stop_audio()
    chk(checks, "Steady tone is rendered cleanly", None if ans is None else ans == "yes",
        "operator answered: %s" % (ans or "no answer"))
    return checks, notes, {}


def p_avdtp_tester_release(ctx):
    ctx.ensure_stream_ready()
    checks, notes = [], []
    t0 = ctx.st.now()
    try:
        ctx.st.disconnect_a2dp(20)
    except StationError as e:
        notes.append("disconnect: %s" % e)
    gone = ctx.st.wait(lambda: ctx.st.transport() is None, 10)
    chk(checks, "Media transport removed after release", gone, "" if gone else "transport still present")
    x = _signal_check(checks, ctx, t0, "CLOSE", "tester")
    if x is None:
        ab = ctx.txs(t0, signal="ABORT") or []
        if ab:
            notes.append("the stream was aborted instead of closed")
    dec = ctx.decode()
    if dec is not None:
        med = [c for c in dec.avdtp_channels(ctx.st.addr, "media") if c["closed_t"] and c["closed_t"] >= t0]
        chk(checks, "Media channel closed", bool(med), "closed by %s" % med[0]["closed_by"] if med else "still open")
    return checks, notes, {}


def dut_stream_role(dec, addr, t0, transport):
    """"sink", "source" or None (not known): the role the DUT took in the stream it set up after t0. A Linux device is often both a
    music source and a sink, and only a stream in which it is the sink says anything about the A2DP Sink test cases."""
    sets = [x for x in dec.txs(addr, "SET_CONFIGURATION", initiator="dut") if x["t_cmd"] >= t0 and x["result"] == "accept"]
    seps = {}
    for x in dec.txs(addr, "DISCOVER", initiator="dut"):              # this unit's endpoints, as it listed them to the DUT
        for sep in (x.get("rsp") or {}).get("seps") or []:
            seps[sep["seid"]] = sep["tsep"]
    ours = seps.get(sets[0]["cmd"].get("acp_seid")) if sets else None
    if ours is None:
        ours = {"0000110a": "SRC", "0000110b": "SNK"}.get(str((transport or {}).get("uuid") or "")[:8])
    return {"SRC": "sink", "SNK": "source"}.get(ours)


def p_dut_initiated_setup(ctx):
    if not ctx.op.present:
        raise Skip(NOT_RUN, "needs an operator to make the DUT connect")
    if ctx.profile["declared"].get("dut_can_connect") is False:
        raise Skip(NA, "DUT profile: the DUT cannot initiate a connection")
    ctx.need_operator("to make the DUT connect")
    ctx.ensure_disconnected()
    t0 = ctx.st.now()
    ans = ctx.act("connect", ctx.step_name(STEP_CONNECT, "Connect"), CONNECT_TEXT, ["cannot"],
                  lambda: ctx.st.transport() is not None, 120, CONNECT_HINT, {"cannot": "It does not connect by itself"})
    if ans == "cannot":
        ctx.profile["declared"]["dut_can_connect"] = False
        raise Skip(NA, "operator: the DUT cannot initiate a connection")
    checks, notes = [], []
    up = ctx.st.wait(lambda: ctx.st.transport() is not None, 30 if ans == Operator.DETECTED else 5)
    # nothing was seen and no answer was given: that says nothing about the DUT, so it is not a failure
    chk(checks, "Stream set up after the DUT connected", True if up else False if ans else None,
        "transport present" if up else "no media transport" if ans else "no connection seen in time, no answer given")
    dec = ctx.decode()
    if dec is None:
        chk(checks, "DUT-initiated AVDTP exchanges", None, "no HCI trace")
        return checks, notes, {}
    if up and dut_stream_role(dec, ctx.st.addr, t0, ctx.st.transport()) == "source":
        raise Skip(INCONC, "the device connected as a music source, not as a receiver (sink), so this connection says nothing about its "
                           "A2DP Sink. Its connect command must ask for the phone's Audio Source service (UUID 0000110a)")
    sig = [c for c in dec.avdtp_channels(ctx.st.addr, "signalling") if c["opened_t"] and c["opened_t"] >= t0]
    by_dut = bool(sig) and sig[0]["initiator"] == "dut"
    chk(checks, "DUT opened the AVDTP signalling channel", by_dut if sig else None,
        "opened by %s" % sig[0]["initiator"] if sig else "no AVDTP channel opened")
    if sig and not by_dut:
        notes.append("the tester's stack connected AVDTP first: the DUT's own set-up was not exercised")
    sent = ctx.txs(t0, initiator="dut") or []
    for s in ("DISCOVER", "GET_CAPABILITIES", "GET_ALL_CAPABILITIES", "SET_CONFIGURATION", "GET_CONFIGURATION",
              "RECONFIGURE", "OPEN", "START"):
        x = [t for t in sent if t["signal"] == s]
        if x:
            ok = x[0]["result"] == "accept"
            # the tester's answer is BlueZ's decision; a reject here is evidence, not a DUT failure
            chk(checks, "DUT sent %s and completed it" % s, True if ok else None,
                "accepted" if ok else "tester answered %s" % x[0]["result"], ("dut", s))
    sets = [t for t in sent if t["signal"] == "SET_CONFIGURATION"]
    for x in sets[:1]:
        codec = next((c["codec"] for c in x["cmd"].get("capabilities", []) if c.get("codec")), None)
        if codec and codec["codec_type"] == 0:
            probs = sbc.check_configuration(sbc.decode(bytes.fromhex(codec["info"])))
            chk(checks, "DUT's SBC Set Configuration is valid", not probs, "; ".join(probs) or codec["info"])
    if not sent:
        notes.append("the DUT sent no AVDTP command (the tester's stack drove the set-up)")
    return checks, notes, {"dut_signals": sorted({t["signal"] for t in sent})}


def p_dut_initiated_release(ctx):
    if not ctx.op.present:
        raise Skip(NOT_RUN, "needs an operator to make the DUT disconnect")
    if ctx.profile["declared"].get("dut_can_disconnect") is False:
        raise Skip(NA, "DUT profile: the DUT cannot initiate a disconnection")
    ctx.need_operator("to make the DUT disconnect")
    ctx.ensure_stream_ready()
    ctx.st.pump(2.0)
    t0 = ctx.st.now()

    def released():
        if ctx.decode() is None:
            return ctx.st.transport() is None
        return ctx.released_by_dut(t0, lambda d: d.avdtp_channels(ctx.st.addr))
    ans = ctx.act("disconnect", ctx.step_name(STEP_RELEASE, "Disconnect"), RELEASE_TEXT, ["cannot"], released, 90,
                  RELEASE_HINT, {"cannot": "The device cannot be switched off"})
    if ans == "cannot":
        ctx.profile["declared"]["dut_can_disconnect"] = False
        raise Skip(NA, "operator: the DUT cannot initiate a disconnection")
    checks, notes = [], []
    gone = ctx.st.wait(lambda: ctx.st.transport() is None, 30)
    chk(checks, "Tester's media transport removed after the DUT disconnected", gone, "")
    dec = ctx.decode()
    if dec is None:
        chk(checks, "How the DUT ended the stream", None, "no HCI trace")
        return checks, notes, {}
    close = [x for x in dec.txs(ctx.st.addr, "CLOSE", initiator="dut") if x["t_cmd"] >= t0]
    l2 = [c for c in dec.avdtp_channels(ctx.st.addr) if c["closed_by"] == "dut" and c["closed_t"] >= t0]
    hs = set(dec.handles_of(ctx.st.addr))
    acl = [d for d in dec.disconnects if d["t"] >= t0 and d["handle"] in hs]
    remote = [d for d in acl if d["reason"] in (0x13, 0x14, 0x15)]
    timeout = [d for d in acl if d["reason"] == 0x08]
    if close:
        chk(checks, "DUT closed the stream with AVDTP Close", close[0]["result"] == "accept", close[0]["result"] or
            "no response", ("dut", "CLOSE"))
    how = ("AVDTP Close" if close else "L2CAP disconnect" if l2 else "ACL disconnect (reason 0x%02x)" % remote[0]["reason"]
           if remote else None)
    if how:
        chk(checks, "DUT ended the connection itself", True, how)
    elif timeout:
        chk(checks, "DUT ended the connection itself", None, "the link timed out (the DUT went silent instead of "
                                                             "disconnecting)")
    else:
        chk(checks, "DUT ended the connection itself", None, "no disconnection by the DUT seen")
    return checks, notes, {}


PROCS = {"sdp_record": p_sdp_record, "avdtp_tester_setup": p_avdtp_tester_setup,
         "sbc_capabilities": p_sbc_capabilities, "negotiated_config": p_negotiated_config,
         "delay_reporting": p_delay_reporting, "avdtp_tester_start_suspend": p_avdtp_tester_start_suspend,
         "media_transport": p_media_transport, "audio_listening": p_audio_listening,
         "avdtp_tester_release": p_avdtp_tester_release, "dut_initiated_setup": p_dut_initiated_setup,
         "dut_initiated_release": p_dut_initiated_release}
assert set(PROCS) == set(cat.PROCEDURES)


# --------------------------------------------------------------------------------------------- run + mapping
def run(station, operator, procedures=None, declared=None, say=None, emit=None, level=100):
    say = say or (lambda *a: None)
    emit = emit or (lambda **k: None)
    selected = [p for p in ORDER if procedures is None or p in procedures]
    unknown = sorted(set(procedures or []) - set(ORDER))
    if unknown:
        raise ValueError("unknown procedure(s): %s" % ", ".join(unknown))
    profile = new_profile(station.addr, declared)
    profile["name"] = station.alias()
    ctx = A2dpCtx(station, operator, profile, say, emit)
    operator.control.connect_uuid = "0000110a-0000-1000-8000-00805f9b34fb"      # the DUT connects to our Audio Source: it is the sink
    ctx.selected, ctx.level = selected, level
    results = {}
    for p in ORDER:
        if p not in selected or station.stopped():
            why = "not selected" if p not in selected else "run stopped"
            results[p] = {"procedure": p, "verdict": NOT_RUN, "reason": why, "checks": [], "notes": [],
                          "title": cat.PROCEDURES[p]["title"]}
            emit(m="proc_done", procedure=p, verdict=NOT_RUN, reason=why)
            continue
        if profile["a2dp_sink"] is False and p != "sdp_record":
            results[p] = {"procedure": p, "verdict": NA, "reason": "the DUT has no A2DP Sink service", "checks": [],
                          "notes": [], "title": cat.PROCEDURES[p]["title"]}
            emit(m="proc_done", procedure=p, verdict=NA)
            continue
        title = cat.PROCEDURES[p]["title"]
        say("*", "procedure: %s" % title)
        emit(m="proc_start", procedure=p, title=title)
        t0 = station.now()
        try:
            checks, notes, evidence = PROCS[p](ctx)
            r = {"procedure": p, "verdict": verdict_of(checks), "checks": checks, "notes": notes,
                 "evidence": evidence}
        except Skip as s:
            r = {"procedure": p, "verdict": s.verdict, "reason": s.reason, "checks": [], "notes": []}
        except StationError as e:
            r = {"procedure": p, "verdict": ERROR, "reason": "tester problem: %s" % e, "checks": [], "notes": []}
        except Exception as e:                       # never let one procedure take the whole run down
            r = {"procedure": p, "verdict": ERROR, "reason": "%s: %s" % (type(e).__name__, e), "checks": [],
                 "notes": []}
            try:
                station.stop_audio()
            except Exception:
                pass
        t1 = station.now()
        ctx.windows[p] = (t0, t1)
        r.update({"title": title, "started": round(t0, 3), "duration_s": round(t1 - t0, 1)})
        results[p] = r
        for c in r["checks"]:
            emit(m="check", procedure=p, name=c["name"], ok=c["ok"], detail=c["detail"])
        say("+" if r["verdict"] == PASS else "x" if r["verdict"] == FAIL else "!",
            "%s: %s%s" % (title, r["verdict"], (" - " + r["reason"]) if r.get("reason") else ""))
        emit(m="proc_done", procedure=p, verdict=r["verdict"], reason=r.get("reason"))
    return {"profile": profile, "procedures": results, "testcases": testcase_verdicts(results),
            "prompts": operator.log}


def _combine(vs):
    ran = [v for v in vs if v not in (NOT_RUN,)]
    if not ran:
        return NOT_RUN
    if FAIL in ran:
        return FAIL
    if ERROR in ran:
        return ERROR
    if INCONC in ran:
        return INCONC
    if all(v == NA for v in ran):
        return NA
    return PASS


def testcase_verdicts(results):
    out = []
    for e in sorted(cat.CATALOG.values(), key=lambda x: x["id"]):
        row = {"id": e["id"], "group": e["group"], "kind": e["kind"], "mapping": e["mapping"],
               "coverage": e["coverage"], "note": e["note"],
               "procedures": e["procedures"], "ts_title": e["ts_title"], "automation": e["automation"]}
        if not e["procedures"]:
            row.update(verdict=NOT_RUN, basis="not supported: %s" % e["reason"])
            out.append(row)
            continue
        if e["mapping"] == "derived" and e["signal"]:
            initiator = "tester" if "/ACP/" in e["id"] else "dut"
            p = e["procedures"][0]
            r = results.get(p)
            if r is None or r["verdict"] in (NOT_RUN, NA, ERROR):
                row.update(verdict=r["verdict"] if r else NOT_RUN,
                           basis="%s: %s" % (p, (r or {}).get("reason", "not run")))
            else:
                c = next((c for c in r["checks"] if c.get("signal") == (initiator, e["signal"])), None)
                if c is None:
                    row.update(verdict=INCONC, basis="%s was not observed in %s" % (e["signal"], p))
                else:
                    row.update(verdict=PASS if c["ok"] else FAIL if c["ok"] is False else INCONC,
                               basis="%s: %s" % (c["name"], c["detail"]))
            out.append(row)
            continue
        vs = [results[p]["verdict"] if p in results else NOT_RUN for p in e["procedures"]]
        v = _combine(vs)
        partial = [p for p, x in zip(e["procedures"], vs) if x == NOT_RUN]
        basis = ", ".join("%s=%s" % (p, x) for p, x in zip(e["procedures"], vs))
        row.update(verdict=v, basis=basis, partial=bool(partial) and v not in (NOT_RUN,))
        out.append(row)
    return out


def counts(rows):
    c = {}
    for r in rows:
        c[r["verdict"]] = c.get(r["verdict"], 0) + 1
    return c
