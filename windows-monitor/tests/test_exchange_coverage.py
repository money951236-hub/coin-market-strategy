import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from live_rpc_smoke import map_bithumb_network_catalog
from audit_exchange_coverage import (
    PLATFORM_ID_TO_CHAIN_ID,
    build_coverage_report,
    build_metadata_candidates,
    extract_asset_tickers,
    normalize_name,
    map_bithumb_network_identifiers,
    build_bithumb_network_identifier_report,
    parse_bithumb_asset_networks,
    map_bithumb_asset_networks,
    build_bithumb_asset_network_report,
    build_coingecko_metadata_candidates,
    build_coingecko_manual_review_queue,
    build_manual_review_csv_rows,
    build_exchange_network_review_queue,
    build_exchange_network_review_csv_rows,
)

from app import export_unmapped_network_csv, build_unmapped_network_rows, filter_unmapped_network_rows, save_manual_network_review, load_manual_network_reviews, delete_manual_network_review, filter_confirmed_delisted_tickers, parse_confirmed_delisting_notices, merge_notice_confirmed_delistings, reconcile_notice_confirmed_delistings, parse_explicit_relisting_notices, merge_explicit_relisting_notices, NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE, NOTICE_ACTIVE_KEYS_BY_EXCHANGE, NOTICE_DISMISSED_KEYS_BY_EXCHANGE, NOTICE_RELISTED_ASSETS_BY_EXCHANGE, CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE, save_notice_confirmed_delistings, load_notice_confirmed_delistings


