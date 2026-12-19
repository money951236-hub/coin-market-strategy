import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class UnmappedNetworkSnapshotPersistenceTests(unittest.TestCase):
    def test_round_trip_preserves_exchange_baselines_including_empty_sets(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "unmapped.json"
            snapshots = {
                "Upbit": {"ETH / Ethereum", "NEW / Unknown"},
                "Bithumb": set(),
            }
            self.assertTrue(app.save_unmapped_network_snapshots(snapshots, path))
            restored = app.load_unmapped_network_snapshots(path)
            self.assertEqual(restored, snapshots)

    def test_new_pair_after_restart_is_detected_against_saved_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "unmapped.json"
            previous = {"Upbit": {"ETH / Ethereum"}, "Bithumb": set()}
            app.save_unmapped_network_snapshots(previous, path)

            restored = app.load_unmapped_network_snapshots(path)
            notice = app.describe_new_unmapped_networks(
                "업비트", restored["Upbit"], {"ETH / Ethereum", "NEW / Unknown"}
            )
            self.assertIn("새 미연결 자산·네트워크 조합 1개 발견", notice)
            self.assertIn("NEW / Unknown", notice)

    def test_first_install_without_snapshot_still_suppresses_initial_popup(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.json"
            restored = app.load_unmapped_network_snapshots(path)
            self.assertEqual(restored, {})
            self.assertIsNone(
                app.describe_new_unmapped_networks("빗썸", restored.get("Bithumb"), {"IOST / BSC"})
            )

    def test_corrupt_primary_recovers_previous_valid_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "unmapped.json"
            original = {"Upbit": {"ETH / Ethereum"}, "Bithumb": {"IOST / BSC"}}
            app.save_unmapped_network_snapshots(original, path)
            app.save_unmapped_network_snapshots(
                {"Upbit": {"NEW / Unknown"}, "Bithumb": {"IOST / BSC"}}, path
            )
            path.write_text("{broken", encoding="utf-8")

            restored = app.load_unmapped_network_snapshots(path)
            self.assertEqual(restored, original)


if __name__ == "__main__":
    unittest.main()
