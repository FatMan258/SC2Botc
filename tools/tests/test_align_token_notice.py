"""开局前阵营 token（善良 14 / 邪恶 15）与首夜「阵营已改变」提醒的回归检查。

覆盖：
  · 四种组合：镇民 / 外来者标善良、爪牙 / 恶魔标邪恶 → 不提醒；
    镇民 / 外来者标邪恶、爪牙 / 恶魔标善良 → 首夜提醒；
  · 正式开始前不给目标玩家发任何私聊；
  · 提醒只发一次（先清待提醒标记再发，且只有一个调用点）；
  · 撤掉 token / 改成同阵营后待提醒标记被清回，不会重复私聊；
  · 第二局与「取消正式开始」清空待提醒标记。

同时检查身份标记弹窗底部按钮的文案分工（模式 0 =「关闭」，其余模式仍是「取消」）。
"""

import re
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


def notice_needed(has_align_token: bool, base_align: int, now_align: int) -> bool:
    """规则矩阵（与 BOTC_AlignTokenFirstNightNotice 的判定条件同口径）：
    身上有善良 / 邪恶 token、固有阵营与当前阵营都是 0/1、且两者不同 → 才提醒。
    """
    if not has_align_token:
        return False
    if base_align < 0 or base_align > 1:
        return False
    if now_align < 0 or now_align > 1:
        return False
    return base_align != now_align


class AlignFlipNoticeMatrixTests(unittest.TestCase):
    """四种组合 + 撤销 + 未接入角色。"""

    def test_good_role_with_good_token_silent(self) -> None:
        # 镇民 / 外来者 + 善良：本来就一致
        self.assertFalse(notice_needed(True, 0, 0))

    def test_good_role_with_evil_token_notices(self) -> None:
        # 镇民 / 外来者被标邪恶：真翻转
        self.assertTrue(notice_needed(True, 0, 1))

    def test_evil_role_with_good_token_notices(self) -> None:
        # 爪牙 / 恶魔被标善良：真翻转
        self.assertTrue(notice_needed(True, 1, 0))

    def test_evil_role_with_evil_token_silent(self) -> None:
        # 爪牙 / 恶魔 + 邪恶：本来就一致
        self.assertFalse(notice_needed(True, 1, 1))

    def test_token_removed_is_silent(self) -> None:
        # 撤销标记：身上已经没有善良 / 邪恶 token，不可能再提醒
        self.assertFalse(notice_needed(False, 0, 0))
        self.assertFalse(notice_needed(False, 1, 0))

    def test_unmarked_role_is_not_applicable(self) -> None:
        # 还没接入的角色 / 没标身份的座位：固有阵营 -1，不适用
        self.assertFalse(notice_needed(True, -1, 1))

    def test_script_matrix_conditions(self) -> None:
        """源码里必须保留这三条判定，模型才和实现对得上。"""
        body = function_body(load_script(), "BOTC_AlignTokenFirstNightNotice")
        self.assertIn("g_tokOn[(((g_teller * 14) + q) * 256) + 14]", body)
        self.assertIn("g_tokOn[(((g_teller * 14) + q) * 256) + 15]", body)
        self.assertIn("BOTC_RoleAlign(BOTC_SeatTrueRole(q))", body)
        self.assertIn("BOTC_SeatAlign(q)", body)
        self.assertIn("if (baseA == nowA)", body)
        self.assertIn("if (baseA < 0 || baseA > 1 || nowA < 0 || nowA > 1)", body)


