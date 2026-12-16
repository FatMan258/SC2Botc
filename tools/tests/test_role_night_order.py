from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL_ROOT))

from role_workflow import (  # noqa: E402
    _assignment,
    _assignments,
    audit_spec,
    check_night_order_tables,
)


SCRIPT_TEXT = """int[1200] g_noAllFirst;
int[1200] g_noAllOther;
string[10] g_roleName;
int[10] g_roleTeam;
int[10] g_roleAlign;

void BOTC_GrimInitData () {
    for (i = 0; i <= 172; i += 1) {
        g_noAllFirst[i] = 0;
        g_noAllOther[i] = 0;
    }
    g_roleName[0] = "甲";
    g_roleTeam[0] = 0;
    g_roleAlign[0] = 0;
    g_noAllFirst[0] = 53;
    g_noAllOther[0] = 94;
}

void BOTC_SpecialSync () {
    g_noAllOther[0] = 8;
}
"""

DUP_TEXT = """string[10] g_roleName;

void BOTC_GrimInitData () {
    g_roleName[0] = "甲";
    g_noAllFirst[0] = 50;
    g_noAllFirst[0] = 53;
    g_noAllOther[0] = 96;
}

void BOTC_SpecialSync () {
    g_noAllOther[0] = 94;
}
"""


def make_spec(**overrides: object) -> dict:
    spec = {
        "schema_version": 2,
        "index": 0,
        "name": "甲",
        "team": "townsfolk",
        "alignment": "good",
        "action": "passive",
        "target_count": 0,
        "first_night_order": 50,
        "other_night_order": 96,
        "night_order": {},
        "tokens": [],
        "boards": [],
        "implementation": {},
        "detail_page": False,
    }
    spec.update(overrides)
    return spec


class AssignmentTest(unittest.TestCase):
    def test_assignment_takes_last_value(self) -> None:
        # 运行期改写也算「最后一次赋值」：夜序表审计只看初始化函数，见 NightOrderTableTest
        self.assertEqual(_assignment(SCRIPT_TEXT, "g_noAllOther", 0), "8")
        self.assertEqual(
            _assignments(SCRIPT_TEXT, "g_noAllOther", 0), ["94", "8"]
        )
        self.assertEqual(
            _assignments(DUP_TEXT, "g_noAllFirst", 0), ["50", "53"]
        )
        self.assertEqual(_assignment(DUP_TEXT, "g_noAllFirst", 0), "53")

    def test_assignment_missing_returns_none(self) -> None:
        self.assertIsNone(_assignment(SCRIPT_TEXT, "g_noAllFirst", 7))
        self.assertEqual(_assignments(SCRIPT_TEXT, "g_noAllFirst", 7), [])


class NightOrderTableTest(unittest.TestCase):
    def test_single_table_passes(self) -> None:
        errors, warnings = check_night_order_tables(SCRIPT_TEXT)
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])

    def test_duplicate_in_init_is_error(self) -> None:
        errors, _ = check_night_order_tables(DUP_TEXT)
        self.assertEqual(len(errors), 1)
        self.assertIn("g_noAllFirst[0]", errors[0])
        self.assertIn("只能有一份", errors[0])

    def test_runtime_rewrite_is_not_error(self) -> None:
        # 小怪宝 / 利维坦在运行期改写夜序表属于设计内行为，不应判成重复表。
        errors, _ = check_night_order_tables(SCRIPT_TEXT)
        self.assertEqual(errors, [])

    def test_missing_init_function_warns(self) -> None:
        errors, warnings = check_night_order_tables('string s = "x";')
        self.assertEqual(errors, [])
        self.assertEqual(len(warnings), 1)

    def test_duplicate_position_in_table_is_error(self) -> None:
        # 两个角色排在同一位次时，谁先醒取决于扫描顺序，视图与实际唤醒会对不上。
        script = (
            "void BOTC_GrimInitData () {\n"
            "    g_noAllFirst[0] = 50;\n"
            "    g_noAllFirst[18] = 50;\n"
            "    g_noAllOther[0] = 94;\n"
            "}\n"
        )
        errors, _ = check_night_order_tables(script)
        self.assertEqual(len(errors), 1)
        self.assertIn("位次 50 被多个角色占用", errors[0])
        self.assertIn("索引 0、18", errors[0])

    def test_zero_position_is_not_a_duplicate(self) -> None:
        script = (
            "void BOTC_GrimInitData () {\n"
            "    g_noAllFirst[0] = 0;\n"
            "    g_noAllFirst[18] = 0;\n"
            "}\n"
        )
        errors, _ = check_night_order_tables(script)
        self.assertEqual(errors, [])


