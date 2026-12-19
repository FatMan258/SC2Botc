from __future__ import annotations

import argparse
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import unquote


TOOL_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = TOOL_ROOT.parent

REQUIRED_DOCS = (
    "docs/agents/workflow.md",
    "docs/agents/architecture.md",
    "docs/agents/roles.md",
    "docs/agents/ui-and-sessions.md",
    "docs/agents/game-flow.md",
    "docs/agents/regression.md",
    "docs/agents/function-navigation.md",
)

REQUIRED_SKILLS = (
    "botc-core-state",
    "botc-role-change",
    "botc-night-death",
    "botc-ui-chat",
    "botc-board-deal",
    "botc-build-release",
)

REQUIRED_REVIEW_AGENTS = (
    "botc-role-reviewer.agent.md",
    "botc-state-reviewer.agent.md",
    "botc-ui-reviewer.agent.md",
)

SUPPORTED_COMMANDS = (
    "doctor",
    "selftest",
    "inspect",
    "check",
    "build",
    "test",
    "role",
    "design",
    "icons",
    "index",
    "agents",
)

NON_FUNCTION_SYMBOLS = {
    "BOTC_CustomLogic",
    "BOTC_UI_MOD",
}

_FUNCTION_START = re.compile(
    r"^\s*(?:static\s+)?([A-Za-z_]\w*)(?:\s*\[[^\]]*\])?\s+"
    r"([A-Za-z_]\w*)\s*\((.*)$"
)
_NON_FUNCTION_RETURN_TYPES = {
    "return",
    "if",
    "while",
    "for",
    "foreach",
    "switch",
    "catch",
    "else",
    "do",
}
_FUNCTION_REFERENCE = re.compile(
    r"(?<![A-Za-z0-9_])(BOTC_[A-Za-z0-9_]+)\s*\("
)
_BOTC_SYMBOL = re.compile(r"(?<![A-Za-z0-9_])(BOTC_[A-Za-z0-9_]+)")
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_MARKDOWN_LINK = re.compile(
    r"(?<!!)\[[^\]]*\]\(\s*(<[^>]*>|[^\s)]+)"
    r"(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)"
)
_BOTC_CMD = re.compile(
    r"(?i)(?:\.[\\/])?tools[\\/]botc\.cmd\s+([A-Za-z][A-Za-z0-9_-]*)"
)
_BOTC_PY_CMD = re.compile(
    r"(?i)(?:py(?:\s+-3)?|python(?:3)?)\s+"
    r"(?:\.[\\/])?tools[\\/]botc\.py\s+([A-Za-z][A-Za-z0-9_-]*)"
)
_FRONTMATTER_KEY = re.compile(r"^([A-Za-z0-9_-]+):\s*(.*)$")
_EXTERNAL_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_INLINE_SECTION_TITLE = re.compile(
    r"^//\s*[-=*_]{3,}\s*(.+?)\s*[-=*_]{3,}\s*$"
)


@dataclass(frozen=True)
class FunctionDefinition:
    name: str
    line: int
    section: str


@dataclass
class GalaxySymbols:
    definitions: list[FunctionDefinition]
    declarations: set[str] = field(default_factory=set)

    @property
    def known_names(self) -> set[str]:
        return {item.name for item in self.definitions} | self.declarations


@dataclass
class CheckResult:
    name: str
    detail: str = ""
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class LintReport:
    checks: list[CheckResult] = field(default_factory=list)

    @property
    def errors(self) -> list[str]:
        return [error for check in self.checks for error in check.errors]

    @property
    def warnings(self) -> list[str]:
        return [warning for check in self.checks for warning in check.warnings]

    def add(self, name: str) -> CheckResult:
        result = CheckResult(name=name)
        self.checks.append(result)
        return result


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig", errors="replace")


def _strip_line_comment(line: str) -> str:
    marker = line.find("//")
    if marker >= 0:
        return line[:marker]
    return line


