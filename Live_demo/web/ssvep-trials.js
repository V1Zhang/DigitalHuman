/* Time phase-aligned stimulus windows and publish only completed ones. */
class SsvepStimulusTrials {
    constructor(publish) {
        this.publish = publish;
        this.config = null;
        this.sequence = 0;
        this.reset();
    }

    configure(config) {
        const previous = this.config;
        if (!previous || !config || previous.token !== config.token ||
            previous.paused !== config.paused || previous.window !== config.window ||
            previous.latency !== config.latency) {
            this.reset();
        }
        this.config = config;
    }

    reset() {
        this.active = null;
        this.nextAt = 0;
    }

    frame(now, ready, makeMarker) {
        if (this.config.paused || !ready) {
            this.reset();
            return null;
        }
        if (!this.active && now >= this.nextAt) {
            this.active = {
                onset: now,
                previousFrame: now,
                maxFrameGap: 0,
                marker: makeMarker(this.config.token, ++this.sequence, now)
            };
        }
        const trial = this.active;
        if (!trial) return null;

        trial.maxFrameGap = Math.max(trial.maxFrameGap, now - trial.previousFrame);
        trial.previousFrame = now;
        const shown = now - trial.onset;
        if (trial.maxFrameGap > 100) {
            this.active = null;
            this.nextAt = now + 850;
            return null;
        }
        if (shown < 1000 * (this.config.window + this.config.latency)) return shown / 1000;

        this.active = null;
        this.nextAt = now + 850;
        this.publish({
            ...trial.marker,
            shown_ms: shown,
            max_frame_gap_ms: trial.maxFrameGap
        });
        return null;
    }
}
