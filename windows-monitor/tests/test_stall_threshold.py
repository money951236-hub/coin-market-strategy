import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class StallThresholdTests(unittest.TestCase):
    def test_fast_chain_uses_ten_minute_minimum(self):
        self.assertEqual(
            app.stall_threshold_seconds({"avg_block_time": 2, "stall_multiplier": 3}),
            600,
        )

    def test_slow_chain_uses_average_interval_multiplier(self):
        self.assertEqual(
            app.stall_threshold_seconds({
                "avg_block_time": 900,
                "stall_multiplier": 3,
                "minimum_stall_seconds": 60,
            }),
            2700,
        )

    def test_configured_minimum_cannot_reduce_global_floor(self):
        self.assertEqual(
            app.stall_threshold_seconds({
                "avg_block_time": 0,
                "stall_multiplier": 1,
                "minimum_stall_seconds": 30,
            }),
            600,
        )

    def test_unconfirmed_rpc_evidence_is_labeled_as_delay_not_confirmed_halt(self):
        self.assertEqual(
            app.halt_status_label("단일 RPC만 응답 · 체인 중단 미확정, 공급자 장애 가능성 있음"),
            "블록 지연 의심 · 중단 미확정",
        )
        self.assertEqual(
            app.halt_status_label("복수 RPC 응답 과반 높이 일치 · 운영자 독립성 미검증"),
            "블록 지연 의심 · 중단 미확정",
        )
        self.assertEqual(
            app.halt_status_label("중단 의심 지속 · 640초 · RPC 근거 재확인 필요 · 체인 중단 미확정"),
            "블록 지연 의심 · 중단 미확정",
        )

    def test_confirmed_threshold_message_keeps_existing_label(self):
        self.assertEqual(
            app.halt_status_label("독립 운영자 RPC 과반 높이 일치"),
            "기준시간 이상 블록 없음",
        )

    def test_expected_terminal_height_is_detected(self):
        chain = {"terminal_height": 12345}
        self.assertTrue(app.is_expected_terminal_state(chain, 12345))
        self.assertTrue(app.is_expected_terminal_state(chain, 12346))
        self.assertFalse(app.is_expected_terminal_state(chain, 12344))

    def test_chain_without_terminal_height_is_not_marked_terminal(self):
        self.assertFalse(app.is_expected_terminal_state({}, 999999))


if __name__ == "__main__":
    unittest.main()
