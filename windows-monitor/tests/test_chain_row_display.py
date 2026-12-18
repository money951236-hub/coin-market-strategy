import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class ChainRowDisplayTests(unittest.TestCase):
    def test_normal_rows_sort_alphabetically_case_insensitive(self):
        rows = [("zeta", ""), ("Alpha", ""), ("beta", "")]
        self.assertEqual(
            sorted(rows, key=lambda row: app.chain_row_sort_key(*row)),
            [("Alpha", ""), ("beta", ""), ("zeta", "")],
        )

    def test_confirmed_halt_is_above_suspected_halt(self):
        rows = [
            ("Alpha", "블록 생성 중단 의심"),
            ("Zulu", "블록 생성 중단 확정"),
            ("Beta", "블록 진행 확인"),
        ]
        self.assertEqual(
            [name for name, _ in sorted(rows, key=lambda row: app.chain_row_sort_key(*row))],
            ["Zulu", "Alpha", "Beta"],
        )

    def test_halt_colors_only_apply_to_suspicion_and_confirmation(self):
        self.assertEqual(app.halt_row_tag("블록 생성 중단 의심"), "halt_suspected")
        self.assertEqual(app.halt_row_tag("블록 생성 중단 확정"), "halt_confirmed")
        self.assertEqual(app.halt_row_tag("블록 지연 · 중단 미확정"), "")
        self.assertEqual(app.halt_row_tag("블록 진행 확인"), "")


if __name__ == "__main__":
    unittest.main()
