from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL_ROOT))

from role_workflow import (  # noqa: E402
    _board_names,
    _board_roles,
    _role_teams,
    check_role_index,
    parse_wiki_index,
    spec_paths,
)


SCRIPT_TEXT = """int BOTC_BoardCount () {
    return 2;
}

string BOTC_BoardName (int b) {
    if (b == 1) {
        // 自定义剧本
        return "剧本甲";
    }
    if (b == 2) {
        return "剧本乙";
    }
    return "未定";
}

int[768] g_boardRole;
string[10] g_roleName;
int[10] g_roleTeam;

void BOTC_RoleInit () {
    g_roleName[0] = "甲";
    g_roleName[1] = "乙";
    g_roleTeam[0] = 0;
    g_roleTeam[1] = 2;
    g_boardRole[(1 * 256) + 0] = 0;
    g_boardRole[(2 * 256) + 0] = 1;
}
"""

WIKI_TEXT = """## 状态汇总

- 脚本已定义索引：`2` 个。

## 镇民（1）

| 中文名 | 英文名 | 阵营 | 角色能力类别 | 脚本索引 | 规格 | 所属剧本或合集 | Wiki 页 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 甲 | A | 镇民 | 获取信息 | 0 | 有 | — | — |

## 爪牙（1）

| 中文名 | 英文名 | 阵营 | 角色能力类别 | 脚本索引 | 规格 | 所属剧本或合集 | Wiki 页 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 乙 | B | 爪牙 | — | 1 | 有 | — | — |

## 附录 A：板子登记

| 板号 | 剧本 | 角色数 | 其中 148–178 |
| --- | --- | --- | --- |
| 1 | 剧本甲 | 1 | — |
"""


def spec(index: int, name: str, team: str, script: list[str]) -> dict:
    return {
        "schema_version": 2,
        "index": index,
        "name": name,
        "team": team,
        "alignment": "good",
        "script": script,
    }


class RoleIndexTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "scripts").mkdir()
        (self.root / "roles").mkdir()
        self.script_path = self.root / "scripts" / "BOTC.galaxy"
        self.script_path.write_text(SCRIPT_TEXT, encoding="utf-8")
        self.wiki_path = self.root / "BOTC角色页索引.md"
        self.wiki_path.write_text(WIKI_TEXT, encoding="utf-8")
        self.write_spec("role_0_a.json", spec(0, "甲", "townsfolk", ["剧本甲"]))
        self.write_spec("role_1_b.json", spec(1, "乙", "minion", ["剧本乙"]))

    def tearDown(self) -> None:
        self.temp.cleanup()

    def write_spec(self, name: str, data: dict) -> None:
        (self.root / "roles" / name).write_text(
            json.dumps(data, ensure_ascii=False), encoding="utf-8"
        )

    def check(self):
        return check_role_index(
            self.script_path, self.root / "roles", self.wiki_path
        )

    def test_consistent_tree_has_no_errors(self) -> None:
        errors, _warnings, detail = self.check()
        self.assertEqual(errors, [])
        self.assertIn("规格 2 个", detail)

    def test_wiki_index_mismatch(self) -> None:
        self.wiki_path.write_text(
            WIKI_TEXT.replace("| 甲 | A | 镇民 | 获取信息 | 0 |", "| 甲 | A | 镇民 | 获取信息 | 1 |"),
            encoding="utf-8",
        )
        errors, _warnings, _detail = self.check()
        self.assertTrue(any("标注索引 1" in error for error in errors))

    def test_wiki_team_mismatch(self) -> None:
        self.wiki_path.write_text(
            WIKI_TEXT.replace("| 乙 | B | 爪牙 |", "| 乙 | B | 镇民 |"),
            encoding="utf-8",
        )
        errors, _warnings, _detail = self.check()
        self.assertTrue(any("阵营为 镇民" in error for error in errors))

    def test_spec_script_boards_mismatch(self) -> None:
        self.write_spec("role_1_b.json", spec(1, "乙", "minion", ["剧本甲"]))
        errors, _warnings, _detail = self.check()
        self.assertTrue(any("script 声明为" in error for error in errors))

    def test_missing_spec_marked_as_present(self) -> None:
        (self.root / "roles" / "role_1_b.json").unlink()
        errors, _warnings, _detail = self.check()
        self.assertTrue(any("规格列标注为 有" in error for error in errors))

    def test_script_role_missing_from_wiki(self) -> None:
        self.script_path.write_text(
            SCRIPT_TEXT.replace('g_roleName[1] = "乙";', 'g_roleName[1] = "乙";\n    g_roleName[2] = "丙";\n    g_roleTeam[2] = 0;'),
            encoding="utf-8",
        )
        errors, warnings, _detail = self.check()
        self.assertTrue(any("未登记到 wiki" in error for error in errors))
        self.assertTrue(any("规格" in warning for warning in warnings))

    def test_wiki_collection_requires_spec_field(self) -> None:
        self.wiki_path.write_text(
            WIKI_TEXT.replace(
                "| 甲 | A | 镇民 | 获取信息 | 0 | 有 | — | — |",
                "| 甲 | A | 镇民 | 获取信息 | 0 | 有 | 华灯初上 | — |",
            ),
            encoding="utf-8",
        )
        errors, _warnings, _detail = self.check()
        self.assertTrue(any("collection 为空" in error for error in errors))

    def test_parse_wiki_index_skips_tables_without_role_header(self) -> None:
        rows = parse_wiki_index(self.wiki_path)
        self.assertEqual([row["中文名"] for row in rows], ["甲", "乙"])

    def test_spec_paths_skips_example_files(self) -> None:
        self.write_spec("role_999.example.json", spec(999, "示例", "townsfolk", []))
        names = [path.name for path in spec_paths(self.root / "roles")]
        self.assertEqual(names, ["role_0_a.json", "role_1_b.json"])

    def test_role_teams_handles_loops(self) -> None:
        script = (
            "void F() {\n"
            "    for (i = 10; i <= 12; i += 1) {\n"
            "        g_roleTeam[i] = -1;\n"
            "    }\n"
            "    g_roleTeam[10] = 3;\n"
            "}\n"
        )
        teams = _role_teams(script)
        self.assertEqual(teams[10], 3)
        self.assertEqual(teams[11], -1)

    def test_board_names_only_reads_board_name_function(self) -> None:
        script = (
            'string BOTC_BoardName (int b) {\n'
            '    if (b == 5) {\n        return "剧本戊";\n    }\n'
            '    return "未定";\n}\n'
            'string BOTC_BoardPic (int b) {\n'
            '    if (b == 5) {\n        return "pic.dds";\n    }\n}\n'
        )
        self.assertEqual(_board_names(script), {5: "剧本戊"})

    def test_board_roles_expands_loop_filled_boards(self) -> None:
        script = (
            "void F() {\n"
            "    g_boardRoleN[1] = 2;\n"
            "    for (i = 0; i < 2; i += 1) {\n"
            "        g_boardRole[(1 * 256) + i] = i;\n"
            "    }\n"
            "    for (i = 0; i <= 1; i += 1) {\n"
            "        g_boardRole[(2 * 256) + i] = i + 22;\n"
            "    }\n"
            "    g_boardRole[(3 * 256) + 0] = 47;\n"
            "}\n"
        )
        self.assertEqual(_board_roles(script), {1: {0, 1}, 2: {22, 23}, 3: {47}})


if __name__ == "__main__":
    unittest.main()
