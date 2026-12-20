import unittest

from live_rpc_smoke import select_probe_chains


class ProbeScopeTests(unittest.TestCase):
    def setUp(self):
        self.chains = [
            {"chain_id": "ethereum"},
            {"chain_id": "ecash"},
            {"chain_id": "initia", "official_incident": {"status": "active"}},
            {"chain_id": "qkc_root"},
            {"chain_id": "qkc_shard_0"},
            {"chain_id": "bitcoin"},
        ]

    def test_full_mode_overrides_github_actions_and_targeted_flag(self):
        selected, scope = select_probe_chains(
            self.chains, audit_mode="full", targeted_only=True, github_actions=True
        )
        self.assertEqual(scope, "full_catalogue_without_active_official_incidents")
        self.assertEqual([c["chain_id"] for c in selected], ["ethereum", "ecash", "qkc_root", "qkc_shard_0", "bitcoin"])

    def test_targeted_mode_contains_only_progression_focus(self):
        selected, scope = select_probe_chains(
            self.chains, audit_mode="", targeted_only=True, github_actions=False
        )
        self.assertEqual(scope, "targeted_progression_subset")
        self.assertEqual(
            [chain["chain_id"] for chain in selected],
            ["ecash", "qkc_root", "qkc_shard_0"],
        )

    def test_local_default_is_full_catalogue(self):
        selected, scope = select_probe_chains(
            self.chains, audit_mode="", targeted_only=False, github_actions=False
        )
        self.assertEqual(scope, "full_catalogue_without_active_official_incidents")
        self.assertEqual([c["chain_id"] for c in selected], ["ethereum", "ecash", "qkc_root", "qkc_shard_0", "bitcoin"])


if __name__ == "__main__":
    unittest.main()
