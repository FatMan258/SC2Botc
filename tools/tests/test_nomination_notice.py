"""「今日提名次数已用完」公聊提醒的回归检查。

覆盖：
  · 次数用尽的那一刻只发一条公聊系统信息；
  · 同一天重复点击 / 重复判定不会重复发；
  · 次日（BOTC_NomReset 清回 g_nomDayCount 与 g_nomFullSaid）再次用尽还能发；
  · 文案与通道沿用现有公聊公告（BOTC_PubAnnounce），不走私聊 / 说书人提示。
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


def block_after(source: str, condition: str) -> str:
    """取 `condition { ... }` 这一段（condition 为函数体里的一段原文）。"""
    start = source.find(condition)
    if start < 0:
        raise AssertionError(f"找不到代码块 {condition}")
    opening = source.find("{", start + len(condition))
    if opening < 0:
        raise AssertionError(f"代码块 {condition} 没有左花括号")
    depth = 0
    for index in range(opening, len(source)):
        char = source[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[opening + 1 : index]
    raise AssertionError(f"代码块 {condition} 没有闭合")


class NominationNoticeModel:
    """与 BOTC_NomFullNotice 同口径的记账模型：先查当天标记，再查次数，最后置标记并播报。"""

    def __init__(self, day_max: int = 4) -> None:
        self.day_max = day_max
        self.count = 0
        self.said = False
        self.messages = []

    def notice(self) -> None:
        if self.said:
            return
        if self.count < self.day_max:
            return
        self.said = True
        self.messages.append("【提名阶段】今日提名次数已用完，不能再发起提名。")

    def nominate(self) -> None:
        """BOTC_NomPick 成功发起一次提名：先加次数，再用尽判定。"""
        self.count += 1
        if self.count >= self.day_max:
            self.notice()

    def try_nominate(self) -> None:
        """BOTC_NomWant / BOTC_NomPick 的上限兜底判定。"""
        if self.count >= self.day_max:
            self.notice()

    def new_day(self) -> None:
        """BOTC_NomReset：跨天 / 入夜 / 新局。"""
        self.count = 0
        self.said = False


class NominationNoticeBehaviourTests(unittest.TestCase):
    """行为：用尽发一次、当天不重复、次日重置后还能再发。"""

    def test_notice_sent_when_quota_runs_out(self) -> None:
        model = NominationNoticeModel(4)
        for _ in range(3):
            model.nominate()
        self.assertEqual(model.messages, [], "还没用尽时不能播报")
        model.nominate()
        self.assertEqual(len(model.messages), 1, "次数用尽的那一刻必须发一条公聊信息")

    def test_same_day_never_repeats(self) -> None:
        model = NominationNoticeModel(4)
        for _ in range(4):
            model.nominate()
        self.assertEqual(len(model.messages), 1)
        # 重复点击【发起提名】/ 重新进入提名环节 / 投票结算再次判定
        model.try_nominate()
        model.try_nominate()
        model.notice()
        self.assertEqual(len(model.messages), 1, "同一天只允许播报一次")

    def test_next_day_can_notice_again(self) -> None:
        model = NominationNoticeModel(4)
        for _ in range(4):
            model.nominate()
        model.new_day()
        for _ in range(3):
            model.nominate()
        self.assertEqual(len(model.messages), 1, "次日重置后、再次用尽之前仍然静默")
        model.nominate()
        self.assertEqual(len(model.messages), 2, "次日再次用尽要能再发一条")


class NominationNoticeScriptTests(unittest.TestCase):
    """源码守卫：函数实现、唯一文案、调用点与重置接线。"""

    def test_flag_declared(self) -> None:
        source = load_script()
        self.assertIn("bool        g_nomFullSaid;", source)

    def test_helper_guards_before_sending(self) -> None:
        body = function_body(load_script(), "BOTC_NomFullNotice")
        self.assertIn("if (g_nomFullSaid)", body)
        self.assertIn("if (g_nomDayCount < BOTC_NomDayMax())", body)
        # 先置标记、再播报：即使公告路径重入也不会发第二条
        self.assertLess(body.index("g_nomFullSaid = true;"), body.index("BOTC_PubAnnounce("))

    def test_helper_is_public_channel_only(self) -> None:
        raw = function_body_raw(load_script(), "BOTC_NomFullNotice")
        self.assertIn("BOTC_PubAnnounce(", raw)
        self.assertIn("【提名阶段】今日提名次数已用完", raw)
        self.assertNotIn("BOTC_PmInfo", raw)
        self.assertNotIn("BOTC_Notice(", raw)

    def test_message_literal_has_single_source(self) -> None:
        source = load_script()
        self.assertEqual(source.count("今日提名次数已用完"), 1)

    def test_increment_point_calls_notice(self) -> None:
        body = function_body(load_script(), "BOTC_NomPick")
        increment = body.index("g_nomDayCount = g_nomDayCount + 1;")
        limit_block = block_after(
            body[increment:], "if (g_nomDayCount >= BOTC_NomDayMax())"
        )
        self.assertIn("BOTC_NomFullNotice();", limit_block)

    def test_limit_branches_call_notice(self) -> None:
        want = function_body(load_script(), "BOTC_NomWant")
        want_block = block_after(want, "if (g_nomDayCount >= BOTC_NomDayMax())")
        self.assertIn("BOTC_NomFullNotice();", want_block)
        pick = function_body(load_script(), "BOTC_NomPick")
        pick_block = block_after(
            pick, "if (!force && g_nomDayCount >= BOTC_NomDayMax())"
        )
        self.assertIn("BOTC_NomFullNotice();", pick_block)
        nom_open = function_body(load_script(), "BOTC_NomOpen")
        open_block = block_after(nom_open, "if (nomLeft <= 0)")
        self.assertIn("BOTC_NomFullNotice();", open_block)

    def test_reset_clears_flag_with_day_count(self) -> None:
        body = function_body(load_script(), "BOTC_NomReset")
        self.assertIn("g_nomDayCount = 0;", body)
        self.assertIn("g_nomFullSaid = false;", body)


if __name__ == "__main__":
    unittest.main()
