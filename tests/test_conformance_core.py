"""Conformance core: catalogue integrity, test-suite title import, SBC checks and the HCI/L2CAP/AVDTP trace decoder.
Hardware-free: the trace tests build HCI monitor frames byte by byte from the Core / AVDTP layouts."""
import json
import os
import struct
import tempfile
import unittest

import _path  # noqa: F401
import conf_catalog as cat
import conf_sbc as sbc
import conf_trace as tr
import conf_ts_import as tsi

DUT = "5C:35:89:B4:55:93"


# ------------------------------------------------------------------------------------------- frame builder
def ev_conn_complete(h, addr):
    body = bytes([0]) + struct.pack("<H", h) + bytes(reversed(bytes.fromhex(addr.replace(":", "")))) + bytes([1, 0])
    return tr.MON_EVENT, bytes([tr.EVT_CONN_COMPLETE, len(body)]) + body


def ev_disconn(h, reason=0x13):
    body = bytes([0]) + struct.pack("<H", h) + bytes([reason])
    return tr.MON_EVENT, bytes([tr.EVT_DISCONN_COMPLETE, len(body)]) + body


def acl(h, frm, data, pb=0x2):
    op = tr.MON_ACL_TX if frm == "tester" else tr.MON_ACL_RX
    return op, struct.pack("<HH", h | (pb << 12), len(data)) + data


def l2(cid, data):
    return struct.pack("<HH", len(data), cid) + data


def l2sig(code, ident, data):
    return l2(1, bytes([code, ident]) + struct.pack("<H", len(data)) + data)


def av(label, mtype, sig, params=b""):
    mt = {"command": 0, "general_reject": 1, "accept": 2, "reject": 3}[mtype]
    return bytes([(label << 4) | mt, tr.SIGNAL_IDS[sig]]) + params


SBC_CAPS_FULL = bytes([0xFF, 0xFF, 2, 53])               # every SBC value + bitpool 2-53
CAPS = bytes([1, 0, 7, 6, 0x00, 0x00]) + SBC_CAPS_FULL + bytes([8, 0])
CONF = bytes([1, 0, 7, 6, 0x00, 0x00, 0x21, 0x15, 2, 53])   # 44.1 kHz joint, 16 blocks 8 subbands loudness


