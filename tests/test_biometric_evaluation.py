import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Thread
import unittest

from modules.biometric_evaluation import TrialRecorder, summarize


class SyntheticEvaluationTests(unittest.TestCase):
    def summarize_rows(self, category, pairs):
        trials = [
            dict(trial_id=str(i), participant_id="synthetic", timestamp="2026-12-05T12:00:00+05:00",
                 category=category, condition="fixture", expected=expected, observed=observed,
                 speaker_check_ms=i)
            for i, (expected, observed) in enumerate(pairs, 1)
        ]
        return summarize(dict(source="synthetic", environment=dict(hardware="fixture", software="fixture"),
                              trials=trials))

    def test_decision_rates_exclude_device_failures_and_preserve_source(self):
        report = self.summarize_rows("speaker", [
            ("accept", "accept"), ("accept", "reject"), ("reject", "accept"),
            ("reject", "reject"), ("reject", "reject"), ("reject", "device_failure"),
        ])
        self.assertEqual(report["source"], "synthetic")
        self.assertEqual(report["trial_count"], 6)
        row, = report["groups"]
        self.assertEqual(row["false_rejection_rate"], 1 / 2)
        self.assertEqual(row["false_acceptance_rate"], 1 / 3)
        self.assertEqual(row["exclusions"], {"device_failure": 1})
        self.assertEqual(row["latency"]["speaker_check_ms"], dict(count=5, median=3, max=5))

    def test_voice_command_rates_distinguish_misses_and_false_triggers(self):
        report = self.summarize_rows("voice_command", [
            ("next", "next"), ("next", "unrecognized"), ("no_command", "next"),
            ("previous", "previous"),
        ])
        row, = report["groups"]
        self.assertEqual(row["recognition_failures"], 1)
        self.assertEqual(row["command_rates"]["next"], dict(
            positives=2, negatives=2, sensitivity=0.5, specificity=0.5))

    def test_decision_rate_without_trials_is_unavailable(self):
        report = self.summarize_rows("face", [("accept", "device_failure")])
        row, = report["groups"]
        self.assertIsNone(row["false_rejection_rate"])
        self.assertIsNone(row["false_acceptance_rate"])
        self.assertEqual(row["evaluated"], 0)


