#!/usr/bin/env python3
"""
hfp_ag.py - Hands-Free Profile *Audio Gateway* side, protocol only (rules checked against HFP v1.10).

This host plays the phone; the DUT (headset / car kit) is the Hands-Free unit.
The class below is pure protocol over any object with send(bytes)/recv(n) and
a settimeout() (an RFCOMM socket in production, a socketpair in the self-test),
so the AT state machine is testable without Bluetooth hardware.

Implements: SLC establishment (AT+BRSF, AT+BAC, AT+CIND=?, AT+CIND?, AT+CMER,
AT+CHLD=?), volume sync (AT+VGS/AT+VGM), codec connection (+BCS / AT+BCS,
AT+BCC; HFP 4.11.3), caller-id (AT+CLIP), call control (ATA, AT+CHUP, ATD, AT+CLCC), HSP button (AT+CKPD),
and AG-initiated incoming-call / call-active / call-end indicators.

Also, for the HFP profile validation (hfp_conf.py): HF indicators (AT+BIND / AT+BIEV), last number redial
(AT+BLDN), call reject (AT+CHUP while ringing), subscriber number (AT+CNUM), operator name (AT+COPS), and a log of
every command the HF sent and every line the AG sent, with a time stamp (`rx`, `tx`). Three-way calling actions
(AT+CHLD=<n>) are answered OK only when the AG claims three-way calling (validation runs do; the call test does not).

Not implemented (reported as ERROR to the HF, as the spec allows): voice recognition, enhanced call control.
"""
import re
import socket
import time

# AG feature bits (+BRSF; HFP v1.10 section 4.34.1)
AG_THREEWAY, AG_ECNR, AG_VOICE_RECOG, AG_INBAND_RING, AG_VOICE_TAG, AG_REJECT_CALL, \
    AG_ENH_CALL_STATUS, AG_ENH_CALL_CTRL, AG_EXT_ERR, AG_CODEC_NEG, AG_HF_IND, AG_ESCO_S4 = \
    [1 << i for i in range(12)]
# HF feature bits (AT+BRSF)
HF_ECNR, HF_THREEWAY, HF_CLIP, HF_VOICE_RECOG, HF_VOL, HF_ENH_STATUS, HF_ENH_CTRL, HF_CODEC_NEG, \
    HF_HF_IND, HF_ESCO_S4 = [1 << i for i in range(10)]
HF_FEATURE_NAMES = ["EC/NR", "three-way calling", "caller ID", "voice recognition", "remote volume",
                    "enhanced call status", "enhanced call control", "codec negotiation", "HF indicators",
                    "eSCO S4", "enhanced voice recognition status", "voice recognition text"]
CODEC_CVSD, CODEC_MSBC, CODEC_LC3_SWB = 1, 2, 3
CODEC_NAMES = {1: "CVSD", 2: "mSBC", 3: "LC3-SWB"}
RING_REPEAT_S = 3.0                     # HFP 4.13: RING "shall be repeated" while alerting; interval is ours


def hf_feature_names(bits):
    return [n for i, n in enumerate(HF_FEATURE_NAMES) if bits & (1 << i)]

INDICATORS = [("service", 0, 1), ("call", 0, 1), ("callsetup", 0, 3),
              ("callheld", 0, 2), ("signal", 0, 5), ("roam", 0, 1), ("battchg", 0, 5)]
IDX = {n: i + 1 for i, (n, _, _) in enumerate(INDICATORS)}


class HfpError(Exception):
    pass


class HfpLinkLost(HfpError, OSError):
    """Sending failed because the HF had closed the channel."""


HF_INDICATORS = (1, 2)                  # HF indicators the AG supports (Assigned Numbers): 1 enhanced safety, 2 battery level
CHLD_VALUES = "(0,1,1x,2,2x,3,4)"
# AG features of the profile validation: everything BluForge can drive from the AG side, so the HF sends every
# optional part of the SLC it supports (codec list, AT+CHLD=?, AT+BIND).
VALIDATION_FEATURES = AG_THREEWAY | AG_REJECT_CALL | AG_ENH_CALL_STATUS | AG_EXT_ERR | AG_CODEC_NEG | AG_HF_IND | AG_ESCO_S4