def _is_section_rule(line: str) -> bool:
    if not line.startswith("//"):
        return False
    body = line[2:].strip()
    return (
        len(body) >= 8
        and body[0] in "-=*_"
        and all(char == body[0] for char in body)
    )


def _clean_title_text(title: str) -> str:
    bracket = re.match(r"^【([^】]+)】", title)
    if bracket:
        title = bracket.group(1).strip()
    else:
        title = title.replace("**", "").strip()
        title = re.sub(r"\s*[（(]用户[^）)]*[）)]\s*$", "", title)
    title = re.sub(r"\s+", " ", title)
    if len(title) > 80:
        title = title[:79].rstrip() + "…"
    return title or "未分区"


def _clean_section_title(line: str) -> str:
    return _clean_title_text(line[2:].strip())


def _section_events(lines: list[str]) -> list[tuple[int, str]]:
    events: list[tuple[int, str]] = []
    for line_index, line in enumerate(lines):
        inline = _INLINE_SECTION_TITLE.match(line)
        if inline:
            title = _clean_title_text(inline.group(1))
            if title.strip("-=*_ "):
                events.append((line_index + 1, title))

    index = 0
    total = len(lines)

    while index < total:
        if not lines[index].startswith("//"):
            index += 1
            continue

        block_start = index
        while index < total and lines[index].startswith("//"):
            index += 1
        block_end = index
        rules = [
            position
            for position in range(block_start, block_end)
            if _is_section_rule(lines[position])
        ]
        if not rules:
            continue

        for rule_index, position in enumerate(rules):
            next_rule = (
                rules[rule_index + 1]
                if rule_index + 1 < len(rules)
                else None
            )
            if next_rule is not None:
                content = [
                    lines[candidate]
                    for candidate in range(position + 1, next_rule)
                    if lines[candidate][2:].strip()
                ]
                if content:
                    events.append(
                        (position + 1, _clean_section_title(content[0]))
                    )
            elif len(rules) == 1:
                before = [
                    lines[candidate]
                    for candidate in range(block_start, position)
                    if lines[candidate][2:].strip()
                ]
                after = [
                    lines[candidate]
                    for candidate in range(position + 1, block_end)
                    if lines[candidate][2:].strip()
                ]
                if after:
                    events.append(
                        (position + 1, _clean_section_title(after[0]))
                    )
                elif before:
                    events.append(
                        (position + 1, _clean_section_title(before[-1]))
                    )

    events.sort(key=lambda item: item[0])
    return events


def _signature_kind(
    lines: list[str], line_index: int, initial_rest: str
) -> Optional[str]:
    joined = initial_rest
    for offset in range(16):
        code = _strip_line_comment(joined)
        match = re.search(r"\)\s*([{;])", code, flags=re.DOTALL)
        if match:
            return "definition" if match.group(1) == "{" else "declaration"
        next_index = line_index + offset + 1
        if next_index >= len(lines):
            break
        joined += "\n" + lines[next_index]
    return None


def parse_galaxy_text(text: str) -> GalaxySymbols:
    lines = text.splitlines()
    events = _section_events(lines)
    event_index = 0
    section = "未分区"
    definitions: list[FunctionDefinition] = []
    declarations: set[str] = set()

    for line_index, line in enumerate(lines):
        line_number = line_index + 1
        while event_index < len(events) and events[event_index][0] <= line_number:
            section = events[event_index][1]
            event_index += 1

        match = _FUNCTION_START.match(line)
        if not match:
            continue
        return_type, name, rest = match.groups()
        if return_type.lower() in _NON_FUNCTION_RETURN_TYPES:
            continue

        kind = _signature_kind(lines, line_index, rest)
        if kind == "definition":
            definitions.append(
                FunctionDefinition(name=name, line=line_number, section=section)
            )
        elif kind == "declaration":
            declarations.add(name)

    return GalaxySymbols(definitions=definitions, declarations=declarations)


