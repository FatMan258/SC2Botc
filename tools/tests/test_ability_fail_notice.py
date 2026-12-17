"""【能力失效提醒】原因分类与贤者（59）面板单测（用户 2026-12-17）。

口径：
  · 不再写「中毒/醉酒/酒鬼/提线木偶等」，改按原因给三类标签：
      状态异常 = 中毒 / 醉酒 / 活尸（token 148 赶尸人、192 画皮）
      信息错误 = 涡流（71）的 token 84
      认知偏差 = 酒鬼（14）/ 提线木偶（93）/ 悟道者（118）/ 疯子（38）
    同一座位同时命中多个原因时全部列出，用「、」连接，后半句保持原样。
  · 贤者不再把真恶魔 / 陪衬预填进左右两个输入框，答案改走【脚本答案】系统提醒；
    原来发出时的数学家核对保持不动。

行为用例直接在 galaxy_lite 里执行 scripts/BOTC.galaxy 的真实函数体，
文案与接线用结构断言锁定。
"""

import sys
import unittest
from pathlib import Path

TOOL_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = TOOL_ROOT.parent
sys.path.insert(0, str(TOOL_ROOT))
sys.path.insert(0, str(TOOL_ROOT / "tests"))

from galaxy_check import FUNCTION_DEF, mask_galaxy_comments_and_strings, matching_brace
from galaxy_lite import Array, run_function_body

SCRIPT = PROJECT_ROOT / "scripts" / "BOTC.galaxy"

TELLER = 1
SEAT = 3
TOK_SLOTS = 256
TOK_ARRAY_SIZE = 50176

FAIL_SUFFIX = "，本次能力未正常生效，请自行决定要发给玩家的错误信息。"


_SOURCE_CACHE: dict[str, str] = {}


def load_script() -> str:
    if "source" not in _SOURCE_CACHE:
        _SOURCE_CACHE["source"] = SCRIPT.read_bytes().decode("utf-8-sig")
    return _SOURCE_CACHE["source"]


def load_clean() -> str:
    """去掉注释与字符串的脚本（体积大，缓存一份给全部用例复用）。"""
    if "clean" not in _SOURCE_CACHE:
        _SOURCE_CACHE["clean"] = mask_galaxy_comments_and_strings(load_script())
    return _SOURCE_CACHE["clean"]


def _locate(source: str, clean: str, name: str) -> tuple[int, int]:
    """在去注释 / 去字符串的源码里定位函数体（跳过原型声明）。"""
    for match in FUNCTION_DEF.finditer(clean):
        if match.group(1) != name:
            continue
        opening = match.end() - 1
        closing = matching_brace(clean, opening)
        if closing < 0:
            continue
        return opening, closing
    raise AssertionError(f"脚本里找不到函数 {name}()")


def function_body(source: str, clean: str, name: str) -> str:
    opening, closing = _locate(source, clean, name)
    return source[opening + 1 : closing]


def function_body_raw(source: str, name: str) -> str:
    return function_body(source, load_clean(), name)


def code_body(source: str, name: str) -> str:
    """只剩代码的函数体（注释 / 字符串被抹掉），执行与结构断言用。"""
    clean = load_clean()
    return function_body(clean, clean, name)


def live_corpse_body() -> str:
    """真实的 BOTC_LiveCorpseTokOn 函数体（活尸两枚 token 的口径只写在这一处）。"""
    if "live" not in _SOURCE_CACHE:
        _SOURCE_CACHE["live"] = code_body(load_script(), "BOTC_LiveCorpseTokOn")
    return _SOURCE_CACHE["live"]


def token_slot(seat: int, token: int, teller: int = TELLER) -> int:
    return (((teller * 14) + seat) * TOK_SLOTS) + token


