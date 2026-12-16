import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
import explorer_progression as diagnostic


class ExplorerProgressionTests(unittest.TestCase):
    def test_parse_height_accepts_only_non_negative_integer_text(self):
        self.assertEqual(diagnostic.parse_height(" 12345\n"), 12345)
        for value in ("", "-1", "1.2", "1e3", "height=12"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                diagnostic.parse_height(value)

    def test_summary_detects_increase_only_from_successful_samples(self):
        samples = [
            {"sources": {"DGB": {
                "kissmyhash": {"ok": True, "height": 100},
                "chainz": {"ok": True, "height": 99},
            }}},
            {"sources": {"DGB": {
                "kissmyhash": {"ok": False, "height": None},
                "chainz": {"ok": True, "height": 101},
            }}},
            {"sources": {"DGB": {
                "kissmyhash": {"ok": True, "height": 102},
                "chainz": {"ok": True, "height": 102},
            }}},
        ]
        result = diagnostic.summarize_progression(samples)
        self.assertEqual(result["DGB"]["kissmyhash"]["successful_samples"], 2)
        self.assertTrue(result["DGB"]["kissmyhash"]["height_increased"])
        self.assertEqual(result["DGB"]["kissmyhash"]["height_delta"], 2)
        self.assertTrue(result["DGB"]["both_explorers_confirm_progression"])
        self.assertEqual(result["DGB"]["chainz"]["first_height"], 99)
        self.assertEqual(result["DGB"]["chainz"]["last_height"], 102)
        self.assertEqual(result["DGB"]["final_source_height_delta"], 0)

    def test_summary_does_not_claim_increase_for_one_sample_or_all_errors(self):
        samples = [
            {"sources": {"DGB": {
                "kissmyhash": {"ok": True, "height": 500},
                "chainz": {"ok": False, "height": None},
            }}}
        ]
        result = diagnostic.summarize_progression(samples)
        self.assertFalse(result["DGB"]["kissmyhash"]["height_increased"])
        self.assertIsNone(result["DGB"]["kissmyhash"]["height_delta"])
        self.assertFalse(result["DGB"]["both_explorers_confirm_progression"])
        self.assertIsNone(result["DGB"]["chainz"]["last_height"])
        self.assertIsNone(result["DGB"]["final_source_height_delta"])


if __name__ == "__main__":
    unittest.main()
