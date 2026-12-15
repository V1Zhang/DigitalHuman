import unittest
from unittest.mock import Mock, patch

import numpy as np

from pylsl.util import LostError

from Live_demo.server.ssvep_trials import SsvepTrials
from online_mstrca import OnlineMsTRCA
from ssvep import fbcca_ssvep_recognize
from ssvep_eeg import CgxEeg, EegWindow, extract_epoch
from ssvep_online import run_online, score_window


class OnlineMsTRCATest(unittest.TestCase):
    def test_cold_start_scores_and_online_updates(self):
        fs = 500
        n_samples = 1250
        frequencies = (12.8, 11.2, 8.8)
        phases = (0, np.pi / 2, np.pi)
        model = OnlineMsTRCA(frequencies, phases, fs, n_samples, 4)
        rng = np.random.default_rng(631)
        time = np.arange(n_samples) / fs
        for index in (1, 2, 0):
            angle = 2 * np.pi * frequencies[index] * time + phases[index]
            eeg = (np.cos(angle[:, None]) * [1, .8, .7, .4]
                   + rng.normal(0, .35, size=(n_samples, 4)))
            scores, epochs = model.score(eeg)
            if model.updates == 0:
                np.testing.assert_allclose(scores, fbcca_ssvep_recognize(eeg, fs)["raw_scores"])
            self.assertEqual(np.argmax(scores), index)
            model.update(epochs, index)
        self.assertEqual(model.updates, 3)
        self.assertEqual(model.class_counts.tolist(), [1, 1, 1])

    def test_epoch_accepts_cgx_bursts(self):
        samples = np.arange(1250)
        equal_times = (samples // 8) * .016
        data = np.arange(1250).reshape(-1, 1)
        for burst in (equal_times, equal_times + (samples % 8) * .0002):
            window = extract_epoch(data, burst, 0, 500, 1250, .1)
            self.assertTrue(window.complete)
            np.testing.assert_equal(window.segments[0][1], data)

    def test_epoch_preserves_gap_and_excludes_eeg_after_flicker(self):
        samples = np.arange(1500)
        keep = (samples < 480) | (samples >= 730)
        data = samples[:, None]
        window = extract_epoch(data[keep], samples[keep] / 500, 0, 500, 1250, .1)
        self.assertFalse(window.complete)
        self.assertEqual(window.n_samples, 1000)
        self.assertEqual([offset for offset, _ in window.segments], [0, 730])
        self.assertEqual(window.segments[1][1][-1, 0], 1249)
        tail = extract_epoch(data[810:], samples[810:] / 500, 0, 500, 1250, .1)
        self.assertEqual(tail.n_samples, 440)
        self.assertEqual(tail.segments[0][0], 810)
        self.assertFalse(tail.complete)

    def test_short_and_fragmented_windows_infer_frequency(self):
        fs = 500
        n = 1250
        rng = np.random.default_rng(29)
        model = OnlineMsTRCA((12.8, 11.2, 8.8), (0, 0, 0), fs, n, 4)
        time = np.arange(n) / fs
        eeg = np.cos(2 * np.pi * 8.8 * time[:, None]) * [1, .8, .7, .4]
        eeg += rng.normal(0, .08, eeg.shape)
        model.update(model.score(eeg)[1], 2)
        for window, expected_method in (
            (EegWindow(((0, eeg[:480]), (730, eeg[730:]))), "partial"),
            (EegWindow(((510, eeg[510:600]),)), "short"),
        ):
            with self.subTest(method=expected_method):
                scores, update, method = score_window(model, window, fs)
                self.assertEqual(np.argmax(scores), 2)
                self.assertIsNone(update)
                self.assertEqual(method, expected_method)
                self.assertEqual(model.updates, 1)

    def test_cgx_reads_late_chunks_and_keeps_data_on_disconnect(self):
        eeg = CgxEeg.__new__(CgxEeg)
        eeg.fs, eeg.n_samples, eeg.max_gap = 500, 1250, .1
        eeg.buffer_seconds, eeg.correction = 11, 0
        eeg.channels, eeg.references, eeg.labels = [0], None, ["O1"]
        eeg.lost_error = LostError
        eeg.inlet = Mock()
        samples = np.arange(1250)
        head = (samples[:900, None].tolist(), (samples[:900] / 500).tolist())
        tail = (samples[900:, None].tolist(), (samples[900:] / 500).tolist())
        eeg.inlet.pull_chunk.side_effect = [head, tail]
        self.assertTrue(eeg.read(0, extra_wait=.1).complete)
        self.assertEqual(eeg.inlet.pull_chunk.call_count, 2)
        eeg.inlet.pull_chunk.side_effect = [
            (samples[:900, None].tolist(), (samples[:900] / 500).tolist()),
            LostError("cable disconnected"),
        ]
        partial = eeg.read(0, extra_wait=.1)
        self.assertEqual(partial.n_samples, 900)
        self.assertFalse(partial.complete)
        self.assertIn("disconnected", partial.reason)

    def test_runner_thresholds_optional_and_fallback_does_not_update(self):
        plan = {"actual_freqs": [12.8, 11.2, 8.8], "actual_phases_rad": [0, 0, 0], "refresh_hz": 60}
        ok = {"trial_id": "scored", "onset_unix_ms": 100_000, "plan": plan}
        missing = {**ok, "trial_id": "missing"}
        for kwargs, submits, updates in (
            ({}, [(ok, 1), (missing, 0)], 1),
            ({"fallback_index": None}, [(ok, 1)], 1),
            ({"threshold": .18, "margin_threshold": .15}, [], 0),
            ({"fallback_index": 2}, [(ok, 1), (missing, 2)], 1),
        ):
            with self.subTest(options=kwargs):
                choices = Mock(sessionid="test")
                choices.select.return_value = "choice"
                choices.poll.side_effect = [ok, missing, StopIteration]
                eeg = Mock(n_samples=1250, fs=500, channels=[0, 1, 2, 3])
                eeg.read.side_effect = [Mock(n_samples=1250, segments=[1]), EegWindow()]
                subbands = object()
                with patch("ssvep_online.OnlineMsTRCA") as model_type, patch("ssvep_online.time") as clock, \
                        patch("ssvep_online.score_window") as score:
                    model = model_type.return_value
                    model.updates = 1
                    model.class_counts = np.array([0, 1, 0])
                    score.side_effect = [(np.array([.04, .08, .075]), subbands, "full"), ValueError("no EEG")]
                    clock.time.return_value = 103
                    with self.assertRaises(StopIteration):
                        run_online(eeg, choices, .14, lambda: 103, **kwargs)
                self.assertEqual([call.args for call in choices.select.call_args_list], submits)
                self.assertEqual(model.update.call_count, updates)
                if updates:
                    model.update.assert_called_once_with(subbands, 1)


class StimulusEpochTest(unittest.TestCase):
    def test_only_current_completed_epoch_is_selectable(self):
        state = {"state_version": 7, "playback_id": 4,
                 "choices": [{"choice_id": key} for key in ("a", "b", "c")]}
        with patch("Live_demo.server.ssvep_trials.time") as clock:
            clock.monotonic.return_value = 100
            clock.time.return_value = 100
            trials = SsvepTrials()
            token = trials.start("demo", 2.5, .14)["token"]
            clock.time.return_value = 104
            epoch = {
                "token": token, "trial_id": "trial-1",
                "onset_unix_ms": 101_000, "shown_ms": 2640, "max_frame_gap_ms": 18,
                "choice_ids": ["a", "b", "c"], "state_version": 7, "playback_id": 4,
                "plan": {"actual_freqs": [12.8, 11.2, 8.8],
                         "actual_phases_rad": [0, 0, 0], "refresh_hz": 60},
            }
            with self.assertRaisesRegex(ValueError, "dropped frames"):
                trials.publish("demo", state, False, {**epoch, "max_frame_gap_ms": 150})
            self.assertFalse(trials.publish("demo", state, False, {**epoch, "choice_ids": ["b", "a", "c"]}))
            self.assertTrue(trials.publish("demo", state, False, epoch))
            self.assertEqual(trials.poll("demo", token, state, False)["trial_id"], "trial-1")
            self.assertTrue(trials.can_select("demo", token, "trial-1", "b", state, False))
            self.assertFalse(trials.can_select("demo", token, "other", "b", state, False))
            self.assertFalse(trials.can_select("demo", token, "trial-1", "b",
                                                {**state, "state_version": 8}, False))
            trials.choice_changed("demo")
            self.assertFalse(trials.can_select("demo", token, "trial-1", "b", state, False))
            self.assertIsNone(trials.poll("demo", token, state, False))


if __name__ == "__main__":
    unittest.main()
