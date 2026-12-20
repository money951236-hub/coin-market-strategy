import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class RpcConsensusSummaryTests(unittest.TestCase):
    def test_lower_rpc_tip_does_not_replace_verified_height(self):
        state = {"height": 1005, "changed": 123.0, "stalls": 8, "halt": False, "confirmed": True}
        rollback = app.record_rpc_height_rollback(state)
        self.assertEqual(rollback["verified_height"], 1005)
        self.assertFalse(rollback["accepted"])
        self.assertEqual(state["height"], 1005)
        self.assertEqual(state["changed"], 123.0)
        self.assertEqual(state["stalls"], 8)
        self.assertTrue(state["confirmed"])
        self.assertEqual(state["rollback_observations"], 1)

    def test_repeated_lower_rpc_tips_are_counted_without_resetting_progress_clock(self):
        state = {"height": 2000, "changed": 456.0, "stalls": 3}
        first = app.record_rpc_height_rollback(state, 1990, agreeing=1)
        second = app.record_rpc_height_rollback(state, 1990, agreeing=1)
        self.assertFalse(first["accepted"])
        self.assertFalse(second["accepted"])
        self.assertEqual(state["rollback_observations"], 2)
        self.assertEqual(state["height"], 2000)
        self.assertEqual(state["changed"], 456.0)
        self.assertEqual(state["stalls"], 3)

    def test_missing_responding_count_fails_closed_for_reorg(self):
        state = {"height": 2000}
        for height in (1990, 1991, 1992):
            result = app.record_rpc_height_rollback(
                state, height, agreeing=2, independent_quorum=True
            )
            self.assertFalse(result["accepted"])
            self.assertFalse(result["strict_majority"])
        self.assertEqual(state["height"], 2000)
        self.assertEqual(state["rollback_candidate_observations"], 0)

    def test_agreeing_count_cannot_exceed_responding_count(self):
        state = {"height": 2000}
        result = app.record_rpc_height_rollback(
            state, 1990, agreeing=5, responding=4, independent_quorum=True
        )
        self.assertFalse(result["accepted"])
        self.assertFalse(result["strict_majority"])

    def test_exact_half_of_four_independent_rpcs_cannot_accept_reorg(self):
        state = {"height": 2000, "changed": 456.0, "stalls": 8}
        for height in (1990, 1991, 1992, 1993):
            result = app.record_rpc_height_rollback(
                state, height, agreeing=2, responding=4, independent_quorum=True
            )
            self.assertFalse(result["accepted"])
            self.assertFalse(result["strict_majority"])
        self.assertEqual(state["height"], 2000)
        self.assertEqual(state["rollback_candidate_observations"], 0)

    def test_three_of_four_independent_rpcs_can_form_reorg_majority(self):
        state = {"height": 2000, "changed": 456.0, "stalls": 8, "halt": True}
        first = app.record_rpc_height_rollback(
            state, 1990, agreeing=3, responding=4, independent_quorum=True
        )
        second = app.record_rpc_height_rollback(
            state, 1991, agreeing=3, responding=4, independent_quorum=True
        )
        third = app.record_rpc_height_rollback(
            state, 1992, agreeing=3, responding=4, independent_quorum=True
        )
        self.assertFalse(first["accepted"])
        self.assertFalse(second["accepted"])
        self.assertTrue(third["accepted"])
        self.assertEqual(third["verified_height"], 2000)
        self.assertEqual(state["rollback_observations"], 3)
        self.assertEqual(state["height"], 2000)
        self.assertEqual(state["changed"], 456.0)
        self.assertEqual(state["stalls"], 8)
        self.assertEqual(state["rollback_candidate_observations"], 0)

    def test_rpc_outage_marks_visibility_gap_without_resetting_verified_state(self):
        state = {
            "height": 500,
            "changed": 100.0,
            "stalls": 30,
            "halt": True,
            "confirmed": True,
            "alert_stage": 2,
            "halt_independence_verified": True,
            "rollback_candidate_height": 490,
            "rollback_candidate_observations": 2,
        }
        self.assertTrue(app.mark_rpc_gap_state(state))
        self.assertTrue(state["rpc_lost"])
        self.assertEqual(state["height"], 500)
        self.assertEqual(state["changed"], 100.0)
        self.assertEqual(state["stalls"], 30)
        self.assertTrue(state["halt"])
        self.assertTrue(state["confirmed"])
        self.assertEqual(state["alert_stage"], 2)
        self.assertTrue(state["halt_independence_verified"])
        self.assertNotIn("rollback_candidate_height", state)
        self.assertEqual(state["rollback_candidate_observations"], 0)

    def test_rpc_outage_without_prior_height_state_is_safe(self):
        self.assertFalse(app.mark_rpc_gap_state(None))

    def test_repeated_rpc_outages_do_not_extend_or_clear_existing_alert(self):
        state = {
            "height": 500,
            "changed": 100.0,
            "stalls": 30,
            "rpc_lost": True,
            "halt": True,
            "alert_stage": 1,
        }
        self.assertTrue(app.mark_rpc_gap_state(state))
        self.assertEqual(state["changed"], 100.0)
        self.assertEqual(state["stalls"], 30)
        self.assertTrue(state["halt"])
        self.assertEqual(state["alert_stage"], 1)

    def test_rpc_gap_same_height_restarts_unalerted_stall_clock(self):
        state = {
            "height": 500,
            "changed": 100.0,
            "stalls": 30,
            "rpc_lost": True,
            "alert_stage": 0,
        }
        self.assertTrue(app.recover_rpc_gap_state(state, 500, 900.0))
        self.assertEqual(state["changed"], 900.0)
        self.assertEqual(state["stalls"], 0)
        self.assertFalse(state["rpc_lost"])

    def test_rpc_gap_does_not_reset_existing_stage_one_alert(self):
        state = {
            "height": 500,
            "changed": 100.0,
            "stalls": 30,
            "rpc_lost": True,
            "alert_stage": 1,
        }
        self.assertFalse(app.recover_rpc_gap_state(state, 500, 900.0))
        self.assertEqual(state["changed"], 100.0)
        self.assertEqual(state["stalls"], 30)
        self.assertFalse(state["rpc_lost"])

    def test_rpc_gap_with_new_height_is_handled_as_forward_progress(self):
        state = {
            "height": 500,
            "changed": 100.0,
            "stalls": 30,
            "rpc_lost": True,
            "alert_stage": 0,
        }
        self.assertFalse(app.recover_rpc_gap_state(state, 501, 900.0))
        self.assertEqual(state["changed"], 100.0)
        self.assertFalse(state["rpc_lost"])

    def test_accepting_verified_reorg_does_not_reset_stall_alert_cycle(self):
        state = {
            "height": 2000,
            "changed": 456.0,
            "stalls": 80,
            "halt": True,
            "confirmed": True,
            "alert_stage": 2,
            "halt_independence_verified": False,
            "initial_tip_timestamp": 1700000000,
            "initial_tip_age_seconds": 900,
            "rollback_candidate_height": 1990,
            "rollback_candidate_observations": 3,
        }
        previous = app.adopt_verified_reorg_height(state, 1992)
        self.assertEqual(previous, 2000)
        self.assertEqual(state["height"], 1992)
        self.assertEqual(state["changed"], 456.0)
        self.assertEqual(state["stalls"], 80)
        self.assertTrue(state["halt"])
        self.assertTrue(state["confirmed"])
        self.assertEqual(state["alert_stage"], 2)
        self.assertFalse(state["halt_independence_verified"])
        self.assertEqual(state["initial_tip_timestamp"], 1700000000)
        self.assertEqual(state["initial_tip_age_seconds"], 900)
        self.assertNotIn("rollback_candidate_height", state)
        self.assertEqual(state["rollback_candidate_observations"], 0)

    def test_single_rpc_lower_tip_cannot_accumulate_reorg_confirmation(self):
        state = {"height": 2000, "changed": 456.0, "stalls": 3}
        for _ in range(5):
            result = app.record_rpc_height_rollback(state, 1990, agreeing=1)
            self.assertFalse(result["accepted"])
        self.assertEqual(state["height"], 2000)
        self.assertEqual(state["changed"], 456.0)

    def test_interrupted_reorg_candidate_is_cleared(self):
        state = {
            "height": 2000,
            "rollback_candidate_height": 1990,
            "rollback_candidate_observations": 2,
        }
        app.reset_rpc_height_rollback_candidate(state)
        self.assertNotIn("rollback_candidate_height", state)
        self.assertEqual(state["rollback_candidate_observations"], 0)

    def test_reset_reorg_candidate_is_safe_for_missing_state(self):
        app.reset_rpc_height_rollback_candidate(None)

    def test_multiple_urls_without_verified_provider_independence_cannot_accept_reorg(self):
        state = {"height": 2000, "changed": 456.0, "stalls": 3}
        for height in (1990, 1991, 1992, 1993):
            result = app.record_rpc_height_rollback(state, height, agreeing=2)
            self.assertFalse(result["accepted"])
            self.assertFalse(result["independent_quorum"])
        self.assertEqual(state["height"], 2000)
        self.assertEqual(state["changed"], 456.0)
        self.assertEqual(state["rollback_candidate_observations"], 0)

    def test_qkc_does_not_enable_reorg_quorum_without_independent_operator_evidence(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        qkc = [chain for chain in chains if chain.get("chain_id", "").startswith("qkc_")]
        self.assertEqual(len(qkc), 9)
        self.assertTrue(all(not chain.get("reorg_quorum_enabled", False) for chain in qkc))

    def test_multiple_disagreeing_endpoints_defer_stall_assessment(self):
        self.assertTrue(app.should_defer_stall_assessment(2, 1))
        self.assertTrue(app.should_defer_stall_assessment(3, 1))
        self.assertFalse(app.should_defer_stall_assessment(3, 2))
        self.assertFalse(app.should_defer_stall_assessment(1, 1))

    def test_exactly_half_of_four_rpc_endpoints_is_not_a_majority(self):
        self.assertTrue(app.should_defer_stall_assessment(4, 2))
        self.assertEqual(
            app.rpc_agreement_confidence(4, 2),
            "RPC 응답 과반 합의 없음 · 체인 중단 미확정",
        )

    def test_three_of_five_rpc_endpoints_is_a_strict_majority(self):
        self.assertFalse(app.should_defer_stall_assessment(5, 3))
        self.assertIn("과반 높이 일치", app.rpc_agreement_confidence(5, 3))

    def test_no_endpoint_response_is_not_a_chain_halt(self):
        summary = app.summarize_rpc_endpoint_heights([
            {"ok": False, "error": "timeout"},
            {"ok": False, "error": "HTTP 502"},
        ])
        self.assertEqual(summary, {
            "status": "no_response",
            "responding": 0,
            "agreeing": 0,
            "latest_height": None,
            "height_spread": None,
        })

    def test_single_endpoint_is_not_reported_as_quorum(self):
        summary = app.summarize_rpc_endpoint_heights([
            {"ok": True, "height": 1000},
            {"ok": False, "error": "timeout"},
        ])
        self.assertEqual(summary["status"], "single")
        self.assertEqual(summary["responding"], 1)
        self.assertEqual(summary["agreeing"], 1)

    def test_independent_endpoints_with_one_block_lag_form_quorum(self):
        summary = app.summarize_rpc_endpoint_heights([
            {"ok": True, "height": 1000},
            {"ok": True, "height": 1001},
            {"ok": True, "height": 1001},
        ])
        self.assertEqual(summary["status"], "quorum")
        self.assertEqual(summary["agreeing"], 3)
        self.assertEqual(summary["latest_height"], 1001)

    def test_disagreeing_endpoints_are_not_quorum(self):
        summary = app.summarize_rpc_endpoint_heights([
            {"ok": True, "height": 1000},
            {"ok": True, "height": 1005},
        ])
        self.assertEqual(summary["status"], "divergent")
        self.assertEqual(summary["agreeing"], 1)
        self.assertEqual(summary["height_spread"], 5)

    def test_tied_rpc_groups_are_divergent_not_quorum(self):
        summary = app.summarize_rpc_endpoint_heights([
            {"ok": True, "height": 1000},
            {"ok": True, "height": 1001},
            {"ok": True, "height": 2000},
            {"ok": True, "height": 2001},
        ])
        self.assertEqual(summary["status"], "divergent")
        self.assertEqual(summary["responding"], 4)
        self.assertEqual(summary["agreeing"], 2)

    def test_invalid_height_does_not_count_as_response(self):
        summary = app.summarize_rpc_endpoint_heights([
            {"ok": True, "height": "not-a-height"},
            {"ok": True, "height": None},
        ])
        self.assertEqual(summary["status"], "no_response")

    def test_fractional_boolean_negative_and_malformed_rpc_heights_are_rejected(self):
        summary = app.summarize_rpc_endpoint_heights([
            {"ok": True, "height": 123.9},
            {"ok": True, "height": 1.2},
            {"ok": True, "height": True},
            {"ok": True, "height": -1},
            {"ok": True, "height": "1.2"},
            {"ok": True, "height": "height 123"},
        ])
        self.assertEqual(summary["status"], "no_response")
        self.assertEqual(summary["responding"], 0)

    def test_exact_integer_rpc_height_is_preserved(self):
        summary = app.summarize_rpc_endpoint_heights([
            {"ok": True, "height": "1234"},
        ])
        self.assertEqual(summary["status"], "single")
        self.assertEqual(summary["latest_height"], 1234)


    def test_rpc_consensus_requires_full_group_spread_within_one_block(self):
        summary = app.summarize_rpc_endpoint_heights([
            {"ok": True, "height": 1000},
            {"ok": True, "height": 1001},
            {"ok": True, "height": 1002},
        ])
        self.assertEqual(summary["status"], "quorum")
        self.assertEqual(summary["agreeing"], 2)

    def test_rpc_consensus_is_independent_of_endpoint_order(self):
        samples = [
            [1000, 1001, 1002, 2000],
            [1002, 2000, 1000, 1001],
            [2000, 1001, 1002, 1000],
        ]
        results = [app.rpc_consensus(values) for values in samples]
        self.assertEqual(results, [(1002, 2)] * 3)

    def test_rpc_consensus_accepts_exact_skew_boundary_only(self):
        self.assertEqual(app.rpc_consensus([1000, 1001], max_skew=1), (1001, 2))
        self.assertEqual(app.rpc_consensus([1000, 1002], max_skew=1), (1002, 1))


class InitiaRpcProviderTests(unittest.TestCase):
    def test_initia_does_not_count_unauthenticated_proxy_as_independent_rpc(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        initia = next(chain for chain in chains if chain["chain_id"] == "initia")
        endpoints = initia["rpc_endpoints"]
        self.assertIn("https://rpc.initia.xyz", endpoints)
        self.assertIn("https://initia-rpc.polkachu.com", endpoints)
        self.assertNotIn("https://rpc.cosmos.directory/initia", endpoints)
        self.assertNotIn("https://rpc.lavenderfive.com/initia", endpoints)
        self.assertEqual(len(endpoints), len(set(endpoints)))


class DgbValMappingSafetyTests(unittest.TestCase):
    def test_dgb_and_val_are_not_guessed_from_asset_tickers(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        self.assertIsNone(app.resolve_exchange_network({"currency": "DGB", "net_type": "DGB"}, chains))
        self.assertIsNone(app.resolve_exchange_network({"currency": "VAL", "net_type": "VAL"}, chains))

    def test_exact_upbit_display_labels_resolve_dgb_and_val(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        self.assertEqual(app.resolve_upbit_public_network_name("DigiByte", chains)["chain_id"], "digibyte")
        self.assertEqual(app.resolve_upbit_public_network_name("Validity", chains)["chain_id"], "validity")
        self.assertIsNone(app.resolve_upbit_public_network_name("Unknown", chains))

    def test_dgb_val_explorer_polling_is_staggered_for_rate_limit(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        by_id = {chain["chain_id"]: chain for chain in chains}
        dgb, val = by_id["digibyte"], by_id["validity"]
        self.assertEqual(dgb["poll_interval_seconds"], 60)
        self.assertEqual(val["poll_interval_seconds"], 60)
        self.assertEqual(val["poll_offset_seconds"] - dgb["poll_offset_seconds"], 30)
        self.assertEqual(dgb["provider_label"], "공개 블록 탐색기")
        self.assertEqual(val["provider_label"], "공개 블록 탐색기")

    def test_bithumb_dgb_val_net_type_is_not_guessed_from_ticker(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        summary = app.apply_bithumb_asset_networks({
            "status": "0000",
            "data": [
                {"currency": "DGB", "net_type": "DGB"},
                {"currency": "VAL", "net_type": "VAL"},
            ],
        }, chains, {"DGB", "VAL"})
        self.assertEqual(summary["mapped_pair_count"], 0)
        self.assertEqual(summary["unmapped_pair_count"], 2)

    def test_qkc_exchange_network_maps_to_documented_quarkchain_family(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        targets = app.resolve_exchange_networks({"currency": "QKC", "net_type": "QKC"}, chains)
        self.assertEqual(len(targets), 9)
        self.assertEqual(
            {chain["chain_id"] for chain in targets},
            {"qkc_root", *(f"qkc_shard_{i}" for i in range(8))},
        )
        self.assertIsNone(app.resolve_exchange_network({"currency": "QKC", "net_type": "QKC"}, chains))

    def test_configured_rpc_endpoints_do_not_duplicate_hostnames_within_a_chain(self):
        from urllib.parse import urlparse

        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        for chain in chains:
            with self.subTest(chain=chain.get("chain_id")):
                endpoints = chain.get("rpc_endpoints", [])
                hosts = [urlparse(endpoint).hostname for endpoint in endpoints]
                self.assertTrue(all(hosts), "Every RPC endpoint must have a valid hostname")
                self.assertEqual(
                    len(hosts), len(set(hosts)),
                    "Duplicate hostnames must not be counted as independent RPC providers",
                )


class RpcProviderIndependenceTests(unittest.TestCase):
    def test_independence_requires_all_endpoints_and_distinct_named_operators(self):
        chain = {
            "rpc_endpoints": ["https://cosmos-rpc.publicnode.com", "https://cosmos-rpc.polkachu.com"],
            "rpc_endpoint_providers": {
                "https://cosmos-rpc.publicnode.com": "publicnode_allnodes",
                "https://cosmos-rpc.polkachu.com": "polkachu",
            },
        }
        audit = app.rpc_provider_audit(chain, responding=2)
        self.assertTrue(audit["independence_verified"])
        self.assertEqual(audit["unique_provider_count"], 2)
        self.assertEqual(audit["unknown_endpoint_count"], 0)

    def test_two_urls_from_same_operator_are_not_independent(self):
        chain = {
            "rpc_endpoints": ["https://cosmos-rpc.publicnode.com", "https://sei-rpc.publicnode.com"],
            "rpc_endpoint_providers": {
                "https://cosmos-rpc.publicnode.com": "publicnode_allnodes",
                "https://sei-rpc.publicnode.com": "publicnode_allnodes",
            },
        }
        audit = app.rpc_provider_audit(chain, responding=2)
        self.assertFalse(audit["independence_verified"])
        self.assertEqual(audit["unique_provider_count"], 1)

    def test_missing_provider_identity_prevents_independence_claim(self):
        chain = {
            "rpc_endpoints": ["https://cosmos-rpc.publicnode.com", "https://rpc-b.example"],
            "rpc_endpoint_providers": {"https://cosmos-rpc.publicnode.com": "publicnode_allnodes"},
        }
        audit = app.rpc_provider_audit(chain, responding=2)
        self.assertFalse(audit["independence_verified"])
        self.assertEqual(audit["unknown_endpoint_count"], 1)

    def test_gateway_endpoint_is_not_treated_as_a_named_operator(self):
        chain = {
            "rpc_endpoints": ["https://cosmos-rpc.publicnode.com", "https://cosmos.drpc.org"],
            "rpc_endpoint_providers": {
                "https://cosmos-rpc.publicnode.com": "publicnode_allnodes",
                "https://cosmos.drpc.org": "drpc_gateway",
            },
        }
        audit = app.rpc_provider_audit(chain, responding=2)
        self.assertFalse(audit["independence_verified"])
        self.assertEqual(audit["gateway_endpoint_count"], 1)

    def test_unavailable_endpoint_prevents_full_independence_verification(self):
        chain = {
            "rpc_endpoints": ["https://cosmos-rpc.publicnode.com", "https://cosmos-rpc.polkachu.com"],
            "rpc_endpoint_providers": {
                "https://cosmos-rpc.publicnode.com": "publicnode_allnodes",
                "https://cosmos-rpc.polkachu.com": "polkachu",
            },
        }
        audit = app.rpc_provider_audit(chain, responding=1)
        self.assertFalse(audit["independence_verified"])

    def test_single_rpc_endpoint_can_never_establish_independent_quorum(self):
        chain = {
            "rpc_endpoints": ["https://cosmos-rpc.publicnode.com"],
            "rpc_endpoint_providers": {"https://cosmos-rpc.publicnode.com": "publicnode_allnodes"},
        }
        audit = app.rpc_provider_audit(chain, responding=1)
        self.assertFalse(audit["independence_verified"])


class HaltConfirmationEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.chain = {
            "rpc_endpoints": ["https://cosmos-rpc.publicnode.com", "https://cosmos-rpc.polkachu.com"],
            "rpc_endpoint_providers": {
                "https://cosmos-rpc.publicnode.com": "publicnode_allnodes",
                "https://cosmos-rpc.polkachu.com": "polkachu",
            },
        }

    def test_confirmation_requires_distinct_named_operators_and_strict_majority(self):
        self.assertTrue(app.halt_confirmation_verified(self.chain, responding=2, agreeing=2))
        self.assertFalse(app.halt_confirmation_verified(self.chain, responding=2, agreeing=1))

    def test_confirmation_rejects_same_operator_even_when_heights_agree(self):
        same_operator = {
            "rpc_endpoints": self.chain["rpc_endpoints"],
            "rpc_endpoint_providers": {
                "https://cosmos-rpc.publicnode.com": "publicnode_allnodes",
                "https://cosmos-rpc.polkachu.com": "publicnode_allnodes",
            },
        }
        self.assertFalse(app.halt_confirmation_verified(same_operator, responding=2, agreeing=2))

    def test_confirmation_rejects_agreement_count_above_response_count(self):
        self.assertFalse(app.halt_confirmation_verified(self.chain, responding=2, agreeing=3))

    def test_confirmation_rejects_boolean_or_fractional_counts(self):
        self.assertFalse(app.halt_confirmation_verified(self.chain, responding=True, agreeing=2))
        self.assertFalse(app.halt_confirmation_verified(self.chain, responding=2, agreeing=1.5))

    def test_confirmation_rejects_partial_responses_even_when_remaining_endpoints_agree(self):
        self.assertFalse(app.halt_confirmation_verified(self.chain, responding=1, agreeing=1))

    def test_confirmation_rejects_tied_or_non_majority_heights(self):
        four_endpoint_chain = {
            "rpc_endpoints": [
                "https://cosmos-rpc.publicnode.com", "https://cosmos-rpc.polkachu.com",
                "https://rpc.ankr.com", "https://klaytn.api.onfinality.io",
            ],
            "rpc_endpoint_providers": {
                "https://cosmos-rpc.publicnode.com": "publicnode_allnodes",
                "https://cosmos-rpc.polkachu.com": "polkachu",
                "https://rpc.ankr.com": "ankr",
                "https://klaytn.api.onfinality.io": "onfinality",
            },
        }
        self.assertFalse(app.halt_confirmation_verified(four_endpoint_chain, responding=4, agreeing=2))
        self.assertTrue(app.halt_confirmation_verified(four_endpoint_chain, responding=4, agreeing=3))


class VerifiedConfiguredRpcOperatorTests(unittest.TestCase):
    def test_only_documented_provider_domains_enable_independent_quorums(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        by_id = {chain["chain_id"]: chain for chain in chains}

        # Terra's three configured RPCs have exact provider domains documented
        # by PublicNode/Allnodes, Polkachu, and Lavender.Five.
        terra = by_id["terra_phoenix"]
        self.assertTrue(
            app.rpc_provider_audit(
                terra, responding=len(terra["rpc_endpoints"])
            )["independence_verified"]
        )

        # Axelar's QubeLabs and PublicNode endpoints, and Hippo's four
        # separately documented operators, can be counted independently.
        for chain_id, expected_providers in (("axelar", 2), ("hippo", 4)):
            with self.subTest(chain_id=chain_id):
                chain = by_id[chain_id]
                audit = app.rpc_provider_audit(
                    chain, responding=len(chain["rpc_endpoints"])
                )
                self.assertTrue(audit["independence_verified"])
                self.assertEqual(audit["unique_provider_count"], expected_providers)

    def test_provider_registry_never_labels_an_endpoint_outside_chain_config(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        for chain in chains:
            with self.subTest(chain_id=chain["chain_id"]):
                self.assertLessEqual(
                    set(chain.get("rpc_endpoint_providers", {})),
                    set(chain.get("rpc_endpoints", [])),
                )




class RpcAdapterHeightParsingSafetyTests(unittest.TestCase):
    class FakeResponse:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload

    class FakeClient:
        def __init__(self, payload):
            self.payload = payload

        def get(self, *args, **kwargs):
            return RpcAdapterHeightParsingSafetyTests.FakeResponse(self.payload)

        def post(self, *args, **kwargs):
            return RpcAdapterHeightParsingSafetyTests.FakeResponse(self.payload)

    def test_tendermint_adapter_rejects_fractional_boolean_negative_and_malformed_heights(self):
        invalid_values = [123.9, 1.2, True, -1, "1.2", "height 123"]
        for value in invalid_values:
            with self.subTest(value=value):
                client = self.FakeClient({
                    "result": {"sync_info": {"latest_block_height": value}}
                })
                with self.assertRaises(ValueError):
                    app.rpc_height(client, "tendermint", "https://rpc.example")

    def test_tendermint_adapter_preserves_exact_integer_height(self):
        client = self.FakeClient({
            "result": {"sync_info": {"latest_block_height": "1234"}}
        })
        self.assertEqual(
            app.rpc_height(client, "tendermint", "https://rpc.example"), 1234
        )

    def test_evm_adapter_rejects_malformed_hex_height(self):
        client = self.FakeClient({"result": "0x1.2"})
        with self.assertRaises(ValueError):
            app.rpc_height(client, "evm", "https://rpc.example")

    def test_evm_adapter_preserves_valid_hex_height(self):
        client = self.FakeClient({"result": "0x4d2"})
        self.assertEqual(app.rpc_height(client, "evm", "https://rpc.example"), 1234)


if __name__ == "__main__":
    unittest.main()
