import json
import sys
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import live_rpc_smoke
import probe_initia_progression




class ProbeStatusClassificationTests(unittest.TestCase):
    def test_multiple_initia_endpoints_with_one_response_are_partial(self):
        status = live_rpc_smoke.classify_probe_status(
            [{"ok": True, "height": "24692814"}, {"ok": False}, {"ok": False}],
            {"status": "single", "responding": 1, "agreeing": 1},
        )
        self.assertEqual(status, "PARTIAL_RESPONSE")

    def test_only_one_configured_rpc_is_single_endpoint(self):
        status = live_rpc_smoke.classify_probe_status(
            [{"ok": True, "height": "24692814"}],
            {"status": "single", "responding": 1, "agreeing": 1},
        )
        self.assertEqual(status, "SINGLE_ENDPOINT")

    def test_two_matching_endpoints_are_described_as_height_agreement(self):
        status = live_rpc_smoke.classify_probe_status(
            [{"ok": True, "height": "100"}, {"ok": True, "height": "100"}],
            {"status": "quorum", "responding": 2, "agreeing": 2},
        )
        self.assertEqual(status, "HEIGHTS_AGREE")

    def test_partial_rpc_availability_is_not_labeled_pass(self):
        status = live_rpc_smoke.classify_probe_status(
            [{"ok": True, "height": "100"}, {"ok": False, "error": "502"}],
            {"status": "single", "responding": 1, "agreeing": 1},
        )
        self.assertEqual(status, "PARTIAL_RESPONSE")

    def test_disagreeing_rpc_heights_are_explicit(self):
        status = live_rpc_smoke.classify_probe_status(
            [{"ok": True, "height": "100"}, {"ok": True, "height": "200"}],
            {"status": "divergent", "responding": 2, "agreeing": 1},
        )
        self.assertEqual(status, "DIVERGENT_HEIGHTS")

    def test_all_rpc_failures_remain_unavailable(self):
        status = live_rpc_smoke.classify_probe_status(
            [{"ok": False, "error": "timeout"}],
            {"status": "no_response", "responding": 0, "agreeing": 0},
        )
        self.assertEqual(status, "UNAVAILABLE")


class ConfiguredRpcIdentityProbeTests(unittest.TestCase):
    def test_live_probe_passes_expected_initia_network_id_to_tendermint_adapter(self):
        class FakeResponse:
            status_code = 200
            def raise_for_status(self):
                return None

        class FakeClient:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        chain = {
            "chain_id": "initia",
            "name": "Initia Mainnet",
            "ticker": "INIT",
            "rpc_type": "tendermint",
            "expected_network_id": "interwoven-1",
            "rpc_endpoints": ["https://rpc.initia.xyz"],
        }
        with patch.object(live_rpc_smoke.httpx, "Client", return_value=FakeClient()), \
             patch.object(live_rpc_smoke.app, "rpc_height", return_value=12345) as height_probe, \
             patch.object(live_rpc_smoke.app, "rpc_latest_block_timestamp", return_value=None):
            returned_chain, endpoints = live_rpc_smoke.probe(chain)

        self.assertIs(returned_chain, chain)
        self.assertTrue(endpoints[0]["ok"])
        self.assertEqual(endpoints[0]["height"], "12345")
        self.assertEqual(height_probe.call_args.kwargs["expected_network_id"], "interwoven-1")






