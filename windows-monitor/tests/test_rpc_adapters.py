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


class RpcAdapterTests(unittest.TestCase):
    def test_vechain_rest_reads_best_block_height(self):
        client = FakeClient(get_response=FakeResponse({"number": "0x1234"}))
        self.assertEqual(app.rpc_height(client, "vechain_rest", "https://mainnet.vechain.org"), 4660)
        self.assertEqual(client.last_get_args[0], "https://mainnet.vechain.org/blocks/best")

    def test_wax_get_info_height(self):
        client = FakeClient(get_response=FakeResponse({"head_block_num": 467332426}))
        self.assertEqual(app.rpc_height(client, "wax_get_info", "https://wax.example"), 467332426)
        self.assertEqual(client.last_get_args[0], "https://wax.example/v1/chain/get_info")

    def test_expected_terminal_state_for_zilliqa(self):
        chain = {"chain_id":"zilliqa","terminal_height":42940800}
        self.assertFalse(app.is_expected_terminal_state(chain, 42940799))
        self.assertTrue(app.is_expected_terminal_state(chain, 42940800))
        self.assertTrue(app.is_expected_terminal_state(chain, 42940801))
        self.assertFalse(app.is_expected_terminal_state({"chain_id":"ethereum"}, 999999999))

    def test_zilliqa_evm_block_height(self):
        client = FakeClient(post_response=FakeResponse({"result":"0x1234"}))
        self.assertEqual(app.rpc_height(client, "evm", "https://api.zilliqa.com"), 4660)
        self.assertEqual(client.last_post_kwargs["json"]["method"], "eth_blockNumber")

    def test_zilliqa_net_type_is_exact(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        resolved = app.resolve_exchange_network({"currency":"unrelated-token","net_type":"ZIL"}, chains)
        self.assertEqual(resolved["chain_id"], "zilliqa")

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

    def test_bitcoin_esplora_tip(self):
        client = FakeClient(get_response=FakeResponse(text="900000"))
        self.assertEqual(app.rpc_height(client, "bitcoin_esplora", "https://explorer.example/"), 900000)

    def test_tendermint_status(self):
        payload = {"result": {"sync_info": {"latest_block_height": "12345"}}}
        self.assertEqual(app.rpc_height(FakeClient(get_response=FakeResponse(payload)), "tendermint", "https://rpc.example"), 12345)

    def test_solana_finalized_slot(self):
        client = FakeClient(post_response=FakeResponse({"result": 300}))
        self.assertEqual(app.rpc_height(client, "solana", "https://rpc.example"), 300)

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



class ExchangeStatusWarningTests(unittest.TestCase):
    def test_paused_wallet_is_warning(self):
        self.assertTrue(app.is_exchange_status_warning({"wallet_state":"paused","block_state":"normal"}))

    def test_withdraw_only_is_warning(self):
        self.assertTrue(app.is_exchange_status_warning({"wallet_state":"withdraw_only","block_state":"normal"}))

    def test_deposit_only_is_warning(self):
        self.assertTrue(app.is_exchange_status_warning({"wallet_state":"deposit_only","block_state":"normal"}))

    def test_unsupported_wallet_is_warning(self):
        self.assertTrue(app.is_exchange_status_warning({"wallet_state":"unsupported"}))

    def test_delayed_or_inactive_block_is_warning(self):
        self.assertTrue(app.is_exchange_status_warning({"wallet_state":"working","block_state":"delayed"}))
        self.assertTrue(app.is_exchange_status_warning({"wallet_state":"working","block_state":"inactive"}))

    def test_normal_status_is_not_warning(self):
        self.assertFalse(app.is_exchange_status_warning({"wallet_state":"working","block_state":"normal"}))

    def test_missing_status_is_not_misclassified_as_warning(self):
        self.assertFalse(app.is_exchange_status_warning({"wallet_state":None,"block_state":None}))


class ExchangeNetworkResolutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        cls.chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]

    def test_resolves_by_explicit_net_type(self):
        result = app.resolve_exchange_network({
            "currency": "USDT", "net_type": "ETH", "network_name": "Ethereum"
        }, self.chains)
        self.assertEqual(result["chain_id"], "ethereum")

    def test_resolves_shentu_by_exact_bithumb_net_type(self):
        result = app.resolve_exchange_network({
            "currency": "CTK", "net_type": "CTK", "network_name": "Shentu"
        }, self.chains)
        self.assertEqual(result["chain_id"], "shentu")

    def test_does_not_resolve_from_display_name_when_net_type_is_unknown(self):
        result = app.resolve_exchange_network({
            "currency": "USDT", "net_type": "EXCHANGE_ALIAS_2026",
            "network_name": "Avalanche C-Chain"
        }, self.chains)
        self.assertIsNone(result)

    def test_does_not_guess_chain_from_asset_ticker(self):
        result = app.resolve_exchange_network({
            "currency": "USDT", "net_type": "UNKNOWN", "network_name": "Unknown Network"
        }, self.chains)
        self.assertIsNone(result)

    def test_does_not_resolve_unknown_net_type_from_ticker_even_if_ticker_is_chain_coin(self):
        result = app.resolve_exchange_network({
            "currency": "ETH", "net_type": "UNMAPPED", "network_name": "Unmapped Network"
        }, self.chains)
        self.assertIsNone(result)


