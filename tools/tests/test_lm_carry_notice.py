"""小怪宝照看者告知：开局前只记账、进局后私聊，三条接手路径各私聊一次。

用户口径（2026-12-19）：
  · 魔典手动打 134「是恶魔（小怪宝）」时，选板（g_boardOpen）/ 取名（g_introOn）阶段
    私聊频道关闭（BOTC_PmOff），不能因为 BOTC_PmStore 降级成公聊而把带宝信息广播出去；
    此时只写 g_lmOn / g_lmSeat 与 token，进入正式对局后才私聊本人。
  · 入殓师接手、舞蛇人交换导致 134 挪位、召唤师召唤小怪宝三条路径，
    各自通过 BOTC_LmCarryNotice() 私聊新照看者一次。

行为用例在 galaxy_lite 里执行脚本的真实代码块（字符串字面量替换成 0），
接线断言锁定三条路径都调用同一个告知函数。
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

NOTICE = "【小怪宝】今晚由你来照看小怪宝。"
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


def executable(body: str) -> str:
    """把 galaxy_lite 不支持的字符串字面量换成 0，再去掉注释（文案另用原文断言）。"""
    return mask_galaxy_comments_and_strings(re.sub(r'"[^"]*"', "0", body))


class _Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def __call__(self, *args):
        self.calls.append(args)


class LilMonstaCarryNoticeBehaviourTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.text = SCRIPT.read_bytes().decode("utf-8-sig")
        cls.clean = mask_galaxy_comments_and_strings(cls.text)
        raw_toggle = function_body(cls.text, cls.clean, "BOTC_TokToggleAt")
        cls.block = executable(block_after(raw_toggle, TOKEN_134_COND))
        cls.notice = executable(function_body(cls.text, cls.clean, "BOTC_LmCarryNotice"))

    def run_token_block(self, started: bool, board_open: bool, seat: int = 7):
        sends = _Recorder()
        state_syncs = _Recorder()
        scope = {
            "g_lmOn": False,
            "g_lmSeat": 0,
            "g_started": started,
            "g_boardOpen": board_open,
            "seat": seat,
        }
        funcs = {
            "BOTC_PmOff": lambda: board_open,
            "BOTC_InfoSend": sends,
            "BOTC_SeatStateSync": state_syncs,
        }
        run_function_body(self.block, scope, funcs)
        return scope, sends, state_syncs

    def run_notice(self, started: bool, board_open: bool, seat: int = 7):
        info = _Recorder()
        scope = {
            "g_started": started,
            "g_boardOpen": board_open,
            "seat": seat,
        }
        funcs = {
            "BOTC_PmOff": lambda: board_open,
            "BOTC_InfoSeat": info,
        }
        run_function_body(self.notice, scope, funcs)
        return info

    # ── 手动打 token 134 ───────────────────────────────────────
    def test_pre_start_token_134_keeps_bookkeeping_without_any_message(self) -> None:
        scope, sends, state_syncs = self.run_token_block(started=False, board_open=False)
        self.assertEqual(sends.calls, [])
        self.assertEqual(len(state_syncs.calls), 1)
        self.assertTrue(scope["g_lmOn"])
        self.assertEqual(scope["g_lmSeat"], 7)

    def test_board_open_token_134_does_not_degrade_to_public_chat(self) -> None:
        # 正式开始后重新打开选板页时私聊频道同样关闭：仍不得发任何玩家可见信息。
        scope, sends, _ = self.run_token_block(started=True, board_open=True)
        self.assertEqual(sends.calls, [])
        self.assertTrue(scope["g_lmOn"])
        self.assertEqual(scope["g_lmSeat"], 7)

    def test_started_token_134_private_messages_the_carrier(self) -> None:
        _, sends, _ = self.run_token_block(started=True, board_open=False, seat=9)
        self.assertEqual(len(sends.calls), 1)
        self.assertEqual(sends.calls[0][0], 9)

    # ── 统一告知函数 ──────────────────────────────────────────
    def test_notice_is_silent_before_start_or_when_pm_off(self) -> None:
        self.assertEqual(self.run_notice(started=False, board_open=False).calls, [])
        self.assertEqual(self.run_notice(started=True, board_open=True).calls, [])

    def test_notice_sends_single_private_message_in_game(self) -> None:
        info = self.run_notice(started=True, board_open=False, seat=11)
        self.assertEqual(len(info.calls), 1)
        self.assertEqual(info.calls[0][0], 11)

    def test_notice_wording_matches_existing_carry_apply(self) -> None:
        self.assertIn(NOTICE, function_body(self.text, self.clean, "BOTC_LmCarryNotice"))
        self.assertIn(NOTICE, function_body(self.text, self.clean, "BOTC_LmCarryApply"))

    # ── 三条接手路径 ──────────────────────────────────────────
    def test_mortician_takeover_notifies_new_carrier(self) -> None:
        body = function_body(self.clean, self.clean, "BOTC_MorticianExecTransform")
        self.assertEqual(body.count("BOTC_LmCarryNotice(mort)"), 1)

    def test_snake_swap_notifies_new_carrier(self) -> None:
        body = function_body(self.clean, self.clean, "BOTC_SkillConfirmCore")
        self.assertEqual(body.count("BOTC_LmCarryNotice(p)"), 1)
        snake = block_after(body, "if (snakeLm)")
        self.assertIn("g_lmSeat = p;", snake)
        self.assertIn("BOTC_LmCarryNotice(p);", snake)

    def test_summoner_lil_monsta_notifies_new_carrier(self) -> None:
        body = function_body(self.clean, self.clean, "BOTC_SummonerLmCheck")
        self.assertEqual(body.count("BOTC_LmCarryNotice(target)"), 1)


if __name__ == "__main__":
    unittest.main()