class AlignFlipNoticeTimingTests(unittest.TestCase):
    """提醒时机：正式开始前不私聊、只在首夜发一次、文案不泄露原角色。"""

    def test_no_private_message_before_start(self) -> None:
        body = function_body(load_script(), "BOTC_TokToggleAt")
        pre_start = block_after(body, "if (ob == g_teller && !g_started)")
        self.assertIn("BOTC_AlignFlipPendMark(seat)", pre_start)
        self.assertNotIn("BOTC_PmInfo", pre_start)

    def test_post_start_branch_keeps_existing_message(self) -> None:
        body = function_body(load_script(), "BOTC_TokToggleAt")
        started = block_after(body, "if (ob == g_teller && g_started)")
        self.assertIn("BOTC_AlignTellSeat(seat, newA)", started)

    def test_identity_panel_align_buttons_bookkeep_only(self) -> None:
        """身份面板的善良 / 邪恶勾选（同一对 token）在开局前也只记账。"""
        body = function_body(load_script(), "BOTC_PickApplyAlign")
        pre_start = block_after(body, "if (!g_started)")
        self.assertIn("BOTC_AlignFlipPendMark(seat)", pre_start)
        self.assertNotIn("BOTC_PmInfo", pre_start)

    def test_notice_has_single_call_site_in_first_night(self) -> None:
        source = load_script()
        self.assertEqual(source.count("BOTC_AlignTokenFirstNightNotice ();"), 1)
        setup = function_body(source, "BOTC_FirstNightMarkerSetup")
        self.assertIn("BOTC_AlignTokenFirstNightNotice();", setup)

    def test_notice_is_sent_only_once(self) -> None:
        body = function_body(load_script(), "BOTC_AlignTokenFirstNightNotice")
        clear = body.find("g_alignFlipPend[g_who[q]] = false;")
        send = body.find("BOTC_AlignTellSeat(q, nowA)")
        self.assertGreaterEqual(clear, 0)
        self.assertGreaterEqual(send, 0)
        self.assertLess(clear, send, "必须先清待提醒标记再发私聊，重复进入才不会说第二次")

    def test_notice_reuses_generic_align_message(self) -> None:
        """首夜提醒沿用通用的「阵营转变」文案与私聊通道，不单独维护专属文案。"""
        notice = function_body(load_script(), "BOTC_AlignTokenFirstNightNotice")
        self.assertIn("BOTC_AlignTellSeat(q, nowA)", notice)
        self.assertNotIn("BOTC_PmInfo", notice)      # 私聊通道只在通用函数里
        self.assertNotIn("【阵营", notice)           # 首夜没有自己的一份文案
        self.assertNotIn("g_roleName", notice)       # 也不写原角色
        # 手动打 / 撤 token 的路径不再各写一份文案，统一调通用函数
        toggle = function_body_raw(load_script(), "BOTC_TokToggleAt")
        self.assertIn("BOTC_AlignTellSeat(seat, newA)", toggle)
        self.assertNotIn("你的阵营转变为", toggle)
        tell = function_body_raw(load_script(), "BOTC_AlignTellSeat")
        # 合并后玩家侧文案统一走 BOTC_TellAlignChange() → BOTC_InfoAlignLine()，不在这里复制字面量。
        self.assertIn("BOTC_TellAlignChange(seat, newA)", tell)
        self.assertNotIn("BOTC_PmInfo", tell)
        self.assertIn("【阵营转变】", tell)

    def test_notice_requires_started_game(self) -> None:
        body = function_body(load_script(), "BOTC_AlignTokenFirstNightNotice")
        self.assertIn("if (!g_seatOn[q]", body)
        self.assertNotIn("g_started = true", body)


class AlignTokenPreStartAllowTests(unittest.TestCase):
    """正式开始前允许放置善良 / 邪恶 token。"""

    def test_prestart_whitelist_allows_align_tokens(self) -> None:
        body = function_body(load_script(), "BOTC_TokToggleAt")
        # 认知偏差（8 / 49 / 118 / 140）、天使庇护（220）与阵营（14 / 15）一起放行
        self.assertIn(
            "t != 8 && t != 49 && t != 118 && t != 140 && t != 220 && t != 14 && t != 15",
            body,
        )


class AlignFlipPendCleanupTests(unittest.TestCase):
    """撤销、第二局、取消正式开始都要把待提醒标记清干净。"""

    def test_pend_is_recomputed_on_every_toggle(self) -> None:
        body = function_body(load_script(), "BOTC_AlignFlipPendMark")
        self.assertIn("g_alignFlipPend[g_who[seat]] = true;", body)
        self.assertIn("g_alignFlipPend[g_who[seat]] = false;", body)
        self.assertIn("baseA != nowA", body)

    def test_reset_game_vars_clears_pend(self) -> None:
        body = function_body(load_script(), "BOTC_ResetGameVars")
        self.assertIn("g_alignFlipPend[i] = false;", body)

    def test_grim_clear_all_rows_clears_pend(self) -> None:
        body = function_body(load_script(), "BOTC_GrimClearAllRows")
        self.assertIn("g_alignFlipPend[ob] = false;", body)

    def test_pend_declared_per_player(self) -> None:
        """按物理玩家记（[PLAYER]），换座位不需要对调，也就不会漏搬。"""
        source = load_script()
        match = re.search(
            r"((?:^//.*\n)*)^bool\[14\]\s+g_alignFlipPend\s*;", source, re.MULTILINE
        )
        self.assertIsNotNone(match)
        self.assertIn("[PLAYER]", match.group(1))


class PickPanelCloseButtonTextTests(unittest.TestCase):
    """身份标记弹窗底部按钮文案：模式 0 是「关闭」，其余模式仍是「取消」。"""

    def test_identity_panel_repaint_uses_close(self) -> None:
        body = function_body_raw(load_script(), "BOTC_PickFilter")
        mode0 = block_after(body, "if (g_pickMode[p] == 0)")
        self.assertIn('StringToText("关闭")', mode0)
        self.assertNotIn('StringToText("取消")', mode0)
        else_branch = block_after(body, "else")
        self.assertIn('StringToText("取消")', else_branch)

    def test_identity_panel_default_label_is_close(self) -> None:
        source = load_script()
        self.assertIn(
            'g_pickClose = BOTC_NewButton(g_pickDlg, 200, 40, 950, 812, "关闭");', source
        )


if __name__ == "__main__":
    unittest.main()
