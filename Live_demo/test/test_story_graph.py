"""Story content contracts, independent of optional media dependencies."""

import importlib.util
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class StoryGraphTest(unittest.TestCase):
    def test_every_choice_reaches_one_of_four_endings(self):
        provider = load_module("story_provider_test", ROOT / "choice" / "story_provider.py")
        story = provider.StoryProvider(ROOT / "data" / "story_graphs").load("zhuge_liang")
        self.assertEqual(story["character_id"], "Zhu_Geliang")
        self.assertEqual(story["protagonist_name"], "你")
        self.assertNotIn("姜颜", (ROOT / "data" / "story_graphs" / "zhuge_liang.json").read_text(encoding="utf-8"))
        self.assertIn("你自秦代一路走来", story["nodes"]["opening"]["narration"])
        self.assertIn("你静静颔首", story["endings"]["ending_1"]["text"])
        self.assertEqual(set(story["endings"]), {"ending_1", "ending_2", "ending_3", "ending_4"})
        nodes = story["nodes"]
        self.assertEqual(story["version"], "2.0.0")
        self.assertEqual(len(nodes), 44)
        self.assertEqual(nodes["a1_1_r4"]["options"][0]["next"], "ending_1")
        self.assertEqual(nodes["a1_1_r4"]["options"][1]["next"], "ending_2")
        self.assertEqual(nodes["a1_1_r4"]["options"][2]["next"], "ending_3")
        self.assertEqual(nodes["a2_1_r4"]["options"][1]["next"], "ending_1")
        reached = set()
        completed_paths = []

        def walk(node_id, seen):
            self.assertNotIn(node_id, seen, "story must not loop")
            node = nodes[node_id]
            if node["type"] == "ending":
                reached.add(node["ending_id"])
                self.assertEqual(node["round"], 5)
                completed_paths.append(seen)
                return
            self.assertEqual(len(node["options"]), 3)
            for option in node["options"]:
                self.assertEqual(nodes[option["next"]]["round"], node["round"] + 1)
                if node["round"] == 4:
                    self.assertTrue(option["reply"])
                    self.assertEqual(nodes[option["next"]]["type"], "ending")
                walk(option["next"], seen | {node_id})

        walk(story["start_node_id"], set())
        self.assertEqual(reached, set(story["endings"]))
        self.assertEqual(len(completed_paths), 81)

    def test_history_avatar_profile_points_to_story_and_live_tts(self):
        profiles = load_module("avatar_profiles_test", ROOT / "choice" / "avatar_profiles.py")
        registry = profiles.AvatarProfileRegistry(ROOT / "data" / "avatar_profiles_avatarforcing.json")
        profile = registry.get("Zhu_Geliang", enabled_only=True)
        self.assertIsNotNone(profile)
        self.assertEqual(profile["choice"]["graph_id"], "zhuge_liang")
        self.assertEqual(profile["voice_group"], "")
        self.assertTrue(Path(profile["reference_image_path"]).is_file())

    def test_only_character_speech_is_cached(self):
        provider = load_module("story_provider_speech_test", ROOT / "choice" / "story_provider.py")
        speech = load_module("story_tts_test", ROOT / "choice" / "story_tts.py")
        story = provider.StoryProvider(ROOT / "data" / "story_graphs").load("zhuge_liang")
        lines = speech.spoken_lines(story)
        self.assertEqual(len(lines), 121)
        self.assertIn(story["nodes"]["opening"]["text"], lines)
        self.assertNotIn(story["nodes"]["opening"]["narration"], lines)
        self.assertNotIn(story["nodes"]["opening"]["options"][0]["text"], lines)
        self.assertNotIn(story["endings"]["ending_1"]["text"], lines)
        self.assertIn("先生能读懂这份两难，你我已是知己。", lines)
        self.assertNotIn("羽扇一顿，笑意舒展：先生能读懂这份两难，你我已是知己。", lines)


if __name__ == "__main__":
    unittest.main()
