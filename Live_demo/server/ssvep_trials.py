"""Keep completed browser stimulus epochs for an external EEG decoder.

The web server transports timing and choice IDs. The decoder owns LSL and EEG.
"""

from dataclasses import dataclass
import math
import time
from uuid import uuid4


LEASE_SECONDS = 12.0
RESULT_SECONDS = 2.0
SPEECH_START_GRACE = 8.0


def choice_ids(state):
    return [choice["choice_id"] for choice in state.get("choices", [])]


def matches_state(epoch, state):
    return (epoch["state_version"] == state.get("state_version")
            and epoch["playback_id"] == state.get("playback_id")
            and epoch["choice_ids"] == choice_ids(state))


@dataclass
class DecoderRun:
    token: str
    window: float
    latency: float
    expires: float
    accept_after: float
    resume_at: float = 0
    last_end: float = 0
    epoch: dict | None = None


class SsvepTrials:
    def __init__(self):
        self.runs = {}

    def _run(self, sessionid):
        run = self.runs.get(sessionid)
        if run is not None and time.monotonic() >= run.expires:
            self.runs.pop(sessionid)
            return None
        return run

    @staticmethod
    def _config(run, paused=False):
        return {"token": run.token, "window": run.window, "latency": run.latency,
                "paused": paused}

    def start(self, sessionid, window, latency):
        if not (1 <= window <= 10 and 0 <= latency <= 1):
            raise ValueError("Invalid SSVEP analysis window or latency")
        for sid in list(self.runs):
            self._run(sid)
        previous = self.runs.get(sessionid)
        run = DecoderRun(
            uuid4().hex, window, latency, time.monotonic() + LEASE_SECONDS, time.time(),
            resume_at=previous.resume_at if previous else 0,
        )
        self.runs[sessionid] = run
        return self._config(run)

    def stop(self, sessionid, token=None):
        run = self._run(sessionid)
        if run is not None and (token is None or token == run.token):
            self.runs.pop(sessionid)

    def choice_changed(self, sessionid):
        run = self._run(sessionid)
        if run is not None:
            run.epoch = None
            run.accept_after = time.time()
            run.resume_at = time.monotonic() + SPEECH_START_GRACE

    @staticmethod
    def _paused(run, speaking):
        if speaking:
            run.resume_at = 0
            run.accept_after = time.time()
            run.epoch = None
        return speaking or time.monotonic() < run.resume_at

    def config(self, sessionid, speaking):
        run = self._run(sessionid)
        return self._config(run, self._paused(run, speaking)) if run else None

    def publish(self, sessionid, state, speaking, params):
        run = self._run(sessionid)
        if run is None or params.get("token") != run.token or self._paused(run, speaking):
            return False
        trial_id = params["trial_id"]
        if not isinstance(trial_id, str) or not 0 < len(trial_id) <= 100:
            raise ValueError("Invalid SSVEP trial ID")
        onset = float(params["onset_unix_ms"]) / 1000
        shown = float(params["shown_ms"]) / 1000
        frame_gap = float(params["max_frame_gap_ms"]) / 1000
        duration = run.window + run.latency
        if not (all(math.isfinite(v) for v in (onset, shown, frame_gap))
                and duration - 0.002 <= shown <= duration + 0.12
                and 0 <= frame_gap <= 0.1):
            raise ValueError("Incomplete SSVEP flicker or dropped frames")
        end = onset + shown
        if (not -0.05 <= time.time() - end <= 1.5
                or onset < run.accept_after or onset < run.last_end):
            return False
        if not matches_state(params, state) or len(params["choice_ids"]) != 3:
            return False

        plan = params["plan"]
        frequencies = [float(f) for f in plan["actual_freqs"]]
        phases = [float(p) for p in plan["actual_phases_rad"]]
        refresh = float(plan["refresh_hz"])
        if (len(frequencies) != 3 or len(set(frequencies)) != 3 or len(phases) != 3
                or not all(math.isfinite(v) for v in (*frequencies, *phases, refresh))
                or not 1 <= refresh <= 500 or any(not 6 <= f <= 50 or f >= refresh / 2 for f in frequencies)):
            raise ValueError("Invalid Online msTRCA stimulus plan")
        run.last_end = end
        run.epoch = {
            "trial_id": trial_id,
            "onset_unix_ms": onset * 1000,
            "state_version": state["state_version"],
            "playback_id": state.get("playback_id"),
            "choice_ids": choice_ids(state),
            "plan": {"actual_freqs": frequencies, "actual_phases_rad": phases, "refresh_hz": refresh},
        }
        return True

    def _current_epoch(self, run, state, speaking):
        if self._paused(run, speaking):
            return None
        if (run.epoch is not None
                and (time.time() > run.last_end + RESULT_SECONDS or not matches_state(run.epoch, state))):
            run.epoch = None
        return run.epoch

    def poll(self, sessionid, token, state, speaking):
        run = self._run(sessionid)
        if run is None or token != run.token:
            raise ValueError("Decoder lease expired or was replaced. Restart the decoder.")
        run.expires = time.monotonic() + LEASE_SECONDS
        return self._current_epoch(run, state, speaking)

    def can_select(self, sessionid, token, trial_id, choice_id, state, speaking):
        run = self._run(sessionid)
        if run is None or token != run.token:
            return False
        epoch = self._current_epoch(run, state, speaking)
        return bool(epoch and trial_id == epoch["trial_id"] and choice_id in epoch["choice_ids"])

