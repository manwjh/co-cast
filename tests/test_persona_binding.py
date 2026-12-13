#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""人设卡绑定（音色 / 语速 / 形象）的落盘与读取。

  python3 tests/test_persona_binding.py

不启服务：直接把 show.compose 的三个目录指到临时目录，测纯读写逻辑。
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import show.compose as compose


class PersonaBindingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="persona-")
        root = Path(self.tmp.name)
        self.roles = root / "roles"
        self.personas = root / "personas"
        self.roles.mkdir()
        self.personas.mkdir()
        (self.roles / "persona.md").write_text(
            "# 半拍 · 冷幽默\n\n> 我是半拍。\n", "utf-8")
        (self.personas / "laogeng.md").write_text(
            "# 老耿 · 耿直\n\n- 建议 voice_id：onyx\n\n> 我是老耿。\n", "utf-8")
        self._old = (compose.ROLES_DIR, compose.PERSONAS_DIR, compose.BINDINGS)
        compose.ROLES_DIR = self.roles
        compose.PERSONAS_DIR = self.personas
        compose.BINDINGS = self.personas / "_bindings.json"

    def tearDown(self):
        compose.ROLES_DIR, compose.PERSONAS_DIR, compose.BINDINGS = self._old
        self.tmp.cleanup()

    def card(self, pid="laogeng"):
        return next(p for p in compose.list_personas() if p["id"] == pid)

    def test_save_binding_roundtrip(self):
        compose.save_persona("laogeng",
                             "# 老耿 · 耿直\n\n- 建议 voice_id：onyx\n\n> 我是老耿。", {
            "voice": "onyx",
            "rate": 1.25,
            "avatar": {"model": "mpfb"},
        })
        p = self.card()
        self.assertEqual(p["voice"], "onyx")
        self.assertAlmostEqual(p["rate"], 1.25)
        self.assertEqual(p["avatar"], {"model": "mpfb"})
        # 正文里的「建议 voice_id」只做提示，不和绑定混为一谈
        self.assertEqual(p["voice_hint"], "onyx")

    def test_binding_follows_default_persona(self):
        compose.save_persona("banpai", "# 半拍 · 冷幽默\n\n> 我是半拍。",
                             {"voice": "nova"})
        self.assertEqual(compose.persona_binding("")["voice"], "nova")
        self.assertEqual(compose.persona_binding(None)["voice"], "nova")

    def test_partial_avatar_is_kept_partial(self):
        compose.save_persona("laogeng", "# 老耿 · 耿直\n\n> 我是老耿。",
                             {"avatar": {"model": "mpfb"}})
        self.assertEqual(compose.persona_binding("laogeng")["avatar"],
                         {"model": "mpfb"})

    def test_legacy_dimensions_are_ignored(self):
        # 旧 _bindings.json / state.json 里的 body/skin/outfit 直接丢，不回退不报错
        cb = compose.clean_binding({
            "avatar": {"model": "mpfb", "body": "tall", "skin": "tan", "outfit": "formal"},
        })
        self.assertEqual(cb["avatar"], {"model": "mpfb"})

    def test_bad_values_are_dropped_not_fatal(self):
        cb = compose.clean_binding({
            "voice": "bad id!", "rate": 9,
            "avatar": {"model": "no/slash", "skin": "deep"},
        })
        self.assertNotIn("voice", cb)
        self.assertEqual(cb["rate"], 1.4)          # 夹到上限
        self.assertNotIn("avatar", cb)              # model 非法、skin 不再收 → 整段丢

    def test_save_without_binding_keeps_old(self):
        compose.save_persona("laogeng", "# 老耿\n\n> 我是老耿。", {"voice": "echo"})
        compose.save_persona("laogeng", "# 老耿\n\n> 我是老耿。")   # 只改正文
        self.assertEqual(compose.persona_binding("laogeng")["voice"], "echo")

    def test_delete_removes_binding(self):
        compose.save_persona("laogeng", "# 老耿\n\n> 我是老耿。", {"voice": "echo"})
        self.assertTrue(compose.delete_persona("laogeng"))
        self.assertEqual(compose.persona_binding("laogeng"), {})
        self.assertFalse(compose.delete_persona("banpai"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