def parse_galaxy_script(path: Path) -> GalaxySymbols:
    return parse_galaxy_text(_read_text(path))


def _display_source(path: Path) -> str:
    try:
        return path.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except (OSError, ValueError):
        return path.name


def build_index_markdown(
    definitions: Iterable[FunctionDefinition], source: str
) -> str:
    items = list(definitions)
    sections: dict[str, list[FunctionDefinition]] = {}
    for item in items:
        sections.setdefault(item.section, []).append(item)

    lines = [
        "# BOTC 函数索引",
        "",
        "<!-- 由 tools/botc.py index 生成；请勿手工编辑。 -->",
        "> 本文件只收录函数定义，不收录前置声明和调用点。",
        f"> 来源：`{source}`；函数定义总数：{len(items)}。",
        "",
    ]

    if not items:
        lines.extend(["未找到函数定义。", ""])
        return "\n".join(lines)

    for section, section_items in sections.items():
        safe_section = section.replace("|", "\\|")
        lines.extend(
            [
                f"## {safe_section}",
                "",
                "| 行号 | 函数 |",
                "| ---: | --- |",
            ]
        )
        for item in section_items:
            lines.append(f"| {item.line} | `{item.name}` |")
        lines.append("")

    return "\n".join(lines)


def write_code_index(script_path: Path, out_path: Path) -> int:
    symbols = parse_galaxy_script(script_path)
    content = build_index_markdown(symbols.definitions, _display_source(script_path))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(content, encoding="utf-8", newline="\n")
    return len(symbols.definitions)


def index_main(
    argv: Optional[list[str]] = None,
    *,
    default_script: Optional[Path] = None,
    default_out: Optional[Path] = None,
) -> int:
    if default_script is None:
        default_script = PROJECT_ROOT / "scripts" / "BOTC.galaxy"
    if default_out is None:
        default_out = PROJECT_ROOT / "work" / "code_index.md"

    parser = argparse.ArgumentParser(
        prog="botc.py index", description="生成 Galaxy 函数定义索引"
    )
    parser.add_argument("--script", type=Path, default=default_script)
    parser.add_argument("--out", type=Path, default=default_out)
    args = parser.parse_args(argv)

    count = write_code_index(args.script, args.out)
    print(f"索引已生成: {args.out}")
    print(f"函数定义: {count}")
    return 0


def parse_frontmatter(text: str) -> dict[str, str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}

    end_index = None
    for index in range(1, len(lines)):
        if lines[index].strip() in {"---", "..."}:
            end_index = index
            break
    if end_index is None:
        return {}

    values: dict[str, str] = {}
    styles: dict[str, str] = {}
    current_key: Optional[str] = None

    for line in lines[1:end_index]:
        if not line.strip():
            continue
        if line[:1].isspace():
            if current_key and styles.get(current_key) in {
                ">",
                ">-",
                ">+",
                "|",
                "|-",
                "|+",
            }:
                values[current_key] = (
                    values[current_key] + " " + line.strip()
                ).strip()
            continue

        match = _FRONTMATTER_KEY.match(line)
        if not match:
            current_key = None
            continue
        key, raw_value = match.groups()
        current_key = key
        if raw_value in {">", ">-", ">+", "|", "|-", "|+"}:
            values[key] = ""
            styles[key] = raw_value
        else:
            if len(raw_value) >= 2 and raw_value[0] == raw_value[-1] and raw_value[0] in {'"', "'"}:
                raw_value = raw_value[1:-1]
            values[key] = raw_value.strip()
            styles[key] = ""

    return values


def _relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return str(path)


