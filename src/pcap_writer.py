"""pcap_writer.py - records HCI packets in a file that Wireshark opens directly.

Format: classic pcap, link type 201 (LINKTYPE_BLUETOOTH_HCI_H4_WITH_PHDR). Each record is
    4 bytes, big-endian: direction (0 = sent to the controller, 1 = received from it)
    then the H4 packet itself: one indicator byte (1 command, 2 ACL, 4 event) and the HCI packet.
Wireshark, tshark and the other pcap tools decode it as Bluetooth HCI, including every LE Advertising Report
(address, RSSI, advertising data) the controller handed to the host.

This is what the controller REPORTED, not the radio packets themselves: there is no channel number, no CRC and no
link-layer framing, because the controller does not pass those to the host. Standard library only.

Every record goes out in one write() call, so a file that is being written is always readable up to its last whole
record (Wireshark simply stops there). The file is created exclusively and is never overwritten.
"""
import os
import struct
import threading
import time

LINKTYPE_BLUETOOTH_HCI_H4_WITH_PHDR = 201
DIR_SENT, DIR_RECV = 0, 1
SNAPLEN = 65535
# pcap global header, little-endian, microsecond timestamps: magic, version 2.4, tz 0, sigfigs 0, snaplen, link type
GLOBAL_HEADER = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, SNAPLEN, LINKTYPE_BLUETOOTH_HCI_H4_WITH_PHDR)


class PcapWriter:
    """Append-only pcap writer. max_bytes=0 means no limit; past the limit write() returns False and `full` is set."""

    def __init__(self, path, max_bytes=0):
        self.path = path
        self.max_bytes = int(max_bytes or 0)
        self.packets = 0
        self.bytes = len(GLOBAL_HEADER)
        self.full = False
        self._lock = threading.Lock()
        self._fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o644)
        try:
            self._put(GLOBAL_HEADER)
        except OSError:
            os.close(self._fd)
            self._fd = None
            raise

    def _put(self, data):
        view = memoryview(data)
        while view:
            n = os.write(self._fd, view)
            view = view[n:]

    def write(self, direction, packet, ts=None):
        """Add one packet. Returns True if it was written."""
        if not packet:
            return False
        ts = time.time() if ts is None else ts
        sec = int(ts)
        usec = int((ts - sec) * 1_000_000)
        n = len(packet) + 4
        rec = struct.pack("<IIII", sec, usec, n, n) + struct.pack(">I", direction & 1) + packet
        with self._lock:
            if self._fd is None or self.full:
                return False
            if self.max_bytes and self.bytes + len(rec) > self.max_bytes:
                self.full = True
                return False
            self._put(rec)
            self.packets += 1
            self.bytes += len(rec)
            return True

    def tap(self, direction, packet):
        """Signature of HciSocket.tap."""
        self.write(direction, packet)

    def close(self):
        with self._lock:
            if self._fd is not None:
                try:
                    os.close(self._fd)
                finally:
                    self._fd = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


# ------------------------------------------------------------------ one Classic run, from the kernel's HCI monitor
H4_OF = {2: (DIR_SENT, 1), 3: (DIR_RECV, 4), 4: (DIR_SENT, 2), 5: (DIR_RECV, 2), 6: (DIR_SENT, 3), 7: (DIR_RECV, 3)}   # monitor opcode
# Where secrets sit: HCI command opcode or event code -> (first byte, one past the last) of the parameters to blank
SECRET_CMD = {0x040B: (6, 22), 0x040D: (6, None), 0x0C11: (1, None), 0x0430: (6, None), 0x0445: (6, None), 0x2017: (0, 16),
              0x2019: (12, 28), 0x201A: (2, 18)}
SECRET_EVT = {0x15: (1, None), 0x18: (6, 22)}
SECRET_CC = (0x0C57, 0x0C7D, 0x2017)      # Command Complete of: read local OOB data (both forms), LE encrypt
SMP_CIDS, SMP_KEYS = (6, 7), (0x06, 0x08, 0x0A)     # pairing channel; encryption, identity and signing keys


def without_keys(opcode, p):
    """The packet with link keys, PIN codes and pairing keys replaced by zeros (same length), so a capture can be handed on."""
    a = b = None
    if opcode == 2 and len(p) > 3:
        hit = SECRET_CMD.get(p[0] | p[1] << 8)
        if hit:
            a, b = 3 + hit[0], 3 + hit[1] if hit[1] else None
    elif opcode == 3 and len(p) > 2:
        hit = SECRET_EVT.get(p[0])
        if hit:
            a, b = 2 + hit[0], 2 + hit[1] if hit[1] else None
        elif p[0] == 0x0E and len(p) > 6 and (p[3] | p[4] << 8) in SECRET_CC:
            a = 6
    elif opcode in (4, 5) and len(p) > 9 and (p[1] >> 4) & 3 != 1 and (p[6] | p[7] << 8) in SMP_CIDS and p[8] in SMP_KEYS:
        a = 9
    if a is None or a >= len(p):
        return p
    b = len(p) if b is None else min(b, len(p))
    return bytes(p[:a]) + bytes(b - a) + bytes(p[b:])


def _snoop(data):
    """(record header, monitor opcode, unix time in microseconds, payload) of each packet in a BTSnoop file (HCI monitor), as bytes."""
    if data[:8] != b"btsnoop\0" or data[12:16] != b"\x00\x00\x07\xd1":
        raise ValueError("not a BTSnoop file of the HCI monitor")
    o = 16
    while o + 24 <= len(data):
        n, flags, ts = struct.unpack(">4xII4xq", data[o:o + 24])
        if o + 24 + n > len(data):
            return
        yield data[o:o + 24], flags & 0xFFFF, ts - 0x00DCDDB30F2F8000, data[o + 24:o + 24 + n]
        o += 24 + n


def snoop_without_keys(data):
    """The same BTSnoop file with every key blanked. Messages between programs and the kernel (opcode 14 and up) can carry keys too: all blank."""
    return data[:16] + b"".join(h + (without_keys(op, p) if op < 14 else bytes(len(p))) for h, op, _t, p in _snoop(data))


def snoop_to_pcap(data):
    """A profile run's BTSnoop capture as a pcap for Wireshark: every HCI packet, with every key blanked."""
    out = [GLOBAL_HEADER]
    for _h, op, us, p in _snoop(data):
        if op in H4_OF:
            way, kind = H4_OF[op]
            n = len(p) + 5
            out.append(struct.pack("<IIII", us // 1000000, us % 1000000, n, n) + struct.pack(">IB", way, kind) + without_keys(op, p))
    return b"".join(out)


class RunCapture:
    """The packet capture of one Classic run. A full or failing disk ends the capture, never the test."""

    def __init__(self, path, max_bytes=0):
        self.name = os.path.basename(path)
        self.w = PcapWriter(path, max_bytes)
        self.error = None

    def frame(self, opcode, payload, ts_ns):
        way = H4_OF.get(opcode)
        if way is None or self.error:
            return
        try:
            self.w.write(way[0], bytes([way[1]]) + without_keys(opcode, bytes(payload)), ts_ns / 1e9)
        except OSError as e:
            self.error = str(e)

    def close(self):
        self.w.close()

    def report(self):
        return {"file": self.name, "packets": self.w.packets, "bytes": self.w.bytes, "complete": not (self.w.full or self.error)}
