"""Fixed three-choice stories for historical avatars."""

import json
from pathlib import Path
from threading import Lock


class StoryProvider:
    def __init__(self, root: Path):
        self.root = Path(root)
        self._lock = Lock()
        self._cache = {}

    def load(self, story_id: str) -> dict:
        if not self._valid_id(story_id):
            raise ValueError("invalid story_id")
        path = self.root / f"{story_id}.json"
        stamp = path.stat().st_mtime_ns
        with self._lock:
            cached = self._cache.get(story_id)
            if cached and cached[0] == stamp:
                return cached[1]
            story = json.loads(path.read_text(encoding="utf-8"))
            self.validate(story, story_id)
            self._cache[story_id] = (stamp, story)
            return story

    @staticmethod
    def _valid_id(story_id: str) -> bool:
        return bool(story_id) and all(
            c.isascii() and (c.isalnum() or c == "_") for c in story_id
        )

    def has(self, story_id: str) -> bool:
        return self._valid_id(story_id) and (self.root / f"{story_id}.json").is_file()

    @staticmethod
    def validate(story: dict, story_id: str) -> None:
        if story.get("schema_version") != "story_graph_v1" or story.get("story_id") != story_id:
            raise ValueError("invalid story schema or id")
        nodes = story.get("nodes")
        endings = story.get("endings")
        if not isinstance(nodes, dict) or not isinstance(endings, dict):
            raise ValueError("story nodes and endings are required")
        start = story.get("start_node_id")
        if start not in nodes:
            raise ValueError("story start node is missing")
        for node_id, node in nodes.items():
            if node.get("type") == "ending":
                if node.get("ending_id") not in endings:
                    raise ValueError(f"unknown ending: {node_id}")
                continue
            options = node.get("options", [])
            if len(options) != 3 or {item.get("slot") for item in options} != {0, 1, 2}:
                raise ValueError(f"story node needs three SSVEP options: {node_id}")
            for option in options:
                if option.get("next") not in nodes or not option.get("text"):
                    raise ValueError(f"broken story branch: {node_id}/{option.get('id')}")
        visited = set()
        pending = [start]
        while pending:
            node_id = pending.pop()
            if node_id in visited:
                continue
            visited.add(node_id)
            pending.extend(item["next"] for item in nodes[node_id].get("options", []))
        if visited != set(nodes):
            raise ValueError(f"unreachable story nodes: {set(nodes) - visited}")
