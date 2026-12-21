import json
import time
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class FakeResponse:
    def __init__(self, payload=None, text=""):
        self.payload = payload or {}
        self.text = text

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeClient:
    def __init__(self, get_response=None, post_response=None):
        self.get_response = get_response or FakeResponse()
        self.post_response = post_response or FakeResponse()

    def get(self, *args, **kwargs):
        self.last_get_args = args
        self.last_get_kwargs = kwargs
        return self.get_response

    def post(self, *args, **kwargs):
        self.last_post_args = args
        self.last_post_kwargs = kwargs
        return self.post_response


class SuiAnkrConfigTests(unittest.TestCase):
    def test_sui_config_has_optional_ankr_graphql_endpoint(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        sui = next(chain for chain in chains if chain["chain_id"] == "sui")
        template = "https://rpc.ankr.com/premium-http/sui_graphql/{api_key}"
        self.assertIn("https://graphql.mainnet.sui.io/graphql", sui["rpc_endpoints"])
        self.assertIn(template, sui["rpc_endpoints"])
        self.assertEqual(sui["endpoint_auth"][template], "ankr_sui_graphql_key")

    def test_sui_ankr_url_template_uses_key_without_changing_graphql_adapter(self):
        template = "https://rpc.ankr.com/premium-http/sui_graphql/{api_key}"
        self.assertEqual(template.replace("{api_key}", "test-secret"),
                         "https://rpc.ankr.com/premium-http/sui_graphql/test-secret")
        payload = {"data": {"checkpoint": {"sequenceNumber": "123456"}}}
        client = FakeClient(post_response=FakeResponse(payload))
        self.assertEqual(app.rpc_height(client, "sui_graphql", "https://rpc.ankr.com/premium-http/sui_graphql/test-secret"), 123456)


class ActivityDependentAlertGuardTests(unittest.TestCase):
    def test_payprotocol_height_stagnation_alone_never_escalates(self):
        chain = {
            "chain_id": "payprotocol",
            "activity_dependent_block_generation": True,
            "activity_probe_configured": False,
        }
        self.assertIsNotNone(app.activity_dependent_blocking_reason(chain))
        self.assertIsNone(app.next_chain_stall_alert_stage(
            chain, elapsed=7200, observations=30, current_stage=0
        ))
        self.assertIsNone(app.next_chain_stall_alert_stage(
            chain, elapsed=14400, observations=60, current_stage=1
        ))

    def test_activity_probe_enables_normal_chain_stall_thresholds(self):
        chain = {
            "chain_id": "payprotocol",
            "activity_dependent_block_generation": True,
            "activity_probe_configured": True,
        }
        self.assertIsNone(app.activity_dependent_blocking_reason(chain))
        self.assertEqual(
            app.next_chain_stall_alert_stage(
                chain, elapsed=600, observations=3, current_stage=0
            ),
            1,
        )

    def test_payprotocol_config_keeps_unverified_activity_probe_disabled(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        payprotocol = next(chain for chain in chains if chain["chain_id"] == "payprotocol")
        self.assertTrue(payprotocol["activity_dependent_block_generation"])
        self.assertFalse(payprotocol["activity_probe_configured"])


class StallThresholdTests(unittest.TestCase):
    def test_threshold_is_never_shorter_than_ten_minutes(self):
        self.assertEqual(app.stall_threshold_seconds({"avg_block_time": 2}), 600)
        self.assertEqual(app.stall_threshold_seconds({}), 600)

    def test_ecash_and_initia_thresholds_match_long_window_observations(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        by_id = {chain["chain_id"]: chain for chain in chains}
        ecash = by_id["ecash"]
        initia = by_id["initia"]
        self.assertEqual(app.stall_threshold_seconds(ecash), 3600)
        self.assertEqual(app.stall_threshold_seconds(initia), 600)
        self.assertEqual(ecash["rpc_type"], "bitcoin_esplora")
        self.assertEqual(initia["rpc_type"], "tendermint")
        self.assertEqual(app.stall_threshold_seconds(by_id["bsv"]), 1800)
        self.assertEqual(app.stall_threshold_seconds(by_id["siacoin"]), 3600)
        self.assertEqual(app.stall_threshold_seconds(by_id["payprotocol"]), 600)
        self.assertEqual(by_id["payprotocol"]["rpc_type"], "payprotocol_blockheight")
        self.assertGreaterEqual(len(ecash["rpc_endpoints"]), 2)
        self.assertGreaterEqual(len(initia["rpc_endpoints"]), 2)

    def test_bitcoin_and_bitcoin_cash_get_longer_thresholds(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        by_id = {chain["chain_id"]: chain for chain in chains}
        self.assertEqual(app.stall_threshold_seconds(by_id["bitcoin"]), 1800)
        self.assertEqual(app.stall_threshold_seconds(by_id["bitcoincash"]), 1800)
        self.assertEqual(app.stall_threshold_seconds(by_id["arweave"]), 4800)


class SiaTipTimestampTests(unittest.TestCase):
    def test_sia_timestamp_uses_consensus_index_and_block_timestamp(self):
        responses = [
            FakeResponse({"height": 606946, "id": "abc123"}),
            FakeResponse({"timestamp": "2026-12-20T13:13:10Z"}),
        ]
        class SequenceClient:
            def __init__(self):
                self.calls = []
            def get(self, url, **kwargs):
                self.calls.append(url)
                return responses.pop(0)
        client = SequenceClient()
        chain = {
            "rpc_type": "sia_explorer_tip",
            "rpc_endpoints": ["https://api.siascan.com"],
        }
        result = app.rpc_latest_block_timestamp(client, chain, 606946)
        self.assertEqual(result, 1797772390.0)
        self.assertEqual(client.calls, [
            "https://api.siascan.com/consensus/tip/606946",
            "https://api.siascan.com/blocks/abc123",
        ])

    def test_sia_timestamp_accepts_wrapped_raw_block_shape(self):
        responses = [
            FakeResponse({"index": {"height": 606946, "id": "abc123"}}),
            FakeResponse({"block": {"rawBlock": {"timestamp": "2026-12-20T13:13:10Z"}}}),
        ]
        class SequenceClient:
            def __init__(self):
                self.calls = 0
            def get(self, url, **kwargs):
                response = responses[self.calls]
                self.calls += 1
                return response
        self.assertEqual(
            app.rpc_latest_block_timestamp(
                SequenceClient(),
                {"rpc_type": "sia_explorer_tip", "rpc_endpoints": ["https://api.siascan.com"]},
                606946,
            ),
            1797772390.0,
        )


    def test_official_sia_explored_api_reads_consensus_tip_height(self):
        client = FakeClient(get_response=FakeResponse({"height": 606951, "id": "tip-id"}))
        self.assertEqual(
            app.rpc_height(client, "sia_explored_api", "https://api.sia.tech/explored"),
            606951,
        )
        self.assertEqual(
            client.last_get_args[0],
            "https://api.sia.tech/explored/consensus/tip",
        )

    def test_siahub_consensus_api_reads_height(self):
        client = FakeClient(get_response=FakeResponse({
            "height": 607123,
            "currentblock": "block-id",
            "synced": True,
        }))
        self.assertEqual(
            app.rpc_height(client, "sia_hub_consensus", "https://explorer.siahub.info"),
            607123,
        )
        self.assertEqual(
            client.last_get_args[0],
            "https://explorer.siahub.info/api/consensus",
        )

    def test_siahub_consensus_api_rejects_missing_height(self):
        client = FakeClient(get_response=FakeResponse({"synced": True}))
        with self.assertRaisesRegex(ValueError, "missing height"):
            app.rpc_height(client, "sia_hub_consensus", "https://explorer.siahub.info")


    def test_official_sia_explored_api_reads_block_timestamp(self):
        responses = [
            FakeResponse({"height": 606951, "id": "abc123"}),
            FakeResponse({"timestamp": "2026-12-20T13:13:10Z"}),
        ]
        class SequenceClient:
            def __init__(self):
                self.calls = []
            def get(self, url, **kwargs):
                self.calls.append(url)
                return responses.pop(0)
        client = SequenceClient()
        result = app.rpc_latest_block_timestamp(
            client,
            {"rpc_type": "sia_explored_api", "rpc_endpoints": ["https://api.sia.tech/explored"]},
            606951,
        )
        self.assertEqual(result, 1797772390.0)
        self.assertEqual(client.calls, [
            "https://api.sia.tech/explored/consensus/tip/606951",
            "https://api.sia.tech/explored/blocks/abc123",
        ])


class RpcAdapterTests(unittest.TestCase):
    def test_tendermint_validates_configured_network_identity(self):
        payload = {
            "result": {
                "node_info": {"network": "interwoven-1"},
                "sync_info": {"latest_block_height": "12345"},
            }
        }
        client = FakeClient(get_response=FakeResponse(payload))
        self.assertEqual(
            app.rpc_height(
                client, "tendermint", "https://rpc.initia.xyz",
                expected_network_id="interwoven-1",
            ),
            12345,
        )

    def test_tendermint_rejects_wrong_network_identity(self):
        payload = {
            "result": {
                "node_info": {"network": "initia-testnet"},
                "sync_info": {"latest_block_height": "12345"},
            }
        }
        client = FakeClient(get_response=FakeResponse(payload))
        with self.assertRaisesRegex(ValueError, "network ID mismatch"):
            app.rpc_height(
                client, "tendermint", "https://rpc.initia.xyz",
                expected_network_id="interwoven-1",
            )

    def test_tendermint_rejects_missing_height(self):
        client = FakeClient(get_response=FakeResponse({"result": {"sync_info": {}}}))
        with self.assertRaisesRegex(ValueError, "missing sync_info"):
            app.rpc_height(client, "tendermint", "https://rpc.example")


    def test_vechain_rest_reads_best_block_height(self):
        client = FakeClient(get_response=FakeResponse({"number": "0x1234"}))
        self.assertEqual(app.rpc_height(client, "vechain_rest", "https://mainnet.vechain.org"), 4660)
        self.assertEqual(client.last_get_args[0], "https://mainnet.vechain.org/blocks/best")

    def test_wax_get_info_height(self):
        client = FakeClient(get_response=FakeResponse({"head_block_num": 467332426}))
        self.assertEqual(app.rpc_height(client, "wax_get_info", "https://wax.example"), 467332426)
        self.assertEqual(client.last_get_args[0], "https://wax.example/v1/chain/get_info")

    def test_expected_terminal_state_for_configured_chain(self):
        chain = {"chain_id":"example_chain","terminal_height":42940800}
        self.assertFalse(app.is_expected_terminal_state(chain, 42940799))
        self.assertTrue(app.is_expected_terminal_state(chain, 42940800))
        self.assertTrue(app.is_expected_terminal_state(chain, 42940801))
        self.assertFalse(app.is_expected_terminal_state({"chain_id":"ethereum"}, 999999999))

    def test_evm_block_height(self):
        client = FakeClient(post_response=FakeResponse({"result":"0x1234"}))
        self.assertEqual(app.rpc_height(client, "evm", "https://rpc.example"), 4660)
        self.assertEqual(client.last_post_kwargs["json"]["method"], "eth_blockNumber")

    def test_delisted_zil_net_type_is_not_resolved(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        resolved = app.resolve_exchange_network({"currency":"unrelated-token","net_type":"ZIL"}, chains)
        self.assertIsNone(resolved)

    def test_ckb_tip_block_number_hex(self):
        client = FakeClient(post_response=FakeResponse({"result":"0x2cb4","id":1}))
        self.assertEqual(app.rpc_height(client, "ckb_tip", "https://ckb.example/rpc"), 11444)
        self.assertEqual(client.last_post_kwargs["json"]["method"], "get_tip_block_number")

    def test_hive_dynamic_properties_height(self):
        client = FakeClient(post_response=FakeResponse({"result":{"head_block_number":987654321}}))
        self.assertEqual(app.rpc_height(client, "hive_dynamic_properties", "https://hive.example"), 987654321)
        self.assertEqual(client.last_post_kwargs["json"]["method"], "condenser_api.get_dynamic_global_properties")

    def test_ontology_block_count(self):
        client = FakeClient(post_response=FakeResponse({"result":987654,"error":0}))
        self.assertEqual(app.rpc_height(client, "ontology", "http://ont.example:20336"), 987654)
        self.assertEqual(client.last_post_kwargs["json"]["method"], "getblockcount")

    def test_ckb_hive_ontology_network_ids_are_exact(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        for net_type, expected in (("CKB","ckb"),("HIVE","hive"),("ONT","ontology")):
            resolved = app.resolve_exchange_network({"currency":"unrelated-token","net_type":net_type}, chains)
            self.assertEqual(resolved["chain_id"], expected)

    def test_iost_chain_info_height(self):
        client = FakeClient(get_response=FakeResponse({"head_block":"123456789","net_name":"mainnet"}))
        self.assertEqual(app.rpc_height(client, "iost_chain_info", "http://iost.example:30001"), 123456789)
        self.assertEqual(client.last_get_args[0], "http://iost.example:30001/getChainInfo")

    def test_aelf_block_height(self):
        client = FakeClient(get_response=FakeResponse(7654321))
        self.assertEqual(app.rpc_height(client, "aelf_block_height", "https://aelf.example"), 7654321)
        self.assertEqual(client.last_get_args[0], "https://aelf.example/api/blockChain/blockHeight")

    def test_iost_and_aelf_network_ids_are_exact(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        for net_type, expected in (("IOST","iost"),("ELF","aelf")):
            resolved = app.resolve_exchange_network({"currency":"unrelated-token","net_type":net_type}, chains)
            self.assertEqual(resolved["chain_id"], expected)

    def test_waves_height_endpoint(self):
        client = FakeClient(get_response=FakeResponse({"height": 4000000}))
        self.assertEqual(app.rpc_height(client, "waves_height", "https://waves.example"), 4000000)
        self.assertEqual(client.last_get_args[0], "https://waves.example/blocks/height")

    def test_waves_exact_network_mapping(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        resolved = app.resolve_exchange_network({"currency":"unrelated","net_type":"WAVES"}, chains)
        self.assertEqual(resolved["chain_id"], "waves")

    def test_steem_dynamic_properties_height(self):
        payload = {"result": {"head_block_number": 90000000}}
        client = FakeClient(post_response=FakeResponse(payload))
        self.assertEqual(app.rpc_height(client, "steem_dynamic_properties", "https://steem.example"), 90000000)
        self.assertEqual(client.last_post_kwargs["json"]["method"], "condenser_api.get_dynamic_global_properties")

    def test_new_exchange_network_identifiers_are_exact(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        for net_type, expected in (("WAXP","wax"),("STEEM","steem"),("THETA","theta")):
            resolved = app.resolve_exchange_network({"currency":"unrelated-token","net_type":net_type}, chains)
            self.assertEqual(resolved["chain_id"], expected)

    def test_qtum_info_api_height(self):
        client = FakeClient(get_response=FakeResponse({"height": 6391346}))
        self.assertEqual(app.rpc_height(client, "qtum_info", "https://qtum.info/api/info"), 6391346)
        self.assertEqual(client.last_get_args[0], "https://qtum.info/api/info")

    def test_qtum_exact_network_mapping(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        resolved = app.resolve_exchange_network({"currency":"QTUM","net_type":"QTUM"}, chains)
        self.assertEqual(resolved["chain_id"], "qtum")

    def test_dogecoin_jsonrpc_height(self):
        client = FakeClient(post_response=FakeResponse({"result": 5000000, "error": None}))
        self.assertEqual(app.rpc_height(client, "dogecoin_jsonrpc", "https://doge.example"), 5000000)
        self.assertEqual(client.last_post_kwargs["json"]["method"], "getblockcount")

    def test_dogecoin_blockcypher_height(self):
        client = FakeClient(get_response=FakeResponse({"height": 5000001}))
        self.assertEqual(app.rpc_height(client, "dogecoin_blockcypher", "https://doge.example/v1/doge/main"), 5000001)

    def test_bitcoin_cash_bitcore_height(self):
        self.assertEqual(app.rpc_height(FakeClient(get_response=FakeResponse({"height": 900001})), "bch_bitcore", "https://bch.example"), 900001)

    def test_bitcoin_cash_biggestfan_height(self):
        self.assertEqual(app.rpc_height(FakeClient(get_response=FakeResponse({"blocks": 900002})), "bch_biggestfan", "https://bch.example"), 900002)

    def test_bitcoin_cash_blockchair_height(self):
        payload = {"data": {"best_block_height": 900003}}
        self.assertEqual(app.rpc_height(FakeClient(get_response=FakeResponse(payload)), "bch_blockchair", "https://bch.example"), 900003)

    def test_dogecoin_and_bitcoin_cash_exact_network_mapping(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        self.assertEqual(app.resolve_exchange_network({"currency":"DOGE","net_type":"DOGE"}, chains)["chain_id"], "dogecoin")
        self.assertEqual(app.resolve_exchange_network({"currency":"BCH","net_type":"BCH"}, chains)["chain_id"], "bitcoincash")

    def test_rpc_endpoint_height_summary_requires_close_tips_for_quorum(self):
        result = app.summarize_rpc_endpoint_heights([
            {"ok": True, "height": "100"},
            {"ok": True, "height": "101"},
            {"ok": False, "height": None},
        ])
        self.assertEqual(result["status"], "quorum")
        self.assertEqual(result["agreeing"], 2)
        self.assertEqual(result["height_spread"], 1)

    def test_rpc_endpoint_height_summary_flags_stale_provider(self):
        result = app.summarize_rpc_endpoint_heights([
            {"ok": True, "height": "55459914"},
            {"ok": True, "height": "53533080"},
        ])
        self.assertEqual(result["status"], "divergent")
        self.assertEqual(result["agreeing"], 1)
        self.assertGreater(result["height_spread"], 100000)

    def test_rpc_endpoint_height_summary_marks_single_provider(self):
        result = app.summarize_rpc_endpoint_heights([
            {"ok": True, "height": "100"},
            {"ok": False, "height": None},
        ])
        self.assertEqual(result["status"], "single")
        self.assertEqual(result["responding"], 1)

    def test_evm_hex_block_height(self):
        client = FakeClient(post_response=FakeResponse({"result": "0x10"}))
        self.assertEqual(app.rpc_height(client, "evm", "https://rpc.example"), 16)

    def test_explorer_getblockcount_adapter_reads_numeric_text_and_query(self):
        client = FakeClient(get_response=FakeResponse(text="24749159"))
        self.assertEqual(app.rpc_height(client, "explorer_getblockcount", "https://api.kissmyhash.com/api/v1/explorer/compat/dgb"), 24749159)
        self.assertEqual(client.last_get_args[0], "https://api.kissmyhash.com/api/v1/explorer/compat/dgb")
        self.assertEqual(client.last_get_kwargs["params"], {"q": "getblockcount"})

    def test_explorer_getblockcount_rejects_html_or_non_numeric_body(self):
        client = FakeClient(get_response=FakeResponse(text="<html>not found</html>"))
        with self.assertRaises(ValueError):
            app.rpc_height(client, "explorer_getblockcount", "https://chainz.cryptoid.info/val/api.dws")

    def test_bitcoin_esplora_tip(self):
        client = FakeClient(get_response=FakeResponse(text="900000"))
        self.assertEqual(app.rpc_height(client, "bitcoin_esplora", "https://explorer.example/"), 900000)

    def test_bsv_chain_info_reads_mainnet_block_height(self):
        client = FakeClient(get_response=FakeResponse({"chain": "main", "blocks": 980700}))
        self.assertEqual(
            app.rpc_height(client, "bsv_chain_info", "https://node.kallubi-bsv-explorer.de/v1/bsv/main"),
            980700,
        )
        self.assertEqual(
            client.last_get_args[0],
            "https://node.kallubi-bsv-explorer.de/v1/bsv/main/chain/info",
        )

    def test_bsv_chain_info_rejects_missing_height(self):
        client = FakeClient(get_response=FakeResponse({"chain": "main"}))
        with self.assertRaisesRegex(ValueError, "missing blocks"):
            app.rpc_height(client, "bsv_chain_info", "https://bsv.example/v1/bsv/main")

    def test_tendermint_status(self):
        payload = {"result": {"sync_info": {"latest_block_height": "12345"}}}
        self.assertEqual(app.rpc_height(FakeClient(get_response=FakeResponse(payload)), "tendermint", "https://rpc.example"), 12345)

    def test_solana_finalized_block_height(self):
        client = FakeClient(post_response=FakeResponse({"result": 300}))
        self.assertEqual(app.rpc_height(client, "solana", "https://rpc.example"), 300)
        self.assertEqual(client.last_post_kwargs["json"]["method"], "getBlockHeight")
        self.assertEqual(client.last_post_kwargs["json"]["params"], [{"commitment": "finalized"}])

    def test_monitor_preserves_stall_timer_during_rpc_outage(self):
        source = (Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")
        outage = source.split("# RPC unavailability is not proof of a chain halt.", 1)[1].split("continue", 1)[0]
        self.assertIn("mark_rpc_gap_state(previous)", outage)
        helper = source.split("def mark_rpc_gap_state(state):", 1)[1].split("def recover_rpc_gap_state", 1)[0]
        self.assertIn('state["rpc_lost"] = True', helper)
        self.assertIn("reset_rpc_height_rollback_candidate(state)", helper)
        self.assertNotIn('state["changed"] =', helper)
        self.assertNotIn('state["halt"] = False', helper)
        self.assertNotIn('previous["changed"]=', outage)
        self.assertNotIn('previous["halt"]=False', outage)

    def test_monitor_distinguishes_verified_progress_from_initial_height(self):
        source = (Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")
        self.assertIn('"pending":"진행 확인 대기"', source)
        self.assertIn('"ok":"블록 진행 확인"', source)

    def test_sui_graphql_checkpoint(self):
        client = FakeClient(post_response=FakeResponse({"data": {"checkpoint": {"sequenceNumber": "456"}}}))
        self.assertEqual(app.rpc_height(client, "sui_graphql", "https://graphql.example/graphql"), 456)

    def test_sui_graphql_error_is_reported_clearly(self):
        client = FakeClient(post_response=FakeResponse({"errors": [{"message": "Service unavailable"}]}))
        with self.assertRaisesRegex(RuntimeError, "Service unavailable"):
            app.rpc_height(client, "sui_graphql", "https://graphql.example/graphql")

    def test_aptos_block_height(self):
        client = FakeClient(get_response=FakeResponse({"block_height": "789"}))
        self.assertEqual(app.rpc_height(client, "aptos", "https://rpc.example"), 789)

    def test_tezos_level(self):
        client = FakeClient(get_response=FakeResponse({"level": 42}))
        self.assertEqual(app.rpc_height(client, "tezos", "https://rpc.example"), 42)

    def test_algorand_round(self):
        client = FakeClient(get_response=FakeResponse({"last-round": 99}))
        self.assertEqual(app.rpc_height(client, "algorand", "https://rpc.example"), 99)

    def test_cardano_tip(self):
        client = FakeClient(get_response=FakeResponse([{"block_no": 88}]))
        self.assertEqual(app.rpc_height(client, "cardano", "https://koios.example/api/v1"), 88)

    def test_substrate_header(self):
        client = FakeClient(post_response=FakeResponse({"result": {"number": "0x2a"}}))
        self.assertEqual(app.rpc_height(client, "substrate", "https://rpc.example"), 42)

    def test_tron_block_number(self):
        payload = {"block_header": {"raw_data": {"number": 123}}}
        self.assertEqual(app.rpc_height(FakeClient(post_response=FakeResponse(payload)), "tron", "https://rpc.example"), 123)

    def test_xrpl_validated_ledger(self):
        client = FakeClient(post_response=FakeResponse({"result": {"ledger_index": 456}}))
        self.assertEqual(app.rpc_height(client, "xrpl", "https://rpc.example"), 456)

    def test_near_final_block(self):
        payload = {"result": {"header": {"height": 987}}}
        self.assertEqual(app.rpc_height(FakeClient(post_response=FakeResponse(payload)), "near", "https://rpc.example"), 987)

    def test_stellar_latest_ledger(self):
        payload = {"_embedded": {"records": [{"sequence": 654}]}}
        self.assertEqual(app.rpc_height(FakeClient(get_response=FakeResponse(payload)), "stellar_horizon", "https://horizon.example"), 654)

    def test_hedera_latest_block(self):
        payload = {"blocks": [{"number": 321}]}
        self.assertEqual(app.rpc_height(FakeClient(get_response=FakeResponse(payload)), "hedera_mirror", "https://mirror.example"), 321)

    def test_hedera_hgraph_api_key_header_is_forwarded(self):
        payload = {"blocks": [{"number": 654}]}
        client = FakeClient(get_response=FakeResponse(payload))
        self.assertEqual(app.rpc_height(client, "hedera_mirror", "https://hedera.hgraph.com", headers={"X-API-KEY":"test-key"}), 654)
        self.assertEqual(client.last_get_kwargs["headers"], {"X-API-KEY":"test-key"})

    def test_hedera_config_has_separate_public_and_hgraph_endpoints(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        hedera = next(chain for chain in chains if chain["chain_id"] == "hedera")
        self.assertIn("https://mainnet-public.mirrornode.hedera.com", hedera["rpc_endpoints"])
        self.assertIn("https://hedera.hgraph.com", hedera["rpc_endpoints"])
        self.assertEqual(hedera["endpoint_auth"]["https://hedera.hgraph.com"], "hgraph_api_key")




class BlockTimestampTests(unittest.TestCase):
    def test_parse_iso_block_timestamp(self):
        value = app.parse_block_timestamp("2026-12-16T12:00:00Z")
        self.assertIsNotNone(value)
        self.assertEqual(value, app.datetime(2026, 12, 16, 12, 0, tzinfo=app.timezone.utc).timestamp())

    def test_parse_numeric_block_timestamp(self):
        self.assertEqual(app.parse_block_timestamp(1700000000), 1700000000.0)

    def test_parse_invalid_block_timestamp(self):
        self.assertIsNone(app.parse_block_timestamp("not-a-time"))

    def test_rejects_boolean_and_non_finite_block_timestamps(self):
        for value in (True, False, float("nan"), float("inf"), float("-inf"),
                      "nan", "inf", "-inf", -1, -0.5, "-1"):
            with self.subTest(value=value):
                self.assertIsNone(app.parse_block_timestamp(value))

    def test_rejects_integer_timestamps_too_large_for_float(self):
        self.assertIsNone(app.parse_block_timestamp(10 ** 10000))

    def test_initia_tip_timestamp_comes_from_tendermint_block_header(self):
        payload = {"result": {"block": {"header": {
            "height": "123", "time": "2026-12-16T12:00:00Z"
        }}}}
        client = FakeClient(get_response=FakeResponse(payload))
        chain = {"rpc_type": "tendermint", "rpc_endpoints": ["https://rpc.initia.xyz"]}
        value = app.rpc_latest_block_timestamp(client, chain, 123)
        self.assertEqual(value, app.datetime(2026, 12, 16, 12, 0, tzinfo=app.timezone.utc).timestamp())
        self.assertEqual(client.last_get_args[0], "https://rpc.initia.xyz/block")
        self.assertEqual(client.last_get_kwargs["params"], {"height": "123"})

    def test_bitcoin_tip_timestamp_uses_tip_hash_then_block(self):
        class TwoGetClient:
            def __init__(self):
                self.responses = [
                    FakeResponse(text="000000000000000000000000000000000000000000000000000000000000abcd"),
                    FakeResponse({"timestamp": 1700000000}),
                ]
                self.urls = []
            def get(self, url, **kwargs):
                self.urls.append(url)
                return self.responses.pop(0)
        client = TwoGetClient()
        chain = {"rpc_type": "bitcoin_esplora", "rpc_endpoints": ["https://mempool.space/api"]}
        self.assertEqual(app.rpc_latest_block_timestamp(client, chain, 900000), 1700000000.0)
        self.assertEqual(client.urls[0], "https://mempool.space/api/blocks/tip/hash")
        self.assertIn("/block/0000", client.urls[1])


class RpcConsensusTests(unittest.TestCase):
    def test_two_matching_rpc_heights_form_agreement(self):
        self.assertEqual(app.rpc_consensus([100, 100]), (100, 2))

    def test_large_rpc_height_disagreement_does_not_form_quorum(self):
        self.assertEqual(app.rpc_consensus([100, 105]), (105, 1))

    def test_three_endpoints_use_majority_height(self):
        self.assertEqual(app.rpc_consensus([100, 101, 100]), (100, 3))

    def test_empty_rpc_result_has_no_height(self):
        self.assertEqual(app.rpc_consensus([]), (None, 0))

    def test_disagreeing_rpc_tips_select_the_freshest_height_for_monitoring(self):
        height, agreeing = app.rpc_consensus([100, 105])
        self.assertEqual(height, 105)
        self.assertEqual(agreeing, 1)

    def test_monitor_defers_stall_detection_on_multi_rpc_disagreement(self):
        source=(Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")
        self.assertIn("should_defer_stall_assessment(len(good), agreeing)", source)
        self.assertIn('f"{provider_label} {metric_label} 불일치 · 중단 판정 보류', source)


class ChainConfigTests(unittest.TestCase):
    def test_selected_networks_have_independent_fallback_rpc_endpoints(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        import json
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        by_id = {chain["chain_id"]: chain for chain in chains}
        for chain_id in ("cosmoshub", "arbitrum", "optimism", "avalanche", "celo", "bitcoin", "ethereum"):
            endpoints = by_id[chain_id]["rpc_endpoints"]
            self.assertGreaterEqual(len(endpoints), 2, chain_id)
            self.assertEqual(len(endpoints), len(set(endpoints)), chain_id)

    def test_chain_ids_are_unique_and_adapters_exist(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        import json
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        ids = [chain["chain_id"] for chain in chains]
        self.assertEqual(len(ids), len(set(ids)))
        supported = {"evm", "quarkchain_root", "ardor_status", "tendermint", "solana", "sui_graphql", "aptos", "tezos",
                     "algorand", "cardano", "substrate", "bitcoin_esplora",
                     "tron", "xrpl", "near", "stellar_horizon", "stellar_soroban", "hedera_mirror", "vechain_rest", "dogecoin_jsonrpc", "dogecoin_blockcypher", "bch_bitcore", "bch_biggestfan", "bch_blockchair", "qtum_info", "wax_get_info", "steem_dynamic_properties", "waves_height", "iost_chain_info", "aelf_block_height", "ckb_tip", "hive_dynamic_properties", "ontology", "neo_jsonrpc", "multiversx_status", "arweave_info", "filecoin_chain_head", "stacks_info", "iota_checkpoint", "starknet_block", "ton_masterchain", "antelope_info", "bitcoin_jsonrpc", "casper_jsonrpc", "mina_graphql", "ark_public_api", "ardor_status", "sia_explorer_tip", "sia_explored_api", "icp_subnet_blocks", "canton_latest_round", "payprotocol_blockheight", "luniverse_evm", "explorer_getblockcount"}
        self.assertTrue(all(chain["rpc_type"] in supported for chain in chains))
        self.assertTrue(all(chain.get("rpc_endpoints") for chain in chains))
        self.assertTrue(all(float(chain.get("stall_multiplier", 0)) > 0 for chain in chains))
        self.assertTrue(all(float(chain.get("minimum_stall_seconds", 0)) >= 60 for chain in chains))


class AlertAndThresholdTests(unittest.TestCase):
    def test_chain_stall_threshold_is_exactly_ten_minutes(self):
        source=(Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")
        self.assertIn("STALL_THRESHOLD_SECONDS = 600", source)
        self.assertIn("threshold = stall_threshold_seconds(c)", source)

    def test_repeated_halt_does_not_create_duplicate_popup_logic(self):
        source=(Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")
        self.assertIn("def show_halt_window", source)
        self.assertIn("def close_halt_window", source)
        self.assertIn("return True", source[source.index("def close_halt_window"):source.index("def drain")])
        self.assertNotIn("popup_already_open", source)
        self.assertIn("next_alert_stage = next_chain_stall_alert_stage(c, elapsed, s[\"stalls\"], s.get(\"alert_stage\", 0))", source)
        self.assertIn("def next_chain_stall_alert_stage", source)
        self.assertIn("if next_alert_stage == 1:", source)
        self.assertIn("elif next_alert_stage == 2:", source)
        self.assertIn('STAGE1|블록 생성 중단 의심', source)
        self.assertIn('STAGE2|{title}', source)
        self.assertIn('alert_stage=0', source)
        self.assertIn('win.protocol("WM_DELETE_WINDOW", lambda: dismiss_halt_window(win))', source)
        self.assertIn('command=lambda: dismiss_halt_window(win)', source)
        self.assertIn("had_alert=self.close_halt_window(c[\"chain_id\"])", source)
        self.assertIn('s["halt_confidence"] = confidence', source)
        self.assertIn("halt_confirmation_verified(", source)
        self.assertIn('s["halt_independence_verified"] = confirmed', source)
        self.assertIn("halt_confirmation_verified(", source)
        self.assertIn('s["halt_independence_verified"] = confirmed', source)
        self.assertNotIn('"independent" in str(confidence', source)
        self.assertIn('halt_independence_verified=False', source)
        self.assertNotIn("중단 의심 지속", source)
        self.assertIn("self.close_halt_window(c[\"chain_id\"])", source)



class CelestiaFallbackConfigTests(unittest.TestCase):
    def test_celestia_has_two_documented_rpc_providers(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        celestia = next(chain for chain in chains if chain["chain_id"] == "celestia")
        self.assertIn("https://celestia-rpc.publicnode.com", celestia["rpc_endpoints"])
        self.assertIn("https://rpc.celestia.pops.one", celestia["rpc_endpoints"])
        self.assertEqual(len(celestia["rpc_endpoints"]), len(set(celestia["rpc_endpoints"])))


class MediBlocFallbackConfigTests(unittest.TestCase):
    def test_medibloc_has_publicnode_fallback(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        medibloc = next(chain for chain in chains if chain["chain_id"] == "medibloc")
        self.assertIn("https://rpc.gopanacea.org", medibloc["rpc_endpoints"])
        self.assertIn("https://medibloc-rpc.publicnode.com", medibloc["rpc_endpoints"])
        self.assertEqual(len(medibloc["rpc_endpoints"]), len(set(medibloc["rpc_endpoints"])))


class StellarSorobanAdapterTests(unittest.TestCase):
    def test_stellar_soroban_latest_ledger(self):
        client = FakeClient(post_response=FakeResponse({"result": {"sequence": 987654}}))
        self.assertEqual(app.rpc_height(client, "stellar_soroban", "https://soroban.example"), 987654)
        self.assertEqual(client.last_post_kwargs["json"]["method"], "getLatestLedger")
        self.assertEqual(client.last_post_kwargs["json"]["params"], {})

    def test_stellar_soroban_rpc_error_is_reported(self):
        client = FakeClient(post_response=FakeResponse({"error": {"message": "Unavailable"}}))
        with self.assertRaisesRegex(RuntimeError, "Unavailable"):
            app.rpc_height(client, "stellar_soroban", "https://soroban.example")


class CronosFallbackConfigTests(unittest.TestCase):
    def test_cronos_pos_has_polkachu_fallback(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        cronos = next(chain for chain in chains if chain["chain_id"] == "cronos_pos")
        self.assertIn("https://cronos-pos-rpc.publicnode.com", cronos["rpc_endpoints"])
        self.assertIn("https://cryptocom-rpc.polkachu.com", cronos["rpc_endpoints"])
        self.assertEqual(len(cronos["rpc_endpoints"]), len(set(cronos["rpc_endpoints"])))


class StellarMixedEndpointConfigTests(unittest.TestCase):
    def test_stellar_config_uses_horizon_and_soroban_separately(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        stellar = next(chain for chain in chains if chain["chain_id"] == "stellar")
        soroban = "https://soroban-rpc.mainnet.stellar.gateway.fm"
        self.assertIn("https://horizon.stellar.org", stellar["rpc_endpoints"])
        self.assertIn(soroban, stellar["rpc_endpoints"])
        self.assertEqual(stellar["rpc_type_by_endpoint"][soroban], "stellar_soroban")
        self.assertEqual(len(stellar["rpc_endpoints"]), len(set(stellar["rpc_endpoints"])))


class NewExchangeNetworkAdapterTests(unittest.TestCase):
    def test_antelope_get_info_head_block(self):
        client = FakeClient(get_response=FakeResponse({"head_block_num": 535770179, "chain_id": "aca376f206b8fc25a6ed44dbdc66547c36c6c33e3a119ffbeaef943642f0e906"}))
        self.assertEqual(app.rpc_height(client, "antelope_info", "https://api.eossupport.io"), 535770179)
        self.assertEqual(client.last_get_args[0], "https://api.eossupport.io/v1/chain/get_info")

    def test_bitcoin_sv_getblockcount(self):
        client = FakeClient(post_response=FakeResponse({"jsonrpc":"2.0","result":978111,"id":1}))
        self.assertEqual(app.rpc_height(client, "bitcoin_jsonrpc", "https://bsv-rpc.publicnode.com"), 978111)
        self.assertEqual(client.last_post_kwargs["json"]["method"], "getblockcount")

    def test_new_exact_bithumb_network_mappings(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        for net_type, expected in (("FCT2","firmachain"),("BSV","bsv"),("XPR","xpr"),("VAULTA","vaulta")):
            resolved = app.resolve_exchange_network({"currency":"unrelated-token","net_type":net_type}, chains)
            self.assertEqual(resolved["chain_id"], expected)


class CasperAndMinaAdapterTests(unittest.TestCase):
    def test_casper_latest_block_v2_height(self):
        payload = {"result":{"block_with_signatures":{"block":{"Version2":{"header":{"height":9845711}}}}}}
        client = FakeClient(post_response=FakeResponse(payload))
        self.assertEqual(app.rpc_height(client, "casper_jsonrpc", "https://node.mainnet.casper.network/rpc"), 9845711)
        self.assertEqual(client.last_post_kwargs["json"]["method"], "chain_get_block")

    def test_casper_latest_block_v1_height(self):
        payload = {"result":{"block_with_signatures":{"block":{"Version1":{"header":{"height":12345}}}}}}
        client = FakeClient(post_response=FakeResponse(payload))
        self.assertEqual(app.rpc_height(client, "casper_jsonrpc", "https://node.mainnet.casper.network/rpc"), 12345)

    def test_mina_mainnet_graphql_blockchain_length(self):
        payload = {"data":{"networkID":"mina:mainnet","daemonStatus":{"blockchainLength":"98765","chainId":"mainnet"}}}
        client = FakeClient(post_response=FakeResponse(payload))
        self.assertEqual(app.rpc_height(client, "mina_graphql", "https://api.minascan.io/node/mainnet/v1/graphql"), 98765)
        self.assertIn("blockchainLength", client.last_post_kwargs["json"]["query"])

    def test_mina_rejects_devnet_endpoint(self):
        payload = {"data":{"networkID":"mina:devnet","daemonStatus":{"blockchainLength":"98765"}}}
        client = FakeClient(post_response=FakeResponse(payload))
        with self.assertRaises(ValueError):
            app.rpc_height(client, "mina_graphql", "https://api.minascan.io/node/mainnet/v1/graphql")

    def test_exact_casper_and_mina_bithumb_mappings(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        for net_type, expected in (("CSPR","casper"),("MINA","mina"),("BFC","bifrost_network"),("MON","monad"),("SOMI","somnia"),("XPL","plasma"),("0G","zero_g"),("MERL_BTC","merlin"),("INIT","initia"),("VANA","vana"),("MAPO","map_protocol"),("VERONA","verona")):
            resolved = app.resolve_exchange_network({"currency":"unrelated-token","net_type":net_type}, chains)
            self.assertEqual(resolved["chain_id"], expected)


class ArkAndEnjinMappingTests(unittest.TestCase):
    def test_ark_public_api_blockchain_height(self):
        client = FakeClient(get_response=FakeResponse({"data":{"block":{"height":1234567,"id":"abc"},"supply":"1"}}))
        self.assertEqual(app.rpc_height(client, "ark_public_api", "https://api.ark.io/api"), 1234567)
        self.assertEqual(client.last_get_args[0], "https://api.ark.io/api/blockchain")

    def test_exact_enjin_and_ark_exchange_mappings(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        for net_type, expected in (("ENJ","enjin_relaychain"),("ARK","ark")):
            resolved = app.resolve_exchange_network({"currency":"unrelated-token","net_type":net_type}, chains)
            self.assertEqual(resolved["chain_id"], expected)


class ArdorAndSiaAdapterTests(unittest.TestCase):
    def test_ardor_status_converts_number_of_blocks_to_height(self):
        client = FakeClient(get_response=FakeResponse({"numberOfBlocks":4802843,"isTestnet":False,"blockchainState":"UP_TO_DATE"}))
        self.assertEqual(app.rpc_height(client, "ardor_status", "https://ardor.tools"), 4802842)
        self.assertEqual(client.last_get_args[0], "https://ardor.tools/nxt")
        self.assertEqual(client.last_get_kwargs["params"]["requestType"], "getBlockchainStatus")

    def test_ardor_rejects_testnet(self):
        client = FakeClient(get_response=FakeResponse({"numberOfBlocks":100,"isTestnet":True}))
        with self.assertRaises(ValueError):
            app.rpc_height(client, "ardor_status", "https://ardor.tools")

    def test_sia_explorer_tip_height(self):
        client = FakeClient(get_response=FakeResponse({"height":987654,"id":"test"}))
        self.assertEqual(app.rpc_height(client, "sia_explorer_tip", "https://api.siascan.com"), 987654)
        self.assertEqual(client.last_get_args[0], "https://api.siascan.com/explorer/tip")

    def test_exact_ardor_and_siacoin_exchange_mappings(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        for net_type, expected in (("SC","siacoin"),("ROBINHOOD","robinhood"),("HPP","hpp"),("LWP","lumiwave"),("KAT","katana"),("STABLE_USDT","stable"),("RITUAL","ritual"),("PROS","pharos"),("PEAQ","peaq"),("DATA","data_network"),("HP","hippo"),("GENSYN","gensyn"),("STRAX","stratis_evm"),("ARC","arc")):
            resolved = app.resolve_exchange_network({"currency":"unrelated-token","net_type":net_type}, chains)
            self.assertEqual(resolved["chain_id"], expected)


class ICPSubnetBlockHeightTests(unittest.TestCase):
    def test_icp_ledger_nns_subnet_latest_height(self):
        client = FakeClient(get_response=FakeResponse({"block_height":[[1797261575,183338577],[1797261635,183338588]]}))
        self.assertEqual(app.rpc_height(client, "icp_subnet_blocks", "https://ic-api.internetcomputer.org/api/v3/block-heights?subnet=tdb26-example"), 183338588)

    def test_exact_icp_exchange_mapping(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        resolved = app.resolve_exchange_network({"currency":"ICP","net_type":"ICP"}, chains)
        self.assertEqual(resolved["chain_id"], "icp_nns_subnet")


class EvmChainIdentityTests(unittest.TestCase):
    def test_expected_chain_id_mismatch_rejects_rpc_before_reading_height(self):
        client = FakeClient(post_response=FakeResponse({"result": "0x1"}))
        with self.assertRaisesRegex(ValueError, "chain ID mismatch"):
            app.rpc_height(
                client, "evm", "https://rpc.example",
                expected_chain_id=8453,
            )
        self.assertEqual(client.last_post_kwargs["json"]["method"], "eth_chainId")

    def test_expected_chain_id_match_allows_block_height_read(self):
        class SequencedClient:
            def __init__(self):
                self.payloads = [
                    {"result": "0x2105"},
                    {"result": "0x1234"},
                ]
                self.methods = []

            def post(self, url, json):
                self.methods.append(json["method"])
                return FakeResponse(self.payloads.pop(0))

        client = SequencedClient()
        self.assertEqual(
            app.rpc_height(
                client, "evm", "https://rpc.example",
                expected_chain_id=8453,
            ),
            4660,
        )
        self.assertEqual(client.methods, ["eth_chainId", "eth_blockNumber"])

    def test_verified_exchange_evm_chain_ids_are_present_and_unique(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        by_id = {chain["chain_id"]: chain for chain in chains}
        expected = {
            "ethereum_classic": 61,
            "flare": 14,
            "taiko": 167000,
            "manta_pacific": 169,
            "berachain": 80094,
            "sonic": 146,
            "hyperevm": 999,
            "fraxtal": 252,
            "ronin": 2020,
            "metal_l2": 1750,
            "iotex": 4689,
            "zircuit": 48900,
            "megaeth": 4326,
            "sei_evm": 1329,
            "bob": 60808,
            "chiliz": 88888,
            "astar": 592,
            "bifrost_network": 3068,
            "monad": 143,
            "somnia": 5031,
            "plasma": 9745,
            "vana": 1480,
            "data_network": 1514,
            "arc": 5042,
            "stable": 988,
            "katana": 747474,
            "rei": 47805,
            "theta": 361,
            "conflux_espace": 1030,
            "merlin": 4200,
            "peaq": 3338,
            "meverse": 7518,
            "pharos": 1672,
            "ritual": 784,
            "robinhood": 4663,
            "metadium": 11,
            "zero_g": 16661,
            "gensyn": 685689,
            "hpp": 190415,
            "stratis_evm": 105105,
            "map_protocol": 22776,
        }
        for chain_id, expected_chain_id in expected.items():
            with self.subTest(chain_id=chain_id):
                self.assertEqual(by_id[chain_id].get("rpc_type"), "evm")
                self.assertEqual(by_id[chain_id].get("expected_chain_id"), expected_chain_id)
        values = [
            chain.get("expected_chain_id")
            for chain in chains
            if chain.get("rpc_type") == "evm"
            and chain.get("expected_chain_id") is not None
        ]
        self.assertEqual(len(values), len(set(values)))


class RpcProviderIndependenceTests(unittest.TestCase):
    def test_distinct_known_providers_require_all_endpoints_to_respond(self):
        chain = {
            "rpc_endpoints": ["https://cosmos-rpc.publicnode.com", "https://cosmos-rpc.polkachu.com"],
            "rpc_endpoint_providers": {
                "https://cosmos-rpc.publicnode.com": "publicnode_allnodes",
                "https://cosmos-rpc.polkachu.com": "polkachu",
            },
        }
        self.assertTrue(app.rpc_provider_audit(chain, responding=2)["independence_verified"])
        self.assertFalse(app.rpc_provider_audit(chain, responding=1)["independence_verified"])

    def test_unknown_provider_prevents_independence_claim(self):
        chain = {
            "rpc_endpoints": ["https://ethereum-rpc.publicnode.com", "https://eth.nodely.dev"],
            "rpc_endpoint_providers": {
                "https://ethereum-rpc.publicnode.com": "publicnode_allnodes",
            },
        }
        audit = app.rpc_provider_audit(chain, responding=2)
        self.assertFalse(audit["independence_verified"])
        self.assertEqual(audit["unknown_endpoint_count"], 1)

    def test_two_urls_from_same_provider_are_not_independent(self):
        chain = {
            "rpc_endpoints": ["https://one.publicnode.com", "https://two.publicnode.com"],
            "rpc_endpoint_providers": {
                "https://one.publicnode.com": "publicnode_allnodes",
                "https://two.publicnode.com": "publicnode_allnodes",
            },
        }
        audit = app.rpc_provider_audit(chain, responding=2)
        self.assertFalse(audit["independence_verified"])
        self.assertEqual(audit["unique_provider_count"], 1)

    def test_drpc_gateway_is_not_counted_as_a_direct_node_operator(self):
        chain = {
            "rpc_endpoints": ["https://polygon.drpc.org", "https://polygon-bor-rpc.publicnode.com"],
            "rpc_endpoint_providers": {
                "https://polygon.drpc.org": "drpc_gateway",
                "https://polygon-bor-rpc.publicnode.com": "publicnode_allnodes",
            },
        }
        audit = app.rpc_provider_audit(chain, responding=2)
        self.assertFalse(audit["independence_verified"])
        self.assertEqual(audit["gateway_endpoint_count"], 1)
        self.assertEqual(audit["unknown_endpoint_count"], 1)

    def test_unannotated_chain_never_claims_independent_operators(self):
        chain = {"rpc_endpoints": ["https://rpc-a.example", "https://rpc-b.example"]}
        self.assertFalse(app.rpc_provider_audit(chain, responding=2)["independence_verified"])



if __name__ == "__main__":
    unittest.main()


class MultiNetworkAssetResolutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        cls.chains = __import__("json").loads(config_path.read_text(encoding="utf-8"))["chains"]

    def test_same_asset_on_eth_and_tron_resolves_to_separate_chains(self):
        eth = app.resolve_exchange_network(
            {"currency": "USDT", "net_type": "ETH", "network_name": "Ethereum"}, self.chains
        )
        tron = app.resolve_exchange_network(
            {"currency": "USDT", "net_type": "TRX", "network_name": "Tron"}, self.chains
        )
        self.assertEqual(eth["chain_id"], "ethereum")
        self.assertEqual(tron["chain_id"], "tron")
        self.assertNotEqual(eth["chain_id"], tron["chain_id"])

    def test_unknown_net_type_is_not_resolved_from_familiar_display_name(self):
        resolved = app.resolve_exchange_network(
            {"currency": "USDT", "net_type": "UNKNOWN", "network_name": "Ethereum"}, self.chains
        )
        self.assertIsNone(resolved)

    def test_bithumb_network_ids_map_to_exact_supported_chains(self):
        cases = {
            "ARB_ETH": "arbitrum",
            "OP_ETH": "optimism",
            "AVAX": "avalanche",
            "BSC": "bnb_smart_chain",
            "BASE_ETH": "base",
            "KAIA": "kaia",
            "ETC": "ethereum_classic",
            "FLR": "flare",
            "SGB": "songbird",
            "CFX": "conflux_espace",
            "CORE": "core_dao",
            "CRO": "cronos_pos",
            "LINEA": "linea",
            "SCROLL_ETH": "scroll",
            "ZK_ETH": "zksync_era",
            "TAIKO_ETH": "taiko",
            "MANTA_ETH": "manta_pacific",
            "BERA": "berachain",
            "S": "sonic",
            "HYPE": "hyperevm",
            "FRAX": "fraxtal",
            "RON": "ronin",
            "REI": "rei",
            "ETHW": "ethereum_pow",
            "META": "metadium",
            "MTL_ETH": "metal_l2",
            "OSMO": "osmosis",
            "IOTX": "iotex",
            "ZRC_ETH": "zircuit",
            "MEGA_ETH": "megaeth",
            "SEIEVM": "sei_evm",
            "WLD_ETH": "world_chain",
            "BOB": "bob",
            "CHZ": "chiliz",
            "MANTRA": "mantra",
            "ALLO": "allora",
            "BABY": "babylon",
            "ASTR": "astar",
            "KSM": "kusama",
            "AVAIL": "avail",
            "POLYX": "polymesh",
            "MEV": "meverse",
            "XEC": "ecash",
            "DYDX": "dydx",
            "POKT": "pocket",
            "XPLA": "xpla",
        }
        for net_type, expected in cases.items():
            with self.subTest(net_type=net_type):
                resolved = app.resolve_exchange_network(
                    {"currency": "USDT", "net_type": net_type}, self.chains
                )
                self.assertEqual(resolved["chain_id"], expected)

    def test_poladot_asset_hub_maps_separately_from_relay_chain(self):
        resolved = app.resolve_exchange_network(
            {"currency": "DOT", "net_type": "DOT", "network_name": "Polkadot Asset Hub"},
            self.chains,
        )
        self.assertEqual(resolved["chain_id"], "polkadot_asset_hub")
        self.assertNotEqual(resolved["chain_id"], "polkadot")

    def test_bnb_and_base_have_two_rpc_endpoints(self):
        by_id = {chain["chain_id"]: chain for chain in self.chains}
        self.assertEqual(len(by_id["bnb_smart_chain"]["rpc_endpoints"]), 2)
        self.assertEqual(len(by_id["base"]["rpc_endpoints"]), 2)


class BittensorMappingTests(unittest.TestCase):
    def test_bittensor_substrate_header(self):
        client = FakeClient(post_response=FakeResponse({"jsonrpc":"2.0","result":{"number":"0x12345"}}))
        self.assertEqual(app.rpc_height(client, "substrate", "https://entrypoint-finney.opentensor.ai:443"), 74565)
        self.assertEqual(client.last_post_kwargs["json"]["method"], "chain_getHeader")

    def test_bittensor_exact_net_type_mapping(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        resolved = app.resolve_exchange_network({"currency":"unrelated-token","net_type":"TAO"}, chains)
        self.assertEqual(resolved["chain_id"], "bittensor")


class ArweaveFilecoinStacksAdapterTests(unittest.TestCase):
    def test_arweave_info_height(self):
        client = FakeClient(get_response=FakeResponse({"height": 1700000}))
        self.assertEqual(app.rpc_height(client, "arweave_info", "https://arweave.net"), 1700000)
        self.assertEqual(client.last_get_args[0], "https://arweave.net/info")

    def test_filecoin_chain_head_height(self):
        client = FakeClient(post_response=FakeResponse({"result":{"Height": 4900000, "Cids":[]}}))
        self.assertEqual(app.rpc_height(client, "filecoin_chain_head", "https://api.node.glif.io"), 4900000)
        self.assertEqual(client.last_post_kwargs["json"]["method"], "Filecoin.ChainHead")

    def test_stacks_info_height(self):
        client = FakeClient(get_response=FakeResponse({"stacks_tip_height": 1234567}))
        self.assertEqual(app.rpc_height(client, "stacks_info", "https://api.mainnet.hiro.so"), 1234567)
        self.assertEqual(client.last_get_args[0], "https://api.mainnet.hiro.so/v2/info")

    def test_arweave_filecoin_stacks_exact_network_mappings(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        for net_type, expected in (("AR","arweave"),("FIL","filecoin"),("STX","stacks")):
            resolved = app.resolve_exchange_network({"currency":"unrelated-token","net_type":net_type}, chains)
            self.assertEqual(resolved["chain_id"], expected)


class NeoAndMultiversXAdapterTests(unittest.TestCase):
    def test_neo_getblockcount(self):
        client = FakeClient(post_response=FakeResponse({"jsonrpc":"2.0","result":991991,"id":1}))
        self.assertEqual(app.rpc_height(client, "neo_jsonrpc", "https://neo.example"), 991991)
        self.assertEqual(client.last_post_kwargs["json"]["method"], "getblockcount")

    def test_multiversx_highest_final_nonce(self):
        client = FakeClient(get_response=FakeResponse({"data":{"status":{"erd_highest_final_nonce":187019}}}))
        self.assertEqual(app.rpc_height(client, "multiversx_status", "https://mvx.example/network/status/4294967295"), 187019)
        self.assertEqual(client.last_get_args[0], "https://mvx.example/network/status/4294967295")

    def test_neo_multiversx_exact_net_type_mapping(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        for net_type, expected in (("NEO","neo"),("EGLD","multiversx")):
            resolved = app.resolve_exchange_network({"currency":"unrelated-token","net_type":net_type}, chains)
            self.assertEqual(resolved["chain_id"], expected)


class TerraPhoenixMappingTests(unittest.TestCase):
    def test_terra_tendermint_status_height(self):
        client = FakeClient(get_response=FakeResponse({"result":{"sync_info":{"latest_block_height":"1234567"}}}))
        self.assertEqual(app.rpc_height(client, "tendermint", "https://terra-rpc.publicnode.com"), 1234567)
        self.assertEqual(client.last_get_args[0], "https://terra-rpc.publicnode.com/status")

    def test_terra_exact_luna2_net_type_mapping(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        resolved = app.resolve_exchange_network({"currency":"unrelated-token","net_type":"LUNA2"}, chains)
        self.assertEqual(resolved["chain_id"], "terra_phoenix")


class IotaMainnetAdapterTests(unittest.TestCase):
    def test_iota_latest_checkpoint_sequence_number(self):
        client = FakeClient(post_response=FakeResponse({"jsonrpc":"2.0","result":"229858779","id":1}))
        self.assertEqual(app.rpc_height(client, "iota_checkpoint", "https://api.mainnet.iota.cafe"), 229858779)
        self.assertEqual(client.last_post_kwargs["json"]["method"], "iota_getLatestCheckpointSequenceNumber")

    def test_iota_exact_net_type_mapping(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        resolved = app.resolve_exchange_network({"currency":"unrelated-token","net_type":"IOTA"}, chains)
        self.assertEqual(resolved["chain_id"], "iota_mainnet")


class StarknetAdapterTests(unittest.TestCase):
    def test_starknet_block_number(self):
        client = FakeClient(post_response=FakeResponse({"jsonrpc":"2.0","result":18402266,"id":1}))
        self.assertEqual(app.rpc_height(client, "starknet_block", "https://starknet-rpc.publicnode.com"), 18402266)
        self.assertEqual(client.last_post_kwargs["json"]["method"], "starknet_blockNumber")

    def test_starknet_exact_strk_mapping(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        resolved = app.resolve_exchange_network({"currency":"unrelated-token","net_type":"STRK"}, chains)
        self.assertEqual(resolved["chain_id"], "starknet")


class TonMasterchainAdapterTests(unittest.TestCase):
    def test_ton_masterchain_info_seqno(self):
        client = FakeClient(post_response=FakeResponse({"jsonrpc":"2.0","result":{"last":{"seqno":58392011}},"id":1}))
        self.assertEqual(app.rpc_height(client, "ton_masterchain", "https://toncenter.com/api/v2/jsonRPC"), 58392011)
        self.assertEqual(client.last_post_kwargs["json"]["method"], "getMasterchainInfo")
        self.assertEqual(client.last_post_kwargs["json"]["params"], {})

    def test_ton_exact_net_type_mapping(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        resolved = app.resolve_exchange_network({"currency":"unrelated-token","net_type":"TON"}, chains)
        self.assertEqual(resolved["chain_id"], "ton_mainnet")


class QuarkChainAdapterTests(unittest.TestCase):
    def test_quarkchain_root_height_defaults_to_latest(self):
        client = FakeClient(post_response=FakeResponse({"jsonrpc":"2.0","result":{"height":"0x4b9"},"id":1}))
        self.assertEqual(app.rpc_height(client, "quarkchain_root", "http://fullnode.quarkchain.io:38391"), 1209)
        self.assertEqual(client.last_post_kwargs["json"]["method"], "getRootBlockByHeight")
        self.assertEqual(client.last_post_kwargs["json"]["params"], [])

    def test_quarkchain_root_rejects_missing_height(self):
        client = FakeClient(post_response=FakeResponse({"jsonrpc":"2.0","result":{}}))
        with self.assertRaises(ValueError):
            app.rpc_height(client, "quarkchain_root", "http://fullnode.quarkchain.io:38391")

    def test_qkc_exact_mapping_and_eight_independent_shards(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        # Exchange identifier QKC does not distinguish the root chain from its shards.
        # Keep the exchange asset unresolved rather than silently assigning it to the root.
        root = app.resolve_exchange_network({"currency":"QKC","net_type":"QKC"}, chains)
        self.assertIsNone(root)
        shards = [c for c in chains if c["chain_id"].startswith("qkc_shard_")]
        self.assertEqual(len(shards), 8)
        self.assertEqual({c["rpc_endpoints"][0] for c in shards},
                         {f"https://mainnet-s{i}-ethapi.quarkchain.io" for i in range(8)})
        self.assertTrue(all(c["tickers_affected"] == [] for c in shards))

class ArdorAdapterTests(unittest.TestCase):
    def test_ardor_status_reads_number_of_blocks_as_height(self):
        client = FakeClient(get_response=FakeResponse({"isTestnet":False,"numberOfBlocks":12346}))
        self.assertEqual(app.rpc_height(client, "ardor_status", "https://ardor.jelurida.com"), 12345)
        self.assertEqual(client.last_get_args[0], "https://ardor.jelurida.com/nxt")
        self.assertEqual(client.last_get_kwargs["params"], {"requestType":"getBlockchainStatus"})

    def test_exact_ardor_network_identifier(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        self.assertEqual(app.resolve_exchange_network({"net_type":"ARDR"}, chains)["chain_id"], "ardor")

class CantonLatestRoundAdapterTests(unittest.TestCase):
    def test_canton_latest_data_round(self):
        client = FakeClient(get_response=FakeResponse({"round":987654,"effectiveAt":"2026-12-15T10:00:00Z"}))
        self.assertEqual(app.rpc_height(client, "canton_latest_round", "https://api.cantonnodes.com"), 987654)
        self.assertEqual(client.last_get_args[0], "https://api.cantonnodes.com/v0/round-of-latest-data")

    def test_canton_rejects_missing_round(self):
        client = FakeClient(get_response=FakeResponse({"effectiveAt":"2026-12-15T10:00:00Z"}))
        with self.assertRaises(ValueError):
            app.rpc_height(client, "canton_latest_round", "https://api.cantonnodes.com")

    def test_canton_exact_net_type_mapping(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        self.assertEqual(app.resolve_exchange_network({"currency":"CC","net_type":"CC"}, chains)["chain_id"], "canton")

class PayProtocolBlockHeightTests(unittest.TestCase):
    def test_payprotocol_plain_numeric_blockheight(self):
        client = FakeClient(get_response=FakeResponse(text="75924683"))
        self.assertEqual(app.rpc_height(client, "payprotocol_blockheight", "https://scan.payprotocol.io/blockheight"), 75924683)

    def test_payprotocol_json_blockheight(self):
        client = FakeClient(get_response=FakeResponse({"blockHeight":75924683}))
        self.assertEqual(app.rpc_height(client, "payprotocol_blockheight", "https://scan.payprotocol.io/blockheight"), 75924683)

    def test_payprotocol_rejects_non_numeric_response(self):
        client = FakeClient(get_response=FakeResponse(text="<html>not found</html>"))
        with self.assertRaises(ValueError):
            app.rpc_height(client, "payprotocol_blockheight", "https://scan.payprotocol.io/blockheight")

    def test_payprotocol_exact_bithumb_network_mapping(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        self.assertEqual(app.resolve_exchange_network({"currency":"PCI","net_type":"PCI"}, chains)["chain_id"], "payprotocol")

class SequencedClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
    def post(self, *args, **kwargs):
        self.calls.append({"url": args[0], **kwargs})
        return self.responses.pop(0)

class LuniverseAdapterTests(unittest.TestCase):
    def test_luniverse_verifies_chain_id_256_then_reads_height(self):
        client = SequencedClient([FakeResponse({"result":"0x100"}), FakeResponse({"result":"0x1234"})])
        self.assertEqual(app.rpc_height(client, "luniverse_evm", "https://luniverse-mainnet.luniverse.io/test-env"), 4660)
        self.assertEqual(client.calls[0]["json"]["method"], "eth_chainId")
        self.assertEqual(client.calls[1]["json"]["method"], "eth_blockNumber")

    def test_luniverse_rejects_wrong_chain_id(self):
        client = SequencedClient([FakeResponse({"result":"0x1"})])
        with self.assertRaises(ValueError):
            app.rpc_height(client, "luniverse_evm", "https://luniverse-mainnet.luniverse.io/test-env")

    def test_luniverse_exact_bithumb_network_mapping(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        self.assertEqual(app.resolve_exchange_network({"currency":"LUK","net_type":"LUK"}, chains)["chain_id"], "luniverse")


class PublicEvmFallbackConfigTests(unittest.TestCase):
    def test_zero_g_has_publicnode_fallback(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        zero_g = next(chain for chain in chains if chain["chain_id"] == "zero_g")
        self.assertIn("https://evmrpc.0g.ai", zero_g["rpc_endpoints"])
        self.assertIn("https://0g-rpc.publicnode.com", zero_g["rpc_endpoints"])
        self.assertEqual(len(zero_g["rpc_endpoints"]), len(set(zero_g["rpc_endpoints"])))

    def test_metal_l2_has_official_rpc_fallback(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        metal_l2 = next(chain for chain in chains if chain["chain_id"] == "metal_l2")
        self.assertIn("https://metall2.drpc.org", metal_l2["rpc_endpoints"])
        self.assertIn("https://rpc.metall2.com", metal_l2["rpc_endpoints"])
        self.assertEqual(len(metal_l2["rpc_endpoints"]), len(set(metal_l2["rpc_endpoints"])))


class StartupTimestampFreshestProviderTests(unittest.TestCase):
    class SequenceGetClient:
        def __init__(self, responses):
            self.responses = list(responses)
            self.calls = []
        def get(self, *args, **kwargs):
            self.calls.append((args, kwargs))
            return self.responses.pop(0)

    def test_esplora_uses_freshest_tip_timestamp_not_first_provider(self):
        client = self.SequenceGetClient([
            FakeResponse(text="stale-hash"),
            FakeResponse({"timestamp": 1765900000}),
            FakeResponse(text="fresh-hash"),
            FakeResponse({"timestamp": 1765900600}),
        ])
        chain = {
            "rpc_type": "bitcoin_esplora",
            "rpc_endpoints": ["https://stale.example", "https://fresh.example"],
        }
        self.assertEqual(app.rpc_latest_block_timestamp(client, chain, 1), 1765900600)
        self.assertEqual(len(client.calls), 4)

    def test_tendermint_uses_freshest_timestamp_across_rpc_providers(self):
        client = self.SequenceGetClient([
            FakeResponse({"result":{"block":{"header":{"time":"2026-12-16T10:00:00Z"}}}}),
            FakeResponse({"result":{"block":{"header":{"time":"2026-12-16T10:02:00Z"}}}}),
        ])
        chain = {
            "rpc_type": "tendermint",
            "rpc_endpoints": ["https://one.example", "https://two.example"],
        }
        timestamp = app.rpc_latest_block_timestamp(client, chain, 123)
        self.assertEqual(timestamp, app.parse_block_timestamp("2026-12-16T10:02:00Z"))


class RpcAgreementConfidenceTests(unittest.TestCase):
    def test_multiple_endpoints_do_not_claim_independent_operators_by_default(self):
        self.assertEqual(
            app.rpc_agreement_confidence(2, 2),
            "복수 RPC 응답 과반 높이 일치 · 운영자 독립성 미검증",
        )

    def test_independent_operator_wording_requires_explicit_verification(self):
        self.assertEqual(
            app.rpc_agreement_confidence(2, 2, provider_independence_verified=True),
            "독립 운영자 RPC 과반 높이 일치",
        )

    def test_single_rpc_is_not_described_as_chain_wide_confirmation(self):
        self.assertEqual(
            app.rpc_agreement_confidence(1, 1),
            "단일 RPC만 응답 · 체인 중단 미확정, 공급자 장애 가능성 있음",
        )



class WorldChainRpcCandidateTests(unittest.TestCase):
    def test_worldchain_candidates_are_diagnostic_only_and_require_chain_id_480(self):
        from live_rpc_smoke import worldchain_rpc_candidates
        candidates = worldchain_rpc_candidates()
        self.assertEqual({c["provider"] for c in candidates}, {"thirdweb", "dRPC", "Tenderly"})
        self.assertTrue(all(c["expected_chain_id"] == 480 for c in candidates))
        self.assertTrue(all(c["configured_for_monitoring"] is False for c in candidates))
        self.assertTrue(all(c["production_quorum"] is False for c in candidates))
        self.assertTrue(all(c["rpc_type"] == "evm" for c in candidates))

    def test_worldchain_candidate_is_in_repeated_progression_targets(self):
        from live_rpc_smoke import is_progression_target
        self.assertTrue(is_progression_target("worldchain_thirdweb_candidate"))

 
class WorldChainRpcConfigTests(unittest.TestCase):
    def test_worldchain_uses_two_progression_verified_rpc_providers(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        world = next(chain for chain in chains if chain["chain_id"] == "world_chain")
        self.assertEqual(world["expected_chain_id"], 480)
        self.assertEqual(world["rpc_endpoints"], [
            "https://480.rpc.thirdweb.com",
            "https://worldchain.drpc.org",
        ])

    def test_evm_expected_chain_id_is_checked_before_block_height(self):
        class SequencedClient:
            def __init__(self, responses):
                self.responses = list(responses)
                self.methods = []
            def post(self, url, **kwargs):
                self.methods.append(kwargs["json"]["method"])
                return self.responses.pop(0)
        client = SequencedClient([
            FakeResponse({"result": "0x1e0"}),
            FakeResponse({"result": "0x123"}),
        ])
        self.assertEqual(app.rpc_height(client, "evm", "https://worldchain.example",
                                        expected_chain_id=480), 291)
        self.assertEqual(client.methods, ["eth_chainId", "eth_blockNumber"])

    def test_evm_rejects_wrong_expected_chain_id(self):
        class SequencedClient:
            def __init__(self):
                self.calls = 0
            def post(self, url, **kwargs):
                self.calls += 1
                return FakeResponse({"result": "0x1"})
        client = SequencedClient()
        with self.assertRaisesRegex(ValueError, "chain ID mismatch"):
            app.rpc_height(client, "evm", "https://wrong-chain.example",
                           expected_chain_id=480)
        self.assertEqual(client.calls, 1)


class MajorEvmChainIdentityConfigTests(unittest.TestCase):
    def test_major_evm_networks_have_expected_chain_id_preflight(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        expected = {
            "ethereum": 1,
            "polygon": 137,
            "arbitrum": 42161,
            "optimism": 10,
            "avalanche": 43114,
            "celo": 42220,
            "bnb_smart_chain": 56,
            "base": 8453,
            "kaia": 8217,
            "linea": 59144,
            "scroll": 534352,
            "zksync_era": 324,
        }
        by_id = {chain["chain_id"]: chain for chain in chains}
        for chain_id, expected_chain_id in expected.items():
            with self.subTest(chain_id=chain_id):
                self.assertEqual(by_id[chain_id]["expected_chain_id"], expected_chain_id)
                self.assertEqual(by_id[chain_id]["rpc_type"], "evm")


class ExplorerTipTimestampTests(unittest.TestCase):
    def test_explorer_getblockcount_seeds_timer_from_tip_block_time(self):
        class ExplorerClient:
            def __init__(self):
                self.calls = []
            def get(self, url, **kwargs):
                self.calls.append((url, kwargs))
                if "kissmyhash" in url:
                    return FakeResponse(text="1797492703")
                return FakeResponse(text="1797492715")

        client = ExplorerClient()
        chain = {
            "rpc_type": "explorer_getblockcount",
            "rpc_endpoints": [
                "https://api.kissmyhash.com/api/v1/explorer/compat/dgb",
                "https://chainz.cryptoid.info/dgb/api.dws",
            ],
        }
        timestamp = app.rpc_latest_block_timestamp(client, chain, 24750975)
        self.assertEqual(timestamp, 1797492715)
        self.assertEqual(client.calls[0][1]["params"], {
            "q": "getblocktime", "a": "24750975"
        })
        self.assertEqual(client.calls[1][1]["params"], {
            "q": "getblocktime", "height": "24750975"
        })

    def test_explorer_tip_timestamp_rejects_non_numeric_response(self):
        class ExplorerClient:
            def get(self, url, **kwargs):
                return FakeResponse(text="<html>rate limited</html>")

        chain = {
            "rpc_type": "explorer_getblockcount",
            "rpc_endpoints": ["https://api.kissmyhash.com/api/v1/explorer/compat/dgb"],
        }
        self.assertIsNone(app.rpc_latest_block_timestamp(ExplorerClient(), chain, 100))


    def test_bsv_chain_info_tip_timestamp_reads_block_by_height(self):
        class ExplorerClient:
            def __init__(self):
                self.calls = []
            def get(self, url, **kwargs):
                self.calls.append(url)
                return FakeResponse({"height": 980700, "time": 1797772390})

        client = ExplorerClient()
        timestamp = app.rpc_latest_block_timestamp(
            client,
            {
                "rpc_type": "bsv_chain_info",
                "rpc_endpoints": ["https://node.kallubi-bsv-explorer.de/v1/bsv/main"],
            },
            980700,
        )
        self.assertEqual(timestamp, 1797772390)
        self.assertEqual(
            client.calls,
            ["https://node.kallubi-bsv-explorer.de/v1/bsv/main/block/height/980700"],
        )


class BithumbCurrentListingFilterTests(unittest.TestCase):
    def test_bithumb_mapping_ignores_delisted_assets_and_clears_stale_sets(self):
        chains = [{
            "chain_id": "ethereum",
            "ticker": "ETH",
            "network_aliases": ["ETH", "Ethereum"],
        }]
        payload = {
            "status": "0000",
            "data": {
                "LIVE": [{"net_type": "ETH"}],
                "DELISTED": [{"net_type": "ETH"}],
            },
        }
        summary = app.apply_bithumb_asset_networks(payload, chains, {"LIVE"})
        self.assertEqual(summary["asset_count"], 1)
        self.assertEqual(summary["mapped_pair_count"], 1)
        self.assertEqual(summary["unmapped_pair_count"], 0)
        self.assertEqual(chains[0]["bithumb_assets"], {"LIVE"})

    def test_bithumb_mapping_fails_closed_when_market_list_is_empty(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH"}]
        payload = {"status": "0000", "data": {"LIVE": [{"net_type": "ETH"}]}}
        with self.assertRaisesRegex(ValueError, "현재 거래지원"):
            app.apply_bithumb_asset_networks(payload, chains, set())

    def test_bithumb_mapping_removes_assets_missing_from_new_snapshot(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH"}]
        chains[0]["bithumb_assets"] = {"OLD"}
        payload = {"status": "0000", "data": {"NEW": [{"net_type": "ETH"}]}}
        app.apply_bithumb_asset_networks(payload, chains, {"NEW"})
        self.assertEqual(chains[0]["bithumb_assets"], {"NEW"})


class SiaDiagnosticCandidateTests(unittest.TestCase):
    def test_official_sia_candidate_is_read_only_and_not_production_quorum(self):
        import live_rpc_smoke
        candidate, = live_rpc_smoke.sia_rpc_candidates()
        self.assertEqual(candidate["rpc_type"], "sia_explored_api")
        self.assertEqual(candidate["rpc_endpoints"], ["https://api.sia.tech/explored"])
        self.assertFalse(candidate["configured_for_monitoring"])
        self.assertFalse(candidate["production_quorum"])
        self.assertTrue(live_rpc_smoke.is_progression_target(candidate["chain_id"]))
        self.assertIn(candidate, live_rpc_smoke.select_progression_targets([], [candidate]))

class SiaHubDiagnosticCandidateTests(unittest.TestCase):
    def test_siahub_candidate_is_read_only_and_not_production_quorum(self):
        import live_rpc_smoke
        candidate, = live_rpc_smoke.sia_hub_rpc_candidates()
        self.assertEqual(candidate["rpc_type"], "sia_hub_consensus")
        self.assertEqual(candidate["rpc_endpoints"], ["https://explorer.siahub.info"])
        self.assertFalse(candidate["configured_for_monitoring"])
        self.assertFalse(candidate["production_quorum"])
        self.assertTrue(live_rpc_smoke.is_progression_target(candidate["chain_id"]))


class LiveRpcProgressionDiagnosticDetailTests(unittest.TestCase):
    def test_progression_summary_retains_recent_endpoint_failure_reasons(self):
        import live_rpc_smoke
        samples = [
            {
                "sample_number": 1,
                "sampled_at_utc": "2026-12-21T00:00:00+00:00",
                "endpoints": [{
                    "endpoint": "https://api.sia.tech/explored",
                    "ok": False, "skipped": False, "error": "HTTPStatusError: 404 Not Found",
                }],
            },
            {
                "sample_number": 2,
                "sampled_at_utc": "2026-12-21T00:05:00+00:00",
                "endpoints": [{
                    "endpoint": "https://api.sia.tech/explored",
                    "ok": False, "skipped": False, "error": "ReadTimeout: timed out",
                }],
            },
        ]
        summary = live_rpc_smoke.summarize_progression_samples(samples)
        endpoint, = summary["endpoints"].values()
        self.assertEqual(endpoint["rpc_failures"], 2)
        self.assertEqual(endpoint["last_errors"], [
            "HTTPStatusError: 404 Not Found",
            "ReadTimeout: timed out",
        ])

class UpbitProbeJsonSerializationTests(unittest.TestCase):
    def test_set_values_are_serializable_in_console_report(self):
        import json
        payload = {"mapped_assets": {"BTC", "ETH"}}
        encoded = json.dumps(
            payload, default=lambda value: sorted(value, key=repr) if isinstance(value, set) else str(value)
        )
        self.assertEqual(json.loads(encoded), {"mapped_assets": ["BTC", "ETH"]})

