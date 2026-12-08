import json
import unittest

import hindsight_catchup as hc


class LabRootsTest(unittest.TestCase):
    cfg = {
        "mapPathToBank": {
            "/u/Code/megamp15/AUTOLAB": "autolab",
            "/u/Code/megamp15/AUTOLAB-seerr": "autolab",
            "/u/Code/QNTA360": "qnta",
            "/u/.t3/scratch": "mahir",
            "/u/Code/Other": "other",
            "/u/Code/Other/inner": "inner",
            "/u/Code/Business": "business",
        },
        "paths": {"/u/Code/Business": {"apiUrl": "https://elsewhere", "apiToken": "x"}},
    }

    def test_paths_with_their_own_server_are_left_out(self):
        roots = hc.lab_roots(self.cfg)
        self.assertNotIn("/u/Code/Business", roots)
        self.assertEqual(roots["/u/Code/QNTA360"], "qnta")

    def test_most_specific_root_wins_and_prefixes_do_not_leak(self):
        roots = hc.lab_roots(self.cfg)
        self.assertEqual(hc.bank_for("/u/Code/Other/inner/x", roots), "inner")
        self.assertEqual(hc.bank_for("/u/Code/Other", roots), "other")
        self.assertEqual(hc.bank_for("/u/Code/megamp15/AUTOLAB-seerr/a", roots), "autolab")
        self.assertIsNone(hc.bank_for("/u/Code/QNTA3600", roots))
        self.assertIsNone(hc.bank_for("/u/Code/Business/site", roots))


class OpencodeTurnsTest(unittest.TestCase):
    export = {"messages": [
        {"type": "system", "text": "ignored"},
        {"type": "user", "time": {"created": 1790122896206},
         "text": "fix it<hindsight_memory>old</hindsight_memory>"},
        {"type": "assistant", "time": {"created": 1790122897000}, "content": [
            {"type": "reasoning", "text": "thinking"},
            {"type": "text", "text": "Done."},
            {"type": "tool", "name": "bash", "state": {"input": {"command": "ls -la\nmore"}}},
        ]},
    ]}

    def test_messages_become_plugin_turns(self):
        turns = hc.opencode_turns(self.export)
        self.assertEqual([t["role"] for t in turns], ["user", "assistant", "action"])
        self.assertEqual(turns[0]["content"], "fix it")
        self.assertEqual(turns[2]["content"], "bash ls -la")
        self.assertEqual(turns[0]["timestamp"], "2026-09-23T00:21:36.206Z")

    def test_item_uses_the_plugins_document_id(self):
        item = hc.opencode_item("ses_1", hc.opencode_turns(self.export))
        self.assertEqual(item["document_id"], "conversation:ses_1")
        first = json.loads(item["content"].splitlines()[0])
        self.assertEqual(first["content"], "REF-ID: conversation:ses_1")
        self.assertIn("harness:opencode2", item["tags"])


if __name__ == "__main__":
    unittest.main()
