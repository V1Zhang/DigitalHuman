"""CGX LSL -> multichannel FBCCA -> browser choice. Arrays: time x channels.

Default mode is ``trial``: one `trial_start` marker from the stimulus tool
defines a fixed 5 s epoch, which is classified exactly once and locked until
the next marker.  ``--mode continuous`` preserves the legacy sliding-window
VoteGate implementation for comparison/regression.
"""
import argparse
import csv
from collections import deque
import json
import os
import socket
import threading
import time

os.environ.setdefault("LSL_LOG_LEVEL", "warning")
import numpy as np
import requests
from scipy import signal

SERVER_BASE = "http://127.0.0.1:8010"
DEFAULT_FREQS = (12.8, 11.2, 8.8)
POSTERIOR = ("O1", "OZ", "O2", "PZ")
ANSI_GREEN = "\033[92m"
ANSI_RESET = "\033[0m"


def enable_ansi_colors():
    if os.name != "nt":
        return
    try:
        import ctypes
        handle = ctypes.windll.kernel32.GetStdHandle(-11)  # stdout
        mode = ctypes.c_uint()
        if ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            ctypes.windll.kernel32.SetConsoleMode(handle, mode.value | 0x0004)
    except (AttributeError, OSError):
        pass


def print_vote(message):
    if os.name == "nt":
        try:
            import ctypes
            handle = ctypes.windll.kernel32.GetStdHandle(-11)  # stdout
            ctypes.windll.kernel32.SetConsoleTextAttribute(handle, 10)  # bright green
            print(message, flush=True)
            ctypes.windll.kernel32.SetConsoleTextAttribute(handle, 7)  # default gray
            return
        except (AttributeError, OSError):
            pass
    print(f"{ANSI_GREEN}{message}{ANSI_RESET}", flush=True)


def api(path, payload=None, timeout=8.0):
    response = (requests.get(SERVER_BASE + path, timeout=timeout) if payload is None
                else requests.post(SERVER_BASE + path, json=payload, timeout=timeout))
    response.raise_for_status()
    body = response.json()
    if body.get("code", 0) != 0:
        raise RuntimeError(f"{path}: {body.get('msg', body)}")
    return body["data"]


def get_active_session():
    session = api("/api/sessions")["active_sessionid"]
    if session is None or session == "":
        raise RuntimeError("Open the dashboard and connect an avatar session first.")
    return session


def init_choice(session_id, graph_id="daily_chat"):
    return api("/choice/init", {"sessionid": session_id, "graph_id": graph_id})


def fetch_state(session_id, timeout=8.0):
    return api("/choice/state", {"sessionid": session_id}, timeout=timeout)


def choice_frequencies(choices):
    """Same frequency resolution and index order as web/client.js."""
    frequencies = []
    for i, choice in enumerate(choices):
        configured = (choice.get("ssvep") or {}).get("frequency") or choice.get("ssvep_frequency")
        try:
            frequency = float(configured)
        except (ValueError, TypeError):
            frequency = 0
        frequencies.append(frequency if np.isfinite(frequency) and frequency > 0
                           else DEFAULT_FREQS[i % len(DEFAULT_FREQS)])
    if len(set(frequencies)) != len(frequencies):
        raise ValueError("Duplicate choice frequencies cannot be distinguished.")
    return frequencies


def parse_frequencies(text):
    frequencies = [float(token.strip()) for token in text.split(",") if token.strip()]
    if not frequencies or any(not np.isfinite(f) or f <= 0 for f in frequencies):
        raise ValueError("Frequencies must be positive finite numbers")
    if len(set(frequencies)) != len(frequencies):
        raise ValueError("Duplicate frequencies cannot be distinguished")
    return frequencies


def state_key(state):
    choices = state.get("choices", [])
    return (state.get("graph_id"), state.get("state_version"),
            tuple(c["choice_id"] for c in choices), tuple(choice_frequencies(choices)))


def send_choice_idx(session_id, idx, recognize_freq, conf, state, timeout=8.0):
    choices = state["choices"]
    if not 0 <= idx < len(choices):
        raise ValueError("Choice index out of range")
    print(f"SELECT {choices[idx]['choice_id']}: {recognize_freq:g} Hz, score={conf:.3f}")
    # Server allocates sequence to avoid collision with browser client_seq.
    return api("/choice/select", {
        "sessionid": session_id, "choice_id": choices[idx]["choice_id"],
        "interrupt": True, "expected_state_version": state["state_version"],
    }, timeout=timeout)


class StatePoller(threading.Thread):
    """Keep a fresh /choice/state snapshot off the acquisition thread.

    The EEG loop must never block in requests while a 5 s trial is being
    collected. This thread is the only place that polls the backend; the
    trial loop reads ``snapshot()``.
    """

    def __init__(self, session_id, interval=0.5, timeout=0.8):
        super().__init__(name="choice-state-poller", daemon=True)
        self.session_id = session_id
        self.interval = interval
        self.timeout = timeout
        self._lock = threading.Lock()
        self._state = None
        self._error = None
        self._stop_event = threading.Event()

    def run(self):
        while not self._stop_event.is_set():
            try:
                state = fetch_state(self.session_id, timeout=self.timeout)
                with self._lock:
                    self._state = state
                    self._error = None
            except Exception as exc:  # backend may be down; keep the last state
                with self._lock:
                    self._error = str(exc)
            self._stop_event.wait(self.interval)

    def snapshot(self):
        with self._lock:
            return self._state, self._error

    def stop(self):
        self._stop_event.set()
        self.join(timeout=1.5)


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


