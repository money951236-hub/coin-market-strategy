import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class BithumbRuntimeMappingTests(unittest.TestCase):
    def test_attaches_each_exchange_supported_network_without_ticker_guessing(self):
        chains = [
            {"chain_id": "ethereum", "ticker": "ETH"},
            {"chain_id": "tron", "ticker": "TRX"},
            {"chain_id": "bitcoin", "ticker": "BTC"},
        ]
        result = app.apply_bithumb_asset_networks({
            "status": "0000",
            "data": [
                {"currency": "USDT", "net_type": "ETH"},
                {"currency": "USDT", "net_type": "TRX"},
                {"currency": "BTC", "net_type": "BTC"},
                {"currency": "NEW", "net_type": "UNLISTED"},
            ],
        }, chains, {"USDT", "BTC", "NEW"})
        self.assertEqual(result["asset_count"], 3)
        self.assertEqual(result["mapped_pair_count"], 3)
        self.assertEqual(chains[0]["bithumb_assets"], {"USDT"})
        self.assertEqual(chains[1]["bithumb_assets"], {"USDT"})
        self.assertEqual(chains[2]["bithumb_assets"], {"BTC"})
        self.assertNotIn("NEW", chains[0]["bithumb_assets"])

    def test_counts_unique_asset_network_pairs_and_lists_unmapped_pairs(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH"}]
        result = app.apply_bithumb_asset_networks({
            "status": "0000",
            "data": [
                {"currency": "USDT", "net_type": "ETH"},
                {"currency": "USDT", "net_type": "ETH"},
                {"currency": "USDT", "net_type": "UNKNOWN_A"},
                {"currency": "USDT", "net_type": "UNKNOWN_B"},
            ],
        }, chains, {"USDT"})
        self.assertEqual(result["asset_count"], 1)
        self.assertEqual(result["mapped_pair_count"], 1)
        self.assertEqual(result["unmapped_pair_count"], 2)
        self.assertEqual(result["unmapped_pairs"], [
            "USDT / UNKNOWN_A", "USDT / UNKNOWN_B"
        ])

    def test_explicitly_excludes_evr_even_if_stale_market_and_network_api_include_it(self):
        chains = [
            {"chain_id": "evrmore", "ticker": "EVR"},
            {"chain_id": "ethereum", "ticker": "ETH"},
        ]
        result = app.apply_bithumb_asset_networks({
            "status": "0000",
            "data": [
                {"currency": "EVR", "net_type": "EVR"},
                {"currency": "LIVE", "net_type": "ETH"},
            ],
        }, chains, {"EVR", "LIVE"})
        self.assertEqual(result["asset_count"], 1)
        self.assertEqual(result["mapped_pair_count"], 1)
        self.assertNotIn("bithumb_assets", chains[0])
        self.assertEqual(chains[1]["bithumb_assets"], {"LIVE"})

    def test_rejects_non_success_response(self):
        with self.assertRaises(ValueError):
            app.apply_bithumb_asset_networks({"status": "5600", "data": []}, [], {"ANY"})

    def test_unknown_network_is_not_guessed_from_asset_symbol(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH"}]
        result = app.apply_bithumb_asset_networks({
            "status": "0000",
            "data": [{"currency": "ETH", "net_type": "UNKNOWN_NETWORK"}],
        }, chains, {"ETH"})
        self.assertEqual(result["mapped_pair_count"], 0)
        self.assertNotIn("bithumb_assets", chains[0])


    def test_unknown_net_type_is_not_guessed_from_unique_catalog_ticker(self):
        chains = [
            {"chain_id": "cardano", "ticker": "ONLYTICKER"},
            {"chain_id": "ethereum", "ticker": "ETH"},
        ]
        result = app.apply_bithumb_asset_networks({
            "status": "0000",
            "data": [{"currency": "USDT", "net_type": "ONLYTICKER"}],
        }, chains, {"USDT"})
        self.assertEqual(result["mapped_pair_count"], 0)
        self.assertEqual(result["unmapped_pair_count"], 1)
        self.assertNotIn("bithumb_assets", chains[0])


    def test_quarkchain_network_identifier_resolves_to_root_and_all_eight_shards(self):
        chains = [
            {"chain_id": "qkc_root", "ticker": "QKC"},
            *[
                {"chain_id": f"qkc_shard_{i}", "ticker": f"QKC{i}"}
                for i in range(8)
            ],
        ]
        targets = app.resolve_exchange_networks({"net_type": "QKC"}, chains)
        self.assertEqual(
            {chain["chain_id"] for chain in targets},
            {"qkc_root", *(f"qkc_shard_{i}" for i in range(8))},
        )
        # The legacy single-chain resolver must not arbitrarily choose one shard.
        self.assertIsNone(app.resolve_exchange_network({"net_type": "QKC"}, chains))

    def test_quarkchain_exchange_pair_attaches_to_entire_chain_family(self):
        chains = [
            {"chain_id": "qkc_root", "ticker": "QKC"},
            *[
                {"chain_id": f"qkc_shard_{i}", "ticker": f"QKC{i}"}
                for i in range(8)
            ],
        ]
        result = app.apply_bithumb_asset_networks({
            "status": "0000",
            "data": [{"currency": "QKC", "net_type": "QKC"}],
        }, chains, {"QKC"})
        self.assertEqual(result["mapped_pair_count"], 1)
        self.assertEqual(result["unmapped_pair_count"], 0)
        self.assertTrue(all(chain["bithumb_assets"] == {"QKC"} for chain in chains))

    def test_explicit_unambiguous_network_alias_still_resolves(self):
        chains = [
            {"chain_id": "ethereum", "ticker": "ETH"},
            {"chain_id": "tron", "ticker": "TRX"},
        ]
        self.assertEqual(
            app.resolve_exchange_network({"net_type": "ETH"}, chains)["chain_id"],
            "ethereum",
        )


    def test_refresh_removes_assets_that_are_no_longer_currently_listed(self):
        chains = [
            {"chain_id": "ethereum", "ticker": "ETH", "bithumb_assets": {"OLD"}},
            {"chain_id": "bitcoin", "ticker": "BTC", "bithumb_assets": {"OLD_BTC"}},
        ]
        payload = {
            "status": "0000",
            "data": [{"currency": "NEW", "net_type": "ETH"}],
        }
        result = app.apply_bithumb_asset_networks(payload, chains, {"NEW"})
        self.assertEqual(result["asset_count"], 1)
        self.assertEqual(chains[0]["bithumb_assets"], {"NEW"})
        self.assertNotIn("bithumb_assets", chains[1])



    def test_withdrawal_only_bithumb_asset_remains_in_block_monitoring_scope(self):
        chains = [
            {"chain_id": "ethereum", "ticker": "ETH"},
            {"chain_id": "tron", "ticker": "TRX"},
        ]
        result = app.apply_bithumb_asset_networks({
            "status": "0000",
            "data": [
                {"currency": "LIVE", "net_type": "ETH",
                 "deposit_status": 1, "withdrawal_status": 1},
                {"currency": "OLD", "net_type": "TRX",
                 "deposit_status": 0, "withdrawal_status": 1},
            ],
        }, chains, {"LIVE", "OLD"})

        self.assertEqual(result["market_asset_count"], 2)
        self.assertEqual(result["asset_count"], 2)
        self.assertEqual(result["withdrawal_only_asset_count"], 1)
        self.assertEqual(chains[0]["bithumb_assets"], {"LIVE"})
        self.assertEqual(chains[1]["bithumb_assets"], {"OLD"})

    def test_bithumb_all_withdrawal_only_snapshot_remains_in_monitoring_scope(self):
        chains = [
            {"chain_id": "ethereum", "ticker": "ETH", "bithumb_assets": {"OLD"}},
        ]
        result = app.apply_bithumb_asset_networks({
            "status": "0000",
            "data": [
                {"currency": "OLD", "net_type": "ETH",
                 "deposit_status": 0, "withdrawal_status": 1},
            ],
        }, chains, {"OLD"})

        self.assertEqual(result["market_asset_count"], 1)
        self.assertEqual(result["asset_count"], 1)
        self.assertEqual(result["withdrawal_only_asset_count"], 1)
        self.assertEqual(chains[0]["bithumb_assets"], {"OLD"})


class CurrentExchangeListingScopeTests(unittest.TestCase):
    def test_only_chains_with_exact_current_exchange_assets_are_in_scope(self):
        self.assertTrue(app.chain_has_current_exchange_listing({
            "chain_id": "ethereum", "upbit_assets": {"ETH"}
        }))
        self.assertTrue(app.chain_has_current_exchange_listing({
            "chain_id": "tron", "bithumb_assets": {"USDT"}
        }))
        self.assertFalse(app.chain_has_current_exchange_listing({
            "chain_id": "legacy-chain", "ticker": "OLD"
        }))
        self.assertFalse(app.chain_has_current_exchange_listing({
            "chain_id": "unmapped", "upbit_assets": set(), "bithumb_assets": set()
        }))


class ExchangeSnapshotAtomicityTests(unittest.TestCase):
    def test_bithumb_empty_live_intersection_does_not_erase_last_good_snapshot(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH", "bithumb_assets": {"LIVE"}}]
        payload = {"status": "0000", "data": {"DELISTED": [{"net_type": "ETH"}]}}
        with self.assertRaises(ValueError):
            app.apply_bithumb_asset_networks(payload, chains, {"OTHER"})
        self.assertEqual(chains[0]["bithumb_assets"], {"LIVE"})

    def test_upbit_empty_live_intersection_does_not_erase_last_good_snapshot(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH", "upbit_assets": {"LIVE"}}]
        rows = [{"currency": "DELISTED", "network_name": "Ethereum"}]
        with self.assertRaises(ValueError):
            app.apply_upbit_public_wallet_status(rows, {"OTHER"}, chains)
        self.assertEqual(chains[0]["upbit_assets"], {"LIVE"})


class ExchangeSnapshotReadinessTests(unittest.TestCase):
    def test_either_validated_exchange_snapshot_enables_safe_scope(self):
        self.assertTrue(app.has_valid_exchange_listing_snapshot(True, False))
        self.assertTrue(app.has_valid_exchange_listing_snapshot(False, True))
        self.assertTrue(app.has_valid_exchange_listing_snapshot(True, True))

    def test_no_validated_exchange_snapshot_keeps_all_chains_out_of_scope(self):
        self.assertFalse(app.has_valid_exchange_listing_snapshot(False, False))
        chain = {"chain_id": "ethereum", "upbit_assets": {"ETH"}}
        self.assertFalse(app.chain_is_in_exchange_scope(chain, False, False))

    def test_valid_snapshot_only_polls_chains_with_current_exchange_mapping(self):
        listed = {"chain_id": "ethereum", "upbit_assets": {"ETH"}}
        unlisted = {"chain_id": "legacy", "ticker": "OLD"}
        self.assertTrue(app.chain_is_in_exchange_scope(listed, True, False))
        self.assertFalse(app.chain_is_in_exchange_scope(listed, False, True))
        bithumb_listed = {"chain_id": "tron", "bithumb_assets": {"USDT"}}
        self.assertTrue(app.chain_is_in_exchange_scope(bithumb_listed, False, True))
        self.assertFalse(app.chain_is_in_exchange_scope(bithumb_listed, True, False))
        both_listed = {
            "chain_id": "ethereum",
            "upbit_assets": {"ETH"},
            "bithumb_assets": {"USDT"},
        }
        self.assertTrue(app.chain_is_in_exchange_scope(both_listed, True, False))
        self.assertTrue(app.chain_is_in_exchange_scope(both_listed, False, True))
        self.assertFalse(app.chain_is_in_exchange_scope(unlisted, True, True))


class CurrentMarketPruningTests(unittest.TestCase):
    def test_upbit_prunes_delisted_assets_and_invalidates_mixed_status_summary(self):
        chains = [
            {
                "chain_id": "ethereum",
                "upbit_assets": {"LIVE", "DELISTED"},
                "upbit_public_status": {
                    "currencies": ["LIVE", "DELISTED"], "status": "inactive"
                },
            },
            {
                "chain_id": "bitcoin",
                "upbit_assets": {"DELISTED_ONLY"},
                "upbit_public_status": {
                    "currencies": ["DELISTED_ONLY"], "status": "inactive"
                },
            },
            {
                "chain_id": "solana",
                "upbit_assets": {"LIVE_2"},
                "upbit_public_status": {
                    "currencies": ["LIVE_2"], "status": "normal"
                },
            },
        ]
        removed = app.prune_exchange_assets_to_current_markets(
            chains, "Upbit", {"LIVE", "LIVE_2"}
        )
        self.assertEqual(removed, 2)
        self.assertEqual(chains[0]["upbit_assets"], {"LIVE"})
        self.assertNotIn("upbit_public_status", chains[0])
        self.assertNotIn("upbit_assets", chains[1])
        self.assertNotIn("upbit_public_status", chains[1])
        self.assertEqual(chains[2]["upbit_public_status"]["currencies"], ["LIVE_2"])

    def test_bithumb_prunes_delisted_assets_even_if_network_refresh_fails(self):
        chains = [
            {"chain_id": "ethereum", "bithumb_assets": {"LIVE", "DELISTED"}},
            {"chain_id": "bitcoin", "bithumb_assets": {"DELISTED_ONLY"}},
        ]
        removed = app.prune_exchange_assets_to_current_markets(
            chains, "Bithumb", {"LIVE"}
        )
        self.assertEqual(removed, 2)
        self.assertEqual(chains[0]["bithumb_assets"], {"LIVE"})
        self.assertNotIn("bithumb_assets", chains[1])

    def test_upbit_pruning_preserves_bithumb_assets_and_bithumb_only_status(self):
        chains = [{
            "chain_id": "ethereum",
            "upbit_assets": {"UPBIT_OLD", "UPBIT_LIVE"},
            "upbit_public_status": {"currencies": ["UPBIT_OLD"]},
            "bithumb_assets": {"BITHUMB_LIVE", "BITHUMB_OLD"},
        }]
        removed = app.prune_exchange_assets_to_current_markets(
            chains, "Upbit", {"UPBIT_LIVE"}
        )
        self.assertEqual(removed, 1)
        self.assertEqual(chains[0]["upbit_assets"], {"UPBIT_LIVE"})
        self.assertNotIn("upbit_public_status", chains[0])
        self.assertEqual(chains[0]["bithumb_assets"], {"BITHUMB_LIVE", "BITHUMB_OLD"})

    def test_bithumb_pruning_preserves_upbit_assets_and_public_status(self):
        chains = [{
            "chain_id": "ethereum",
            "upbit_assets": {"UPBIT_LIVE", "UPBIT_OLD"},
            "upbit_public_status": {"currencies": ["UPBIT_LIVE"], "status": "normal"},
            "bithumb_assets": {"BITHUMB_OLD", "BITHUMB_LIVE"},
        }]
        removed = app.prune_exchange_assets_to_current_markets(
            chains, "Bithumb", {"BITHUMB_LIVE"}
        )
        self.assertEqual(removed, 1)
        self.assertEqual(chains[0]["bithumb_assets"], {"BITHUMB_LIVE"})
        self.assertEqual(chains[0]["upbit_assets"], {"UPBIT_LIVE", "UPBIT_OLD"})
        self.assertEqual(
            chains[0]["upbit_public_status"],
            {"currencies": ["UPBIT_LIVE"], "status": "normal"},
        )

    def test_empty_market_snapshot_does_not_prune_last_known_assets(self):
        chains = [{"chain_id": "ethereum", "upbit_assets": {"LIVE"}}]
        with self.assertRaises(ValueError):
            app.prune_exchange_assets_to_current_markets(chains, "Upbit", set())
        self.assertEqual(chains[0]["upbit_assets"], {"LIVE"})

class BithumbAliasCatalogIntegrityTests(unittest.TestCase):
    def test_every_curated_bithumb_network_alias_targets_an_existing_chain(self):
        chains_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = __import__("json").loads(chains_path.read_text(encoding="utf-8"))["chains"]
        chain_ids = {chain["chain_id"] for chain in chains}
        missing = sorted(set(app.NETWORK_ALIASES.values()) - chain_ids)
        self.assertEqual(missing, [])

    def test_ambiguous_network_identifiers_remain_excluded_from_ticker_fallback(self):
        for network_type in app.NETWORK_TYPES_REQUIRING_REVIEW:
            with self.subTest(network_type=network_type):
                chains = [{"chain_id": "example", "ticker": network_type}]
                result = app.apply_bithumb_asset_networks({
                    "status": "0000",
                    "data": [{"currency": "ASSET", "net_type": network_type}],
                }, chains, {"ASSET"})
                self.assertEqual(result["mapped_pair_count"], 0)
                self.assertNotIn("bithumb_assets", chains[0])

class UserReportedNetworkMappingRegressionTests(unittest.TestCase):
    def test_known_exchange_network_corrections_remain_exact(self):
        chains = [
            {"chain_id": "ethereum", "ticker": "ETH"},
            {"chain_id": "avalanche", "ticker": "AVAX"},
            {"chain_id": "polkadot", "ticker": "DOT"},
            {"chain_id": "polkadot_asset_hub", "ticker": "DOT"},
            {"chain_id": "cronos_pos", "ticker": "CRO"},
            {"chain_id": "iotex", "ticker": "IOTX"},
        ]
        expected = {
            "ETH": "ethereum",
            "AVAX": "avalanche",
            "DOT": "polkadot_asset_hub",
            "CRO": "cronos_pos",
            "IOTX": "iotex",
        }
        for net_type, expected_chain_id in expected.items():
            with self.subTest(net_type=net_type):
                resolved = app.resolve_exchange_network({"net_type": net_type}, chains)
                self.assertIsNotNone(resolved)
                self.assertEqual(resolved["chain_id"], expected_chain_id)

    def test_current_bithumb_asset_network_pairs_attach_to_official_network(self):
        chains = [
            {"chain_id": "ethereum", "ticker": "ETH"},
            {"chain_id": "avalanche", "ticker": "AVAX"},
            {"chain_id": "polkadot", "ticker": "DOT"},
            {"chain_id": "polkadot_asset_hub", "ticker": "DOT"},
            {"chain_id": "cronos_pos", "ticker": "CRO"},
            {"chain_id": "iotex", "ticker": "IOTX"},
        ]
        payload = {
            "status": "0000",
            "data": [
                {"currency": "AIOZ", "net_type": "ETH"},
                {"currency": "IRYS", "net_type": "ETH"},
                {"currency": "NXPC", "net_type": "AVAX"},
                {"currency": "DOT", "net_type": "DOT"},
                {"currency": "CRO", "net_type": "CRO"},
                {"currency": "IOTX", "net_type": "IOTX"},
            ],
        }
        result = app.apply_bithumb_asset_networks(
            payload, chains, {"AIOZ", "IRYS", "NXPC", "DOT", "CRO", "IOTX"}
        )
        self.assertEqual(result["mapped_pair_count"], 6)
        self.assertEqual(chains[0]["bithumb_assets"], {"AIOZ", "IRYS"})
        self.assertEqual(chains[1]["bithumb_assets"], {"NXPC"})
        self.assertNotIn("bithumb_assets", chains[2])
        self.assertEqual(chains[3]["bithumb_assets"], {"DOT"})
        self.assertEqual(chains[4]["bithumb_assets"], {"CRO"})
        self.assertEqual(chains[5]["bithumb_assets"], {"IOTX"})

class BithumbCoverageValidationTests(unittest.TestCase):
    def test_incomplete_success_response_preserves_last_known_good_mapping(self):
        chains = [
            {"chain_id": "ethereum", "ticker": "ETH", "bithumb_assets": {"LIVE"}},
            {"chain_id": "tron", "ticker": "TRX", "bithumb_assets": {"LIVE_TRX"}},
        ]
        payload = {
            "status": "0000",
            "data": [{"currency": "NEW", "net_type": "ETH"}],
        }
        market = {"NEW", "ASSET_2", "ASSET_3", "ASSET_4", "ASSET_5",
                  "ASSET_6", "ASSET_7", "ASSET_8", "ASSET_9", "ASSET_10",
                  "ASSET_11", "ASSET_12", "ASSET_13", "ASSET_14", "ASSET_15",
                  "ASSET_16", "ASSET_17", "ASSET_18", "ASSET_19", "ASSET_20"}
        with self.assertRaisesRegex(ValueError, "기존 감시 연결을 보존합니다"):
            app.apply_bithumb_asset_networks(payload, chains, market)
        self.assertEqual(chains[0]["bithumb_assets"], {"LIVE"})
        self.assertEqual(chains[1]["bithumb_assets"], {"LIVE_TRX"})

    def test_coverage_error_counts_withdrawal_only_assets_in_current_market(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH", "bithumb_assets": {"LAST_GOOD"}}]
        market = {f"COIN{i}" for i in range(100)}
        payload = {
            "status": "0000",
            "data": [
                {"currency": "COIN0", "net_type": "ETH"},
                {"currency": "WITHDRAW_ONLY", "net_type": "ETH",
                 "deposit_status": "0", "withdrawal_status": "1"},
            ],
        }
        market.add("WITHDRAW_ONLY")
        with self.assertRaisesRegex(ValueError, r"확인 2/101"):
            app.apply_bithumb_asset_networks(payload, chains, market)
        self.assertEqual(chains[0]["bithumb_assets"], {"LAST_GOOD"})

    def test_complete_snapshot_reports_market_coverage(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH"}]
        result = app.apply_bithumb_asset_networks({
            "status": "0000",
            "data": [
                {"currency": "AAA", "net_type": "ETH"},
                {"currency": "BBB", "net_type": "ETH"},
            ],
        }, chains, {"AAA", "BBB"})
        self.assertEqual(result["market_asset_count"], 2)
        self.assertEqual(result["market_coverage_ratio"], 1.0)

    def test_94_percent_market_coverage_is_rejected_without_changing_existing_mapping(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH", "bithumb_assets": {"LAST_GOOD"}}]
        market = {f"COIN{i}" for i in range(100)}
        payload = {
            "status": "0000",
            "data": [{"currency": f"COIN{i}", "net_type": "ETH"} for i in range(94)],
        }
        with self.assertRaisesRegex(ValueError, "기존 감시 연결을 보존합니다"):
            app.apply_bithumb_asset_networks(payload, chains, market)
        self.assertEqual(chains[0]["bithumb_assets"], {"LAST_GOOD"})

    def test_exact_95_percent_market_coverage_is_accepted(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH"}]
        market = {f"COIN{i}" for i in range(100)}
        payload = {
            "status": "0000",
            "data": [{"currency": f"COIN{i}", "net_type": "ETH"} for i in range(95)],
        }
        result = app.apply_bithumb_asset_networks(payload, chains, market)
        self.assertEqual(result["asset_count"], 95)
        self.assertEqual(result["market_asset_count"], 100)
        self.assertEqual(result["market_coverage_ratio"], 0.95)
        self.assertEqual(chains[0]["bithumb_assets"], market.intersection({f"COIN{i}" for i in range(95)}))

    def test_rows_without_network_identifier_do_not_count_as_market_coverage(self):
        chains = [
            {"chain_id": "ethereum", "ticker": "ETH", "bithumb_assets": {"OLD"}},
            {"chain_id": "tron", "ticker": "TRX", "bithumb_assets": {"OLD_TRX"}},
        ]
        market = {"ASSET_" + str(index) for index in range(20)}
        payload = {
            "status": "0000",
            "data": [
                {"currency": "ASSET_0", "net_type": "ETH"},
                *[
                    {"currency": "ASSET_" + str(index), "net_type": ""}
                    for index in range(1, 20)
                ],
            ],
        }
        with self.assertRaisesRegex(ValueError, "기존 감시 연결을 보존합니다"):
            app.apply_bithumb_asset_networks(payload, chains, market)
        self.assertEqual(chains[0]["bithumb_assets"], {"OLD"})
        self.assertEqual(chains[1]["bithumb_assets"], {"OLD_TRX"})



    def test_metal_and_coti_use_the_exact_bithumb_network_type(self):
        chains = [
            {"chain_id": "metal_l2", "ticker": "MTL"},
            {"chain_id": "ethereum", "ticker": "ETH"},
        ]
        payload = {
            "status": "0000",
            "data": [
                {"currency": "MTL", "net_type": "MTL_ETH"},
                {"currency": "COTI", "net_type": "ETH"},
            ],
        }
        result = app.apply_bithumb_asset_networks(payload, chains, {"MTL", "COTI"})
        self.assertEqual(result["mapped_pair_count"], 2)
        self.assertEqual(chains[0]["bithumb_assets"], {"MTL"})
        self.assertEqual(chains[1]["bithumb_assets"], {"COTI"})



class LiveBithumbWithdrawalFlagRegressionTests(unittest.TestCase):
    def test_realistic_public_api_withdrawal_only_asset_is_still_monitored(self):
        chains = [
            {"chain_id": "zero_g", "ticker": "0G"},
            {"chain_id": "ethereum", "ticker": "ETH"},
        ]
        result = app.apply_bithumb_asset_networks({
            "status": "0000",
            "data": [
                {"currency": "0G", "net_type": "0G",
                 "deposit_status": "0", "withdrawal_status": "1"},
                {"currency": "1INCH", "net_type": "ETH",
                 "deposit_status": "1", "withdrawal_status": "1"},
            ],
        }, chains, {"0G", "1INCH"})

        self.assertEqual(result["withdrawal_only_asset_count"], 1)
        self.assertEqual(result["asset_count"], 2)
        self.assertEqual(result["market_asset_count"], 2)
        self.assertEqual(chains[0]["bithumb_assets"], {"0G"})
        self.assertEqual(chains[1]["bithumb_assets"], {"1INCH"})

    def test_mixed_network_asset_keeps_all_exchange_reported_networks(self):
        chains = [
            {"chain_id": "ethereum", "ticker": "ETH"},
            {"chain_id": "tron", "ticker": "TRX"},
        ]
        result = app.apply_bithumb_asset_networks({
            "status": "0000",
            "data": [
                {"currency": "USDT", "net_type": "ETH",
                 "deposit_status": 1, "withdrawal_status": 1},
                {"currency": "USDT", "net_type": "TRX",
                 "deposit_status": 0, "withdrawal_status": 1},
            ],
        }, chains, {"USDT"})

        self.assertEqual(result["withdrawal_only_asset_count"], 0)
        self.assertEqual(result["asset_count"], 1)
        self.assertEqual(result["mapped_pair_count"], 2)
        self.assertEqual(chains[0]["bithumb_assets"], {"USDT"})
        self.assertEqual(chains[1]["bithumb_assets"], {"USDT"})


class BithumbWithdrawalScopeTransitionTests(unittest.TestCase):
    def test_withdrawal_only_asset_stays_monitored_when_wallet_status_changes(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH", "bithumb_assets": {"COIN"}}]
        withdrawn = app.apply_bithumb_asset_networks({
            "status": "0000",
            "data": [{"currency": "COIN", "net_type": "ETH",
                      "deposit_status": "0", "withdrawal_status": "1"}],
        }, chains, {"COIN"})
        self.assertEqual(withdrawn["withdrawal_only_asset_count"], 1)
        self.assertEqual(chains[0]["bithumb_assets"], {"COIN"})

        restored = app.apply_bithumb_asset_networks({
            "status": "0000",
            "data": [{"currency": "COIN", "net_type": "ETH",
                      "deposit_status": "1", "withdrawal_status": "1"}],
        }, chains, {"COIN"})
        self.assertEqual(restored["withdrawal_only_asset_count"], 0)
        self.assertEqual(chains[0]["bithumb_assets"], {"COIN"})

    def test_bithumb_withdrawal_only_refresh_does_not_erase_upbit_scope(self):
        chains = [{
            "chain_id": "ethereum",
            "upbit_assets": {"OTHER"},
            "bithumb_assets": {"COIN"},
        }]
        app.apply_bithumb_asset_networks({
            "status": "0000",
            "data": [{"currency": "COIN", "net_type": "ETH",
                      "deposit_status": 0, "withdrawal_status": 1}],
        }, chains, {"COIN"})
        self.assertEqual(chains[0]["bithumb_assets"], {"COIN"})
        self.assertEqual(chains[0]["upbit_assets"], {"OTHER"})


if __name__ == "__main__":
    unittest.main()


class BithumbFractionalWalletFlagSafetyTests(unittest.TestCase):
    def test_fractional_and_boolean_wallet_flags_are_unknown_not_withdrawal_only(self):
        chains = [{"chain_id": "ethereum", "name": "Ethereum", "rpc_type": "evm"}]
        invalid_flags = [1.2, 0.8, True, False]
        for invalid in invalid_flags:
            with self.subTest(invalid=invalid):
                payload = {"status": "0000", "data": [{
                    "currency": "AAA", "net_type": "ETH",
                    "deposit_status": 0, "withdrawal_status": invalid,
                }]}
                result = app.apply_bithumb_asset_networks(payload, chains, {"AAA"})
                self.assertEqual(result["withdrawal_only_asset_count"], 0)
                self.assertIn("AAA", chains[0]["bithumb_assets"])


class BithumbUnknownWalletFlagSafetyTests(unittest.TestCase):
    def test_unknown_or_missing_wallet_flags_are_not_misclassified_as_withdrawal_only(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH"}]
        payload = {
            "status": "0000",
            "data": [
                {"currency": "UNKNOWN", "net_type": "ETH",
                 "deposit_status": "maintenance", "withdrawal_status": "1"},
                {"currency": "MISSING", "net_type": "ETH"},
            ],
        }
        result = app.apply_bithumb_asset_networks(
            payload, chains, {"UNKNOWN", "MISSING"}
        )
        self.assertEqual(result["withdrawal_only_asset_count"], 0)
        self.assertEqual(result["asset_count"], 2)
        self.assertEqual(chains[0]["bithumb_assets"], {"UNKNOWN", "MISSING"})

    def test_both_wallet_directions_disabled_is_not_withdrawal_only(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH"}]
        result = app.apply_bithumb_asset_networks({
            "status": "0000",
            "data": [{"currency": "PAUSED", "net_type": "ETH",
                      "deposit_status": "0", "withdrawal_status": "0"}],
        }, chains, {"PAUSED"})
        self.assertEqual(result["withdrawal_only_asset_count"], 0)
        self.assertEqual(result["asset_count"], 1)
        self.assertEqual(chains[0]["bithumb_assets"], {"PAUSED"})
