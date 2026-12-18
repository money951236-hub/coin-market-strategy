import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class OfficialIncidentStatusTests(unittest.TestCase):
    def test_initia_has_curated_active_official_incident(self):
        import json
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        initia = next(chain for chain in config["chains"] if chain["chain_id"] == "initia")
        incident = app.official_incident_info(initia)
        self.assertIsNotNone(incident)
        self.assertIn("보안 사고", incident["title"])
        self.assertEqual(incident["announced_at"], "2026-12-16T12:56:45Z")
        self.assertEqual(incident["source_url"], "https://x.com/initia/status/2133209890445463918")

    def test_official_incident_is_separate_from_rpc_consensus(self):
        incident = {
            "title": "공식 사고 발표",
            "reason": "프로젝트가 메인넷 중단을 발표함",
            "announced_at": "2026-12-16T12:56:45Z",
            "source_url": "https://example.org/announcement",
        }
        self.assertEqual(
            app.official_incident_status_label(incident),
            "공식 메인넷 중단 · 보안 사고",
        )
        self.assertEqual(
            app.halt_status_label("단일 RPC만 응답 · 체인 중단 미확정"),
            "블록 지연 의심 · 중단 미확정",
        )

    def test_official_incident_requires_active_status_and_https_source(self):
        base = {
            "title": "공식 사고 발표",
            "reason": "중단 발표",
            "source_url": "https://example.org/announcement",
            "status": "active",
        }
        self.assertIsNotNone(app.official_incident_info({"official_incident": base}))
        self.assertIsNone(app.official_incident_info({
            "official_incident": {**base, "status": "resolved"}
        }))
        self.assertIsNone(app.official_incident_info({
            "official_incident": {**base, "source_url": "http://example.org"}
        }))
        self.assertIsNone(app.official_incident_info({
            "official_incident": {**base, "reason": ""}
        }))

    def test_official_incident_has_highest_sort_priority_and_distinct_tag(self):
        rows = [
            ("Alpha", "블록 생성 중단 확정"),
            ("Initia", "공식 메인넷 중단 · 보안 사고"),
            ("Beta", "블록 생성 중단 의심"),
            ("Gamma", "블록 진행 확인"),
        ]
        self.assertEqual(
            [name for name, _ in sorted(rows, key=lambda row: app.chain_row_sort_key(*row))],
            ["Initia", "Alpha", "Beta", "Gamma"],
        )
        self.assertEqual(app.halt_row_tag("공식 메인넷 중단 · 보안 사고"), "official_halt")
        self.assertEqual(
            app.halt_row_tag("공식 보안 사고 · 블록 재개 관측 (공식 해제 미확인)"),
            "official_recovery",
        )

    def test_observed_block_recovery_does_not_claim_official_incident_resolved(self):
        incident = {
            "title": "공식 사고 발표",
            "reason": "중단 발표",
            "source_url": "https://example.org/announcement",
        }
        self.assertEqual(
            app.official_incident_status_label(incident, recovery_observed=True),
            "공식 보안 사고 · 블록 재개 관측 (공식 해제 미확인)",
        )


if __name__ == "__main__":
    unittest.main()
