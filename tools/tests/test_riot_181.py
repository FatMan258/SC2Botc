"""181 暴乱（Riot）第三天提名链的单测。

覆盖口径（2026-12-18 规则核对）：
    · 第三天【进入提名环节】那一刻，只让存活爪牙变成暴乱（不再提前到第三夜结束 / 黎明）；
    · 第三天提名链：被提名者立即死亡，并在 3 秒内再次提名；
    · 弄臣 / 茶艺师被提名时不会死亡，但仍然必须再次提名；
    · 超时由说书人点座位代提名；自提名只在第一次提名（还没被提名过）时允许；
    · 无可提名对象 / 所有暴乱死亡 / 第三天入夜边界；
    · <=172 / <=174 的旧角色索引守卫不能把 181 误判成「非恶魔」。

行为用例直接执行 scripts/BOTC.galaxy 的真实函数体（galaxy_lite），
流程接线用结构断言锁定，避免测试自己另抄一份算法。
"""

import sys
import unittest
from pathlib import Path

TOOL_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = TOOL_ROOT.parent
sys.path.insert(0, str(TOOL_ROOT))
sys.path.insert(0, str(TOOL_ROOT / "tests"))

from galaxy_check import mask_galaxy_comments_and_strings, matching_brace
from galaxy_lite import Array, run_function_body

SCRIPT = PROJECT_ROOT / "scripts" / "BOTC.galaxy"


def function_body(text: str, clean: str, name: str) -> str:
    """按函数定义取原始函数体（跳过原型声明），保留字符串和注释。"""
    needle = f" {name} ("
    pos = 0
    while True:
        pos = clean.index(needle, pos)
        line_end = clean.index("\r\n", pos)
        if "{" in clean[pos:line_end]:
            opening = clean.index("{", pos)
            closing = matching_brace(clean, opening)
            return text[opening + 1 : closing]
        pos = line_end


def role_team(r: int) -> int:
    """只覆盖测试用到的 181 / 180 / 普通恶魔。"""
    if r == 181:
        return 3
    if r == 180:
        return 2
    if 41 <= r <= 50:
        return 3
    if 31 <= r <= 40:
        return 2
    if 21 <= r <= 30:
        return 1
    return 0


class _Scope:
    """给目标校验 / 判胜 / 能力查询函数提供最小全局状态。"""

    def __init__(self, dead=(), targeted=(), on=None) -> None:
        self.dead = set(dead)
        self.scope = {
            "g_seatOn": Array(14, "g_seatOn"),
            "g_nomTargeted": Array(14, "g_nomTargeted"),
            "g_seatList": Array(14, "g_seatList"),
            "g_seatN": 0,
            "g_lmOn": False,
            "g_lmSeat": 0,
        }
        for q in (range(2, 14) if on is None else on):
            self.scope["g_seatOn"].set(q, True)
        for q in targeted:
            self.scope["g_nomTargeted"].set(q, True)


