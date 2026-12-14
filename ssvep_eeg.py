"""CGX LSL stream selection and timestamp-aligned EEG extraction."""

from dataclasses import dataclass
import math
import socket
import time

import numpy as np

POSTERIOR = ("O1", "OZ", "O2", "PZ")


def channel_indices(labels, requested=None):
    """Resolve labels, or explicit 1-based indices when LSL omits labels."""
    normalized = [label.strip().upper() for label in labels]
    tokens = requested.split(",") if requested else [s for s in POSTERIOR if s in normalized]
    result = []
    for token in tokens:
        token = token.strip().upper()
        if token.isdigit():
            index = int(token) - 1
        elif normalized.count(token) == 1:
            index = normalized.index(token)
        else:
            raise ValueError(f"Missing/ambiguous channel {token!r}; available: {labels}")
        if not 0 <= index < len(labels):
            raise ValueError(f"Channel {token} out of range")
        if index not in result:
            result.append(index)
    if not result:
        raise ValueError(f"No posterior labels found in {labels}. Set --channels using confirmed CGX labels or 1-based indices.")
    return result


def select_eeg_streams(streams, stream_name=None, hostname=None):
    """Resolve EEG streams and disambiguate duplicate outlet names.

    CGX Acquisition may leave a stale outlet on another host (especially after
    moving the USB dongle / restarting the app), producing two EEG streams with
    the same name.  Prefer an explicit hostname; otherwise prefer the local host
    when exactly one candidate is local.
    """
    eeg = [s for s in streams if str(s.type()).upper() == "EEG"]
    candidates = (
        [s for s in eeg if s.name() == stream_name]
        if stream_name
        else [s for s in eeg if "CGX" in s.name().upper()]
    )
    if hostname:
        candidates = [
            s for s in candidates
            if str(s.hostname()).lower() == hostname.lower()
        ]
    elif len(candidates) > 1:
        local = socket.gethostname().lower()
        local_candidates = [
            s for s in candidates
            if str(s.hostname()).lower() == local
        ]
        if len(local_candidates) == 1:
            print(
                f"[LSL] multiple EEG streams match; selecting local host "
                f"{local!r} out of {[str(s.hostname()) for s in candidates]}",
                flush=True,
            )
            candidates = local_candidates
    return eeg, candidates


@dataclass(frozen=True)
class EegWindow:
    segments: tuple[tuple[int, np.ndarray], ...] = ()
    complete: bool = False
    reason: str = ""

    @property
    def n_samples(self):
        return sum(len(samples) for _, samples in self.segments)


def extract_epoch(chunk, timestamps, start, fs, n_samples, max_gap):
    """Keep EEG inside the stimulated window and retain each segment's time offset."""
    data = np.asarray(chunk, dtype=float)
    times = np.asarray(timestamps, dtype=float)
    if not len(times):
        return EegWindow(reason="no EEG")
    if data.ndim != 2 or times.ndim != 1 or len(data) != len(times):
        return EegWindow(reason="invalid LSL sample/timestamp counts")

    # CGX may give a whole USB burst identical or closely spaced timestamps.
    # Estimate the normal inter-burst interval from forward clock steps.
    dt = np.diff(times)
    nominal = 1 / fs
    steps = dt[(dt >= 0.75 * nominal) & (dt <= max_gap)]
    typical = np.median(steps) if len(steps) else nominal
    burst_timestamps = typical > 1.5 * nominal
    split_gap = min(max_gap, 3 * typical if burst_timestamps else 1.5 * nominal)

    in_window = np.flatnonzero(
        (times >= start) & (times < start + n_samples / fs) & np.isfinite(data).all(axis=1)
    )
    if not len(in_window):
        return EegWindow(reason="no usable EEG inside the stimulus window")
    steps = np.diff(times[in_window])
    breaks = np.flatnonzero((np.diff(in_window) != 1) | (steps < 0) | (steps > split_gap)) + 1

    if not len(breaks) and len(in_window) >= n_samples:
        return EegWindow(((0, data[in_window[:n_samples]]),), complete=True)

    segments = []
    next_offset = 0
    for indices in np.split(in_window, breaks):
        offset = max(0, round((times[indices[0]] - start) * fs))
        # Do not count the same part of the timeline twice after a clock reversal.
        skip = max(0, next_offset - offset)
        offset += skip
        samples = data[indices[skip:skip + max(0, n_samples - offset)]]
        if len(samples):
            segments.append((offset, samples))
            next_offset = offset + len(samples)
    return EegWindow(tuple(segments), reason="EEG gap or incomplete window")