def preprocess_ssvep(data_raw, fs, channels, references=None):
    """Optional named reference mean, 50Hz notch Q=30, 0.5-50Hz BP order 5.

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
    if np.any(np.ptp(selected, axis=0) <= np.finfo(float).eps):
        raise ValueError("Flat/zero channel: check contact and channel mapping")
    b, a = signal.iirnotch(50, 30, fs=fs)
    selected = signal.filtfilt(b, a, selected, axis=0)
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


def fbcca_ssvep_recognize(eeg_data, fs, window_duration=2.5,
                          conf_threshold=0.18, harmonics=3,
                          stim_freqs=DEFAULT_FREQS, margin_threshold=0.15):
    n = round(fs * window_duration)
    data = np.asarray(eeg_data, dtype=float)
    if data.ndim == 1:
        data = data[:, None]
    if data.ndim != 2 or len(data) < n or not np.isfinite(data).all():
        raise ValueError("Need a full finite time x channels window")
    if fs <= 180 or not stim_freqs or any(f <= 0 or f * harmonics >= fs / 2 for f in stim_freqs):
        raise ValueError("Invalid sampling rate or stimulus/harmonic frequencies")
    data = data[-n:]
    t = np.arange(n) / fs
    refs = [np.column_stack([fn(2 * np.pi * f * h * t)
                             for h in range(1, harmonics + 1)
                             for fn in (np.sin, np.cos)]) for f in stim_freqs]
    weights = np.arange(1, 5, dtype=float) ** -1.25 + 0.25
    scores = np.zeros(len(stim_freqs))
    for weight, low in zip(weights, (6, 11, 16, 21)):
        sos = signal.butter(4, [low, 50], fs=fs, btype="bandpass", output="sos")
        filtered = signal.sosfiltfilt(sos, data, axis=0)
        scores += weight * np.array([cca_corr(filtered, ref) ** 2 for ref in refs])
    scores /= weights.sum()  # [0,1] correlation score, not a probability.
    best = int(np.argmax(scores))
    confidence = float(scores[best])
    second = float(np.partition(scores, -2)[-2]) if len(scores) > 1 else 0
    margin = (confidence - second) / max(confidence, 1e-12)
    accepted = confidence >= conf_threshold and margin >= margin_threshold
    reject_reasons = []
    if confidence < conf_threshold:
        reject_reasons.append(f"score<{conf_threshold:g}")
    if margin < margin_threshold:
        reject_reasons.append(f"margin<{margin_threshold:g}")
    return {"class_index": best if accepted else -1,
            "selected_option": f"opt{best}_{stim_freqs[best]}Hz" if accepted else "unknown",
            "confidence": confidence, "margin": margin,
            "stim_frequency": stim_freqs[best], "raw_scores": scores,
            "accepted": accepted, "reject_reasons": reject_reasons}


def channel_quality_note(stds, labels):
    stds = np.asarray(stds, dtype=float)
    good = stds[np.isfinite(stds) & (stds > 0)]
    if len(good) < 2:
        return ""
    median = float(np.median(good))
    noisy = [labels[i] for i, value in enumerate(stds) if np.isfinite(value) and value > median * 3]
    flat = [labels[i] for i, value in enumerate(stds) if np.isfinite(value) and value < median / 10]
    notes = []
    if noisy:
        notes.append("high-std " + ",".join(noisy))
    if flat:
        notes.append("low-std " + ",".join(flat))
    return " quality=" + ";".join(notes) if notes else ""


class RunStats:
    def __init__(self, frequencies):
        self.frequencies = list(frequencies)
        self.rows = []
        self.counts = {-1: 0}
        self.counts.update({i: 0 for i in range(len(self.frequencies))})

    def add(self, result, stds):
        row = {
            "time": time.time(),
            "index": int(result["class_index"]),
            "best_frequency": float(result["stim_frequency"]),
            "score": float(result["confidence"]),
            "margin": float(result["margin"]),
            "scores": np.asarray(result["raw_scores"], dtype=float).copy(),
            "stds": np.asarray(stds, dtype=float).copy(),
            "accepted": bool(result["accepted"]),
            "reject_reasons": ",".join(result["reject_reasons"]),
        }
        self.rows.append(row)
        self.counts[row["index"]] = self.counts.get(row["index"], 0) + 1

    def summary(self):
        if not self.rows:
            return "No classified EEG windows yet."
        scores = np.array([row["score"] for row in self.rows])
        margins = np.array([row["margin"] for row in self.rows])
        score_matrix = np.vstack([row["scores"] for row in self.rows])
        best_indices = np.argmax(score_matrix, axis=1)
        best_counts = np.bincount(best_indices, minlength=len(self.frequencies))
        accepted = sum(row["accepted"] for row in self.rows)
        lines = [
            f"windows={len(self.rows)} accepted={accepted}",
            "accepted_index_counts=" + str({k: v for k, v in self.counts.items() if v}),
            "best_freq_counts=" + str({f"{self.frequencies[i]:g}Hz": int(best_counts[i])
                                       for i in range(len(self.frequencies)) if best_counts[i]}),
            f"score p50/p90/max={np.percentile(scores, [50, 90, 100]).round(3)}",
            f"margin p50/p90/max={np.percentile(margins, [50, 90, 100]).round(3)}",
            "mean_scores=" + str(np.mean(score_matrix, axis=0).round(3)),
        ]
        return " | ".join(lines)

    def write_csv(self, path, labels):
        if not self.rows:
            return
        with open(path, "w", newline="", encoding="utf-8") as handle:
            fieldnames = ["time", "index", "best_frequency", "score", "margin",
                          "accepted", "reject_reasons"]
            fieldnames += [f"score_{frequency:g}Hz" for frequency in self.frequencies]
            fieldnames += [f"std_{label}" for label in labels]
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            for row in self.rows:
                output = {key: row[key] for key in fieldnames if key in row}
                for frequency, value in zip(self.frequencies, row["scores"]):
                    output[f"score_{frequency:g}Hz"] = value
                for label, value in zip(labels, row["stds"]):
                    output[f"std_{label}"] = value
                writer.writerow(output)


def timestamp_discontinuity(previous, current, gap_seconds=0.25):
    """Detect clock reversal/long interruption, not transport batching.

    CGX timestamps can track delivery bursts rather than the 2 ms ADC cadence.
    Equal timestamps are allowed; EEG remains ordered at nominal_srate.
    This does not prove hardware packet continuity.
    """
    if not np.isfinite(current):
        raise ValueError("LSL returned a non-finite timestamp")
    return previous is not None and (current < previous or current - previous > gap_seconds)


class VoteGate:
    def __init__(self, vote_duration=3.5, window_duration=2.5, step_duration=0.5):
        self.target_windows = max(1, int(np.floor((vote_duration - window_duration) / step_duration)) + 1)
        self.reset()

    def reset(self):
        self.count = 0
        self.weights = {}

    def update(self, result):
        self.count += 1
        index = int(result["class_index"])
        if result["accepted"] and index >= 0:
            self.weights[index] = self.weights.get(index, 0.0) + float(result["confidence"])
        if self.count < self.target_windows:
            return None
        if not self.weights:
            self.reset()
            return {"class_index": -1, "confidence": 0.0, "accepted": False}
        best = max(self.weights, key=self.weights.get)
        score = self.weights[best]
        self.reset()
        return {"class_index": best, "confidence": score, "accepted": True}


def select_eeg_streams(streams, stream_name=None, hostname=None):
    """Resolve EEG streams and disambiguate duplicate outlet names.

    CGX Acquisition may leave a stale outlet on another host (especially after
    moving the USB dongle / restarting the app), producing two EEG streams with
    the same name and even the same source_id.  Prefer an explicit hostname;
    otherwise prefer the local host when exactly one candidate is local.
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


