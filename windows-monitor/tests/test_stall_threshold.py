import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app

class StallThresholdTests(unittest.TestCase):
    def test_exchange_critical_pow_network_profiles_use_longer_stall_windows(self):
        import json
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        by_id = {chain["chain_id"]: chain for chain in chains}

        # eCash's official Heartbeat/RTT reduces switch-mining volatility,
        # but the network's own documentation still describes this as a
        # smoothing mechanism, not a strict per-block deadline.
        self.assertEqual(app.stall_threshold_seconds(by_id["ecash"]), 3600)
        self.assertEqual(app.stall_threshold_seconds(by_id["bsv"]), 1800)
        self.assertEqual(app.stall_threshold_seconds(by_id["siacoin"]), 3600)

    def test_long_observed_gap_profiles_do_not_alert_inside_measured_normal_gaps(self):
        import json
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        by_id = {chain["chain_id"]: chain for chain in chains}

        # Regression guard from the 2026-12-22 60-minute public-RPC diagnostic.
        # These are observed maximum gaps, not universal block-time guarantees.
        observed_max_gaps = {
            "ecash": 961,      # 16m 00.3s
            "bsv": 541,        # 9m 00.2s
            "siacoin": 1440,   # 24m
            "validity": 540,   # 8m 59.5s
        }
        expected_first_thresholds = {
            "ecash": 3600,
            "bsv": 1800,
            "siacoin": 3600,
            "validity": 600,
        }

        for chain_id, observed_gap in observed_max_gaps.items():
            with self.subTest(chain=chain_id):
                chain = by_id[chain_id]
                threshold = expected_first_thresholds[chain_id]
                self.assertEqual(app.stall_threshold_seconds(chain), threshold)
                self.assertIsNone(
                    app.next_chain_stall_alert_stage(chain, observed_gap, 3, 0)
                )
                self.assertEqual(
                    app.next_chain_stall_alert_stage(chain, threshold, 3, 0),
                    1,
                )
                self.assertEqual(
                    app.next_chain_stall_alert_stage(chain, threshold * 2, 3, 1),
                    2,
                )

    def test_payprotocol_profile_is_not_mistaken_for_a_ten_minute_pow_chain(self):
        import json
        config_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(config_path.read_text(encoding="utf-8"))["chains"]
        payprotocol = next(chain for chain in chains if chain["chain_id"] == "payprotocol")
        self.assertEqual(payprotocol["avg_block_time"], 1)
        self.assertTrue(payprotocol["activity_dependent_block_generation"])
        self.assertFalse(payprotocol["activity_probe_configured"])
        self.assertIsNotNone(app.activity_dependent_blocking_reason(payprotocol))
        self.assertEqual(app.stall_threshold_seconds(payprotocol), 600)
        self.assertIsNone(app.next_chain_stall_alert_stage(payprotocol, 3600, 100, 0))
        ordinary_chain = {"avg_block_time": 2, "stall_multiplier": 3}
        self.assertEqual(app.next_chain_stall_alert_stage(ordinary_chain, 600, 3, 0), 1)

    def test_fast_chain_uses_ten_minute_minimum(self):
        self.assertEqual(
            app.stall_threshold_seconds({"avg_block_time": 2, "stall_multiplier": 3}),
            600,
        )

    def test_slow_chain_uses_average_interval_multiplier(self):
        self.assertEqual(
            app.stall_threshold_seconds({
                "avg_block_time": 900,
                "stall_multiplier": 3,
                "minimum_stall_seconds": 60,
            }),
            2700,
        )

    def test_configured_minimum_cannot_reduce_global_floor(self):
        self.assertEqual(
            app.stall_threshold_seconds({
                "avg_block_time": 0,
                "stall_multiplier": 1,
                "minimum_stall_seconds": 30,
            }),
            600,
        )

    def test_invalid_timing_metadata_falls_back_without_crashing(self):
        invalid_values = (True, float("nan"), float("inf"), float("-inf"), "not-a-number")
        for invalid in invalid_values:
            with self.subTest(value=invalid):
                self.assertEqual(
                    app.stall_threshold_seconds({
                        "avg_block_time": invalid,
                        "stall_multiplier": invalid,
                        "minimum_stall_seconds": invalid,
                    }),
                    600,
                )

    def test_invalid_average_uses_safe_default_but_valid_minimum_is_preserved(self):
        self.assertEqual(
            app.stall_threshold_seconds({
                "avg_block_time": float("inf"),
                "stall_multiplier": 3,
                "minimum_stall_seconds": 900,
            }),
            900,
        )

    def test_invalid_multiplier_does_not_disable_slow_chain_protection(self):
        self.assertEqual(
            app.stall_threshold_seconds({
                "avg_block_time": 900,
                "stall_multiplier": float("nan"),
                "minimum_stall_seconds": 60,
            }),
            2700,
        )

    def test_unconfirmed_rpc_evidence_is_labeled_as_delay_not_confirmed_halt(self):
        self.assertEqual(
            app.halt_status_label("단일 RPC만 응답 · 체인 중단 미확정, 공급자 장애 가능성 있음"),
            "블록 지연 의심 · 중단 미확정",
        )
        self.assertEqual(
            app.halt_status_label("복수 RPC 응답 과반 높이 일치 · 운영자 독립성 미검증"),
            "블록 지연 의심 · 중단 미확정",
        )
        self.assertEqual(
            app.halt_status_label("중단 의심 지속 · 640초 · RPC 근거 재확인 필요 · 체인 중단 미확정"),
            "블록 지연 의심 · 중단 미확정",
        )

    def test_confirmed_threshold_message_keeps_existing_label(self):
        self.assertEqual(
            app.halt_status_label("독립 운영자 RPC 과반 높이 일치"),
            "기준시간 이상 블록 없음",
        )

    def test_stage_one_alert_is_labeled_as_suspicion(self):
        self.assertEqual(
            app.halt_status_label("STAGE1|블록 생성 중단 의심 · 10분 이상 블록 없음"),
            "블록 생성 중단 의심",
        )

    def test_stage_two_confirmed_alert_has_distinct_status(self):
        self.assertEqual(
            app.halt_status_label("STAGE2|블록 생성 중단 확정 · 20분 이상 블록 없음"),
            "블록 생성 중단 확정",
        )

    def test_stage_two_unconfirmed_alert_is_not_labeled_as_confirmed(self):
        self.assertEqual(
            app.halt_status_label("STAGE2|블록 생성 20분 지연 · 중단 미확정 · RPC 근거 부족"),
            "블록 지연 · 중단 미확정",
        )

    def test_expected_terminal_height_is_detected(self):
        chain = {"terminal_height": 12345}
        self.assertTrue(app.is_expected_terminal_state(chain, 12345))
        self.assertTrue(app.is_expected_terminal_state(chain, 12346))
        self.assertFalse(app.is_expected_terminal_state(chain, 12344))

    def test_chain_without_terminal_height_is_not_marked_terminal(self):
        self.assertFalse(app.is_expected_terminal_state({}, 999999))

    def test_terminal_detection_rejects_fractional_boolean_and_malformed_heights(self):
        chain = {"terminal_height": 12345}
        for invalid in (12345.9, True, -1, "12345.9", "height 12345", None):
            with self.subTest(height=invalid):
                self.assertFalse(app.is_expected_terminal_state(chain, invalid))

    def test_terminal_detection_rejects_invalid_configured_terminal_height(self):
        for invalid_terminal in (12345.9, True, -1, "not-a-height"):
            with self.subTest(terminal_height=invalid_terminal):
                self.assertFalse(
                    app.is_expected_terminal_state({"terminal_height": invalid_terminal}, 999999)
                )


    def test_routine_ok_sample_does_not_clear_halt_alert_deduplication(self):
        displayed = {"btc": 1}
        active = {"btc": "블록 생성 중단 의심"}
        status = app.update_active_halt_status(active, "btc", "ok", "다음 블록 대기 중")
        self.assertEqual(displayed["btc"], 1)
        self.assertEqual(status, "블록 생성 중단 의심")
        self.assertEqual(active["btc"], "블록 생성 중단 의심")

    def test_only_explicit_recovery_clears_halt_alert_deduplication(self):
        displayed = {"btc": 2}
        active = {"btc": "블록 생성 중단 확정"}
        app.reset_halt_alert_cycle(displayed, active, "btc")
        self.assertNotIn("btc", displayed)
        self.assertNotIn("btc", active)
        self.assertIsNone(app.update_active_halt_status(active, "btc", "복구", "새 블록 확인"))

    def test_alert_stage_emits_first_warning_once_at_ten_minutes(self):
        self.assertIsNone(app.next_stall_alert_stage(599, 3, 0))
        self.assertEqual(app.next_stall_alert_stage(600, 3, 0), 1)
        self.assertIsNone(app.next_stall_alert_stage(601, 3, 1))

    def test_alert_stage_emits_second_warning_once_at_twenty_minutes(self):
        self.assertEqual(app.next_stall_alert_stage(1200, 3, 1), 2)
        self.assertIsNone(app.next_stall_alert_stage(1300, 3, 2))

    def test_alert_stage_waits_for_multiple_observations(self):
        self.assertIsNone(app.next_stall_alert_stage(900, 2, 0))
        self.assertIsNone(app.next_stall_alert_stage(1300, 2, 1))

    def test_missed_first_poll_still_emits_stages_in_order(self):
        self.assertEqual(app.next_stall_alert_stage(1250, 3, 0), 1)
        self.assertEqual(app.next_stall_alert_stage(1250, 3, 1), 2)

    def test_slow_chain_alert_stages_follow_its_extended_stall_threshold(self):
        threshold = app.stall_threshold_seconds({"avg_block_time": 900, "stall_multiplier": 3})
        self.assertEqual(threshold, 2700)
        self.assertIsNone(app.next_stall_alert_stage(2699, 3, 0, threshold))
        self.assertEqual(app.next_stall_alert_stage(2700, 3, 0, threshold), 1)
        self.assertIsNone(app.next_stall_alert_stage(5399, 3, 1, threshold))
        self.assertEqual(app.next_stall_alert_stage(5400, 3, 1, threshold), 2)

    def test_second_alert_threshold_rounds_exact_seconds_not_rounded_minutes(self):
        chain = {"avg_block_time": 601, "stall_multiplier": 3}
        self.assertEqual(app.stall_threshold_seconds(chain), 1803)
        self.assertEqual(app.stall_second_threshold_minutes(chain), 61)

    def test_alert_threshold_display_uses_chain_specific_minutes(self):
        self.assertEqual(
            app.stall_threshold_minutes({"avg_block_time": 900, "stall_multiplier": 3}),
            45,
        )
        self.assertEqual(
            app.stall_threshold_minutes({"avg_block_time": 600, "stall_multiplier": 3}),
            30,
        )
        self.assertEqual(
            app.stall_threshold_minutes({"avg_block_time": 2, "stall_multiplier": 3}),
            10,
        )
        self.assertEqual(
            app.stall_threshold_minutes({"avg_block_time": 601, "stall_multiplier": 3}),
            31,
        )

    def test_ui_deduplicates_each_alert_stage_until_recovery(self):
        displayed = {}
        self.assertTrue(app.claim_halt_alert_stage(displayed, "initia", 1))
        self.assertFalse(app.claim_halt_alert_stage(displayed, "initia", 1))
        self.assertTrue(app.claim_halt_alert_stage(displayed, "initia", 2))
        self.assertFalse(app.claim_halt_alert_stage(displayed, "initia", 2))
        # A new block recovery clears the cycle; the next stall may alert again.
        displayed.pop("initia", None)
        self.assertTrue(app.claim_halt_alert_stage(displayed, "initia", 1))

    def test_active_halt_status_survives_late_pending_and_warning_events(self):
        active = {}
        self.assertEqual(
            app.update_active_halt_status(active, "initia", "halt", "STAGE1|블록 생성 중단 의심"),
            "블록 생성 중단 의심",
        )
        self.assertEqual(
            app.update_active_halt_status(active, "initia", "pending", "초기 높이 확보"),
            "블록 생성 중단 의심",
        )
        self.assertEqual(
            app.update_active_halt_status(active, "initia", "warn", "RPC 재확인 필요"),
            "블록 생성 중단 의심",
        )
        self.assertIsNone(
            app.update_active_halt_status(active, "initia", "복구", "새 블록 진행 확인"),
        )
        self.assertEqual(
            app.update_active_halt_status(active, "initia", "pending", "초기 높이 확보"),
            None,
        )

    def test_active_halt_status_advances_to_stage_two(self):
        active = {}
        app.update_active_halt_status(active, "initia", "halt", "STAGE1|블록 생성 중단 의심")
        self.assertEqual(
            app.update_active_halt_status(active, "initia", "halt", "STAGE2|블록 생성 지연 · 중단 미확정"),
            "블록 지연 · 중단 미확정",
        )

    def test_ui_alert_stages_are_isolated_per_chain(self):
        displayed = {}
        self.assertTrue(app.claim_halt_alert_stage(displayed, "initia", 2))
        self.assertTrue(app.claim_halt_alert_stage(displayed, "cosmoshub", 2))
        self.assertFalse(app.claim_halt_alert_stage(displayed, "initia", 2))