class SyntheticRecorderTests(unittest.TestCase):
    def setUp(self):
        self.environment = {"hardware": "fixture", "software": "fixture"}
        self.recorder = TrialRecorder(source="synthetic", environment=self.environment)

    def arm(self, trial_id, category="voice_command", expected="next"):
        self.recorder.arm(trial_id=trial_id, participant_id="fixture-01", category=category,
                          condition="synthetic quiet room", expected=expected)
        self.observe = self.recorder.bind()

    def test_requires_explicit_consent_for_live_source_and_arming_for_recording(self):
        with self.assertRaisesRegex(ValueError, "consent"):
            TrialRecorder(source="consented_live", environment=self.environment)
        self.assertFalse(self.recorder("voice_command", "next", 1.0))
        self.assertEqual(self.recorder.snapshot()["trials"], [])
        self.arm("fixture-1")
        self.assertFalse(self.observe("gesture", "next", 1.0))
        self.assertTrue(self.observe("voice_command", "opened", 2.0, "device_open_ms"))
        self.assertTrue(self.observe("voice_command", "previous", None))
        self.assertFalse(self.observe("voice_command", "next", 9.0))
        self.assertTrue(self.observe("voice_command", "reject", 4.0, "speaker_check_ms",
                                     field="authorization"))
        self.recorder.finish()
        trial, = self.recorder.snapshot()["trials"]
        self.assertEqual((trial["expected"], trial["observed"], trial["authorization"]),
                         ("next", "previous", "reject"))
        self.assertEqual((trial["device_open_ms"], trial["speaker_check_ms"]), (2.0, 4.0))
        self.assertNotIn("recognition_ms", trial)
        with self.assertRaisesRegex(ValueError, "already"):
            self.arm("fixture-1")

    def test_export_preserves_failures_and_exclusions_for_evaluator(self):
        self.arm("fixture-1")
        with self.assertRaisesRegex(ValueError, "observation"):
            self.recorder.finish()
        self.observe("voice_command", "unrecognized", 3.0)
        self.recorder.finish()
        self.arm("fixture-2")
        self.observe("voice_command", "device_failure", None)
        self.recorder.finish()
        self.arm("fixture-3")
        self.recorder.finish("timeout")
        self.arm("fixture-4")
        self.recorder.finish("cancelled")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "synthetic.json"
            self.recorder.export(path)
            with self.assertRaises(FileExistsError):
                self.recorder.export(path)
            dataset = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(dataset["source"], "synthetic")
        report, = summarize(dataset)["groups"]
        self.assertEqual(report["recognition_failures"], 1)
        self.assertEqual(report["exclusions"], {"device_failure": 1, "timeout": 1, "cancelled": 1})
        self.assertEqual(report["latency"]["recognition_ms"], dict(count=1, median=3, max=3))

    def test_other_hand_trial_uses_authorization_instead_of_pose_label(self):
        self.arm("fixture-hand", category="gesture_other_hand", expected="reject")
        self.assertFalse(self.observe("gesture", "next", 1.0))
        self.assertTrue(self.observe("gesture", "reject", field="authorization"))
        self.recorder.finish()
        report, = summarize(self.recorder.snapshot())["groups"]
        self.assertEqual(report["true_rejects"], 1)
        self.assertEqual(report["false_acceptance_rate"], 0)

    def test_late_completed_trial_callback_cannot_publish_to_next_trial(self):
        unarmed = self.recorder.bind()
        self.arm("fixture-A")
        delayed = self.observe
        release = Event()
        results = []

        def send_delayed_authorization():
            if release.wait(5):
                results.append(delayed("voice_command", "reject", field="authorization"))

        worker = Thread(target=send_delayed_authorization)
        worker.start()
        try:
            delayed("voice_command", "next")
            self.recorder.finish()
            self.arm("fixture-B")
            self.assertFalse(unarmed("voice_command", "previous"))
            release.set()
            worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(results, [False])
            self.assertTrue(self.observe("voice_command", "previous"))
            self.recorder.finish()
        finally:
            release.set()
            worker.join(5)
        first, second = self.recorder.snapshot()["trials"]
        self.assertEqual((first["observed"], second["observed"]), ("next", "previous"))
        self.assertNotIn("authorization", first)
        self.assertNotIn("authorization", second)

    def test_cancel_and_close_invalidate_callbacks_and_close_is_permanent(self):
        self.arm("fixture-cancel")
        cancelled = self.observe
        self.recorder.finish("cancelled")
        self.arm("fixture-close")
        current = self.observe
        self.assertFalse(cancelled("voice_command", "next"))
        self.recorder.close()
        self.recorder.close()
        self.assertFalse(current("voice_command", "next"))
        with self.assertRaisesRegex(RuntimeError, "closed"):
            self.arm("fixture-next")
        self.assertEqual([t["observed"] for t in self.recorder.snapshot()["trials"]],
                         ["cancelled", "cancelled"])

    def test_concurrent_callbacks_record_the_primary_observation_once(self):
        self.arm("fixture-concurrent")
        observe = self.observe
        ready = Barrier(3, timeout=5)
        results = []

        def send_observation():
            ready.wait()
            results.append(observe("voice_command", "next", 1.0))

        workers = [Thread(target=send_observation) for _ in range(2)]
        for worker in workers:
            worker.start()
        try:
            ready.wait()
        finally:
            for worker in workers:
                worker.join(5)
        self.assertCountEqual(results, [True, False])
        self.recorder.finish()
        report, = summarize(self.recorder.snapshot())["groups"]
        self.assertEqual(report["confusion"], {"next": {"next": 1}})
