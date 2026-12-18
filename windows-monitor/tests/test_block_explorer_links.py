import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class BlockExplorerLinkTests(unittest.TestCase):
    def test_accepts_curated_https_explorer(self):
        self.assertEqual(
            app.configured_block_explorer_url({"explorer_url": "https://example.org/blocks"}),
            "https://example.org/blocks",
        )

    def test_rejects_missing_or_non_https_explorer(self):
        for chain in (
            {},
            {"explorer_url": ""},
            {"explorer_url": "http://example.org"},
            {"explorer_url": "javascript:alert(1)"},
            {"explorer_url": "https:///missing-host"},
            {"explorer_url": "https://user:pass@example.org"},
        ):
            with self.subTest(chain=chain):
                self.assertIsNone(app.configured_block_explorer_url(chain))


if __name__ == "__main__":
    unittest.main()
