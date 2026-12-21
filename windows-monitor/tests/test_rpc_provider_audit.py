import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import (
    halt_confirmation_verified,
    stall_threshold_seconds,
    rpc_endpoint_provider_identity,
    rpc_provider_audit,
)


class RpcProviderAuditTests(unittest.TestCase):
    def test_kallubi_bsv_node_is_recognized_as_its_own_documented_operator(self):
        endpoint = "https://node.kallubi-bsv-explorer.de/v1/bsv/main"
        self.assertEqual(rpc_endpoint_provider_identity(endpoint, "kallubi"), "kallubi")
        chain = {
            "rpc_endpoints": [endpoint],
            "rpc_endpoint_providers": {endpoint: "kallubi"},
        }
        audit = rpc_provider_audit(chain, responding=1)
        self.assertEqual(audit["known_provider_count"], 1)
        self.assertEqual(audit["unique_provider_count"], 1)
        self.assertFalse(audit["independence_verified"])


    def test_bsv_uses_kallubi_as_independent_second_endpoint(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        bsv = next(chain for chain in config["chains"] if chain["chain_id"] == "bsv")
        endpoint = "https://node.kallubi-bsv-explorer.de/v1/bsv/main"
        self.assertIn(endpoint, bsv["rpc_endpoints"])
        self.assertEqual(bsv["rpc_type_by_endpoint"][endpoint], "bsv_chain_info")
        self.assertEqual(rpc_endpoint_provider_identity(endpoint, bsv["rpc_endpoint_providers"][endpoint]), "kallubi")
        audit = rpc_provider_audit(bsv, responding=2)
        self.assertTrue(audit["independence_verified"])
        self.assertTrue(halt_confirmation_verified(bsv, responding=2, agreeing=2))

    def test_siacoin_stall_threshold_has_margin_for_observed_long_block_gaps(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        siacoin = next(chain for chain in config["chains"] if chain["chain_id"] == "siacoin")
        self.assertEqual(stall_threshold_seconds(siacoin), 3600)

    def test_documented_publicnode_and_polkachu_domains_are_distinct(self):
        chain = {
            "rpc_endpoints": [
                "https://cosmos-rpc.publicnode.com",
                "https://cosmos-rpc.polkachu.com",
            ],
            "rpc_endpoint_providers": {
                "https://cosmos-rpc.publicnode.com": "publicnode_allnodes",
                "https://cosmos-rpc.polkachu.com": "polkachu",
            },
        }
        audit = rpc_provider_audit(chain, responding=2)
        self.assertTrue(audit["independence_verified"])
        self.assertEqual(audit["unique_provider_count"], 2)
        self.assertTrue(halt_confirmation_verified(chain, responding=2, agreeing=2))

    def test_provider_identity_requires_https_and_rejects_embedded_credentials(self):
        invalid_endpoints = [
            ("http://cosmos-rpc.publicnode.com", "publicnode_allnodes"),
            ("https://user@cosmos-rpc.publicnode.com", "publicnode_allnodes"),
            ("https://user:secret@cosmos-rpc.polkachu.com", "polkachu"),
            ("https://rpc.ankr.com:invalid", "ankr"),
        ]
        for endpoint, label in invalid_endpoints:
            with self.subTest(endpoint=endpoint):
                self.assertIsNone(rpc_endpoint_provider_identity(endpoint, label))

        chain = {
            "rpc_endpoints": [
                "http://cosmos-rpc.publicnode.com",
                "https://user@cosmos-rpc.polkachu.com",
            ],
            "rpc_endpoint_providers": {
                "http://cosmos-rpc.publicnode.com": "publicnode_allnodes",
                "https://user@cosmos-rpc.polkachu.com": "polkachu",
            },
        }
        audit = rpc_provider_audit(chain, responding=2)
        self.assertFalse(audit["independence_verified"])
        self.assertEqual(audit["known_provider_count"], 0)

    def test_label_without_matching_documented_domain_is_not_verified(self):
        endpoint = "https://attacker-controlled.example/rpc"
        self.assertIsNone(rpc_endpoint_provider_identity(endpoint, "polkachu"))
        chain = {
            "rpc_endpoints": [endpoint, "https://other.example/rpc"],
            "rpc_endpoint_providers": {
                endpoint: "polkachu",
                "https://other.example/rpc": "operator_b",
            },
        }
        self.assertFalse(rpc_provider_audit(chain, responding=2)["independence_verified"])
        self.assertFalse(halt_confirmation_verified(chain, responding=2, agreeing=2))

    def test_unknown_and_gateway_endpoints_block_independence(self):
        chain = {
            "rpc_endpoints": [
                "https://cosmos-rpc.publicnode.com",
                "https://cosmos.drpc.org",
            ],
            "rpc_endpoint_providers": {
                "https://cosmos-rpc.publicnode.com": "publicnode_allnodes",
                "https://cosmos.drpc.org": "drpc_gateway",
            },
        }
        audit = rpc_provider_audit(chain, responding=2)
        self.assertFalse(audit["independence_verified"])
        self.assertEqual(audit["gateway_endpoint_count"], 1)
        self.assertFalse(halt_confirmation_verified(chain, responding=2, agreeing=2))

    def test_same_operator_cannot_be_counted_twice(self):
        chain = {
            "rpc_endpoints": [
                "https://cosmos-rpc.publicnode.com",
                "https://sei-rpc.publicnode.com",
            ],
            "rpc_endpoint_providers": {
                "https://cosmos-rpc.publicnode.com": "publicnode_allnodes",
                "https://sei-rpc.publicnode.com": "publicnode_allnodes",
            },
        }
        audit = rpc_provider_audit(chain, responding=2)
        self.assertFalse(audit["independence_verified"])
        self.assertEqual(audit["unique_provider_count"], 1)

    def test_exact_documented_provider_hosts_are_recognized(self):
        cases = [
            ("https://axelar-rpc.qubelabs.io/rpc", "qubelabs", "qubelabs"),
            ("https://asset-hub-polkadot-rpc.n.dwellir.com", "dwellir", "dwellir"),
            ("https://rpc.hippo.nodestake.org", "nodestake", "nodestake"),
            ("https://hippo-mainnet-rpc.shazoes.xyz", "shazoes", "shazoes"),
            ("https://hippo.rpc.nodeshub.online", "nodeshub", "nodeshub"),
            ("https://gensyn-mainnet.g.alchemy.com/v2/REDACTED", "alchemy", "alchemy"),
        ]
        for endpoint, label, expected in cases:
            with self.subTest(label=label):
                self.assertEqual(rpc_endpoint_provider_identity(endpoint, label), expected)

    def test_provider_label_cannot_be_reused_on_sibling_or_unrelated_host(self):
        cases = [
            ("https://fake.qubelabs.io", "qubelabs"),
            ("https://asset-hub-kusama-rpc.n.dwellir.com", "dwellir"),
            ("https://rpc.other.nodestake.org", "nodestake"),
            ("https://fake.shazoes.xyz", "shazoes"),
            ("https://fake.nodeshub.online", "nodeshub"),
            ("https://other-mainnet.g.alchemy.com/v2/key", "alchemy"),
        ]
        for endpoint, label in cases:
            with self.subTest(label=label, endpoint=endpoint):
                self.assertIsNone(rpc_endpoint_provider_identity(endpoint, label))

    def test_hippo_three_documented_operators_form_independent_quorum(self):
        endpoints = [
            "https://rpc.hippo.nodestake.org",
            "https://hippo-mainnet-rpc.shazoes.xyz",
            "https://hippo.rpc.nodeshub.online",
        ]
        chain = {
            "rpc_endpoints": endpoints,
            "rpc_endpoint_providers": dict(zip(
                endpoints, ["nodestake", "shazoes", "nodeshub"]
            )),
        }
        audit = rpc_provider_audit(chain, responding=3)
        self.assertTrue(audit["independence_verified"])
        self.assertEqual(audit["unique_provider_count"], 3)
        self.assertTrue(halt_confirmation_verified(chain, responding=3, agreeing=2))

    def test_configured_hippo_endpoints_are_four_distinct_documented_operators(self):
        import json
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        hippo = next(chain for chain in chains if chain["chain_id"] == "hippo")
        audit = rpc_provider_audit(hippo, responding=len(hippo["rpc_endpoints"]))
        self.assertTrue(audit["independence_verified"])
        self.assertEqual(audit["endpoint_count"], 4)
        self.assertEqual(audit["known_provider_count"], 4)
        self.assertEqual(audit["unique_provider_count"], 4)
        self.assertEqual(audit["unknown_endpoint_count"], 0)

    def test_every_endpoint_must_respond(self):
        chain = {
            "rpc_endpoints": [
                "https://cosmos-rpc.publicnode.com",
                "https://cosmos-rpc.polkachu.com",
            ],
            "rpc_endpoint_providers": {
                "https://cosmos-rpc.publicnode.com": "publicnode_allnodes",
                "https://cosmos-rpc.polkachu.com": "polkachu",
            },
        }
        self.assertFalse(rpc_provider_audit(chain, responding=1)["independence_verified"])


    def test_sia_foundation_explored_api_domain_is_recognized_exactly(self):
        self.assertEqual(
            rpc_endpoint_provider_identity("https://api.sia.tech/explored", "sia_foundation"),
            "sia_foundation",
        )
        self.assertIsNone(
            rpc_endpoint_provider_identity("https://api.sia.tech.attacker.example/explored", "sia_foundation")
        )
        self.assertIsNone(
            rpc_endpoint_provider_identity("https://sub.api.sia.tech/explored", "sia_foundation")
        )

    def test_sei_foundation_native_rpc_domain_is_recognized_exactly(self):
        self.assertEqual(
            rpc_endpoint_provider_identity("https://rpc.sei-apis.com", "sei_foundation"),
            "sei_foundation",
        )
        self.assertIsNone(
            rpc_endpoint_provider_identity("https://rpc.sei-apis.com.attacker.example", "sei_foundation")
        )
        self.assertIsNone(
            rpc_endpoint_provider_identity("https://evm-rpc.sei-apis.com", "sei_foundation")
        )

    def test_thirdweb_world_chain_rpc_operator_is_recognized_exactly(self):
        self.assertEqual(
            rpc_endpoint_provider_identity("https://480.rpc.thirdweb.com", "thirdweb"),
            "thirdweb",
        )
        self.assertIsNone(
            rpc_endpoint_provider_identity("https://480.rpc.thirdweb.com.attacker.example", "thirdweb")
        )
        self.assertIsNone(
            rpc_endpoint_provider_identity("http://480.rpc.thirdweb.com", "thirdweb")
        )

    def test_official_chain_operator_domains_are_recognized_exactly(self):
        cases = [
            ("https://sentry.tm.mainnet.asia.injective.network", "injective_foundation", "injective_foundation"),
            ("https://arb1.arbitrum.io/rpc", "arbitrum_official", "arbitrum_official"),
            ("https://api.avax.network/ext/bc/C/rpc", "ava_labs", "ava_labs"),
        ]
        for endpoint, label, expected in cases:
            with self.subTest(endpoint=endpoint):
                self.assertEqual(rpc_endpoint_provider_identity(endpoint, label), expected)
        spoofed = [
            ("https://sentry.tm.mainnet.asia.injective.network.attacker.example", "injective_foundation"),
            ("https://arb1.arbitrum.io.attacker.example/rpc", "arbitrum_official"),
            ("https://api.avax.network.attacker.example/ext/bc/C/rpc", "ava_labs"),
        ]
        for endpoint, label in spoofed:
            with self.subTest(spoofed=endpoint):
                self.assertIsNone(rpc_endpoint_provider_identity(endpoint, label))

    def test_configured_injective_arbitrum_and_avalanche_endpoints_are_independently_identified(self):
        import json
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        for chain_id in ("injective", "arbitrum", "avalanche"):
            with self.subTest(chain_id=chain_id):
                chain = next(item for item in chains if item["chain_id"] == chain_id)
                audit = rpc_provider_audit(chain, responding=len(chain["rpc_endpoints"]))
                self.assertTrue(audit["independence_verified"])
                self.assertEqual(audit["unique_provider_count"], 2)

    def test_official_kava_nodely_solana_optimism_and_bnb_domains_are_exact(self):
        cases = [
            ("https://rpc.kava.io", "kava_labs", "kava_labs"),
            ("https://eth.nodely.dev", "nodely", "nodely"),
            ("https://api.mainnet.solana.com", "solana_labs", "solana_labs"),
            ("https://mainnet.optimism.io", "optimism_foundation", "optimism_foundation"),
            ("https://bsc-dataseed.bnbchain.org", "bnb_chain", "bnb_chain"),
        ]
        for endpoint, label, expected in cases:
            with self.subTest(endpoint=endpoint):
                self.assertEqual(rpc_endpoint_provider_identity(endpoint, label), expected)
                self.assertIsNone(rpc_endpoint_provider_identity(endpoint + ".attacker.example", label))

    def test_configured_official_endpoints_complete_provider_independence(self):
        import json
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        for chain_id in ("kava", "ethereum", "solana", "optimism", "bnb_smart_chain"):
            with self.subTest(chain_id=chain_id):
                chain = next(item for item in chains if item["chain_id"] == chain_id)
                audit = rpc_provider_audit(chain, responding=len(chain["rpc_endpoints"]))
                self.assertTrue(audit["independence_verified"])
                self.assertEqual(audit["unique_provider_count"], 2)

    def test_configured_sei_endpoints_are_independent_when_both_respond(self):
        import json
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        sei = next(chain for chain in chains if chain["chain_id"] == "sei")
        audit = rpc_provider_audit(sei, responding=len(sei["rpc_endpoints"]))
        self.assertTrue(audit["independence_verified"])
        self.assertEqual(audit["unique_provider_count"], 2)
        self.assertTrue(halt_confirmation_verified(sei, responding=2, agreeing=2))


    def test_new_exact_official_provider_hosts_are_recognized(self):
        cases = [
            ("https://forno.celo.org", "celo_clabs", "celo_clabs"),
            ("https://rpc.polkadot.io", "polkadot_official", "polkadot_official"),
            ("https://api.trongrid.io", "trongrid", "trongrid"),
            ("https://graphql.mainnet.sui.io/graphql", "sui_foundation", "sui_foundation"),
        ]
        for endpoint, label, expected in cases:
            with self.subTest(endpoint=endpoint):
                self.assertEqual(rpc_endpoint_provider_identity(endpoint, label), expected)
        spoofed_hosts = [
            ("https://forno.celo.org.attacker.example", "celo_clabs"),
            ("https://rpc.polkadot.io.attacker.example", "polkadot_official"),
            ("https://api.trongrid.io.attacker.example", "trongrid"),
            ("https://graphql.mainnet.sui.io.attacker.example/graphql", "sui_foundation"),
        ]
        for endpoint, label in spoofed_hosts:
            with self.subTest(spoofed_endpoint=endpoint):
                self.assertIsNone(rpc_endpoint_provider_identity(endpoint, label))

    def test_new_official_provider_labels_complete_live_catalogue_pairs(self):
        import json
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        for chain_id in ("celo", "polkadot", "tron"):
            with self.subTest(chain_id=chain_id):
                chain = next(item for item in chains if item["chain_id"] == chain_id)
                audit = rpc_provider_audit(chain, responding=len(chain["rpc_endpoints"]))
                self.assertTrue(audit["independence_verified"])
                self.assertEqual(audit["unique_provider_count"], 2)


    def test_sui_foundation_and_ankr_only_verify_when_both_endpoints_respond(self):
        import json
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        sui = next(item for item in chains if item["chain_id"] == "sui")
        self.assertFalse(
            rpc_provider_audit(sui, responding=1)["independence_verified"]
        )
        audit = rpc_provider_audit(sui, responding=len(sui["rpc_endpoints"]))
        self.assertTrue(audit["independence_verified"])
        self.assertEqual(audit["unique_provider_count"], 2)


if __name__ == "__main__":
    unittest.main()
