"""小怪宝 × 提线木偶：首夜带宝者确认后对齐一次 + 补发「谁是提线木偶」。

用户口径（2026-12-19）：
  · 小怪宝局没有固定恶魔座位，「与恶魔邻座」以当前带宝者为锚点；
    首夜第 19 位的提线信息没人可发时，留到带宝者确认后补发。
  · 只在首夜、只做一次：`g_marionetteAligned` 落地后，后续换带宝者不再重排、不再重复发送。
  · 普通局（有真恶魔）行为不变，仍由 `BOTC_MarionetteSync()` 在发牌末尾对齐。

行为用例在 galaxy_lite 里执行脚本的真实代码块（注释按原样屏蔽），接线断言锁定两条
正式入局路径（`BOTC_LmCarryApply()` / 说书人手动打 134）都调用同一个函数。
"""

import re
import sys
import unittest
from pathlib import Path

TOOL_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = TOOL_ROOT.parent
sys.path.insert(0, str(TOOL_ROOT))
sys.path.insert(0, str(TOOL_ROOT / "tests"))

from galaxy_check import mask_galaxy_comments_and_strings, matching_brace
from galaxy_lite import run_function_body

SCRIPT = PROJECT_ROOT / "scripts" / "BOTC.galaxy"

TOKEN_134_COND = (
    "if (ob == g_teller && t == 134 && g_tokOn[((((g_teller * 14) + seat) * 256) + t)])"
)


def function_body(text: str, clean: str, name: str) -> str:
    """按函数定义取原始函数体（跳过原型声明）。"""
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


def block_after(source: str, condition: str) -> str:
    """取 `condition { ... }` 这一段（condition 为函数体里的一段原文）。"""
    start = source.find(condition)
    if start < 0:
        raise AssertionError(f"找不到代码块 {condition}")
    opening = source.find("{", start + len(condition))
    if opening < 0:
        raise AssertionError(f"代码块 {condition} 没有左花括号")
    closing = matching_brace(source, opening)
    if closing < 0:
        raise AssertionError(f"代码块 {condition} 没有闭合")
    return source[start : closing + 1]


def executable(body: str) -> str:
    """把字符串字面量换成 0 并屏蔽注释，交给 galaxy_lite 执行。"""
    return mask_galaxy_comments_and_strings(re.sub(r'"[^"]*"', "0", body))


class _Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def __call__(self, *args):
        self.calls.append(args)


