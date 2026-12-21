#!/usr/bin/env python3
"""Extract an A2DP traffic fingerprint from a btmon (btsnoop monitor, datalink 2001) capture.

Usage: fingerprint_a2dp.py capture.btsnoop [--index 0] [--json out.json]
Reports: media packet size/interval distribution, SBC frames per packet, ACL fragmenting,
host->controller backlog, link-mode changes (sniff/active), AFH/other HCI events, reverse traffic.
"""
import argparse, json, struct, statistics as st, collections

OP_CMD, OP_EVT, OP_ACL_TX, OP_ACL_RX = 2, 3, 4, 5
EPOCH_DELTA_US = 0x00dcddb30f2f8000     # btsnoop µs since year 0 -> unix µs


def records(path):
    with open(path, "rb") as f:
        hdr = f.read(16)
        if hdr[:8] != b"btsnoop\0":
            raise SystemExit("not a btsnoop file")
        _, dlt = struct.unpack(">II", hdr[8:])
        if dlt != 2001:
            raise SystemExit("datalink %d, expected 2001 (btmon monitor)" % dlt)
        while True:
            h = f.read(24)
            if len(h) < 24:
                return
            olen, ilen, flags, drops, ts = struct.unpack(">IIIIq", h)
            data = f.read(ilen)
            yield (ts - EPOCH_DELTA_US) / 1e6, flags >> 16, flags & 0xffff, data


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100.0 * (len(xs) - 1))))] if xs else None


def dist(xs, nd=3):
    if not xs:
        return None
    return {"n": len(xs), "min": round(min(xs), nd), "p5": round(pct(xs, 5), nd), "p50": round(pct(xs, 50), nd),
            "avg": round(st.mean(xs), nd), "p95": round(pct(xs, 95), nd), "max": round(max(xs), nd),
            "stdev": round(st.pstdev(xs), nd)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("capture")
    ap.add_argument("--index", type=int, default=0)
    ap.add_argument("--json")
    a = ap.parse_args()

    tx_frames = collections.defaultdict(list)      # (handle) -> [(t, pb, len, l2cap_cid, payload)]
    rx = collections.Counter()
    rx_bytes = collections.Counter()
    events = collections.Counter()
    mode_changes = []
    cmds = collections.Counter()
    t0 = None
    for t, idx, op, d in records(a.capture):
        if idx != a.index:
            continue
        t0 = t0 or t
        if op == OP_ACL_TX and len(d) >= 4:
            hf, ln = struct.unpack("<HH", d[:4])
            tx_frames[hf & 0x0fff].append((t, (hf >> 12) & 3, ln, d[4:]))
        elif op == OP_ACL_RX and len(d) >= 4:
            hf, ln = struct.unpack("<HH", d[:4])
            cid = struct.unpack("<H", d[6:8])[0] if ((hf >> 12) & 3) in (0, 2) and len(d) >= 8 else None
            rx[cid] += 1
            rx_bytes[cid] += ln
        elif op == OP_EVT and d:
            code = d[0]
            events[code] += 1
            if code == 0x14 and len(d) >= 8:      # Mode Change: status, handle, mode, interval
                _, h, mode, iv = struct.unpack("<BHBH", d[2:8])
                mode_changes.append({"t": round(t - t0, 3), "mode": {0: "active", 2: "sniff"}.get(mode, mode),
                                     "interval_ms": round(iv * 0.625, 2)})
        elif op == OP_CMD and len(d) >= 2:
            cmds[struct.unpack("<H", d[:2])[0]] += 1

    out = {"capture": a.capture, "index": a.index, "links": []}
    for handle, frs in tx_frames.items():
        # Reassemble L2CAP SDUs: PB=0/2 start, PB=1 continuation.
        sdus, cur = [], None
        for t, pb, ln, payload in frs:
            if pb in (0, 2):
                if cur:
                    sdus.append(cur)
                cur = {"t": t, "frags": 1, "data": bytearray(payload), "frag_lens": [ln]}
            elif cur:
                cur["frags"] += 1
                cur["data"] += payload
                cur["frag_lens"].append(ln)
        if cur:
            sdus.append(cur)
        by_cid = collections.defaultdict(list)
        for s in sdus:
            if len(s["data"]) >= 4:
                by_cid[struct.unpack("<H", s["data"][2:4])[0]].append(s)
        # The media channel: the dynamic CID carrying the most bytes.
        media_cid = max(by_cid, key=lambda c: sum(len(s["data"]) for s in by_cid[c]))
        media = by_cid[media_cid]
        ts = [s["t"] for s in media]
        gaps = [(b - a_) * 1000 for a_, b in zip(ts, ts[1:])]
        sizes = [len(s["data"]) - 4 for s in media]            # L2CAP payload (AVDTP header + media payload)
        frames_per_pkt, bitpools = [], collections.Counter()
        for s in media:
            p = bytes(s["data"][4:])
            if len(p) >= 13:
                cc = p[0] & 0x0f
                off = 12 + 4 * cc
                if off < len(p):
                    frames_per_pkt.append(p[off] & 0x0f)    # SBC media payload header: number of frames
                    if off + 3 < len(p) and p[off + 1] == 0x9c:
                        bitpools[p[off + 3]] += 1
        dur = ts[-1] - ts[0] if len(ts) > 1 else 0
        total = sum(sizes)
        bursts = sum(1 for g in gaps if g < 1.0)
        link = {
            "handle": handle, "media_cid": media_cid, "duration_s": round(dur, 2),
            "media_packets": len(media), "packets_per_s": round(len(media) / dur, 2) if dur else None,
            "payload_kbps": round(total * 8 / dur / 1000, 2) if dur else None,
            "l2cap_payload_bytes": dist(sizes, 1),
            "interval_ms": dist(gaps),
            "back_to_back_pct": round(100.0 * bursts / len(gaps), 1) if gaps else None,
            "acl_fragments_per_packet": dict(collections.Counter(s["frags"] for s in media)),
            "acl_fragment_sizes": dict(collections.Counter(l for s in media for l in s["frag_lens"]).most_common(5)),
            "sbc_frames_per_packet": dict(collections.Counter(frames_per_pkt)),
            "sbc_bitpool": dict(bitpools),
            "other_tx_channels": {c: len(v) for c, v in by_cid.items() if c != media_cid},
        }
        out["links"].append(link)
    out["rx_from_headset"] = {"packets_by_cid": {str(k): v for k, v in rx.items()},
                              "bytes_by_cid": {str(k): v for k, v in rx_bytes.items()}}
    out["link_mode_changes"] = mode_changes
    out["hci_events"] = {"0x%02x" % k: v for k, v in sorted(events.items())}
    out["hci_commands"] = {"0x%04x" % k: v for k, v in cmds.most_common(15)}
    txt = json.dumps(out, indent=2)
    if a.json:
        open(a.json, "w").write(txt + "\n")
    print(txt)


if __name__ == "__main__":
    main()
