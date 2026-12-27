"""The web page without a browser: no duplicate element ids, every id the scripts ask for exists, the HTML is well formed, and the Classic
tab's live panel keeps its few headline numbers and two main charts in view with everything else under a fold (`<details>`)."""
import os
import re
import unittest
from html.parser import HTMLParser

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "static")
VOID = {"meta", "link", "br", "hr", "img", "input", "col", "area", "base", "source", "track", "wbr"}


def read(name):
    with open(os.path.join(STATIC, name), encoding="utf-8") as f:
        return f.read()


class Tree(HTMLParser):
    """Records, for every element with an id, the ids and tags of the elements it sits inside."""
    def __init__(self):
        super().__init__()
        self.stack, self.found, self.errors = [], {}, []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get("id"):
            self.found.setdefault(a["id"], []).append({"tag": tag, "inside_tags": [t for t, _ in self.stack], "inside_ids": [i for _, i in self.stack if i]})
        if tag not in VOID:
            self.stack.append((tag, a.get("id")))

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if not self.stack or self.stack[-1][0] != tag:
            self.errors.append((tag, [t for t, _ in self.stack[-3:]]))
        else:
            self.stack.pop()


class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = read("index.html")
        cls.tree = Tree()
        cls.tree.feed(cls.html)

    def test_the_html_is_well_formed(self):
        self.assertEqual((self.tree.errors, self.tree.stack), ([], []))

    def test_no_element_id_is_used_twice(self):
        self.assertEqual({i: len(v) for i, v in self.tree.found.items() if len(v) > 1}, {})

    def test_every_id_the_scripts_ask_for_exists(self):
        for js in ("app.js", "classic.js", "quick.js"):
            src = read(js)
            used = set(re.findall(r'\$\("([A-Za-z0-9_:-]+)"\)', src)) | set(re.findall(r'getElementById\("([A-Za-z0-9_:-]+)"\)', src))
            self.assertGreater(len(used), 20 if js != "quick.js" else 15, js)
            self.assertEqual(sorted(u for u in used if u not in self.tree.found), [], js)

    def test_the_headline_tiles_have_their_value_elements(self):
        for tile in ("c_hs", "c_hd", "c_hj", "c_hr"):                       # setTile() writes to <id>_v
            self.assertIn(tile, self.tree.found)
            self.assertIn(tile + "_v", self.tree.found)
            self.assertIn(tile, self.tree.found[tile + "_v"][0]["inside_ids"])
        self.assertIn("c_h_note", self.tree.found)

    def test_the_live_panel_shows_the_headline_and_two_charts_and_folds_the_rest_away(self):
        f = self.tree.found
        for shown in ("c_headline", "c_hs", "c_hd", "c_hj", "c_hr", "c_h_note", "c_ch_dly", "c_ch_rssi"):
            self.assertNotIn("details", f[shown][0]["inside_tags"], shown)
        self.assertEqual(f["c_more"][0]["tag"], "details")
        self.assertNotIn("open", re.search(r'<details[^>]*id="c_more"[^>]*>', self.html).group(0))          # closed until the user asks
        for folded in ("c_live", "c_ch_kbps", "c_ch_jit", "c_l_dly", "c_l_lq", "c_l_xr", "c_l_keys"):
            self.assertIn("c_more", f[folded][0]["inside_ids"], folded)
        order = [self.html.index('id="%s"' % i) for i in ("c_headline", "c_ch_dly", "c_more")]
        self.assertEqual(order, sorted(order))

    def test_the_device_is_found_and_connected_before_its_type_and_the_test(self):
        at = [self.html.index(x) for x in ("Classic radio (BR/EDR)</legend>", "<legend>Devices</legend>", "<legend>Device under test</legend>",
                                           "Type of device</legend>", "</span> Test</legend>", 'id="c_console"')]
        self.assertEqual(at, sorted(at))
        for i in ("c_dev", "c_reserve", "c_scan", "c_devTable", "c_addr", "c_pair", "c_connect", "c_dut", "c_step_state"):
            self.assertNotIn("details", self.tree.found[i][0]["inside_tags"], i)

    def test_advanced_section_has_no_comparison_panel(self):
        self.assertIn("<legend>Advanced Settings: A2DP</legend>", self.html)
        self.assertIn("<legend>Advanced Settings: AVRCP</legend>", self.html)
        for gone in ("Extra tests", "Compare two A2DP tests", "c_cmp_", "loadSeries"):
            self.assertNotIn(gone, self.html)
            self.assertNotIn(gone, read("classic.js"))

    def test_every_test_shows_its_own_settings_and_the_log_is_always_visible(self):
        self.assertEqual(re.findall(r'name="q_test" value="(\w+)"', self.html), ["a2dp", "avrcp", "hfp", "cycle"])
        step3 = self.html[self.html.index("</span> Test</legend>"):self.html.index('id="q_run"')]
        for i in ("q_a2dp_opts", "c_extra", "c_a2_start", "av_group", "av_start", "q_cycle_opts", "c_cy_n", "c_cy_gap"):
            self.assertIn('id="%s"' % i, step3)
        self.assertRegex(read("quick.js"), r'\["c_extra", "a2dp"\], \["av_group", "avrcp"\], \["q_cycle_opts", "cycle"\]')
        for i in ("c_console", "c_jobsTable"):
            f = self.tree.found[i][0]
            self.assertNotIn("details", f["inside_tags"], i)
            for hidden in ("c_extra", "av_group", "c_live_group", "q_run"):
                self.assertNotIn(hidden, f["inside_ids"], i)

    def test_the_reliability_test_is_started_with_the_same_values_as_before(self):
        self.assertIn('params = { addr: a, count: $("c_cy_n").value.trim(), gap: $("c_cy_gap").value.trim() };', read("quick.js"))
        self.assertIn('cycle: "c_cycle"', read("quick.js"))

    def test_removed_panels_leave_no_dead_references_and_hfp_steps_still_show(self):
        for gone in ("HFP checks, one by one", "HFP single call", "AVRCP manual tools", "Engineer tools", "Advanced options", "test-case catalogue", 'id="av_trace"', 'id="hf_', 'id="c_hf_', 'id="c_w_', "data-plr"):
            self.assertNotIn(gone, self.html)
        ids = set(re.findall(r'id="([^"]+)"', self.html))
        for js in ("classic.js", "quick.js"):
            src = read(js)
            used = set(re.findall(r'\$\("([A-Za-z0-9_]+)"\)', src)) - set(re.findall(r'\.id = "([^"]+)"', src))
            self.assertEqual(sorted(used - ids), [], js)                                                     # a missing element stops the whole script
        lists = re.search(r"const needReserved = \[(.*?)\];\s*const stopsStream = \[(.*?)\];", read("classic.js"), re.S)
        self.assertEqual(sorted(set(re.findall(r'"(\w+)"', lists.group(1) + lists.group(2))) - ids), [])
        self.assertIn('guided("c_hfp_conformance")', read("conformance.js"))                                 # step 3 needs these steps on screen

    def test_avrcp_checks_always_record_the_packets(self):
        self.assertNotIn("no_trace", read("conformance.js"))                                                 # the report and the PCAP need them

    def test_recent_job_history_can_be_cleared_from_the_screen_only(self):
        self.assertIn("history_clear", self.tree.found)
        body = re.search(r"function clearHistory\(.*?\n  \}\n", read("app.js"), re.S).group(0)
        self.assertNotIn("/api/", body)                                                                      # nothing is deleted on the unit

    def test_a2dp_settings_have_no_limits_or_setup_fields(self):
        for gone in ("c_a2_act", "c_a2_xr", "c_a2_dc", "c_a2_rssi", "c_a2_dly", "c_a2_jit", "c_a2_fw", "c_a2_dist", "c_a2_note"):
            self.assertNotIn('"%s"' % gone, self.html + read("classic.js"))
        for kept in ("c_a2_dur", "c_a2_src", "c_a2_codec", "c_a2_runs", "c_a2_lvl", "c_a2_start"):
            self.assertIn(kept, self.tree.found)

    def test_packet_captures_can_be_cleared_from_the_screen_only(self):
        self.assertIn("snCaps_clear", self.tree.found)
        body = re.search(r"function clearCaptures\(.*?\n  \}\n", read("app.js"), re.S).group(0)
        self.assertNotIn("/api/", body)
        self.assertIn("!c.running", body)                                                                    # a capture still being recorded stays listed

    def test_the_script_redraws_the_charts_when_the_fold_opens(self):
        self.assertRegex(read("classic.js"), r'\$\("c_more"\)\.addEventListener\("toggle", drawAll\)')

    def test_the_headline_never_colours_or_judges_delay_and_jitter(self):
        # no universal limit exists for them, so the tiles state the numbers and are never green: only the signal tile (an objective range) is
        body = re.search(r"function headlineFor\(.*?\n  \}\n", read("classic.js"), re.S).group(0)
        statements = re.findall(r"out\.(?:delay|jitter) = \{[^}]*\}", body)
        self.assertGreaterEqual(len(statements), 4)
        for st in statements:
            self.assertNotIn('cls: "ok"', st)
            for word in ("PASS", "FAIL", "good", "bad", "healthy", "normal"):
                self.assertNotIn(word, st)


if __name__ == "__main__":
    unittest.main()