class SiaApiSurfaceConsistencyTests(unittest.TestCase):
    def test_same_provider_matching_surfaces_are_never_independent_quorum(self):
        payloads = [
            {"index": {"height": 607300}},
            {"height": 607300},
        ]
        class FakeResponse:
            def __init__(self, payload): self.payload = payload
            def raise_for_status(self): return None
            def json(self): return self.payload
        class FakeClient:
            def __init__(self, *args, **kwargs): self.calls = 0
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def get(self, url):
                response = FakeResponse(payloads[self.calls])
                self.calls += 1
                return response
        with patch.object(live_rpc_smoke.httpx, "Client", FakeClient):
            result = live_rpc_smoke.probe_sia_api_surface_consistency()
        self.assertEqual(result["status"], "MATCH")
        self.assertEqual(result["height_difference"], 0)
        self.assertFalse(result["independent_provider"])
        self.assertFalse(result["production_quorum"])

    def test_mismatched_surfaces_are_reported_without_claiming_chain_halt(self):
        payloads = [{"index": {"height": 607300}}, {"height": 607298}]
        class FakeResponse:
            def __init__(self, payload): self.payload = payload
            def raise_for_status(self): return None
            def json(self): return self.payload
        class FakeClient:
            def __init__(self, *args, **kwargs): self.calls = 0
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def get(self, url):
                response = FakeResponse(payloads[self.calls])
                self.calls += 1
                return response
        with patch.object(live_rpc_smoke.httpx, "Client", FakeClient):
            result = live_rpc_smoke.probe_sia_api_surface_consistency()
        self.assertEqual(result["status"], "MISMATCH")
        self.assertEqual(result["height_difference"], 2)
        self.assertFalse(result["production_quorum"])


class BitcoinSvTipTimestampProbeTests(unittest.TestCase):
    def test_bitcoin_jsonrpc_progression_probe_captures_tip_timestamp(self):
        class FakeClient:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        chain = {
            "chain_id": "bsv",
            "name": "Bitcoin SV Mainnet",
            "ticker": "BSV",
            "rpc_type": "bitcoin_jsonrpc",
            "rpc_endpoints": ["https://bsv-rpc.publicnode.com"],
        }
        with (
            patch.object(live_rpc_smoke.httpx, "Client", return_value=FakeClient()),
            patch.object(live_rpc_smoke.app, "rpc_height", return_value=980646),
            patch.object(live_rpc_smoke.app, "rpc_latest_block_timestamp", return_value=1797772390.0) as tip_probe,
        ):
            _, endpoints = live_rpc_smoke.probe(chain)

        self.assertTrue(endpoints[0]["ok"])
        self.assertEqual(endpoints[0]["height"], "980646")
        self.assertEqual(endpoints[0]["tip_timestamp_utc"], "2026-12-20T13:13:10+00:00")
        self.assertGreaterEqual(endpoints[0]["tip_age_seconds"], 0)
        self.assertEqual(tip_probe.call_args.args[1]["rpc_type"], "bitcoin_jsonrpc")





class SiaTipTimestampProbeTests(unittest.TestCase):
    def test_sia_explorer_progression_probe_captures_tip_timestamp(self):
        class FakeClient:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        chain = {
            "chain_id": "siacoin",
            "name": "Sia Mainnet",
            "ticker": "SC",
            "rpc_type": "sia_explorer_tip",
            "rpc_endpoints": ["https://api.siascan.com"],
        }
        with (
            patch.object(live_rpc_smoke.httpx, "Client", return_value=FakeClient()),
            patch.object(live_rpc_smoke.app, "rpc_height", return_value=606951),
            patch.object(live_rpc_smoke.app, "rpc_latest_block_timestamp", return_value=1797772390.0) as tip_probe,
        ):
            _, endpoints = live_rpc_smoke.probe(chain)

        self.assertTrue(endpoints[0]["ok"])
        self.assertEqual(endpoints[0]["height"], "606951")
        self.assertEqual(endpoints[0]["tip_timestamp_utc"], "2026-12-20T13:13:10+00:00")
        self.assertGreaterEqual(endpoints[0]["tip_age_seconds"], 0)
        self.assertEqual(tip_probe.call_args.args[1]["rpc_type"], "sia_explorer_tip")