class FailTagHarness:
    """给 BOTC_FailTag* 提供 token 表、活尸列和依赖函数。"""

    def __init__(
        self,
        seat: int = SEAT,
        poisoned: bool = False,
        drunk: bool = False,
        live_corpse: bool = False,
        true_role: int = -1,
        tokens: tuple[int, ...] = (),
        token_seat: int | None = None,
    ) -> None:
        self.scope = {
            "q": seat,
            "g_teller": TELLER,
            "g_tokOn": Array(TOK_ARRAY_SIZE, "g_tokOn"),
            "g_liveCorpse": Array(14, "g_liveCorpse"),
        }
        if 0 <= seat < 14:
            self.scope["g_liveCorpse"].set(seat, live_corpse)
        slot_seat = seat if token_seat is None else token_seat
        for token in tokens:
            self.scope["g_tokOn"].set(token_slot(slot_seat, token), True)
        self.funcs = {
            "BOTC_SeatIsPoisoned": lambda q: poisoned,
            "BOTC_SeatIsDrunk": lambda q: drunk,
            "BOTC_SeatTrueRole": lambda q: true_role,
            "BOTC_LiveCorpseTokOn": self.live_corpse_tok_on,
        }

    def protect_tok_on(self, q: int, token: int) -> bool:
        if q < 1 or q > 13:
            return False
        return bool(self.scope["g_tokOn"].get(token_slot(q, token)))

    def live_corpse_tok_on(self, q: int) -> bool:
        """执行脚本里真实的 BOTC_LiveCorpseTokOn，只把底层 token 读取替成内存表。"""
        scope = {"q": q, "g_teller": TELLER, "g_tokOn": self.scope["g_tokOn"]}
        return bool(
            run_function_body(
                live_corpse_body(), scope, {"BOTC_ProtectTokOn": self.protect_tok_on}
            )
        )

    def run(self, body: str) -> bool:
        return bool(run_function_body(body, self.scope, self.funcs))


class FailTagBehaviourTests(unittest.TestCase):
    """三类标签的判定口径（执行真实函数体）。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.source = load_script()
        cls.state_body = code_body(cls.source, "BOTC_FailTagState")
        cls.info_body = code_body(cls.source, "BOTC_FailTagInfo")
        cls.cog_body = code_body(cls.source, "BOTC_FailTagCog")

    def tags(self, **kwargs) -> tuple[bool, bool, bool]:
        harness = FailTagHarness(**kwargs)
        return (
            harness.run(self.state_body),
            harness.run(self.info_body),
            harness.run(self.cog_body),
        )

    def test_poisoned_is_state_abnormal(self) -> None:
        self.assertEqual(self.tags(poisoned=True), (True, False, False))

    def test_drunk_is_state_abnormal(self) -> None:
        self.assertEqual(self.tags(drunk=True, true_role=3), (True, False, False))

    def test_live_corpse_flag_is_state_abnormal(self) -> None:
        self.assertEqual(self.tags(live_corpse=True), (True, False, False))

    def test_live_corpse_token_148_is_state_abnormal(self) -> None:
        self.assertEqual(self.tags(tokens=(148,)), (True, False, False))

    def test_live_corpse_token_192_is_state_abnormal(self) -> None:
        self.assertEqual(self.tags(tokens=(192,)), (True, False, False))

    def test_live_corpse_token_on_other_seat_does_not_leak(self) -> None:
        self.assertEqual(self.tags(tokens=(148,), token_seat=SEAT + 1), (False, False, False))

    def test_vortox_token_84_is_info_error(self) -> None:
        self.assertEqual(self.tags(tokens=(84,)), (False, True, False))

    def test_cognitive_bias_roles(self) -> None:
        for role in (14, 93, 118, 38):
            with self.subTest(role=role):
                self.assertEqual(self.tags(true_role=role), (False, False, True))

    def test_ordinary_role_has_no_tag(self) -> None:
        self.assertEqual(self.tags(true_role=3), (False, False, False))

    def test_drunk_role_14_counts_only_as_cognitive_bias(self) -> None:
        # 酒鬼（14）的「醉」归认知偏差，不再重复写成状态异常。
        self.assertEqual(self.tags(drunk=True, true_role=14), (False, False, True))

    def test_poisoned_drunk_role_keeps_both_labels(self) -> None:
        self.assertEqual(self.tags(poisoned=True, drunk=True, true_role=14), (True, False, True))

    def test_all_three_reasons_are_kept(self) -> None:
        self.assertEqual(self.tags(poisoned=True, tokens=(84,), true_role=93), (True, True, True))

    def test_seat_out_of_range_has_no_tag(self) -> None:
        for seat in (0, 14):
            with self.subTest(seat=seat):
                self.assertEqual(
                    self.tags(seat=seat, poisoned=True, tokens=(84,), true_role=38),
                    (False, False, False),
                )


class FailTagWiringTests(unittest.TestCase):
    """标签拼接顺序、提醒文案与旧文案清理。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.source = load_script()

    def test_old_reason_list_is_gone(self) -> None:
        self.assertNotIn("中毒/醉酒/酒鬼/提线木偶等", self.source)

    def test_tags_are_joined_in_fixed_order(self) -> None:
        body = function_body_raw(self.source, "BOTC_FailTags")
        state = body.index('s = "状态异常";')
        info = body.index('s = s + "信息错误";')
        cog = body.index('s = s + "认知偏差";')
        self.assertLess(state, info)
        self.assertLess(info, cog)
        self.assertEqual(body.count('s = s + "、";'), 2, "三个标签之间用「、」连接")

    def test_notice_uses_tags_and_keeps_sentence(self) -> None:
        body = function_body_raw(self.source, "BOTC_ManInfoOpenAnswer")
        self.assertIn("tags = BOTC_FailTags(seat);", body)
        self.assertIn('msg = msg + "：" + tags;', body)
        self.assertIn(FAIL_SUFFIX, body)
        self.assertIn("【能力失效提醒】", body)

    def test_notice_skips_colon_without_tag(self) -> None:
        body = function_body_raw(self.source, "BOTC_ManInfoOpenAnswer")
        guard = body.index("if (StringLength(tags) > 0) {")
        self.assertLess(guard, body.index('msg = msg + "：" + tags;'))

    def test_state_tag_reuses_live_corpse_helper(self) -> None:
        # 活尸两枚 token 的口径只维护在 BOTC_LiveCorpseTokOn() 里，不在这里另抄一份。
        body = function_body_raw(self.source, "BOTC_FailTagState")
        self.assertIn("BOTC_LiveCorpseTokOn(q)", body)
        helper = function_body_raw(self.source, "BOTC_LiveCorpseTokOn")
        self.assertIn("BOTC_ProtectTokOn(q, 148)", helper)
        self.assertIn("BOTC_ProtectTokOn(q, 192)", helper)


