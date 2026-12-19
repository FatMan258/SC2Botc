import sys
import unittest
from pathlib import Path

TOOL_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = TOOL_ROOT.parent
sys.path.insert(0, str(TOOL_ROOT))

from galaxy_check import (
    find_guard_order_regression_errors,
    find_static_text_initialization_errors,
    mask_galaxy_comments_and_strings,
    matching_brace,
)


def guard_source(
    wake_body: str = (
        "BOTC_WakeActionPanelsClose(q);\n"
        "    g_awake[q] = false;"
    ),
    custom_body: str = "if (BOTC_CustomRoleVisible(r)) { return; }",
) -> str:
    return f"""
void BOTC_WakeApply (int q) {{
    {wake_body}
}}

void BOTC_WinRestart () {{
    BOTC_ClearLeftSeats();
    BOTC_GameStartCancel();
}}

void BOTC_CustomSyncBoardRoles () {{
    int r;
    {custom_body}
}}
"""


class StaticTextRegressionTests(unittest.TestCase):
    def test_rejects_string_to_text_in_static_table(self) -> None:
        source = 'void Init () {\n    g_tipLine[0] = StringToText("x");\n}'
        errors = find_static_text_initialization_errors(source)
        self.assertEqual(len(errors), 1)
        self.assertIn("g_tipLine", errors[0])
        self.assertIn("StringToText", errors[0])

    def test_allows_conversion_at_text_use_site(self) -> None:
        source = (
            'void Show () {\n'
            '    DialogSetTitle(dlg, StringToText(g_tipLine[0]));\n'
            '}'
        )
        self.assertEqual(find_static_text_initialization_errors(source), [])


class GuardOrderRegressionTests(unittest.TestCase):
    def test_current_guard_order(self) -> None:
        self.assertEqual(find_guard_order_regression_errors(guard_source()), [])

    def test_rejects_clearing_awake_before_closing_panels(self) -> None:
        source = guard_source(
            wake_body=(
                "g_awake[q] = false;\n"
                "    BOTC_WakeActionPanelsClose(q);"
            )
        )
        errors = find_guard_order_regression_errors(source)
        self.assertEqual(len(errors), 1)
        self.assertIn("关键顺序错误", errors[0])
        self.assertIn("BOTC_WakeApply", errors[0])

    def test_rejects_missing_custom_role_visibility_filter(self) -> None:
        source = guard_source(custom_body="g_boardRole[0] = r;")
        errors = find_guard_order_regression_errors(source)
        self.assertEqual(len(errors), 1)
        self.assertIn("BOTC_CustomSyncBoardRoles", errors[0])
        self.assertIn("BOTC_CustomRoleVisible", errors[0])

    def test_unrelated_source_does_not_require_project_functions(self) -> None:
        self.assertEqual(
            find_guard_order_regression_errors("void Other () {\n}\n"), []
        )


class YaggababbleDeathTokenRegressionTests(unittest.TestCase):
    """牙噶巴卜（133）死亡 token 158：天亮结算链路不能被改回旧写法。"""

    def test_real_script_keeps_placement_class_local(self) -> None:
        source = (PROJECT_ROOT / "scripts" / "BOTC.galaxy").read_text(
            encoding="utf-8-sig"
        )
        self.assertEqual(find_guard_order_regression_errors(source), [])

    def test_rejects_mayor_interception_before_placement_class(self) -> None:
        source = """
void BOTC_SyncDeathFromTokCore (int q, int t) {
    if (BOTC_MayorInterceptTok(q, t)) {
        return;
    }
}
"""
        errors = find_guard_order_regression_errors(source)
        self.assertEqual(len(errors), 1)
        self.assertIn("BOTC_SyncDeathFromTokCore", errors[0])
        self.assertIn("yrow", errors[0])

    def test_rejects_mayor_substitution_without_token_cleanup(self) -> None:
        source = """
void BOTC_MayorVictimAt (int v) {
    BOTC_MarkDeathRowTok(v, g_mayorAskRow, g_mayorAskTok, false);
    BOTC_MayorClear();
}
"""
        errors = find_guard_order_regression_errors(source)
        self.assertEqual(len(errors), 1)
        self.assertIn("BOTC_MayorVictimAt", errors[0])
        self.assertIn("g_mayorAskTok", errors[0])