class Session:
    """Builds a realistic tester-initiated A2DP session on handle 0x0b."""

    def __init__(self, h=0x0B):
        self.h, self.t, self.frames = h, 100.0, []
        self.sig_dut, self.sig_tester = 0x0041, 0x0040        # DUT-side / tester-side CIDs of the signalling chan
        self.med_dut, self.med_tester = 0x0043, 0x0042

    def add(self, op_payload):
        self.t += 0.01
        self.frames.append((self.t, op_payload[0], op_payload[1]))

    def tx(self, cid, data, **k):
        self.add(acl(self.h, "tester", l2(cid, data), **k))

    def rx(self, cid, data, **k):
        self.add(acl(self.h, "dut", l2(cid, data), **k))

    def open_channel(self, ident, init_cid, resp_cid, initiator="tester"):
        other = "dut" if initiator == "tester" else "tester"
        self.add(acl(self.h, initiator, l2sig(tr.L2_CONN_REQ, ident, struct.pack("<HH", 0x19, init_cid))))
        self.add(acl(self.h, other, l2sig(tr.L2_CONN_RSP, ident, struct.pack("<HHHH", resp_cid, init_cid, 1, 0))))
        self.add(acl(self.h, other, l2sig(tr.L2_CONN_RSP, ident, struct.pack("<HHHH", resp_cid, init_cid, 0, 0))))

    def standard(self, start_reject=False):
        self.add(ev_conn_complete(self.h, DUT))
        self.open_channel(1, self.sig_tester, self.sig_dut)
        self.tx(self.sig_dut, av(1, "command", "DISCOVER"))
        self.rx(self.sig_tester, av(1, "accept", "DISCOVER", bytes([1 << 2, 0x08, (2 << 2) | 0x02, 0x08])))
        self.tx(self.sig_dut, av(2, "command", "GET_ALL_CAPABILITIES", bytes([1 << 2])))
        self.rx(self.sig_tester, av(2, "accept", "GET_ALL_CAPABILITIES", CAPS))
        self.tx(self.sig_dut, av(3, "command", "SET_CONFIGURATION", bytes([1 << 2, 3 << 2]) + CONF))
        self.rx(self.sig_tester, av(3, "accept", "SET_CONFIGURATION"))
        self.tx(self.sig_dut, av(4, "command", "OPEN", bytes([1 << 2])))
        self.rx(self.sig_tester, av(4, "accept", "OPEN"))
        self.open_channel(2, self.med_tester, self.med_dut)
        self.tx(self.sig_dut, av(5, "command", "START", bytes([1 << 2])))
        if start_reject:
            self.rx(self.sig_tester, av(5, "reject", "START", bytes([1 << 2, 0x31])))
            return self
        self.rx(self.sig_tester, av(5, "accept", "START"))
        for i in range(10):
            self.tx(self.med_dut, bytes([0x80, 0x60]) + struct.pack(">H", i) + bytes(60))
        self.rx(self.sig_tester, av(9, "command", "DELAYREPORT", bytes([3 << 2]) + struct.pack(">H", 1500)))
        self.tx(self.sig_dut, av(9, "accept", "DELAYREPORT"))
        self.tx(self.sig_dut, av(6, "command", "SUSPEND", bytes([1 << 2])))
        self.rx(self.sig_tester, av(6, "accept", "SUSPEND"))
        self.tx(self.sig_dut, av(7, "command", "CLOSE", bytes([1 << 2])))
        self.rx(self.sig_tester, av(7, "accept", "CLOSE"))
        self.add(acl(self.h, "tester", l2sig(tr.L2_DISCONN_REQ, 3, struct.pack("<HH", self.med_dut, self.med_tester))))
        self.add(acl(self.h, "dut", l2sig(tr.L2_DISCONN_RSP, 3, struct.pack("<HH", self.med_dut, self.med_tester))))
        return self

    def decode(self):
        d = tr.Decoder()
        for t, op, p in self.frames:
            d.feed(t, op, p)
        return d


