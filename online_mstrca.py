"""Online msTRCA for phase-aligned SSVEP trials, with one model per subband.

The TRCA update, five correlation terms and CIR design follow Ze Wang et al.
(doi:10.1109/JBHI.2026.3689883) and the authors' MATLAB code at b87ac31:
https://github.com/pikipity/Online-Adaptation-Framework-of-CA-based-SSVEP-Spatial-Filtering-Methods

Copyright (c) 2026 Ze Wang

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

from dataclasses import dataclass

import numpy as np
from scipy import linalg, signal

from ssvep_signal import cca_corr, filterbank


def _cir_design(frequency, phase, fs, n, refresh_hz):
    """Common impulse-response design, using the paper's 8 Hz time basis."""
    samples = np.arange(n)
    angle = 2 * np.pi * frequency * samples / fs + phase
    frame_count = int(np.floor(n * refresh_hz / fs))
    frames = np.floor(fs / refresh_hz * np.arange(max(1, frame_count)) + 0.5).astype(int)
    held = np.cos(angle[frames[np.searchsorted(frames, samples, side="right") - 1]]) + 1
    pulse = np.zeros(n)
    min_spacing = int(np.floor(0.9 * fs / frequency))
    last = -min_spacing
    for sample in samples:
        if angle[sample] % (2 * np.pi) >= 0.4 * np.pi:
            last = sample - min_spacing
        elif sample - last >= min_spacing:
            pulse[sample] = 2 if held[sample] > 1 else held[sample]
            last = sample

    ir_length = int(np.floor(1.05 * fs / 8 + 0.5))
    design = np.zeros((ir_length, n))
    for row in range(min(ir_length, n)):
        delay = int(np.ceil(8 / frequency * (row + 1))) - 1
        if delay >= ir_length or delay >= n:
            continue
        design[row, delay:] = pulse[:n - delay]
        design[row, :row] = 0
        if row:
            design[row, design[row - 1] != 0] = 0
    return design


def _leading_filter(numerator, covariance):
    """Solve Fw = lambda Kw in the measured range of a PSD covariance."""
    values, vectors = linalg.eigh(covariance)
    keep = values > max(values[-1], 0) * len(values) * np.finfo(float).eps
    if not np.any(keep):
        raise ValueError("EEG covariance has zero rank")
    whitening = vectors[:, keep] / np.sqrt(values[keep])
    projected = whitening.T @ numerator @ whitening
    last = len(projected) - 1
    _, filters = linalg.eigh(projected, subset_by_index=(last, last))
    weight = whitening @ filters[:, 0]
    return weight / np.linalg.norm(weight)


def _corr(x, y):
    x, y = x - x.mean(), y - y.mean()
    norm = np.linalg.norm(x) * np.linalg.norm(y)
    return float(np.clip((x @ y) / norm, -1, 1)) if norm else 0.0


@dataclass
class _BandState:
    class_sums: np.ndarray
    f_cov: np.ndarray
    k_cov: np.ndarray
    trca_filter: np.ndarray | None = None
    cir_filter: np.ndarray | None = None
    generated_eeg: np.ndarray | None = None
    generated_template: np.ndarray | None = None


