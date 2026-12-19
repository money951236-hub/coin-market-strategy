import sys
import unittest
import tempfile
from pathlib import Path
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import (describe_market_listing_changes, describe_new_unmapped_networks,
                 build_unmapped_network_rows, prune_exchange_assets_to_current_markets,
                 validate_market_ticker_snapshot, confirm_market_ticker_snapshot,
                 load_market_ticker_snapshots, save_market_ticker_snapshots)


class MarketListingChangeTests(unittest.TestCase):
    def test_first_snapshot_is_baseline_without_notification(self):
        self.assertIsNone(describe_market_listing_changes("업비트", None, {"BTC", "ETH"}))

    def test_reports_new_listings(self):
        message = describe_market_listing_changes("업비트", {"BTC", "ETH"}, {"BTC", "ETH", "BNB"})
        self.assertIn("업비트 거래지원 목록 변경", message)
        self.assertIn("신규 상장: BNB", message)
        self.assertNotIn("거래지원 종료", message)

    def test_reports_delistings(self):
        message = describe_market_listing_changes("빗썸", {"BTC", "MANTRA", "RECALL"}, {"BTC"})
        self.assertIn("거래지원 종료: MANTRA, RECALL", message)
        self.assertNotIn("신규 상장", message)

    def test_reports_additions_and_removals_together(self):
        message = describe_market_listing_changes("업비트", {"BTC", "OLD"}, {"BTC", "NEW"})
        self.assertIn("신규 상장: NEW", message)
        self.assertIn("거래지원 종료: OLD", message)

    def test_ignores_unchanged_snapshot(self):
        self.assertIsNone(describe_market_listing_changes("빗썸", {"BTC", "ETH"}, {"ETH", "BTC"}))


    def test_first_unmapped_snapshot_is_baseline(self):
        self.assertIsNone(describe_new_unmapped_networks("업비트", None, ["ABC / NewChain"]))

    def test_notifies_only_new_unmapped_pairs(self):
        message = describe_new_unmapped_networks(
            "빗썸",
            ["BTC / Ethereum"],
            ["BTC / Ethereum", "NEW / UnknownChain"],
        )
        self.assertIn("새 미연결 자산·네트워크 조합 1개 발견", message)
        self.assertIn("NEW / UnknownChain", message)
        self.assertIn("아직 블록 감시 대상에 포함되지 않았습니다.", message)

    def test_no_notice_when_unmapped_pairs_are_unchanged_or_removed(self):
        self.assertIsNone(describe_new_unmapped_networks(
            "빗썸", ["BTC / Ethereum", "OLD / Chain"], ["BTC / Ethereum"]
        ))

    def test_limits_popup_preview_but_reports_total(self):
        previous = []
        current = [f"COIN{i} / Chain{i}" for i in range(35)]
        message = describe_new_unmapped_networks("업비트", previous, current)
        self.assertIn("새 미연결 자산·네트워크 조합 35개 발견", message)
        self.assertIn("외 5개", message)


    def test_combines_both_exchanges_and_marks_every_pair_unmonitored(self):
        rows = build_unmapped_network_rows(
            ["ETH / Unknown L2", "BTC / Unknown Chain"],
            ["ETH / Unknown L2", "NEW / Unlisted Chain"],
        )
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0], ("업비트", "BTC / Unknown Chain", "미연결 · 감시 제외"))
        self.assertEqual(rows[-1], ("빗썸", "NEW / Unlisted Chain", "미연결 · 감시 제외"))

    def test_combined_list_deduplicates_within_each_exchange(self):
        rows = build_unmapped_network_rows(["ABC / Chain", "ABC / Chain"], ["ABC / Chain"])
        self.assertEqual(len(rows), 2)

    def test_rejects_tiny_snapshot_before_it_can_be_used_as_delisting_evidence(self):
        previous = {f"COIN{i}" for i in range(250)}
        current = {"BTC", "ETH", "XRP"}
        with self.assertRaisesRegex(ValueError, "비정상적으로 적습니다"):
            validate_market_ticker_snapshot("업비트", previous, current)

    def test_rejects_sudden_market_snapshot_drop_and_preserves_previous_set(self):
        previous = {f"COIN{i}" for i in range(250)}
        current = set(list(previous)[:150])
        with self.assertRaisesRegex(ValueError, "상장 목록 급감"):
            validate_market_ticker_snapshot("빗썸", previous, current)
        self.assertEqual(len(previous), 250)

    def test_legacy_validator_rejects_exactly_twenty_percent_drop(self):
        previous = {f"COIN{i}" for i in range(200)}
        current = {f"COIN{i}" for i in range(160)}
        with self.assertRaisesRegex(ValueError, "상장 목록 급감"):
            validate_market_ticker_snapshot("업비트", previous, current)

    def test_accepts_normal_market_snapshot_with_small_changes(self):
        previous = {f"COIN{i}" for i in range(250)}
        current = set(list(previous)[:245]) | {"NEW1", "NEW2"}
        validated = validate_market_ticker_snapshot("업비트", previous, current)
        self.assertEqual(validated, current)

    def test_delisting_prunes_only_the_selected_exchange_assets(self):
        chains = [{
            "chain_id": "ethereum",
            "upbit_assets": {"ETH", "OLD"},
            "bithumb_assets": {"ETH", "OLD", "KEEP"},
            "upbit_public_status": {"currencies": ["ETH", "OLD"], "status": "normal"},
        }]
        removed = prune_exchange_assets_to_current_markets(chains, "Upbit", {"ETH"})
        self.assertEqual(removed, 1)
        self.assertEqual(chains[0]["upbit_assets"], {"ETH"})
        self.assertEqual(chains[0]["bithumb_assets"], {"ETH", "OLD", "KEEP"})
        self.assertNotIn("upbit_public_status", chains[0])

    def test_empty_listing_snapshot_cannot_prune_existing_assets(self):
        chains = [{"chain_id": "ethereum", "upbit_assets": {"ETH"}, "bithumb_assets": {"ETH"}}]
        with self.assertRaises(ValueError):
            prune_exchange_assets_to_current_markets(chains, "Upbit", set())
        self.assertEqual(chains[0]["upbit_assets"], {"ETH"})
        self.assertEqual(chains[0]["bithumb_assets"], {"ETH"})

    def test_delisting_prunes_only_bithumb_membership(self):
        chains = [{"chain_id": "ethereum", "upbit_assets": {"ETH", "OLD"}, "bithumb_assets": {"ETH", "OLD"}}]
        removed = prune_exchange_assets_to_current_markets(chains, "Bithumb", {"ETH"})
        self.assertEqual(removed, 1)
        self.assertEqual(chains[0]["bithumb_assets"], {"ETH"})
        self.assertEqual(chains[0]["upbit_assets"], {"ETH", "OLD"})


