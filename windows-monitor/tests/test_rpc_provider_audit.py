import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import (
    halt_confirmation_verified,
    rpc_endpoint_provider_identity,
    rpc_provider_audit,
)


class RpcProviderAuditTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
