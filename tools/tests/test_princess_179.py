"""公主（179）「没有死亡」回归检查（2026-12-18）。

覆盖：
  1. 首个白天「公主本人提名 + 被提名者当天被处决」才记账；
  2. 非首个白天 / 非本人提名 / 未被提名 / 已触发 / 公主死亡 / 重复处决都不触发；
  3. 公主中毒 / 醉酒时不放置 token，当晚照常击杀；
  4. token 228 只放在恶魔角色标记旁，黎明 / 公主死亡时移除；
  5. 恶魔击杀统一通道与 BOTC_DeathBlocker 的兜底接线。

helper 函数体用 galaxy_lite 解释执行，直接跑脚本里的真实代码；接线类条目做源码结构断言。
"""

from __future__ import annotations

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
PRINCESS_TOK = 228


def load_script() -> str:
    return SCRIPT.read_text(encoding="utf-8-sig")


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


def tok(seat: int, token: int = PRINCESS_TOK) -> int:
    return ((TELLER * 14) + seat) * 256 + token


def base_scope() -> dict:
    return {
        "g_teller": TELLER,
        "g_tokOn": Array(TOKEN_SLOTS, "g_tokOn"),
        "g_nomFromOf": Array(14, "g_nomFromOf"),
        "g_nomTargeted": Array(14, "g_nomTargeted"),
        "g_seatFirstDay": Array(14, "g_seatFirstDay"),
        "g_princessDone": Array(14, "g_princessDone"),
        "g_princessNight": Array(14, "g_princessNight"),
        "g_princessNoKill": 0,
        "g_dayNum": 1,
        "g_execUsedToday": False,
        "g_nightNum": 2,
    }


def base_funcs(**overrides):
    """默认公主能力生效、座位 3 是公主、座位 5 是今天的被提名者。"""
    demon_seats = set(overrides.pop("demon_seats", {4}))
    working = overrides.pop("working", {3})
    abilities = overrides.pop("abilities", {3})
    dead = overrides.pop("dead", set())
    calls = {
        "info": [],
        "pm": [],
        "period": [],
        "mark": 0,
        "clear": 0,
        "trig": [],
        "poison": 0,
        "announce": 0,
    }

    def has_ability(q, role):
        return q in abilities and role == 179

    def ability_works(q, role):
        return q in working and role == 179

    def seat_dead(q):
        return q in dead

    funcs = {
        "BOTC_HasAbility": has_ability,
        "BOTC_AbilityWorks": ability_works,
        "BOTC_SeatDead": seat_dead,
        "BOTC_IsDemonSeat": lambda q: q in demon_seats,
        "BOTC_NameStr": lambda q: f"{q}号",
        "BOTC_InfoSeat": lambda q, s: calls["info"].append((q, s)),
        "BOTC_PmStore": lambda p, s: calls["pm"].append((p, s)),
        "BOTC_PeriodRecord": lambda s: calls["period"].append(s),
        "BOTC_PeriodStr": lambda: "第 1 天",
        "BOTC_GrimRender": lambda ob: None,
        "BOTC_PrincessMarkDemons": lambda: calls.__setitem__("mark", calls["mark"] + 1),
        "BOTC_PrincessClearTok": lambda: calls.__setitem__("clear", calls["clear"] + 1),
        "BOTC_PrincessTrig": lambda p: calls["trig"].append(p),
        "BOTC_PrincessPoisonNote": lambda p, s: calls.__setitem__("poison", calls["poison"] + 1),
        "BOTC_PrincessAnnounce": lambda p, s: calls.__setitem__("announce", calls["announce"] + 1),
        "BOTC_PrincessGoneNote": lambda q: None,
    }
    funcs.update(overrides)
    return funcs, calls


class PrincessExecCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.body = function_body("BOTC_PrincessExecCheck")

    def run_check(self, scope, funcs, seat=5, real_trig=False):
        scope["execSeat"] = seat
        if real_trig:
            def trig(p):
                run_function_body(function_body("BOTC_PrincessTrig"), scope, funcs)

            funcs["BOTC_PrincessTrig"] = trig
        return bool(run_function_body(self.body, scope, funcs))

    def test_first_day_princess_nomination_and_execution_triggers(self) -> None:
        scope = base_scope()
        scope["g_nomFromOf"].set(5, 3)
        scope["g_nomTargeted"].set(5, True)
        scope["g_seatFirstDay"].set(3, 1)
        funcs, calls = base_funcs()
        self.assertTrue(self.run_check(scope, funcs, real_trig=True))
        self.assertTrue(scope["g_princessDone"].get(3))
        self.assertEqual(scope["g_princessNight"].get(3), 2)
        self.assertEqual(scope["g_princessNoKill"], 2)
        self.assertEqual(calls["mark"], 1)
        self.assertEqual(calls["announce"], 1)
        self.assertEqual(calls["poison"], 0)

    def test_not_princess_nomination_does_not_trigger(self) -> None:
        scope = base_scope()
        scope["g_nomFromOf"].set(5, 6)
        scope["g_nomTargeted"].set(5, True)
        scope["g_seatFirstDay"].set(6, 1)
        funcs, calls = base_funcs(abilities={6})
        self.assertFalse(self.run_check(scope, funcs))
        self.assertFalse(scope["g_princessDone"].get(6))
        self.assertEqual(scope["g_princessNoKill"], 0)
        self.assertEqual(calls["mark"], 0)

    def test_unnominated_seat_does_not_trigger(self) -> None:
        scope = base_scope()
        scope["g_nomFromOf"].set(5, 3)
        scope["g_nomTargeted"].set(5, False)
        scope["g_seatFirstDay"].set(3, 1)
        funcs, _ = base_funcs()
        self.assertFalse(self.run_check(scope, funcs))
        self.assertEqual(scope["g_princessNoKill"], 0)

    def test_second_day_does_not_trigger(self) -> None:
        scope = base_scope()
        scope["g_dayNum"] = 2
        scope["g_nomFromOf"].set(5, 3)
        scope["g_nomTargeted"].set(5, True)
        scope["g_seatFirstDay"].set(3, 1)
        funcs, _ = base_funcs()
        self.assertFalse(self.run_check(scope, funcs))
        self.assertFalse(scope["g_princessDone"].get(3))

    def test_once_per_game_guard(self) -> None:
        scope = base_scope()
        scope["g_nomFromOf"].set(5, 3)
        scope["g_nomTargeted"].set(5, True)
        scope["g_seatFirstDay"].set(3, 1)
        scope["g_princessDone"].set(3, True)
        funcs, calls = base_funcs()
        self.assertFalse(self.run_check(scope, funcs))
        self.assertEqual(calls["mark"], 0)

    def test_dead_princess_does_not_trigger(self) -> None:
        scope = base_scope()
        scope["g_nomFromOf"].set(5, 3)
        scope["g_nomTargeted"].set(5, True)
        scope["g_seatFirstDay"].set(3, 1)
        funcs, _ = base_funcs(dead={3})
        self.assertFalse(self.run_check(scope, funcs))
        self.assertEqual(scope["g_princessNoKill"], 0)

    def test_duplicate_execution_click_does_not_trigger(self) -> None:
        scope = base_scope()
        scope["g_execUsedToday"] = True
        scope["g_nomFromOf"].set(5, 3)
        scope["g_nomTargeted"].set(5, True)
        scope["g_seatFirstDay"].set(3, 1)
        funcs, _ = base_funcs()
        self.assertFalse(self.run_check(scope, funcs))
        self.assertEqual(scope["g_princessNoKill"], 0)

    def test_poisoned_or_drunk_princess_places_no_token(self) -> None:
        scope = base_scope()
        scope["g_nomFromOf"].set(5, 3)
        scope["g_nomTargeted"].set(5, True)
        scope["g_seatFirstDay"].set(3, 1)
        funcs, calls = base_funcs(working=set())
        self.assertFalse(self.run_check(scope, funcs))
        self.assertFalse(scope["g_princessDone"].get(3))
        self.assertEqual(scope["g_princessNight"].get(3), 0)
        self.assertEqual(scope["g_princessNoKill"], 0)
        self.assertEqual(calls["mark"], 0)
        self.assertEqual(calls["poison"], 1)
        self.assertEqual(calls["announce"], 0)
        self.assertEqual(calls["trig"], [])