class OnlineMsTRCA:
    """Score without changing state, then learn once from a confirmed prediction."""

    def __init__(self, frequencies, phases, fs, n_samples, n_channels, refresh_hz=60):
        self.frequencies = tuple(frequencies)
        phases = tuple(phases)
        if (len(self.frequencies) < 2 or len(phases) != len(self.frequencies)
                or len(set(self.frequencies)) != len(self.frequencies)
                or not np.isfinite((fs, refresh_hz, *self.frequencies, *phases)).all()
                or fs <= 180 or not 1 <= refresh_hz <= fs
                or any(not 6 <= f <= 50 or f >= fs / 6 for f in self.frequencies)):
            raise ValueError("Invalid Online msTRCA frequencies, phases or sample/display rate")
        if n_samples < 64 or n_channels < 1:
            raise ValueError("Online msTRCA requires a full EEG epoch with channels")
        self.shape = (n_samples, n_channels)
        self.weights, self.filters = filterbank(fs)
        samples = np.arange(n_samples) / fs
        self.references = []
        self.designs = []
        self.extended_designs = []
        # Reuse H H^T for each represented class when fitting the CIR.
        self.design_covariances = []
        for frequency, phase in zip(self.frequencies, phases):
            angle = 2 * np.pi * frequency * samples + phase
            self.references.append(np.column_stack([
                fn(harmonic * angle)
                for harmonic in (1, 2, 3)
                for fn in (np.sin, np.cos)
            ]))
            design = _cir_design(frequency, phase, fs, n_samples, refresh_hz)
            period = int(fs / frequency)
            extended = _cir_design(frequency, phase, fs, n_samples + period, refresh_hz)
            self.designs.append(design)
            self.extended_designs.append(extended[:, period:])
            self.design_covariances.append(design @ design.T)

        n_classes = len(self.frequencies)
        self.bands = [
            _BandState(np.zeros((n_classes, *self.shape)),
                       np.zeros((n_channels, n_channels)),
                       np.zeros((n_channels, n_channels)))
            for _ in self.filters
        ]
        self.class_counts = np.zeros(n_classes, dtype=int)
        self.updates = 0

    def score(self, eeg):
        """Return per-target scores and the subband epochs for an optional update."""
        eeg = np.asarray(eeg, dtype=float)
        if eeg.shape != self.shape or not np.isfinite(eeg).all():
            raise ValueError(f"Online msTRCA requires a finite epoch of shape {self.shape}")
        epochs = self._filter_bands(eeg)
        return self._score_bands(epochs, slice(None)), epochs

    def score_partial(self, segments):
        """Combine scores from separately filtered segments at their original offsets."""
        scores = np.zeros(len(self.frequencies))
        total = 0
        for offset, eeg in segments:
            length = len(eeg)
            if (eeg.shape != (length, self.shape[1]) or not 0 <= offset <= self.shape[0] - length
                    or not np.isfinite(eeg).all()):
                raise ValueError("Invalid Online msTRCA segment")
            scores += length * self._score_bands(self._filter_bands(eeg), slice(offset, offset + length))
            total += length
        if not total:
            raise ValueError("No EEG segments to classify")
        return scores / total

    def score_short(self, segments):
        """Match the fundamental when the available pieces are too short to bandpass."""
        eeg = np.concatenate([data for _, data in segments])
        indices = np.concatenate([np.arange(offset, offset + len(data)) for offset, data in segments])
        eeg = eeg - eeg.mean(axis=0)
        energy = np.sum(eeg ** 2)
        if len(eeg) < 3 or energy <= 0 or not np.isfinite(energy):
            raise ValueError("Too few varying EEG samples for a frequency estimate")
        scores = []
        for reference in self.references:
            fundamental = reference[indices, :2]
            fundamental -= fundamental.mean(axis=0)
            target = fundamental.T @ eeg
            covariance = fundamental.T @ fundamental + 0.05 * len(eeg) * np.eye(2)
            weights = linalg.solve(covariance, target, assume_a="pos")
            scores.append(np.sum(target * weights) / energy)
        return np.asarray(scores)

    def _filter_bands(self, eeg):
        return [signal.sosfiltfilt(sos, eeg, axis=0) for sos in self.filters]

    def _score_bands(self, epochs, timeline):
        scores = np.zeros(len(self.frequencies))
        for weight, band, epoch in zip(self.weights, self.bands, epochs):
            correlations = np.array([cca_corr(epoch, ref[timeline]) for ref in self.references])
            scores += weight * correlations**2
            if band.trca_filter is None:
                continue
            trca = epoch @ band.trca_filter
            cir = epoch @ band.cir_filter
            for index, ref in enumerate(self.references):
                trca_template = (band.class_sums[index] + band.generated_eeg[index]) @ band.trca_filter
                r3 = _corr(trca, trca_template[timeline])
                r4 = cca_corr(trca[:, None], ref[timeline])
                r5 = _corr(cir, band.generated_template[index, timeline])
                r6 = cca_corr(cir[:, None], ref[timeline])
                scores[index] += weight * (r3 * abs(r3) + r4**2 + r5 * abs(r5) + r6**2)

        # Positive rescaling only; argmax is the authors' five-term r_6.
        scores /= self.weights.sum() * (5 if self.updates else 1)
        return scores

    def update(self, epochs, predicted_index):
        """Accumulate class sums, update TRCA and fit cross-stimulus CIR templates."""
        if not 0 <= predicted_index < len(self.frequencies):
            raise ValueError("Online msTRCA prediction is out of range")
        if len(epochs) != len(self.bands) or any(
            epoch.shape != self.shape or not np.isfinite(epoch).all() for epoch in epochs
        ):
            raise ValueError("Online msTRCA update needs one full epoch per subband")
        counts = self.class_counts.copy()
        counts[predicted_index] += 1
        observed = np.flatnonzero(counts)
        design_inv = linalg.pinvh(sum(self.design_covariances[i] for i in observed))

        updated = []
        for band, epoch in zip(self.bands, epochs):
            class_sums = band.class_sums.copy()
            previous = class_sums[predicted_index]
            cross = previous.T @ epoch
            energy = epoch.T @ epoch
            f_cov = band.f_cov + cross + cross.T + energy
            k_cov = band.k_cov + energy
            class_sums[predicted_index] += epoch
            trca_filter = _leading_filter(f_cov, k_cov)

            # Least-squares CIR (unregularized variant in test_online_mstrca.m).
            # Eliminating its temporal weights gives the fixed-point eigensolve
            # of the alternating fit in cal_ir.m.
            design_eeg = sum(self.designs[i] @ class_sums[i] for i in observed)
            channel_ir = design_inv @ design_eeg
            eeg_cov = sum(class_sums[i].T @ class_sums[i] for i in observed)
            cir_filter = _leading_filter(design_eeg.T @ channel_ir, eeg_cov)
            generated_eeg = np.array([design.T @ channel_ir for design in self.extended_designs])
            generated_template = generated_eeg @ cir_filter
            updated.append(_BandState(class_sums, f_cov, k_cov, trca_filter, cir_filter,
                                      generated_eeg, generated_template))
        self.bands = updated
        self.class_counts = counts
        self.updates += 1