class AuditNightOrderTest(unittest.TestCase):
    def _run(self, script: str, spec: dict) -> tuple[list[str], list[str]]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script_path = root / "BOTC.galaxy"
            spec_path = root / "role_000_x.json"
            script_path.write_text(script, encoding="utf-8")
            spec_path.write_text(
                json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            return audit_spec(spec_path, script_path, None)

    def test_effective_value_accepted(self) -> None:
        spec = make_spec(first_night_order=53, other_night_order=94)
        errors, _ = self._run(SCRIPT_TEXT, spec)
        self.assertEqual([e for e in errors if "g_noAll" in e], [])

    def test_stale_value_reports_effective_mismatch(self) -> None:
        errors, _ = self._run(SCRIPT_TEXT, make_spec())
        joined = "\n".join(errors)
        self.assertIn("g_noAllFirst[0] 应为 50（运行时生效值），实际为 53", joined)
        self.assertIn("g_noAllOther[0] 应为 96（运行时生效值），实际为 94", joined)

    def test_night_order_detail_must_match_plain_field(self) -> None:
        spec = make_spec(
            first_night_order=53,
            other_night_order=94,
            night_order={"first": 50, "other": 94},
        )
        errors, _ = self._run(SCRIPT_TEXT, spec)
        self.assertTrue(
            any("night_order.first=50" in error for error in errors), errors
        )

    def test_detail_without_plain_field_is_error(self) -> None:
        spec = make_spec(
            first_night_order=None,
            other_night_order=94,
            night_order={"first": 53},
        )
        errors, _ = self._run(SCRIPT_TEXT, spec)
        self.assertTrue(
            any("first_night_order 为空" in error for error in errors), errors
        )

    def test_script_value_without_spec_declaration_is_error(self) -> None:
        spec = make_spec(first_night_order=None, other_night_order=None)
        errors, _ = self._run(SCRIPT_TEXT, spec)
        self.assertTrue(
            any("规格没有声明夜序" in error for error in errors), errors
        )


SCALAR_TEXT = """int[10] g_roleTargets;
int[10] g_roleAct;
string[10] g_roleName;
int[10] g_roleTeam;
int[10] g_roleAlign;

void BOTC_GrimInitData () {
    g_roleName[0] = "甲";
    g_roleTeam[0] = 0;
    g_roleAlign[0] = 0;
    g_roleTargets[0] = 2;
    g_roleTargets[0] = 1;
    g_roleAct[0] = 0;
}

void BOTC_RuntimeSync () {
    g_roleTargets[0] = 3;
}
"""

SCALAR_CLEAN_TEXT = """int[10] g_roleTargets;
int[10] g_roleAct;
string[10] g_roleName;
int[10] g_roleTeam;
int[10] g_roleAlign;

void BOTC_GrimInitData () {
    g_roleName[0] = "甲";
    g_roleTeam[0] = 0;
    g_roleAlign[0] = 0;
    g_roleTargets[0] = 1;
    g_roleAct[0] = 0;
}

void BOTC_RuntimeSync () {
    g_roleTargets[0] = 3;
}
"""


class AuditScalarTest(unittest.TestCase):
    """角色标量只读 BOTC_GrimInitData()，取末值；运行期改写既不比对也不报重复。"""

    def _run(self, script: str, spec: dict) -> tuple[list[str], list[str]]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script_path = root / "BOTC.galaxy"
            spec_path = root / "role_000_x.json"
            script_path.write_text(script, encoding="utf-8")
            spec_path.write_text(
                json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            return audit_spec(spec_path, script_path, None)

    def test_runtime_rewrite_is_ignored(self) -> None:
        spec = make_spec(
            target_count=1, first_night_order=None, other_night_order=None
        )
        errors, warnings = self._run(SCALAR_CLEAN_TEXT, spec)
        self.assertEqual([e for e in errors if "g_roleTargets" in e], [])
        self.assertEqual([w for w in warnings if "g_roleTargets" in w], [])

    def test_init_duplicate_takes_last_value(self) -> None:
        spec = make_spec(
            target_count=1, first_night_order=None, other_night_order=None
        )
        errors, warnings = self._run(SCALAR_TEXT, spec)
        self.assertEqual([e for e in errors if "g_roleTargets" in e], [])
        self.assertTrue(
            any("已被覆盖" in w or "最后一次 1" in w for w in warnings), warnings
        )

    def test_init_dead_value_is_reported(self) -> None:
        spec = make_spec(
            target_count=2, first_night_order=None, other_night_order=None
        )
        errors, _ = self._run(SCALAR_TEXT, spec)
        self.assertTrue(
            any("g_roleTargets[0] 应为 2" in error for error in errors), errors
        )

    def test_table_outside_init_still_checked(self) -> None:
        # g_roleKey 这类表不在 BOTC_GrimInitData() 里登记，不能因此被判成「缺少赋值」。
        script = SCALAR_CLEAN_TEXT + """
void BOTC_RoleKeyInit () {
    g_roleKey[0] = "疯狂";
}
"""
        spec = make_spec(
            target_count=1,
            first_night_order=None,
            other_night_order=None,
            role_keywords="疯狂",
        )
        errors, _ = self._run(script, spec)
        self.assertEqual([e for e in errors if "g_roleKey" in e], [])


if __name__ == "__main__":
    unittest.main()