# ------------------------------------------------------------------------------------------- catalogue
class Catalogue(unittest.TestCase):
    def test_catalogue_is_consistent(self):
        self.assertEqual(cat.validate(), [])

    def test_every_procedure_is_used_by_at_least_one_test_case(self):
        for p, d in cat.PROCEDURES.items():
            if d.get("extra"):
                self.assertTrue(d.get("extra_note"), p)         # an extra check must say why it has no SIG test case
                self.assertEqual(cat.tests_for_procedure(p), [], p)
            else:
                self.assertTrue(cat.tests_for_procedure(p), p)

    def test_bi_cases_are_never_claimed(self):
        for e in cat.all_tests():
            if e["kind"] == "BI":
                self.assertEqual(e["procedures"], [], e["id"])
                self.assertEqual(e["automation"], "not_supported")

    def test_avdtp_signals_match_the_published_titles(self):
        # checked against the titles in AVDTP.TS.p23 / TCRL p50: ACP numbers are even, INT numbers odd, in pairs per signal
        for tid, sig in (("AVDTP/SNK/ACP/SIG/SMG/BV-18-C", "START"), ("AVDTP/SNK/ACP/SIG/SMG/BV-06-C", "DISCOVER"),
                         ("AVDTP/SNK/INT/SIG/SMG/BV-05-C", "DISCOVER"), ("AVDTP/SNK/ACP/SIG/SMG/BV-26-C", "GET_ALL_CAPABILITIES"),
                         ("AVDTP/SNK/ACP/SIG/SMG/BV-22-C", "SUSPEND"), ("AVDTP/SNK/INT/SIG/SMG/BV-19-C", "CLOSE")):
            self.assertEqual(cat.get(tid)["signal"], sig, tid)
        self.assertEqual(cat.get("AVDTP/SNK/ACP/SIG/SMG/BV-12-C")["procedures"], [])    # Get Configuration
        self.assertEqual(cat.get("AVDTP/SNK/ACP/SIG/SMG/BV-34-C")["procedures"], [])    # Reconfigure following Open

    def test_catalogue_is_the_current_official_sink_list(self):
        ids = set(cat.CATALOG)
        self.assertEqual(len(ids), 159)
        a2dp = [i for i in ids if i.startswith("A2DP/SNK/")]
        avdtp = [i for i in ids if i.startswith("AVDTP/SNK/")]
        self.assertEqual((len(a2dp), len(avdtp)), (62, 95))
        self.assertEqual(len([i for i in ids if i.startswith("IOPT/")]), 2)
        # the retired interoperability forms must be gone
        for old in ("A2DP/SNK/SET/BV-01-I", "A2DP/SNK/SUS/BV-01-I", "A2DP/SNK/REL/BV-01-I", "A2DP/SNK/AS/BV-01-I",
                    "A2DP/SNK/CC/BV-01-I", "A2DP/SNK/SDP/BV-02-I", "A2DP/SNK/AS/BV-02-I"):
            self.assertNotIn(old, ids)
        self.assertIn("A2DP/SNK/SET/BV-01-C", ids)

    def test_coverage_is_honest(self):
        for e in cat.all_tests():
            self.assertIn(e["coverage"], ("full", "partial", "none"), e["id"])
            self.assertEqual(e["coverage"] == "none", not e["procedures"], e["id"])
            if e["coverage"] == "partial":
                self.assertTrue(e["note"], e["id"])                 # a partial case must say what part
            if e["coverage"] == "none":
                self.assertTrue(e["reason"], e["id"])
        # cases that need the audio output, a custom SDP record or each SBC setting are never claimed
        for tid in ("A2DP/SNK/SC/BV-01-C", "A2DP/SNK/CGSIT/SFC/BV-02-C", "A2DP/SNK/CC/BV-07-C", "A2DP/SNK/AS/BV-03-C"):
            self.assertEqual(cat.get(tid)["coverage"], "none", tid)
        # the AS/BV-01 SBC streaming test also judges the sink's audio output, so BluForge covers it only in part
        self.assertEqual(cat.get("A2DP/SNK/AS/BV-01-C")["coverage"], "partial")

    def test_summary_counts_add_up(self):
        s = cat.summary()
        self.assertEqual(s["total"], sum(v["total"] for v in s["by_suite"].values()))
        self.assertGreater(s["covered"], 40)

    def test_overrides_are_validated_and_applied(self):
        import copy
        saved = copy.deepcopy(cat.CATALOG)
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
                json.dump({"_comment": "x", "A2DP/SNK/SET/BV-01-C": {"procedures": ["avdtp_tester_setup"],
                                                                       "reviewed_by": "qa", "ts_rev": "A2DP.TS.p22"}}, f)
            self.assertEqual(cat.load_overrides(f.name), 1)
            e = cat.get("A2DP/SNK/SET/BV-01-C")
            self.assertEqual((e["mapping"], e["procedures"], e["reviewed"]["by"]), ("exact", ["avdtp_tester_setup"], "qa"))
            for bad in ({"A2DP/SNK/AVP/BI-01-C": {"procedures": ["sdp_record"]}},
                        {"A2DP/SNK/SET/BV-01-C": {"procedures": ["nope"]}}, {"not an id": {}}):
                with open(f.name, "w") as g:
                    json.dump(bad, g)
                with self.assertRaises(ValueError, msg=str(bad)):
                    cat.load_overrides(f.name)
            os.unlink(f.name)
        finally:
            cat.CATALOG.clear()
            cat.CATALOG.update(saved)


