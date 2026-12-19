"""数学家自动统计总开关（2026-12-17）：默认关闭的静态回归检查。

覆盖：
  · 总开关 `BOTC_MalfAutoOn()` 默认返回 false，且自动打标只经过这一处；
  · 关闭时唤醒 / 发信息不再自动打 86 号「未正常生效」token；
  · 关闭时数学家面板不预填 / 不提示脚本算出的数字，并明确提示说书人手动填写；
  · 关闭时说书人填数后不再自动比对 / 提示错误；
  · 手动放 token 的入口不经过开关，仍然可用；
  · 其他数字题角色的自动核对不受影响。
"""

import sys
import unittest
from pathlib import Path

TOOL_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = TOOL_ROOT.parent
sys.path.insert(0, str(TOOL_ROOT))

from galaxy_check import (
    FUNCTION_DEF,
    mask_galaxy_comments_and_strings,
    matching_brace,
)

SCRIPT = PROJECT_ROOT / "scripts" / "BOTC.galaxy"


def load_script() -> str:
    return SCRIPT.read_text(encoding="utf-8-sig")


def function_body(source: str, name: str) -> str:
    """取指定函数的函数体（去掉注释与字符串，做代码结构断言时用）。"""
    clean = mask_galaxy_comments_and_strings(source)
    for match in FUNCTION_DEF.finditer(clean):
        if match.group(1) != name:
            continue
        opening = match.end() - 1
        closing = matching_brace(clean, opening)
        if closing < 0:
            continue
        return clean[opening + 1 : closing]
    raise AssertionError(f"脚本里找不到函数 {name}()")


def function_body_raw(source: str, name: str) -> str:
    """取指定函数的函数体原文（保留中文文案，做文案断言时用）。"""
    clean = mask_galaxy_comments_and_strings(source)
    for match in FUNCTION_DEF.finditer(clean):
        if match.group(1) != name:
            continue
        opening = match.end() - 1
        closing = matching_brace(clean, opening)
        if closing < 0:
            continue
        return source[opening + 1 : closing]
    raise AssertionError(f"脚本里找不到函数 {name}()")


class MathematicianAutoOffTests(unittest.TestCase):
    """自动统计总开关关闭后的四个入口与手动 token 的静态守卫。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.source = load_script()

    def test_switch_defaults_off_and_is_declared(self) -> None:
        self.assertIn("bool BOTC_MalfAutoOn () {", self.source)
        body = function_body(self.source, "BOTC_MalfAutoOn")
        self.assertIn("return false;", body)
        # 原型必须在最早的使用点之前（BOTC_ManInfoOpen 在定义之前就会调用）
        self.assertLess(
            self.source.index("bool   BOTC_MalfAutoOn ();"),
            self.source.index("if (!BOTC_MalfAutoOn())"),
        )

    def test_auto_token_mark_only_uses_switch_guard(self) -> None:
        # 86 号 token 的自动写入只允许出现在 BOTC_MalfMark 里，并且必须先过总开关
        self.assertEqual(self.source.count("+ 86] = true"), 1)
        self.assertEqual(self.source.count("+ 86] = false"), 1)   # 天亮清理，保持不变
        body = function_body(self.source, "BOTC_MalfMark")
        guard = body.index("if (!BOTC_MalfAutoOn())")
        mark = body.index("+ 86] = true")
        self.assertLess(guard, mark, "总开关必须拦在打 token 之前")
        self.assertIn("return;", body[guard:mark])

    def test_info_error_note_disabled_by_switch(self) -> None:
        body = function_body(self.source, "BOTC_MalfNote")
        guard = body.index("if (!BOTC_MalfAutoOn())")
        note = body.index("BOTC_PmStore")
        self.assertLess(guard, note, "总开关必须拦在「记一格」回执之前")

    def test_lunatic_jinx_disabled_by_switch(self) -> None:
        body = function_body(self.source, "BOTC_MalfLunCheck")
        self.assertIn("if (!BOTC_MalfAutoOn())", body)
        self.assertLess(
            body.index("if (!BOTC_MalfAutoOn())"),
            body.index("BOTC_MalfNote"),
        )

    def test_panel_answer_not_prefilled_for_mathematician(self) -> None:
        body = function_body_raw(self.source, "BOTC_MiAnswerNum")
        guard = body.index("role == 50 && !BOTC_MalfAutoOn()")
        self.assertLess(guard, body.index("BOTC_TrueNumAns"))
        self.assertIn('return "";', body[guard : body.index("BOTC_TrueNumAns")])

    def test_panel_tells_storyteller_to_fill_manually(self) -> None:
        raw = function_body_raw(self.source, "BOTC_ManInfoOpen")
        self.assertIn("自动统计已停用", raw)
        self.assertIn("请手动清点", raw)
        # 标题和提示行各有一处，避免说书人把空白 / 0 当成脚本答案
        self.assertGreaterEqual(raw.count("自动统计已停用"), 2)

    def test_number_not_auto_checked_for_mathematician(self) -> None:
        body = function_body(self.source, "BOTC_ManInfoOk")
        guard = body.index("role == 50 && !BOTC_MalfAutoOn()")
        self.assertIn("tru = -1;", body[guard:])
        # 其他数字题角色仍走原来的自动核对
        self.assertIn("tru = BOTC_TrueNumAns(role, seat);", body)

    def test_manual_token_path_untouched(self) -> None:
        body = function_body(self.source, "BOTC_TokToggleAt")
        self.assertNotIn("BOTC_MalfAutoOn", body)
        self.assertNotIn("BOTC_MalfMark", body)
        self.assertIn("g_tokOn[(((ob * 14) + seat) * 256) + t]", body)


if __name__ == "__main__":
    unittest.main()
