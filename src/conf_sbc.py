#!/usr/bin/env python3
"""
conf_sbc.py - SBC codec capability / configuration decoding and the A2DP Sink mandatory-support check.

The SBC Codec Specific Information Element is 4 octets (A2DP specification, SBC codec section; bit layout identical
to BlueZ's a2dp-codecs.h):

  octet 0  b7 16 kHz  b6 32 kHz  b5 44.1 kHz  b4 48 kHz | b3 Mono  b2 Dual Channel  b1 Stereo  b0 Joint Stereo
  octet 1  b7 4 blocks  b6 8  b5 12  b4 16             | b3 4 subbands  b2 8 subbands | b1 SNR  b0 Loudness
  octet 2  minimum bitpool       octet 3  maximum bitpool  (valid range 2..250)

In a CAPABILITY several bits of a field may be set; in a CONFIGURATION exactly one bit per field.
For a Sink the specification makes every value of every field mandatory except 16 and 32 kHz.
"""
FREQ = ((0x80, 16000), (0x40, 32000), (0x20, 44100), (0x10, 48000))
MODE = ((0x08, "mono"), (0x04, "dual"), (0x02, "stereo"), (0x01, "joint"))
BLOCKS = ((0x80, 4), (0x40, 8), (0x20, 12), (0x10, 16))
SUBBANDS = ((0x08, 4), (0x04, 8))
ALLOC = ((0x02, "snr"), (0x01, "loudness"))

SNK_MANDATORY = {
    "freq": {44100, 48000},
    "mode": {"mono", "dual", "stereo", "joint"},
    "blocks": {4, 8, 12, 16},
    "subbands": {4, 8},
    "allocation": {"snr", "loudness"},
}
BITPOOL_MIN, BITPOOL_MAX = 2, 250


def _bits(byte, table):
    return [v for bit, v in table if byte & bit]


def decode(info):
    """SBC information element (capability or configuration) -> dict of lists + bitpool range, or None."""
    if info is None or len(info) < 4:
        return None
    b0, b1, lo, hi = info[0], info[1], info[2], info[3]
    return {"freq": _bits(b0, FREQ), "mode": _bits(b0, MODE), "blocks": _bits(b1, BLOCKS),
            "subbands": _bits(b1, SUBBANDS), "allocation": _bits(b1, ALLOC),
            "bitpool_min": lo, "bitpool_max": hi, "raw": bytes(info[:4]).hex()}


def check_sink_capabilities(caps):
    """Mandatory-support check for a Sink's SBC capability. Returns (problems, notes) - problems fail the test."""
    problems, notes = [], []
    if caps is None:
        return ["no SBC capability element"], notes
    for field, need in SNK_MANDATORY.items():
        missing = sorted(need - set(caps[field]), key=str)
        if missing:
            problems.append("%s: mandatory value(s) not supported: %s" % (field, ", ".join(str(m) for m in missing)))
    if caps["bitpool_min"] < BITPOOL_MIN or caps["bitpool_max"] > BITPOOL_MAX:
        problems.append("bitpool range %d-%d is outside %d-%d" % (caps["bitpool_min"], caps["bitpool_max"],
                                                                  BITPOOL_MIN, BITPOOL_MAX))
    if caps["bitpool_min"] > caps["bitpool_max"]:
        problems.append("minimum bitpool %d is above maximum %d" % (caps["bitpool_min"], caps["bitpool_max"]))
    optional = sorted({16000, 32000} & set(caps["freq"]))
    if optional:
        notes.append("also supports optional %s Hz" % ", ".join(str(f) for f in optional))
    return problems, notes


def check_configuration(conf, caps=None):
    """A configuration must pick exactly one value per field, a sane bitpool, and (if caps known) stay within them."""
    problems = []
    if conf is None:
        return ["no SBC configuration element"]
    for field in ("freq", "mode", "blocks", "subbands", "allocation"):
        if len(conf[field]) != 1:
            problems.append("%s: configuration selects %d values (must be exactly one)" % (field, len(conf[field])))
        elif caps is not None and conf[field][0] not in caps[field]:
            problems.append("%s: configured %s is not in the DUT's capabilities" % (field, conf[field][0]))
    if not (BITPOOL_MIN <= conf["bitpool_min"] <= conf["bitpool_max"] <= BITPOOL_MAX):
        problems.append("bitpool %d-%d is invalid" % (conf["bitpool_min"], conf["bitpool_max"]))
    elif caps is not None and (conf["bitpool_min"] < caps["bitpool_min"] or conf["bitpool_max"] > caps["bitpool_max"]):
        problems.append("bitpool %d-%d is outside the DUT's %d-%d" % (conf["bitpool_min"], conf["bitpool_max"],
                                                                      caps["bitpool_min"], caps["bitpool_max"]))
    return problems