class TsImport(unittest.TestCase):
    TEXT = (" ▪ Revision: AVDTP.TS.p22\n ▪ Revision Date: 2025-02-18\n"
            "AVDTP/SNK/ACP/SIG/SMG/BV-06-C [Stream discover – ACP] ............ 33\n"
            "AVDTP/SNK/ACP/SIG/SMG/BV-18-C [Start a Streaming\n   procedure – ACP] ..... 40\n"
            "AVDTP/SNK/ACP/SIG/SMG/BV-08-C [Get All capabilities – ACP] ..... 34\n"
            "AVDTP/SNK/ACP/SIG/SMG/BV-06-C [Stream discover – ACP]\n"            # body repeat: first one wins
            "AVDTP/SNK/ACP/SIG/SMG/BV-99-C [Brand new case] ..... 99\n")

    def test_parse_titles_wrap_and_revision(self):
        titles, meta = tsi.parse(self.TEXT)
        self.assertEqual(titles["AVDTP/SNK/ACP/SIG/SMG/BV-18-C"], "Start a Streaming procedure – ACP")
        self.assertEqual(meta, {"revision": "AVDTP.TS.p22", "date": "2025-02-18"})
        self.assertEqual(len(titles), 4)

    def test_merge_adds_unknown_ids_and_checks_derived_mappings(self):
        import copy
        saved = copy.deepcopy(cat.CATALOG)
        try:
            titles, _ = tsi.parse(self.TEXT)
            n_t, n_a = cat.merge_imported(titles)
            self.assertEqual((n_t, n_a), (3, 1))
            self.assertEqual(cat.get("AVDTP/SNK/ACP/SIG/SMG/BV-99-C")["automation"], "not_supported")
            chk = {c["id"]: c["ok"] for c in cat.derived_mapping_check()}
            self.assertTrue(chk["AVDTP/SNK/ACP/SIG/SMG/BV-06-C"])
            self.assertTrue(chk["AVDTP/SNK/ACP/SIG/SMG/BV-18-C"])
            self.assertFalse(chk["AVDTP/SNK/ACP/SIG/SMG/BV-08-C"])        # title says "All capabilities"
            self.assertIsNone(chk["AVDTP/SNK/ACP/SIG/SMG/BV-16-C"])       # no title imported
        finally:
            cat.CATALOG.clear()
            cat.CATALOG.update(saved)

    def test_cli_writes_a_local_file(self):
        with tempfile.TemporaryDirectory() as d:
            src, out = os.path.join(d, "t.txt"), os.path.join(d, "o.json")
            with open(src, "w") as f:
                f.write(self.TEXT)
            import copy
            saved = copy.deepcopy(cat.CATALOG)
            try:
                self.assertEqual(tsi.main([src, "-o", out, "--replace"]), 0)
            finally:
                cat.CATALOG.clear()
                cat.CATALOG.update(saved)
            self.assertEqual(len(tsi.load(out)), 4)
            self.assertEqual(tsi.load_meta(out)[0]["revision"], "AVDTP.TS.p22")
            self.assertEqual(tsi.load(os.path.join(d, "missing.json")), {})


# ------------------------------------------------------------------------------------------- SBC
class Sbc(unittest.TestCase):
    def test_full_sink_capability_passes(self):
        caps = sbc.decode(SBC_CAPS_FULL)
        self.assertEqual(caps["blocks"], [4, 8, 12, 16])
        self.assertEqual(sbc.check_sink_capabilities(caps)[0], [])
        self.assertIn("16000", sbc.check_sink_capabilities(caps)[1][0])

    def test_missing_mandatory_values_fail(self):
        caps = sbc.decode(bytes([0x51, 0x15, 2, 53]))     # 32/48 kHz joint only, 16 blocks, 8 subbands, loudness
        probs, _ = sbc.check_sink_capabilities(caps)
        text = " ".join(probs)
        for w in ("44100", "mono", "dual", "stereo", "blocks", "subbands", "snr"):
            self.assertIn(w, text)

    def test_bitpool_range_checks(self):
        caps = sbc.decode(bytes([0xFF, 0xFF, 1, 251]))
        self.assertTrue(any("bitpool" in p for p in sbc.check_sink_capabilities(caps)[0]))

    def test_configuration_must_be_single_valued_and_within_caps(self):
        caps = sbc.decode(SBC_CAPS_FULL)
        good = sbc.decode(bytes([0x21, 0x15, 2, 53]))
        self.assertEqual(good["freq"], [44100])
        self.assertEqual((good["blocks"], good["subbands"], good["allocation"]), ([16], [8], ["loudness"]))
        self.assertEqual(sbc.check_configuration(good, caps), [])
        self.assertTrue(sbc.check_configuration(sbc.decode(bytes([0x31, 0x15, 2, 53])), caps))    # two frequencies
        self.assertTrue(sbc.check_configuration(sbc.decode(bytes([0x21, 0x15, 2, 60])), caps))    # bitpool > caps

    def test_engine_transport_info_keeps_the_raw_configuration(self):
        import bluforge_classic as bc

        class Bz:
            def transport(self, addr):
                return "/org/bluez/hci1/dev_X/sep1/fd0", {"State": "idle", "Codec": 0, "UUID": "x",
                                                         "Configuration": bytes([0x21, 0x15, 2, 53]), "Delay": 1500}
        t = bc.transport_info(Bz(), DUT)
        self.assertEqual((t["codec"], t["config_hex"], t["delay_ms"]), ("SBC", "21150235", 150.0))
        self.assertEqual(sbc.check_configuration(sbc.decode(bytes.fromhex(t["config_hex"]))), [])

    def test_engine_sbc_decode_uses_the_spec_bit_order(self):
        import bluforge_classic as bc
        d = bc.decode_sbc(bytes([0x21, 0x15, 2, 53]))
        self.assertEqual((d["blocks"], d["subbands"], d["allocation"]), (16, 8, "loudness"))
        self.assertEqual(d["bitrate_kbps_max"], 328.0)       # the well-known SBC "high quality" 44.1 kHz rate


