from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path


TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL_ROOT))

from agent_docs import (  # noqa: E402
    BOARD_RULE_TEXT,
    REQUIRED_DOCS,
    REQUIRED_REVIEW_AGENTS,
    REQUIRED_SKILLS,
    CheckResult,
    agents_main,
    build_index_markdown,
    check_script_facts,
    index_main,
    lint_project,
    parse_galaxy_text,
    script_board_facts,
    write_code_index,
)


SCRIPT_TEXT = """//----------------
// 核心
//----------------

void BOTC_Alpha(void) {
}
int BOTC_Beta(int value);
//----------------
// 界面
//----------------
int BOTC_Gamma(void) {
    return BOTC_ReturnOnly();
}
"""


class AgentDocsTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def write(self, relative: str, text: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def make_skill(self, name: str, lines: int = 100) -> str:
        content = [
            "---",
            f"name: {name}",
            f"description: {name} test skill",
            "---",
            f"# {name}",
        ]
        while len(content) < lines:
            content.append("")
        return "\n".join(content[:lines]) + "\n"

    def make_valid_project(self) -> None:
        self.write("scripts/BOTC.galaxy", SCRIPT_TEXT)
        self.write(
            "AGENTS.md",
            """# AGENTS

使用 `tools/botc.cmd index` 生成索引，或运行 `python tools/botc.py agents lint`。
函数示例：`BOTC_Alpha()`，前置声明示例：`BOTC_Beta()`。
[工作流](docs/agents/workflow.md)

[外部](https://example.com/missing) · [锚点](#section) · [邮件](mailto:test@example.com)
[占位](<PATH>)
""",
        )
        for index, doc in enumerate(REQUIRED_DOCS):
            title = Path(doc).stem
            body = f"# {title}\n\n文档 {index}。\n"
            if title == "workflow":
                body += "[架构](architecture.md)\n"
            if title == "function-navigation":
                body += "\n- `BOTC_Alpha`\n- `BOTC_Beta`\n"
                body += "- `BOTC_CustomLogic`\n- `BOTC_UI_MOD`\n"
            self.write(doc, body)

        for skill_name in REQUIRED_SKILLS:
            self.write(
                f".agents/skills/{skill_name}/SKILL.md",
                self.make_skill(skill_name),
            )

        for filename in REQUIRED_REVIEW_AGENTS:
            agent_name = filename.removesuffix(".agent.md")
            self.write(
                f".github/agents/{filename}",
                f"""---
name: {agent_name}
description: {agent_name} reviewer
---

# {agent_name}
""",
            )

    def category_errors(self, report, category: str) -> list[str]:
        return [
            error
            for check in report.checks
            if check.name == category
            for error in check.errors
        ]

    def test_script_board_facts_are_parsed(self) -> None:
        script = (
            "int BOTC_BoardMax () {\n    return 299;\n}\n"
            "int[76800] g_boardRole;\n"
        )
        self.assertEqual(script_board_facts(script), (299, 76800))

    def test_fact_check_flags_stale_board_numbers(self) -> None:
        self.make_valid_project()
        self.write(
            "scripts/BOTC.galaxy",
            "int BOTC_BoardMax () {\n    return 299;\n}\n"
            "int[76800] g_boardRole;\n",
        )
        self.write(
            "AGENTS.md",
            "# AGENTS\n\n- 板号已有 `1..18`；`g_boardRole` 按板号索引；最大板号 299。\n",
        )
        result = CheckResult(name="脚本事实")
        check_script_facts(self.root, result)
        self.assertTrue(
            any(BOARD_RULE_TEXT in error for error in result.errors), result.errors
        )
        self.assertTrue(
            any("过期事实" in error for error in result.errors), result.errors
        )

    def test_fact_check_accepts_current_board_numbers(self) -> None:
        self.make_valid_project()
        self.write(
            "scripts/BOTC.galaxy",
            "int BOTC_BoardMax () {\n    return 299;\n}\n"
            "int[76800] g_boardRole;\n",
        )
        self.write(
            "AGENTS.md",
            "# AGENTS\n\n- 板号规则 `1–17 / 100–199 / 200–299`；最大板号 299。\n",
        )
        result = CheckResult(name="脚本事实")
        check_script_facts(self.root, result)
        self.assertEqual(result.errors, [])

    def test_index_uses_definition_lines_and_sections(self) -> None:
        symbols = parse_galaxy_text(SCRIPT_TEXT)

        self.assertEqual(
            [(item.name, item.line, item.section) for item in symbols.definitions],
            [
                ("BOTC_Alpha", 5, "核心"),
                ("BOTC_Gamma", 11, "界面"),
            ],
        )
        self.assertIn("BOTC_Beta", symbols.known_names)
        self.assertNotIn("BOTC_ReturnOnly", symbols.known_names)

        markdown = build_index_markdown(symbols.definitions, "scripts/BOTC.galaxy")
        self.assertIn("函数定义总数：2", markdown)
        self.assertIn("## 核心", markdown)
        self.assertIn("## 界面", markdown)
        self.assertIn("| 5 | `BOTC_Alpha` |", markdown)
        self.assertIn("| 11 | `BOTC_Gamma` |", markdown)
        self.assertNotIn("BOTC_Beta", markdown)
        self.assertNotIn("生成时间", markdown)

    def test_index_supports_inline_banner_and_unsectioned_functions(self) -> None:
        symbols = parse_galaxy_text(
            "void BOTC_Before() {\n}\n"
            "// ---- 内联分区 ----\n"
            "void BOTC_After() {\n}\n"
        )
        self.assertEqual(
            [(item.name, item.section) for item in symbols.definitions],
            [("BOTC_Before", "未分区"), ("BOTC_After", "内联分区")],
        )

    def test_index_cli_writes_file_and_prints_count(self) -> None:
        script = self.write("custom.galaxy", SCRIPT_TEXT)
        out = self.root / "nested" / "code_index.md"
        output = io.StringIO()
        with redirect_stdout(output):
            result = index_main(
                ["--script", str(script), "--out", str(out)],
                default_script=script,
                default_out=out,
            )

        self.assertEqual(result, 0)
        self.assertTrue(out.is_file())
        self.assertIn("函数定义: 2", output.getvalue())
        self.assertIn(str(out), output.getvalue())

    def test_valid_project_passes(self) -> None:
        self.make_valid_project()
        report = lint_project(self.root)
        self.assertEqual(report.errors, [])

        output = io.StringIO()
        with redirect_stdout(output):
            exit_code = agents_main(["lint", "--root", str(self.root)])
        self.assertEqual(exit_code, 0)
        self.assertIn("agents lint 通过", output.getvalue())

    def test_agents_line_budget(self) -> None:
        self.make_valid_project()
        self.write("AGENTS.md", "\n".join(f"line {i}" for i in range(1, 202)))

        errors = self.category_errors(lint_project(self.root), "AGENTS.md 行数")
        self.assertEqual(len(errors), 1)
        self.assertIn("201", errors[0])
        self.assertIn("200", errors[0])

    def test_skill_line_budget_and_frontmatter(self) -> None:
        self.make_valid_project()
        skill_path = ".agents/skills/botc-core-state/SKILL.md"
        self.write(skill_path, self.make_skill("wrong-name", lines=99))

        report = lint_project(self.root)
        errors = self.category_errors(report, "必需项目技能")
        joined = "\n".join(errors)
        self.assertIn("99", joined)
        self.assertIn("100..200", joined)
        self.assertIn("wrong-name", joined)
        self.assertIn("botc-core-state", joined)

        self.write(
            skill_path,
            "---\nname: botc-core-state\ndescription: \"\"\n---\n"
            + "\n".join("" for _ in range(96)),
        )
        errors = self.category_errors(lint_project(self.root), "必需项目技能")
        self.assertTrue(any("description 为空" in error for error in errors))

    def test_missing_required_docs_and_agents(self) -> None:
        self.make_valid_project()
        (self.root / "docs/agents/game-flow.md").unlink()
        (self.root / ".github/agents/botc-ui-reviewer.agent.md").unlink()

        report = lint_project(self.root)
        doc_errors = self.category_errors(report, "必需文档")
        agent_errors = self.category_errors(report, "必需审查 agent")
        self.assertTrue(any("game-flow.md" in error for error in doc_errors))
        self.assertTrue(any("botc-ui-reviewer" in error for error in agent_errors))

    def test_bad_relative_link_is_reported(self) -> None:
        self.make_valid_project()
        with (self.root / "AGENTS.md").open("a", encoding="utf-8") as handle:
            handle.write("\n[缺失](docs/agents/not-there.md#x)\n")

        errors = self.category_errors(
            lint_project(self.root), "Markdown 相对链接"
        )
        self.assertEqual(len(errors), 1)
        self.assertIn("not-there.md", errors[0])
        self.assertIn("AGENTS.md", errors[0])

    def test_missing_functions_and_placeholders(self) -> None:
        self.make_valid_project()
        with (self.root / "AGENTS.md").open("a", encoding="utf-8") as handle:
            handle.write(
                "\n`BOTC_Missing()` and BOTC_OtherMissing(seat).\n"
                "`BOTC_SkipEllipsis(...)` `BOTC_SkipComparison(who < 2)` "
                "`BOTC_NightOrder*()`.\n"
            )
        nav_path = self.root / "docs/agents/function-navigation.md"
        with nav_path.open("a", encoding="utf-8") as handle:
            handle.write(
                "\n- `BOTC_NavMissing`\n"
                "- 界面前缀：`BOTC_NavPrefix` 前缀函数。\n"
            )

        report = lint_project(self.root)
        errors = self.category_errors(report, "显式 BOTC 函数引用")
        joined = "\n".join(errors)
        self.assertIn("BOTC_Missing", joined)
        self.assertIn("BOTC_OtherMissing", joined)
        self.assertIn("BOTC_NavMissing", joined)
        self.assertNotIn("BOTC_NavPrefix", joined)
        self.assertNotIn("BOTC_SkipEllipsis", joined)
        self.assertNotIn("BOTC_SkipComparison", joined)
        self.assertNotIn("BOTC_NightOrder", joined)
        self.assertNotIn("BOTC_CustomLogic", joined)
        self.assertNotIn("BOTC_UI_MOD", joined)

    def test_unknown_top_level_commands_are_reported(self) -> None:
        self.make_valid_project()
        with (self.root / "AGENTS.md").open("a", encoding="utf-8") as handle:
            handle.write(
                "\n`tools/botc.cmd deploy` and "
                "`python tools/botc.py teleport`.\n"
                "`tools/botc.cmd <cmd>` should remain a placeholder.\n"
            )

        errors = self.category_errors(lint_project(self.root), "botc 命令引用")
        joined = "\n".join(errors)
        self.assertIn("deploy", joined)
        self.assertIn("teleport", joined)
        self.assertNotIn("<cmd>", joined)

    def test_cli_failure_returns_one_and_prints_error_prefix(self) -> None:
        self.make_valid_project()
        with (self.root / "AGENTS.md").open("a", encoding="utf-8") as handle:
            handle.write("\n`BOTC_Missing()`\n")

        output = io.StringIO()
        with redirect_stdout(output):
            exit_code = agents_main(["lint", "--root", str(self.root)])

        self.assertEqual(exit_code, 1)
        self.assertIn("ERROR:", output.getvalue())
        self.assertIn("BOTC_Missing", output.getvalue())


if __name__ == "__main__":
    unittest.main()
