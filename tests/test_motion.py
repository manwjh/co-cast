# -*- coding: utf-8 -*-
"""动作导演（app/turn/motion.py）纯逻辑回归：解析、反馈清洗、事件载荷。

    python3 tests/test_motion.py

不依赖 pytest：CI 与门禁都按脚本跑（用 pytest fixture 时单独跑会
ModuleNotFoundError，audit 还会把没人调用的顶层用例判成死函数）。
"""

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.turn import motion
from app.turn import motion_tools
from show import director


class MotionParseTest(unittest.TestCase):
    def test_parse_sanitizes_fields(self):
        raw = '```json\n{"mood":"excited","head":"nod","arms":2.5,"smile":-1,' \
              '"brows":0.4,"reason":"接住情绪"}\n```'
        cmd = motion._parse(raw)
        self.assertEqual(cmd, {
            "mood": "excited", "head": "nod", "arms": 1.0,
            "smile": 0.0, "brows": 0.4, "reason": "接住情绪",
        })
        self.assertIsNone(motion._parse("not json"))
        self.assertEqual(
            motion._parse('{"mood":"unknown","head":"unknown"}')["mood"], "neutral")

    def test_parse_nested_sequence_and_filters(self):
        raw = '{"mood":"curious","head":"tilt","arms":0.4,"smile":0.2,"brows":0.7,"sequence":[' \
              '{"action":"walk_to","target":"human"},' \
              '{"action":"gesture","name":"point","target":"content","duration":2.5},' \
              '{"action":"walk_to","target":"moon"},' \
              '{"action":"dance"}]}'
        cmd = motion._parse(raw)
        self.assertIsNotNone(cmd)
        self.assertEqual(len(cmd["sequence"]), 2)
        self.assertEqual(cmd["sequence"][0],
                         {"action": "walk_to", "target": "human"})
        self.assertEqual(cmd["sequence"][1]["name"], "point")
        self.assertEqual(cmd["sequence"][1]["duration"], 2.5)


class MotionSemanticTest(unittest.TestCase):
    def test_parse_accepts_top_level_semantic(self):
        cmd = motion._parse('{"mood":"warm","semantic":"bow"}')
        self.assertEqual(cmd["semantic"], "bow")
        self.assertNotIn("semantic", motion._parse('{"mood":"warm","semantic":"dance"}'))

    def test_sequence_keeps_semantic_step(self):
        cmd = motion._parse('{"sequence":['
                             '{"action":"semantic","semantic":"salute","duration":3},'
                             '{"action":"semantic","semantic":"dance"},'
                             '{"action":"walk_to","target":"human"}]}')
        self.assertEqual(cmd["sequence"][0],
                         {"action": "semantic", "semantic": "salute", "duration": 3.0})
        self.assertEqual(len(cmd["sequence"]), 2)


class MotionToolsTest(unittest.TestCase):
    def test_tool_definitions(self):
        tools = motion_tools.list_tools()
        self.assertEqual([t["name"] for t in tools],
                         ["avatar_semantic", "avatar_perform", "avatar_stop"])
        for tool in tools:
            self.assertTrue(tool["description"])
            self.assertEqual(tool["inputSchema"]["type"], "object")
        self.assertEqual(motion_tools.list_tools()[0]["inputSchema"]
                         ["properties"]["name"]["enum"], list(motion_tools.SEMANTICS))

    def test_call_tool_validates(self):
        ok = motion_tools.call_tool("avatar_semantic", {"name": "bow"})
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["command"], {"semantic": "bow"})
        self.assertFalse(motion_tools.call_tool("avatar_semantic", {"name": "dance"})["ok"])
        self.assertFalse(motion_tools.call_tool("avatar_semantic", None)["ok"])
        self.assertFalse(motion_tools.call_tool("nope", {})["ok"])
        self.assertEqual(motion_tools.call_tool("avatar_stop", {})["command"], {"stop": True})

    def test_perform_filters_sequence(self):
        result = motion_tools.call_tool("avatar_perform", {"sequence": [
            {"action": "semantic", "semantic": "salute"},
            {"action": "semantic", "semantic": "dance"},
            {"action": "walk_to", "target": "human"},
        ]})
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["command"]["sequence"]), 2)
        self.assertFalse(motion_tools.call_tool("avatar_perform", {"sequence": []})["ok"])


class MotionFeedbackTest(unittest.TestCase):
    def test_feedback_is_sanitized(self):
        motion.record_feedback({
            "session_id": "0016", "turn_id": 7, "status": "done",
            "action": "walk_to", "index": 2, "position": {"x": 2.05},
            "reason": "ok",
        })
        self.assertEqual(motion._LAST_FEEDBACK["session_id"], "0016")
        self.assertEqual(motion._LAST_FEEDBACK["turn_id"], 7)
        self.assertEqual(motion._LAST_FEEDBACK["status"], "done")
        self.assertEqual(motion._LAST_FEEDBACK["position"]["x"], 2.05)


class MotionEmitTest(unittest.TestCase):
    def test_emit_carries_session_turn_and_issue_time(self):
        async def fake_motion(_said, _ai, _feedback=None):
            return '{"mood":"curious","head":"tilt","arms":0.4,"smile":0.2,"brows":0.7}'

        sent = {}

        async def fake_publish(event, payload):
            sent["event"] = event
            sent["payload"] = payload

        motion._RUNNING = False
        with patch.object(director, "motion", fake_motion), \
                patch("app.bus.publish", fake_publish):
            asyncio.run(motion._emit_motion("问题", "回答", "0016", 7))

        self.assertEqual(sent["event"], "motion")
        payload = sent["payload"]
        self.assertEqual(payload["session_id"], "0016")
        self.assertEqual(payload["turn_id"], 7)
        self.assertEqual(payload["mood"], "curious")
        self.assertEqual(payload["head"], "tilt")
        self.assertGreater(payload["issued_at"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
