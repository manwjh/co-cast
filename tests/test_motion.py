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
            {"act": {"semantic": "bow"}},   # act.semantic 不在契约里：必须拒收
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
        # 下线的工具不能被调用。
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


class MotionContractTest(unittest.TestCase):
    """MCP 契约：单位写清楚、钳位要回报、pending 能看出"上一条做完没有"。"""

    def test_schema_documents_units_and_limits(self):
        tools = {t["name"]: t for t in motion_tools.list_tools()}
        cue = tools["avatar_cue"]["inputSchema"]["properties"]["cue"]
        to = cue["items"]["properties"]["go"]["properties"]["to"]
        arc_branch = [b for b in to["oneOf"]
                      if b.get("properties", {}).get("arc")][0]
        along_branch = [b for b in to["oneOf"]
                        if b.get("properties", {}).get("along")][0]
        # 单位必须是"米"：传角度是踩过的坑。
        self.assertIn("米", arc_branch["properties"]["arc"]["description"])
        self.assertIn("不是角度", arc_branch["properties"]["arc"]["description"])
        self.assertIn("米", along_branch["properties"]["along"]["description"])
        # 上限要进 schema，客户端才能在本地就夹住。
        self.assertAlmostEqual(arc_branch["properties"]["arc"]["maximum"],
                               motion_tools.ARC_S_LIMIT)
        self.assertEqual(along_branch["properties"]["along"]["maximum"],
                         motion_tools.MAX_MOVE_M)
        # wait 可选：不传就受理即返回。
        self.assertIn("wait", tools["avatar_cue"]["inputSchema"]["properties"])
        # duration 对 posture 无效，必须在描述里讲明，不能让人以为能压拍。
        duration = cue["items"]["properties"]["act"]["properties"]["duration"]
        self.assertIn("posture", duration["description"])
        self.assertIn("忽略", duration["description"])

    def test_notes_report_clamps_and_ignored_duration(self):
        result = motion_tools.call_tool("avatar_cue", {"cue": [
            {"go": {"to": {"arc": 90}}},                       # 90 米 → 夹到端点
            {"go": {"to": {"along": 99}}},                     # 99 米 → 夹到 10 米
            {"act": {"posture": "bow", "duration": 2}},        # duration 被忽略
        ]})
        self.assertTrue(result["ok"])
        notes = " / ".join(result["notes"])
        self.assertIn("arc=90.00", notes)
        self.assertIn("超出走道", notes)
        self.assertIn("along=99.00", notes)
        self.assertIn("posture(bow)", notes)
        # notes 只给调用方看，不能混进 SSE 载荷。
        self.assertNotIn("notes", result["command"])

    def test_notes_report_step_overflow(self):
        cue = [{"wait": {"seconds": 0.2}}] * 10
        result = motion_tools.call_tool("avatar_cue", {"cue": cue})
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["command"]["sequence"]), 8)
        self.assertTrue(any("第 9 步起丢弃" in n for n in result["notes"]))
        # 没被改写就不要噪音。
        self.assertNotIn("notes", motion_tools.call_tool(
            "avatar_cue", {"cue": [{"go": {"to": {"arc": 3}}}]}))

    def test_wait_seconds(self):
        self.assertIsNone(motion_tools.wait_seconds(None))
        self.assertIsNone(motion_tools.wait_seconds(False))
        self.assertIsNone(motion_tools.wait_seconds(0))
        self.assertEqual(motion_tools.wait_seconds(True), motion_tools.DEFAULT_WAIT_S)
        self.assertEqual(motion_tools.wait_seconds(8), 8.0)
        self.assertEqual(motion_tools.wait_seconds(999), motion_tools.MAX_WAIT_S)
        result = motion_tools.call_tool("avatar_cue", {"cue": [{"wait": {"seconds": 0.5}}]})
        self.assertNotIn("wait", result)          # 不传就不等
        result = motion_tools.call_tool("avatar_cue",
                                        {"cue": [{"wait": {"seconds": 0.5}}], "wait": 3})
        self.assertEqual(result["wait"], 3.0)

    def test_emotion_is_sanitized_before_leaving_mcp(self):
        """顶格 emotion 必须在这里挡住：前端 setMotion 不校验 mood 枚举。"""
        result = motion_tools.call_tool("avatar_cue", {
            "cue": [{"wait": {"seconds": 0.2}}],
            "emotion": {"mood": "angry", "head": "wiggle", "smile": 5, "arms": -2, "brows": "x"},
        })
        command = result["command"]
        self.assertEqual(command["mood"], "neutral")
        self.assertEqual(command["head"], "neutral")
        self.assertEqual(command["smile"], 1.0)
        self.assertEqual(command["arms"], 0.0)
        self.assertEqual(command["brows"], 0.05)
        notes = " / ".join(result["notes"])
        self.assertIn("mood='angry'", notes)
        self.assertIn("smile=5", notes)
        self.assertIn("arms=-2", notes)
        # 合法值原样通过，不产生噪音。
        ok = motion_tools.call_tool("avatar_cue", {
            "cue": [{"wait": {"seconds": 0.2}}],
            "emotion": {"mood": "warm", "head": "nod", "smile": 0.5},
        })
        self.assertEqual(ok["command"]["mood"], "warm")
        self.assertEqual(ok["command"]["smile"], 0.5)
        self.assertNotIn("notes", ok)

    def test_schema_enums_match_motion(self):
        """schema 里的枚举必须和 motion 的清洗集合一致，否则会互相打脸。"""
        self.assertEqual(set(motion_tools.MOODS), set(motion._MOODS))
        self.assertEqual(set(motion_tools.HEADS), set(motion._HEADS))

    def test_stale_pending_is_not_left_by_emotion_only_commands(self):
        """007ffef 回归：纯情绪（SSE 路径）不登记 pending。

        MCP 的 avatar_cue 要求 cue 非空，所以「只改情绪」只能走 SSE；那条路径
        没有终态回执，登记进去就会留下一条 age_s 一直涨、settled 永远 false
        的陈旧记录（实测过 turn_id=2、840 秒）。
        """
        async def fake_motion(_said, _ai, _feedback=None):
            return '{"emotion":{"mood":"warm","head":"nod"},"cue":[]}'

        async def fake_publish(_event, _payload):
            pass

        motion.record_issue(555, 1, "mcp")
        motion._RUNNING = False
        with patch.object(director, "motion", fake_motion), \
                patch("app.bus.publish", fake_publish):
            asyncio.run(motion._emit_motion("嗯", "好", "0024", 999))
        self.assertEqual(motion.status_snapshot()["pending"]["turn_id"], 555)

    def test_stop_only_command_does_not_register_pending(self):
        """急停没有「序列终态」可等，不该占住 pending。"""
        from app.http import avatar_io
        motion.record_issue(4244, 1, "mcp")
        asyncio.run(avatar_io.complete_motion({"turn_id": 4246, "stop": True,
                                               "source": "mcp"}, {"ok": True}))
        self.assertEqual(motion.status_snapshot()["pending"]["turn_id"], 4244)

    def test_status_pending_tracks_issue_and_settle(self):
        motion.record_issue(901, 3, "mcp")
        pending = motion.status_snapshot()["pending"]
        self.assertEqual(pending["turn_id"], 901)
        self.assertEqual(pending["steps"], 3)
        self.assertEqual(pending["source"], "mcp")
        self.assertFalse(pending["settled"])     # 还没回报终态
        motion.record_feedback({"turn_id": 901, "status": "done",
                                "session_id": "0024", "position": {"x": 0}})
        self.assertTrue(motion.status_snapshot()["pending"]["settled"])
        # 新指令发出后，旧终态不算settled：这正是"被覆盖"的样子。
        motion.record_issue(902, 2, "mcp")
        self.assertFalse(motion.status_snapshot()["pending"]["settled"])

    def test_wait_terminal(self):
        from app.http import avatar_io
        motion.record_feedback({"turn_id": 77, "status": "done", "session_id": "0024"})
        self.assertEqual(asyncio.run(avatar_io.wait_terminal(77, 0.3))["turn_id"], 77)
        # 没有这条指令的终态：等到超时返回 None，不能让调用方死等。
        self.assertIsNone(asyncio.run(avatar_io.wait_terminal(78, 0.2)))

    def test_complete_motion_returns_settled(self):
        """/__motion 的收尾：登记 issued、带回 notes、wait 能等到终态。"""
        import json as _json
        from app.http import avatar_io
        cmd = {"turn_id": 4242, "source": "mcp",
               "sequence": [{"action": "wait", "duration": 0.2}]}
        motion.record_feedback({"turn_id": 4242, "status": "done", "session_id": "0024"})
        resp = asyncio.run(avatar_io.complete_motion(
            cmd, {"ok": True, "notes": ["第 1 步 arc 超范围"], "wait": 2}))
        body = _json.loads(resp.body.decode())
        self.assertEqual(resp.status, 200)
        self.assertEqual(body["turn_id"], 4242)
        self.assertTrue(body["settled"])
        self.assertEqual(body["feedback"]["status"], "done")
        self.assertEqual(body["notes"], ["第 1 步 arc 超范围"])
        self.assertEqual(motion.status_snapshot()["pending"]["turn_id"], 4242)

    def test_complete_motion_times_out_instead_of_hanging(self):
        import json as _json
        from app.http import avatar_io
        cmd = {"turn_id": 4243, "source": "mcp", "sequence": []}
        resp = asyncio.run(avatar_io.complete_motion(cmd, {"ok": True, "wait": 0.2}))
        body = _json.loads(resp.body.decode())
        self.assertFalse(body["settled"])
        self.assertEqual(body["reason"], "timeout")
        self.assertNotIn("notes", body)

    def test_complete_motion_keeps_409_on_rejection(self):
        """门禁拒绝仍然是 409 + reason=rejected，老调用方的判断不能被改掉。"""
        import json as _json
        from app.http import avatar_io
        cmd = {"turn_id": 4244, "source": "mcp", "sequence": []}
        motion.record_feedback({"turn_id": 4244, "status": "rejected",
                                "reason": "排练中不接受外部指令"})
        resp = asyncio.run(avatar_io.complete_motion(cmd, {"ok": True}))
        body = _json.loads(resp.body.decode())
        self.assertEqual(resp.status, 409)
        self.assertEqual(body["reason"], "rejected")
        self.assertIn("排练中", body["error"])


