import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class ChainRowDisplayTests(unittest.TestCase):
    def test_dashboard_gives_ticker_column_more_room_at_common_window_widths(self):
        medium = app.dashboard_column_widths(900)
        wide = app.dashboard_column_widths(1200)
        self.assertEqual(medium["ticker"], 270)
        self.assertEqual(wide["ticker"], 360)
        self.assertGreaterEqual(medium["status"], 108)
        self.assertGreaterEqual(medium["detail"], 180)
        self.assertGreater(wide["ticker"], medium["ticker"])

    def test_bithumb_bsc_identifier_resolves_to_bnb_smart_chain_not_iost(self):
        catalog = [
            {"chain_id": "iost", "name": "IOST Mainnet"},
            {"chain_id": "bnb_smart_chain", "name": "BNB Smart Chain"},
        ]
        targets = app.resolve_exchange_networks({"net_type": "BSC"}, catalog)
        self.assertEqual([chain["chain_id"] for chain in targets], ["bnb_smart_chain"])

    def test_iost_network_identifier_resolves_to_native_iost_chain(self):
        catalog = [
            {"chain_id": "iost", "name": "IOST Mainnet"},
            {"chain_id": "bnb_smart_chain", "name": "BNB Smart Chain"},
        ]
        targets = app.resolve_exchange_networks({"net_type": "IOST"}, catalog)
        self.assertEqual([chain["chain_id"] for chain in targets], ["iost"])

    def test_bithumb_iost_asset_is_attached_to_bnb_smart_chain_from_bsc_net_type(self):
        catalog = [
            {"chain_id": "iost", "name": "IOST Mainnet"},
            {"chain_id": "bnb_smart_chain", "name": "BNB Smart Chain"},
        ]
        payload = {
            "status": "0000",
            "data": [{
                "currency": "IOST",
                "net_type": "BSC",
                "deposit_status": 1,
                "withdrawal_status": 1,
            }],
        }
        app.apply_bithumb_asset_networks(payload, catalog, {"IOST"})
        self.assertNotIn("IOST", catalog[0].get("bithumb_assets", set()))
        self.assertEqual(catalog[1].get("bithumb_assets"), {"IOST"})

    def test_same_exchange_network_ticker_is_shown_once_without_exchange_name(self):
        chain = {"chain_id": "ethereum", "ticker": "USDT",
                 "upbit_assets": {"USDT"}, "bithumb_assets": {"USDT"}}
        self.assertEqual(app.format_exchange_ticker_display(chain, [chain]), "USDT")

    def test_exchange_names_are_shown_only_for_same_ticker_on_different_networks(self):
        upbit_iost = {"chain_id": "iost", "ticker": "IOST",
                      "upbit_assets": {"IOST"}, "bithumb_assets": set()}
        bithumb_iost = {"chain_id": "bsc", "ticker": "BNB Smart Chain",
                        "upbit_assets": set(), "bithumb_assets": {"IOST"}}
        self.assertEqual(
            app.format_exchange_ticker_display(upbit_iost, [upbit_iost, bithumb_iost]),
            "IOST · 업비트",
        )
        self.assertEqual(
            app.format_exchange_ticker_display(bithumb_iost, [upbit_iost, bithumb_iost]),
            "IOST · 빗썸",
        )

    def test_ticker_display_hides_exchange_mapping_when_its_latest_snapshot_is_not_ready(self):
        chain = {"chain_id": "ethereum", "ticker": "USDT",
                 "upbit_assets": {"USDT"}, "bithumb_assets": {"USDT"}}
        self.assertEqual(
            app.format_exchange_ticker_display(
                chain, [chain], upbit_ready=True, bithumb_ready=False
            ),
            "USDT",
        )
        self.assertEqual(
            app.format_exchange_ticker_display(
                chain, [chain], upbit_ready=False, bithumb_ready=True
            ),
            "USDT",
        )
        self.assertEqual(
            app.format_exchange_ticker_display(
                chain, [chain], upbit_ready=False, bithumb_ready=False
            ),
            "",
        )

    def test_stale_other_exchange_mapping_does_not_add_exchange_suffix(self):
        upbit = {"chain_id": "iost", "ticker": "IOST",
                 "upbit_assets": {"IOST"}, "bithumb_assets": set()}
        stale_bithumb = {"chain_id": "bsc", "ticker": "BNB Smart Chain",
                         "upbit_assets": set(), "bithumb_assets": {"IOST"}}
        self.assertEqual(
            app.format_exchange_ticker_display(
                upbit, [upbit, stale_bithumb],
                upbit_ready=True, bithumb_ready=False
            ),
            "IOST",
        )

    def test_same_exchange_ticker_on_multiple_networks_gets_exchange_suffix(self):
        upbit_native = {
            "chain_id": "iost", "ticker": "IOST",
            "upbit_assets": {"IOST"}, "bithumb_assets": set(),
        }
        upbit_bsc = {
            "chain_id": "bnb_smart_chain", "ticker": "BNB Smart Chain",
            "upbit_assets": {"IOST"}, "bithumb_assets": set(),
        }
        chains = [upbit_native, upbit_bsc]
        self.assertEqual(
            app.format_exchange_ticker_display(upbit_native, chains),
            "IOST · 업비트",
        )
        self.assertEqual(
            app.format_exchange_ticker_display(upbit_bsc, chains),
            "IOST · 업비트",
        )

    def test_same_bithumb_ticker_on_multiple_networks_gets_exchange_suffix(self):
        bithumb_native = {
            "chain_id": "iost", "ticker": "IOST",
            "upbit_assets": set(), "bithumb_assets": {"IOST"},
        }
        bithumb_bsc = {
            "chain_id": "bnb_smart_chain", "ticker": "BNB Smart Chain",
            "upbit_assets": set(), "bithumb_assets": {"IOST"},
        }
        chains = [bithumb_native, bithumb_bsc]
        self.assertEqual(
            app.format_exchange_ticker_display(bithumb_native, chains),
            "IOST · 빗썸",
        )
        self.assertEqual(
            app.format_exchange_ticker_display(bithumb_bsc, chains),
            "IOST · 빗썸",
        )

    def test_exchange_name_is_omitted_when_ticker_exists_on_only_one_exchange(self):
        chain = {"chain_id": "bitcoin", "ticker": "BTC",
                 "upbit_assets": {"BTC"}, "bithumb_assets": set()}
        self.assertEqual(app.format_exchange_ticker_display(chain, [chain]), "BTC")

    def test_ineligible_chain_rows_are_removed_but_unrelated_rows_remain(self):
        class FakeTree:
            def __init__(self):
                self.deleted = []
            def delete(self, row_id):
                self.deleted.append(row_id)

        tree = FakeTree()
        rows = {"bitcoin": "row-btc", "iost": "row-iost", "manual": "row-manual"}
        removed = app.remove_ineligible_chain_rows(
            tree, rows,
            monitored_chain_ids={"bitcoin", "iost"},
            eligible_chain_ids={"bitcoin"},
        )
        self.assertEqual(removed, ["iost"])
        self.assertEqual(tree.deleted, ["row-iost"])
        self.assertEqual(rows, {"bitcoin": "row-btc", "manual": "row-manual"})

    def test_ineligible_row_removal_does_not_touch_eligible_or_unmonitored_rows(self):
        class FakeTree:
            def delete(self, row_id):
                raise AssertionError("unexpected row deletion")

        rows = {"bitcoin": "row-btc", "manual": "row-manual"}
        removed = app.remove_ineligible_chain_rows(
            FakeTree(), rows,
            monitored_chain_ids={"bitcoin"},
            eligible_chain_ids={"bitcoin"},
        )
        self.assertEqual(removed, [])
        self.assertEqual(rows, {"bitcoin": "row-btc", "manual": "row-manual"})

    def test_official_incident_requires_active_status_and_https_source(self):
        valid = {
            "official_incident": {
                "status": "active",
                "title": "공식 메인넷 중단",
                "reason": "프로젝트 공식 발표 확인",
                "source_url": "https://example.org/incident",
            }
        }
        self.assertEqual(
            app.official_incident_info(valid)["title"],
            "공식 메인넷 중단",
        )
        inactive = {"official_incident": dict(valid["official_incident"], status="resolved")}
        self.assertIsNone(app.official_incident_info(inactive))
        insecure = {"official_incident": dict(valid["official_incident"], source_url="http://example.org/incident")}
        self.assertIsNone(app.official_incident_info(insecure))

    def test_official_incident_rejects_credentials_in_source_url(self):
        chain = {
            "official_incident": {
                "status": "active",
                "title": "공식 사고",
                "reason": "공식 발표",
                "source_url": "https://user:secret@example.org/incident",
            }
        }
        self.assertIsNone(app.official_incident_info(chain))

    def test_observed_block_recovery_does_not_claim_official_incident_cleared(self):
        incident = {
            "title": "공식 보안 사고",
            "reason": "프로젝트 공지",
            "source_url": "https://example.org/incident",
        }
        self.assertEqual(
            app.official_incident_status_label(incident, recovery_observed=True),
            "공식 보안 사고 · 블록 재개 관측 (공식 해제 미확인)",
        )
        self.assertEqual(
            app.official_incident_status_label(incident, recovery_observed=False),
            "공식 메인넷 중단 · 보안 사고",
        )

    def test_dismissing_halt_popup_only_hides_it(self):
        class FakeWindow:
            def __init__(self):
                self.visible = True
                self.destroyed = False
                self.withdraw_calls = 0

            def winfo_exists(self):
                return self.visible

            def withdraw(self):
                self.withdraw_calls += 1
                self.visible = False

            def destroy(self):
                self.destroyed = True
                self.visible = False

        window = FakeWindow()
        self.assertTrue(app.dismiss_halt_window(window))
        self.assertFalse(window.visible)
        self.assertFalse(window.destroyed)
        self.assertEqual(window.withdraw_calls, 1)
        self.assertFalse(app.dismiss_halt_window(window))
        self.assertFalse(app.dismiss_halt_window(None))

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

    def test_suspected_halt_is_above_unconfirmed_delay(self):
        rows = [
            ("Zulu", "블록 지연 · 중단 미확정"),
            ("Beta", "블록 생성 중단 의심"),
            ("Alpha", "블록 진행 확인"),
            ("Delta", "블록 생성 중단 확정"),
        ]
        self.assertEqual(
            [name for name, _ in sorted(rows, key=lambda row: app.chain_row_sort_key(*row))],
            ["Delta", "Beta", "Zulu", "Alpha"],
        )

    def test_stage_two_unconfirmed_popup_title_keeps_full_status(self):
        self.assertEqual(
            app.halt_alert_window_title(
                "STAGE2|블록 생성 20분 지연 · 중단 미확정 · 높이 123"
            ),
            "블록 생성 20분 지연 · 중단 미확정",
        )

    def test_stage_two_confirmed_popup_title_is_explicit(self):
        self.assertEqual(
            app.halt_alert_window_title(
                "STAGE2|블록 생성 중단 확정 · 20분 이상 블록 없음"
            ),
            "블록 생성 중단 확정",
        )

    def test_stage_one_popup_title_is_suspicion(self):
        self.assertEqual(
            app.halt_alert_window_title(
                "STAGE1|블록 생성 중단 의심 · 10분 이상 블록 없음"
            ),
            "블록 생성 중단 의심",
        )

    def test_halt_colors_only_apply_to_suspicion_and_confirmation(self):
        self.assertEqual(app.halt_row_tag("블록 생성 중단 의심"), "halt_suspected")
        self.assertEqual(app.halt_row_tag("블록 생성 중단 확정"), "halt_confirmed")
        self.assertEqual(app.halt_row_tag("블록 지연 · 중단 미확정"), "halt_unconfirmed")
        self.assertEqual(app.halt_row_tag("블록 진행 확인"), "")

    def test_stage_two_unconfirmed_stall_stays_above_normal_rows(self):
        rows = [
            ("Alpha", "블록 진행 확인"),
            ("Initia", "블록 지연 · 중단 미확정"),
            ("Beta", "블록 생성 중단 의심"),
        ]
        self.assertEqual(
            [name for name, _ in sorted(rows, key=lambda row: app.chain_row_sort_key(*row))],
            ["Beta", "Initia", "Alpha"],
        )

    def test_full_priority_order_includes_official_recovery(self):
        rows = [
            ("Normal", "블록 진행 확인"),
            ("Recovery", "공식 보안 사고 · 블록 재개 관측 (공식 해제 미확인)"),
            ("Unconfirmed", "블록 지연 · 중단 미확정"),
            ("Suspected", "블록 생성 중단 의심"),
            ("Confirmed", "블록 생성 중단 확정"),
            ("Official", "공식 메인넷 중단 · 보안 사고"),
        ]
        self.assertEqual(
            [name for name, _ in sorted(rows, key=lambda row: app.chain_row_sort_key(*row))],
            ["Official", "Confirmed", "Suspected", "Unconfirmed", "Recovery", "Normal"],
        )


    def test_alert_stage_is_claimed_once_per_recovery_cycle(self):
        displayed = {}
        self.assertTrue(app.claim_halt_alert_stage(displayed, "initia", 1))
        self.assertFalse(app.claim_halt_alert_stage(displayed, "initia", 1))
        self.assertTrue(app.claim_halt_alert_stage(displayed, "initia", 2))
        self.assertFalse(app.claim_halt_alert_stage(displayed, "initia", 2))
        active = {"initia": "블록 생성 중단 의심"}
        app.reset_halt_alert_cycle(displayed, active, "initia")
        self.assertNotIn("initia", active)
        self.assertNotIn("initia", displayed)
        self.assertTrue(app.claim_halt_alert_stage(displayed, "initia", 1))

    def test_active_halt_status_survives_errors_and_pending_events(self):
        active = {}
        app.update_active_halt_status(active, "initia", "halt", "STAGE1|블록 생성 중단 의심")
        self.assertEqual(active["initia"], "블록 생성 중단 의심")
        self.assertEqual(app.update_active_halt_status(active, "initia", "error", "RPC 오류"), "블록 생성 중단 의심")
        self.assertEqual(app.update_active_halt_status(active, "initia", "pending", "재확인"), "블록 생성 중단 의심")

    def test_active_halt_status_survives_routine_ok_samples(self):
        active = {"initia": "블록 생성 중단 의심"}
        self.assertEqual(
            app.update_active_halt_status(active, "initia", "ok", "다음 블록 대기 중"),
            "블록 생성 중단 의심",
        )
        self.assertIn("initia", active)

    def test_active_halt_status_clears_only_on_explicit_recovery(self):
        active = {"initia": "블록 생성 중단 의심"}
        self.assertIsNone(
            app.update_active_halt_status(active, "initia", "복구", "새 블록 확인")
        )
        self.assertNotIn("initia", active)

    def test_second_alert_waits_for_twice_threshold_and_three_stalls(self):
        threshold = 900
        self.assertIsNone(app.next_stall_alert_stage(1800, 2, 0, threshold))
        self.assertEqual(app.next_stall_alert_stage(900, 3, 0, threshold), 1)
        self.assertEqual(app.next_stall_alert_stage(1800, 3, 1, threshold), 2)
        self.assertIsNone(app.next_stall_alert_stage(1800, 3, 2, threshold))


if __name__ == "__main__":
    unittest.main()
