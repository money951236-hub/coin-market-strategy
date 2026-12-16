"""Sanity checks for the monitored-chain and exchange mapping registries."""
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config"
SUPPORTED_RPC_TYPES = {
    "tendermint", "evm", "solana", "sui", "aptos", "algorand",
    "cardano", "substrate", "tezos", "bitcoin_explorer", "dogecoin", "xrpl", "tron", "hive", "vechain", "hedera",
}


class ChainConfigTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.chain_payload = json.loads((CONFIG / "chains.json").read_text(encoding="utf-8"))
        cls.mapping_payload = json.loads((CONFIG / "asset_networks.json").read_text(encoding="utf-8"))
        cls.chains = cls.chain_payload["chains"]
        cls.chain_ids = {row["chain_id"] for row in cls.chains}

    def test_chain_ids_are_unique_and_nonempty(self):
        ids = [row.get("chain_id") for row in self.chains]
        self.assertTrue(all(ids), "Every chain needs a chain_id")
        self.assertEqual(len(ids), len(set(ids)), "Duplicate chain_id found")

    def test_every_chain_uses_a_supported_rpc_fetcher(self):
        for chain in self.chains:
            with self.subTest(chain=chain.get("chain_id")):
                self.assertIn(chain.get("rpc_type"), SUPPORTED_RPC_TYPES)
                self.assertTrue(chain.get("rpc_endpoints"))
                self.assertGreater(float(chain.get("avg_block_time", 0)), 0)
                if chain.get("rpc_type") == "evm":
                    self.assertIsInstance(chain.get("expected_chain_id"), int)

    def test_additional_evm_network_chain_ids(self):
        by_id = {row["chain_id"]: row for row in self.chains}
        expected = {
            "bnb_smart_chain": 56,
            "base": 8453,
            "kaia": 8217,
        }
        for chain_id, expected_chain_id in expected.items():
            with self.subTest(chain=chain_id):
                self.assertEqual(by_id[chain_id]["rpc_type"], "evm")
                self.assertEqual(by_id[chain_id]["expected_chain_id"], expected_chain_id)
                self.assertGreaterEqual(len(by_id[chain_id]["rpc_endpoints"]), 2)

    def test_every_exchange_mapping_targets_a_configured_chain(self):
        for mapping in self.mapping_payload["assets"]:
            with self.subTest(market=mapping.get("market"), exchange=mapping.get("exchange")):
                self.assertIn(mapping.get("network_id"), self.chain_ids)
                self.assertTrue(mapping.get("market"))
                self.assertTrue(mapping.get("verification_source"))

    def test_xrpl_has_two_public_endpoints_and_finalized_ledger_fetcher(self):
        by_id = {row["chain_id"]: row for row in self.chains}
        xrpl = by_id["xrpl"]
        self.assertEqual(xrpl["rpc_type"], "xrpl")
        self.assertGreaterEqual(len(xrpl["rpc_endpoints"]), 2)
        self.assertTrue(all(url.startswith("https://") for url in xrpl["rpc_endpoints"]))

    def test_hive_has_two_public_https_nodes(self):
        by_id = {row["chain_id"]: row for row in self.chains}
        hive = by_id["hive"]
        self.assertEqual(hive["rpc_type"], "hive")
        self.assertGreaterEqual(len(hive["rpc_endpoints"]), 2)
        self.assertTrue(all(url.startswith("https://") for url in hive["rpc_endpoints"]))

    def test_verified_tron_token_markets_have_contract_addresses(self):
        expected = {
            ("Upbit", "KRW-BTT"): "TAFjULxiVgT4qWk6UZwjqwZXTSaGaqnVp4",
            ("Bithumb", "KRW-BTT"): "TAFjULxiVgT4qWk6UZwjqwZXTSaGaqnVp4",
            ("Upbit", "KRW-JST"): "TCFLL5dx5ZJdKnWuesXxi1VPwjLVmWZZy9",
            ("Bithumb", "KRW-JST"): "TCFLL5dx5ZJdKnWuesXxi1VPwjLVmWZZy9",
            ("Bithumb", "KRW-SUN"): "TSSMHYeV2uE9qYH95DqyoCuNCzEL1NvU3S",
            ("Bithumb", "KRW-NFT"): "TFczxzPhnThNSqr5by8tvxsdCFRRz6cPNq",
        }
        rows = {
            (row["exchange"], row["market"]): row
            for row in self.mapping_payload["assets"]
            if row.get("network_id") == "tron" and row.get("mapping_type") == "token"
        }
        for key, contract in expected.items():
            with self.subTest(market=key):
                self.assertIn(key, rows)
                self.assertEqual(rows[key]["contract_address"], contract)

    def test_upbit_hive_market_maps_to_hive_mainnet(self):
        rows = [
            row for row in self.mapping_payload["assets"]
            if row.get("exchange") == "Upbit" and row.get("market") == "KRW-HIVE"
        ]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["network_id"], "hive")
        self.assertEqual(rows[0]["mapping_type"], "native")

    def test_tron_has_fullnode_and_solidified_public_endpoints(self):
        by_id = {row["chain_id"]: row for row in self.chains}
        tron = by_id["tron"]
        self.assertEqual(tron["rpc_type"], "tron")
        self.assertGreaterEqual(len(tron["rpc_endpoints"]), 2)
        self.assertTrue(any("tron-solidity-rpc" in url for url in tron["rpc_endpoints"]))
        self.assertTrue(any("tron-rpc" in url for url in tron["rpc_endpoints"]))

    def test_upbit_xrp_market_maps_to_xrp_ledger(self):
        rows = [
            row for row in self.mapping_payload["assets"]
            if row.get("exchange") == "Upbit" and row.get("market") == "KRW-XRP"
        ]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["network_id"], "xrpl")
        self.assertEqual(rows[0]["mapping_type"], "native")

    def test_upbit_native_markets_map_to_their_verified_networks(self):
        expected = {
            "KRW-ADA": "cardano",
            "KRW-ALGO": "algorand",
            "KRW-AKT": "akash",
            "KRW-APT": "aptos",
            "KRW-ATOM": "cosmoshub",
            "KRW-CELO": "celo",
            "KRW-CRO": "cronos_pos",
            "KRW-INJ": "injective",
            "KRW-KAVA": "kava",
            "KRW-SEI": "sei",
            "KRW-SOL": "solana",
            "KRW-SUI": "sui",
            "KRW-TIA": "celestia",
        }
        for market, network_id in expected.items():
            rows = [
                row for row in self.mapping_payload["assets"]
                if row.get("exchange") == "Upbit" and row.get("market") == market
            ]
            with self.subTest(market=market):
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["network_id"], network_id)
                self.assertEqual(rows[0]["mapping_type"], "native")

    def test_vechain_has_two_public_https_nodes_and_vet_mapping(self):
        by_id = {row["chain_id"]: row for row in self.chains}
        vechain = by_id["vechain"]
        self.assertEqual(vechain["rpc_type"], "vechain")
        self.assertGreaterEqual(len(vechain["rpc_endpoints"]), 2)
        self.assertTrue(all(url.startswith("https://") for url in vechain["rpc_endpoints"]))
        for market in ("KRW-VET", "KRW-VTHO"):
            rows = [
                row for row in self.mapping_payload["assets"]
                if row.get("exchange") == "Upbit" and row.get("market") == market
            ]
            with self.subTest(market=market):
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["network_id"], "vechain")
                self.assertEqual(rows[0]["mapping_type"], "native")

    def test_hedera_has_public_mirror_node_and_hbar_mapping(self):
        by_id = {row["chain_id"]: row for row in self.chains}
        hedera = by_id["hedera"]
        self.assertEqual(hedera["rpc_type"], "hedera")
        self.assertTrue(any("mirrornode.hedera.com" in url for url in hedera["rpc_endpoints"]))
        for exchange in ("Upbit", "Bithumb"):
            rows = [
                row for row in self.mapping_payload["assets"]
                if row.get("exchange") == exchange and row.get("market") == "KRW-HBAR"
            ]
            with self.subTest(exchange=exchange):
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["network_id"], "hedera")
                self.assertEqual(rows[0]["mapping_type"], "native")

    def test_upbit_dot_maps_to_asset_hub_with_two_public_endpoints(self):
        by_id = {row["chain_id"]: row for row in self.chains}
        asset_hub = by_id["polkadot_asset_hub"]
        self.assertEqual(asset_hub["rpc_type"], "substrate")
        self.assertEqual(asset_hub["avg_block_time"], 12)
        self.assertGreaterEqual(len(asset_hub["rpc_endpoints"]), 2)
        self.assertTrue(all(url.startswith("https://") for url in asset_hub["rpc_endpoints"]))
        self.assertTrue(any("public-sidecar.parity-chains.parity.io/blocks/head" in url for url in asset_hub["rpc_endpoints"]))
        rows = [
            row for row in self.mapping_payload["assets"]
            if row.get("exchange") == "Upbit" and row.get("market") == "KRW-DOT"
        ]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["network_id"], "polkadot_asset_hub")
        self.assertEqual(rows[0]["mapping_type"], "native")

    def test_native_bitcoin_and_ethereum_networks_exist(self):
        by_id = {row["chain_id"]: row for row in self.chains}
        self.assertEqual(by_id["bitcoin"]["rpc_type"], "bitcoin_explorer")
        self.assertEqual(by_id["ethereum"]["rpc_type"], "evm")
        self.assertGreaterEqual(len(by_id["bitcoin"]["rpc_endpoints"]), 2)
        self.assertGreaterEqual(len(by_id["ethereum"]["rpc_endpoints"]), 2)



    def test_dogecoin_has_two_public_rpc_endpoints_and_both_exchange_markets(self):
        by_id = {row["chain_id"]: row for row in self.chains}
        doge = by_id["dogecoin"]
        self.assertEqual(doge["rpc_type"], "dogecoin")
        self.assertEqual(doge["avg_block_time"], 60)
        self.assertGreaterEqual(len(doge["rpc_endpoints"]), 2)
        self.assertTrue(all(url.startswith("https://") for url in doge["rpc_endpoints"]))
        for exchange in ("Upbit", "Bithumb"):
            rows = [
                row for row in self.mapping_payload["assets"]
                if row.get("exchange") == exchange and row.get("market") == "KRW-DOGE"
            ]
            with self.subTest(exchange=exchange):
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["network_id"], "dogecoin")
                self.assertEqual(rows[0]["mapping_type"], "native")


if __name__ == "__main__":
    unittest.main()