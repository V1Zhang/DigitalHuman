"""CGX LSL -> multichannel FBCCA -> browser choice. Arrays: time x channels."""
import argparse
import csv
from collections import deque
import os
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


def api(path, payload=None):
    response = (requests.get(SERVER_BASE + path, timeout=8) if payload is None
                else requests.post(SERVER_BASE + path, json=payload, timeout=8))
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


def fetch_state(session_id):
    return api("/choice/state", {"sessionid": session_id})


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


def send_choice_idx(session_id, idx, recognize_freq, conf, state):
    choices = state["choices"]
    if not 0 <= idx < len(choices):
        raise ValueError("Choice index out of range")
    print(f"SELECT {choices[idx]['choice_id']}: {recognize_freq:g} Hz, score={conf:.3f}")
    # Server allocates sequence to avoid collision with browser client_seq.
    return api("/choice/select", {
        "sessionid": session_id, "choice_id": choices[idx]["choice_id"],
        "interrupt": True, "expected_state_version": state["state_version"],
    })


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


def main():
    global SERVER_BASE
    enable_ansi_colors()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stream-name", help="Exact LSL stream name")
    parser.add_argument("--channels", help="Posterior labels or 1-based indices, comma separated")
    parser.add_argument("--reference", help="Confirmed reference labels/1-based indices; default keeps CGX reference")
    parser.add_argument("--window", type=float, default=2.5)
    parser.add_argument("--threshold", type=float, default=0.18)
    parser.add_argument("--margin", type=float, default=0.15)
    parser.add_argument("--freqs", help="Comma-separated stimulus frequencies, mainly for dry-run calibration")
    parser.add_argument("--vote-duration", type=float, default=3.5,
                        help="Seconds per weighted-vote round; reuses overlapping windows")
    parser.add_argument("--cooldown", type=float, default=2.5)
    parser.add_argument("--duration", type=float, default=0,
                        help="Stop after this many seconds and print a summary; 0 means run until Ctrl+C")
    parser.add_argument("--csv", help="Write per-window calibration metrics to this CSV path on exit")
    parser.add_argument("--max-gap", type=float, default=0.25,
                        help="Reset on timestamp gaps exceeding this many seconds (default: 0.25)")
    parser.add_argument("--server", default=SERVER_BASE)
    parser.add_argument("--dry-run", action="store_true", help="Default frequencies, no backend initialization/submission")
    args = parser.parse_args()
    if (args.window < 1 or args.vote_duration < args.window or args.cooldown < 0 or args.duration < 0
            or not 0 < args.threshold <= 1 or not 0 <= args.margin <= 1):
        parser.error("Invalid window, vote duration, threshold, margin or cooldown")
    if not np.isfinite(args.max_gap) or not 0 < args.max_gap < args.window:
        parser.error("--max-gap must be positive and shorter than --window")
    try:
        frequency_override = parse_frequencies(args.freqs) if args.freqs else None
    except ValueError as exc:
        parser.error(str(exc))
    SERVER_BASE = args.server.rstrip("/")
    from pylsl import StreamInlet, resolve_streams, local_clock
    streams = [s for s in resolve_streams(wait_time=8) if s.type().upper() == "EEG"]
    candidates = [s for s in streams if s.name() == args.stream_name] if args.stream_name else [s for s in streams if "CGX" in s.name().upper()]
    if len(candidates) != 1:
        raise RuntimeError(f"Select --stream-name from EEG streams: {[s.name() for s in streams]}")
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
