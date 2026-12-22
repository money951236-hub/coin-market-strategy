import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app
from upbit_public_status import parse_wallet_status_dom
from probe_upbit_public_page import parse_wallet_rows, summarize_upbit_advisories


class UpbitPublicStatusTests(unittest.TestCase):
    def test_parses_public_wallet_table_without_inventing_missing_height(self):
        html = """
        <table><tbody>
          <tr><th>입출금 현황</th><th>코인</th><th>네트워크</th><th>블록 상태</th><th>블록높이</th><th>블록 업데이트</th><th>비고</th></tr>
          <tr><td>입출금</td><td>USDT</td><td>Ethereum</td><td>정상</td><td>26,642,905</td><td>1분전</td><td>-</td></tr>
          <tr><td>출금가능</td><td>USDT</td><td>Tron</td><td>지연</td><td>-</td><td>-</td><td>점검</td></tr>
        </tbody></table>
        """
        rows = parse_wallet_status_dom(html)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["currency"], "USDT")
        self.assertEqual(rows[0]["network_name"], "Ethereum")
        self.assertEqual(rows[0]["block_state"], "normal")
        self.assertEqual(rows[0]["block_height"], 26642905)
        self.assertEqual(rows[0]["block_elapsed_minutes"], 1)
        self.assertEqual(rows[0]["wallet_state"], "working")
        self.assertEqual(rows[1]["network_name"], "Tron")
        self.assertEqual(rows[1]["block_state"], "delayed")
        self.assertIsNone(rows[1]["block_height"])
        self.assertIsNone(rows[1]["block_elapsed_minutes"])
        self.assertEqual(rows[1]["wallet_state"], "withdraw_only")

    def test_mixed_asset_status_does_not_mark_entire_network_inactive(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH"}]
        rows = [
            {"currency": "AAA", "network_name": "Ethereum", "block_state": "normal",
             "block_height": 123, "block_elapsed_minutes": 1},
            {"currency": "BBB", "network_name": "Ethereum", "block_state": "inactive",
             "block_height": 123, "block_elapsed_minutes": 881},
            {"currency": "CCC", "network_name": "Ethereum", "block_state": "delayed",
             "block_height": 123, "block_elapsed_minutes": 15},
        ]
        result = app.apply_upbit_public_wallet_status(rows, {"AAA", "BBB", "CCC"}, chains)
        status = chains[0]["upbit_public_status"]
        self.assertEqual(status["status"], "mixed")
        self.assertEqual(status["inactive_currencies"], ["BBB"])
        self.assertEqual(status["delayed_currencies"], ["CCC"])
        self.assertEqual(result["status_non_normal_count"], 1)

    def test_unknown_page_status_is_not_counted_as_a_block_halt(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH"}]
        rows = [
            {"currency": "AAA", "network_name": "Ethereum", "block_state": "unknown"},
            {"currency": "BBB", "network_name": "Ethereum", "block_state": "unknown"},
        ]
        result = app.apply_upbit_public_wallet_status(rows, {"AAA", "BBB"}, chains)
        self.assertEqual(chains[0]["upbit_public_status"]["status"], "unknown")
        self.assertEqual(result["status_non_normal_count"], 0)
        self.assertEqual(chains[0]["upbit_public_status"]["inactive_currencies"], [])
        self.assertEqual(chains[0]["upbit_public_status"]["delayed_currencies"], [])

    def test_attaches_upbit_page_block_state_as_separate_advisory(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH"}]
        rows = [
            {"currency": "AAA", "network_name": "Ethereum", "block_state": "normal",
             "block_height": 123, "block_elapsed_minutes": 1, "wallet_state": "working"},
            {"currency": "BBB", "network_name": "Ethereum", "block_state": "inactive",
             "block_height": 123, "block_elapsed_minutes": 881, "wallet_state": "paused"},
        ]
        result = app.apply_upbit_public_wallet_status(rows, {"AAA", "BBB"}, chains)
        self.assertEqual(result["status_network_count"], 1)
        self.assertEqual(result["status_non_normal_count"], 1)
        self.assertEqual(chains[0]["upbit_public_status"]["status"], "mixed")
        self.assertEqual(chains[0]["upbit_public_status"]["inactive_currencies"], ["BBB"])
        self.assertEqual(chains[0]["upbit_public_status"]["elapsed_minutes_max"], 881)
        self.assertEqual(chains[0]["upbit_public_status"]["heights"], [123])
        self.assertEqual(chains[0]["upbit_public_status"]["wallet_states"], ["paused", "working"])
        # Wallet maintenance/pause is not a delisting or withdrawal-only state.
        self.assertEqual(chains[0]["upbit_assets"], {"AAA", "BBB"})

    def test_confirmed_trading_support_termination_removes_asset_before_delisting(self):
        chains = [{ "chain_id": "ethereum", "ticker": "ETH" }]
        rows = [
            { "currency": "LIVE", "network_name": "Ethereum",
              "block_state": "normal", "wallet_state": "working",
              "notice": "-" },
            { "currency": "ENDING", "network_name": "Ethereum",
              "block_state": "normal", "wallet_state": "withdraw_only",
              "notice": "**거래지원 종료 예정" },
            { "currency": "ENDED", "network_name": "Ethereum",
              "block_state": "normal", "wallet_state": "withdraw_only",
              "notice": "**거래지원 종료" },
        ]
        result = app.apply_upbit_public_wallet_status(
            rows, {"LIVE", "ENDING", "ENDED"}, chains
        )
        self.assertEqual(chains[0]["upbit_assets"], {"LIVE"})
        self.assertEqual(chains[0]["upbit_public_status"]["currencies"], ["LIVE"])
        self.assertEqual(result["observed_pairs"], {("LIVE", "Ethereum")})
        self.assertEqual(result["market_asset_count"], 3)
        self.assertEqual(result["active_market_asset_count"], 1)
        self.assertEqual(result["excluded_termination_asset_count"], 2)
        self.assertEqual(result["confirmed_termination_assets"], ["ENDED", "ENDING"])

    def test_preliminary_delisting_review_notice_does_not_remove_asset(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH"}]
        rows = [
            {"currency": "REVIEW", "network_name": "Ethereum",
             "block_state": "normal", "wallet_state": "working",
             "notice": "상장폐지 검토"},
            {"currency": "POSSIBLE", "network_name": "Ethereum",
             "block_state": "normal", "wallet_state": "working",
             "notice": "상장폐지 가능성 안내"},
            {"currency": "CONFIRMED", "network_name": "Ethereum",
             "block_state": "normal", "wallet_state": "withdraw_only",
             "notice": "거래지원 종료 예정"},
        ]
        result = app.apply_upbit_public_wallet_status(
            rows, {"REVIEW", "POSSIBLE", "CONFIRMED"}, chains
        )
        self.assertEqual(chains[0]["upbit_assets"], {"REVIEW", "POSSIBLE"})
        self.assertEqual(result["confirmed_termination_assets"], ["CONFIRMED"])

    def test_caution_and_project_closure_notices_are_not_treated_as_confirmed_delisting(self):
        chains = [{ "chain_id": "ethereum", "ticker": "ETH" }]
        rows = [
            { "currency": "CAUTION", "network_name": "Ethereum",
              "block_state": "normal", "notice": "**거래 유의 종목 지정" },
            { "currency": "PROJECT", "network_name": "Ethereum",
              "block_state": "normal", "notice": "프로젝트 사업종료" },
        ]
        result = app.apply_upbit_public_wallet_status(
            rows, {"CAUTION", "PROJECT"}, chains
        )
        self.assertEqual(chains[0]["upbit_assets"], {"CAUTION", "PROJECT"})
        self.assertEqual(result["excluded_termination_asset_count"], 0)

    def test_public_page_advisories_are_reported_separately_from_rpc_halt_proof(self):
        chains = [
            {"chain_id": "initia", "name": "Initia", "upbit_public_status": {
                "status": "inactive", "network_names": ["Initia"], "currencies": ["INIT"],
                "inactive_currencies": ["INIT"], "delayed_currencies": [],
                "heights": [24692804], "elapsed_minutes_max": 4392,
                "wallet_states": ["paused"], "source": "Upbit official public wallet-status page",
            }},
            {"chain_id": "ethereum", "name": "Ethereum", "upbit_public_status": {
                "status": "normal", "currencies": ["ETH"],
            }},
            {"chain_id": "unknown", "name": "Unknown", "upbit_public_status": {
                "status": "unknown",
            }},
        ]
        advisories = summarize_upbit_advisories(chains)
        self.assertEqual(len(advisories), 1)
        self.assertEqual(advisories[0]["chain_id"], "initia")
        self.assertEqual(advisories[0]["inactive_currencies"], ["INIT"])
        self.assertIn("not independent proof", advisories[0]["meaning"])

    def test_public_page_probe_reuses_runtime_parser(self):
        html = """
        <table><tbody>
          <tr><th>입출금 현황</th><th>코인</th><th>네트워크</th><th>블록 상태</th><th>블록높이</th><th>블록 업데이트</th><th>비고</th></tr>
          <tr><td>입출금</td><td>TEST_1</td><td>Ethereum</td><td>정상</td><td>1,234</td><td>1,234분 전</td><td>-</td></tr>
        </tbody></table>
        """
        rows = parse_wallet_rows(html)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["currency"], "TEST_1")
        self.assertEqual(rows[0]["block_elapsed_minutes"], 1234)

    def test_parses_elapsed_time_units_without_truncating_values(self):
        from upbit_public_status import parse_elapsed_minutes
        cases = {
            "1분 전": 1,
            "1,234분 전": 1234,
            "2시간 5분 전": 125,
            "1일 2시간 3분 전": 1563,
            "45초 전": 0,
            "방금 전": 0,
            "-": None,
            "점검 중": None,
        }
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(parse_elapsed_minutes(value), expected)

    def test_maps_exact_official_network_labels_only(self):
        chains = [
            {"chain_id": "ethereum", "ticker": "ETH"},
            {"chain_id": "tron", "ticker": "TRX"},
            {"chain_id": "qkc_root", "ticker": "QKC"},
            {"chain_id": "qkc_shard_0", "ticker": "QKC"},
        ]
        self.assertEqual(
            app.resolve_upbit_public_network_name("Ethereum", chains)["chain_id"],
            "ethereum",
        )
        self.assertEqual(
            app.resolve_upbit_public_network_name("Tron", chains)["chain_id"],
            "tron",
        )
        self.assertIsNone(app.resolve_upbit_public_network_name("Quarkchain", chains))
        self.assertEqual(
            {chain["chain_id"] for chain in app.resolve_upbit_public_networks("Quarkchain", chains)},
            {"qkc_root", "qkc_shard_0"},
        )
        self.assertIsNone(app.resolve_upbit_public_network_name("DigiByte", chains))

    def test_unverified_upbit_labels_stay_unmapped_until_catalogued(self):
        # These labels were observed in a prior public-page discovery but have
        # no verified chain identity in the current catalogue. Never guess.
        labels = (
            "EthereumFair",
            "Snow",
            "Klayr",
            "Ravencoin Classic",
            "Symbol",
        )
        chains = [{"chain_id": "ethereum", "ticker": "ETH"}]
        for label in labels:
            with self.subTest(label=label):
                self.assertIsNone(
                    app.resolve_upbit_public_network_name(label, chains)
                )
                self.assertEqual(
                    app.resolve_upbit_public_networks(label, chains), []
                )

    def test_attaches_multichain_asset_and_keeps_unknown_network_unmapped(self):
        chains = [
            {"chain_id": "ethereum", "ticker": "ETH"},
            {"chain_id": "tron", "ticker": "TRX"},
            {"chain_id": "qkc_root", "ticker": "QKC"},
            {"chain_id": "qkc_shard_0", "ticker": "QKC"},
        ]
        rows = [
            {"currency": "USDT", "network_name": "Ethereum"},
            {"currency": "USDT", "network_name": "Tron"},
            {"currency": "QKC", "network_name": "Quarkchain"},
            {"currency": "DGB", "network_name": "DigiByte"},
            {"currency": "NOT_LISTED", "network_name": "Ethereum"},
        ]
        result = app.apply_upbit_public_wallet_status(
            rows, {"USDT", "QKC", "DGB"}, chains
        )
        self.assertEqual(result["asset_count"], 3)
        self.assertEqual(result["pair_count"], 4)
        self.assertEqual(result["mapped_pair_count"], 3)
        self.assertEqual(result["unmapped_pair_count"], 1)
        self.assertEqual(result["unmapped_pairs"], ["DGB / DigiByte"])
        self.assertEqual(chains[0]["upbit_assets"], {"USDT"})
        self.assertEqual(chains[1]["upbit_assets"], {"USDT"})
        self.assertEqual(chains[2]["upbit_assets"], {"QKC"})
        self.assertEqual(chains[3]["upbit_assets"], {"QKC"})

    def test_every_curated_upbit_label_targets_an_existing_chain(self):
        chains_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(chains_path.read_text(encoding="utf-8"))["chains"]
        chain_ids = {chain["chain_id"] for chain in chains}
        missing = sorted(set(app.UPBIT_PUBLIC_NETWORK_NAME_ALIASES.values()) - chain_ids)
        self.assertEqual(missing, [])
        self.assertNotIn("QUARKCHAIN", app.UPBIT_PUBLIC_NETWORK_NAME_ALIASES)
        group_ids = set(app.UPBIT_PUBLIC_NETWORK_GROUP_ALIASES["QUARKCHAIN"])
        self.assertEqual(group_ids, {chain_id for chain_id in chain_ids if chain_id.startswith("qkc_")})

    def test_maps_filecoin_and_firmachain_by_exact_public_network_names(self):
        chains = [
            {"chain_id": "filecoin", "ticker": "FIL"},
            {"chain_id": "firmachain", "ticker": "FCT2"},
        ]
        rows = [
            {"currency": "FIL", "network_name": "Filecoin"},
            {"currency": "FCT2", "network_name": "FirmaChain"},
        ]
        result = app.apply_upbit_public_wallet_status(rows, {"FIL", "FCT2"}, chains)
        self.assertEqual(result["mapped_pair_count"], 2)
        self.assertEqual(result["unmapped_pair_count"], 0)
        self.assertEqual(chains[0]["upbit_assets"], {"FIL"})
        self.assertEqual(chains[1]["upbit_assets"], {"FCT2"})

    def test_rows_without_network_name_do_not_count_toward_market_coverage(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH", "upbit_assets": {"LAST_GOOD"}}]
        market = {f"COIN{i}" for i in range(100)}
        rows = [
            {"currency": "COIN0", "network_name": "Ethereum", "block_state": "normal"},
            *[
                {"currency": f"COIN{i}", "network_name": "", "block_state": "normal"}
                for i in range(1, 100)
            ],
        ]
        with self.assertRaisesRegex(ValueError, "기존 감시 연결을 보존합니다"):
            app.apply_upbit_public_wallet_status(rows, market, chains)
        self.assertEqual(chains[0]["upbit_assets"], {"LAST_GOOD"})

    def test_partial_public_page_does_not_replace_last_known_good_mapping(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH", "upbit_assets": {"LIVE"}}]
        market = {f"COIN{i}" for i in range(100)}
        rows = [
            {"currency": f"COIN{i}", "network_name": "Ethereum", "block_state": "normal"}
            for i in range(50)
        ]
        with self.assertRaisesRegex(ValueError, "기존 감시 연결을 보존합니다"):
            app.apply_upbit_public_wallet_status(rows, market, chains)
        self.assertEqual(chains[0]["upbit_assets"], {"LIVE"})

    def test_94_percent_market_coverage_is_rejected_without_changing_existing_mapping(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH", "upbit_assets": {"LAST_GOOD"}}]
        market = {f"COIN{i}" for i in range(100)}
        rows = [
            {"currency": f"COIN{i}", "network_name": "Ethereum", "block_state": "normal"}
            for i in range(94)
        ]
        with self.assertRaisesRegex(ValueError, "기존 감시 연결을 보존합니다"):
            app.apply_upbit_public_wallet_status(rows, market, chains)
        self.assertEqual(chains[0]["upbit_assets"], {"LAST_GOOD"})

    def test_exact_95_percent_market_coverage_is_accepted(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH"}]
        market = {f"COIN{i}" for i in range(100)}
        rows = [
            {"currency": f"COIN{i}", "network_name": "Ethereum", "block_state": "normal"}
            for i in range(95)
        ]
        result = app.apply_upbit_public_wallet_status(rows, market, chains)
        self.assertEqual(result["asset_count"], 95)
        self.assertEqual(result["market_asset_count"], 100)
        self.assertEqual(result["market_coverage_ratio"], 0.95)
        self.assertEqual(chains[0]["upbit_assets"], {f"COIN{i}" for i in range(95)})

    def test_complete_market_coverage_is_reported(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH"}]
        rows = [
            {"currency": "AAA", "network_name": "Ethereum", "block_state": "normal"},
            {"currency": "BBB", "network_name": "Ethereum", "block_state": "normal"},
        ]
        result = app.apply_upbit_public_wallet_status(rows, {"AAA", "BBB"}, chains)
        self.assertEqual(result["market_asset_count"], 2)
        self.assertEqual(result["market_coverage_ratio"], 1.0)

    def test_explicitly_excludes_evr_even_if_stale_market_and_page_both_include_it(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH"}]
        rows = [
            {"currency": "EVR", "network_name": "Evrmore", "block_state": "normal"},
            {"currency": "LIVE", "network_name": "Ethereum", "block_state": "normal"},
        ]
        result = app.apply_upbit_public_wallet_status(rows, {"EVR", "LIVE"}, chains)
        self.assertEqual(result["asset_count"], 1)
        self.assertEqual(result["market_asset_count"], 1)
        self.assertEqual(chains[0]["upbit_assets"], {"LIVE"})
        self.assertNotIn("EVR", chains[0]["upbit_assets"])

    def test_requires_current_market_list_before_mapping(self):
        with self.assertRaises(ValueError):
            app.apply_upbit_public_wallet_status(
                [{"currency": "ETH", "network_name": "Ethereum"}], set(),
                [{"chain_id": "ethereum"}],
            )


    def test_refresh_removes_assets_that_are_no_longer_currently_listed(self):
        chains = [
            {"chain_id": "ethereum", "ticker": "ETH", "upbit_assets": {"OLD"}},
            {"chain_id": "bitcoin", "ticker": "BTC", "upbit_assets": {"OLD_BTC"}},
        ]
        rows = [{"currency": "NEW", "network_name": "Ethereum"}]
        result = app.apply_upbit_public_wallet_status(rows, {"NEW"}, chains)
        self.assertEqual(result["asset_count"], 1)
        self.assertEqual(chains[0]["upbit_assets"], {"NEW"})
        self.assertNotIn("upbit_assets", chains[1])


    def test_withdrawal_only_asset_remains_in_active_upbit_scope(self):
        chains = [
            {"chain_id": "ethereum", "ticker": "ETH"},
            {"chain_id": "tron", "ticker": "TRX"},
        ]
        rows = [
            {"currency": "LIVE", "network_name": "Ethereum", "block_state": "normal",
             "wallet_state": "working"},
            {"currency": "OLD", "network_name": "Tron", "block_state": "normal",
             "wallet_state": "withdraw_only"},
        ]
        result = app.apply_upbit_public_wallet_status(rows, {"LIVE", "OLD"}, chains)

        self.assertEqual(result["market_asset_count"], 2)
        self.assertEqual(result["asset_count"], 2)
        self.assertEqual(result["withdrawal_only_asset_count"], 1)
        self.assertEqual(chains[0]["upbit_assets"], {"LIVE"})
        self.assertEqual(chains[1]["upbit_assets"], {"OLD"})

    def test_withdrawal_only_network_row_is_also_monitored_for_same_asset(self):
        chains = [
            {"chain_id": "ethereum", "ticker": "ETH"},
            {"chain_id": "tron", "ticker": "TRX"},
        ]
        rows = [
            {"currency": "USDT", "network_name": "Ethereum", "wallet_state": "working"},
            {"currency": "USDT", "network_name": "Tron", "wallet_state": "withdraw_only"},
        ]
        result = app.apply_upbit_public_wallet_status(rows, {"USDT"}, chains)

        self.assertEqual(result["asset_count"], 1)
        self.assertEqual(result["pair_count"], 2)
        self.assertEqual(chains[0]["upbit_assets"], {"USDT"})
        self.assertEqual(chains[1]["upbit_assets"], {"USDT"})

    def test_all_withdrawal_only_assets_remain_in_upbit_monitoring_scope(self):
        chains = [
            {"chain_id": "ethereum", "ticker": "ETH", "upbit_assets": {"OLD"}},
        ]
        rows = [
            {"currency": "OLD", "network_name": "Ethereum", "wallet_state": "withdraw_only"},
        ]
        result = app.apply_upbit_public_wallet_status(rows, {"OLD"}, chains)

        self.assertEqual(result["market_asset_count"], 1)
        self.assertEqual(result["asset_count"], 1)
        self.assertEqual(result["withdrawal_only_asset_count"], 1)
        self.assertEqual(chains[0]["upbit_assets"], {"OLD"})


class UpbitWithdrawalScopeTransitionTests(unittest.TestCase):
    def test_active_asset_reactivates_after_withdrawal_only_status_is_lifted(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH", "upbit_assets": {"COIN"}}]
        withdrawn = app.apply_upbit_public_wallet_status(
            [{"currency": "COIN", "network_name": "Ethereum", "wallet_state": "withdraw_only"}],
            {"COIN"}, chains)
        self.assertEqual(withdrawn["withdrawal_only_asset_count"], 1)
        self.assertEqual(chains[0]["upbit_assets"], {"COIN"})

        restored = app.apply_upbit_public_wallet_status(
            [{"currency": "COIN", "network_name": "Ethereum", "wallet_state": "working"}],
            {"COIN"}, chains)
        self.assertEqual(restored["withdrawal_only_asset_count"], 0)
        self.assertEqual(chains[0]["upbit_assets"], {"COIN"})

    def test_upbit_withdrawal_only_refresh_does_not_erase_bithumb_scope(self):
        chains = [{
            "chain_id": "ethereum",
            "upbit_assets": {"COIN"},
            "bithumb_assets": {"OTHER"},
        }]
        app.apply_upbit_public_wallet_status(
            [{"currency": "COIN", "network_name": "Ethereum", "wallet_state": "withdraw_only"}],
            {"COIN"}, chains)
        self.assertEqual(chains[0]["upbit_assets"], {"COIN"})
        self.assertEqual(chains[0]["bithumb_assets"], {"OTHER"})



    def test_apply_status_rejects_fractional_and_malformed_height_values(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH"}]
        rows = [
            {"currency": "AAA", "network_name": "Ethereum", "block_state": "normal",
             "block_height": 1234, "block_elapsed_minutes": 1},
            {"currency": "BBB", "network_name": "Ethereum", "block_state": "normal",
             "block_height": 123.9, "block_elapsed_minutes": 1.9},
            {"currency": "CCC", "network_name": "Ethereum", "block_state": "normal",
             "block_height": "height 123", "block_elapsed_minutes": "3 min"},
        ]
        app.apply_upbit_public_wallet_status(rows, {"AAA", "BBB", "CCC"}, chains)
        status = chains[0]["upbit_public_status"]
        self.assertEqual(status["heights"], [1234])
        self.assertEqual(status["elapsed_minutes_max"], 1)

if __name__ == "__main__":
    unittest.main()

class UpbitWalletLabelSemanticsTests(unittest.TestCase):
    def test_withdraw_only_and_deposit_only_labels_are_both_monitored(self):
        html = """
        <table><tbody>
          <tr><th>입출금 현황</th><th>코인</th><th>네트워크</th><th>블록 상태</th><th>블록높이</th><th>블록 업데이트</th></tr>
          <tr><td>출금가능</td><td>AAA</td><td>Tron</td><td>정상</td><td>100</td><td>1분 전</td></tr>
          <tr><td>입금가능</td><td>BBB</td><td>Ethereum</td><td>정상</td><td>200</td><td>1분 전</td></tr>
        </tbody></table>
        """
        rows = parse_wallet_status_dom(html)
        self.assertEqual(
            {row["currency"]: row["wallet_state"] for row in rows},
            {"AAA": "withdraw_only", "BBB": "deposit_only"},
        )

        chains = [
            {"chain_id": "ethereum", "ticker": "ETH"},
            {"chain_id": "tron", "ticker": "TRX"},
        ]
        result = app.apply_upbit_public_wallet_status(rows, {"AAA", "BBB"}, chains)
        self.assertEqual(result["withdrawal_only_asset_count"], 1)
        self.assertEqual(result["asset_count"], 2)
        self.assertEqual(chains[1]["upbit_assets"], {"AAA"})
        self.assertEqual(chains[0]["upbit_assets"], {"BBB"})


class UpbitUnknownWalletLabelSafetyTests(unittest.TestCase):
    def test_unrecognized_wallet_label_is_retained_conservatively(self):
        html = """
        <table><tbody>
          <tr><th>입출금 현황</th><th>코인</th><th>네트워크</th><th>블록 상태</th><th>블록높이</th><th>블록 업데이트</th></tr>
          <tr><td>입출금중단</td><td>AAA</td><td>Ethereum</td><td>정상</td><td>123</td><td>1분 전</td></tr>
        </tbody></table>
        """
        rows = parse_wallet_status_dom(html)
        self.assertEqual(rows[0]["wallet_state"], "unknown")

        chains = [{"chain_id": "ethereum", "ticker": "ETH"}]
        result = app.apply_upbit_public_wallet_status(rows, {"AAA"}, chains)
        self.assertEqual(result["withdrawal_only_asset_count"], 0)
        self.assertEqual(result["asset_count"], 1)
        self.assertEqual(chains[0]["upbit_assets"], {"AAA"})


class UpbitMalformedHeightSafetyTests(unittest.TestCase):
    def test_malformed_or_negative_height_is_not_converted_into_a_valid_height(self):
        html = """
        <table><tbody>
          <tr><th>입출금 현황</th><th>코인</th><th>네트워크</th><th>블록 상태</th><th>블록높이</th><th>블록 업데이트</th></tr>
          <tr><td>입출금</td><td>GOOD</td><td>Ethereum</td><td>정상</td><td>1,234</td><td>1분 전</td></tr>
          <tr><td>입출금</td><td>DECIMAL</td><td>Ethereum</td><td>정상</td><td>1.2</td><td>1분 전</td></tr>
          <tr><td>입출금</td><td>NEGATIVE</td><td>Ethereum</td><td>정상</td><td>-1</td><td>1분 전</td></tr>
          <tr><td>입출금</td><td>TEXT</td><td>Ethereum</td><td>정상</td><td>height 123</td><td>1분 전</td></tr>
          <tr><td>입출금</td><td>BAD_COMMA</td><td>Ethereum</td><td>정상</td><td>1,23</td><td>1분 전</td></tr>
          <tr><td>입출금</td><td>BAD_SPACE</td><td>Ethereum</td><td>정상</td><td>1 2</td><td>1분 전</td></tr>
        </tbody></table>
        """
        rows = parse_wallet_status_dom(html)
        heights = {row["currency"]: row["block_height"] for row in rows}
        self.assertEqual(heights, {
            "GOOD": 1234,
            "DECIMAL": None,
            "NEGATIVE": None,
            "TEXT": None,
            "BAD_COMMA": None,
            "BAD_SPACE": None,
        })