# ------------------------------------------------------------------------------------------- trace decoder
class TraceDecoder(unittest.TestCase):
    def test_full_tester_initiated_session(self):
        d = Session().standard().decode()
        self.assertEqual(d.problems, [])
        self.assertEqual(d.handles_of(DUT), [0x0B])
        sig = d.avdtp_channels(DUT, "signalling")
        med = d.avdtp_channels(DUT, "media")
        self.assertEqual((len(sig), len(med)), (1, 1))
        self.assertEqual(sig[0]["initiator"], "tester")
        self.assertEqual(med[0]["media"]["tester_pkts"], 10)
        self.assertEqual(med[0]["media"]["non_rtp"], 0)
        self.assertEqual(med[0]["closed_by"], "tester")
        sigs = [(x["signal"], x["initiator"], x["result"]) for x in d.txs(DUT)]
        self.assertEqual(sigs, [("DISCOVER", "tester", "accept"), ("GET_ALL_CAPABILITIES", "tester", "accept"),
                                ("SET_CONFIGURATION", "tester", "accept"), ("OPEN", "tester", "accept"),
                                ("START", "tester", "accept"), ("DELAYREPORT", "dut", "accept"),
                                ("SUSPEND", "tester", "accept"), ("CLOSE", "tester", "accept")])
        disc = d.txs(DUT, "DISCOVER")[0]["rsp"]["seps"]
        self.assertEqual(disc, [{"seid": 1, "in_use": False, "media_type": 0, "tsep": "SNK"},
                                {"seid": 2, "in_use": True, "media_type": 0, "tsep": "SNK"}])
        caps = d.txs(DUT, "GET_ALL_CAPABILITIES")[0]["rsp"]["capabilities"]
        self.assertEqual([c["name"] for c in caps], ["MEDIA_TRANSPORT", "MEDIA_CODEC", "DELAY_REPORTING"])
        self.assertEqual(caps[1]["codec"], {"media_type": 0, "codec_type": 0, "info": SBC_CAPS_FULL.hex()})
        self.assertEqual(d.txs(DUT, "DELAYREPORT")[0]["cmd"]["delay_ms"], 150.0)
        self.assertEqual(d.txs(DUT, "SET_CONFIGURATION")[0]["cmd"]["acp_seid"], 1)

    def test_reject_carries_the_error(self):
        d = Session().standard(start_reject=True).decode()
        st = d.txs(DUT, "START")[0]
        self.assertEqual((st["result"], st["rsp"]["error"], st["rsp"]["seid"]), ("reject", "BAD_STATE", 1))

    def test_acl_fragmentation_is_reassembled(self):
        s = Session()
        s.add(ev_conn_complete(s.h, DUT))
        s.open_channel(1, s.sig_tester, s.sig_dut)
        s.tx(s.sig_dut, av(1, "command", "GET_ALL_CAPABILITIES", bytes([1 << 2])))
        pdu = l2(s.sig_tester, av(1, "accept", "GET_ALL_CAPABILITIES", CAPS))
        s.add(acl(s.h, "dut", pdu[:7], pb=0x2))
        s.add(acl(s.h, "dut", pdu[7:12], pb=0x1))
        s.add(acl(s.h, "dut", pdu[12:], pb=0x1))
        d = s.decode()
        self.assertEqual(d.problems, [])
        self.assertEqual(d.txs(DUT, "GET_ALL_CAPABILITIES")[0]["result"], "accept")
        self.assertEqual(len(d.txs(DUT, "GET_ALL_CAPABILITIES")[0]["rsp"]["capabilities"]), 3)

    def test_avdtp_fragmentation_is_reassembled(self):
        s = Session()
        s.add(ev_conn_complete(s.h, DUT))
        s.open_channel(1, s.sig_tester, s.sig_dut)
        s.tx(s.sig_dut, av(4, "command", "GET_CAPABILITIES", bytes([1 << 2])))
        body = CAPS
        s.rx(s.sig_tester, bytes([(4 << 4) | (1 << 2) | 2, 3, tr.SIGNAL_IDS["GET_CAPABILITIES"]]) + body[:4])
        s.rx(s.sig_tester, bytes([(4 << 4) | (2 << 2) | 2]) + body[4:9])
        s.rx(s.sig_tester, bytes([(4 << 4) | (3 << 2) | 2]) + body[9:])
        d = s.decode()
        self.assertEqual(d.problems, [])
        self.assertEqual([c["name"] for c in d.txs(DUT, "GET_CAPABILITIES")[0]["rsp"]["capabilities"]],
                         ["MEDIA_TRANSPORT", "MEDIA_CODEC", "DELAY_REPORTING"])

    def test_dut_initiated_channel_directions(self):
        s = Session()
        s.add(ev_conn_complete(s.h, DUT))
        s.open_channel(7, 0x0050, 0x0060, initiator="dut")      # DUT opens: its CID 0x50, ours 0x60
        s.rx(0x0060, av(1, "command", "DISCOVER"))              # DUT -> tester: our CID
        s.tx(0x0050, av(1, "accept", "DISCOVER", bytes([1 << 2, 0x00])))
        d = s.decode()
        x = d.txs(DUT, "DISCOVER", initiator="dut")
        self.assertEqual(len(x), 1)
        self.assertEqual(x[0]["rsp"]["seps"][0]["tsep"], "SRC")
        self.assertEqual(d.avdtp_channels(DUT, "signalling")[0]["initiator"], "dut")

    def test_link_loss_closes_channels_and_unanswered_commands_are_listed(self):
        s = Session()
        s.add(ev_conn_complete(s.h, DUT))
        s.open_channel(1, s.sig_tester, s.sig_dut)
        s.tx(s.sig_dut, av(1, "command", "DISCOVER"))
        s.add(ev_disconn(s.h))
        d = s.decode()
        self.assertEqual(d.avdtp_channels(DUT)[0]["closed_by"], "link-loss")
        self.assertEqual(len(tr.unanswered(d.txs(DUT))), 1)

    def test_link_up_before_capture_uses_the_single_avdtp_handle(self):
        s = Session().standard()
        s.frames = s.frames[1:]                                 # no Connection Complete in the trace
        self.assertEqual(s.decode().handles_of(DUT), [0x0B])

    def test_garbage_never_raises(self):
        import random
        rng = random.Random(7)
        d = tr.Decoder()
        for i in range(4000):
            op = rng.choice([tr.MON_EVENT, tr.MON_ACL_TX, tr.MON_ACL_RX, 2])
            d.feed(i, op, bytes(rng.getrandbits(8) for _ in range(rng.randint(0, 40))))
        self.assertGreater(d.frames, 0)

    def test_btsnoop_round_trip(self):
        s = Session().standard()
        with tempfile.TemporaryDirectory() as dd:
            p = os.path.join(dd, "x.btsnoop")
            tr.write_btsnoop(p, [(t, op, 3, pl) for t, op, pl in s.frames])
            d = tr.decode_file(p, index=3)
            self.assertEqual(len(d.txs(DUT)), 8)
            self.assertEqual(len(list(tr.read_btsnoop(p, index=4))), 0)
            with open(p, "r+b") as f:
                f.write(b"notsnoop")
            with self.assertRaises(ValueError):
                list(tr.read_btsnoop(p))


if __name__ == "__main__":
    unittest.main()
