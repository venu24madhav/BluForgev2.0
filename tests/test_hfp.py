import random
import socket
import unittest
import _path  # noqa: F401
import hfp_ag as h


class Fake:
    """Minimal link: collects what the gateway sends."""
    def __init__(self, chunks=(), exc=None):
        self.sent, self.chunks, self.exc = [], list(chunks), exc
    def settimeout(self, t): pass
    def send(self, b): self.sent.append(b)
    def recv(self, n):
        if self.exc:
            raise self.exc
        if self.chunks:
            return self.chunks.pop(0)
        raise socket.timeout()


class HfpTests(unittest.TestCase):
    def test_normal_command_exchange(self):
        ag = h.AudioGateway(Fake([b"AT+BRSF=21\r"]))
        ag.pump(0.1)
        self.assertEqual(ag.hf_features, 21)
        self.assertIn(b"+BRSF", b"".join(ag.link.sent))
        self.assertIn(b"OK", b"".join(ag.link.sent))

    def test_malformed_commands_answer_error_and_never_raise(self):
        ag = h.AudioGateway(Fake())
        for cmd in ("AT+VGS=", "AT+VGM=x", "AT+BRSF=", "AT+BRSF=abc", "AT+BCS=", "AT+CMER=", "AT+BAC=,,", "AT+CKPD=", "", "AT", "ATD"):
            ag.handle(cmd)
        self.assertTrue(any("malformed" in e[1] for e in ag.events))

    def test_timeout_is_not_an_error(self):
        self.assertEqual(h.AudioGateway(Fake()).read_commands(0.05), [])

    def test_real_socket_error_is_reported(self):
        with self.assertRaises(h.HfpError):
            h.AudioGateway(Fake(exc=ConnectionResetError("reset"))).read_commands(0.05)

    def test_link_closed_by_peer_is_reported(self):
        with self.assertRaises(h.HfpError):
            h.AudioGateway(Fake([b""])).read_commands(0.05)

    def test_partial_command_is_buffered_until_complete(self):
        ag = h.AudioGateway(Fake([b"AT+CI", b"ND?\r"]))
        self.assertEqual(ag.read_commands(0.05), [])
        self.assertEqual(ag.read_commands(0.05), ["AT+CIND?"])

    def test_at_fuzz_never_raises(self):
        rng = random.Random(9)
        alphabet = "ATD+=?,;0123456789CIMERBSGHLVNPX \"x-"
        for _ in range(20000):
            cmd = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 24)))
            h.AudioGateway(Fake()).handle(cmd)

    def test_call_flow_state(self):
        ag = h.AudioGateway(Fake())
        ag.handle("AT+BRSF=%d" % h.HF_CLIP)
        ag.handle("AT+CMER=3,0,0,1")
        self.assertTrue(ag.slc)
        ag.handle("ATA")
        self.assertTrue(ag.answered)
        ag.handle("AT+CHUP")
        self.assertTrue(ag.hung_up)



def _slc(chunks=(), hf=h.HF_CLIP | h.HF_CODEC_NEG, bac="1,2"):
    ag = h.AudioGateway(Fake(list(chunks)))
    ag.handle("AT+BRSF=%d" % hf)
    if bac:
        ag.handle("AT+BAC=" + bac)
    ag.handle("AT+CMER=3,0,0,1")
    ag.link.sent.clear()
    return ag


class HfpSpecRules(unittest.TestCase):
    """Rules from HFP v1.10 / HFP.TS that the gateway must follow."""

    def test_ag_offers_codec_negotiation(self):
        self.assertTrue(h.AudioGateway(Fake()).features & h.AG_CODEC_NEG)

    def test_no_ciev_for_unchanged_indicator(self):          # HFP/HF/TCA/BV-02-C expected outcome
        ag = _slc()
        ag.ring()
        ag.handle("ATA")
        ag.link.sent.clear()
        ag.end_call()
        sent = b"".join(ag.link.sent)
        self.assertIn(b"+CIEV: 2,0", sent)                    # call 1 -> 0
        self.assertNotIn(b"+CIEV: 3,0", sent)                 # callsetup was already 0

    def test_clip_only_after_hf_enables_it(self):
        ag = _slc()
        ag.ring("+15551234567")
        self.assertNotIn(b"+CLIP", b"".join(ag.link.sent))
        ag = _slc()
        ag.handle("AT+CLIP=1")
        ag.ring("+15551234567")
        self.assertIn(b'+CLIP: "+15551234567"', b"".join(ag.link.sent))

    def test_ring_repeats_while_alerting(self):
        ag = _slc()
        ag.ring()
        ag._last_ring -= h.RING_REPEAT_S
        ag.keep_ringing()
        self.assertEqual(b"".join(ag.link.sent).count(b"RING"), 2)
        ag.handle("ATA")
        ag._last_ring -= h.RING_REPEAT_S
        ag.keep_ringing()
        self.assertEqual(b"".join(ag.link.sent).count(b"RING"), 2)

    def test_codec_connection_ok(self):
        ag = _slc([b"AT+BCS=2\r"])
        self.assertTrue(ag.codec_negotiation())
        self.assertEqual(ag.codec_connection(2, 1.0), "ok")
        sent = b"".join(ag.link.sent)
        self.assertIn(b"+BCS: 2", sent)
        self.assertIn(b"OK", sent)
        self.assertEqual(ag.codec, 2)

    def test_codec_connection_wrong_id_is_error(self):
        ag = _slc([b"AT+BCS=1\r"])
        self.assertEqual(ag.codec_connection(2, 1.0), "mismatch")
        self.assertIn(b"ERROR", b"".join(ag.link.sent))

    def test_codec_connection_ended_by_bac(self):
        ag = _slc([b"AT+BAC=1\r"])
        self.assertEqual(ag.codec_connection(2, 1.0), "bac")
        self.assertEqual(ag.hf_codecs, [1])

    def test_codec_connection_timeout(self):
        self.assertEqual(_slc().codec_connection(2, 0.3), "timeout")

    def test_no_negotiation_without_bac_or_hf_bit(self):
        self.assertFalse(_slc(bac=None).codec_negotiation())
        self.assertFalse(_slc(hf=h.HF_CLIP, bac="1").codec_negotiation())

    def test_hf_bcc_is_accepted(self):
        ag = _slc()
        ag.handle("AT+BCC")
        self.assertTrue(ag.hf_bcc)
        self.assertIn(b"OK", b"".join(ag.link.sent))

    def test_feature_names(self):
        self.assertEqual(h.hf_feature_names(671), ["EC/NR", "three-way calling", "caller ID", "voice recognition",
                                                   "remote volume", "codec negotiation", "eSCO S4"])


if __name__ == "__main__":
    unittest.main()