class AudioGateway:
    def __init__(self, link, features=AG_REJECT_CALL | AG_EXT_ERR | AG_CODEC_NEG, log=None, clock=None):
        self.link = link
        self.features = features
        self.log = log or (lambda *a: None)
        self.clock = clock or time.time
        self.rx = []                        # (time, command) of every complete command from the HF
        self.tx = []                        # (time, line) of every line the AG sent
        self.hf_inds = None                 # AT+BIND=<list>
        self.bind_test = self.bind_read = False
        self.chld_test = False
        self.hf_ind_values = {}             # AT+BIEV
        self.redial = False                 # AT+BLDN
        self.dialed = None                  # ATD<number>;
        self.rejected = False               # AT+CHUP while the call was alerting
        self.bia = {}                       # AT+BIA: indicator -> reported (call, callsetup, callheld always are)
        self.buf = b""
        self.hf_features = 0
        self.hf_codecs = [CODEC_CVSD]       # CVSD is mandatory; replaced by the HF's AT+BAC list
        self.bac_received = False
        self.bcs_pending = None             # codec ID sent in +BCS, waiting for AT+BCS
        self.bcs_result = None              # "ok" | "mismatch" | "bac" (HF answered with AT+BAC)
        self.hf_bcc = False                 # HF asked for a codec connection (AT+BCC)
        self.clip_on = False
        self._last_ring = 0.0
        self.cmer_on = False
        self.slc = False
        self.cind = {"service": 1, "call": 0, "callsetup": 0, "callheld": 0, "signal": 5, "roam": 0, "battchg": 5}
        self.number = "+10000000000"
        self.speaker = None
        self.mic = None
        self.codec = 1                      # 1 CVSD, 2 mSBC
        self.events = []                    # (time, what) protocol timeline
        self.answered = False
        self.hung_up = False
        self.t_start = self.clock()

    # ---- transport
    def _mark(self, what):
        self.events.append((round(self.clock() - self.t_start, 3), what))

    def send(self, line):
        self.log("AG> " + line)
        self.tx.append((self.clock(), line))
        try:
            self.link.send(("\r\n%s\r\n" % line).encode())
        except OSError as e:
            raise HfpLinkLost("RFCOMM link closed by the DUT (%s)" % e)

    def ok(self):
        self.send("OK")

    def err(self):
        self.send("ERROR")

    def read_commands(self, timeout):
        """Return complete AT commands received within `timeout` seconds."""
        self.link.settimeout(timeout)
        try:
            data = self.link.recv(512)
        except (socket.timeout, BlockingIOError):
            return []                      # nothing arrived within `timeout`: normal
        except OSError as e:               # a real socket failure used to be hidden here as "no data"
            raise HfpError("RFCOMM link error: %s" % e)
        if not data:
            raise HfpError("RFCOMM link closed by the DUT")
        self.buf += data
        cmds = []
        while b"\r" in self.buf:
            line, self.buf = self.buf.split(b"\r", 1)
            line = line.strip(b"\n ").decode("ascii", "replace")
            if line:
                cmds.append(line)
                self.rx.append((self.clock(), line))
        return cmds

    # ---- commands from the HF
    def handle(self, cmd):
        """Process one AT command. A malformed one (for example 'AT+VGS=' or 'AT+BRSF=x') answers ERROR and is
        noted in the timeline; it must never raise out of here and take the whole test down."""
        try:
            self._handle(cmd)
        except (ValueError, IndexError):
            self.err()
            self._mark("malformed:" + cmd)

    def _handle(self, cmd):
        self.log("HF> " + cmd)
        u = cmd.upper()
        if u.startswith("AT+BRSF="):
            self.hf_features = int(u.split("=")[1])
            self.send("+BRSF: %d" % self.features)
            self.ok()
        elif u.startswith("AT+BAC="):
            codecs = [int(x) for x in u.split("=")[1].split(",") if x.strip().isdigit()]
            if not codecs:
                raise ValueError("empty AT+BAC")
            if not self.features & AG_CODEC_NEG:        # HFP.TS HFP/HF/SLC/BV-08-C: an AG without codec negotiation
                self._mark("bac_refused")
                return self.err()
            self.hf_codecs = codecs
            self.bac_received = True
            self.ok()
            self._mark("bac=%s" % ",".join(str(c) for c in codecs))
            if self.bcs_pending is not None:            # HFP 4.11.3: AT+BAC instead of AT+BCS ends the procedure
                self.bcs_pending, self.bcs_result = None, "bac"
        elif u == "AT+CIND=?":
            self.send("+CIND: " + ",".join('("%s",(%d%s%d))' % (n, lo, "-" if hi - lo > 1 else ",", hi)
                                           for n, lo, hi in INDICATORS))
            self.ok()
        elif u == "AT+CIND?":
            self.send("+CIND: " + ",".join(str(self.cind[n]) for n, _, _ in INDICATORS))
            self.ok()
        elif u.startswith("AT+CMER="):
            self.cmer_on = u.split("=")[1].split(",")[:4] == ["3", "0", "0", "1"]
            self.ok()
            self._after_cmer()
        elif u == "AT+CHLD=?":
            self.send("+CHLD: %s" % (CHLD_VALUES if self.features & AG_THREEWAY else "(0,1)"))
            self.ok()
            self.chld_test = True
        elif u.startswith("AT+CHLD="):
            if self.features & AG_THREEWAY and re.match(r"^[0-4]\d?$", u.split("=", 1)[1]):
                self.ok()
                self._mark("chld=" + u.split("=", 1)[1])
            else:
                self.err()
        elif u == "AT+BIND=?":
            self.send("+BIND: (%s)" % ",".join(str(i) for i in HF_INDICATORS))
            self.ok()
            self.bind_test = True
        elif u == "AT+BIND?":
            for i in HF_INDICATORS:
                self.send("+BIND: %d,1" % i)
            self.ok()
            self.bind_read = True
        elif u.startswith("AT+BIND="):
            inds = [int(x) for x in u.split("=", 1)[1].split(",")]
            self.hf_inds = inds
            self.ok()
            self._mark("bind=%s" % ",".join(str(i) for i in inds))
        elif u.startswith("AT+BIEV="):
            ind, val = [int(x) for x in u.split("=", 1)[1].split(",")]
            self.hf_ind_values[ind] = val
            self.ok()
            self._mark("biev %d=%d" % (ind, val))
        elif u == "AT+BLDN":
            self.ok(); self.redial = True; self._mark("hf_redial")
            self.outgoing_call()
        elif u == "AT+CNUM":
            self.send('+CNUM: ,"%s",145,,4' % self.number)
            self.ok()
        elif u == "AT+COPS?":
            self.send('+COPS: 0,0,"BluForge"')
            self.ok()
        elif u.startswith("AT+COPS=") or u.startswith("AT+VTS=") or u == "AT+BTRH?":
            self.ok()
        elif u.startswith("AT+VGS="):
            self.speaker = int(u.split("=")[1]); self.ok(); self._mark("vgs=%d" % self.speaker)
        elif u.startswith("AT+VGM="):
            self.mic = int(u.split("=")[1]); self.ok(); self._mark("vgm=%d" % self.mic)
        elif u.startswith("AT+CLIP="):
            self.clip_on = u.split("=")[1].strip() == "1"
            self.ok()
        elif u.startswith("AT+BIA="):
            for i, v in enumerate(u.split("=", 1)[1].split(",")):
                if v.strip() in ("0", "1") and i < len(INDICATORS):
                    self.bia[INDICATORS[i][0]] = v.strip() == "1"
            self.ok()
        elif u.startswith("AT+CCWA=") or u.startswith("AT+NREC=") \
                or u.startswith("AT+BIA=") or u.startswith("AT+CMEE=") or u.startswith("AT+XAPL=") or u.startswith("AT+IPHONEACCEV="):
            self.ok()
        elif u.startswith("AT+BCS="):
            cid = int(u.split("=")[1])
            if self.bcs_pending is not None and cid == self.bcs_pending:    # HFP 4.11.3: OK only if the same ID
                self.codec, self.bcs_pending, self.bcs_result = cid, None, "ok"
                self.ok()
                self._mark("codec=%d" % cid)
            else:
                if self.bcs_pending is not None:
                    self.bcs_pending, self.bcs_result = None, "mismatch"
                self.err()
                self._mark("bcs_mismatch=%d" % cid)
        elif u == "AT+BCC":
            self.ok()
            self.hf_bcc = True
            self._mark("hf_bcc")
        elif u == "ATA":
            self.ok(); self.answered = True; self._mark("answered")
            self.set_ind("call", 1); self.set_ind("callsetup", 0)
        elif u == "AT+CHUP":
            self.ok(); self.hung_up = True
            if self.cind["callsetup"] == 1 and not self.cind["call"]:
                self.rejected = True; self._mark("hf_reject")     # HFP 4.14: reject an incoming call
            else:
                self._mark("hf_hangup")
            self.set_ind("call", 0); self.set_ind("callsetup", 0)
        elif u.startswith("ATD"):
            if len(u) < 4:
                raise ValueError("ATD without a number")
            self.ok(); self._mark("hf_dial"); self.dialed = cmd[3:].rstrip(";")
            self.outgoing_call()
        elif u == "AT+CLCC":
            if self.cind["call"]:
                self.send('+CLCC: 1,0,0,0,0,"%s",145' % self.number)
            self.ok()
        elif u.startswith("AT+CKPD="):
            self.ok(); self._mark("hsp_button")
        else:
            self.err()
            self._mark("unsupported:" + cmd)
        if not self.slc and self.hf_features is not None and self._slc_complete():
            self.slc = True
            self._mark("slc_up")

    def bia_off(self, name):
        """HFP 4.34: AT+BIA turns single indicators off; call, callsetup and callheld cannot be turned off."""
        return name not in ("call", "callsetup", "callheld") and self.bia.get(name) is False

    def threeway_both(self):
        return bool(self.features & AG_THREEWAY and self.hf_features & HF_THREEWAY)

    def hf_ind_both(self):
        return bool(self.features & AG_HF_IND and self.hf_features & HF_HF_IND)

    def _slc_complete(self):
        # HFP 4.2.1: AT+CMER ends the SLC set-up, unless both sides support three-way calling (then AT+CHLD=? follows)
        # or HF indicators (then AT+BIND=, AT+BIND=? and AT+BIND? follow). AT+BAC comes earlier (handled by then).
        if not self.cmer_on:
            return False
        if self.threeway_both() and not self.chld_test:
            return False
        if self.hf_ind_both() and not self.bind_read:
            return False
        return True

    def _after_cmer(self):
        pass

    def pump(self, timeout=0.2):
        for c in self.read_commands(timeout):
            self.handle(c)

    # ---- AG-initiated
    def codec_negotiation(self):
        """Both sides claim codec negotiation and the HF has sent AT+BAC (HFP 4.11.3 precondition)."""
        return bool(self.features & AG_CODEC_NEG and self.hf_features & HF_CODEC_NEG and self.bac_received)

    def codec_connection(self, codec_id, timeout=3.0):
        """HFP 4.11.3 codec connection set-up: send +BCS, wait for the HF's AT+BCS with the same ID.
        Returns "ok", "mismatch", "bac" (HF sent AT+BAC instead) or "timeout"."""
        self.bcs_pending, self.bcs_result = codec_id, None
        self.send("+BCS: %d" % codec_id)
        self._mark("bcs %d" % codec_id)
        end = self.clock() + timeout
        while self.bcs_result is None and self.clock() < end:
            self.pump(0.2)
        if self.bcs_result is None:
            self.bcs_pending, self.bcs_result = None, "timeout"
        return self.bcs_result

    def set_ind(self, name, value):
        # HFP TS (e.g. HFP/HF/TCA/BV-02-C): the AG does not send +CIEV for indicators that have not changed.
        if self.cind.get(name) == value:
            return
        self.cind[name] = value
        if self.cmer_on and not self.bia_off(name):
            self.send("+CIEV: %d,%d" % (IDX[name], value))
        self._mark("ciev %s=%d" % (name, value))

    def establish_slc(self, timeout=10.0):
        """Run until the HF has completed SLC setup (or timeout)."""
        end = self.clock() + timeout
        while self.clock() < end and not self.slc:
            self.pump(0.3)
        return self.slc

    def ring(self, number=None):
        if number:
            self.number = number
        self.set_ind("callsetup", 1)
        self.alert()

    def alert(self):
        """One RING (+CLIP when the HF enabled caller ID with AT+CLIP=1; HFP 4.13)."""
        self.send("RING")
        if self.clip_on:
            self.send('+CLIP: "%s",145' % self.number)
        self._last_ring = self.clock()
        self._mark("ring")

    def keep_ringing(self):
        """Repeat RING while the call is still alerting (HFP 4.13: repeated until answered or interrupted)."""
        if self.cind["callsetup"] == 1 and not self.cind["call"] and self.clock() - self._last_ring >= RING_REPEAT_S:
            self.alert()

    def outgoing_call(self):
        """HFP 4.18-4.20: the AG reports the outgoing call: callsetup 2 (dialing), 3 (alerting), then active."""
        self.set_ind("callsetup", 2)
        self.set_ind("callsetup", 3)
        self.set_ind("call", 1)
        self.set_ind("callsetup", 0)

    def activate_call(self):
        self.set_ind("call", 1)
        self.set_ind("callsetup", 0)

    def end_call(self):
        self.set_ind("call", 0)
        self.set_ind("callsetup", 0)