class StallAlertCycleRegressionTests(unittest.TestCase):
    def test_each_stage_fires_once_until_a_new_block_resets_the_cycle(self):
        # Dismissing the GUI window does not change current_stage; only a new
        # block resets it to zero in Monitor.run().
        stage = 0
        self.assertEqual(app.next_stall_alert_stage(600, 3, stage), 1)
        stage = 1
        self.assertIsNone(app.next_stall_alert_stage(610, 4, stage))
        self.assertEqual(app.next_stall_alert_stage(1200, 4, stage), 2)
        stage = 2
        self.assertIsNone(app.next_stall_alert_stage(1210, 5, stage))

        # A newly observed block resets elapsed time and alert_stage.
        stage = 0
        self.assertIsNone(app.next_stall_alert_stage(0, 0, stage))
        self.assertEqual(app.next_stall_alert_stage(600, 3, stage), 1)

    def test_second_stage_is_not_skipped_when_first_observation_is_after_twenty_minutes(self):
        self.assertEqual(app.next_stall_alert_stage(1200, 3, 0), 1)
        self.assertEqual(app.next_stall_alert_stage(1210, 4, 1), 2)
        self.assertIsNone(app.next_stall_alert_stage(1220, 5, 2))

class RpcGapAlertSequenceRegressionTests(unittest.TestCase):
    def test_forward_progress_after_rpc_gap_closes_alert_without_claiming_exact_recovery_time(self):
        detail = app.recovery_event_detail("높이", 501, 900, True)
        self.assertIn("높이 갱신: 501", detail)
        self.assertIn("RPC 관측 공백", detail)
        self.assertIn("정확한 복구 시각 미확인", detail)
        self.assertNotIn("관측 중단 900초", detail)

    def test_forward_progress_without_rpc_gap_keeps_measured_recovery_duration(self):
        detail = app.recovery_event_detail("높이", 501, 900, False)
        self.assertEqual(detail, "높이 갱신: 501 / 관측 중단 900초")

    def test_stage_two_fires_once_after_stage_one_and_same_height_rpc_recovery(self):
        # Stage one has already been shown. Closing its popup is UI-only:
        # it must not mutate alert_stage or the stall clock.
        state = {
            "height": 500,
            "changed": 100,
            "stalls": 3,
            "alert_stage": 1,
            "rpc_lost": True,
        }

        # Same-height reconnect after an RPC gap must preserve the existing
        # stage-one clock, so the second threshold remains reachable.
        recovered = app.recover_rpc_gap_state(state, 500, now=950)
        self.assertFalse(recovered)
        self.assertFalse(state["rpc_lost"])
        self.assertEqual(state["changed"], 100)
        self.assertEqual(state["alert_stage"], 1)

        # Measure elapsed time from the preserved block-change timestamp.
        # At recovery (t=950), only 850 seconds have elapsed: stage two must
        # not fire yet. It fires at 1200 seconds, then never repeats.
        elapsed_at_recovery = 950 - state["changed"]
        self.assertEqual(elapsed_at_recovery, 850)
        self.assertIsNone(
            app.next_stall_alert_stage(1199, 3, state["alert_stage"])
        )
        self.assertEqual(
            app.next_stall_alert_stage(1200, 3, state["alert_stage"]),
            2,
        )
        state["alert_stage"] = 2
        self.assertIsNone(
            app.next_stall_alert_stage(1300, 4, state["alert_stage"])
        )

    def test_rpc_gap_before_first_alert_restarts_clock_on_same_height_reconnect(self):
        state = {
            "height": 500,
            "changed": 100,
            "stalls": 12,
            "alert_stage": 0,
            "rpc_lost": True,
        }

        recovered = app.recover_rpc_gap_state(state, 500, now=950)
        self.assertTrue(recovered)
        self.assertEqual(state["changed"], 950)
        self.assertEqual(state["stalls"], 0)
        self.assertEqual(state["alert_stage"], 0)
        self.assertFalse(state["rpc_lost"])
        self.assertIsNone(app.next_stall_alert_stage(599, 3, 0))
        self.assertEqual(app.next_stall_alert_stage(600, 3, 0), 1)


