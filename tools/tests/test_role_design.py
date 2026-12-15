from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path


TOOL_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = TOOL_ROOT.parent
sys.path.insert(0, str(TOOL_ROOT))

from role_design import build_ai_prompt, compile_plan, validate_spec


class RoleDesignTests(unittest.TestCase):
    def load_example(self) -> dict:
        return json.loads(
            (PROJECT_ROOT / "roles" / "role_dsl.example.json").read_text(
                encoding="utf-8"
            )
        )

    def test_example_is_valid(self) -> None:
        errors, _ = validate_spec(self.load_example())
        self.assertEqual(errors, [])

    def test_token_requires_duration(self) -> None:
        spec = self.load_example()
        spec["effects"] = [{"kind": "set_token", "token": "测试"}]
        errors, _ = validate_spec(spec)
        self.assertTrue(any("duration" in error for error in errors))

    def test_interference_section_is_supported(self) -> None:
        spec = self.load_example()
        spec["night_order"] = {
            "section": "interference",
            "anchor_role": "投毒者",
            "relation": "after",
            "first": None,
            "other": None,
        }
        spec["timing"] = "every_night"
        errors, _ = validate_spec(spec)
        self.assertEqual(errors, [])

    def test_night_anchor_requires_relation(self) -> None:
        spec = self.load_example()
        spec["night_order"]["anchor_role"] = "共情者"
        spec["night_order"]["relation"] = None
        errors, _ = validate_spec(spec)
        self.assertTrue(any("anchor_role" in error for error in errors))

    def test_string_jinx_reports_error_instead_of_crashing(self) -> None:
        spec = self.load_example()
        spec["jinxes"] = ["疯子：示例相克说明"]
        errors, _ = validate_spec(spec)
        self.assertTrue(
            any("jinxes[1] 必须是" in error for error in errors), errors
        )

    def test_night_order_null_is_allowed(self) -> None:
        spec = self.load_example()
        spec["night_order"] = None
        errors, _ = validate_spec(spec)
        self.assertFalse([error for error in errors if "night_order" in error])

    def test_unknown_ability_category_is_error(self) -> None:
        spec = self.load_example()
        spec["ability_categories"] = ["不存在的类别"]
        errors, _ = validate_spec(spec)
        self.assertTrue(
            any("ability_categories[1]" in error for error in errors), errors
        )

    def test_known_ability_category_is_accepted(self) -> None:
        spec = self.load_example()
        spec["ability_categories"] = ["获取信息", "中毒"]
        errors, _ = validate_spec(spec)
        self.assertFalse([error for error in errors if "ability_categories" in error])

    def test_detail_page_must_be_bool(self) -> None:
        spec = self.load_example()
        spec["detail_page"] = "no"
        errors, _ = validate_spec(spec)
        self.assertTrue(any("detail_page" in error for error in errors), errors)

    def test_script_field_must_be_string_array(self) -> None:
        spec = self.load_example()
        spec["script"] = "暗流涌动"
        errors, _ = validate_spec(spec)
        self.assertTrue(any("script 必须是" in error for error in errors), errors)

    def test_plan_contains_integration_points(self) -> None:
        plan = compile_plan(self.load_example())
        self.assertIn("BOTC_SkillOpen", plan)
        self.assertIn("BOTC_TargetIsLiving", plan)
        self.assertIn("g_roleName[999]", plan)

    def test_prompt_requires_json_only(self) -> None:
        prompt = build_ai_prompt("每个白天，你得知一条信息。")
        self.assertIn("只输出一个 JSON", prompt)
        self.assertIn("schema_version=2", prompt)
        self.assertIn("role_change/interference", prompt)
        self.assertIn("anchor_role", prompt)


if __name__ == "__main__":
    unittest.main()