class BithumbPublicMultichainStatusTests(unittest.TestCase):
    def test_parses_public_network_catalog(self):
        catalog = app.parse_bithumb_public_network_catalog({
            "status": "0000",
            "data": [
                {"net_type": "ETH", "net_name": "Ethereum"},
                {"net_type": "ARB_ETH", "net_name": "Arbitrum One"},
                None,
            ],
        })
        self.assertEqual(catalog["ETH"], "Ethereum")
        self.assertEqual(catalog["ARB_ETH"], "Arbitrum One")

    def test_rejects_invalid_network_catalog(self):
        with self.assertRaises(ValueError):
            app.parse_bithumb_public_network_catalog({"status": "5600", "data": []})

    def test_parses_live_public_multichain_response(self):
        entries = app.parse_bithumb_public_multichain_status({
            "status": "0000",
            "data": [
                {"currency": "BTC", "net_type": "BTC", "deposit_status": 1, "withdrawal_status": 1},
                {"currency": "ETH", "net_type": "ARB_ETH", "deposit_status": 1, "withdrawal_status": 0},
                {"currency": "USDT", "net_type": "TRX", "deposit_status": 0, "withdrawal_status": 1},
                {"currency": "XRP", "net_type": "XRP", "deposit_status": 0, "withdrawal_status": 0},
            ],
        }, {"ARB_ETH": "Arbitrum One"})
        self.assertEqual(len(entries), 4)
        self.assertEqual(entries[0]["wallet_state"], "working")
        self.assertEqual(entries[1]["wallet_state"], "deposit_only")
        self.assertEqual(entries[2]["wallet_state"], "withdraw_only")
        self.assertEqual(entries[3]["wallet_state"], "paused")
        self.assertEqual(entries[1]["net_type"], "ARB_ETH")
        self.assertEqual(entries[1]["network_name"], "Arbitrum One")

    def test_deduplicates_currency_and_network_pair(self):
        entries = app.parse_bithumb_public_multichain_status({
            "status": "0000",
            "data": [
                {"currency": "ETH", "net_type": "ETH", "deposit_status": 1, "withdrawal_status": 1},
                {"currency": "eth", "net_type": "ETH", "deposit_status": 1, "withdrawal_status": 1},
            ],
        })
        self.assertEqual(len(entries), 1)

    def test_skips_malformed_rows_and_keeps_unknown_flags_unknown(self):
        entries = app.parse_bithumb_public_multichain_status({
            "status": "0000",
            "data": [
                None, "bad",
                {"currency": "ETH", "net_type": "ETH", "deposit_status": "x", "withdrawal_status": 1},
            ],
        })
        self.assertEqual(len(entries), 1)
        self.assertIsNone(entries[0]["wallet_state"])
        self.assertIsNone(entries[0]["deposit_status"])

    def test_rejects_unexpected_api_status_or_shape(self):
        with self.assertRaises(ValueError):
            app.parse_bithumb_public_multichain_status({"status": "5600", "data": []})
        with self.assertRaises(ValueError):
            app.parse_bithumb_public_multichain_status({"status": "0000", "data": {}})


