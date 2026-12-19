"""麻脸巫婆把「假死中的僵怖」变成另一种恶魔的回归检查（2026-12-18）。

用户口径：假死状态必须保留，新恶魔的能力照常可用。

覆盖：
  1. 假死座位换身份后 BOTC_SeatDead 仍判「内部存活」、BOTC_SeatRegDead 仍判「登记死亡」；
  2. BOTC_SetSeatRole 的僵怖清理分支保留 g_zombFake / token 58，只清 g_zombUsed；
  3. 新恶魔（小恶魔一类的普通恶魔）能在 BOTC_CanWakeAt 里被正常唤醒；僵怖自己的
     「今天有人死就不唤醒」仍然只作用于 43，不会连坐到新恶魔；
  4. 假死座位真的再死一次时，BOTC_MarkDeadPlainCore / BOTC_MarkDeathRowTokCore 都会撤掉
     g_zombFake（否则会留下永远判不掉胜负的假活座位）。

座位 / 死活的函数体用 galaxy_lite 直接跑脚本里的真实代码，接线类条目做源码结构断言。
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

TOOL_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = TOOL_ROOT.parent
sys.path.insert(0, str(TOOL_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from galaxy_check import FUNCTION_DEF, mask_galaxy_comments_and_strings, matching_brace  # noqa: E402
from galaxy_lite import Array, run_function_body  # noqa: E402

SCRIPT = PROJECT_ROOT / "scripts" / "BOTC.galaxy"

TELLER = 2
TOKEN_SLOTS = 14 * 14 * 256
ZOMBUUL = 43
IMP = 9


def load_script() -> str:
    return SCRIPT.read_bytes().decode("utf-8-sig")


_CLEAN: str | None = None


def clean_source() -> str:
    global _CLEAN
    if _CLEAN is None:
        _CLEAN = mask_galaxy_comments_and_strings(load_script())
    return _CLEAN


def function_body(name: str) -> str:
    clean = clean_source()
    for match in FUNCTION_DEF.finditer(clean):
        if match.group(1) != name:
            continue
        opening = match.end() - 1
        closing = matching_brace(clean, opening)
        if closing < 0:
            continue
        return clean[opening + 1 : closing]
    raise AssertionError(f"脚本里找不到函数 {name}()")


def tok(seat: int, token: int) -> int:
    return ((TELLER * 14) + seat) * 256 + token


class _FuncTable:
    """未登记的函数一律返回 0（= 假），避免每个用例都写满无关能力桩。"""

    def __init__(self, table: dict) -> None:
        self.table = table

    def __contains__(self, name: str) -> bool:
        return True

    def __getitem__(self, name: str):
        return self.table.get(name, lambda *args: 0)


class _DeathScope:
    """BOTC_SeatDead / BOTC_SeatRegDead 需要的最小全局环境。"""

    def __init__(self) -> None:
        self.scope = {
            "g_teller": TELLER,
            "g_tokOn": Array(TOKEN_SLOTS, "g_tokOn"),
            "g_liveCorpse": Array(14, "g_liveCorpse"),
            "g_zombFake": Array(14, "g_zombFake"),
            "g_deadShown": Array(14, "g_deadShown"),
            "g_deathN": 0,
            "g_deathTok": Array(32, "g_deathTok"),
        }
        self.funcs = _FuncTable(
            {
                "BOTC_LivingCorpseCountsAlive": lambda q: False,
                "BOTC_PendingRevive": lambda q: False,
            }
        )

    def seat_dead(self, seat: int) -> bool:
        self.scope["q"] = seat
        return bool(run_function_body(function_body("BOTC_SeatDead"), self.scope, self.funcs))

    def seat_reg_dead(self, seat: int) -> bool:
        scope = self.scope
        funcs = _FuncTable(
            {
                "BOTC_SeatDead": lambda q: run_function_body(
                    function_body("BOTC_SeatDead"), scope, self.funcs
                )
            }
        )
        scope["q"] = seat
        return bool(run_function_body(function_body("BOTC_SeatRegDead"), scope, funcs))


class FakeDeathAfterRoleChangeTests(unittest.TestCase):
    """麻脸巫婆改身份后，假死座位仍然是「内部存活 + 登记死亡」。"""

    def setUp(self) -> None:
        self.env = _DeathScope()
        self.seat = 6

    def test_fake_dead_seat_still_internally_alive(self) -> None:
        # 白天假死：公开红叉已亮，g_zombFake 保持为真（身份已不是 43）
        self.env.scope["g_deadShown"].set(self.seat, True)
        self.env.scope["g_zombFake"].set(self.seat, True)
        self.assertFalse(self.env.seat_dead(self.seat))

    def test_fake_dead_seat_still_registered_dead(self) -> None:
        # 投票 / 提名口径不变：仍然按「登记为已死亡」处理
        self.env.scope["g_deadShown"].set(self.seat, True)
        self.env.scope["g_zombFake"].set(self.seat, True)
        self.assertTrue(self.env.seat_reg_dead(self.seat))

    def test_fake_state_cleared_counts_dead(self) -> None:
        # 对照：如果假死标志被清掉（旧实现的行为），这个座位立刻变成真死
        self.env.scope["g_deadShown"].set(self.seat, True)
        self.env.scope["g_zombFake"].set(self.seat, False)
        self.assertTrue(self.env.seat_dead(self.seat))


class NewDemonWakeTests(unittest.TestCase):
    """新恶魔的唤醒入口不受假死影响。"""

    def setUp(self) -> None:
        self.seat = 6
        self.scope = {
            "g_teller": TELLER,
            "g_who": Array(14, "g_who"),
            "g_mark": Array(14 * 14, "g_mark"),
            "g_tokOn": Array(TOKEN_SLOTS, "g_tokOn"),
            "g_roleAct": Array(1001, "g_roleAct"),
            "g_seatFirstNight": Array(14, "g_seatFirstNight"),
            "g_leftDeadP": Array(14, "g_leftDeadP"),
            "g_liveCorpse": Array(14, "g_liveCorpse"),
            "g_liveCorpseLost": Array(14, "g_liveCorpseLost"),
            "g_hatDone": Array(14, "g_hatDone"),
            "g_levJinxWake": Array(14, "g_levJinxWake"),
            "g_riotJinxWake": Array(14, "g_riotJinxWake"),
            "g_levJinxLost": Array(14, "g_levJinxLost"),
            "g_riotJinxLost": Array(14, "g_riotJinxLost"),
            "g_zombFake": Array(14, "g_zombFake"),
            "g_zombUsed": Array(14, "g_zombUsed"),
            "g_deadShown": Array(14, "g_deadShown"),
            "g_deadKind": Array(14, "g_deadKind"),
            "g_deadByDemon": Array(14, "g_deadByDemon"),
            "g_deadNightNum": Array(14, "g_deadNightNum"),
            "g_deathN": 0,
            "g_deathTok": Array(32, "g_deathTok"),
            "g_started": True,
            "g_isNight": True,
            "g_nightNum": 3,
            "g_exoBlock": 0,
            "g_exoNight": 0,
            "g_summonerDone": False,
            "g_tcSeat": 0,
            "g_tcPending": 0,
            "g_twinA": 0,
            "g_twinRemake": False,
        }
        self.scope["g_roleAct"].set(IMP, 1)
        self.scope["g_roleAct"].set(ZOMBUUL, 1)
        self.scope["g_seatFirstNight"].set(self.seat, 1)
        for seat in range(2, 14):
            self.scope["g_who"].set(seat, seat)
        self.abilities: set[int] = set()
        self.day_death = False
        self.scope["g_zombFake"].set(self.seat, True)
        self.scope["g_deadShown"].set(self.seat, True)
        self.funcs = _FuncTable(
            {
                "BOTC_HasAbility": lambda q, role: q == self.seat and role in self.abilities,
                "BOTC_RoleIdValid": lambda r: 0 <= r <= 1000,
                "BOTC_SeatDead": lambda q: self._seat_dead(q),
                "BOTC_SomeoneDiedToday": lambda: self.day_death,
            }
        )

    def _seat_dead(self, q: int) -> bool:
        self.scope["q"] = q
        return bool(run_function_body(function_body("BOTC_SeatDead"), self.scope, self.funcs))

    def _set_role(self, role: int) -> None:
        self.scope["g_mark"].set((TELLER * 14) + self.seat, role + 1)

    def can_wake(self) -> bool:
        self.scope["q"] = self.seat
        return bool(
            run_function_body(function_body("BOTC_CanWakeAt"), self.scope, self.funcs)
        )

    def test_new_demon_is_wakeable(self) -> None:
        # 麻脸巫婆把假死僵怖改成小恶魔：新恶魔当晚 / 之后都能正常被唤醒
        self._set_role(IMP)
        self.abilities = {IMP}
        self.assertTrue(self.can_wake())

    def test_new_demon_wakeable_even_if_someone_died_today(self) -> None:
        # 「今天有人死 → 不唤醒僵怖」只认 43，不应该把新恶魔一起跳过
        self._set_role(IMP)
        self.abilities = {IMP}
        self.day_death = True
        self.assertTrue(self.can_wake())

    def test_zombuul_day_death_skip_unchanged(self) -> None:
        # 对照：座位仍是僵怖且有「今天有人死」→ 照旧不唤醒
        self._set_role(ZOMBUUL)
        self.abilities = {ZOMBUUL}
        self.day_death = True
        self.assertFalse(self.can_wake())

    def test_zombuul_fake_dead_wakes_without_day_death(self) -> None:
        # 对照：真僵怖假死后、今天没人死 → 仍然照常唤醒
        self._set_role(ZOMBUUL)
        self.abilities = {ZOMBUUL}
        self.day_death = False
        self.assertTrue(self.can_wake())


class ConversionWiringTests(unittest.TestCase):
    """接线 / 源码结构：身份变化保留假死，真死时撤销假死。"""

    def test_hag_path_goes_through_set_seat_role(self) -> None:
        body = function_body("BOTC_HagApplyReal")
        self.assertIn("BOTC_SetSeatRole(g_teller, who, role);", body)

    def test_set_seat_role_keeps_fake_state(self) -> None:
        body = function_body("BOTC_SetSeatRole")
        start = body.find("oldR == 43 && roleIdx != 43")
        self.assertGreaterEqual(start, 0, "BOTC_SetSeatRole 里应该有僵怖换身份分支")
        window = body[start : start + 900]
        fake_at = window.find("if (g_zombFake[seat]) {")
        else_at = window.find("else {", fake_at)
        self.assertGreaterEqual(fake_at, 0, "假死中的座位应该有单独分支")
        self.assertGreater(else_at, fake_at, "真死过的座位走 else 分支清记账")
        keep_branch = window[fake_at:else_at]
        self.assertNotIn("g_zombFake[seat] = false;", keep_branch)
        self.assertNotIn("g_zombUsed[seat] = false;", keep_branch)
        self.assertNotIn("+ 58] = false;", keep_branch)
        drop_branch = window[else_at:]
        self.assertIn("g_zombUsed[seat] = false;", drop_branch)
        self.assertIn("+ 58] = false;", drop_branch)

    def test_plain_death_clears_fake_state(self) -> None:
        body = function_body("BOTC_MarkDeadPlainCore")
        clear = re.search(r"if \(g_zombFake\[q\]\) \{\s*g_zombFake\[q\] = false;", body)
        self.assertIsNotNone(clear, "红叉死亡落账前必须撤掉残留的 g_zombFake")
        self.assertLess(
            body.find("BOTC_ZombuulFake(q)"),
            clear.start(),
            "清理必须排在「首次假死 early return」之后，否则会吃掉僵怖的第一次假死",
        )

    def test_token_death_clears_fake_state(self) -> None:
        body = function_body("BOTC_MarkDeathRowTokCore")
        self.assertRegex(body, r"if \(g_zombFake\[q\]\) \{\s*g_zombFake\[q\] = false;")


if __name__ == "__main__":
    unittest.main()