class RiotTargetTests(unittest.TestCase):
    """BOTC_RiotTargetOk / BOTC_RiotHasTarget 的真实函数体。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.text = SCRIPT.read_bytes().decode("utf-8-sig")
        cls.clean = mask_galaxy_comments_and_strings(cls.text)
        # 执行体必须用去注释版本，否则 galaxy_lite 会把 // 注释当成语法错误。
        cls.target_body = function_body(cls.clean, cls.clean, "BOTC_RiotTargetOk")
        cls.has_body = function_body(cls.clean, cls.clean, "BOTC_RiotHasTarget")

    def harness(self, dead=(), targeted=(), on=None):
        s = _Scope(dead=dead, targeted=targeted, on=on)
        funcs = {"BOTC_SeatDead": lambda q: q in s.dead}
        return s, funcs

    def target_ok(self, harness, f: int, t: int):
        s, funcs = harness
        scope = dict(s.scope)
        scope["from"] = f
        scope["to"] = t
        return run_function_body(self.target_body, scope, funcs)

    def has_target(self, harness, f: int):
        s, funcs = harness
        scope = dict(s.scope)
        scope["from"] = f
        funcs = dict(funcs)
        funcs["BOTC_RiotTargetOk"] = lambda a, b: self.target_ok(harness, a, b)
        return run_function_body(self.has_body, scope, funcs)

    def test_living_untargeted_player_is_legal(self) -> None:
        self.assertTrue(self.target_ok(self.harness(), 2, 5))

    def test_dead_player_is_not_legal(self) -> None:
        self.assertFalse(self.target_ok(self.harness(dead=(5,)), 2, 5))

    def test_already_targeted_player_is_not_legal(self) -> None:
        self.assertFalse(self.target_ok(self.harness(targeted=(5,)), 2, 5))

    def test_off_seat_or_teller_is_not_legal(self) -> None:
        self.assertFalse(self.target_ok(self.harness(), 2, 1))
        self.assertFalse(self.target_ok(self.harness(), 2, 14))

    def test_self_nomination_allowed_only_before_being_targeted(self) -> None:
        # 第一次提名：提名者还活着且今天没被提名过 → 可以自提名。
        self.assertTrue(self.target_ok(self.harness(), 5, 5))
        # 被提名过之后（已经死亡 / 今天已被提名）→ 不能借自提名绕过。
        self.assertFalse(self.target_ok(self.harness(targeted=(5,)), 5, 5))
        self.assertFalse(self.target_ok(self.harness(dead=(5,)), 5, 5))

    def test_no_eligible_target_when_everyone_is_dead_or_targeted(self) -> None:
        h = self.harness(dead=(2, 3, 4), targeted=(5, 6, 7, 8, 9, 10, 11, 12, 13))
        self.assertFalse(self.has_target(h, 2))

    def test_has_target_finds_first_legal_player(self) -> None:
        h = self.harness(dead=(2, 3, 4), targeted=(6, 7))
        self.assertTrue(self.has_target(h, 5))


class RiotGuardTests(unittest.TestCase):
    """<=172 / <=174 守卫修复后的真实判胜 / 能力查询行为。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.text = SCRIPT.read_bytes().decode("utf-8-sig")
        cls.clean = mask_galaxy_comments_and_strings(cls.text)

    def body(self, name: str) -> str:
        # 行为用例执行去注释版本；结构断言类另用原始正文。
        return function_body(self.clean, self.clean, name)

    def test_is_demon_seat_counts_181(self) -> None:
        body = self.body("BOTC_IsDemonSeat")
        scope = {"q": 5, "g_lmOn": False, "g_lmSeat": 0}
        funcs = {
            "BOTC_SeatTrueRole": lambda q: 181,
            "BOTC_RoleIsCustom": lambda r: False,
            "BOTC_RoleTeam": role_team,
        }
        self.assertTrue(run_function_body(body, scope, funcs))

    def test_is_demon_seat_still_handles_normal_and_non_demons(self) -> None:
        body = self.body("BOTC_IsDemonSeat")
        for role, expected in ((41, True), (180, False), (181, True)):
            scope = {"q": 5, "g_lmOn": False, "g_lmSeat": 0}
            funcs = {
                "BOTC_SeatTrueRole": lambda q, r=role: r,
                "BOTC_RoleIsCustom": lambda r: False,
                "BOTC_RoleTeam": role_team,
            }
            self.assertEqual(run_function_body(body, scope, funcs), expected, role)

    def test_good_win_now_does_not_treat_181_as_no_demon(self) -> None:
        body = self.body("BOTC_GoodWinNow")
        scope = {
            "g_lmOn": False,
            "g_lmSeat": 0,
            "g_seatN": 2,
            "g_seatList": Array(14, "g_seatList"),
        }
        scope["g_seatList"].set(0, 5)
        scope["g_seatList"].set(1, 6)
        funcs = {
            "BOTC_SummonerWaiting": lambda: False,
            "BOTC_BuildSeatList": lambda: None,
            "BOTC_SettledDead": lambda q: q == 6,
            "BOTC_SeatTrueRole": lambda q: 181 if q == 5 else 0,
            "BOTC_RoleIsCustom": lambda r: False,
            "BOTC_RoleTeam": role_team,
        }
        self.assertFalse(run_function_body(body, scope, funcs))

    def test_good_win_now_true_when_only_181_is_dead(self) -> None:
        body = self.body("BOTC_GoodWinNow")
        scope = {
            "g_lmOn": False,
            "g_lmSeat": 0,
            "g_seatN": 2,
            "g_seatList": Array(14, "g_seatList"),
        }
        scope["g_seatList"].set(0, 5)
        scope["g_seatList"].set(1, 6)
        funcs = {
            "BOTC_SummonerWaiting": lambda: False,
            "BOTC_BuildSeatList": lambda: None,
            "BOTC_SettledDead": lambda q: q == 5,
            "BOTC_SeatTrueRole": lambda q: 181 if q == 5 else 0,
            "BOTC_RoleIsCustom": lambda r: False,
            "BOTC_RoleTeam": role_team,
        }
        self.assertTrue(run_function_body(body, scope, funcs))

    def test_ability_seat_accepts_181(self) -> None:
        body = self.body("BOTC_AbilitySeat")
        scope = {"role": 181, "g_seatOn": Array(14, "g_seatOn")}
        for q in range(2, 14):
            scope["g_seatOn"].set(q, True)
        funcs = {"BOTC_AbilityWorks": lambda q, role: q == 5}
        self.assertEqual(run_function_body(body, scope, funcs), 5)

    def test_ability_seat_rejects_182(self) -> None:
        body = self.body("BOTC_AbilitySeat")
        scope = {"role": 182, "g_seatOn": Array(14, "g_seatOn")}
        funcs = {"BOTC_AbilityWorks": lambda q, role: True}
        self.assertEqual(run_function_body(body, scope, funcs), 0)


