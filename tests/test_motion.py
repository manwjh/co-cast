# -*- coding: utf-8 -*-
"""动作导演（app/turn/motion.py）纯逻辑回归：cue 归一化、解析、反馈、事件载荷。

    python3 tests/test_motion.py

不依赖 pytest：CI 与门禁都按脚本跑。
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


class MotionCueTest(unittest.TestCase):
    def test_normalize_cue_order_and_mapping(self):
        sequence, stop = motion.normalize_cue([
            {"go": {"to": {"along": 5}, "camera": "orbit", "face": "audience"}},
            {"wait": {"seconds": 1.2}},
            {"act": {"posture": "salute"}},
        ])
        self.assertFalse(stop)
        self.assertEqual(sequence[0], {"action": "camera", "target": "orbit"})
        self.assertEqual(sequence[1], {"action": "arc_walk", "mode": "along", "delta": 5.0})
        self.assertEqual(sequence[2], {"action": "face", "target": "audience"})
        self.assertEqual(sequence[3], {"action": "wait", "duration": 1.2})
        self.assertEqual(sequence[4], {"action": "semantic", "semantic": "salute"})

    def test_normalize_cue_center_and_speed(self):
        sequence, _ = motion.normalize_cue([
            {"go": {"to": "center", "speed": 1.5}},
        ])
        self.assertEqual(sequence, [
            {"action": "walk_center", "speed": 1.5},
            {"action": "face", "target": "audience"},
        ])

    def test_normalize_cue_clamps_and_rejects(self):
        sequence, _ = motion.normalize_cue([
            {"go": {"to": {"along": 99}}},
            {"go": {"to": {"arc": 999}}},
            {"go": {"to": {"focus": "bad id!"}}},
            {"act": {"posture": "dance"}},
        ])
        self.assertEqual(sequence[0]["delta"], 10.0)
        self.assertLessEqual(abs(sequence[2]["s"]), 26.0)
        self.assertEqual(len(sequence), 4)
        self.assertEqual(sequence[1], {"action": "face", "target": "audience"})

    def test_normalize_cue_only_accepts_bow_and_salute(self):
        """作者语言只有 bow/salute：stand/walk/turn 会造出第二套走位，必须拒收。"""
        sequence, _ = motion.normalize_cue([
            {"act": {"posture": "walk"}},
            {"act": {"posture": "stand"}},
            {"act": {"posture": "turn"}},
            {"act": {"semantic": "bow"}},   # 旧字段名：已不允许
        ])
        self.assertEqual(sequence, [])

    def test_normalize_cue_stop(self):
        sequence, stop = motion.normalize_cue([{"go": {"to": "center"}}, {"stop": {}}])
        self.assertTrue(stop)
        self.assertEqual(sequence, [
            {"action": "walk_center"},
            {"action": "face", "target": "audience"},
        ])

    def test_parse_new_envelope(self):
        cmd = motion._parse(
            '{"emotion":{"mood":"warm","head":"nod","arms":0.6},'
            '"cue":[{"go":{"to":{"along":-3},"camera":"orbit"}}],"reason":"走过去"}')
        self.assertEqual(cmd["mood"], "warm")
        self.assertEqual(cmd["head"], "nod")
        self.assertEqual(cmd["arms"], 0.6)
        self.assertEqual(cmd["sequence"][0], {"action": "camera", "target": "orbit"})
        self.assertEqual(cmd["sequence"][1]["action"], "arc_walk")
        self.assertEqual(cmd["sequence"][1]["delta"], -3.0)

    def test_parse_sanitizes_emotion(self):
        cmd = motion._parse('```json\n{"emotion":{"mood":"unknown","head":"unknown",'
                            '"arms":2.5,"smile":-1,"brows":0.4},"cue":[]}\n```')
        self.assertEqual(cmd["mood"], "neutral")
        self.assertEqual(cmd["head"], "neutral")
        self.assertEqual(cmd["arms"], 1.0)
        self.assertEqual(cmd["smile"], 0.0)
        self.assertEqual(cmd["brows"], 0.4)
        self.assertNotIn("sequence", cmd)
        self.assertIsNone(motion._parse("not json"))

    def test_parse_new_stop(self):
        cmd = motion._parse('{"cue":[{"stop":{}}]}')
        self.assertTrue(cmd["stop"])

    def test_cue_tool(self):
        result = motion_tools.call_tool("avatar_cue", {"cue": [
            {"go": {"to": {"along": 3}}}, {"act": {"posture": "bow"}}]})
        self.assertTrue(result["ok"])
        self.assertEqual(result["command"]["sequence"][0]["action"], "arc_walk")
        self.assertFalse(motion_tools.call_tool("avatar_cue", {"cue": []})["ok"])
        self.assertFalse(motion_tools.call_tool("avatar_cue", {"cue": [{"go": {}}]})["ok"])


class MotionToolsTest(unittest.TestCase):
    def test_tool_definitions(self):
        tools = motion_tools.list_tools()
        self.assertEqual([t["name"] for t in tools],
                         ["avatar_cue", "avatar_status", "avatar_stop"])
        for tool in tools:
            self.assertTrue(tool["description"])
            self.assertEqual(tool["inputSchema"]["type"], "object")
        cue = tools[0]["inputSchema"]["properties"]["cue"]
        self.assertEqual(cue["maxItems"], 8)
        self.assertIn("go", cue["items"]["properties"])

    def test_call_tool(self):
        ok = motion_tools.call_tool("avatar_cue", {"cue": [{"go": {"to": "center"}}]})
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["command"], {"sequence": [
            {"action": "walk_center"},
            {"action": "face", "target": "audience"},
        ]})
        self.assertTrue(motion_tools.call_tool("avatar_stop", {})["ok"])
        self.assertFalse(motion_tools.call_tool("avatar_status", {})["ok"])
        self.assertFalse(motion_tools.call_tool("nope", {})["ok"])
        # 旧工具已删除：不能悄悄走回旧路径。
        self.assertFalse(motion_tools.call_tool("avatar_semantic", {"name": "bow"})["ok"])
        self.assertFalse(motion_tools.call_tool("avatar_perform", {"sequence": []})["ok"])


class MotionFeedbackTest(unittest.TestCase):
    def test_feedback_is_sanitized(self):
        motion.record_feedback({
            "session_id": "0016", "turn_id": 7, "status": "done",
            "action": "walk_focus", "index": 2, "position": {"x": 2.05},
            "reason": "ok",
        })
        self.assertEqual(motion._LAST_FEEDBACK["session_id"], "0016")
        self.assertEqual(motion._LAST_FEEDBACK["turn_id"], 7)
        self.assertEqual(motion._LAST_FEEDBACK["status"], "done")
        self.assertEqual(motion._LAST_FEEDBACK["position"]["x"], 2.05)


class MotionEmitTest(unittest.TestCase):
    def test_emit_carries_session_turn_and_issue_time(self):
        async def fake_motion(_said, _ai, _feedback=None):
            return '{"emotion":{"mood":"curious","head":"tilt","arms":0.4,"smile":0.2,"brows":0.7},"cue":[]}'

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