class MarketSnapshotConfirmationTests(unittest.TestCase):
    def test_first_snapshot_becomes_baseline_immediately(self):
        accepted, pending, count, notice = confirm_market_ticker_snapshot("업비트", None, {f"C{i}" for i in range(120)})
        self.assertEqual(accepted, {f"C{i}" for i in range(120)})
        self.assertIsNone(pending)
        self.assertEqual(count, 0)
        self.assertIsNone(notice)

    def test_small_changes_are_accepted_immediately(self):
        previous = {f"C{i}" for i in range(200)}
        current = set(previous)
        current.remove("C0")
        current.add("NEW")
        accepted, pending, count, notice = confirm_market_ticker_snapshot("빗썸", previous, current)
        self.assertEqual(accepted, current)
        self.assertIsNone(pending)
        self.assertEqual(count, 0)
        self.assertIsNone(notice)

    def test_exactly_twenty_percent_drop_requires_three_identical_snapshots(self):
        previous = {f"C{i}" for i in range(200)}
        candidate = {f"C{i}" for i in range(160)}
        accepted, pending, count, notice = confirm_market_ticker_snapshot("업비트", previous, candidate)
        self.assertEqual(accepted, previous)
        self.assertEqual(pending, candidate)
        self.assertEqual(count, 1)
        self.assertIn("1/3회", notice)

    def test_drop_just_below_twenty_percent_is_accepted_immediately(self):
        previous = {f"C{i}" for i in range(200)}
        candidate = {f"C{i}" for i in range(161)}
        accepted, pending, count, notice = confirm_market_ticker_snapshot("빗썸", previous, candidate)
        self.assertEqual(accepted, candidate)
        self.assertIsNone(pending)
        self.assertEqual(count, 0)
        self.assertIsNone(notice)

    def test_major_drop_requires_three_identical_snapshots(self):
        previous = {f"C{i}" for i in range(200)}
        candidate = {f"C{i}" for i in range(120)}
        accepted, pending, count, notice = confirm_market_ticker_snapshot("업비트", previous, candidate)
        self.assertEqual(accepted, previous)
        self.assertEqual(pending, candidate)
        self.assertEqual(count, 1)
        self.assertIn("1/3회", notice)
        accepted, pending, count, notice = confirm_market_ticker_snapshot("업비트", previous, candidate, pending, count)
        self.assertEqual(accepted, previous)
        self.assertEqual(pending, candidate)
        self.assertEqual(count, 2)
        self.assertIn("2/3회", notice)
        accepted, pending, count, notice = confirm_market_ticker_snapshot("업비트", previous, candidate, pending, count)
        self.assertEqual(accepted, candidate)
        self.assertIsNone(pending)
        self.assertEqual(count, 0)
        self.assertIn("3회 연속 동일", notice)

    def test_different_major_drop_candidate_restarts_confirmation(self):
        previous = {f"C{i}" for i in range(200)}
        first = {f"C{i}" for i in range(130)}
        second = {f"C{i}" for i in range(125)}
        accepted, pending, count, _ = confirm_market_ticker_snapshot("빗썸", previous, first)
        self.assertEqual(accepted, previous)
        accepted, pending, count, notice = confirm_market_ticker_snapshot("빗썸", previous, second, pending, count)
        self.assertEqual(accepted, previous)
        self.assertEqual(pending, second)
        self.assertEqual(count, 1)
        self.assertIn("1/3회", notice)

    def test_tiny_snapshot_is_always_rejected(self):
        previous = {f"C{i}" for i in range(200)}
        with self.assertRaises(ValueError):
            confirm_market_ticker_snapshot("업비트", previous, {f"C{i}" for i in range(99)})

    def test_failed_or_empty_snapshot_does_not_confirm_candidate(self):
        previous = {f"C{i}" for i in range(200)}
        candidate = {f"C{i}" for i in range(120)}
        accepted, pending, count, _ = confirm_market_ticker_snapshot("업비트", previous, candidate)
        self.assertEqual(accepted, previous)
        self.assertEqual(count, 1)
        alternate = {f"C{i}" for i in range(121)}
        accepted, pending, count, _ = confirm_market_ticker_snapshot("업비트", previous, alternate, pending, count)
        self.assertEqual(accepted, previous)
        self.assertEqual(pending, alternate)
        self.assertEqual(count, 1)


