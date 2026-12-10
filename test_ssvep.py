import unittest
from unittest.mock import patch
import numpy as np
from scipy import signal
import ssvep


class RecognitionTests(unittest.TestCase):
    def test_cgx_delivery_bursts_fill_window_and_recognize(self):
        # 8 samples every 16ms, 0.2ms spacing within a burst: 500 samples/s.
        # The old 6ms gap check discarded every preceding burst.
        fs = 500
        samples = np.arange(1250)
        timestamps = 100 + (samples // 8) * 0.016 + (samples % 8) * 0.0002
        t = samples / fs
        eeg = np.column_stack([sum(np.sin(2 * np.pi * ssvep.DEFAULT_FREQS[1] * h * t + phase) / h
                                  for h in (1, 2, 3)) for phase in (0.1, 1.2, 2.5)])
        window = []
        previous = None
        for timestamp, row in zip(timestamps, eeg):
            if ssvep.timestamp_discontinuity(previous, timestamp):
                window.clear()
            window.append(row)
            previous = timestamp
        self.assertEqual(len(window), 1250)
        processed = ssvep.preprocess_ssvep(window, fs, [0, 1, 2])
        self.assertEqual(ssvep.fbcca_ssvep_recognize(processed, fs)['class_index'], 1)

    def test_timestamp_interruptions(self):
        self.assertFalse(ssvep.timestamp_discontinuity(None, 10))
        self.assertFalse(ssvep.timestamp_discontinuity(10, 10))
        self.assertFalse(ssvep.timestamp_discontinuity(10, 10.016))
        self.assertTrue(ssvep.timestamp_discontinuity(10, 10.3))
        self.assertTrue(ssvep.timestamp_discontinuity(10, 9.99))
        with self.assertRaises(ValueError):
            ssvep.timestamp_discontinuity(10, np.nan)

    def test_targets_at_both_sampling_rates_with_random_phase_and_noise(self):
        rng = np.random.default_rng(42)
        for fs in (300, 500):
            t = np.arange(round(fs * 2.5)) / fs
            for index, f in enumerate(ssvep.DEFAULT_FREQS):
                with self.subTest(fs=fs, frequency=f):
                    phases = rng.uniform(0, 2 * np.pi, 3)
                    eeg = sum((1 / h) * np.sin(2 * np.pi * h * f * t[:, None] + phases)
                              for h in (1, 2, 3))
                    eeg += rng.normal(0, 0.35, eeg.shape)
                    eeg += 2 * np.sin(2 * np.pi * 50 * t[:, None])
                    processed = ssvep.preprocess_ssvep(eeg, fs, [0, 1, 2])
                    result = ssvep.fbcca_ssvep_recognize(processed, fs)
                    self.assertEqual(result['class_index'], index)

    def test_noise_is_rejected(self):
        rng = np.random.default_rng(71)
        for _ in range(10):
            eeg = rng.normal(size=(1250, 7))
            eeg = ssvep.preprocess_ssvep(eeg, 500, list(range(7)))
            self.assertEqual(ssvep.fbcca_ssvep_recognize(eeg, 500)['class_index'], -1)

    def test_invalid_signal_and_incomplete_window(self):
        for value in (0, np.nan, np.inf):
            with self.assertRaises(ValueError):
                ssvep.preprocess_ssvep(np.full((1250, 3), value), 500, [0, 1, 2])
        with self.assertRaises(ValueError):
            ssvep.fbcca_ssvep_recognize(np.ones((200, 3)), 500)

    def test_reference_and_filter_time_axis(self):
        rng = np.random.default_rng(0)
        data = rng.normal(size=(1250, 5))
        expected = data[:, :3] - data[:, [3, 4]].mean(axis=1, keepdims=True)
        b, a = signal.iirnotch(50, 30, fs=500)
        expected = signal.filtfilt(b, a, expected, axis=0)
        sos = signal.butter(5, [0.5, 50], fs=500, btype='bandpass', output='sos')
        expected = signal.sosfiltfilt(sos, expected, axis=0)
        actual = ssvep.preprocess_ssvep(data, 500, [0, 1, 2], [3, 4])
        np.testing.assert_allclose(actual, expected, atol=1e-6, rtol=1e-5)

    def test_rank_deficient_channels(self):
        t = np.arange(1250) / 500
        data = np.column_stack([np.sin(2 * np.pi * ssvep.DEFAULT_FREQS[0] * t)] * 3)
        result = ssvep.fbcca_ssvep_recognize(data, 500)
        self.assertEqual(result['class_index'], 0)
        self.assertTrue(np.isfinite(result['raw_scores']).all())

    def test_mapping_and_gate(self):
        self.assertEqual(ssvep.channel_indices(['ACC', 'O2', 'Oz', 'O1']), [3, 2, 1])
        self.assertEqual(ssvep.channel_indices(['CH1', 'CH2'], '2'), [1])
        with self.assertRaises(ValueError):
            ssvep.channel_indices(['CH1', 'CH2'])
        choices = [{'choice_id': 'a', 'ssvep': {'frequency': 9.5}}, {'choice_id': 'b'}]
        self.assertEqual(ssvep.choice_frequencies(choices), [9.5, 11.2])
        with self.assertRaises(ValueError):
            ssvep.choice_frequencies([{'ssvep_frequency': 10}] * 2)
        gate = ssvep.VoteGate(3.5, 2.5, 0.5)
        votes = [
            {'class_index': 0, 'confidence': 0.2, 'accepted': True},
            {'class_index': -1, 'confidence': 0.0, 'accepted': False},
            {'class_index': 0, 'confidence': 0.3, 'accepted': True},
        ]
        self.assertIsNone(gate.update(votes[0]))
        self.assertIsNone(gate.update(votes[1]))
        self.assertEqual(gate.update(votes[2])['class_index'], 0)
        gate.reset()
        self.assertIsNone(gate.update(votes[0]))  # Same index allowed again in next round.

    def test_submission_uses_snapshot_id_and_version(self):
        state = {'state_version': 9, 'choices': [{'choice_id': 'current-b'}]}
        with patch('ssvep.api', return_value={}) as api:
            ssvep.send_choice_idx('session', 0, ssvep.DEFAULT_FREQS[0], 0.7, state)
        payload = api.call_args.args[1]
        self.assertEqual(payload['choice_id'], 'current-b')
        self.assertEqual(payload['expected_state_version'], 9)
        self.assertNotIn('client_seq', payload)


if __name__ == '__main__':
    unittest.main()
