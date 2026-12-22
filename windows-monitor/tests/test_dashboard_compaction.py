import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class DashboardCompactionTests(unittest.TestCase):
    def test_dashboard_columns_expand_ticker_without_squeezing_status(self):
        widths = app.dashboard_column_widths(1080)
        self.assertGreaterEqual(widths["ticker"], 260)
        self.assertGreaterEqual(widths["status"], 110)
        self.assertGreaterEqual(widths["detail"], 180)
        self.assertEqual(sum(widths.values()), 1080)

    def test_dashboard_columns_remain_usable_at_narrow_width(self):
        widths = app.dashboard_column_widths(700)
        self.assertGreaterEqual(widths["ticker"], 220)
        self.assertGreaterEqual(widths["status"], 110)
        self.assertGreaterEqual(widths["detail"], 180)

    def test_status_labels_are_short_but_distinguish_halt_stages(self):
        self.assertEqual(app.compact_dashboard_status("블록 생성 중단 의심"), "중단 의심")
        self.assertEqual(app.compact_dashboard_status("블록 생성 60분 지연 · 중단 미확정"), "지연 · 미확정")
        self.assertEqual(app.compact_dashboard_status("블록 생성 중단 확정"), "중단 확정")
        self.assertEqual(app.compact_dashboard_status("공식 메인넷 중단"), "공식 중단")

    def test_normal_status_labels_are_short(self):
        self.assertEqual(app.compact_dashboard_status("블록 진행 확인"), "정상 진행")
        self.assertEqual(app.compact_dashboard_status("진행 확인 대기"), "확인 대기")
        self.assertEqual(app.compact_dashboard_status("RPC 연결 확인 필요"), "RPC 확인 필요")

    def test_activity_limited_status_is_explicit(self):
        self.assertEqual(app.compact_dashboard_status("거래활동 확인 불가"), "거래활동 미확인")


    def test_dashboard_exposes_duplicate_operator_warning(self):
        chain = {
            "rpc_endpoints": [
                "https://btc.publicnode.com",
                "https://bsc.publicnode.com",
            ],
            "rpc_endpoint_providers": {
                "https://btc.publicnode.com": "publicnode_allnodes",
                "https://bsc.publicnode.com": "publicnode_allnodes",
            },
        }
        self.assertEqual(app.compact_rpc_provider_audit(chain), "동일 운영사 중복")

    def test_dashboard_exposes_unknown_provider_without_claiming_independence(self):
        chain = {
            "rpc_endpoints": ["https://rpc-a.example", "https://rpc-b.example"],
            "rpc_endpoint_providers": {},
        }
        self.assertEqual(app.compact_rpc_provider_audit(chain), "운영사 미확인 2")

    def test_single_endpoint_does_not_add_provider_audit_noise(self):
        chain = {"rpc_endpoints": ["https://rpc.example"]}
        self.assertEqual(app.compact_rpc_provider_audit(chain), "")

    def test_detail_is_single_line_and_bounded(self):
        result = app.compact_dashboard_detail("블록 진행 확인 · height 123 변화 없음 600초")
        self.assertEqual(result, "height 123 정체 600초")
        multiline = app.compact_dashboard_detail("블록 진행 확인 · 높이 123\nRPC 2/2")
        self.assertEqual(multiline, "높이 123 RPC 2/2")
        long_result = app.compact_dashboard_detail("상세 " + "x" * 300, max_chars=40)
        self.assertEqual(len(long_result), 40)
        self.assertTrue(long_result.endswith("…"))


if __name__ == "__main__":
    unittest.main()