class SagePanelTests(unittest.TestCase):
    """贤者取消预填、答案走系统提醒、核对逻辑保留。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.source = load_script()

    def test_panel_is_not_prefilled(self) -> None:
        body = function_body_raw(self.source, "BOTC_SageOpen")
        self.assertNotIn("libNtve_gf_SetDialogItemEditorValue", body)
        self.assertNotIn("filler", body)

    def test_answer_goes_through_script_answer_notice(self) -> None:
        body = function_body_raw(self.source, "BOTC_SageOpen")
        self.assertIn('s = "【脚本答案】" + BOTC_NameStr(q) + "（贤者）→ ";', body)
        self.assertIn("BOTC_Notice(g_teller, s);", body)
        self.assertIn("左右输入框已留空", body)

    def test_panel_opens_two_seat_form(self) -> None:
        body = function_body_raw(self.source, "BOTC_SageOpen")
        self.assertIn('BOTC_ManInfoOpenSeats(q, "【贤者】', body)
        self.assertIn('BOTC_ManInfoOpenSeats(q, "【贤者×利维坦】', body)
        self.assertIn("DialogControlSetVisible(g_miNote, PlayerGroupSingle(g_teller), false);", body)

    def test_impaired_sage_keeps_failure_notice(self) -> None:
        body = function_body_raw(self.source, "BOTC_SageOpen")
        self.assertIn("if (!BOTC_SkillWorks(q)) {", body)
        self.assertIn("tags = BOTC_FailTags(q);", body)
        self.assertIn(FAIL_SUFFIX, body)
        self.assertIn("官方的假情报是「一名已死玩家 + 一名存活善良玩家」", body)

    def test_mathematician_check_survives(self) -> None:
        body = function_body_raw(self.source, "BOTC_ManInfoOk")
        self.assertIn("贤者指的两个人都不是恶魔（按说书人填的座位判）", body)
        self.assertIn("BOTC_MalfNote(seat,", body)


if __name__ == "__main__":
    unittest.main()
