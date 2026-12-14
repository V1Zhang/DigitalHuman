"""Signal processing shared by FBCCA and Online msTRCA."""

import numpy as np
from scipy import signal


def preprocess_ssvep(data_raw, fs, channels, references=None, labels=None):
    """可选参考通道均值、50Hz notch Q=30、0.5-50Hz 带通 order 5。

    Default keeps CGX acquisition reference. DSI's numbered channels are NOT
    CGX's montage. Averaging two references is not a whole-head common average.
    """
    data = np.asarray(data_raw, dtype=np.float64)
    if data.ndim != 2 or fs <= 180:
        raise ValueError("Expected time x channels and sampling rate > 180 Hz")
    used = sorted(set(channels) | set(references or []))
    if not np.isfinite(data[:, used]).all():
        raise ValueError("NaN/Inf in EEG/reference channels")
    selected = data[:, channels].copy()
    if references:
        selected -= data[:, references].mean(axis=1, keepdims=True)
    flat_mask = np.ptp(selected, axis=0) <= np.finfo(float).eps
    if np.any(flat_mask):
        # 指出具体是哪一路恒定，便于查电极接触/通道映射
        names = [
            (labels[channels[i]] if labels and channels[i] < len(labels) else f"CH{channels[i] + 1}")
            for i in np.flatnonzero(flat_mask)
        ]
        raise ValueError(
            "Flat/zero channel: " + ",".join(names) +
            " (check contact and channel mapping)"
        )
    return filter_eeg(selected, fs)


def filter_eeg(eeg, fs):
    """Apply the notch and broad bandpass to one continuous EEG segment."""
    b, a = signal.iirnotch(50, 30, fs=fs)
    selected = signal.filtfilt(b, a, eeg, axis=0)
    sos = signal.butter(5, [0.5, 50], fs=fs, btype="bandpass", output="sos")
    return signal.sosfiltfilt(sos, selected, axis=0)


def cca_corr(x, y):
    """Largest canonical correlation via rank-aware orthonormal bases."""
    def basis(data):
        centered = data - data.mean(axis=0, keepdims=True)
        u, s, _ = np.linalg.svd(centered, full_matrices=False)
        if not len(s) or s[0] == 0:
            return u[:, :0]
        return u[:, s > s[0] * max(centered.shape) * np.finfo(float).eps]
    qx, qy = basis(x), basis(y)
    if not qx.shape[1] or not qy.shape[1]:
        return 0.0
    return float(np.clip(np.linalg.svd(qx.T @ qy, compute_uv=False)[0], 0, 1))


def filterbank(fs):
    weights = np.arange(1, 5, dtype=float) ** -1.25 + 0.25
    filters = [signal.butter(4, [low, 50], fs=fs, btype="bandpass", output="sos")
               for low in (6, 11, 16, 21)]
    return weights, filters
