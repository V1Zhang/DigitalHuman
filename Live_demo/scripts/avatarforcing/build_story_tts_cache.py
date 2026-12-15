#!/usr/bin/env python3
"""Generate 16 kHz PCM for the character's spoken lines in a fixed story."""

import argparse
import importlib.util
import io
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--story-id", default="zhuge_liang")
    parser.add_argument("--tts-server", default="http://127.0.0.1:9880")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    provider = load_module("story_provider", ROOT / "choice" / "story_provider.py")
    profiles = load_module("avatar_profiles", ROOT / "choice" / "avatar_profiles.py")
    speech = load_module("story_tts", ROOT / "choice" / "story_tts.py")
    story = provider.StoryProvider(ROOT / "data" / "story_graphs").load(args.story_id)
    registry = profiles.AvatarProfileRegistry(ROOT / "data" / "avatar_profiles_avatarforcing.json")
    profile = registry.get(story["character_id"], enabled_only=True)
    if not profile:
        raise RuntimeError(f"avatar profile unavailable: {story['character_id']}")
    voice = profile["voice"]
    reference = voice["ref_file_path"]
    reference_text = voice.get("ref_text", "")
    fingerprint = speech.voice_fingerprint(reference, reference_text)
    lines = speech.spoken_lines(story)
    targets = [speech.cache_path(ROOT / "cache" / "story_tts", args.story_id, fingerprint, line)
               for line in lines]
    missing = [(line, path) for line, path in zip(lines, targets)
               if args.force or not path.is_file()]
    print(f"{story['character_name']}: {len(lines)} spoken lines, {len(missing)} to generate")
    if args.dry_run or not missing:
        return

    import numpy as np
    import requests
    import resampy
    import soundfile as sf

    server = args.tts_server.rstrip("/")
    response = requests.get(f"{server}/docs", timeout=5)
    response.raise_for_status()
    for index, (line, path) in enumerate(missing, 1):
        payload = {
            "text": line,
            "text_lang": "zh",
            "ref_audio_path": reference,
            "prompt_text": reference_text,
            "prompt_lang": "zh",
            "text_split_method": "cut5",
            "media_type": "wav",
            "streaming_mode": False,
            "speed_factor": float(voice.get("speed_factor", 1.08)),
            "fragment_interval": float(voice.get("fragment_interval", 0.1)),
        }
        response = requests.post(f"{server}/tts", json=payload, timeout=180)
        response.raise_for_status()
        audio, sample_rate = sf.read(io.BytesIO(response.content), dtype="float32", always_2d=True)
        audio = audio.mean(axis=1)
        if sample_rate != 16000:
            audio = resampy.resample(audio, sample_rate, 16000)
        audio = np.asarray(audio, dtype=np.float32)
        if audio.size == 0 or not np.isfinite(audio).all():
            raise ValueError(f"invalid generated audio: {index}/{len(missing)}")
        audio = np.clip(audio, -1.0, 1.0)
        path.parent.mkdir(parents=True, exist_ok=True)
        staging = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        try:
            with staging.open("wb") as output:
                np.save(output, audio, allow_pickle=False)
            os.replace(staging, path)
        finally:
            staging.unlink(missing_ok=True)
        print(f"{index}/{len(missing)} cached: {path.name}", flush=True)


if __name__ == "__main__":
    main()