def run_trial_mode(args):
    """Marker-driven single-epoch mode for the real 5 s selection task.

    One ``trial_start`` marker defines a fixed epoch.  At the deadline the
    last complete epoch is classified exactly once; there is no sliding
    VoteGate in this path.
    """
    from pylsl import StreamInlet, local_clock, resolve_streams

    print("[mode] trial: marker-driven single 5 s epoch", flush=True)
    streams = resolve_streams(wait_time=8)
    eeg_streams, eeg_candidates = select_eeg_streams(
        streams, args.stream_name, args.hostname
    )
    if len(eeg_candidates) != 1:
        raise RuntimeError(
            "Select --stream-name/--hostname from EEG streams: "
            f"{[(s.name(), str(s.hostname())) for s in eeg_streams]}"
        )

    marker_type = args.marker_type.lower()
    marker_name = args.marker_stream.lower()
    marker_candidates = [
        s for s in streams
        if s.type().lower() == marker_type and marker_name in s.name().lower()
    ]
    if len(marker_candidates) != 1:
        available = [
            (s.name(), s.type()) for s in streams
            if s.type().lower() == marker_type
        ]
        raise RuntimeError(
            f"No unique {args.marker_type!r} stream containing "
            f"{args.marker_stream!r}; available: {available}. "
            "Start tools/ssvep_marker_server.py and the stimulus page first."
        )

    eeg_inlet = StreamInlet(eeg_candidates[0], max_buflen=15, recover=True)
    marker_inlet = StreamInlet(marker_candidates[0], max_buflen=60, recover=True)
    poller = None
    try:
        info = eeg_inlet.info(timeout=5)
        fs, count = float(info.nominal_srate()), info.channel_count()
        if not np.isfinite(fs) or fs <= 180:
            raise ValueError(f"Invalid CGX nominal sample rate: {fs}")
        labels = []
        channel = info.desc().child("channels").child("channel")
        for i in range(count):
            labels.append(channel.child_value("label") or f"CH{i+1}")
            channel = channel.next_sibling()
        channels = channel_indices(labels, args.channels)
        references = channel_indices(labels, args.reference) if args.reference else None
        if len(channels) != 4:
            print(
                f"[trial] WARNING: {len(channels)} EEG channel(s) selected "
                f"({[labels[i] for i in channels]}); the calibrated 4-channel "
                "configuration expects O1/Oz/O2/Pz.",
                flush=True,
            )
        print(
            f"Stream={info.name()} fs={fs:g} Hz channels={count} "
            f"EEG={[labels[i] for i in channels]} "
            f"reference={args.reference or 'CGX acquisition reference'}",
            flush=True,
        )
        print(
            f"[trial] window={args.window:g}s threshold={args.threshold:g} "
            f"margin={args.margin:g} max_gap={args.max_gap * 1000:.1f}ms "
            f"min_window_fraction={args.min_window_fraction:g}",
            flush=True,
        )

        eeg_inlet.open_stream(timeout=5)
        marker_inlet.open_stream(timeout=5)
        try:
            eeg_correction = eeg_inlet.time_correction(timeout=5)
        except Exception as exc:
            eeg_correction = 0.0
            print(f"[trial] WARNING: EEG time_correction failed ({exc}); using 0", flush=True)
        try:
            marker_correction = marker_inlet.time_correction(timeout=5)
        except Exception as exc:
            marker_correction = 0.0
            print(f"[trial] WARNING: marker time_correction failed ({exc}); using 0", flush=True)

        frequency_override = getattr(args, "frequency_override", None)
        session = None
        state = None
        if not args.dry_run:
            session = get_active_session()
            state = fetch_state(session)
            if not state.get("initialized"):
                state = init_choice(session)
            poller = StatePoller(session, interval=0.5, timeout=args.http_timeout)
            poller.start()
        else:
            state = {
                "choices": [{"choice_id": str(i)} for i in range(3)],
                "state_version": 0,
            }

        try:
            if frequency_override:
                fallback_freqs = list(frequency_override)
            elif state and state.get("choices"):
                fallback_freqs = choice_frequencies(state["choices"])
            else:
                fallback_freqs = list(DEFAULT_FREQS)
        except ValueError as exc:
            raise RuntimeError(f"Cannot determine fallback frequencies: {exc}") from exc
        if len(fallback_freqs) != 3:
            print(
                f"[trial] WARNING: fallback has {len(fallback_freqs)} frequencies; "
                "trial_start.plan.actual_freqs should contain 3.",
                flush=True,
            )
        print(
            f"[trial] fallback_freqs={fallback_freqs}; waiting for trial_start markers",
            flush=True,
        )
        print(
            f"[trial] marker stream={marker_candidates[0].name()!r} "
            f"type={marker_candidates[0].type()!r}",
            flush=True,
        )

        win = float(args.window)
        maxlen = max(round(fs * 15.0), round(fs * win) + round(fs * 2.0))
        buffer = deque(maxlen=maxlen)
        buffer_ts = deque(maxlen=maxlen)
        run_stats = None
        trial = None
        last_eeg_ts = None
        latest_age = None
        received = marker_count = 0
        last_received = time.monotonic()
        status_start = last_received
        started_at = time.monotonic()
        summary_printed = False

        def parse_marker_freqs(payload):
            plan = payload.get("plan") if isinstance(payload, dict) else None
            raw = None
            if isinstance(plan, dict):
                raw = plan.get("actual_freqs")
            if raw is None and isinstance(payload, dict):
                raw = payload.get("actual_freqs")
            if raw is None:
                return None
            try:
                freqs = [float(x) for x in raw]
            except (TypeError, ValueError) as exc:
                raise ValueError(f"invalid marker actual_freqs: {raw!r}") from exc
            if len(freqs) != 3 or any(not np.isfinite(f) or f <= 0 for f in freqs):
                raise ValueError(f"actual_freqs must contain 3 positive values: {raw!r}")
            if len({round(f, 9) for f in freqs}) != 3:
                raise ValueError(f"actual_freqs must be distinct: {raw!r}")
            return freqs

        def reject_trial(reason):
            nonlocal trial
            if trial is not None:
                print(f"[trial {trial.get('id')}] REJECT: {reason}", flush=True)
            trial = None

        def handle_marker(payload, marker_ts):
            nonlocal trial, run_stats, marker_count
            if not isinstance(payload, dict) or not np.isfinite(marker_ts):
                return
            event = payload.get("event")
            marker_count += 1
            if event == "trial_start":
                if trial is not None:
                    print(
                        f"[trial] ignoring overlapping trial_start "
                        f"(active trial {trial.get('id')})",
                        flush=True,
                    )
                    return
                try:
                    freqs = parse_marker_freqs(payload)
                except ValueError as exc:
                    print(f"[trial] bad trial_start frequencies: {exc}", flush=True)
                    return
                if freqs is None:
                    freqs = list(fallback_freqs)
                    print(
                        "[trial] trial_start has no actual_freqs; "
                        f"using fallback {freqs}",
                        flush=True,
                    )
                onset = float(marker_ts) + float(marker_correction)
                trial = {
                    "id": payload.get("trial_id"),
                    "target": payload.get("target"),
                    "freqs": freqs,
                    "onset": onset,
                    "deadline": onset + win,
                }
                if run_stats is None:
                    run_stats = RunStats(freqs)
                elif not np.allclose(run_stats.frequencies, freqs,
                                     rtol=1e-4, atol=1e-6):
                    # Actual frequencies can vary by a few µHz with refresh
                    # timing; do not reset per-trial stats for that.
                    run_stats = RunStats(freqs)
                target = payload.get("target")
                target_text = "free" if target is None else str(target)
                print(
                    f"[trial {trial['id']}] start target={target_text} "
                    f"freqs={freqs} onset_local={onset:.6f} "
                    f"deadline_local={trial['deadline']:.6f}",
                    flush=True,
                )
            elif event in ("trial_abort", "session_stop", "session_end"):
                if trial is not None:
                    print(
                        f"[trial {trial.get('id')}] aborted by marker {event}",
                        flush=True,
                    )
                trial = None

        def commit_decision(idx, confidence, forced_reason=""):
            nonlocal trial
            if trial is None:
                return
            current_state = poller.snapshot()[0] if poller is not None else state
            if current_state is None:
                current_state = state
            if current_state is None:
                print(
                    f"[trial {trial.get('id')}] no backend state for selection mapping",
                    flush=True,
                )
                trial = None
                return
            choices = current_state.get("choices", [])
            if not choices:
                print(f"[trial {trial.get('id')}] backend returned no choices", flush=True)
                trial = None
                return
            idx = int(idx)
            if not 0 <= idx < len(choices):
                clipped = int(np.clip(args.fallback_index, 0, len(choices) - 1))
                print(
                    f"[trial {trial.get('id')}] index {idx} outside choices; "
                    f"clipping to fallback {clipped}",
                    flush=True,
                )
                idx = clipped
                forced_reason = (forced_reason + " + " if forced_reason else "") + "index_clipped"
            freqs = trial["freqs"]
            final_frequency = freqs[idx] if idx < len(freqs) else freqs[0]
            label = "FORCED SELECT" if forced_reason else "TRIAL SELECT"
            print_vote(
                f"{label}: index={idx} freq={final_frequency:g} "
                f"score={confidence:.3f} target={trial.get('target')} "
                f"reason={forced_reason or '-'}"
            )
            if args.dry_run:
                print("[trial] DRY RUN: no choice submitted.", flush=True)
            else:
                try:
                    send_choice_idx(
                        session,
                        idx,
                        final_frequency,
                        confidence,
                        current_state,
                        timeout=args.http_timeout,
                    )
                except (requests.RequestException, RuntimeError, ValueError) as exc:
                    print(
                        "[trial] Selection unconfirmed; not retrying blindly: "
                        f"{exc}",
                        flush=True,
                    )
            print(
                f"[trial {trial.get('id')}] locked until next trial_start",
                flush=True,
            )
            trial = None

        def finish_trial():
            nonlocal trial, run_stats
            if trial is None:
                return
            now_local = local_clock()
            if now_local < trial["deadline"] + args.epoch_guard:
                return

            always = bool(getattr(args, "always_decide", False))

            def fallback_decision(reason):
                if trial is None:
                    return
                idx = int(np.clip(args.fallback_index, 0,
                                  max(len(trial["freqs"]) - 1, 0)))
                print(
                    f"[trial {trial.get('id')}] FORCED DECISION: {reason}; "
                    f"fallback index={idx}",
                    flush=True,
                )
                commit_decision(idx, 0.0, forced_reason=reason)

            if len(buffer) != len(buffer_ts) or len(buffer) == 0:
                if always:
                    fallback_decision("empty EEG ring buffer")
                else:
                    reject_trial("empty EEG ring buffer")
                return

            times = np.asarray(buffer_ts, dtype=float)
            if len(times) > 1 and np.any(np.diff(times) < -1e-9):
                if always:
                    fallback_decision("non-monotonic EEG timestamps")
                else:
                    reject_trial("non-monotonic EEG timestamps inside epoch")
                return

            # CGX LSL timestamps are bursty (median dt << 2 ms, p95 > 10 ms),
            # so a [t, t+5 s] timestamp mask can select far fewer than 2500
            # samples.  Find the first sample at/after marker onset and use
            # sample count; in --always-decide mode any usable count is used.
            start = int(np.searchsorted(times, trial["onset"], side="left"))
            available = len(times) - start
            required_samples = int(round(fs * win))
            min_samples = max(1, int(round(fs * win * args.min_window_fraction)))
            min_attempt = max(64, int(round(fs * 0.25)))
            if available < min_attempt:
                if always:
                    fallback_decision(
                        f"only {available} samples after onset"
                    )
                else:
                    reject_trial(
                        f"insufficient samples after onset: {available} < {min_attempt}"
                    )
                return
            if not always and available < min_samples:
                reject_trial(
                    f"insufficient samples after onset: {available} < {min_samples} "
                    f"(missing/partial LSL window)"
                )
                return

            raw = np.asarray(list(buffer))[start:start + required_samples]
            if len(raw) == 0:
                if always:
                    fallback_decision("no EEG samples after marker onset")
                else:
                    reject_trial("no EEG samples after marker onset")
                return
            effective_window = win
            if len(raw) < required_samples:
                # Use the actual epoch length; in --always-decide this is a
                # normal, logged low-data decision rather than a rejected trial.
                effective_window = len(raw) / fs
                print(
                    f"[trial {trial.get('id')}] WARNING: epoch is "
                    f"{len(raw)}/{required_samples} samples; "
                    f"classifying {effective_window:.4f}s instead of {win:g}s",
                    flush=True,
                )

            try:
                processed = preprocess_ssvep(raw, fs, channels, references)
                result = fbcca_ssvep_recognize(
                    processed,
                    fs,
                    effective_window,
                    args.threshold,
                    stim_freqs=trial["freqs"],
                    margin_threshold=args.margin,
                )
            except ValueError as exc:
                if always:
                    fallback_decision(f"preprocessing/classification failed: {exc}")
                else:
                    reject_trial(f"preprocessing/classification failed: {exc}")
                return

            raw_stds = np.std(raw[:, channels], axis=0)
            if run_stats is None:
                run_stats = RunStats(trial["freqs"])
            stats_result = result
            forced_idx = None
            forced_reason = ""
            if not result["accepted"] and always:
                forced_idx = int(np.argmax(result["raw_scores"]))
                forced_reason = "forced: " + "/".join(result["reject_reasons"])
                stats_result = dict(result)
                stats_result["class_index"] = forced_idx
                stats_result["accepted"] = True
                stats_result["reject_reasons"] = [forced_reason]
            run_stats.add(stats_result, raw_stds)

            reject = "" if result["accepted"] else " reject=" + ",".join(result["reject_reasons"])
            quality = channel_quality_note(raw_stds, [labels[i] for i in channels])
            print(
                f"[trial {trial.get('id')}] EEG n={len(raw)} "
                f"std={raw_stds.round(4)} "
                f"index={result['class_index']} "
                f"freq={result['stim_frequency']:g} "
                f"score={result['confidence']:.3f} "
                f"margin={result['margin']:.3f} "
                f"scores={result['raw_scores'].round(3)}{reject}{quality}",
                flush=True,
            )
            if not result["accepted"]:
                if always:
                    print(
                        f"[trial {trial.get('id')}] forcing argmax index="
                        f"{forced_idx} despite threshold/margin",
                        flush=True,
                    )
                    commit_decision(
                        forced_idx,
                        result["confidence"],
                        forced_reason=forced_reason,
                    )
                else:
                    reject_trial("confidence/margin below threshold")
                return

            commit_decision(int(result["class_index"]), result["confidence"])

        while True:
            now_mono = time.monotonic()
            if args.duration and now_mono - started_at >= args.duration:
                print("[summary] duration reached", flush=True)
                summary_printed = True
                break

            marker_chunk, marker_ts = marker_inlet.pull_chunk(
                timeout=0.0, max_samples=32
            )
            if len(marker_chunk) != len(marker_ts):
                raise ValueError("marker timestamp/sample count mismatch")
            for row, marker_timestamp in zip(marker_chunk, marker_ts):
                try:
                    payload = json.loads(row[0]) if isinstance(row[0], str) else None
                except (TypeError, ValueError, IndexError):
                    payload = None
                if payload is not None:
                    handle_marker(payload, marker_timestamp)

            chunk, timestamps = eeg_inlet.pull_chunk(
                timeout=0.1, max_samples=max(1, round(fs * 0.2))
            )
            if not timestamps:
                if now_mono - last_received > 2:
                    if trial is not None and getattr(args, "always_decide", False):
                        print(
                            "[trial] no fresh EEG samples for 2 s; "
                            "keeping partial epoch for --always-decide",
                            flush=True,
                        )
                        last_received = now_mono
                    else:
                        print(
                            "[trial] no fresh EEG samples for 2 s; "
                            "clearing epoch buffer",
                            flush=True,
                        )
                        buffer.clear()
                        buffer_ts.clear()
                        last_received = now_mono
                        if trial is not None:
                            reject_trial("EEG dropout")
            else:
                last_received = now_mono
                received += len(timestamps)
                if len(chunk) != len(timestamps):
                    raise ValueError("LSL timestamp/sample count mismatch")
                for row, timestamp in zip(chunk, timestamps):
                    if len(row) != count:
                        raise ValueError("LSL channel count changed")
                    corrected = timestamp + eeg_correction
                    latest_age = local_clock() - corrected
                    buffer.append(row)
                    buffer_ts.append(corrected)
                    last_eeg_ts = corrected

            if trial is not None:
                finish_trial()

            if now_mono - status_start >= 2.0:
                buf_s = len(buffer) / fs
                trial_text = "none" if trial is None else str(trial.get("id"))
                age_text = "n/a" if latest_age is None else f"{latest_age:.3f}s"
                print(
                    f"[trial status] samples={received} "
                    f"buffer={buf_s:.2f}s/{maxlen / fs:.1f}s "
                    f"markers={marker_count} trial={trial_text} "
                    f"age={age_text}",
                    flush=True,
                )
                received = 0
                status_start = now_mono

    except KeyboardInterrupt:
        print("Stopped.", flush=True)
    finally:
        if poller is not None:
            poller.stop()
        try:
            marker_inlet.close_stream()
        except Exception:
            pass
        try:
            eeg_inlet.close_stream()
        except Exception:
            pass
        try:
            if not summary_printed:
                if run_stats is not None:
                    print("[summary] " + run_stats.summary(), flush=True)
                else:
                    print("[summary] no trial epochs classified", flush=True)
            if args.csv:
                if run_stats is not None:
                    run_stats.write_csv(args.csv, [labels[i] for i in channels])
                    print(f"[summary] wrote {args.csv}", flush=True)
                else:
                    print(f"[summary] no rows to write to {args.csv}", flush=True)
        except UnboundLocalError:
            pass