class UpbitWalletStatusTests(unittest.TestCase):
    def test_missing_upbit_credentials_are_reported_once_without_stopping_monitoring(self):
        events = __import__("queue").Queue()
        stop = __import__("threading").Event()
        monitor = app.Monitor(events, stop)
        with __import__("unittest.mock", fromlist=["patch"]).patch.object(
            app.keyring, "get_password", return_value=None
        ):
            monitor.sync_upbit_wallet_status()
            monitor.sync_upbit_wallet_status()
        kind, chain, detail = events.get_nowait()
        self.assertEqual(kind, "info")
        self.assertIsNone(chain)
        self.assertIn("업비트 전체 입출금 네트워크 대조", detail)
        self.assertTrue(events.empty())
        monitor.client.close()

    def test_upbit_jwt_uses_hs512_and_nonce(self):
        token = app.create_upbit_token("access", "secret")
        header = app.jwt.get_unverified_header(token)
        payload = app.jwt.decode(token, options={"verify_signature": False})
        self.assertEqual(header["alg"], "HS512")
        self.assertEqual(payload["access_key"], "access")
        self.assertTrue(payload["nonce"])

    def test_wallet_status_parser_keeps_network_and_block_fields(self):
        payload = [{
            "currency": "ETH", "net_type": "ETH", "network_name": "Ethereum",
            "wallet_state": "working", "block_state": "normal",
            "block_height": 123456, "block_updated_at": "2026-12-14T00:00:00Z",
            "block_elapsed_minutes": 1,
        }]
        result = app.parse_upbit_wallet_status(payload)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["currency"], "ETH")
        self.assertEqual(result[0]["net_type"], "ETH")
        self.assertEqual(result[0]["block_height"], 123456)
        self.assertEqual(result[0]["block_state"], "normal")

    def test_wallet_status_parser_rejects_unexpected_shape(self):
        with self.assertRaises(ValueError):
            app.parse_upbit_wallet_status({"error": "bad response"})

    def test_official_upbit_network_examples_resolve_to_exact_chains(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        expected = {
            "BTC": "bitcoin",
            "ETH": "ethereum",
            "XRP": "xrpl",
            "TRX": "tron",
            "SOL": "solana",
        }
        for net_type, chain_id in expected.items():
            with self.subTest(net_type=net_type):
                result = app.resolve_exchange_network({
                    "currency": "USDT",
                    "net_type": net_type,
                    "network_name": "display text is not an identifier",
                }, chains)
                self.assertIsNotNone(result)
                self.assertEqual(result["chain_id"], chain_id)

    def test_upbit_unknown_net_type_is_not_resolved_from_network_name_or_currency(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        result = app.resolve_exchange_network({
            "currency": "ETH",
            "net_type": "FUTURE_NET_2027",
            "network_name": "Ethereum",
        }, chains)
        self.assertIsNone(result)

    def test_upbit_coverage_counts_unique_currency_network_pairs(self):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        entries = [
            {"currency": "USDT", "net_type": "ETH", "network_name": "Ethereum"},
            {"currency": "USDT", "net_type": "ETH", "network_name": "Ethereum"},
            {"currency": "USDT", "net_type": "TRX", "network_name": "Tron"},
            {"currency": "ABC", "net_type": "FUTURE_NET", "network_name": "Known-looking label"},
        ]
        result = app.summarize_wallet_network_coverage(entries, chains)
        self.assertEqual(result["total"], 3)
        self.assertEqual({item["chain_id"] for item in result["mapped"]}, {"ethereum", "tron"})
        self.assertEqual(len(result["unmapped"]), 1)
        self.assertEqual(result["unmapped"][0]["net_type"], "FUTURE_NET")


class ExchangeNetworkResolutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        cls.chains = __import__("json").loads(config_path.read_text(encoding="utf-8"))["chains"]

    def test_network_type_maps_ethereum_without_using_asset_ticker(self):
        resolved = app.resolve_exchange_network(
            {"currency": "USDT", "net_type": "ETH", "network_name": "Ethereum"},
            self.chains,
        )
        self.assertEqual(resolved["chain_id"], "ethereum")

    def test_network_name_maps_xrp_ledger(self):
        resolved = app.resolve_exchange_network(
            {"currency": "USDT", "net_type": "XRP", "network_name": "XRP Ledger"},
            self.chains,
        )
        self.assertEqual(resolved["chain_id"], "xrpl")

    def test_explicit_cronos_network_identifier_maps_to_cronos_pos(self):
        resolved = app.resolve_exchange_network(
            {"currency": "USDT", "net_type": "CRONOS", "network_name": "Cronos"},
            self.chains,
        )
        self.assertEqual(resolved["chain_id"], "cronos_pos")

    def test_unknown_network_is_not_guessed_from_currency_ticker(self):
        resolved = app.resolve_exchange_network(
            {"currency": "CRO", "net_type": "UNKNOWN-NET", "network_name": "Unknown"},
            self.chains,
        )
        self.assertIsNone(resolved)

    def test_unconfigured_network_is_not_mapped(self):
        resolved = app.resolve_exchange_network(
            {"currency": "XYZ", "net_type": "XYZCHAIN", "network_name": "XYZ Chain"},
            self.chains,
        )
        self.assertIsNone(resolved)


class RpcConsensusTests(unittest.TestCase):
    def test_two_matching_rpc_heights_form_agreement(self):
        self.assertEqual(app.rpc_consensus([100, 100]), (100, 2))

    def test_large_rpc_height_disagreement_does_not_form_quorum(self):
        self.assertEqual(app.rpc_consensus([100, 105]), (105, 1))

    def test_three_endpoints_use_majority_height(self):
        self.assertEqual(app.rpc_consensus([100, 101, 100]), (100, 3))

    def test_empty_rpc_result_has_no_height(self):
        self.assertEqual(app.rpc_consensus([]), (None, 0))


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
                     "tron", "xrpl", "near", "stellar_horizon", "stellar_soroban", "hedera_mirror", "vechain_rest", "dogecoin_jsonrpc", "dogecoin_blockcypher", "bch_bitcore", "bch_biggestfan", "bch_blockchair", "qtum_info", "wax_get_info", "steem_dynamic_properties", "waves_height", "iost_chain_info", "aelf_block_height", "ckb_tip", "hive_dynamic_properties", "ontology", "neo_jsonrpc", "multiversx_status", "arweave_info", "filecoin_chain_head", "stacks_info", "iota_checkpoint", "starknet_block", "ton_masterchain", "antelope_info", "bitcoin_jsonrpc", "casper_jsonrpc", "mina_graphql", "ark_public_api", "ardor_status", "sia_explorer_tip", "icp_subnet_blocks", "canton_latest_round", "payprotocol_blockheight", "luniverse_evm"}
        self.assertTrue(all(chain["rpc_type"] in supported for chain in chains))
        self.assertTrue(all(chain.get("rpc_endpoints") for chain in chains))
        self.assertTrue(all(float(chain.get("stall_multiplier", 0)) > 0 for chain in chains))
        self.assertTrue(all(float(chain.get("minimum_stall_seconds", 0)) >= 60 for chain in chains))


class AlertAndThresholdTests(unittest.TestCase):
    def test_chain_threshold_uses_configured_multiplier_and_floor(self):
        def threshold(avg, multiplier=3, floor=60):
            return max(float(avg) * float(multiplier), float(floor))
        self.assertEqual(threshold(1), 60)
        self.assertEqual(threshold(6.5), 60)
        self.assertEqual(threshold(30), 90)
        self.assertEqual(threshold(600), 1800)

    def test_repeated_halt_does_not_create_duplicate_popup_logic(self):
        source=(Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")
        self.assertIn("def show_halt_window", source)
        self.assertIn("def close_halt_window", source)
        self.assertIn("self.show_halt_window(c,detail)", source)
        self.assertIn("self.close_halt_window(c[\"chain_id\"])", source)



class ExchangeMarketParsingTests(unittest.TestCase):
    def test_crypto_quote_pair_extracts_both_assets(self):
        class PairClient:
            def __init__(self):
                self.calls = 0
            def get(self, *args, **kwargs):
                self.calls += 1
                if self.calls == 1:
                    return FakeResponse([{"market":"BTC-ETH","korean_name":"이더리움","english_name":"Ethereum"}])
                return FakeResponse([{"market":"KRW-ETH","korean_name":"이더리움","english_name":"Ethereum"}])
        markets = app.load_exchange_markets(PairClient())
        upbit = {m["ticker"] for m in markets if m["exchange"] == "업비트"}
        bithumb = {m["ticker"] for m in markets if m["exchange"] == "빗썸"}
        self.assertEqual(upbit, {"BTC","ETH"})
        self.assertEqual(bithumb, {"ETH"})

    def test_fiat_quote_is_not_counted_as_coin(self):
        class PairClient:
            def get(self, *args, **kwargs):
                return FakeResponse([{"market":"KRW-ABC","korean_name":"테스트","english_name":"Test"}])
        markets = app.load_exchange_markets(PairClient())
        self.assertEqual({m["ticker"] for m in markets}, {"ABC"})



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


class ExchangeWalletStatusParsingTests(unittest.TestCase):
    def test_upbit_wallet_status_uses_official_network_identifier(self):
        entries = app.parse_upbit_wallet_status([{
            "currency": "USDT", "net_type": "TRX", "network_name": "Tron",
            "wallet_state": "working", "block_state": "normal",
            "block_height": 123, "block_elapsed_minutes": 2,
        }])
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["currency"], "USDT")
        self.assertEqual(entries[0]["net_type"], "TRX")
        self.assertEqual(entries[0]["block_elapsed_minutes"], 2)

    def test_exchange_mapping_does_not_guess_from_display_name(self):
        chains = json.loads((Path(__file__).resolve().parents[1] / "chains.json").read_text(encoding="utf-8"))["chains"]
        resolved = app.resolve_exchange_network(
            {"currency": "USDT", "net_type": "NOT_A_CHAIN", "network_name": "Ethereum"}, chains
        )
        self.assertIsNone(resolved)


class WalletNetworkCoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        cls.chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]

    def test_coverage_maps_explicit_network_and_keeps_unknown_unmapped(self):
        entries = [
            {"currency": "USDT", "net_type": "ETH"},
            {"currency": "USDT", "net_type": "TRX"},
            {"currency": "XYZ", "net_type": "UNKNOWN"},
        ]
        result = app.summarize_wallet_network_coverage(entries, self.chains)
        self.assertEqual(result["total"], 3)
        self.assertEqual({x["chain_id"] for x in result["mapped"]},
                         {"ethereum", "tron"})
        self.assertEqual(len(result["unmapped"]), 1)
        self.assertEqual(result["unmapped"][0]["currency"], "XYZ")

    def test_coverage_deduplicates_currency_and_network_pair(self):
        entries = [
            {"currency": "USDT", "net_type": "ETH"},
            {"currency": "usdt", "net_type": "ETH"},
        ]
        result = app.summarize_wallet_network_coverage(entries, self.chains)
        self.assertEqual(result["total"], 1)
        self.assertEqual(len(result["mapped"]), 1)

    def test_coverage_never_guesses_from_currency_ticker(self):
        result = app.summarize_wallet_network_coverage(
            [{"currency": "ETH", "net_type": "UNRECOGNIZED"}], self.chains
        )
        self.assertEqual(result["mapped"], [])
        self.assertEqual(len(result["unmapped"]), 1)

    def test_malformed_non_dict_wallet_rows_are_skipped(self):
        upbit = app.parse_upbit_wallet_status([None, "bad", {
            "currency": "ETH", "net_type": "ETH"
        }])
        bithumb = app.parse_bithumb_public_multichain_status({
            "status": "0000", "data": [None, "bad", {
                "currency": "ETH", "net_type": "ETH",
                "deposit_status": 1, "withdrawal_status": 1
            }]
        })
        self.assertEqual(len(upbit), 1)
        self.assertEqual(len(bithumb), 1)

    def test_bithumb_all_non_normal_states_are_warnings(self):
        self.assertTrue(app.is_exchange_status_warning({
            "wallet_state": "deposit_only", "block_state": "normal"
        }))
        self.assertTrue(app.is_exchange_status_warning({
            "wallet_state": "working", "block_state": "delayed"
        }))


