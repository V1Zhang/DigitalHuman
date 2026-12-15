"""Run the DigitalHuman Online msTRCA decoder as a separate process."""

import argparse
import math
import time

import numpy as np
import requests

from online_mstrca import OnlineMsTRCA
from ssvep_eeg import CgxEeg
from ssvep_signal import filter_eeg

EPOCH_GUARD = 0.25


class DigitalHumanChoices:
    """HTTP adapter for stimulus epochs and selection in the current session."""

    def __init__(self, http, server, sessionid):
        self.http = http
        self.server = server.rstrip("/")
        self.sessionid = sessionid
        self.token = None

    def request(self, path, payload=None):
        if payload is None:
            response = self.http.get(self.server + path, timeout=2)
        else:
            response = self.http.post(self.server + path, json=payload, timeout=2)
        body = response.json()
        if not response.ok or body.get("code") != 0:
            raise RuntimeError(f"{path}: {body.get('msg', response.status_code)}")
        return body["data"]

    def start(self, window, latency):
        if not self.sessionid:
            self.sessionid = self.request("/api/sessions")["active_sessionid"]
        if not self.sessionid:
            raise RuntimeError("Connect a DigitalHuman avatar in the dashboard first.")
        result = self.request("/choice/ssvep/config", {
            "sessionid": self.sessionid, "window": window, "latency": latency,
        })
        self.token = result["token"]

    def poll(self):
        return self.request("/choice/ssvep/poll", {
            "sessionid": self.sessionid, "token": self.token,
        })["epoch"]

    def select(self, epoch, index):
        choice_id = epoch["choice_ids"][index]
        result = self.request("/choice/select", {
            "sessionid": self.sessionid, "choice_id": choice_id, "interrupt": True,
            "expected_state_version": epoch["state_version"],
            "ssvep_token": self.token, "ssvep_trial_id": epoch["trial_id"],
        })
        if result.get("selected_choice_id") != choice_id:
            raise RuntimeError(f"DigitalHuman did not confirm choice {choice_id!r}")
        return choice_id

    def stop(self):
        if self.token:
            self.request("/choice/ssvep/config", {
                "sessionid": self.sessionid, "stop_token": self.token,
            })


def score_window(model, window, fs):
    """Use full Online msTRCA, aligned fragment scores, or a short frequency estimate."""
    min_filtered = max(64, round(0.25 * fs))
    filtered = []
    for offset, data in window.segments:
        if len(data) >= min_filtered and np.any(np.ptp(data, axis=0) > 0):
            filtered.append((offset, filter_eeg(data, fs)))
    if window.complete and filtered:
        scores, subbands = model.score(filtered[0][1])
        if np.any(np.ptp(window.segments[0][1], axis=0) == 0):
            subbands = None
        return scores, subbands, "full"
    if filtered:
        return model.score_partial(filtered), None, "partial"
    if window.n_samples >= 3:
        return model.score_short(window.segments), None, "short"
    raise ValueError(window.reason or "too few EEG samples")


def run_online(eeg, choices, latency, clock, *, threshold=None, margin_threshold=None,
               eeg_wait=0.35, fallback_index=0):
    model = None
    previous_trial = None
    model_signature = None
    use_thresholds = threshold is not None or margin_threshold is not None
    print(f"[msTRCA] Waiting for stimulus epochs in session {choices.sessionid}. "
          f"Score threshold={threshold}, margin threshold={margin_threshold}; "
          f"no EEG fallback option={fallback_index + 1 if not use_thresholds and fallback_index is not None else 'disabled'}.",
          flush=True)
    while True:
        epoch = choices.poll()
        if epoch is None or epoch["trial_id"] == previous_trial:
            time.sleep(0.15)
            continue
        previous_trial = epoch["trial_id"]
        # Dashboard and decoder use the same PC wall clock. Convert onset to LSL time.
        age = time.time() - epoch["onset_unix_ms"] / 1000
        start = clock() - age + latency
        deadline = start + eeg.n_samples / eeg.fs
        time.sleep(max(0, deadline + EPOCH_GUARD - clock()))
        plan = epoch["plan"]
        signature = (tuple(plan["actual_freqs"]), tuple(plan["actual_phases_rad"]),
                     plan["refresh_hz"])
        window = eeg.read(start, extra_wait=eeg_wait)
        subbands = None
        try:
            if signature != model_signature:
                model = OnlineMsTRCA(signature[0], signature[1], eeg.fs, eeg.n_samples,
                                     len(eeg.channels), refresh_hz=signature[2])
                model_signature = signature
                print(f"[msTRCA] cold start, frequencies={signature[0]}", flush=True)
            scores, subbands, method = score_window(model, window, eeg.fs)
            if not np.isfinite(scores).all():
                raise ValueError("Non-finite classification scores")
        except (ValueError, np.linalg.LinAlgError) as exc:
            if use_thresholds or fallback_index is None:
                print(f"[trial {previous_trial}] Rejected: EEG score unavailable ({exc})", flush=True)
                continue
            index = fallback_index
            method = "fallback"
            subbands = None
            details = f"no reliable EEG score ({exc})"
        else:
            index = int(np.argmax(scores))
            best, second = scores[index], np.partition(scores, -2)[-2]
            margin = (best - second) / max(abs(best), 1e-12)
            details = f"scores={scores.round(4).tolist()} margin={margin:.3f}"
            if ((threshold is not None and best < threshold)
                    or (margin_threshold is not None and margin < margin_threshold)):
                print(f"[trial {previous_trial}] Rejected by threshold: {details}", flush=True)
                continue
        print(f"[trial {previous_trial}] {method} EEG={window.n_samples}/{eeg.n_samples} "
              f"segments={len(window.segments)} target={index + 1}, {signature[0][index]:g} Hz, "
              f"{details}", flush=True)
        try:
            choice_id = choices.select(epoch, index)
        except (RuntimeError, ValueError, requests.RequestException) as exc:
            print(f"[trial {previous_trial}] Selection unconfirmed: {exc}", flush=True)
            continue
        print(f"[trial {previous_trial}] submitted {choice_id}", flush=True)
        if subbands is None:
            continue
        try:
            model.update(subbands, index)
        except (ValueError, np.linalg.LinAlgError) as exc:
            print(f"[msTRCA] skipped update: {exc}", flush=True)
        else:
            print(f"[msTRCA] update={model.updates} counts={model.class_counts.tolist()}", flush=True)


