"""P1⑤ 换位注册表 lint + P2⑥ 换位不变量离线测试（2026-12-11）。"""
import sys
import unittest
from pathlib import Path

TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL_ROOT))

from galaxy_check import find_seat_array_missing_swap_errors


SWAP_FUNCTIONS_TEMPLATE = """
void BOTC_SeatSwap (int x, int y) {{
    int t;
    t = g_swapPresent[x]; g_swapPresent[x] = g_swapPresent[y]; g_swapPresent[y] = t;
}}
void BOTC_SwapPerSeatRuntime (int x, int y) {{
    bool b;
    b = g_swapRuntime[x]; g_swapRuntime[x] = g_swapRuntime[y]; g_swapRuntime[y] = b;
}}
"""


class SeatArraySwapLintTests(unittest.TestCase):
    def test_flag_seat_array_missing_from_swap(self) -> None:
        """标注 [SEAT] 但没在换位函数里出现的数组，必须报错。"""
        source = SWAP_FUNCTIONS_TEMPLATE + """
// [SEAT] 按格随人走
bool[14] g_missingSwap;
"""
        errors = find_seat_array_missing_swap_errors(source)
        self.assertEqual(len(errors), 1)
        self.assertIn("g_missingSwap", errors[0])
        self.assertIn("对调", errors[0])

    def test_allow_seat_array_present_in_swap(self) -> None:
        """标注 [SEAT] 且已在换位函数里对调的数组，不报错。"""
        source = SWAP_FUNCTIONS_TEMPLATE + """
// [SEAT] 按格随人走
int[14] g_swapPresent;
// [SEAT] 按格随人走
bool[14] g_swapRuntime;
"""
        errors = find_seat_array_missing_swap_errors(source)
        self.assertEqual(errors, [])

    def test_ignore_unannotated_arrays(self) -> None:
        """没有 [SEAT] 标注的普通数组，不强制要求对调（由人工按业务判断）。"""
        source = SWAP_FUNCTIONS_TEMPLATE + """
bool[14] g_plainArray;
"""
        errors = find_seat_array_missing_swap_errors(source)
        self.assertEqual(errors, [])


class SeatSwapInvariantTests(unittest.TestCase):
    """P2⑥ 离线模拟换位不变量：任何 pairwise 换位后，g_who 必须仍是 1..13 的双射。"""

    def test_pairwise_swap_preserves_bijection(self) -> None:
        g_who = list(range(0, 14))  # g_who[格] = 物理玩家，1..13 一一对应
        for x in range(1, 13):
            for y in range(x + 1, 14):
                g_who[x], g_who[y] = g_who[y], g_who[x]
                # 换位后必须是 1..13 的排列
                self.assertEqual(sorted(g_who[1:]), list(range(1, 14)), f"换位 {x}<->{y} 后 g_who 不再是双射")
                self.assertEqual(len(set(g_who[1:])), 13, f"换位 {x}<->{y} 后出现重复物理玩家")
                g_who[x], g_who[y] = g_who[y], g_who[x]  # 还原

    def test_truth_row_unchanged_when_only_players_swap(self) -> None:
        """玩家之间互换（不碰格子 1）时，说书人真值行内容不变，只是归属物理玩家变了。"""
        # 模拟：真值行 g_mark[(teller*14)+q] = 角色索引
        teller = 1
        truth = {q: q * 100 for q in range(1, 14)}
        # 玩家 x=2 与 y=3 互换（不碰格子 1）
        row = dict(truth)
        row[2], row[3] = row[3], row[2]
        # 格子 1（说书人格）的真值不变
        self.assertEqual(row[1], truth[1])
        # 格子 2、3 的内容互换了（身份跟着格子走）
        self.assertEqual(row[2], truth[3])
        self.assertEqual(row[3], truth[2])


if __name__ == "__main__":
    unittest.main()