class ExchangeRpcHeightComparisonTests(unittest.TestCase):
    def test_flags_stale_upbit_height_only_after_five_minutes_and_rpc_quorum(self):
        item = {"block_height": 1000, "block_elapsed_minutes": 6}
        tip = {"height": 1008, "agreeing": 2, "observed_at": time.monotonic()}
        result = app.compare_exchange_rpc_height(item, tip)
        self.assertIn("갱신 지연 후보", result)
        self.assertIn("체인 중단 판정 아님", result)

    def test_does_not_flag_small_exchange_delay(self):
        self.assertIsNone(app.compare_exchange_rpc_height(
            {"block_height": 1000, "block_elapsed_minutes": 4},
            {"height": 1008, "agreeing": 2, "observed_at": time.monotonic()}
        ))

    def test_does_not_flag_without_two_provider_consensus(self):
        self.assertIsNone(app.compare_exchange_rpc_height(
            {"block_height": 1000, "block_elapsed_minutes": 20},
            {"height": 1008, "agreeing": 1, "observed_at": time.monotonic()}
        ))

    def test_does_not_flag_when_exchange_height_is_ahead(self):
        self.assertIsNone(app.compare_exchange_rpc_height(
            {"block_height": 1010, "block_elapsed_minutes": 20},
            {"height": 1008, "agreeing": 2, "observed_at": time.monotonic()}
        ))

    def test_missing_exchange_height_or_elapsed_time_is_informational(self):
        self.assertIsNone(app.compare_exchange_rpc_height(
            {"block_height": None, "block_elapsed_minutes": 20},
            {"height": 1008, "agreeing": 2, "observed_at": time.monotonic()}
        ))
        self.assertIsNone(app.compare_exchange_rpc_height(
            {"block_height": 1000, "block_elapsed_minutes": None},
            {"height": 1008, "agreeing": 2, "observed_at": time.monotonic()}
        ))


    def test_does_not_use_stale_rpc_quorum_observation(self):
        self.assertIsNone(app.compare_exchange_rpc_height(
            {"block_height": 1000, "block_elapsed_minutes": 20},
            {"height": 1008, "agreeing": 2, "observed_at": time.monotonic() - 180}
        ))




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
        root = app.resolve_exchange_network({"currency":"QKC","net_type":"QKC"}, chains)
        self.assertEqual(root["chain_id"], "qkc_root")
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
