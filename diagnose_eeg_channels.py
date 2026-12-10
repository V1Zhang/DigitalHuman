"""Inspect recent LSL EEG samples and report flat or invalid channels."""
import argparse

import numpy as np
from pylsl import StreamInlet, resolve_streams


def channel_labels(info):
    labels = []
    channel = info.desc().child("channels").child("channel")
    for index in range(info.channel_count()):
        labels.append(channel.child_value("label") or f"CH{index + 1}")
        channel = channel.next_sibling()
    return labels


def find_stream(stream_name):
    streams = [
        stream for stream in resolve_streams(wait_time=8)
        if stream.type().upper() == "EEG"
        and (not stream_name or stream.name() == stream_name)
    ]
    if len(streams) != 1:
        names = [stream.name() for stream in streams]
        raise RuntimeError(f"Expected one EEG stream, found: {names}")
    return streams[0]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stream-name", default="CGX Quick-32r Q32r-0685")
    parser.add_argument("--seconds", type=float, default=2.5)
    args = parser.parse_args()
    if args.seconds <= 0:
        parser.error("--seconds must be positive")

    stream = find_stream(args.stream_name)
    info = stream
    fs = float(info.nominal_srate())
    sample_count = max(1, round(fs * args.seconds))
    labels = channel_labels(info)
    inlet = StreamInlet(stream, max_buflen=10, recover=True)
    inlet.open_stream()

    rows = []
    while len(rows) < sample_count:
        chunk, timestamps = inlet.pull_chunk(
            timeout=5,
            max_samples=sample_count - len(rows),
        )
        if not timestamps:
            raise RuntimeError("No EEG samples received")
        rows.extend(chunk)

    data = np.asarray(rows[-sample_count:], dtype=float)
    if data.ndim != 2 or data.shape[1] != len(labels):
        raise RuntimeError(f"Unexpected sample shape: {data.shape}")

    print(f"stream={info.name()}")
    print(f"sample_rate={fs:g}Hz samples={len(data)} channels={data.shape[1]}")
    print("index label                 ptp          std          min          max status")

    flat = []
    for index, (label, values) in enumerate(zip(labels, data.T), 1):
        finite = np.isfinite(values).all()
        ptp = float(np.ptp(values)) if finite else float("nan")
        std = float(np.std(values)) if finite else float("nan")
        minimum = float(np.min(values)) if finite else float("nan")
        maximum = float(np.max(values)) if finite else float("nan")
        status = "OK"
        if not finite:
            status = "INVALID NaN/Inf"
        elif ptp <= np.finfo(float).eps:
            status = "FLAT/CONSTANT"
            flat.append(f"{index}:{label}")
        print(
            f"{index:5d} {label[:18]:18s} {ptp:12.6g} {std:12.6g} "
            f"{minimum:12.6g} {maximum:12.6g} {status}"
        )

    if flat:
        print("\nProblem channels: " + ", ".join(flat))
    else:
        print("\nNo flat or invalid channels detected in this window.")


if __name__ == "__main__":
    main()