class EvmChainIdentityProbeTests(unittest.TestCase):
    class FakeIdentityResponse:
        status_code = 200
        def __init__(self, chain_id):
            self.chain_id = chain_id
        def raise_for_status(self):
            return None
        def json(self):
            return {"jsonrpc": "2.0", "id": 1, "result": self.chain_id}

    class FakeClient:
        def __init__(self, chain_id):
            self.chain_id = chain_id
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def post(self, *args, **kwargs):
            return EvmChainIdentityProbeTests.FakeIdentityResponse(self.chain_id)

    def test_evm_rpc_without_expected_id_is_reported_unverified_not_verified(self):
        chain = {
            "chain_id": "example_evm", "name": "Example EVM", "ticker": "EX",
            "rpc_type": "evm", "rpc_endpoints": ["https://rpc.example"],
        }
        with patch.object(live_rpc_smoke.httpx, "Client", return_value=self.FakeClient("0x89")), \
             patch.object(live_rpc_smoke.app, "rpc_height", return_value=12345):
            _, endpoints = live_rpc_smoke.probe(chain)
        self.assertTrue(endpoints[0]["ok"])
        self.assertEqual(endpoints[0]["actual_chain_id"], 137)
        self.assertIsNone(endpoints[0]["chain_id_verified"])
        self.assertEqual(endpoints[0]["chain_identity_status"], "unverified_expected_id_missing")

    def test_evm_rpc_with_wrong_expected_id_is_rejected(self):
        chain = {
            "chain_id": "example_evm", "name": "Example EVM", "ticker": "EX",
            "rpc_type": "evm", "expected_chain_id": 1,
            "rpc_endpoints": ["https://rpc.example"],
        }
        with patch.object(live_rpc_smoke.httpx, "Client", return_value=self.FakeClient("0x89")):
            _, endpoints = live_rpc_smoke.probe(chain)
        self.assertFalse(endpoints[0]["ok"])
        self.assertIn("Wrong chain ID", endpoints[0]["error"])

class CuratedEvmChainIdConfigTests(unittest.TestCase):
    def test_officially_documented_mainnet_chain_ids_are_pinned(self):
        config = json.loads((ROOT / "chains.json").read_text(encoding="utf-8"))
        chains = {chain["chain_id"]: chain for chain in config["chains"]}
        expected = {
            "songbird": 19,
            "core_dao": 1116,
            "ethereum_pow": 10001,
            "mantra": 5888,
        }
        for chain_id, expected_chain_id in expected.items():
            with self.subTest(chain_id=chain_id):
                self.assertEqual(chains[chain_id].get("expected_chain_id"), expected_chain_id)


class QuarkChainShardChainIdConfigTests(unittest.TestCase):
    def test_all_eight_mainnet_shards_have_official_chain_ids(self):
        config = json.loads((ROOT / "chains.json").read_text(encoding="utf-8"))
        chains = {chain["chain_id"]: chain for chain in config["chains"]}
        expected = {
            "qkc_shard_0": 100001, "qkc_shard_1": 100002,
            "qkc_shard_2": 100003, "qkc_shard_3": 100004,
            "qkc_shard_4": 100005, "qkc_shard_5": 100006,
            "qkc_shard_6": 100007, "qkc_shard_7": 100008,
        }
        for chain_id, expected_chain_id in expected.items():
            with self.subTest(chain_id=chain_id):
                self.assertEqual(chains[chain_id].get("expected_chain_id"), expected_chain_id)

    def test_every_configured_evm_network_has_an_expected_chain_id(self):
        config = json.loads((ROOT / "chains.json").read_text(encoding="utf-8"))
        missing = [
            chain["chain_id"] for chain in config["chains"]
            if chain.get("rpc_type") == "evm" and chain.get("expected_chain_id") is None
        ]
        self.assertEqual(missing, [])

    def test_initia_uses_official_mainnet_network_id(self):
        config = json.loads((ROOT / "chains.json").read_text(encoding="utf-8"))
        initia = next(chain for chain in config["chains"] if chain["chain_id"] == "initia")
        self.assertEqual(initia.get("expected_network_id"), "interwoven-1")


