"""cycle_packets.py - reads the packet capture of a connection reliability test: when each connection was asked for, came up, was
encrypted, was ready for audio and ended. Every time comes from the packets between BluForge and its radio. Standard library only."""
import struct

import conf_trace

OP_OF = {(0, 1): 2, (1, 4): 3, (0, 2): 4, (1, 2): 5}          # (direction, H4 packet type) -> HCI monitor opcode
CIPHERS = {1: "E0", 2: "AES-CCM"}
STATUS = {0x04: "the device did not answer the connection request (page timeout)", 0x05: "the pairing key was not accepted (authentication failure)",
          0x06: "the pairing key is missing on one side", 0x08: "the radio link was lost (supervision timeout)", 0x09: "the device has no free connection",
          0x0B: "the connection already existed", 0x0D: "the device refused the connection (limited resources)", 0x0E: "the device refused the connection (security)",
          0x0F: "the device refused the connection (address not accepted)", 0x10: "the device did not accept the connection in time",
          0x13: "the device ended the connection", 0x14: "the device ended the connection (low resources)", 0x15: "the device ended the connection (switching off)",
          0x16: "BluForge ended the connection", 0x22: "the device did not answer in time (link layer)", 0x3D: "the encryption check failed",
          0x3E: "the connection could not be established"}
BY_DEVICE = (0x13, 0x14, 0x15)                                # ended by the device
LOCAL = 0x16                                                  # connection ended by the local host


def why(code):
    return STATUS.get(code, "Bluetooth error code 0x%02X" % code)


def read_pcap(path):
    """Yields (unix time, monitor opcode, packet) of a pcap written by pcap_writer."""
    with open(path, "rb") as f:
        if f.read(24)[20:24] != struct.pack("<I", 201):
            raise ValueError("not a Bluetooth HCI capture")
        while True:
            h = f.read(16)
            if len(h) < 16:
                return
            sec, usec, n, _ = struct.unpack("<IIII", h)
            d = f.read(n)
            if len(d) < n:
                return
            op = OP_OF.get((d[3], d[4])) if n > 5 else None
            if op:
                yield sec + usec / 1e6, op, d[5:]


def links(frames, addr):
    """Every connection attempt between BluForge and `addr`, in time order: {asked, by, done, status, up, handle, link_type, enc, cipher, key_bits,
    ready, off_asked, closed, end, reason}. by: who asked for it, "tester" or "dut". ready: the device accepted the AVDTP OPEN of the audio stream. closed: BluForge
    asked to close the audio stream (the last AVDTP CLOSE it sent)."""
    want, out, asked, cur = bytes.fromhex(addr.replace(":", ""))[::-1], [], None, None
    dec = conf_trace.Decoder()
    h16 = lambda b: int.from_bytes(b[:2], "little") & 0xFFF  # noqa: E731
    new = lambda t, by: {"asked": t, "by": by, "done": None, "status": None, "up": None, "handle": None, "link_type": None, "enc": None, "cipher": None,  # noqa: E731
                         "key_bits": None, "ready": None, "off_asked": None, "closed": None, "end": None, "reason": None}
    for t, op, d in frames:
        dec.feed(t, op, d)
        if op == 2 and d[:2] == b"\x05\x04" and d[3:9] == want:                                  # Create Connection
            asked = new(t, "tester")
            out.append(asked)
        elif op == 2 and d[:2] == b"\x06\x04" and cur and h16(d[3:]) == cur["handle"]:           # Disconnect
            cur["off_asked"] = cur["off_asked"] or t
        elif op == 3 and d[0] == 0x04 and d[2:8] == want:                                        # Connection Request
            asked = new(t, "dut")
            out.append(asked)
        elif op == 3 and d[0] == 0x0F and d[4:6] == b"\x05\x04" and d[2] and asked:              # Create Connection refused by the radio itself
            asked.update(done=t, status=d[2])
            asked = None
        elif op == 3 and d[0] == 0x03 and d[5:11] == want:                                       # Connection Complete
            x = asked or new(None, None)
            if x is not asked:
                out.append(x)
            x.update(done=t, status=d[2])
            if d[2] == 0:
                x.update(up=t, handle=h16(d[3:]), link_type=d[11])
                cur = x
            asked = None
        elif not cur or op != 3:
            continue
        elif d[0] == 0x08 and h16(d[3:]) == cur["handle"] and d[2] == 0 and d[5] and not cur["enc"]:        # Encryption Change
            cur.update(enc=t, cipher=CIPHERS.get(d[5]))
        elif d[0] == 0x0E and d[3:5] == b"\x08\x14" and d[5] == 0 and h16(d[6:]) == cur["handle"]:          # Read Encryption Key Size
            cur["key_bits"] = cur["key_bits"] or d[8] * 8
        elif d[0] == 0x05 and d[2] == 0 and h16(d[3:]) == cur["handle"]:                                    # Disconnection Complete
            cur.update(end=t, reason=d[5])
            cur = None
    for x in dec.transactions:
        if x["signal"] == "OPEN" and x["result"] == "accept":
            k = next((k for k in out if k["up"] and k["handle"] == x["handle"] and k["up"] <= x["t_rsp"] and (k["end"] is None or x["t_rsp"] <= k["end"])), None)
            if k and k["ready"] is None:
                k["ready"] = x["t_rsp"]
        elif x["signal"] == "CLOSE" and x["initiator"] == "tester":
            for k in out:
                if k["up"] and k["handle"] == x["handle"] and k["up"] <= x["t_cmd"] and (k["end"] is None or x["t_cmd"] <= k["end"]):
                    k["closed"] = x["t_cmd"]
    return out