class MaidLiveCorpseRegressionTests(unittest.TestCase):
    """侍女（24）× 活尸 token（赶尸人 148 / 画皮 192）（2026-12-17）。"""

    @staticmethod
    def maid_source(guard: bool = True, guard_first: bool = True) -> str:
        live_corpse_return = (
            "if (BOTC_LiveCorpseTokOn(q)) {\n        return 0;\n    }"
        )
        woke = "if (g_wokeTonight[q]) {\n        n = n + 1;\n    }"
        if not guard:
            body = woke
        elif guard_first:
            body = live_corpse_return + "\n    " + woke
        else:
            body = woke + "\n    " + live_corpse_return
        return f"""
int BOTC_MaidWokeOne (int q) {{
    int n;
    n = 0;
    {body}
    return n;
}}
"""

    @staticmethod
    def live_corpse_source(tokens: tuple[int, ...]) -> str:
        checks = "\n    ".join(
            f"if (BOTC_ProtectTokOn(q, {t})) {{\n        return true;\n    }}"
            for t in tokens
        )
        return f"""
bool BOTC_LiveCorpseTokOn (int q) {{
    {checks}
    return false;
}}
"""

    def test_real_script_uses_live_corpse_guard(self) -> None:
        source = (PROJECT_ROOT / "scripts" / "BOTC.galaxy").read_text(
            encoding="utf-8-sig"
        )
        self.assertEqual(find_guard_order_regression_errors(source), [])

    def test_live_corpse_target_never_counts_as_own_ability(self) -> None:
        """活尸目标：当夜被唤醒或被直接跳过，侍女的结果都必须是「不是自身能力」。"""
        source = self.maid_source()
        # 提前返回出现在 g_wokeTonight 之前，因此无论当夜有没有被唤醒都先返回 0。
        self.assertEqual(find_guard_order_regression_errors(source), [])

    def test_rejects_woke_flag_read_before_live_corpse_return(self) -> None:
        errors = find_guard_order_regression_errors(
            self.maid_source(guard_first=False)
        )
        self.assertEqual(len(errors), 1)
        self.assertIn("关键顺序错误", errors[0])
        self.assertIn("BOTC_LiveCorpseTokOn", errors[0])

    def test_rejects_missing_live_corpse_guard(self) -> None:
        errors = find_guard_order_regression_errors(self.maid_source(guard=False))
        self.assertEqual(len(errors), 1)
        self.assertIn("BOTC_MaidWokeOne", errors[0])
        self.assertIn("BOTC_LiveCorpseTokOn", errors[0])

    def test_rejects_single_live_corpse_token(self) -> None:
        errors = find_guard_order_regression_errors(
            self.live_corpse_source((148,))
        )
        self.assertEqual(len(errors), 1)
        self.assertIn("192", errors[0])
        self.assertEqual(
            find_guard_order_regression_errors(
                self.live_corpse_source((148, 192))
            ),
            [],
        )

    def test_rejects_single_target_maid_answer(self) -> None:
        source = """
int BOTC_TrueNumAns (int role, int seat) {
    int i;
    int n;
    n = 0;
    if (role == 24) {
        n = BOTC_MaidWokeOne(g_skillT1[seat]);
    }
    if (role == 53) {
        if (!BOTC_SeatDead(i) && !BOTC_LiveCorpseTokOn(i)) {
            continue;
        }
        if (BOTC_SeatAlign(i) == 1) {
            n = n + 1;
        }
    }
    return n;
}
"""
        errors = find_guard_order_regression_errors(source)
        self.assertEqual(len(errors), 1)
        self.assertIn("g_skillT2", errors[0])


def oracle_role_block(source: str) -> str:
    """取出 BOTC_TrueNumAns() 里 role == 53（神谕者）那一分支的原文（保留注释）。"""
    clean = mask_galaxy_comments_and_strings(source)
    function = clean.index("int BOTC_TrueNumAns (int role, int seat)")
    branch = clean.index("if (role == 53)", function)
    opening = clean.index("{", branch)
    closing = matching_brace(clean, opening)
    return source[opening : closing + 1]


def oracle_counts_as_dead(dead: bool, live_corpse: bool) -> bool:
    """离线口径：神谕者的「死亡玩家」= 已登记死亡 或 身上带活尸 token。"""
    return dead or live_corpse


def oracle_evil_dead_count(seats: list[tuple[bool, bool, bool, int]]) -> int:
    """离线模拟 BOTC_TrueNumAns(53)：死亡含活尸，邪恶按真实阵营（0 善 / 1 恶）。"""
    n = 0
    for on, dead, live_corpse, align in seats:
        if not on:
            continue
        if not oracle_counts_as_dead(dead, live_corpse):
            continue
        if align == 1:
            n += 1
    return n


class OracleLiveCorpseRegressionTests(unittest.TestCase):
    """神谕者（53）× 活尸 token（赶尸人 148 / 画皮 192）（2026-12-17）。"""

    def setUp(self) -> None:
        self.source = (PROJECT_ROOT / "scripts" / "BOTC.galaxy").read_text(
            encoding="utf-8-sig"
        )
        self.block = oracle_role_block(self.source)

    def test_live_corpse_counts_as_dead(self) -> None:
        self.assertTrue(oracle_counts_as_dead(False, True))
        self.assertFalse(oracle_counts_as_dead(False, False))
        self.assertTrue(oracle_counts_as_dead(True, False))

    def test_evil_live_corpse_counted_as_evil(self) -> None:
        self.assertEqual(oracle_evil_dead_count([(True, False, True, 1)]), 1)

    def test_good_live_corpse_counted_as_dead_but_not_evil(self) -> None:
        self.assertEqual(oracle_evil_dead_count([(True, False, True, 0)]), 0)
        self.assertTrue(oracle_counts_as_dead(False, True))

    def test_without_live_corpse_unchanged(self) -> None:
        seats = [
            (True, True, False, 1),    # 正常死亡 + 邪恶 → 计入
            (True, True, False, 0),    # 正常死亡 + 善良 → 不计入
            (True, False, False, 1),   # 活着 + 邪恶 → 不计入
            (False, True, False, 1),   # 没有座位 → 不计入
        ]
        self.assertEqual(oracle_evil_dead_count(seats), 1)

    def test_script_counts_live_corpse_with_true_alignment(self) -> None:
        self.assertIn("!BOTC_SeatDead(i) && !BOTC_LiveCorpseTokOn(i)", self.block)
        self.assertIn("BOTC_SeatAlign(i) == 1", self.block)
        self.assertNotIn("BOTC_RoleTeam(BOTC_SeatTrueRole(i)) >= 2", self.block)


if __name__ == "__main__":
    unittest.main()