class MarketSnapshotPersistenceTests(unittest.TestCase):
    def test_saved_snapshots_restore_as_last_known_good_baselines(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "market_snapshots.json"
            upbit = {f"U{i}" for i in range(120)}
            bithumb = {f"B{i}" for i in range(130)}
            self.assertTrue(save_market_ticker_snapshots(
                {"Upbit": upbit, "Bithumb": bithumb}, path=path
            ))
            restored = load_market_ticker_snapshots(path=path)
            self.assertEqual(restored, {"Upbit": upbit, "Bithumb": bithumb})

    def test_tiny_or_missing_exchange_snapshot_is_not_persisted(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "market_snapshots.json"
            self.assertTrue(save_market_ticker_snapshots(
                {"Upbit": {f"U{i}" for i in range(120)}, "Bithumb": {"BTC"}}, path=path
            ))
            restored = load_market_ticker_snapshots(path=path)
            self.assertEqual(len(restored["Upbit"]), 120)
            self.assertNotIn("Bithumb", restored)

    def test_corrupt_snapshot_file_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "market_snapshots.json"
            path.write_text("{not-json", encoding="utf-8")
            self.assertEqual(load_market_ticker_snapshots(path=path), {})

    def test_corrupt_primary_recovers_last_known_good_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "market_snapshots.json"
            original = {"Upbit": {f"U{i}" for i in range(120)}}
            self.assertTrue(save_market_ticker_snapshots(original, path=path))
            # A second successful save rotates the first good file to .bak.
            newer = {"Upbit": {f"N{i}" for i in range(125)}}
            self.assertTrue(save_market_ticker_snapshots(newer, path=path))
            path.write_text("{truncated", encoding="utf-8")
            self.assertEqual(load_market_ticker_snapshots(path=path), original["Upbit"] and {"Upbit": original["Upbit"]})

    def test_corrupt_primary_does_not_overwrite_valid_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "market_snapshots.json"
            original = {"Upbit": {f"U{i}" for i in range(120)}}
            save_market_ticker_snapshots(original, path=path)
            save_market_ticker_snapshots({"Upbit": {f"N{i}" for i in range(125)}}, path=path)
            backup = path.with_name(path.name + ".bak")
            backup_before = backup.read_bytes()
            path.write_text("{broken", encoding="utf-8")
            save_market_ticker_snapshots({"Upbit": {f"R{i}" for i in range(130)}}, path=path)
            self.assertEqual(backup.read_bytes(), backup_before)

    def test_missing_snapshot_file_is_a_clean_first_run(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.json"
            self.assertEqual(load_market_ticker_snapshots(path=path), {})


if __name__ == "__main__":
    unittest.main()