class CgxEeg:
    def __init__(self, stream_name, hostname, channels, references, window, max_gap):
        from pylsl import StreamInlet, resolve_streams
        from pylsl.util import LostError

        eeg, candidates = select_eeg_streams(resolve_streams(wait_time=3), stream_name, hostname)
        if len(candidates) != 1:
            raise RuntimeError(f"Expected one CGX EEG stream, matched {len(candidates)}; "
                               f"available: {[(s.name(), s.hostname()) for s in eeg]}")
        stream = candidates[0]
        self.fs = float(stream.nominal_srate())
        if not math.isfinite(self.fs) or self.fs <= 180:
            raise ValueError(f"Online msTRCA requires EEG sampling above 180 Hz, found {self.fs:g}")
        self.n_samples = round(self.fs * window)
        self.max_gap = max_gap
        self.buffer_seconds = math.ceil(window + 8)
        self.lost_error = LostError
        self.inlet = StreamInlet(stream, max_buflen=self.buffer_seconds, recover=True)
        try:
            self.inlet.open_stream(timeout=5)
            info = self.inlet.info(timeout=5)
            channel = info.desc().child("channels").child("channel")
            self.labels = []
            for index in range(info.channel_count()):
                self.labels.append(channel.child_value("label") or f"CH{index + 1}")
                channel = channel.next_sibling("channel")
            self.channels = channel_indices(self.labels, channels)
            self.references = channel_indices(self.labels, references) if references else None
            self.correction = self.inlet.time_correction(timeout=5)
        except Exception:
            self.close()
            raise
        print(f"[LSL] {stream.name()} | {self.fs:g} Hz | "
              f"{', '.join(self.labels[i] for i in self.channels)} | {self.n_samples} samples", flush=True)

    def read(self, start, extra_wait=0):
        """Drain buffered samples, then allow a bounded wait for a late tail."""
        max_samples = math.ceil(self.fs * self.buffer_seconds)
        chunk, timestamps = [], []
        lost = False
        target = start + (self.n_samples - 1) / self.fs
        try:
            chunk, timestamps = self.inlet.pull_chunk(timeout=0, max_samples=max_samples)
            wait_until = time.monotonic() + extra_wait
            while not len(timestamps) or timestamps[-1] + self.correction < target:
                remaining = wait_until - time.monotonic()
                if remaining <= 0:
                    break
                late, late_times = self.inlet.pull_chunk(timeout=remaining, max_samples=max_samples,
                                                         min_samples=1)
                chunk.extend(late)
                timestamps.extend(late_times)
        except self.lost_error:
            lost = True
        corrected = np.asarray(timestamps, dtype=float) + self.correction
        data = np.asarray(chunk, dtype=float)
        if data.ndim == 2 and data.shape[1] == len(self.labels):
            montage = data[:, self.channels]
            if self.references:
                montage = montage - data[:, self.references].mean(axis=1, keepdims=True)
        else:
            montage = np.empty((0, len(self.channels)))
        window = extract_epoch(montage, corrected, start, self.fs, self.n_samples, self.max_gap)
        if lost:
            return EegWindow(window.segments, window.complete, "LSL source disconnected")
        return window

    def close(self):
        self.inlet.close_stream()
