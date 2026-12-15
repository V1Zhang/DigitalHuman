"""The character's spoken lines in a fixed story, excluding on-screen prose."""

import hashlib
import json
from pathlib import Path


STAGE_DIRECTIONS = {
    "羽扇一顿，笑意舒展", "神色黯淡", "笑意浅浅", "从容答道",
    "默然片刻", "羽扇轻扬", "神色凝重", "羽扇轻摇，眼底清明",
    "展扇一笑", "羽扇轻扬，神色安然", "笑", "神色淡下",
}


def spoken_text(text: str) -> str:
    text = str(text or "").strip()
    if text.startswith("（") and "）" in text:
        text = text.partition("）")[2].strip()
    prefix, separator, remainder = text.partition("：")
    if separator and prefix in STAGE_DIRECTIONS:
        text = remainder.strip()
    return text


def spoken_lines(story: dict) -> list[str]:
    """Return only dialogue nodes and character replies on ending choices."""
    nodes = story["nodes"]
    lines = []
    for node in nodes.values():
        if node.get("type") != "dialogue":
            continue
        line = spoken_text(node.get("text", ""))
        if line:
            lines.append(line)
        for option in node.get("options", []):
            if nodes[option["next"]].get("type") == "ending":
                line = spoken_text(option.get("reply", ""))
                if line:
                    lines.append(line)
    return list(dict.fromkeys(lines))


def voice_fingerprint(reference_audio: str | Path, reference_text: str) -> str:
    audio_hash = hashlib.sha256(Path(reference_audio).read_bytes()).hexdigest()
    payload = json.dumps([audio_hash, reference_text], ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def cache_path(root: Path, story_id: str, fingerprint: str, text: str) -> Path:
    if not story_id or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789_" for c in story_id):
        raise ValueError("invalid story_id")
    text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return Path(root) / story_id / fingerprint / f"{text_hash}.npy"
