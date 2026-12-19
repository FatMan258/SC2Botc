"""「博学小助手」只读面板的回归检查。

覆盖：
  · 说书人工具面板里存在【博学小助手】入口按钮，且不与现有按钮重名；
  · 面板文案节点数 = 10 个分类 + 40 条候选信息，文案与顺序逐条对照；
  · 右下角有【关闭】，点击只收起面板（不恢复说书人工具面板）；
  · 面板在 BOTC_Init 里创建，并随 BOTC_HideAllUI 一起收起。

本轮只做展示与关闭，不涉及博学者玩法、不发送信息、不做选两条与真假确认。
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

CATEGORIES = [
    "1 阵营分布",
    "2 座位关系",
    "3 角色构成",
    "4 人数统计",
    "5 醉酒与中毒",
    "6 夜间行动",
    "7 死亡与处决",
    "8 能力交互",
    "9 复合约束",
    "10 历史与公开事件",
]

ITEMS = [
    "· 你的两名邻座阵营不同。",
    "· 至少两名邪恶玩家相邻。",
    "· 当前死者全是善良玩家。",
    "· 至少一名镇民是邪恶的。",
    "· 恶魔坐在两名镇民之间。",
    "· 按最短座位路径，你与恶魔之间恰好隔一人。",
    "· 2号和3号玩家的阵营相同。",
    "· 至少一名爪牙与恶魔拥有同一名邻座。",
    "· 钟表匠在场。",
    "· 3号玩家是一名外来者。",
    "· 当前至少两名玩家拥有相同角色。",
    "· 恶魔最初拿到的伪装中有外来者。",
    "· 游戏开始时恰好有一名外来者。",
    "· 当前恰好有一名爪牙存活。",
    "· 存活善良人数至少是存活邪恶人数的两倍。",
    "· 已死亡的外来者和爪牙人数相同。",
    "· 昨晚至少有一名镇民中毒。",
    "· 当前所有外来者都清醒且健康。",
    "· 当前有人因自身能力而醉酒。",
    "· 昨晚有醉酒或中毒的镇民获得了正确信息。",
    "· 昨晚恶魔选择了你的邻座之一。",
    "· 昨晚有一名善良玩家选择了自己。",
    "· 昨晚有人被两种角色的能力选中。",
    "· 昨晚首位因自身能力被唤醒的玩家是善良的。",
    "· 首位被处决的玩家是外来者。",
    "· 昨晚有玩家因镇民能力而免于死亡。",
    "· 昨晚有人在未被恶魔选中的情况下死亡。",
    "· 本局至少一次处决未杀死被处决者。",
    "· 钟表匠首夜获得的信息是正确的。",
    "· 昨晚僧侣保护的玩家被恶魔选择了。",
    "· 昨晚有玩家因麻脸巫婆的能力改变了角色。",
    "· 某名死者的能力仍可影响存活玩家。",
    "· 3号、5号、7号玩家中至少包含两种角色类型。",
    "· 3号与6号阵营不同，且善良的那人与你相邻。",
    "· 每名外来者都与至少一名邪恶玩家相邻。",
    "· 至少一名存活爪牙与死者相邻。",
    "· 本局有人改变过阵营。",
    "· 当前至少有一名存活玩家曾经死亡。",
    "· 昨天首位公开提名的玩家是善良的。",
    "· 昨天最后投出赞成票的玩家是邪恶的。",
]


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


def string_assignments(body: str, array: str) -> list[str]:
    """按出现顺序取出 `g_xxx[n] = "文案";` 里的全部文案。"""
    pattern = re.compile(rf'{array}\[(\d+)\]\s*=\s*"([^"]*)";')
    found = [(int(match.group(1)), match.group(2)) for match in pattern.finditer(body)]
    if [index for index, _ in found] != list(range(len(found))):
        raise AssertionError(f"{array} 的下标不是从 0 连续递增：{[i for i, _ in found]}")
    return [text for _, text in found]


class ScholarPanelScriptTests(unittest.TestCase):
    """源码守卫：入口按钮、文案节点数、关闭接线与初始化。"""

    def test_entry_button_lives_in_teller_tool_panel(self) -> None:
        body = function_body_raw(load_script(), "BOTC_BuildSpec")
        self.assertIn(
            'g_scholarBtn = BOTC_NewButton(g_specDlg, 240, 56, 345, 266, "博学小助手");',
            body,
        )

    def test_entry_label_is_unique(self) -> None:
        source = load_script()
        self.assertEqual(source.count('"博学小助手"'), 1, "入口按钮文案不得与现有按钮重名")

    def test_entry_declared_and_clicked(self) -> None:
        source = load_script()
        self.assertIn("int         g_scholarBtn;", source)
        body = function_body(source, "BOTC_ClickDo")
        self.assertIn("if (c == g_scholarBtn) {", body)
        self.assertIn("BOTC_ScholarOpen();", body)

    def test_panel_title_and_hint_verbatim(self) -> None:
        raw = function_body_raw(load_script(), "BOTC_BuildScholar")
        self.assertIn('StringToText("血染钟楼｜博学者常用信息")', raw)
        self.assertIn('StringToText("按魔典选两条，确认一真一假。邻座按原座位。")', raw)

    def test_category_nodes_exact(self) -> None:
        raw = function_body_raw(load_script(), "BOTC_BuildScholar")
        self.assertEqual(string_assignments(raw, "g_scholarCat"), CATEGORIES)

    def test_item_nodes_exact(self) -> None:
        raw = function_body_raw(load_script(), "BOTC_BuildScholar")
        self.assertEqual(string_assignments(raw, "g_scholarItem"), ITEMS)

    def test_text_node_capacity_matches_content(self) -> None:
        source = load_script()
        self.assertIn("int[10]     g_scholarCatLbl;", source)
        self.assertIn("int[40]     g_scholarItemLbl;", source)
        self.assertIn("string[10]  g_scholarCat;", source)
        self.assertIn("string[40]  g_scholarItem;", source)
        self.assertEqual(len(CATEGORIES) + len(ITEMS), 50)

    def test_layout_covers_all_fifty_nodes(self) -> None:
        body = function_body(load_script(), "BOTC_BuildScholar")
        # 两栏各 5 个分类，每个分类 4 条：10 + 40 全部有控件
        self.assertIn("for (i = 0; i < 10; i += 1)", body)
        self.assertIn("if (i < 5)", body)
        self.assertIn("for (j = 0; j < 4; j += 1)", body)
        self.assertIn("g_scholarCatLbl[i] = BOTC_NewLabel(", body)
        self.assertIn("g_scholarItemLbl[(i * 4) + j] = BOTC_NewLabel(", body)

    def test_close_button_sits_bottom_right(self) -> None:
        raw = function_body_raw(load_script(), "BOTC_BuildScholar")
        match = re.search(
            r'g_scholarClose = BOTC_NewButton\(g_scholarDlg, (\d+), (\d+), (\d+), (\d+), "关闭"\);',
            raw,
        )
        self.assertIsNotNone(match, "面板右下角必须有一枚【关闭】按钮")
        width, height, x, y = (int(value) for value in match.groups())
        self.assertGreaterEqual(x, 900, "关闭按钮必须靠右")
        self.assertGreaterEqual(y, 800, "关闭按钮必须在面板底部")
        self.assertEqual((x + width, y + height), (1160, 900), "关闭按钮应贴面板右下角")

    def test_close_only_hides_panel(self) -> None:
        source = load_script()
        close_body = function_body(source, "BOTC_ScholarClose")
        self.assertIn("DialogSetVisible(g_scholarDlg, PlayerGroupAll(), false);", close_body)
        # 【关闭】只收起面板：不再恢复说书人工具面板（用户 2026-12-17 改口径）。
        self.assertNotIn("BOTC_SpecOpen();", close_body)
        self.assertNotIn("BOTC_SpecClose();", close_body)
        dispatch = function_body(source, "BOTC_ClickDo")
        self.assertIn("if (c == g_scholarClose) {", dispatch)
        self.assertIn("BOTC_ScholarClose();", dispatch)

    def test_open_replaces_tool_panel_for_teller(self) -> None:
        source = load_script()
        open_body = function_body(source, "BOTC_ScholarOpen")
        self.assertIn("BOTC_SpecClose();", open_body)
        self.assertIn(
            "DialogSetVisible(g_scholarDlg, PlayerGroupSingle(g_teller), true);", open_body
        )

    def test_close_click_is_teller_only(self) -> None:
        dispatch = function_body(load_script(), "BOTC_ClickDo")
        start = dispatch.index("if (c == g_scholarClose) {")
        block = dispatch[start : dispatch.index("return true;", start)]
        self.assertIn("if (p == g_teller)", block)

    def test_panel_built_and_hidden(self) -> None:
        source = load_script()
        self.assertIn("BOTC_BuildScholar();", function_body(source, "BOTC_Init"))
        self.assertIn(
            "DialogSetVisible(g_scholarDlg, PlayerGroupAll(), false);",
            function_body(source, "BOTC_HideAllUI"),
        )

    def test_tool_panel_closes_scholar(self) -> None:
        body = function_body(load_script(), "BOTC_SpecOpen")
        self.assertIn("DialogSetVisible(g_scholarDlg, PlayerGroupAll(), false);", body)


if __name__ == "__main__":
    unittest.main()