class LmMarionetteOnceBehaviourTests(unittest.TestCase):
    """`BOTC_LmMarionetteOnce()` 的开关、次数与调用顺序。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.text = SCRIPT.read_bytes().decode("utf-8-sig")
        cls.clean = mask_galaxy_comments_and_strings(cls.text)
        cls.once = executable(function_body(cls.text, cls.clean, "BOTC_LmMarionetteOnce"))

    def run_once(
        self,
        aligned: bool = False,
        lm_on: bool = True,
        lm_seat: int = 7,
        night: int = 1,
        marionette_seat: int = 5,
    ):
        align = _Recorder()
        send = _Recorder()
        scope = {
            "g_marionetteAligned": aligned,
            "g_lmOn": lm_on,
            "g_lmSeat": lm_seat,
            "g_nightNum": night,
        }
        funcs = {
            "BOTC_SeatOfRole": lambda role: marionette_seat if role == 93 else 0,
            "BOTC_MarionetteSeatAlign": align,
            "BOTC_SendMarionetteToDemons": send,
        }
        run_function_body(self.once, scope, funcs)
        return scope, align, send

    def test_first_night_carrier_aligns_once_and_notifies_once(self) -> None:
        scope, align, send = self.run_once(lm_seat=9, night=1, marionette_seat=4)
        self.assertTrue(scope["g_marionetteAligned"])
        self.assertEqual(len(align.calls), 1)
        self.assertEqual(len(send.calls), 1)

    def test_second_carrier_same_game_does_not_realign_or_resend(self) -> None:
        scope, align, send = self.run_once(aligned=True, lm_seat=11)
        self.assertTrue(scope["g_marionetteAligned"])
        self.assertEqual(align.calls, [])
        self.assertEqual(send.calls, [])

    def test_non_lil_monsta_game_keeps_normal_flow(self) -> None:
        scope, align, send = self.run_once(lm_on=False, lm_seat=7)
        self.assertFalse(scope["g_marionetteAligned"])
        self.assertEqual(align.calls, [])
        self.assertEqual(send.calls, [])

    def test_waits_until_a_carrier_is_known(self) -> None:
        scope, align, send = self.run_once(lm_seat=0)
        self.assertFalse(scope["g_marionetteAligned"])   # 留到真正确认带宝者那一次
        self.assertEqual(align.calls, [])
        self.assertEqual(send.calls, [])

    def test_second_night_and_later_never_realigns(self) -> None:
        scope, align, send = self.run_once(lm_seat=7, night=2)
        self.assertFalse(scope["g_marionetteAligned"])
        self.assertEqual(align.calls, [])
        self.assertEqual(send.calls, [])

    def test_no_marionette_in_play_skips_both_calls(self) -> None:
        scope, align, send = self.run_once(marionette_seat=0)
        self.assertTrue(scope["g_marionetteAligned"])    # 本局没有提线木偶：不用反复检查
        self.assertEqual(align.calls, [])
        self.assertEqual(send.calls, [])

    def test_align_runs_before_notifying_the_carrier(self) -> None:
        body = self.clean
        start = body.index("BOTC_MarionetteSeatAlign();")
        send = body.index("BOTC_SendMarionetteToDemons();", start)
        self.assertLess(start, send)


class LmMarionetteJinxWiringTests(unittest.TestCase):
    """接线：两条正式入局路径、112 锚点、重置点与配板检测的不静默提示。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.text = SCRIPT.read_bytes().decode("utf-8-sig")
        cls.clean = mask_galaxy_comments_and_strings(cls.text)

    def body(self, name: str) -> str:
        return function_body(self.clean, self.clean, name)

    def test_carry_apply_calls_once_after_seat_is_recorded(self) -> None:
        body = self.body("BOTC_LmCarryApply")
        self.assertEqual(body.count("BOTC_LmMarionetteOnce();"), 1)
        self.assertLess(body.index("g_lmSeat = t;"), body.index("BOTC_LmMarionetteOnce();"))

    def test_manual_token_134_path_also_calls_once(self) -> None:
        toggle = self.body("BOTC_TokToggleAt")
        block = block_after(toggle, TOKEN_134_COND)
        self.assertEqual(block.count("BOTC_LmMarionetteOnce();"), 1)
        self.assertLess(block.index("g_lmSeat = seat;"), block.index("BOTC_LmMarionetteOnce();"))

    def test_anchor_is_lil_monsta_role_112_not_typhon(self) -> None:
        body = self.body("BOTC_MarionetteSeatAlign")
        self.assertIn("BOTC_SeatOfRole(112)", body)
        self.assertNotIn("BOTC_SeatOfRole(111)", body)
        # 普通局仍优先用真恶魔，其次才退回带宝者
        self.assertLess(body.index("BOTC_FindDemon()"), body.index("BOTC_SeatOfRole(112)"))
        self.assertLess(body.index("g_lmSeat"), body.index("BOTC_SeatOfRole(112)"))

    def test_aligned_flag_is_reset_between_games(self) -> None:
        self.assertIn("bool        g_marionetteAligned;", self.clean)
        reset = self.body("BOTC_ResetGameVars")
        self.assertEqual(reset.count("g_marionetteAligned = false;"), 1)

    def test_setup_check_tells_storyteller_instead_of_silently_skipping(self) -> None:
        raw = function_body(self.text, self.clean, "BOTC_StartCompCheck")
        branch = block_after(self.body("BOTC_StartCompCheck"), "else if (lmOn)")
        self.assertIn("mqN", branch)
        self.assertIn("BOTC_PmStore(g_teller", branch)
        self.assertIn("小怪宝×提线木偶", raw)
        # 原有「与恶魔相邻」的硬校验没被删掉
        self.assertIn("提线木偶必须与恶魔相邻", raw)

    def test_marionette_dedupe_flag_still_guards_the_resend(self) -> None:
        body = self.body("BOTC_SendMarionetteToDemons")
        self.assertIn("if (g_marionetteSent)", body)
        self.assertLess(body.index("if (g_marionetteSent)"), body.index("BOTC_DemonInfoAdd"))


if __name__ == "__main__":
    unittest.main()
