"""圣洁之魂（89）初始邪恶基线单测。

2026-12-17 用户口径：
    · 初始邪恶数量固定为 3，不再按座位真实阵营统计；
    · 场上存在真实身份为赏金猎人（90，含认知偏差还原后的真身）的座位 → +1；
    · 场上的恶魔真实身份为堤丰之首（111）→ +1；
    · 两者同时存在 → 3+1+1 = 5；
    · BOTC_HolySoulBlocks() 上限仍是「初始数量 + 1」，已经是邪恶的人不占新增名额。

行为用例直接执行 scripts/BOTC.galaxy 的真实函数体（BOTC_HolySoulBaseEvil /
BOTC_HolySoulBlocks），不另抄一份算法；采样点与「不重算」用结构断言锁定。
"""

import sys
import unittest
from pathlib import Path

TOOL_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = TOOL_ROOT.parent
sys.path.insert(0, str(TOOL_ROOT))
sys.path.insert(0, str(TOOL_ROOT / "tests"))

from galaxy_check import (
    FUNCTION_DECL,
    FUNCTION_DEF,
    mask_galaxy_comments_and_strings,
    matching_brace,
)
from galaxy_lite import Array, run_function_body

SCRIPT = PROJECT_ROOT / "scripts" / "BOTC.galaxy"

BOUNTY_HUNTER = 90
TYPHON = 111


def load_script() -> str:
    return SCRIPT.read_bytes().decode("utf-8-sig")


def function_body(source: str, name: str) -> str:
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


class BaseEvilHarness:
    """给 BOTC_HolySoulBaseEvil 提供座位 / 真身。"""

    def __init__(self, roles: dict[int, int], off_roles: dict[int, int] | None = None) -> None:
        self.roles = dict(roles)
        self.off_roles = dict(off_roles or {})
        self.scope = {"g_seatOn": Array(14, "g_seatOn")}
        for seat in self.roles:
            self.scope["g_seatOn"].set(seat, True)
        self.funcs = {"BOTC_SeatRealRole": self.real_role}

    def real_role(self, q: int) -> int:
        if q in self.off_roles:
            return self.off_roles[q]
        return self.roles.get(q, -1)

    def run(self, body: str) -> int:
        return run_function_body(body, self.scope, self.funcs)


class HolySoulBaseEvilTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.text = load_script()
        cls.base_body = function_body(cls.text, "BOTC_HolySoulBaseEvil")
        cls.block_body = function_body(cls.text, "BOTC_HolySoulBlocks")

    def base(self, roles: dict[int, int]) -> int:
        return BaseEvilHarness(roles).run(self.base_body)

    # ── 基线公式 ──────────────────────────────────────────────
    def test_default_is_three(self) -> None:
        self.assertEqual(self.base({2: 1, 3: 4, 4: 31, 5: 41}), 3)

    def test_bounty_hunter_adds_one(self) -> None:
        self.assertEqual(self.base({2: 1, 3: 4, 4: 31, 5: BOUNTY_HUNTER, 6: 41}), 4)

    def test_typhon_adds_one(self) -> None:
        self.assertEqual(self.base({2: 1, 3: 31, 4: TYPHON}), 4)

    def test_both_add_two(self) -> None:
        self.assertEqual(
            self.base({2: 1, 3: BOUNTY_HUNTER, 4: 31, 5: TYPHON, 6: 32}), 5
        )

    def test_multiple_bounty_hunters_still_add_once(self) -> None:
        self.assertEqual(
            self.base({2: BOUNTY_HUNTER, 3: BOUNTY_HUNTER, 4: TYPHON}), 5
        )

    def test_off_seat_snapshot_is_ignored(self) -> None:
        harness = BaseEvilHarness({2: 1, 3: 31}, off_roles={9: BOUNTY_HUNTER, 10: TYPHON})
        self.assertEqual(harness.run(self.base_body), 3)

    def test_baseline_never_reads_real_alignment(self) -> None:
        # 公式只认 90 / 111 两张真身，不数「真实阵营为邪恶」的人数：
        # 3 名爪牙 + 1 名恶魔全在场时基线仍是 3。
        self.assertEqual(self.base({2: 31, 3: 32, 4: 33, 5: 41}), 3)

    # ── 上限 = 基线 + 1 ───────────────────────────────────────
    def block(self, base_n: int, evil_total: int, target_align: int = 0,
              holy_soul: bool = True, target_on: bool = True,
              started: bool = True) -> bool:
        scope = {
            "g_started": started,
            "g_startEvilN": base_n,
            "g_seatOn": Array(14, "g_seatOn"),
            "q": 5,
        }
        if target_on:
            scope["g_seatOn"].set(5, True)
            scope["g_seatOn"].set(6, True)
        funcs = {
            "BOTC_HolySoulOn": lambda: holy_soul,
            "BOTC_SeatAlign": lambda q: 1 if q == 6 else target_align,
            "BOTC_EvilTotalAll": lambda: evil_total,
        }
        return bool(run_function_body(self.block_body, scope, funcs))

    def test_cap_is_baseline_plus_one(self) -> None:
        for roles, base_n in (
            ({2: 1, 3: 4}, 3),
            ({2: 1, 3: BOUNTY_HUNTER}, 4),
            ({2: 31, 3: TYPHON}, 4),
            ({2: BOUNTY_HUNTER, 3: TYPHON}, 5),
        ):
            self.assertEqual(self.base(roles), base_n, roles)
            self.assertFalse(self.block(base_n, base_n), (base_n, "基线内应放行"))
            self.assertTrue(self.block(base_n, base_n + 1), (base_n, "基线 + 1 应拦截"))
            self.assertTrue(self.block(base_n, base_n + 2), (base_n, "超额应拦截"))

    def test_already_evil_seat_does_not_take_the_new_slot(self) -> None:
        # 已经邪恶的人本身不占新增名额：无论总数多少都不拦他。
        self.assertFalse(self.block(3, 99, target_align=1))

    def test_no_block_without_holy_soul(self) -> None:
        self.assertFalse(self.block(3, 99, holy_soul=False))

    def test_no_block_before_game_start(self) -> None:
        self.assertFalse(self.block(3, 99, started=False))

    def test_no_block_for_off_seat_target(self) -> None:
        self.assertFalse(self.block(3, 99, target_on=False))