def main():
    global SERVER_BASE
    enable_ansi_colors()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("trial", "continuous"), default="trial",
                        help="trial: marker-driven single 5 s epoch (default); "
                             "continuous: legacy sliding-window VoteGate mode")
    parser.add_argument("--stream-name", help="Exact LSL stream name")
    parser.add_argument("--hostname",
                        help="Exact LSL sender hostname; default auto-prefers "
                             "the local host when duplicate names exist")
    parser.add_argument("--marker-stream", default="SSVEP_Markers",
                        help="LSL marker stream name substring (trial mode)")
    parser.add_argument("--marker-type", default="Markers",
                        help="LSL marker stream type (trial mode, default: Markers)")
    parser.add_argument("--channels", help="Posterior labels or 1-based indices, comma separated")
    parser.add_argument("--reference", help="Confirmed reference labels/1-based indices; default keeps CGX reference")
    parser.add_argument("--window", type=float, default=None,
                        help="Epoch/window length in seconds (trial default: 5.0; continuous default: 2.5)")
    parser.add_argument("--threshold", type=float, default=None,
                        help="FBCCA confidence threshold (trial default: 0.16; continuous default: 0.18)")
    parser.add_argument("--margin", type=float, default=None,
                        help="Relative margin threshold (trial default: 0.0; continuous default: 0.15)")
    parser.add_argument("--freqs", help="Comma-separated stimulus frequencies (fallback if marker lacks actual_freqs)")
    parser.add_argument("--vote-duration", type=float, default=3.5,
                        help="Continuous mode only: seconds per weighted-vote round")
    parser.add_argument("--cooldown", type=float, default=2.5,
                        help="Continuous mode only: cooldown after a submitted choice")
    parser.add_argument("--epoch-guard", type=float, default=0.08,
                        help="Trial mode: wait this many seconds after epoch deadline before classifying")
    parser.add_argument("--min-window-fraction", type=float, default=0.98,
                        help="Trial mode: minimum fraction of expected samples required in the epoch")
    parser.add_argument("--http-timeout", type=float, default=1.0,
                        help="Backend HTTP timeout in seconds (trial mode; default: 1.0)")
    parser.add_argument("--always-decide", action="store_true",
                        help="Demo continuity: always submit one decision per trial, "
                             "even if samples/confidence are insufficient")
    parser.add_argument("--fallback-index", type=int, default=0,
                        help="Choice index used when --always-decide has no usable EEG (default: 0)")
    parser.add_argument("--duration", type=float, default=0,
                        help="Stop after this many seconds and print a summary; 0 means run until Ctrl+C")
    parser.add_argument("--csv", help="Write per-window calibration metrics to this CSV path on exit")
    parser.add_argument("--max-gap", type=float, default=None,
                        help="Continuous mode: reset on timestamp gaps above this many seconds. "
                             "Trial mode uses --min-window-fraction instead.")
    parser.add_argument("--server", default=SERVER_BASE)
    parser.add_argument("--dry-run", action="store_true",
                        help="No backend initialization/submission; still requires LSL/markers")
    args = parser.parse_args()

    # Mode-dependent defaults.  Trial mode is the real 5 s task; continuous
    # mode keeps the historical behavior for comparison/regression.
    if args.mode == "trial":
        if args.window is None:
            args.window = 5.0
        if args.threshold is None:
            args.threshold = 0.16
        if args.margin is None:
            args.margin = 0.0
        if args.max_gap is None:
            args.max_gap = 0.10
    else:
        if args.window is None:
            args.window = 2.5
        if args.threshold is None:
            args.threshold = 0.18
        if args.margin is None:
            args.margin = 0.15
        if args.max_gap is None:
            args.max_gap = 0.25

    if args.window < 1 or args.cooldown < 0 or args.duration < 0 \
            or not 0 < args.threshold <= 1 or not 0 <= args.margin <= 1:
        parser.error("Invalid window, threshold, margin, cooldown or duration")
    if args.mode == "continuous" and args.vote_duration < args.window:
        parser.error("continuous mode requires --vote-duration >= --window")
    if args.mode == "trial":
        if not np.isfinite(args.epoch_guard) or args.epoch_guard < 0:
            parser.error("--epoch-guard must be non-negative")
        if not 0 < args.min_window_fraction <= 1:
            parser.error("--min-window-fraction must be in (0, 1]")
        if not np.isfinite(args.http_timeout) or args.http_timeout <= 0:
            parser.error("--http-timeout must be positive")
        if args.fallback_index < 0:
            parser.error("--fallback-index must be non-negative")
        if not args.marker_stream or not args.marker_type:
            parser.error("trial mode requires --marker-stream and --marker-type")
    if not np.isfinite(args.max_gap) or not 0 < args.max_gap < args.window:
        parser.error("--max-gap must be positive and shorter than --window")
    try:
        frequency_override = parse_frequencies(args.freqs) if args.freqs else None
    except ValueError as exc:
        parser.error(str(exc))
    args.frequency_override = frequency_override
    SERVER_BASE = args.server.rstrip("/")

    if args.mode == "trial":
        return run_trial_mode(args)

    from pylsl import StreamInlet, resolve_streams, local_clock
    streams = resolve_streams(wait_time=8)
    eeg_streams, candidates = select_eeg_streams(
        streams, args.stream_name, args.hostname
    )
    if len(candidates) != 1:
        raise RuntimeError(
            "Select --stream-name/--hostname from EEG streams: "
            f"{[(s.name(), str(s.hostname())) for s in eeg_streams]}"
        )
    inlet = StreamInlet(candidates[0], max_buflen=10, recover=True)
    try:
        info = inlet.info(timeout=5)
        fs, count = float(info.nominal_srate()), info.channel_count()
        if not np.isfinite(fs) or fs <= 180:
            raise ValueError(f"Invalid CGX nominal sample rate: {fs}")
        labels = []
        channel = info.desc().child("channels").child("channel")
        for i in range(count):
            labels.append(channel.child_value("label") or f"CH{i+1}")
            channel = channel.next_sibling()
        print(f"Stream={info.name()} fs={fs:g} Hz channels={list(enumerate(labels, 1))}")
        channels = channel_indices(labels, args.channels)
        references = channel_indices(labels, args.reference) if args.reference else None
        print(f"EEG={[labels[i] for i in channels]}, reference={args.reference or 'CGX acquisition reference'}")
        session = None if args.dry_run else get_active_session()
        state = {"choices": [{"choice_id": str(i)} for i in range(len(frequency_override or DEFAULT_FREQS))],
                 "state_version": 0}
        if session is not None:
            state = fetch_state(session)
            if not state.get("initialized"):
                state = init_choice(session)
        key = state_key(state)
        active_frequencies = frequency_override or choice_frequencies(state.get("choices", []))
        run_stats = RunStats(active_frequencies)
        n = round(fs * args.window)
        buffer = deque(maxlen=n)
        gate = VoteGate(args.vote_duration, args.window, 0.5)
        step, last_ts, next_poll = 0, None, 0.0
        blocked_until = local_clock()
        print("[LSL] Synchronizing clocks (timeout=5s)...", flush=True)
        correction = inlet.time_correction(timeout=5)
        print(f"[LSL] Clock correction={correction:.6f}s; opening sample stream...", flush=True)
        inlet.open_stream(timeout=5)
        print(f"[LSL] Waiting for {n} samples ({args.window:g}s). Status every 2s.", flush=True)
        started_at = time.monotonic()
        summary_printed = False
        last_received = time.monotonic()
        status_start = last_received
        received = stale = future = cooldown = gaps = nonmonotonic = 0
        latest_age = latest_dt = None
        while True:
            now = time.monotonic()
            if args.duration and now - started_at >= args.duration:
                print("[summary] " + run_stats.summary(), flush=True)
                summary_printed = True
                break
            if now - status_start >= 2:
                age_text = 'n/a' if latest_age is None else f'{latest_age:.3f}s'
                dt_text = 'n/a' if latest_dt is None else f'{latest_dt * 1000:.3f}ms'
                print(f"[LSL status] received={received} rate={received / (now - status_start):.1f}/s "
                      f"buffer={len(buffer)}/{n} age={age_text} dt={dt_text} "
                      f"stale={stale} future={future} cooldown={cooldown} "
                      f"gaps={gaps} nonmonotonic={nonmonotonic}", flush=True)
                if received and (gaps or nonmonotonic):
                    print("[LSL hint] Clock reversal or long interruption reset the window. "
                          f"Gap limit={args.max_gap * 1000:.1f}ms; "
                          "short delivery bursts and equal timestamps are allowed.", flush=True)
                if stale or future:
                    print("[LSL hint] Samples received but rejected for timestamp age. "
                          "Check the CGX LSL clock/timebase and sender backlog.", flush=True)
                received = stale = future = cooldown = gaps = nonmonotonic = 0
                status_start = now
            if session is not None and time.monotonic() >= next_poll:
                try:
                    new_state = fetch_state(session)
                    new_key = state_key(new_state)
                except (requests.RequestException, RuntimeError, ValueError) as exc:
                    print(f"Backend unavailable; discard window: {exc}")
                    buffer.clear()
                    gate.reset()
                    step = 0
                    blocked_until = local_clock()
                    time.sleep(0.5)
                    continue
                if new_key != key:
                    state, key = new_state, new_key
                    active_frequencies = frequency_override or choice_frequencies(state.get("choices", []))
                    run_stats = RunStats(active_frequencies)
                    buffer.clear()
                    gate.reset()
                    step = 0
                    blocked_until = local_clock() + args.cooldown
                next_poll = time.monotonic() + 0.5
            chunk, timestamps = inlet.pull_chunk(timeout=0.1, max_samples=max(1, round(fs * 0.2)))
            if not timestamps:
                if time.monotonic() - last_received > 2:
                    buffer.clear()
                    gate.reset()
                    step = 0
                    print("No fresh EEG samples for 2 seconds; waiting for CGX.")
                    last_received = time.monotonic()
                continue
            last_received = time.monotonic()
            received += len(timestamps)
            if len(chunk) != len(timestamps):
                raise ValueError("LSL timestamp/sample count mismatch")
            for row, timestamp in zip(chunk, timestamps):
                if len(row) != count:
                    raise ValueError("LSL channel count changed")
                discontinuity = timestamp_discontinuity(last_ts, timestamp, args.max_gap)
                latest_dt = timestamp - last_ts if last_ts is not None else None
                nonmonotonic += int(latest_dt is not None and latest_dt < 0)
                gaps += int(latest_dt is not None and latest_dt > args.max_gap)
                last_ts = timestamp
                if discontinuity:
                    buffer.clear()
                    gate.reset()
                    step = 0
                corrected = timestamp + correction
                latest_age = local_clock() - corrected
                stale += int(latest_age > 1.0)
                future += int(latest_age < -1.0)
                cooldown += int(corrected < blocked_until)
                if corrected < blocked_until or latest_age > 1.0 or latest_age < -1.0:
                    buffer.clear()
                    gate.reset()
                    step = 0
                    continue
                buffer.append(row)
                step += 1
            if len(buffer) < n or step < round(fs * 0.5):
                continue
            step = 0
            frequencies = frequency_override or choice_frequencies(state.get("choices", []))
            if not frequencies:
                gate.reset()
                continue
            try:
                raw = np.asarray(buffer)
                processed = preprocess_ssvep(raw, fs, channels, references)
                result = fbcca_ssvep_recognize(processed, fs, args.window, args.threshold,
                                              stim_freqs=frequencies, margin_threshold=args.margin)
            except ValueError as exc:
                print(f"Rejected EEG window: {exc}")
                gate.reset()
                continue
            raw_stds = np.std(raw[:, channels], axis=0)
            used_labels = [labels[i] for i in channels]
            run_stats.add(result, raw_stds)
            reject = "" if result["accepted"] else " reject=" + ",".join(result["reject_reasons"])
            quality = channel_quality_note(raw_stds, used_labels)
            print(f"EEG n={len(raw)} std={raw_stds.round(4)} "
                  f"index={result['class_index']} freq={result['stim_frequency']:g} "
                  f"score={result['confidence']:.3f} margin={result['margin']:.3f} "
                  f"scores={result['raw_scores'].round(3)}{reject}{quality}")
            decision = gate.update(result)
            if decision is None:
                continue
            if not decision["accepted"]:
                print("VOTE: no accepted EEG target in this round; continue listening.")
                continue
            final_index = decision["class_index"]
            final_frequency = frequencies[final_index]
            print_vote(f"VOTE: index={final_index} freq={final_frequency:g} "
                       f"weighted_score={decision['confidence']:.3f}")
            if args.dry_run:
                print("DRY RUN: voted target; no choice submitted.")
            else:
                try:
                    send_choice_idx(session, final_index, final_frequency, decision["confidence"], state)
                except (requests.RequestException, RuntimeError) as exc:
                    # No retry: a timed-out request may have succeeded.
                    print(f"Selection unconfirmed; refresh state before new evidence: {exc}")
            buffer.clear()
            gate.reset()
            step = 0
            blocked_until = local_clock() + args.cooldown
            next_poll = 0
    except KeyboardInterrupt:
        print("Stopped.")
    finally:
        try:
            if not summary_printed:
                print("[summary] " + run_stats.summary(), flush=True)
            if args.csv:
                run_stats.write_csv(args.csv, [labels[i] for i in channels])
                print(f"[summary] wrote {args.csv}", flush=True)
        except UnboundLocalError:
            pass
        inlet.close_stream()


if __name__ == "__main__":
    main()