class InitiaProductionQuorumReportingTests(unittest.TestCase):
    def setUp(self):
        self.chain = {
            "chain_id": "initia",
            "rpc_endpoints": [
                "https://initia-rpc.polkachu.com",
                "https://initia-rpc.publicnode.com",
            ],
            "rpc_endpoint_providers": {
                "https://initia-rpc.polkachu.com": "polkachu",
                "https://initia-rpc.publicnode.com": "publicnode_allnodes",
            },
        }

    def test_single_responding_endpoint_is_not_reported_as_production_quorum(self):
        endpoints = [
            {"ok": False, "height": None},
            {"ok": True, "height": "24692814"},
        ]
        self.assertFalse(
            probe_initia_progression.production_quorum_for_observation(self.chain, endpoints)
        )

    def test_two_independent_responding_endpoints_with_agreeing_heights_are_quorum(self):
        endpoints = [
            {"ok": True, "height": "24692814"},
            {"ok": True, "height": "24692814"},
        ]
        self.assertTrue(
            probe_initia_progression.production_quorum_for_observation(self.chain, endpoints)
        )

    def test_matching_heights_from_same_operator_are_not_independent_quorum(self):
        chain = {
            **self.chain,
            "rpc_endpoint_providers": {
                "https://initia-rpc.polkachu.com": "polkachu",
                "https://initia-rpc.publicnode.com": "polkachu",
            },
        }
        endpoints = [
            {"ok": True, "height": "24692814"},
            {"ok": True, "height": "24692814"},
        ]
        self.assertFalse(
            probe_initia_progression.production_quorum_for_observation(chain, endpoints)
        )

class InitiaRestDiagnosticTests(unittest.TestCase):
    def test_parses_cometbft_rest_latest_block_height_and_timestamp(self):
        payload = {"block": {"header": {"height": "24692814", "time": "2026-12-16T12:56:45.315854Z"}}}
        self.assertEqual(
            probe_initia_progression.parse_initia_rest_block(payload),
            ("24692814", "2026-12-16T12:56:45.315854Z"),
        )

    def test_missing_rest_height_is_not_treated_as_success(self):
        self.assertEqual(probe_initia_progression.parse_initia_rest_block({"block": {}}), (None, None))

class BithumbNetworkFamilyMappingTests(unittest.TestCase):
    def test_qkc_family_is_counted_as_mapped_to_root_and_eight_shards(self):
        config = json.loads((ROOT / "chains.json").read_text(encoding="utf-8"))
        chains = config["chains"]
        rows = live_rpc_smoke.map_bithumb_network_catalog(
            [{"net_type": "QKC", "net_name": "QuarkChain"}], chains
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["mapping_status"], "mapped_network_family")
        self.assertEqual(
            set(rows[0]["chain_ids"]),
            {"qkc_root", *(f"qkc_shard_{i}" for i in range(8))},
        )
        self.assertIsNone(rows[0]["chain_id"])

    def test_unknown_network_identifier_remains_unmapped(self):
        config = json.loads((ROOT / "chains.json").read_text(encoding="utf-8"))
        rows = live_rpc_smoke.map_bithumb_network_catalog(
            [{"net_type": "UNKNOWN_NETWORK", "net_name": "Unknown"}], config["chains"]
        )
        self.assertEqual(rows[0]["mapping_status"], "unmapped")
        self.assertEqual(rows[0]["chain_ids"], [])