class PrincessTokenTests(unittest.TestCase):
    def test_mark_only_on_demon_seats(self) -> None:
        scope = base_scope()
        funcs, _ = base_funcs(demon_seats={4, 9})
        run_function_body(function_body("BOTC_PrincessMarkDemons"), scope, funcs)
        self.assertTrue(scope["g_tokOn"].get(tok(4)))
        self.assertTrue(scope["g_tokOn"].get(tok(9)))
        self.assertFalse(scope["g_tokOn"].get(tok(3)))
        self.assertFalse(scope["g_tokOn"].get(tok(5)))

    def test_dawn_clear_removes_token_and_night(self) -> None:
        scope = base_scope()
        scope["g_princessNoKill"] = 2
        scope["g_princessNight"].set(3, 2)
        scope["g_tokOn"].set(tok(4), True)
        funcs, _ = base_funcs()
        run_function_body(function_body("BOTC_PrincessDawnClear"), scope, funcs)
        self.assertEqual(scope["g_princessNoKill"], 0)
        self.assertEqual(scope["g_princessNight"].get(3), 0)
        self.assertFalse(scope["g_tokOn"].get(tok(4)))

    def test_last_princess_gone_clears_token(self) -> None:
        scope = base_scope()
        scope["g_princessNoKill"] = 2
        scope["g_princessNight"].set(3, 2)
        scope["g_tokOn"].set(tok(4), True)
        funcs, _ = base_funcs()
        funcs["BOTC_PrincessClearTok"] = lambda: scope["g_tokOn"].set(tok(4), False)
        scope["q"] = 3
        run_function_body(function_body("BOTC_PrincessGone"), scope, funcs)
        self.assertEqual(scope["g_princessNoKill"], 0)
        self.assertFalse(scope["g_tokOn"].get(tok(4)))

    def test_second_princess_keeps_token(self) -> None:
        scope = base_scope()
        scope["g_princessNoKill"] = 2
        scope["g_princessNight"].set(3, 2)
        scope["g_princessNight"].set(6, 2)
        scope["g_tokOn"].set(tok(4), True)
        funcs, calls = base_funcs()
        cleared = []
        funcs["BOTC_PrincessClearTok"] = lambda: cleared.append(True)
        # 通过 q 变量注入（galaxy_lite 的函数参数放在 scope 里）
        scope["q"] = 3
        run_function_body(function_body("BOTC_PrincessGone"), scope, funcs)
        self.assertEqual(scope["g_princessNoKill"], 2)
        self.assertEqual(cleared, [])
        scope["q"] = 6
        run_function_body(function_body("BOTC_PrincessGone"), scope, funcs)
        self.assertEqual(scope["g_princessNoKill"], 0)
        self.assertEqual(cleared, [True])


class PrincessWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.text = load_script()
        cls.clean = mask_galaxy_comments_and_strings(cls.text).replace("\r\n", "\n")

    def _body(self, name: str) -> str:
        return function_body(name).replace("\r\n", "\n")

    def test_execution_entry_calls_princess_check(self) -> None:
        body = self._body("BOTC_ExecToggleAt")
        self.assertIn("BOTC_PrincessExecCheck(q);", body)
        self.assertLess(
            body.index("BOTC_PrincessExecCheck(q);"),
            body.index("g_fearTarget"),
            "公主记账必须早于恐惧之灵 / 尸体 / 免死等提前返回",
        )

    def test_demon_strike_checks_princess_before_hag(self) -> None:
        body = self._body("BOTC_DemonStrike")
        self.assertIn("g_princessNoKill == g_nightNum", body)
        self.assertLess(
            body.index("g_princessNoKill == g_nightNum"),
            body.index("g_hagNoDemonKill"),
            "公主必须在麻脸巫婆候选收集之前拦截",
        )
        self.assertLess(
            body.index("g_princessNoKill == g_nightNum"),
            body.index("g_demonTar = q;"),
            "公主拦截分支仍要记下真恶魔今晚的第一个目标",
        )
        self.assertLess(
            body.index("g_demonTar = q;"),
            body.index("g_hagNoDemonKill"),
            "g_demonTar 记录必须在麻脸分支之前、公主分支之内",
        )

    def test_death_blocker_has_princess_fallback(self) -> None:
        body = self._body("BOTC_DeathBlocker")
        self.assertIn("g_princessNoKill", body)
        self.assertLess(
            body.index("g_princessNoKill"),
            body.index("if (ignoreProtect)"),
            "公主兜底必须早于穿透判断",
        )

    def test_dawn_queue_calls_princess_clear(self) -> None:
        body = self._body("BOTC_DawnFunc")
        self.assertIn("BOTC_PrincessDawnClear();", body)
        self.assertIn("BOTC_PrincessDawnClear();", self._body("BOTC_DawnResolveCore"))

    def test_token_228_is_not_lost_ability_224(self) -> None:
        self.assertIn('g_tokName[228] = "没有死亡（公主）"', self.text)
        self.assertIn('g_tokIcon[228] = "botc_tk228.dds"', self.text)
        self.assertIn("g_tokRole[228] = 179", self.text)
        self.assertNotIn('g_tokName[228] = "失去能力', self.text)
        self.assertIn("if (t == 228) {", self._body("BOTC_TokHidden"))
        self.assertIn("if (t == 228) {", self._body("BOTC_IsHiddenTok"))

    def test_ability_seat_allows_179(self) -> None:
        body = self._body("BOTC_AbilitySeat")
        self.assertIn("BOTC_RoleIdValid(role)", body)
        self.assertNotIn("role > 174", body)

    def test_source_gone_cleanup_allows_179(self) -> None:
        body = self._body("BOTC_SourceGoneCleanup")
        self.assertIn("r != 179", body)
        self.assertIn("BOTC_PrincessGone(q);", body)

    def test_revive_restores_princess_once_per_game(self) -> None:
        body = self._body("BOTC_RestoreOneShot")
        self.assertIn("g_princessDone[q] = false;", body)
        self.assertIn("g_princessNight[q] = 0;", body)

    def test_first_day_state_wired(self) -> None:
        self.assertIn("g_seatFirstDay[i] = 1;", self._body("BOTC_GameStartGo"))
        self.assertIn("g_seatFirstDay", self._body("BOTC_SwapPerSeatRuntime"))
        set_role = self._body("BOTC_SetSeatRole")
        self.assertIn("roleIdx == 179", set_role)
        self.assertIn("BOTC_SetSeatFirstDayNow(seat);", set_role)

    def test_token_icon_is_48x48_bgra(self) -> None:
        dds = PROJECT_ROOT / "assets" / "game" / "botc_tk228.dds"
        data = dds.read_bytes()
        self.assertEqual(data[:4], b"DDS ")
        self.assertEqual(len(data), 128 + 48 * 48 * 4)
        width, height = int.from_bytes(data[16:20], "little"), int.from_bytes(data[12:16], "little")
        self.assertEqual((width, height), (48, 48))
        bpp = int.from_bytes(data[88:92], "little")
        pf_flags = int.from_bytes(data[80:84], "little")
        self.assertEqual(bpp, 32)
        self.assertEqual(pf_flags & 0x41, 0x41)  # RGB | ALPHAPIXELS


if __name__ == "__main__":
    unittest.main()
