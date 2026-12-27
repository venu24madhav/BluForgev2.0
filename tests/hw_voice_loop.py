#!/usr/bin/env python3
"""Two-radio check of the HFP audio delay measurement on real hardware (NOT part of the automatic suite: it transmits and uses
two radios of this unit). Radio A is the phone, exactly as in the HFP test. Radio B stands in for a headset: it sends every
received voice packet straight back, after an extra delay that is known. The measured round trip must grow by that extra
delay; with no extra delay it is BluForge's own share of the figure (both radios, both directions, the voice codec).
Usage: sudo python3 hw_voice_loop.py A_HCI B_HCI [codec ...]     Exit 0 = pass."""
import collections
import json
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import types

import _path  # noqa: F401
import conf_station
import hfp_voice

EXTRA_MS = (0, 60, 0)
TOLERANCE_MS = 15                # the radios' own buffers settle differently on every connection


def address(n):
    return re.search(r"BD Address: ([0-9A-F:]{17})", subprocess.run(["hciconfig", "hci%d" % n], capture_output=True,
                                                                     text=True).stdout).group(1)


def headset(addr, codec, extra, ready, stop, err):
    s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_SCO)
    try:
        if codec != "CVSD":
            s.setsockopt(274, 11, struct.pack("H", 3))
        s.bind(addr.encode())
        s.listen(1)
        s.settimeout(15)
        ready.set()
        c, _ = s.accept()
        c.settimeout(0.002)
        q = collections.deque()
        while not stop.is_set():
            try:
                d = c.recv(1024)
                if not d:
                    break
                q.append((time.time() + extra, d))
            except (socket.timeout, BlockingIOError):
                pass
            while q and q[0][0] <= time.time():
                c.send(q.popleft()[1])
        c.close()
    except OSError as e:
        err.append(str(e))
    finally:
        ready.set()
        s.close()


def once(a, b, codec, extra):
    st = types.SimpleNamespace(local=a, addr=b)
    ready, stop, err = threading.Event(), threading.Event(), []
    t = threading.Thread(target=headset, args=(b, codec, extra / 1000.0, ready, stop, err), daemon=True)
    t.start()
    ready.wait(5)
    time.sleep(0.3)
    cap = {}
    # a real headset keeps its control connection open; without one the kernel drops the radio link after a few seconds
    hold = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP)
    hold.bind((a, 0))
    hold.settimeout(10)
    hold.connect((b, 1))
    sco, ms, _mtu = conf_station.HfpStation.sco_open(st, codec, 10)
    try:
        ex = conf_station.HfpStation.sco_exchange(st, sco, codec, hfp_voice.PROBE_S + 0.4,
                                                  stream=hfp_voice.probe_stream(codec), cap=cap)
    finally:
        stop.set()
        sco.close()
        t.join(3)
        hold.close()
    r = hfp_voice.round_trip(codec, cap)
    r.update(codec=codec, extra_ms=extra, link_ms=ms, tx_pct=ex["tx_pct"], packet_status=ex["packet_status"], packets=ex["packets"], headset_error=err)
    return r


def main():
    a, b = address(int(sys.argv[1])), address(int(sys.argv[2]))
    ok = True
    for codec in sys.argv[3:] or ["CVSD", "mSBC"]:
        got = []
        for extra in EXTRA_MS:
            got.append(once(a, b, codec, extra))
            print(json.dumps(got[-1]), flush=True)
            time.sleep(3)                    # the radio link of the last call closes
        good = all(g["ms"] is not None for g in got)
        if good:
            own = [g["ms"] - g["extra_ms"] for g in got]
            good = max(own) - min(own) <= TOLERANCE_MS
            print("%s: BluForge's own share %.0f ms (%.0f to %.0f)" % (codec, sum(own) / len(own), min(own), max(own)))
        print("%s: %s" % (codec, "PASS" if good else "FAIL"))
        ok = ok and good
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
