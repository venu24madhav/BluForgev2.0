#!/usr/bin/env python3
"""
hfp_at.py - syntax of the AT commands a Hands-Free unit (HF) may send to the Audio Gateway (AG).

    check(cmd) -> (ok, name, why)     ok True = well formed, False = malformed, None = not an HFP command (vendor or
                                      unknown: reported, not judged)

Rules: HFP section 4.34 (AT capabilities re-used from 3GPP 27.007 / ITU V.250 and the Bluetooth-defined ones) and
the procedures of chapter 4 that define each command's values. Only what the HF sends is listed; the AG's result
codes are BluForge's own output.
"""
import re

# name -> (regex on the upper-cased command, rule in plain words)
_N = r"\d{1,5}"
RULES = [
    ("AT+BRSF", r"^AT\+BRSF=\d{1,10}$", "AT+BRSF=<HF supported features, decimal bitmap>"),
    ("AT+BAC", r"^AT\+BAC=\d{1,3}(,\d{1,3})*$", "AT+BAC=<codec ID>[,<codec ID>...]"),
    ("AT+CIND=?", r"^AT\+CIND=\?$", "AT+CIND=?"),
    ("AT+CIND?", r"^AT\+CIND\?$", "AT+CIND?"),
    ("AT+CMER", r"^AT\+CMER=3,0,0,[01]$", "AT+CMER=3,0,0,<0|1> (mode 3, indicator reporting on or off)"),
    ("AT+CHLD=?", r"^AT\+CHLD=\?$", "AT+CHLD=?"),
    ("AT+CHLD", r"^AT\+CHLD=([0-4]|[12]\d)$", "AT+CHLD=<0|1|1x|2|2x|3|4>"),
    ("AT+BIND=?", r"^AT\+BIND=\?$", "AT+BIND=?"),
    ("AT+BIND?", r"^AT\+BIND\?$", "AT+BIND?"),
    ("AT+BIND", r"^AT\+BIND=%s(,%s)*$" % (_N, _N), "AT+BIND=<indicator ID>[,<indicator ID>...]"),
    ("AT+BIEV", r"^AT\+BIEV=%s,\d{1,10}$" % _N, "AT+BIEV=<indicator ID>,<value>"),
    ("AT+BIA", r"^AT\+BIA=[01]?(,[01]?)*$", "AT+BIA=[<0|1>][,[<0|1>]...]"),
    ("AT+VGS", r"^AT\+VGS=0?(\d|1[0-5])$", "AT+VGS=<0-15>"),  # V.250 decimal constant: a leading 0 is allowed
    ("AT+VGM", r"^AT\+VGM=0?(\d|1[0-5])$", "AT+VGM=<0-15>"),  # V.250 decimal constant: a leading 0 is allowed
    ("AT+CLIP", r"^AT\+CLIP=[01]$", "AT+CLIP=<0|1>"),
    ("AT+CCWA", r"^AT\+CCWA=[01]$", "AT+CCWA=<0|1>"),
    ("AT+CMEE", r"^AT\+CMEE=[01]$", "AT+CMEE=<0|1>"),
    ("AT+NREC", r"^AT\+NREC=0$", "AT+NREC=0 (the HF can only switch the AG's EC/NR off)"),
    ("AT+BVRA", r"^AT\+BVRA=[0-2]$", "AT+BVRA=<0|1|2>"),
    ("AT+BCS", r"^AT\+BCS=\d{1,3}$", "AT+BCS=<codec ID>"),
    ("AT+BCC", r"^AT\+BCC$", "AT+BCC"),
    ("ATA", r"^ATA$", "ATA"),
    ("AT+CHUP", r"^AT\+CHUP$", "AT+CHUP"),
    ("ATD>", r"^ATD>\d{1,10};$", "ATD><memory location>;"),
    ("ATD", r"^ATD[0-9*#+ABCD]{1,32};$", "ATD<number>; (digits, *, #, +, A-D, ending in ;)"),
    ("AT+BLDN", r"^AT\+BLDN$", "AT+BLDN"),
    ("AT+CLCC", r"^AT\+CLCC$", "AT+CLCC"),
    ("AT+COPS=3,0", r"^AT\+COPS=3,0$", "AT+COPS=3,0"),
    ("AT+COPS?", r"^AT\+COPS\?$", "AT+COPS?"),
    ("AT+CNUM", r"^AT\+CNUM$", "AT+CNUM"),
    ("AT+VTS", r"^AT\+VTS=[0-9*#A-D]$", "AT+VTS=<one DTMF code>"),
    ("AT+BINP", r"^AT\+BINP=1$", "AT+BINP=1"),
    ("AT+BTRH?", r"^AT\+BTRH\?$", "AT+BTRH?"),
    ("AT+BTRH", r"^AT\+BTRH=[0-2]$", "AT+BTRH=<0|1|2>"),
]
_COMPILED = [(n, re.compile(rx), rule) for n, rx, rule in RULES]

# vendor extensions seen on real headsets (Apple, Plantronics, ...): reported, not judged
VENDOR = ("AT+XAPL", "AT+IPHONEACCEV", "AT+XEVENT", "AT+APLSIRI", "AT+APLEFM", "AT+CSRSF", "AT+CSRBATT", "AT+ANDROID")
HSP = ("AT+CKPD",)


def _base(text):
    """'AT+CHLD=?' -> 'AT+CHLD', 'ATD>1;' -> 'ATD', 'ATA' -> 'ATA'."""
    m = re.match(r"^(AT\+[A-Z]+|ATD|ATA)", text)
    return m.group(1) if m else None


def check(cmd):
    """(ok, name, why). ok True: well formed; False: an HFP command with wrong syntax; None: not judged."""
    u = (cmd or "").strip().upper()
    for n in VENDOR:
        if u.startswith(n):
            return None, n, "vendor-specific command (not part of HFP; not judged)"
    for n in HSP:
        if u.startswith(n):
            return None, n, "Headset Profile command (not part of HFP; not judged)"
    base = _base(u)
    cands = [(n, rx, rule) for n, rx, rule in _COMPILED if _base(n) == base] if base else []
    if not cands:
        return None, u[:16] or "(empty)", "not an HFP command"
    for n, rx, rule in cands:
        if rx.match(u):
            return True, n, rule
    return False, base, "expected %s" % " or ".join(rule for _n, _rx, rule in cands)


def codec_list(cmd):
    """AT+BAC=1,2 -> [1, 2] (None if malformed)."""
    m = re.match(r"^AT\+BAC=(\d{1,3}(?:,\d{1,3})*)$", (cmd or "").strip().upper())
    return [int(x) for x in m.group(1).split(",")] if m else None