def _ms(a, b):
    return round((b - a) * 1000, 1) if a is not None and b is not None and b >= a else None


def add_to_cycles(rows, found):
    """Adds to every cycle what the capture shows about it. rows: the cycles of the test, with at / until (unix time at which BluForge asked for
    the connection and saw the outcome) and off_at (when BluForge asked to disconnect it again, or None). Returns the facts about the link."""
    for r in rows:
        tries = [k for k in found if k["asked"] is not None and r["at"] - 0.05 <= k["asked"] <= r["until"] + 0.05]
        k = next((k for k in reversed(found) if k["up"] and k["up"] <= r["until"] + 0.05 and (k["end"] is None or k["end"] >= r["until"] - 0.05)), None)
        mine = [x for x in tries if x["by"] == "tester"]
        r["requests"] = len(mine)
        if k:
            r["by_device"] = k["by"] == "dut"
            first = mine[0]["asked"] if mine and not r["by_device"] else k["asked"]
            secured = k["enc"] if k["enc"] and (k["ready"] is None or k["enc"] <= k["ready"]) else None
            r.update(paging_ms=_ms(first, k["up"]), security_ms=_ms(k["up"], secured), profile_ms=_ms(secured or k["up"], k["ready"]), setup_ms=_ms(first, k["ready"]))
            if k["end"] is not None:
                r["dropped"] = r["off_at"] is None or k["end"] < r["off_at"]
                r["end_reason"] = k["reason"]
                r["held_s"] = round(k["end"] - k["up"], 1)
                if not r["dropped"] and k["off_asked"] is not None and k["reason"] == LOCAL:
                    r["release_ms"] = _ms(k["off_asked"], k["end"])
                elif not r["dropped"] and k["closed"] is not None and k["reason"] in BY_DEVICE:
                    r.update(release_ms=_ms(k["closed"], k["end"]), release_by_device=True)      # many earbuds hang up once the audio is closed
        else:
            bad = [x["status"] for x in tries if x["status"]]
            if bad:
                r["hci_status"] = bad[-1]
    up = [k for k in found if k["up"]]
    pick = lambda key: next((k[key] for k in up if k[key] is not None), None)  # noqa: E731
    return {"link_type": pick("link_type"), "cipher": pick("cipher"), "key_bits": pick("key_bits"), "connections": len(up),
            "encrypted": sum(1 for k in up if k["enc"])}