class ExchangeCoverageAuditTests(unittest.TestCase):
    def test_manual_network_review_is_persisted_but_marked_not_enabled(self):
        import tempfile
        chains = [{"chain_id": "osmosis-1", "name": "Osmosis", "ticker": "OSMO"}]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "reviews.json"
            record = save_manual_network_review({
                "exchange": "업비트", "pair": "OSMO · OSMO",
                "chain_id": "osmosis-1", "evidence_url": "https://example.org/network",
                "notes": "Official network page checked",
            }, path, chains)
            self.assertEqual(record["review_status"], "manual_review_recorded_not_enabled")
            loaded = load_manual_network_reviews(path)
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0]["chain_id"], "osmosis-1")
        self.assertEqual(loaded[0]["review_status"], "manual_review_recorded_not_enabled")

    def test_manual_network_review_rejects_unknown_chain_and_invalid_url(self):
        import tempfile
        chains = [{"chain_id": "osmosis-1", "name": "Osmosis"}]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "reviews.json"
            base = {"exchange": "빗썸", "pair": "OSMO · OSMO", "chain_id": "unknown", "notes": "checked"}
            with self.assertRaises(ValueError):
                save_manual_network_review(base, path, chains)
            base["chain_id"] = "osmosis-1"
            base["evidence_url"] = "javascript:alert(1)"
            with self.assertRaises(ValueError):
                save_manual_network_review(base, path, chains)

    def test_delete_manual_review_removes_only_selected_pair(self):
        import tempfile
        chains = [{"chain_id": "osmosis-1", "name": "Osmosis"}]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "reviews.json"
            for pair in ("OSMO · OSMO", "ATOM · ATOM"):
                save_manual_network_review({
                    "exchange": "업비트", "pair": pair, "chain_id": "osmosis-1",
                    "notes": "official documentation checked",
                }, path, chains)
            removed = delete_manual_network_review(path, "업비트", "OSMO · OSMO")
            remaining = load_manual_network_reviews(path)
        self.assertEqual(removed, 1)
        self.assertEqual([item["pair"] for item in remaining], ["ATOM · ATOM"])

    def test_delete_missing_manual_review_is_noop(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "reviews.json"
            self.assertEqual(delete_manual_network_review(path, "빗썸", "MISSING"), 0)
            self.assertFalse(path.exists())

    def test_manual_network_review_requires_evidence_or_note_and_replaces_same_pair(self):
        import tempfile
        chains = [{"chain_id": "osmosis-1", "name": "Osmosis"}, {"chain_id": "cosmoshub-4", "name": "Cosmos Hub"}]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "reviews.json"
            base = {"exchange": "업비트", "pair": "OSMO · OSMO", "chain_id": "osmosis-1"}
            with self.assertRaises(ValueError):
                save_manual_network_review(base, path, chains)
            save_manual_network_review({**base, "notes": "initial"}, path, chains)
            save_manual_network_review({**base, "chain_id": "cosmoshub-4", "notes": "corrected candidate"}, path, chains)
            loaded = load_manual_network_reviews(path)
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0]["chain_id"], "cosmoshub-4")



    def test_unmapped_network_filter_selects_exchange_and_search_together(self):
        rows = build_unmapped_network_rows(
            ["USDT · ETH", "USDC · ETH", "BTC · BTC"],
            ["USDT · TRC20", "XRP · XRP"],
        )
        filtered = filter_unmapped_network_rows(rows, "업비트", "usdt")
        self.assertEqual(filtered, [("업비트", "USDT · ETH", "미연결 · 감시 제외")])

    def test_unmapped_network_filter_is_case_insensitive_and_all_exchange(self):
        rows = [
            ("업비트", "NewCoin · Ethereum", "미연결 · 감시 제외"),
            ("빗썸", "NEWCOIN · ETH", "미연결 · 감시 제외"),
        ]
        self.assertEqual(len(filter_unmapped_network_rows(rows, "전체", "newcoin")), 2)
        self.assertEqual(len(filter_unmapped_network_rows(rows, "빗썸", "")), 1)

    def test_unmapped_network_filter_ignores_malformed_rows(self):
        rows = [("업비트", "ETH"), ("빗썸", "BTC", "미연결 · 감시 제외")]
        self.assertEqual(len(filter_unmapped_network_rows(rows)), 1)



    def test_unmapped_network_csv_export_keeps_unverified_status_and_utf8_bom(self):
        import tempfile
        rows = build_unmapped_network_rows(
            ["USDT · ETH", "NEW · UNKNOWN", "USDT · ETH"],
            ["BTC · BTC"],
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "unmapped.csv"
            result = export_unmapped_network_csv(rows, path)
            raw = result.read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
            content = raw.decode("utf-8-sig")
            self.assertIn("거래소,자산 / 네트워크,확인 상태", content)
            self.assertIn("미연결 · 감시 제외", content)
            self.assertIn("USDT · ETH", content)
            self.assertEqual(content.count("USDT · ETH"), 1)

    def test_unmapped_network_csv_export_rejects_malformed_rows(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                export_unmapped_network_csv([("업비트", "ETH")], Path(directory) / "bad.csv")

    def test_unmapped_network_csv_export_quotes_delimiters_and_line_breaks(self):
        import csv
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "quoted.csv"
            export_unmapped_network_csv(
                [("업비트", "ASSET, Network\nsecond line", "미연결 · 감시 제외")],
                path,
            )
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                parsed = list(csv.reader(handle))
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[1][1], "ASSET, Network\nsecond line")

    def test_extracts_unique_base_assets_from_market_pairs(self):
        markets = [
            {"market": "KRW-BTC"},
            {"market": "BTC-BTC"},
            {"market": "KRW-ETH"},
        ]
        self.assertEqual(extract_asset_tickers(markets), ["BTC", "ETH"])

    def test_reports_candidates_without_claiming_verified_network_mapping(self):
        chains = [
            {"chain_id": "ethereum", "tickers_affected": ["ETH", "USDT"]},
            {"chain_id": "tron", "tickers_affected": ["TRX", "USDT"]},
        ]
        report = build_coverage_report(
            {"Upbit": [{"market": "KRW-ETH"}, {"market": "KRW-USDT"}, {"market": "KRW-XYZ"}]},
            chains,
        )
        data = report["exchanges"]["Upbit"]
        self.assertEqual(data["counts"], {"candidate": 1, "ambiguous": 1, "unmapped": 1})
        usdt = next(row for row in data["assets"] if row["ticker"] == "USDT")
        self.assertEqual(usdt["status"], "ambiguous")
        self.assertEqual(usdt["candidate_chain_ids"], ["ethereum", "tron"])
        self.assertIn("not verified exchange deposit-network mappings", report["important_limitation"])
        upbit_source = report["exchange_network_mapping_sources"]["Upbit"]
        self.assertEqual(upbit_source["status"], "public_page_runtime_parser_available")
        self.assertTrue(upbit_source["public_wallet_status_page_found"])
        self.assertTrue(upbit_source["public_wallet_status_page_machine_parsed"])
        self.assertTrue(upbit_source["public_wallet_status_page_runtime_parser_available"])
        self.assertFalse(upbit_source["public_wallet_status_page_parsed_by_audit_script"])
        self.assertFalse(upbit_source["authenticated_wallet_status_queried"])
        self.assertFalse(upbit_source["network_mapping_verified_from_exchange"])

    def test_joins_metadata_candidates_without_marking_them_verified(self):
        markets = {"Upbit": [{"market": "KRW-AAA"}, {"market": "KRW-BBB"}]}
        chains = [{"chain_id": "ethereum", "tickers_affected": ["AAA"]}]
        metadata = {"Upbit": [
            {"ticker": "AAA", "status": "metadata_candidate",
             "metadata_coin_ids": ["aaa-coin"], "platform_chain_candidates": ["base"]},
            {"ticker": "BBB", "status": "no_exact_contract_platform_match",
             "metadata_coin_ids": [], "platform_chain_candidates": []},
        ]}
        rows = build_coverage_report(markets, chains, metadata)["exchanges"]["Upbit"]["assets"]
        aaa, bbb = rows
        self.assertEqual(aaa["candidate_chain_ids"], ["ethereum"])
        self.assertEqual(aaa["metadata_candidate_chain_ids"], ["base"])
        self.assertEqual(aaa["metadata_candidate_status"], "metadata_candidate")
        self.assertIsNone(aaa["verified_chain_id"])
        self.assertEqual(bbb["metadata_candidate_status"], "no_exact_contract_platform_match")
        self.assertIsNone(bbb["verified_chain_id"])

    def test_name_conflict_discards_stale_metadata_candidates_in_report_and_review_queue(self):
        markets = {"Upbit": [
            {"market": "KRW-AAA", "english_name": "Example Token"},
            {"market": "BTC-AAA", "english_name": "Another Asset"},
        ]}
        # Simulate a stale metadata artifact generated before the conflict appeared.
        metadata = {"Upbit": [{
            "ticker": "AAA",
            "status": "metadata_candidate",
            "metadata_coin_ids": ["example-token"],
            "platform_chain_candidates": ["ethereum"],
        }]}
        report = build_coverage_report(
            markets,
            [{"chain_id": "ethereum", "tickers_affected": ["AAA"]}],
            metadata,
        )
        row = report["exchanges"]["Upbit"]["assets"][0]
        self.assertEqual(row["status"], "requires_manual_review_due_to_ticker_name_conflict")
        self.assertEqual(row["metadata_candidate_status"], "exchange_asset_name_conflict_unresolved")
        self.assertEqual(row["metadata_coin_ids"], [])
        self.assertEqual(row["metadata_candidate_chain_ids"], [])
        queue = build_exchange_network_review_queue(report)["Upbit"]
        self.assertEqual(queue["name_conflict_count"], 1)
        self.assertEqual(queue["items"][0]["metadata_candidate_chain_ids"], [])
        self.assertEqual(queue["items"][0]["metadata_coin_ids"], [])
        self.assertIsNone(queue["items"][0]["verified_chain_id"])

    def test_does_not_assign_any_chain_for_unmapped_ticker(self):
        report = build_coverage_report(
            {"Bithumb": [{"market": "KRW-NEWCOIN"}]},
            [{"chain_id": "ethereum", "tickers_affected": ["ETH"]}],
        )
        row = report["exchanges"]["Bithumb"]["assets"][0]
        self.assertEqual(row["status"], "unmapped")
        self.assertEqual(row["candidate_chain_ids"], [])

    def test_metadata_candidates_require_exact_symbol_and_name(self):
        markets = {"Upbit": [{"market": "KRW-AAA", "english_name": "Example Token"}]}
        coins = [
            {"id": "example-token", "symbol": "aaa", "name": "Example Token"},
            {"id": "wrong-token", "symbol": "aaa", "name": "Other Token"},
        ]
        contracts = {"example-token": {"ethereum"}, "wrong-token": {"tron"}}
        rows = build_metadata_candidates(markets, coins, contracts)["Upbit"]
        self.assertEqual(rows[0]["metadata_coin_ids"], ["example-token"])
        self.assertEqual(rows[0]["platform_chain_candidates"], ["ethereum"])
        self.assertEqual(rows[0]["status"], "metadata_candidate")

    def test_conflicting_exchange_asset_names_do_not_select_arbitrary_metadata(self):
        markets = {"Upbit": [
            {"market": "KRW-AAA", "english_name": "Example Token"},
            {"market": "BTC-AAA", "english_name": "Another Asset"},
        ]}
        coins = [
            {"id": "example-token", "symbol": "aaa", "name": "Example Token"},
            {"id": "another-asset", "symbol": "aaa", "name": "Another Asset"},
        ]
        contracts = {
            "example-token": {"ethereum"},
            "another-asset": {"tron"},
        }
        rows = build_metadata_candidates(markets, coins, contracts)["Upbit"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["ticker"], "AAA")
        self.assertEqual(rows[0]["status"], "exchange_asset_name_conflict_unresolved")
        self.assertEqual(rows[0]["metadata_coin_ids"], [])
        self.assertEqual(rows[0]["platform_chain_candidates"], [])
        self.assertEqual(set(rows[0]["exchange_asset_names"]), {"Another Asset", "Example Token"})

    def test_all_platform_mappings_target_a_real_chain_catalog_entry(self):
        catalog = json.loads((Path(__file__).resolve().parents[1] / "chains.json").read_text(encoding="utf-8"))
        chain_ids = {chain["chain_id"] for chain in catalog["chains"]}
        self.assertTrue(PLATFORM_ID_TO_CHAIN_ID)
        self.assertEqual(set(PLATFORM_ID_TO_CHAIN_ID.values()) - chain_ids, set())

    def test_ambiguous_or_unverified_platforms_are_not_inferred(self):
        self.assertNotIn("bsc-binance-smart-chain", PLATFORM_ID_TO_CHAIN_ID)
        self.assertNotIn("cro-crypto-com-chain", PLATFORM_ID_TO_CHAIN_ID)
        self.assertNotIn("ftm-fantom", PLATFORM_ID_TO_CHAIN_ID)
        self.assertNotIn("dot-polkadot", PLATFORM_ID_TO_CHAIN_ID)


    def test_maps_bithumb_network_identifiers_without_mapping_coins(self):
        chains = [
            {"chain_id": "ethereum", "name": "Ethereum", "ticker": "ETH", "tickers_affected": ["ETH"]},
            {"chain_id": "bnb_smart_chain", "name": "BNB Smart Chain", "ticker": "BNB", "tickers_affected": ["BNB"]},
            {"chain_id": "polkadot", "name": "Polkadot", "ticker": "DOT", "tickers_affected": ["DOT"]},
            {"chain_id": "polkadot_asset_hub", "name": "Polkadot Asset Hub", "ticker": "DOT", "tickers_affected": ["DOT"]},
            {"chain_id": "cronos_pos", "name": "Cronos POS Chain", "ticker": "CRO", "tickers_affected": ["CRO"]},
            {"chain_id": "qkc_root", "name": "QuarkChain Root Chain", "ticker": "QKC", "tickers_affected": ["QKC"]},
        ]
        rows = map_bithumb_network_identifiers([
            {"net_type": "ETH", "net_name": "Ethereum"},
            {"net_type": "BSC", "net_name": "BNB Smart Chain"},
            {"net_type": "DOT", "net_name": "Polkadot Asset Hub"},
            {"net_type": "UNKNOWN", "net_name": "Unknown Network"},
            {"net_type": "CRO", "net_name": "Cronos"},
            {"net_type": "QKC", "net_name": "QuarkChain"},
        ], chains)
        self.assertEqual(rows[0]["chain_id"], "ethereum")
        self.assertEqual(rows[1]["chain_id"], "bnb_smart_chain")
        self.assertEqual(rows[2]["chain_id"], "polkadot_asset_hub")
        self.assertIsNone(rows[3]["chain_id"])
        self.assertEqual(rows[3]["mapping_status"], "unresolved")
        self.assertEqual(rows[4]["chain_id"], "cronos_pos")
        self.assertEqual(rows[4]["mapping_status"], "matched_explicit_network_type")
        self.assertIsNone(rows[5]["chain_id"])
        self.assertEqual(rows[5]["chain_ids"], ["qkc_root"])
        self.assertEqual(rows[5]["mapping_status"], "matched_explicit_network_family")

    def test_bithumb_network_identifier_report_reads_public_probe_output_shape(self):
        chains = json.loads(
            (Path(__file__).resolve().parents[1] / "chains.json").read_text(encoding="utf-8")
        )["chains"]
        report = build_bithumb_network_identifier_report({
            "network_info_http_status": 200,
            "network_identifiers": [
                {"net_type": "ETH", "net_name": "Ethereum"},
                {"net_type": "QKC", "net_name": "QuarkChain"},
                {"net_type": "UNKNOWN", "net_name": "Unknown"},
            ],
        }, chains)
        self.assertTrue(report["probe_ok"])
        self.assertEqual(report["probe_http_status"], 200)
        self.assertEqual(report["identifier_count"], 3)
        self.assertEqual(report["matched_count"], 2)
        self.assertEqual(report["unresolved_count"], 1)
        by_type = {row["net_type"]: row for row in report["mappings"]}
        self.assertEqual(by_type["ETH"]["chain_id"], "ethereum")
        self.assertEqual(by_type["QKC"]["mapping_status"], "matched_explicit_network_family")
        self.assertEqual(by_type["UNKNOWN"]["mapping_status"], "unresolved")
        self.assertFalse(report["coin_to_network_mapping_performed"])

    def test_coingecko_candidates_require_exact_name_symbol_and_known_platform(self):
        markets = {"Upbit": [
            {"market": "KRW-AAA", "english_name": "Example Token"},
            {"market": "KRW-BBB", "english_name": "Unknown Token"},
        ]}
        coins = [
            {"id": "example-token", "symbol": "aaa", "name": "Example Token",
             "platforms": {"ethereum": "0xabc"}},
            {"id": "wrong-name", "symbol": "aaa", "name": "Other Token",
             "platforms": {"tron": "T123"}},
            {"id": "unknown-platform", "symbol": "bbb", "name": "Unknown Token",
             "platforms": {"not-a-known-chain": "0xdef"}},
        ]
        rows = build_coingecko_metadata_candidates(
            markets, coins, {"ethereum", "tron"}
        )["Upbit"]
        self.assertEqual(rows[0]["coingecko_coin_ids"], ["example-token"])
        self.assertEqual(rows[0]["coingecko_platform_chain_candidates"], ["ethereum"])
        self.assertEqual(rows[0]["status"], "metadata_candidate")
        self.assertEqual(rows[1]["coingecko_platform_chain_candidates"], [])
        self.assertEqual(rows[1]["status"], "no_exact_contract_platform_match")

    def test_coingecko_candidates_leave_conflicting_ticker_names_unresolved(self):
        markets = {"Bithumb": [
            {"market": "KRW-AAA", "english_name": "Example Token"},
            {"market": "BTC-AAA", "english_name": "Another Asset"},
        ]}
        coins = [
            {"id": "example-token", "symbol": "aaa", "name": "Example Token",
             "platforms": {"ethereum": "0xabc"}},
            {"id": "another-asset", "symbol": "aaa", "name": "Another Asset",
             "platforms": {"tron": "T123"}},
        ]
        rows = build_coingecko_metadata_candidates(
            markets, coins, {"ethereum", "tron"}
        )["Bithumb"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["ticker"], "AAA")
        self.assertEqual(rows[0]["status"], "exchange_asset_name_conflict_unresolved")
        self.assertEqual(rows[0]["coingecko_coin_ids"], [])
        self.assertEqual(rows[0]["coingecko_platform_chain_candidates"], [])

    def test_manual_review_queue_separates_single_and_multi_platform_candidates(self):
        queue = build_coingecko_manual_review_queue({"Upbit": [
            {"ticker": "AAA", "exchange_asset_name": "Example A",
             "coingecko_coin_ids": ["aaa"], "coingecko_platform_chain_candidates": ["ethereum"]},
            {"ticker": "BBB", "exchange_asset_name": "Example B",
             "coingecko_coin_ids": ["bbb"], "coingecko_platform_chain_candidates": ["ethereum", "base"]},
            {"ticker": "CCC", "exchange_asset_name": "Example C",
             "coingecko_coin_ids": [], "coingecko_platform_chain_candidates": []},
        ]})["Upbit"]
        self.assertEqual(queue["single_platform_count"], 1)
        self.assertEqual(queue["multi_platform_count"], 1)
        self.assertEqual(queue["verified_exchange_mappings"], 0)
        self.assertEqual(queue["single_platform_candidates"][0]["review_status"],
                         "unverified_manual_review_required")
        self.assertIn("does not prove", queue["multi_platform_candidates"][0]["warning"])

    def test_manual_review_csv_rows_are_flattened_and_never_preconfirmed(self):
        rows = build_manual_review_csv_rows({"Upbit": [
            {"ticker": "AAA", "exchange_asset_name": "Example A",
             "coingecko_coin_ids": ["aaa"], "coingecko_platform_chain_candidates": ["ethereum"]},
            {"ticker": "BBB", "exchange_asset_name": "Example B",
             "coingecko_coin_ids": ["bbb"], "coingecko_platform_chain_candidates": ["ethereum", "base"]},
            {"ticker": "CCC", "exchange_asset_name": "Example C",
             "coingecko_coin_ids": [], "coingecko_platform_chain_candidates": []},
        ]})
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["candidate_type"], "single_platform")
        self.assertEqual(rows[1]["candidate_type"], "multi_platform")
        self.assertEqual(rows[0]["confirmed_chain_id"], "")
        self.assertEqual(rows[0]["review_status"], "unverified_manual_review_required")
        self.assertIn("not proof", rows[0]["warning"])

    def test_normalizes_asset_names_without_loose_substring_matching(self):
        self.assertEqual(normalize_name("Aptos (APT)"), "aptosapt")
        self.assertNotEqual(normalize_name("Token One"), normalize_name("Token One X"))


    def test_bithumb_catalog_mapping_uses_full_catalog_even_in_targeted_rpc_mode(self):
        chains = json.loads(
            (Path(__file__).resolve().parents[1] / "chains.json").read_text(encoding="utf-8")
        )["chains"]
        targeted = [c for c in chains if c["chain_id"] in ("ecash", "initia")]
        catalog = [
            {"net_type": "BTC", "net_name": "Bitcoin"},
            {"net_type": "ETH", "net_name": "Ethereum"},
            {"net_type": "XEC", "net_name": "eCash"},
            {"net_type": "INIT", "net_name": "Initia"},
            {"net_type": "QKC", "net_name": "QuarkChain"},
        ]
        rows = map_bithumb_network_catalog(catalog, chains)
        by_type = {row["net_type"]: row for row in rows}
        self.assertEqual(by_type["BTC"]["chain_id"], "bitcoin")
        self.assertEqual(by_type["ETH"]["chain_id"], "ethereum")
        self.assertEqual(by_type["XEC"]["chain_id"], "ecash")
        self.assertEqual(by_type["INIT"]["chain_id"], "initia")
        self.assertIsNone(by_type["QKC"]["chain_id"])
        self.assertEqual(
            set(by_type["QKC"]["chain_ids"]),
            {"qkc_root", *(f"qkc_shard_{i}" for i in range(8))},
        )
        self.assertEqual(len(targeted), 2)

    def test_current_bithumb_public_network_catalog_fixture_is_fully_mapped(self):
        fixture = Path(__file__).resolve().parent / "fixtures" / "bithumb_network_types.json"
        identifiers = json.loads(fixture.read_text(encoding="utf-8"))["network_types"]
        chains = json.loads((Path(__file__).resolve().parents[1] / "chains.json").read_text(encoding="utf-8"))["chains"]
        rows = map_bithumb_network_identifiers(
            [{"net_type": code, "net_name": ""} for code in identifiers], chains
        )
        self.assertEqual(len(rows), 130)
        unresolved = [row for row in rows if not (row.get("chain_ids") or row["chain_id"])]
        self.assertEqual(unresolved, [])
        by_type = {row["net_type"]: row for row in rows}
        self.assertEqual(by_type["QKC"]["mapping_status"], "matched_explicit_network_family")
        self.assertEqual(
            set(by_type["QKC"]["chain_ids"]),
            {"qkc_root", *(f"qkc_shard_{i}" for i in range(8))},
        )
        self.assertEqual(by_type["AVAX"]["chain_id"], "avalanche")
        self.assertEqual(by_type["DOT"]["chain_id"], "polkadot_asset_hub")
        self.assertEqual(by_type["CRO"]["chain_id"], "cronos_pos")
        self.assertEqual(by_type["ARB_ETH"]["chain_id"], "arbitrum")
        self.assertEqual(by_type["BASE_ETH"]["chain_id"], "base")
        self.assertEqual(by_type["ETH"]["chain_id"], "ethereum")
        self.assertEqual(by_type["LINEA"]["chain_id"], "linea")


    def test_parses_bithumb_public_asset_network_rows_and_preserves_multichain_assets(self):
        payload = {"status": "0000", "data": [
            {"currency": "USDT", "net_type": "ETH", "deposit_status": 1, "withdrawal_status": 0},
            {"currency": "USDT", "net_type": "TRX", "deposit_status": 1, "withdrawal_status": 1},
            {"currency": "BTC", "net_type": "BTC", "deposit_status": 1, "withdrawal_status": 1},
        ]}
        rows = parse_bithumb_asset_networks(payload)
        self.assertEqual([(r["currency"], r["net_type"]) for r in rows],
                         [("BTC", "BTC"), ("USDT", "ETH"), ("USDT", "TRX")])
        self.assertEqual(rows[1]["deposit_status"], 1)
        self.assertEqual(rows[1]["withdrawal_status"], 0)

    def test_bithumb_public_asset_network_mapping_uses_exact_network_identifier(self):
        chains = [
            {"chain_id": "ethereum", "ticker": "ETH", "tickers_affected": ["ETH", "USDT"]},
            {"chain_id": "tron", "ticker": "TRX", "tickers_affected": ["TRX", "USDT"]},
            {"chain_id": "bitcoin", "ticker": "BTC", "tickers_affected": ["BTC"]},
        ]
        rows = parse_bithumb_asset_networks({"status": "0000", "data": [
            {"currency": "USDT", "net_type": "ETH", "deposit_status": 1, "withdrawal_status": 1},
            {"currency": "USDT", "net_type": "TRX", "deposit_status": 1, "withdrawal_status": 0},
            {"currency": "NEW", "net_type": "UNKNOWN", "deposit_status": 1, "withdrawal_status": 1},
        ]})
        mapped = map_bithumb_asset_networks(rows, chains)
        mapped_by_pair = {(r["currency"], r["net_type"]): r["chain_id"] for r in mapped}
        self.assertEqual(mapped_by_pair[("USDT", "ETH")], "ethereum")
        self.assertEqual(mapped_by_pair[("USDT", "TRX")], "tron")
        self.assertIsNone(mapped_by_pair[("NEW", "UNKNOWN")])
        report = build_bithumb_asset_network_report(rows, chains)
        self.assertEqual(report["asset_count"], 2)
        self.assertEqual(report["assets"]["USDT"][0]["chain_id"], "ethereum")
        self.assertEqual(report["unresolved_pair_count"], 1)
        self.assertFalse(report["api_key_required"])

    def test_bithumb_asset_network_report_excludes_wallet_only_assets(self):
        chains = [
            {"chain_id": "ethereum", "name": "Ethereum", "ticker": "ETH"},
            {"chain_id": "tron", "name": "Tron", "ticker": "TRX"},
        ]
        rows = [
            {"currency": "USDT", "net_type": "ETH"},
            {"currency": "USDT", "net_type": "TRX"},
            {"currency": "OLD", "net_type": "ETH"},
            {"currency": "OLD2", "net_type": "TRX"},
        ]
        report = build_bithumb_asset_network_report(
            rows, chains, current_market_tickers={"USDT"}
        )
        self.assertTrue(report["current_market_intersection_applied"])
        self.assertEqual(report["current_market_asset_count"], 1)
        self.assertEqual(report["source_asset_count_before_market_filter"], 3)
        self.assertEqual(report["source_asset_network_pair_count_before_market_filter"], 4)
        self.assertEqual(report["excluded_non_market_asset_count"], 2)
        self.assertEqual(report["excluded_non_market_pair_count"], 2)
        self.assertEqual(report["asset_count"], 1)
        self.assertEqual(report["asset_network_pair_count"], 2)
        self.assertEqual(set(report["assets"]), {"USDT"})
        self.assertEqual(
            {(row["currency"], row["net_type"]) for row in report["mappings"]},
            {("USDT", "ETH"), ("USDT", "TRX")},
        )

    def test_bithumb_public_asset_network_parser_rejects_error_payload(self):
        with self.assertRaises(ValueError):
            parse_bithumb_asset_networks({"status": "5600", "data": []})


    def test_exchange_network_review_queue_collects_only_unresolved_or_ambiguous_assets(self):
        report = {
            "exchanges": {
                "Upbit": {
                    "assets": [
                        {"ticker": "ETH", "status": "candidate", "candidate_chain_ids": ["ethereum"],
                         "metadata_candidate_chain_ids": [], "metadata_coin_ids": []},
                        {"ticker": "NEW", "status": "unmapped", "candidate_chain_ids": [],
                         "metadata_candidate_chain_ids": [], "metadata_coin_ids": []},
                        {"ticker": "USDT", "status": "ambiguous",
                         "candidate_chain_ids": ["ethereum", "tron"],
                         "metadata_candidate_chain_ids": ["ethereum"], "metadata_coin_ids": ["tether"]},
                        {"ticker": "DUP", "status": "requires_manual_review_due_to_ticker_name_conflict",
                         "exchange_asset_names": ["Duplicate One", "Duplicate Two"],
                         "candidate_chain_ids": ["ethereum"], "metadata_candidate_chain_ids": [],
                         "metadata_coin_ids": []},
                    ]
                }
            }
        }
        queue = build_exchange_network_review_queue(report)["Upbit"]
        self.assertEqual(queue["review_required_count"], 3)
        self.assertEqual(queue["unmapped_count"], 1)
        self.assertEqual(queue["ambiguous_count"], 1)
        self.assertEqual(queue["name_conflict_count"], 1)
        self.assertEqual(
            {row["ticker"] for row in queue["items"]},
            {"NEW", "USDT", "DUP"},
        )
        self.assertTrue(all(row["verified_chain_id"] is None for row in queue["items"]))
        self.assertTrue(all(
            row["review_status"] == "unverified_manual_review_required"
            for row in queue["items"]
        ))

    def test_exchange_network_review_queue_can_surface_metadata_only_candidates(self):
        report = {
            "exchanges": {
                "Bithumb": {
                    "assets": [{
                        "ticker": "AAA", "status": "candidate",
                        "candidate_chain_ids": ["ethereum"],
                        "metadata_candidate_chain_ids": ["base"],
                        "metadata_coin_ids": ["aaa-coin"],
                    }]
                }
            }
        }
        queue = build_exchange_network_review_queue(report)["Bithumb"]
        self.assertEqual(queue["metadata_only_count"], 1)
        self.assertEqual(queue["items"][0]["review_reason"],
                         "third_party_metadata_candidate_requires_exchange_confirmation")
        self.assertIsNone(queue["items"][0]["verified_chain_id"])

    def test_exchange_network_review_csv_is_excel_friendly_and_never_preconfirms(self):
        queue = build_exchange_network_review_queue({
            "exchanges": {"Upbit": {"assets": [{
                "ticker": "NEW", "status": "unmapped", "candidate_chain_ids": [],
                "metadata_candidate_chain_ids": [], "metadata_coin_ids": [],
            }]}}
        })
        rows = build_exchange_network_review_csv_rows(queue)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["ticker"], "NEW")
        self.assertEqual(rows[0]["verified_chain_id"], "")
        self.assertEqual(rows[0]["review_status"], "unverified_manual_review_required")