def _lint_document_paths(root: Path) -> list[Path]:
    docs_dir = root / "docs" / "agents"
    paths = [root / "AGENTS.md"]
    paths.extend(root / item for item in REQUIRED_DOCS)
    if docs_dir.is_dir():
        paths.extend(sorted(path for path in docs_dir.rglob("*.md") if path.is_file()))
    paths.extend(root / ".agents" / "skills" / item / "SKILL.md" for item in REQUIRED_SKILLS)
    paths.extend(
        root / ".github" / "agents" / item for item in REQUIRED_REVIEW_AGENTS
    )

    unique: dict[str, Path] = {}
    for path in paths:
        unique[str(path.resolve())] = path
    return list(unique.values())


def _is_placeholder(text: str) -> bool:
    return any(marker in text for marker in ("*", "...", "…", "<", ">", "{", "}", "$"))


def _call_is_placeholder(line: str, start: int, name_end: int) -> bool:
    open_index = line.find("(", name_end)
    if open_index < 0:
        return False
    depth = 0
    close_index = len(line)
    for index in range(open_index, len(line)):
        char = line[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                close_index = index + 1
                break
    return _is_placeholder(line[start:close_index])


def _check_function_references(
    documents: list[tuple[Path, str]],
    root: Path,
    known_names: set[str],
    result: CheckResult,
) -> int:
    checked = 0
    reported_missing: set[tuple[str, int, str]] = set()

    for path, text in documents:
        is_navigation = path.name == "function-navigation.md"
        for line_number, line in enumerate(text.splitlines(), 1):
            for match in _FUNCTION_REFERENCE.finditer(line):
                name = match.group(1)
                if _call_is_placeholder(line, match.start(), match.end(1)):
                    continue
                checked += 1
                if name in known_names:
                    continue
                location = (_relative(path, root), line_number, name)
                if name not in NON_FUNCTION_SYMBOLS and location not in reported_missing:
                    reported_missing.add(location)
                    result.errors.append(
                        f"{location[0]}:{line_number} 引用了不存在的函数 {name}()"
                    )

            if not is_navigation:
                continue
            for code_match in _INLINE_CODE.finditer(line):
                code = code_match.group(1)
                if _is_placeholder(code):
                    continue
                following_text = line[code_match.end() : code_match.end() + 12]
                for match in _BOTC_SYMBOL.finditer(code):
                    name = match.group(1)
                    if name in NON_FUNCTION_SYMBOLS:
                        continue
                    following = code[match.end() : match.end() + 1]
                    if following == "." or "前缀" in following_text:
                        continue
                    checked += 1
                    if name in known_names:
                        continue
                    location = (_relative(path, root), line_number, name)
                    if location not in reported_missing:
                        reported_missing.add(location)
                        result.errors.append(
                            f"{location[0]}:{line_number} 的函数导航列出了不存在的符号 {name}"
                        )

    return checked


def _check_links(
    documents: list[tuple[Path, str]], root: Path, result: CheckResult
) -> int:
    checked = 0
    for path, text in documents:
        for line_number, line in enumerate(text.splitlines(), 1):
            for match in _MARKDOWN_LINK.finditer(line):
                raw_target = match.group(1).strip()
                if _is_placeholder(raw_target):
                    continue
                if raw_target.startswith("<") and raw_target.endswith(">"):
                    raw_target = raw_target[1:-1]
                if not raw_target or raw_target.startswith(("#", "//", "/", "\\")):
                    continue
                lower_target = raw_target.lower()
                if lower_target.startswith(("http://", "https://", "mailto:")):
                    continue
                if _EXTERNAL_SCHEME.match(raw_target):
                    continue
                if raw_target.startswith("~"):
                    continue

                target_path = raw_target.split("#", 1)[0].split("?", 1)[0]
                if not target_path:
                    continue
                target_path = unquote(target_path)
                if not target_path:
                    continue

                checked += 1
                destination = (path.parent / target_path).resolve()
                if not destination.exists():
                    result.errors.append(
                        f"{_relative(path, root)}:{line_number} 坏链接 -> "
                        f"{raw_target}（目标不存在）"
                    )
    return checked


def _check_commands(
    documents: list[tuple[Path, str]], root: Path, result: CheckResult
) -> int:
    checked = 0
    patterns = (_BOTC_CMD, _BOTC_PY_CMD)
    supported = set(SUPPORTED_COMMANDS)

    for path, text in documents:
        for line_number, line in enumerate(text.splitlines(), 1):
            for pattern in patterns:
                for match in pattern.finditer(line):
                    command = match.group(1).lower()
                    checked += 1
                    if command not in supported:
                        result.errors.append(
                            f"{_relative(path, root)}:{line_number} 使用未知的 "
                            f"botc 顶层命令 {command!r}（支持: "
                            f"{', '.join(SUPPORTED_COMMANDS)}）"
                        )
    return checked


SCRIPT_FACT_DOCS = (
    "AGENTS.md",
    "docs/agents/architecture.md",
    "docs/agents/game-flow.md",
    ".agents/skills/botc-board-deal/SKILL.md",
    ".agents/skills/botc-role-change/SKILL.md",
)

# 已失效的板子事实：只写当前值，不允许这些旧数字回流。
LEGACY_FACT_LITERALS = (
    "g_boardRole[4608]",
    "总长 4608",
    "g_boardRole[4864]",
    "总长 4864",
    "g_boardRole[76800]",
    "g_boardRole[55808]",
    "g_boardRoleOff",
    "g_boardRoleDlc",
    "112,367",
    "7,237,160",
    "1..17",
    "1..18",
    "返回 17",
    "返回 `17`",
    "返回 18",
    "返回 `18`",
    "BOTC_BoardCount",
    "西西里村",
)

# 板号不再连续：文档必须写清这三段区间。
BOARD_RULE_TEXT = "1–50 / 51–100 / 101–150"

# 角色 ID 区间（2026-12-16）：0–300 内置 / 301–500 玩家自定义 / 501–1000 原创 DLC。
ROLE_RULE_LITERALS = ("0–300", "301–500", "501–1000")
ROLE_RULE_DOCS = ("AGENTS.md", "docs/agents/role-index.md")


def script_board_facts(script_text: str) -> tuple[int, int]:
    """返回 (最大板号, g_boardRole 声明长度)。"""
    max_match = re.search(
        r"BOTC_BoardMax\s*\(\s*\)\s*\{\s*return\s+(\d+)\s*;", script_text
    )
    size_match = re.search(r"int\s*\[\s*(\d+)\s*\]\s*g_boardRole\s*;", script_text)
    if not max_match or not size_match:
        raise ValueError("无法从脚本解析 BOTC_BoardMax() 或 g_boardRole 声明")
    return int(max_match.group(1)), int(size_match.group(1))


def check_script_facts(root: Path, result: CheckResult) -> None:
    """核对文档里写死的板子事实是否与脚本一致。"""
    texts: dict[str, str] = {}
    for relative in SCRIPT_FACT_DOCS:
        path = root / relative
        if path.is_file():
            texts[relative] = _read_text(path)
        else:
            result.errors.append(f"缺少文档: {relative}")
    if not any(
        "BOTC_BoardMax" in text or "g_boardRole" in text
        for text in texts.values()
    ):
        # 项目里没有文档声明板子事实时不强制补写。
        return

    script_path = root / "scripts" / "BOTC.galaxy"
    if not script_path.is_file():
        result.errors.append("找不到 Galaxy 脚本: scripts/BOTC.galaxy")
        return
    script_text = _read_text(script_path)
    try:
        board_count, role_slots = script_board_facts(script_text)
    except ValueError as error:
        result.errors.append(str(error))
        return

    required = {
        "AGENTS.md": (BOARD_RULE_TEXT, f"最大板号 {board_count}"),
        "docs/agents/architecture.md": (
            BOARD_RULE_TEXT,
            f"g_boardRole[{role_slots}]",
            f"最大板号 {board_count}",
        ),
        "docs/agents/game-flow.md": (BOARD_RULE_TEXT, "BOTC_BoardValid"),
        ".agents/skills/botc-board-deal/SKILL.md": (
            f"总长 {role_slots}",
            BOARD_RULE_TEXT,
            "BOTC_BoardValid",
        ),
        ".agents/skills/botc-role-change/SKILL.md": (f"总长 {role_slots}",),
    }
    for relative in SCRIPT_FACT_DOCS:
        text = texts.get(relative, "")
        if not text:
            continue
        if "BOTC_BoardMax" not in text and "g_boardRole" not in text:
            # 该文档没有声明板子事实，不强制补写。
            continue
        for needle in required.get(relative, ()):
            if needle not in text:
                result.errors.append(
                    f"{relative} 未写明当前脚本事实 {needle!r}"
                    f"（脚本为最大板 {board_count}、g_boardRole[{role_slots}]）"
                )
        for legacy in LEGACY_FACT_LITERALS:
            if legacy in text:
                result.errors.append(f"{relative} 仍包含过期事实 {legacy!r}")

    for relative in ROLE_RULE_DOCS:
        role_doc = root / relative
        if not role_doc.is_file():
            result.errors.append(f"缺少文档: {relative}")
            continue
        text = _read_text(role_doc)
        for needle in ROLE_RULE_LITERALS:
            if needle not in text:
                result.errors.append(
                    f"{relative} 未写明角色 ID 区间 {needle!r}"
                    "（内置 0–300 / 玩家自定义 301–500 / 原创 DLC 501–1000）"
                )

    agents_text = texts.get("AGENTS.md", "")
    snapshot = re.search(r"([\d,]+) 行、([\d,]+) 字节", agents_text)
    if snapshot:
        actual_lines = len(script_text.splitlines())
        actual_bytes = script_path.stat().st_size
        doc_lines = int(snapshot.group(1).replace(",", ""))
        doc_bytes = int(snapshot.group(2).replace(",", ""))
        if doc_lines != actual_lines or doc_bytes != actual_bytes:
            result.warnings.append(
                f"AGENTS.md 统计为 {doc_lines:,} 行、{doc_bytes:,} 字节，"
                f"当前脚本为 {actual_lines:,} 行、{actual_bytes:,} 字节；需要时重新统计"
            )
    else:
        result.warnings.append("AGENTS.md 未写明主脚本行数/字节数快照")


def lint_project(root: Path) -> LintReport:
    root = root.resolve()
    report = LintReport()

    agents_result = report.add("AGENTS.md 行数")
    agents_path = root / "AGENTS.md"
    if not agents_path.is_file():
        agents_result.errors.append("AGENTS.md 不存在")
    else:
        line_count = len(_read_text(agents_path).splitlines())
        if line_count > 200:
            agents_result.errors.append(
                f"AGENTS.md 有 {line_count} 行，超过 200 行上限"
            )
        else:
            agents_result.detail = f"{line_count} 行（上限 200）"

    docs_result = report.add("必需文档")
    missing_docs = [item for item in REQUIRED_DOCS if not (root / item).is_file()]
    for item in missing_docs:
        docs_result.errors.append(f"缺少必需文档: {item}")
    if not missing_docs:
        docs_result.detail = f"{len(REQUIRED_DOCS)} 个文件齐全"

    skills_result = report.add("必需项目技能")
    for skill_name in REQUIRED_SKILLS:
        relative = f".agents/skills/{skill_name}/SKILL.md"
        path = root / relative
        if not path.is_file():
            skills_result.errors.append(f"缺少必需技能: {relative}")
            continue
        text = _read_text(path)
        line_count = len(text.splitlines())
        if not 100 <= line_count <= 200:
            skills_result.errors.append(
                f"{relative} 有 {line_count} 行，要求 100..200 行"
            )
        frontmatter = parse_frontmatter(text)
        if not frontmatter:
            skills_result.errors.append(f"{relative} 缺少有效 frontmatter")
        else:
            actual_name = frontmatter.get("name", "")
            if actual_name != skill_name:
                skills_result.errors.append(
                    f"{relative} frontmatter name 为 {actual_name!r}，"
                    f"应为 {skill_name!r}"
                )
            if not frontmatter.get("description", "").strip():
                skills_result.errors.append(
                    f"{relative} frontmatter description 为空"
                )
    if not skills_result.errors:
        skills_result.detail = "6 个技能齐全，行数与 frontmatter 均有效"

    agents_review_result = report.add("必需审查 agent")
    for filename in REQUIRED_REVIEW_AGENTS:
        relative = f".github/agents/{filename}"
        path = root / relative
        if not path.is_file():
            agents_review_result.errors.append(f"缺少必需审查 agent: {relative}")
            continue
        frontmatter = parse_frontmatter(_read_text(path))
        if not frontmatter:
            agents_review_result.errors.append(
                f"{relative} 缺少有效 frontmatter"
            )
            continue
        if not frontmatter.get("name", "").strip():
            agents_review_result.errors.append(
                f"{relative} frontmatter 缺少 name"
            )
        if not frontmatter.get("description", "").strip():
            agents_review_result.errors.append(
                f"{relative} frontmatter 缺少 description"
            )
    if not agents_review_result.errors:
        agents_review_result.detail = "3 个审查 agent 齐全，frontmatter 有效"

    documents: list[tuple[Path, str]] = []
    for path in _lint_document_paths(root):
        if path.is_file():
            documents.append((path, _read_text(path)))

    links_result = report.add("Markdown 相对链接")
    link_count = _check_links(documents, root, links_result)
    if not links_result.errors:
        links_result.detail = f"检查 {link_count} 个相对链接"

    functions_result = report.add("显式 BOTC 函数引用")
    script_path = root / "scripts" / "BOTC.galaxy"
    if not script_path.is_file():
        functions_result.errors.append("找不到 Galaxy 脚本: scripts/BOTC.galaxy")
    else:
        symbols = parse_galaxy_script(script_path)
        reference_count = _check_function_references(
            documents, root, symbols.known_names, functions_result
        )
        if not functions_result.errors:
            functions_result.detail = (
                f"检查 {reference_count} 处引用；脚本含 "
                f"{len(symbols.known_names)} 个定义/声明"
            )

    commands_result = report.add("botc 命令引用")
    command_count = _check_commands(documents, root, commands_result)
    if not commands_result.errors:
        commands_result.detail = f"检查 {command_count} 处顶层命令"

    facts_result = report.add("脚本事实一致性")
    check_script_facts(root, facts_result)
    if not facts_result.errors:
        facts_result.detail = "板子编号、g_boardRole 容量与文档一致"

    return report


def agents_main(
    argv: Optional[list[str]] = None, *, default_root: Optional[Path] = None
) -> int:
    if default_root is None:
        default_root = PROJECT_ROOT

    parser = argparse.ArgumentParser(prog="botc.py agents")
    subparsers = parser.add_subparsers(dest="agents_command", required=True)
    lint_parser = subparsers.add_parser("lint", help="检查 agent 文档门禁")
    lint_parser.add_argument("--root", type=Path, default=default_root)
    args = parser.parse_args(argv)

    if args.agents_command != "lint":
        parser.error(f"未知 agents 子命令: {args.agents_command}")

    report = lint_project(args.root)
    for check in report.checks:
        if check.errors:
            for error in check.errors:
                print(f"ERROR: {error}")
        else:
            suffix = f"：{check.detail}" if check.detail else ""
            print(f"OK: {check.name}{suffix}")
        for warning in check.warnings:
            print(f"WARN: {warning}")

    if report.errors:
        print(f"agents lint 失败：共 {len(report.errors)} 个错误")
        return 1

    print("agents lint 通过")
    return 0