class RiotStructureTests(unittest.TestCase):
    """流程接线 / 时点 / 3 秒 / 代提名 / 第四天边界的结构断言。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.text = SCRIPT.read_bytes().decode("utf-8-sig")
        cls.clean = mask_galaxy_comments_and_strings(cls.text)

    def body(self, name: str) -> str:
        return function_body(self.text, self.clean, name)

    def test_transform_runs_when_nomination_phase_opens(self) -> None:
        # 官方口径：爪牙在第三天的「提名阶段开始时」变成暴乱，不再在第三夜结束 / 黎明变身。
        nom_open = self.body("BOTC_NomOpen")
        self.assertIn("BOTC_RiotDayBegin();", nom_open)
        self.assertLess(nom_open.index("if (g_gameOver)"), nom_open.index("BOTC_RiotDayBegin();"))
        night = self.body("BOTC_NightGo")
        self.assertNotIn("BOTC_RiotDayBegin();", night)
        self.assertNotIn("BOTC_RiotDawnCheck();", night)

    def test_transform_only_on_day_three_and_living_minions(self) -> None:
        body = self.body("BOTC_RiotDayBegin")
        self.assertIn("g_dayNum != 3", body)
        self.assertIn("BOTC_RiotInPlay()", body)
        self.assertIn("BOTC_SeatDead(q)", body)
        self.assertIn("BOTC_RoleTeam(r) != 2", body)
        self.assertIn("BOTC_SetSeatRole(g_teller, q, 181)", body)
        self.assertIn("BOTC_ChangeRoleMsg(q, 181)", body)

    def test_nomination_chain_skips_speech_and_vote(self) -> None:
        body = self.body("BOTC_NomPick")
        gate = body.index("if (g_riotDay && !g_gameOver)")
        call = body.index("BOTC_RiotNom(p, q, force);", gate)
        self.assertLess(gate, call)
        # 普通发言 / 投票路径仍在 divert 之后，非暴乱日不受影响。
        self.assertGreater(body.index("BOTC_PhaseSet(3);", call), call)

    def test_riot_nomination_kills_then_prompts(self) -> None:
        body = self.body("BOTC_RiotNom")
        # 弄臣 / 茶艺师免死必须先于通用死亡链判定，否则免死会被红叉覆盖。
        self.assertIn('BOTC_DeathBlocker(q, 2, 0, false)', body)
        self.assertIn("BOTC_FoolSave(q)", body)
        self.assertIn("不会死亡（茶艺师）", body)
        self.assertLess(body.index("BOTC_DeathBlocker(q, 2, 0, false)"), body.index("BOTC_DeathToggle(q, 2, 0, 181)"))
        self.assertIn("BOTC_DeathToggle(q, 2, 0, 181)", body)
        self.assertIn("g_nomTargeted[q] = true", body)
        self.assertIn("BOTC_RiotLivingCount() <= 0", body)
        self.assertIn("BOTC_RiotHasTarget(q)", body)
        self.assertIn("BOTC_RiotPrompt(q)", body)

    def test_blocked_nominee_still_must_nominate(self) -> None:
        # 被弄臣 / 茶艺师挡下（或维齐尔等白天免死）时不死亡，但流程仍然打开 3 秒窗口。
        body = self.body("BOTC_RiotNom")
        self.assertIn("被提名了，但并没有死亡；他仍然必须在 3 秒内再次提名", body)
        self.assertGreater(body.index("BOTC_RiotPrompt(q)"), body.index("被提名了，但并没有死亡"))
        prompt = self.body("BOTC_RiotPrompt")
        self.assertIn("你已被提名：请在 3 秒内点一名存活玩家再次提名", prompt)

    def test_three_second_countdown_and_timeout(self) -> None:
        prompt = self.body("BOTC_RiotPrompt")
        self.assertIn("g_riotSec = 3", prompt)
        self.assertIn("g_riotTick = 2", prompt)
        self.assertIn('BOTC_BigNoticeC("3"', prompt)
        tick = self.body("BOTC_RiotTick")
        self.assertIn("g_riotSec = g_riotSec - 1", tick)
        self.assertIn("BOTC_RiotTimeout()", tick)
        timeout = self.body("BOTC_RiotTimeout")
        self.assertIn("g_riotStPick = true", timeout)
        self.assertIn("BOTC_RiotHasTarget(g_riotWait)", timeout)
        self.assertNotIn("RandomInt", timeout)

    def test_teller_pick_uses_seat_click_and_real_nomination(self) -> None:
        click = self.body("BOTC_ClickDo")
        self.assertIn("if (g_riotStPick && p == g_teller)", click)
        self.assertIn("BOTC_RiotStPick(q)", click)
        pick = self.body("BOTC_RiotStPick")
        self.assertIn("BOTC_RiotTargetOk(g_riotWait, seat)", pick)
        self.assertIn("BOTC_RiotNom(g_riotWait, seat, true)", pick)

    def test_chain_end_wins_and_day_four_boundary(self) -> None:
        end = self.body("BOTC_RiotChainEnd")
        self.assertIn("BOTC_RiotLivingCount() <= 0", end)
        self.assertIn("BOTC_ShowWin(0", end)
        self.assertIn("BOTC_ShowWin(1", end)
        dusk = self.body("BOTC_RiotDuskCheck")
        self.assertIn("BOTC_RiotLivingCount() > 0", dusk)
        self.assertIn("BOTC_ShowWin(1", dusk)
        night = self.body("BOTC_NightGo")
        self.assertIn("BOTC_RiotDuskCheck();", night)
        self.assertLess(night.index("BOTC_RiotDuskCheck();"), night.index("g_isNight = true;"))

    def test_no_premature_close_while_chain_is_active(self) -> None:
        body = self.body("BOTC_NomCloseEx")
        self.assertIn("if (g_riotOn && !g_gameOver)", body)

    def test_chain_state_is_reset_by_nomination_reset(self) -> None:
        body = self.body("BOTC_NomReset")
        self.assertIn("BOTC_RiotReset();", body)
        reset = self.body("BOTC_RiotReset")
        self.assertIn("g_riotDay = false", reset)
        self.assertIn("g_riotOn = false", reset)
        self.assertIn("g_riotStPick = false", reset)

    def test_no_free_timer_night_prompt_on_riot_day(self) -> None:
        body = self.body("BOTC_NomFreeFunc")
        gate = body.index("if (g_riotDay && !g_gameOver)")
        self.assertIn("强制玩家发起提名", body[gate:])
        self.assertIn("return true;", body[gate:])

    def test_manual_validation_entry_points(self) -> None:
        grid = self.body("BOTC_GridAddRiotManual")
        self.assertIn("g_pickMode[p] != 0 && g_pickMode[p] != 34", grid)
        self.assertIn("g_gridCatRole[(t * 128) + g_gridCatN[t]] = 181", grid)
        grant = self.body("BOTC_GrantApply")
        self.assertIn("g_grantRoleSel != 182", grant)


class RiotGuardSourceTests(unittest.TestCase):
    """源码里的旧索引守卫必须改成 181（静态锁）。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.text = SCRIPT.read_bytes().decode("utf-8-sig")
        cls.clean = mask_galaxy_comments_and_strings(cls.text)

    def body(self, name: str) -> str:
        return function_body(self.text, self.clean, name)

    def test_check_win_counts_181(self) -> None:
        body = self.body("BOTC_CheckWin")
        self.assertIn("r <= 181", body)
        self.assertNotIn("r <= 172", body)
        self.assertNotIn("r <= 174", body)

    def test_good_win_now_counts_181(self) -> None:
        body = self.body("BOTC_GoodWinNow")
        self.assertIn("r <= 181", body)
        self.assertNotIn("r <= 172", body)

    def test_is_demon_seat_counts_181(self) -> None:
        body = self.body("BOTC_IsDemonSeat")
        self.assertIn("r <= 181", body)
        self.assertNotIn("r <= 172", body)

    def test_ability_seat_accepts_181(self) -> None:
        body = self.body("BOTC_AbilitySeat")
        self.assertIn("role > 181", body)
        self.assertNotIn("role > 174", body)

    def test_seat_role_str_shows_181_name(self) -> None:
        body = self.body("BOTC_SeatRoleStr")
        self.assertIn("r > 181", body)
        self.assertNotIn("r > 174", body)

    def test_demon_gone_check_counts_181_and_skips_succession(self) -> None:
        body = self.body("BOTC_DemonGoneCheck")
        self.assertIn("r <= 181", body)
        self.assertIn("if (g_riotDay)", body)
        self.assertNotIn("r <= 172", body)


if __name__ == "__main__":
    unittest.main()