class ConfirmedDelistingFilterTests(unittest.TestCase):
    def test_upbit_confirmed_delistings_are_excluded_but_mapo_is_not_assumed(self):
        current = {"BTC", "AHT", "CVC", "REI", "WAVES", "MAPO", "PYR", "EVR"}
        self.assertEqual(
            filter_confirmed_delisted_tickers("Upbit", current),
            {"BTC", "MAPO", "PYR"},
        )

    def test_bithumb_confirmed_delistings_are_excluded(self):
        current = {"BTC", "AHT", "CVC", "REI", "WAVES", "MAPO", "PYR", "EVR"}
        self.assertEqual(
            filter_confirmed_delisted_tickers("Bithumb", current),
            {"BTC"},
        )

    def test_delisting_filter_normalizes_tickers_and_rejects_unknown_exchange(self):
        self.assertEqual(
            filter_confirmed_delisted_tickers("Bithumb", [" btc ", "pyr", "Waves"]),
            {"BTC"},
        )
        with self.assertRaises(ValueError):
            filter_confirmed_delisted_tickers("Other", {"BTC"})



class ConfirmedDelistingNoticeParserTests(unittest.TestCase):
    def test_bithumb_individual_termination_notice_extracts_multiple_tickers(self):
        payload = [
            {"title": "아하토큰(AHT), 시빅(CVC) 거래지원 종료", "category": "거래지원종료"},
            {"title": "레이(REI) 거래지원 종료", "category": "거래지원종료"},
        ]
        self.assertEqual(
            parse_confirmed_delisting_notices("Bithumb", payload),
            {"AHT", "CVC", "REI"},
        )

    def test_upbit_trade_notice_requires_explicit_termination_and_ticker(self):
        payload = {"data": {"notices": [
            {"title": "[거래] 웨이브(WAVES) 거래지원 종료 안내", "category": "거래"},
            {"title": "[거래] 아하토큰(AHT) 거래 유의 종목 지정 안내", "category": "거래"},
            {"title": "[거래] 거래유의종목 및 거래지원 종료 일정 안내", "category": "거래"},
        ]}}
        self.assertEqual(
            parse_confirmed_delisting_notices("Upbit", payload),
            {"WAVES"},
        )

    def test_reconcile_clears_old_exclusion_after_asset_leaves_exchange(self):
        before = set(NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE["Upbit"])
        try:
            NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE["Upbit"].add("TST")
            self.assertEqual(reconcile_notice_confirmed_delistings("Upbit", {"BTC", "ETH"}), ["TST"])
            self.assertIn("TST", filter_confirmed_delisted_tickers("Upbit", {"TST"}))
        finally:
            NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE["Upbit"].clear()
            NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE["Upbit"].update(before)

    def test_dismissed_old_notice_does_not_block_relisted_asset(self):
        exchange = "Upbit"
        old_set = set(NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange])
        old_active = {ticker: set(keys) for ticker, keys in NOTICE_ACTIVE_KEYS_BY_EXCHANGE[exchange].items()}
        old_dismissed = set(NOTICE_DISMISSED_KEYS_BY_EXCHANGE[exchange])
        notice = {"title": "테스트코인(TST) 거래지원 종료 안내", "uuid": "notice-old-123"}
        try:
            self.assertEqual(merge_notice_confirmed_delistings(exchange, [notice]), ["TST"])
            self.assertEqual(reconcile_notice_confirmed_delistings(exchange, {"BTC", "ETH"}), ["TST"])
            self.assertEqual(merge_notice_confirmed_delistings(exchange, [notice]), [])
            self.assertIn("TST", filter_confirmed_delisted_tickers(exchange, {"TST"}))
            new_notice = {"title": "테스트코인(TST) 거래지원 종료 안내", "uuid": "notice-new-456"}
            self.assertEqual(merge_notice_confirmed_delistings(exchange, [new_notice]), ["TST"])
            self.assertNotIn("TST", filter_confirmed_delisted_tickers(exchange, {"TST"}))
        finally:
            NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange].clear()
            NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange].update(old_set)
            NOTICE_ACTIVE_KEYS_BY_EXCHANGE[exchange].clear()
            NOTICE_ACTIVE_KEYS_BY_EXCHANGE[exchange].update(old_active)
            NOTICE_DISMISSED_KEYS_BY_EXCHANGE[exchange].clear()
            NOTICE_DISMISSED_KEYS_BY_EXCHANGE[exchange].update(old_dismissed)

    def test_notice_exclusion_and_retired_notice_keys_round_trip(self):
        import tempfile
        exchange = "Bithumb"
        old_set = set(NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange])
        old_active = {ticker: set(keys) for ticker, keys in NOTICE_ACTIVE_KEYS_BY_EXCHANGE[exchange].items()}
        old_dismissed = set(NOTICE_DISMISSED_KEYS_BY_EXCHANGE[exchange])
        try:
            NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange].clear()
            NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange].add("TST")
            NOTICE_ACTIVE_KEYS_BY_EXCHANGE[exchange].clear()
            NOTICE_ACTIVE_KEYS_BY_EXCHANGE[exchange]["TST"] = {"Bithumb:notice-123"}
            NOTICE_DISMISSED_KEYS_BY_EXCHANGE[exchange].clear()
            NOTICE_DISMISSED_KEYS_BY_EXCHANGE[exchange].add("Bithumb:notice-old")
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "notice_state.json"
                save_notice_confirmed_delistings(NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE, path)
                NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange].clear()
                NOTICE_ACTIVE_KEYS_BY_EXCHANGE[exchange].clear()
                NOTICE_DISMISSED_KEYS_BY_EXCHANGE[exchange].clear()
                loaded = load_notice_confirmed_delistings(path)
                self.assertEqual(loaded[exchange], {"TST"})
                self.assertEqual(NOTICE_ACTIVE_KEYS_BY_EXCHANGE[exchange]["TST"], {"Bithumb:notice-123"})
                self.assertIn("Bithumb:notice-old", NOTICE_DISMISSED_KEYS_BY_EXCHANGE[exchange])
        finally:
            NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange].clear()
            NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange].update(old_set)
            NOTICE_ACTIVE_KEYS_BY_EXCHANGE[exchange].clear()
            NOTICE_ACTIVE_KEYS_BY_EXCHANGE[exchange].update(old_active)
            NOTICE_DISMISSED_KEYS_BY_EXCHANGE[exchange].clear()
            NOTICE_DISMISSED_KEYS_BY_EXCHANGE[exchange].update(old_dismissed)

    def test_relisted_asset_state_survives_persistence(self):
        import tempfile
        exchange = "Bithumb"
        old_relisted = set(NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange])
        old_active = {ticker: set(keys) for ticker, keys in NOTICE_ACTIVE_KEYS_BY_EXCHANGE[exchange].items()}
        try:
            NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange].clear()
            NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange].add("TST")
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "notice_state.json"
                save_notice_confirmed_delistings(NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE, path)
                NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange].clear()
                load_notice_confirmed_delistings(path)
                self.assertIn("TST", NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange])
                self.assertEqual(filter_confirmed_delisted_tickers(exchange, {"TST"}), {"TST"})
        finally:
            NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange].clear()
            NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange].update(old_relisted)
            NOTICE_ACTIVE_KEYS_BY_EXCHANGE[exchange].clear()
            NOTICE_ACTIVE_KEYS_BY_EXCHANGE[exchange].update(old_active)

    def test_current_market_snapshot_clears_legacy_static_delisting(self):
        exchange = "Upbit"
        old_static = set(CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE[exchange])
        old_relisted = set(NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange])
        try:
            CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE[exchange].add("TST")
            previous = {f"OLD{i:03d}" for i in range(120)}
            current = set(previous) | {"TST"}
            self.assertEqual(
                reconcile_notice_confirmed_delistings(exchange, current, previous), ["TST"]
            )
            self.assertEqual(filter_confirmed_delisted_tickers(exchange, {"TST"}), {"TST"})
        finally:
            CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE[exchange].clear()
            CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE[exchange].update(old_static)
            NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange].clear()
            NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange].update(old_relisted)

    def test_suspiciously_small_market_snapshot_cannot_clear_static_exclusion(self):
        exchange = "Bithumb"
        old_static = set(CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE[exchange])
        old_relisted = set(NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange])
        try:
            CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE[exchange].add("TST")
            result = reconcile_notice_confirmed_delistings(exchange, {"BTC", "TST"}, {"BTC", "ETH", "SOL"})
            self.assertEqual(result, [])
            self.assertIn("TST", CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE[exchange])
        finally:
            CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE[exchange].clear()
            CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE[exchange].update(old_static)
            NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange].clear()
            NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange].update(old_relisted)

    def test_relisting_requires_explicit_phrase_and_ticker(self):
        payload = [
            {"title": "테스트코인(TST) 거래지원 개시 안내"},
            {"title": "다른코인(OTH) 재상장 안내"},
            {"title": "테스트코인(TST) 거래지원 재개 안내"},
            {"title": "거래지원 개시 일정 안내"},
        ]
        self.assertEqual(parse_explicit_relisting_notices("Upbit", payload), {"TST", "OTH"})

    def test_explicit_relisting_clears_static_and_dynamic_exclusions(self):
        exchange = "Upbit"
        old_static = set(CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE[exchange])
        old_dynamic = set(NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange])
        old_relisted = set(NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange])
        try:
            CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE[exchange].add("TST")
            NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange].add("TST")
            restored = merge_explicit_relisting_notices(
                exchange, [{"title": "테스트코인(TST) 재상장 안내", "uuid": "listing-2"}]
            )
            self.assertEqual(restored, ["TST"])
            self.assertEqual(filter_confirmed_delisted_tickers(exchange, {"TST"}), {"TST"})
            merge_notice_confirmed_delistings(
                exchange, [{"title": "테스트코인(TST) 거래지원 종료 안내", "uuid": "delist-3"}]
            )
            self.assertEqual(filter_confirmed_delisted_tickers(exchange, {"TST"}), set())
        finally:
            CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE[exchange].clear()
            CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE[exchange].update(old_static)
            NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange].clear()
            NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange].update(old_dynamic)
            NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange].clear()
            NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange].update(old_relisted)

    def test_notice_merge_is_exchange_specific_and_filter_applies_it(self):
        before = set(NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE["Upbit"])
        try:
            newly = merge_notice_confirmed_delistings(
                "Upbit", [{"title": "테스트코인(TST) 거래지원 종료 안내"}]
            )
            self.assertEqual(newly, ["TST"])
            self.assertIn("TST", filter_confirmed_delisted_tickers("Bithumb", {"TST"}))
            self.assertEqual(filter_confirmed_delisted_tickers("Upbit", {"TST"}), set())
        finally:
            NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE["Upbit"].clear()
            NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE["Upbit"].update(before)


if __name__ == "__main__":
    unittest.main()


class RelistingExceptionLifecycleTests(unittest.TestCase):
    def test_complete_market_snapshot_prunes_stale_relisting_exemption(self):
        exchange = "Upbit"
        old_relisted = set(NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange])
        old_static = set(CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE[exchange])
        old_notice = set(NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange])
        try:
            current = {f"COIN{i}" for i in range(100)}
            current.add("BBB")
            previous = set(current) | {"AAA"}
            NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange] = {"AAA", "BBB"}
            CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE[exchange] = {"AAA", "BBB"}
            NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange] = set()

            app_reconciled = reconcile_notice_confirmed_delistings(
                exchange, current, previous
            )

            self.assertIn("BBB", app_reconciled)
            self.assertNotIn("AAA", NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange])
            self.assertIn("BBB", NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange])
            filtered = filter_confirmed_delisted_tickers(exchange, {"AAA", "BBB"})
            self.assertEqual(filtered, {"BBB"})
        finally:
            NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange] = old_relisted
            CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE[exchange] = old_static
            NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange] = old_notice