class ProgressionSummaryTests(unittest.TestCase):
    def sample(self, number, at, endpoints):
        return {
            "sample_number": number,
            "sampled_at_utc": at,
            "height_consensus": live_rpc_smoke.app.summarize_rpc_endpoint_heights(endpoints),
            "endpoints": endpoints,
        }

    def test_reports_per_network_window_height_progress_and_failures(self):
        samples = [
            self.sample(0, "2026-12-20T00:00:00+00:00", [
                {"endpoint": "https://rpc-a.example", "ok": True, "height": "100"},
                {"endpoint": "https://rpc-b.example", "ok": True, "height": "100"},
            ]),
            self.sample(1, "2026-12-20T00:05:00+00:00", [
                {"endpoint": "https://rpc-a.example", "ok": True, "height": "102"},
                {"endpoint": "https://rpc-b.example", "ok": False, "skipped": False},
            ]),
        ]
        result = live_rpc_smoke.summarize_progression_samples(samples)
        self.assertEqual(result["observed_window_seconds"], 300.0)
        self.assertEqual(result["initial_height"], 100)
        self.assertEqual(result["final_height"], 102)
        self.assertIsNone(result["height_progressed"])
        self.assertTrue(result["any_endpoint_progressed"])
        self.assertEqual(result["height_progression_status"], "endpoint_only_progression")
        self.assertEqual(result["rpc_failures"], 1)
        self.assertEqual(result["endpoints"]["rpc-a.example"]["initial_height"], 100)
        self.assertEqual(result["endpoints"]["rpc-a.example"]["final_height"], 102)

    def test_stable_height_is_not_reported_as_progress(self):
        samples = [
            self.sample(0, "2026-12-20T00:00:00+00:00", [
                {"endpoint": "https://rpc.example", "ok": True, "height": "100"},
            ]),
            self.sample(1, "2026-12-20T00:10:00+00:00", [
                {"endpoint": "https://rpc.example", "ok": True, "height": "100"},
            ]),
        ]
        result = live_rpc_smoke.summarize_progression_samples(samples)
        self.assertEqual(result["observed_window_seconds"], 600.0)
        self.assertFalse(result["height_progressed"])

    def test_reports_tip_timestamp_age_and_progress_without_changing_halt_classification(self):
        samples = [
            self.sample(0, "2026-12-20T00:00:00+00:00", [
                {"endpoint": "https://rpc.example", "ok": True, "height": "100",
                 "tip_timestamp_utc": "2026-12-19T23:50:00+00:00", "tip_age_seconds": 600.0},
            ]),
            self.sample(1, "2026-12-20T00:10:00+00:00", [
                {"endpoint": "https://rpc.example", "ok": True, "height": "100",
                 "tip_timestamp_utc": "2026-12-19T23:50:00+00:00", "tip_age_seconds": 1200.0},
            ]),
        ]
        result = live_rpc_smoke.summarize_progression_samples(samples)
        endpoint = result["endpoints"]["rpc.example"]
        self.assertFalse(result["height_progressed"])
        self.assertFalse(endpoint["tip_timestamp_progressed"])
        self.assertEqual(endpoint["latest_tip_age_seconds"], 1200.0)
        self.assertEqual(result["tip_timestamp_summary"]["freshest_tip_age_seconds"], 1200.0)
        self.assertIn("never independently triggers", result["tip_timestamp_summary"]["meaning"])

    def test_tip_timestamp_advancement_is_reported_separately_from_height_quorum(self):
        samples = [
            self.sample(0, "2026-12-20T00:00:00+00:00", [
                {"endpoint": "https://rpc-a.example", "ok": True, "height": "100",
                 "tip_timestamp_utc": "2026-12-19T23:50:00+00:00", "tip_age_seconds": 600.0},
                {"endpoint": "https://rpc-b.example", "ok": True, "height": "100",
                 "tip_timestamp_utc": "2026-12-19T23:50:00+00:00", "tip_age_seconds": 600.0},
            ]),
            self.sample(1, "2026-12-20T00:10:00+00:00", [
                {"endpoint": "https://rpc-a.example", "ok": True, "height": "100",
                 "tip_timestamp_utc": "2026-12-20T00:05:00+00:00", "tip_age_seconds": 300.0},
                {"endpoint": "https://rpc-b.example", "ok": True, "height": "100",
                 "tip_timestamp_utc": "2026-12-20T00:05:00+00:00", "tip_age_seconds": 300.0},
            ]),
        ]
        result = live_rpc_smoke.summarize_progression_samples(samples)
        self.assertFalse(result["height_progressed"])
        self.assertTrue(result["endpoints"]["rpc-a.example"]["tip_timestamp_progressed"])
        self.assertEqual(result["tip_timestamp_summary"]["freshest_tip_age_seconds"], 300.0)

    def test_consensus_progress_requires_majority_at_both_ends(self):
        samples = [
            self.sample(0, "2026-12-20T00:00:00+00:00", [
                {"endpoint": "https://rpc-a.example", "ok": True, "height": "100"},
                {"endpoint": "https://rpc-b.example", "ok": True, "height": "100"},
                {"endpoint": "https://rpc-c.example", "ok": True, "height": "101"},
            ]),
            self.sample(1, "2026-12-20T00:01:00+00:00", [
                {"endpoint": "https://rpc-a.example", "ok": True, "height": "110"},
                {"endpoint": "https://rpc-b.example", "ok": True, "height": "110"},
                {"endpoint": "https://rpc-c.example", "ok": True, "height": "111"},
            ]),
        ]
        result = live_rpc_smoke.summarize_progression_samples(samples)
        self.assertEqual(result["consensus_initial_height"], 100)
        self.assertEqual(result["consensus_final_height"], 110)
        self.assertTrue(result["consensus_height_progressed"])
        self.assertEqual(result["height_progression_status"], "consensus_progressed")

    def test_failed_and_skipped_rpc_calls_are_separated(self):
        samples = [
            self.sample(0, "2026-12-20T00:00:00+00:00", [
                {"endpoint": "https://rpc.example", "ok": False, "skipped": True},
                {"endpoint": "https://rpc2.example", "ok": False, "skipped": False},
            ]),
        ]
        result = live_rpc_smoke.summarize_progression_samples(samples)
        self.assertEqual(result["rpc_failures"], 1)
        self.assertEqual(result["credential_skips"], 1)
        self.assertIsNone(result["height_progressed"])


