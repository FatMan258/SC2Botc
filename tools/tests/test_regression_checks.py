import sys
import unittest
from pathlib import Path

TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL_ROOT))

from galaxy_check import (
    find_guard_order_regression_errors,
    find_static_text_initialization_errors,
)


def guard_source(
    wake_body: str = (
        "BOTC_WakeActionPanelsClose(q);\n"
        "    g_awake[q] = false;"
    ),
    custom_body: str = "if (BOTC_CustomRoleVisible(r)) { return; }",
) -> str:
    return f"""
void BOTC_WakeApply (int q) {{
    {wake_body}
}}

void BOTC_WinRestart () {{
    BOTC_ClearLeftSeats();
    BOTC_GameStartCancel();
}}

void BOTC_CustomSyncBoardRoles () {{
    int r;
    {custom_body}
}}
"""


class StaticTextRegressionTests(unittest.TestCase):
    def test_rejects_string_to_text_in_static_table(self) -> None:
        source = 'void Init () {\n    g_tipLine[0] = StringToText("x");\n}'
        errors = find_static_text_initialization_errors(source)
        self.assertEqual(len(errors), 1)
        self.assertIn("g_tipLine", errors[0])
        self.assertIn("StringToText", errors[0])

    def test_allows_conversion_at_text_use_site(self) -> None:
        source = (
            'void Show () {\n'
            '    DialogSetTitle(dlg, StringToText(g_tipLine[0]));\n'
            '}'
        )
        self.assertEqual(find_static_text_initialization_errors(source), [])


class GuardOrderRegressionTests(unittest.TestCase):
    def test_current_guard_order(self) -> None:
        self.assertEqual(find_guard_order_regression_errors(guard_source()), [])

    def test_rejects_clearing_awake_before_closing_panels(self) -> None:
        source = guard_source(
            wake_body=(
                "g_awake[q] = false;\n"
                "    BOTC_WakeActionPanelsClose(q);"
            )
        )
        errors = find_guard_order_regression_errors(source)
        self.assertEqual(len(errors), 1)
        self.assertIn("关键顺序错误", errors[0])
        self.assertIn("BOTC_WakeApply", errors[0])

    def test_rejects_missing_custom_role_visibility_filter(self) -> None:
        source = guard_source(custom_body="g_boardRole[0] = r;")
        errors = find_guard_order_regression_errors(source)
        self.assertEqual(len(errors), 1)
        self.assertIn("BOTC_CustomSyncBoardRoles", errors[0])
        self.assertIn("BOTC_CustomRoleVisible", errors[0])

    def test_unrelated_source_does_not_require_project_functions(self) -> None:
        self.assertEqual(
            find_guard_order_regression_errors("void Other () {\n}\n"), []
        )


if __name__ == "__main__":
    unittest.main()
