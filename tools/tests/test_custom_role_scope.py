"""自定义角色（1000..1199）放行范围与红唇女郎继承的源码级回归。

不启动游戏，直接读 ``scripts/BOTC.galaxy``：
* 角色范围守卫必须与既有约定一致（0..174 + 1000..1199），不能再用 ``> 172`` / ``> 173``。
* ``BOTC_PromoteTo()`` 的恶魔角色判定直接求值，验证内置恶魔、自定义恶魔与非法值的继承结果。
* ``g_demonKind`` 的死亡记录点都接受自定义恶魔，第二局重置回默认小恶魔（21）。
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SOURCE = (PROJECT_ROOT / "scripts" / "BOTC.galaxy").read_text(encoding="utf-8-sig")

FUNC_RE = re.compile(
    r"^(?:void|bool|int|string|text|fixed|color)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\([^)]*\)\s*\{",
    re.MULTILINE,
)

# 角色索引 -> 阵营；真实脚本里由 g_roleTeam 提供，这里只覆盖测试用到的几个。
ROLE_TEAM = {
    5: 0,      # 占卜师（镇民）
    19: 2,     # 红唇女郎（爪牙）
    21: 3,     # 小恶魔（恶魔）
    43: 3,     # 僵怖（恶魔）
    70: 3,     # 诺-达鲺（恶魔）
    1000: 3,   # 自定义恶魔
    1050: 3,   # 自定义恶魔
    1100: 0,   # 自定义镇民
    1199: 3,   # 自定义恶魔（上界）
    1200: 3,   # 越界，必须判非法
}


def function_body(name: str) -> str:
    match = re.search(
        rf"^(?:void|bool|int|string|text|fixed|color)\s+{name}\s*\([^)]*\)\s*\{{",
        SOURCE,
        re.MULTILINE,
    )
    if match is None:
        raise AssertionError(f"脚本里找不到函数 {name}()")
    start = match.end()
    depth = 1
    for index in range(start, len(SOURCE)):
        char = SOURCE[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return SOURCE[start:index]
    raise AssertionError(f"函数 {name}() 的花括号没有闭合")


def first_role_guard(body: str) -> str:
    for line in body.splitlines():
        if re.search(r"\b(role|r|idx|g_demonKind|hook|r2)\b", line) and "1199" in line:
            return line.strip()
    raise AssertionError("没有找到放行到 1199 的角色范围守卫")


class PromoteGuardTest(unittest.TestCase):
    """直接对 BOTC_PromoteTo() 的守卫表达式求值。"""

    def setUp(self) -> None:
        body = function_body("BOTC_PromoteTo")
        match = re.search(r"if \((g_demonKind[^\n]*?)\) \{", body)
        if match is None:
            self.fail("BOTC_PromoteTo() 里找不到 g_demonKind 守卫")
        self.expr = match.group(1)

    def accepts(self, role: int) -> bool:
        expression = (
            self.expr.replace("BOTC_RoleTeam(g_demonKind)", "TEAM.get(role, 0)")
            .replace("g_demonKind", "role")
            .replace("&&", " and ")
            .replace("||", " or ")
        )
        invalid = eval(expression, {"TEAM": ROLE_TEAM, "role": role})  # noqa: S307
        return not invalid

    def promoted_role(self, role: int) -> int:
        """守卫不通过时回退 21，与 BOTC_PromoteTo() 的实际赋值一致。"""
        return role if self.accepts(role) else 21

    def test_builtin_demon_inherited_as_is(self) -> None:
        for role in (21, 43, 70):
            with self.subTest(role=role):
                self.assertTrue(self.accepts(role))
                self.assertEqual(self.promoted_role(role), role)

    def test_custom_demon_inherited_as_is(self) -> None:
        for role in (1000, 1050, 1199):
            with self.subTest(role=role):
                self.assertTrue(self.accepts(role))
                self.assertEqual(self.promoted_role(role), role)

    def test_non_demon_and_out_of_range_fall_back_to_imp(self) -> None:
        for role in (-1, 0, 19, 1100, 1200):
            with self.subTest(role=role):
                self.assertFalse(self.accepts(role))
                self.assertEqual(self.promoted_role(role), 21)

    def test_guard_has_no_old_builtin_upper_bound(self) -> None:
        self.assertNotIn("172", self.expr)
        self.assertIn("1199", self.expr)


class ScarletPromoteTest(unittest.TestCase):
    def test_promotes_holder_without_hardcoded_role(self) -> None:
        body = function_body("BOTC_ScarletPromote")
        self.assertIn("BOTC_PromoteTo(sw)", body)
        # 红唇女郎的接刀逻辑里不能出现写死的 21（小恶魔）或其它角色字面量。
        self.assertNotRegex(body, r"\b21\b")

    def test_identity_change_message_accepts_custom_role(self) -> None:
        guard = first_role_guard(function_body("BOTC_ChangeRoleMsg"))
        self.assertIn("1000", guard)
        self.assertIn("1199", guard)


class DemonKindRecordTest(unittest.TestCase):
    """死亡记录点都要能记下自定义恶魔。"""

    def test_death_paths_record_custom_demon(self) -> None:
        for name in (
            "BOTC_MarkDeadPlainCore",
            "BOTC_MarkDeathRowTokCore",
            "BOTC_DemonGoneCheck",
        ):
            with self.subTest(function=name):
                body = function_body(name)
                self.assertIn("g_demonKind = ", body)
                self.assertRegex(body, r"1000")
                self.assertRegex(body, r"1199")

    def test_second_game_resets_to_default_imp(self) -> None:
        body = function_body("BOTC_GrimInitData")
        self.assertRegex(body, r"g_demonKind = 21\s*;")


class CustomRoleScopeTest(unittest.TestCase):
    """其它通用角色入口不能把自定义角色挡在外面。"""

    def test_general_entry_points_accept_custom_roles(self) -> None:
        for name in (
            "BOTC_RoleHtml",
            "BOTC_RoleEffInPlay",
            "BOTC_RoleCogSeenInPlay",
            "BOTC_CanWakeAt",
            "BOTC_NoFirstOf",
            "BOTC_NoOtherOf",
        ):
            with self.subTest(function=name):
                guard = first_role_guard(function_body(name))
                self.assertIn("1000", guard)
                self.assertIn("1199", guard)

    def test_role_html_no_longer_truncates_custom_roles(self) -> None:
        guard = first_role_guard(function_body("BOTC_RoleHtml"))
        self.assertNotIn("> 173", guard)

    def test_custom_storm_protected_role_survives_bank_round_trip(self) -> None:
        # 暴风捕手保护对象存进 Bank 后必须能读回 1000..1199，否则自定义保护角色一换局就丢。
        body = function_body("BOTC_CustomBankApply")
        match = re.search(
            r'BankValueGetAsInt\(bk, sec, "storm"\);.*?if \(([^\n]*?)\) \{', body, re.S
        )
        if match is None:
            self.fail("找不到 storm 键的读取守卫")
        self.assertIn("1199", match.group(1))


if __name__ == "__main__":
    unittest.main()