class ProgressionTargetTests(unittest.TestCase):
    def test_quarkchain_root_and_all_eight_shards_are_repeatedly_sampled(self):
        config = json.loads((ROOT / "chains.json").read_text(encoding="utf-8"))
        qkc_ids = {c["chain_id"] for c in config["chains"] if c["chain_id"].startswith("qkc_")}
        self.assertEqual(qkc_ids, {"qkc_root", *(f"qkc_shard_{i}" for i in range(8))})
        self.assertTrue(all(live_rpc_smoke.is_progression_target(chain_id) for chain_id in qkc_ids))
        for shard in range(8):
            chain = next(c for c in config["chains"] if c["chain_id"] == f"qkc_shard_{shard}")
            self.assertEqual(len(chain["rpc_endpoints"]), 2)
            self.assertEqual(
                chain["rpc_endpoints"][1],
                f"http://eth-jrpc.mainnet.quarkchain.io:{39000 + shard}",
            )

    def test_unrelated_chains_are_not_added_to_targeted_diagnostic(self):
        self.assertFalse(live_rpc_smoke.is_progression_target("ethereum"))
        self.assertTrue(live_rpc_smoke.is_progression_target("ecash"))
        self.assertTrue(live_rpc_smoke.is_progression_target("bsv_kallubi_candidate"))
        self.assertFalse(live_rpc_smoke.is_progression_target("initia"))

    def test_kallubi_bsv_candidate_is_read_only_diagnostic_and_slow_sampled(self):
        candidates = live_rpc_smoke.bsv_rpc_candidates()
        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertEqual(candidate["rpc_type"], "bsv_chain_info")
        self.assertEqual(
            candidate["rpc_endpoints"],
            ["https://node.kallubi-bsv-explorer.de/v1/bsv/main"],
        )
        self.assertFalse(candidate["configured_for_monitoring"])
        self.assertFalse(candidate["production_quorum"])
        self.assertTrue(live_rpc_smoke.is_progression_target(candidate["chain_id"]))

    def test_qkc_official_alternate_shard_endpoints_are_diagnostic_only(self):
        candidates = live_rpc_smoke.qkc_rpc_candidates()
        self.assertEqual(len(candidates), 8)
        for shard, candidate in enumerate(candidates):
            self.assertEqual(candidate["chain_id"], f"qkc_shard_{shard}_official_http_candidate")
            self.assertEqual(
                candidate["rpc_endpoints"],
                [f"http://eth-jrpc.mainnet.quarkchain.io:{39000 + shard}"],
            )
            self.assertFalse(candidate["configured_for_monitoring"])
            self.assertFalse(candidate["production_quorum"])
            self.assertTrue(live_rpc_smoke.is_progression_target(candidate["chain_id"]))


if __name__ == "__main__":
    unittest.main()