def main():
    from pylsl import local_clock

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", default="http://127.0.0.1:8010")
    parser.add_argument("--session-id", help="Dashboard session ID; defaults to the latest ready session")
    parser.add_argument("--stream-name", help="Exact LSL EEG stream name; auto-detects CGX by default")
    parser.add_argument("--hostname", help="LSL sender hostname when several EEG streams match")
    parser.add_argument("--channels", help="EEG channel labels or 1-based indices, comma separated")
    parser.add_argument("--reference", help="Optional reference channel labels or 1-based indices")
    parser.add_argument("--window", type=float, default=2.5, help="EEG seconds per trial")
    parser.add_argument("--latency", type=float, default=0.14, help="Seconds to skip after flicker onset")
    parser.add_argument("--max-gap", type=float, default=0.1, help="Maximum EEG timestamp gap in seconds")
    parser.add_argument("--eeg-wait", type=float, default=0.35,
                        help="Extra seconds to wait for late EEG (default 0.35)")
    parser.add_argument("--threshold", type=float,
                        help="Optional minimum score; disabled unless set (previous default 0.18)")
    parser.add_argument("--margin", type=float,
                        help="Optional relative lead over the second score; disabled unless set")
    parser.add_argument("--fallback-option", type=int, choices=(1, 2, 3), default=1,
                        help="1-based choice with no usable EEG and thresholds off (default 1)")
    parser.add_argument("--no-fallback", action="store_true",
                        help="Reject epochs with no usable EEG, even when score thresholds are off")
    args = parser.parse_args()
    if not 0 <= args.eeg_wait <= 0.75:
        parser.error("--eeg-wait must be in [0, 0.75]")
    for name, value in (("threshold", args.threshold), ("margin", args.margin)):
        if value is not None and not 0 <= value <= 1:
            parser.error(f"--{name} must be in [0, 1]")
    if not (1 <= args.window <= 10 and 0 <= args.latency <= 1
            and math.isfinite(args.max_gap) and 0 < args.max_gap < args.window):
        parser.error("Expected window in [1, 10], latency in [0, 1], and max-gap in (0, window)")
    try:
        eeg = CgxEeg(args.stream_name, args.hostname, args.channels, args.reference,
                     args.window, args.max_gap)
        try:
            with requests.Session() as http:
                http.trust_env = False
                choices = DigitalHumanChoices(http, args.server, args.session_id)
                choices.start(args.window, args.latency)
                try:
                    run_online(eeg, choices, args.latency, local_clock,
                               threshold=args.threshold, margin_threshold=args.margin,
                               eeg_wait=args.eeg_wait,
                               fallback_index=None if args.no_fallback else args.fallback_option - 1)
                finally:
                    try:
                        choices.stop()
                    except (RuntimeError, ValueError, requests.RequestException):
                        pass  # The server lease also expires if the process loses connection.
        finally:
            eeg.close()
    except KeyboardInterrupt:
        print("\n[msTRCA] stopped", flush=True)
    except (OSError, RuntimeError, ValueError, requests.RequestException) as exc:
        parser.exit(1, f"[msTRCA] {exc}\n")


if __name__ == "__main__":
    main()