class MotionReceiverTest(unittest.TestCase):
    def test_avatar_state_keeps_load_error(self):
        from app.http import avatar_io

        class Req:
            async def json(self):
                return {"ready": False, "loadError": "bad-model"}

        with patch("app.http.avatar_io.AVATAR_STATE", {}):
            resp = asyncio.run(avatar_io.post_avatar_state(Req()))
            self.assertEqual(resp.status, 200)
            self.assertEqual(avatar_io.AVATAR_STATE.get("loadError"), "bad-model")

    def test_motion_without_stage_is_rejected(self):
        import json
        from app.http import stage
        from app.turn.core import ACT

        class Req:
            async def json(self):
                return {"tool": "avatar_cue",
                        "arguments": {"cue": [{"wait": {"seconds": 0.2}}]}}

        with patch.dict(ACT, {"clients": {}}), \
                patch("app.bus.SUBSCRIBERS", [object()]), \
                patch("app.http.avatar_io.AVATAR_STATE", {"ready": True, "ts": 0}):
            resp = asyncio.run(stage.post_motion(Req()))
        self.assertEqual(resp.status, 503)
        self.assertEqual(json.loads(resp.body.decode()).get("reason"), "no-client")


class MotionServerTest(unittest.TestCase):
    """stdio 服务的读超时要和"连不上"分开报：前者指令可能已经下发。"""

    def test_read_timeout_points_at_status(self):
        from mcp import motion_server

        def boom(*_args, **_kwargs):
            raise TimeoutError("timed out")

        with patch("urllib.request.urlopen", boom):
            result = motion_server._post_motion("avatar_cue", {"cue": []}, 6.0)
        self.assertFalse(result["ok"])
        self.assertIn("avatar_status", result["error"])
        self.assertNotIn("连不上", result["error"])

    def test_call_timeout_follows_wait(self):
        from mcp import motion_server
        self.assertEqual(motion_server._call_timeout({}), 5.0)
        self.assertEqual(motion_server._call_timeout({"wait": 8}), 13.0)
        self.assertEqual(motion_server._call_timeout({"wait": 999}), 35.0)


class MotionEmitTest(unittest.TestCase):
    def test_spawn_schedules_emotion_emit(self):
        called = []

        async def fake_emit(said, ai, _session_id, turn_id):
            called.append((said, ai, turn_id))

        async def run():
            motion.spawn("问题", "回答", 123)
            await asyncio.sleep(0)

        old_interval = motion._MIN_INTERVAL
        motion._MIN_INTERVAL = 0.0
        motion._LAST_SPAWN = 0.0
        try:
            with patch("show.recorder.current_session", lambda: {"id": "0001"}), \
                    patch.object(motion, "_emit_motion", fake_emit):
                asyncio.run(run())
        finally:
            motion._MIN_INTERVAL = old_interval
            motion._LAST_SPAWN = 0.0
        self.assertEqual(called, [("问题", "回答", 123)])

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