class HolySoulBaseEvilStructureTests(unittest.TestCase):
    """采样点与「不重算」的接线守卫。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.text = load_script()
        cls.clean = mask_galaxy_comments_and_strings(cls.text)

    def body(self, name: str) -> str:
        return function_body(self.text, name)

    def raw_body(self, name: str) -> str:
        clean = mask_galaxy_comments_and_strings(self.text)
        for match in FUNCTION_DEF.finditer(clean):
            if match.group(1) != name:
                continue
            opening = match.end() - 1
            closing = matching_brace(clean, opening)
            if closing < 0:
                continue
            return self.text[opening + 1 : closing]
        raise AssertionError(f"脚本里找不到函数 {name}()")

    def test_prototype_exists(self) -> None:
        self.assertRegex(self.clean, r"int\s+BOTC_HolySoulBaseEvil\s*\(\);")

    def test_game_start_samples_the_baseline(self) -> None:
        body = self.body("BOTC_GameStartGo")
        self.assertIn("g_startEvilN = BOTC_HolySoulBaseEvil();", body)
        # 不再按真实阵营累加计数，但名单快照本身保留。
        self.assertNotIn("g_startEvilN = g_startEvilN + 1", body)
        self.assertIn("g_startEvil[i] = g_seatOn[i] && BOTC_SeatAlign(i) == 1;", body)

    def test_baseline_is_sampled_exactly_once(self) -> None:
        # 复活 / 改身份 / 换座都不重算：全脚本只有首夜采样这一处调用。
        self.assertEqual(self.clean.count("BOTC_HolySoulBaseEvil()"), 1)
        self.assertIn("g_startEvilN = BOTC_HolySoulBaseEvil();", self.clean)

    def test_baseline_reset_on_new_game(self) -> None:
        self.assertIn("g_startEvilN = 0;", self.clean)

    def test_block_reuses_baseline_plus_one(self) -> None:
        body = self.body("BOTC_HolySoulBlocks")
        self.assertIn("BOTC_EvilTotalAll() >= g_startEvilN + 1", body)
        self.assertIn("BOTC_SeatAlign(q) == 1", body)

    def test_board_check_limit_is_unchanged(self) -> None:
        body = self.body("BOTC_StartCompCheck")
        self.assertIn("k = g_mcTab[n] + 1;", body)
        self.assertIn("k = k + 1;", body)
        self.assertIn("totalEvil = demonN + mn;", body)
        # ⑯ 仍是配板角色数口径，不读固定基线。
        clause = body[body.index("skipEvil = false;") : body.index("skipOut = false;")]
        self.assertNotIn("g_startEvilN", clause)
        self.assertNotIn("BOTC_HolySoulBaseEvil", clause)



if __name__ == "__main__":
    unittest.main()