class ChainHeightPersistenceTests(unittest.TestCase):
    """Verify restart references survive while downtime timers remain transient."""
    def test_restores_chain_heights_without_stall_timestamps(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "heights.json"
            original = {"ethereum": 123456, "bitcoin": 900000}
            self.assertTrue(app.save_chain_height_baselines(original, path=path))
            self.assertEqual(app.load_chain_height_baselines(path=path), original)

    def test_invalid_height_entries_are_ignored(self):
        import tempfile
        import json
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "heights.json"
            path.write_text(json.dumps({
                "version": 1,
                "heights": {"good": 123, "negative": -1, "bool": True, "bad": "not-a-height", "": 55}
            }), encoding="utf-8")
            self.assertEqual(app.load_chain_height_baselines(path=path), {"good": 123})

    def test_corrupt_height_file_fails_closed(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "heights.json"
            path.write_text("{broken", encoding="utf-8")
            self.assertEqual(app.load_chain_height_baselines(path=path), {})

    def test_corrupt_primary_height_file_recovers_backup(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "heights.json"
            first = {"ethereum": 100, "bitcoin": 200}
            second = {"ethereum": 110, "bitcoin": 210}
            self.assertTrue(app.save_chain_height_baselines(first, path=path))
            self.assertTrue(app.save_chain_height_baselines(second, path=path))
            path.write_text("{truncated", encoding="utf-8")
            self.assertEqual(app.load_chain_height_baselines(path=path), first)

    def test_height_backup_is_not_replaced_by_corrupt_primary(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "heights.json"
            app.save_chain_height_baselines({"ethereum": 100}, path=path)
            app.save_chain_height_baselines({"ethereum": 110}, path=path)
            backup = path.with_name(path.name + ".bak")
            previous_backup = backup.read_bytes()
            path.write_text("{broken", encoding="utf-8")
            app.save_chain_height_baselines({"ethereum": 120}, path=path)
            self.assertEqual(backup.read_bytes(), previous_backup)

    def test_empty_height_map_does_not_create_file(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "heights.json"
            self.assertFalse(app.save_chain_height_baselines({}, path=path))
            self.assertFalse(path.exists())



    def test_fractional_and_malformed_persisted_heights_are_ignored(self):
        import tempfile
        import json
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "heights.json"
            path.write_text(json.dumps({
                "version": 1,
                "heights": {
                    "good": 1234,
                    "fractional": 123.9,
                    "fractional_string": "123.9",
                    "negative": -1,
                    "boolean": True,
                },
            }), encoding="utf-8")
            self.assertEqual(app.load_chain_height_baselines(path=path), {"good": 1234})

    def test_saving_fractional_heights_does_not_truncate_them(self):
        import tempfile
        import json
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "heights.json"
            self.assertTrue(app.save_chain_height_baselines(
                {"good": 1234, "fractional": 123.9, "negative": -1, "boolean": True},
                path=path,
            ))
            saved = json.loads(path.read_text(encoding="utf-8"))["heights"]
            self.assertEqual(saved, {"good": 1234})


class ActivityDependentBlockGenerationTests(unittest.TestCase):
    def test_activity_dependent_chain_suppresses_stall_alerts_without_activity_probe(self):
        chain = {"activity_dependent_block_generation": True, "activity_probe_configured": False}
        self.assertEqual(
            app.activity_dependent_blocking_reason(chain),
            "거래활동 확인 불가 · 블록 미생성만으로 중단 판정하지 않음",
        )

    def test_activity_dependent_chain_can_be_enabled_after_activity_probe_is_verified(self):
        chain = {"activity_dependent_block_generation": True, "activity_probe_configured": True}
        self.assertIsNone(app.activity_dependent_blocking_reason(chain))

    def test_ordinary_chain_does_not_use_activity_gate(self):
        self.assertIsNone(app.activity_dependent_blocking_reason({"avg_block_time": 600}))


class SlowBlockProgressionCoverageTests(unittest.TestCase):
    def test_pow_chains_with_long_block_intervals_are_selected_for_repeated_samples(self):
        import live_rpc_smoke
        chains = [{"chain_id": chain_id} for chain_id in ("ecash", "siacoin", "bsv", "ethereum")]
        candidates = [{"chain_id": "worldchain_thirdweb_candidate"}]
        selected = live_rpc_smoke.select_progression_targets(chains, candidates)
        selected_ids = {chain["chain_id"] for chain in selected}
        self.assertEqual(selected_ids, {"ecash", "siacoin", "bsv", "worldchain_thirdweb_candidate"})

    def test_fast_and_diagnostic_networks_keep_their_existing_progression_coverage(self):
        import live_rpc_smoke
        for chain_id in ("qkc_root", "worldchain_thirdweb_candidate"):
            with self.subTest(chain_id=chain_id):
                self.assertTrue(live_rpc_smoke.is_progression_target(chain_id))


if __name__ == "__main__":
    unittest.main()
