from __future__ import annotations

import argparse
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from botc_config import SCRIPT_PATH, TOOL_ROOT, require_file


# 语法、类型和语义检查全部交给随仓库内置的 galaxy-checker（GPL-3.0，见
# tools/vendor/galaxy_checker/LICENSE）。本文件只保留编译器检查不到的项目规则：
# 文件格式、板子数组容量、TriggerCreate 回调签名和空格补齐损坏。
VENDOR_DIR = TOOL_ROOT / "vendor"
DEFAULT_GALAXY_LIBS = VENDOR_DIR / "galaxy_libs" / "98370"
GALAXY_LIBS = Path(os.environ.get("BOTC_GALAXY_LIBS", str(DEFAULT_GALAXY_LIBS)))
# 源脚本是编辑器生成的 MapScript.galaxy 的中间片段，本身不含 include。
# 检查时在最前面补一行 natives，才能解析 c_stringCase / c_stringReplaceAll 等常量。
# NativeLib 提供 libNtve_gf_* 等原生 UI 库函数的声明和定义，否则调用处全部报 unresolved_function_declaration。
NATIVES_INCLUDE = 'include "TriggerLibs/natives"\ninclude "TriggerLibs/NativeLib"'
PREAMBLE_LINES = 2

if str(VENDOR_DIR) not in sys.path:
    sys.path.insert(0, str(VENDOR_DIR))

from galaxy_checker import check_code  # noqa: E402


@dataclass
class ScanResult:
    paren_depth: int = 0
    brace_depth: int = 0
    bracket_depth: int = 0
    min_paren: int = 0
    min_brace: int = 0
    min_bracket: int = 0
    in_string: bool = False
    in_block_comment: bool = False


def scan_galaxy(text: str) -> ScanResult:
    result = ScanResult()
    in_line_comment = False
    escaped = False
    i = 0

    while i < len(text):
        char = text[i]
        following = text[i + 1] if i + 1 < len(text) else "\0"

        if in_line_comment:
            if char in "\r\n":
                in_line_comment = False
            i += 1
            continue

        if result.in_block_comment:
            if char == "*" and following == "/":
                result.in_block_comment = False
                i += 2
            else:
                i += 1
            continue

        if result.in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                result.in_string = False
            i += 1
            continue

        if char == "/" and following == "/":
            in_line_comment = True
            i += 2
            continue
        if char == "/" and following == "*":
            result.in_block_comment = True
            i += 2
            continue
        if char == '"':
            result.in_string = True
            i += 1
            continue

        if char == "(":
            result.paren_depth += 1
        elif char == ")":
            result.paren_depth -= 1
            result.min_paren = min(result.min_paren, result.paren_depth)
        elif char == "{":
            result.brace_depth += 1
        elif char == "}":
            result.brace_depth -= 1
            result.min_brace = min(result.min_brace, result.brace_depth)
        elif char == "[":
            result.bracket_depth += 1
        elif char == "]":
            result.bracket_depth -= 1
            result.min_bracket = min(result.min_bracket, result.bracket_depth)
        i += 1

    return result


RETURN_TYPES = (
    "void",
    "bool",
    "int",
    "fixed",
    "string",
    "text",
    "unit",
    "trigger",
    "point",
    "playergroup",
    "unitgroup",
    "region",
    "timer",
    "order",
    "soundlink",
    "actormsgtype",
)
FUNCTION_DEF = re.compile(
    rf"^(?:{'|'.join(RETURN_TYPES)})\s+([A-Za-z_][A-Za-z0-9_]*)\s*"
    r"\([^;{}]*\)\s*\{",
    re.MULTILINE,
)
FUNCTION_DECL = re.compile(
    rf"^(?:{'|'.join(RETURN_TYPES)})\s+([A-Za-z_][A-Za-z0-9_]*)\s*"
    r"\([^;{}]*\)\s*;",
    re.MULTILINE,
)
FUNCTION_CALL = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")
ARRAY_DECL = re.compile(
    rf"^[ \t]*(?:{'|'.join(RETURN_TYPES)})\s*"
    r"\[\s*(\d+)\s*\]\s+([A-Za-z_][A-Za-z0-9_]*)\s*;",
    re.MULTILINE,
)
ARRAY_CAPACITY_GROUPS = (
    ("g_jinxA", "g_jinxB", "g_jinxText", "g_jinxText2", "g_jinxText3"),
)
ARRAY_COUNT_CAPACITY = (
    ("g_jinxCount", "g_jinxA"),
    # 死亡类型表：加一行必须同步扩 4 个数组并改 g_deathN，否则运行时数组越界。
    ("g_deathN", "g_deathTok"),
    ("g_deathN", "g_deathKind"),
    ("g_deathN", "g_deathByDemon"),
    ("g_deathN", "g_deathImp"),
)
# 数组维度必须写在类型后：`int[14] g_vote;`。
#   反过来写成 `int g_vote[14];` 编辑器会报「数组的定义需要在类型后添加维度」，
#   整份脚本编译失败（地图里所有按钮都不会出现），所以单独查一遍。
REVERSED_ARRAY_DECL = re.compile(
    r"^[ \t]*([A-Za-z_][A-Za-z0-9_]*)\s+([A-Za-z_][A-Za-z0-9_]*)\s*"
    r"\[\s*(\d+)\s*\]\s*;",
    re.MULTILINE,
)
# 这些关键字后面跟 `名字[数字];` 是普通语句（例如 `return g_x[3];`），不是声明。
REVERSED_ARRAY_SKIP_WORDS = {
    "return",
    "if",
    "else",
    "while",
    "for",
    "do",
    "switch",
    "case",
    "break",
    "continue",
    "true",
    "false",
    "null",
    "and",
    "or",
    "not",
}


def mask_galaxy_comments_and_strings(text: str) -> str:
    chars = list(text)
    in_line_comment = False
    in_block_comment = False
    in_string = False
    escaped = False
    i = 0
    while i < len(text):
        char = text[i]
        following = text[i + 1] if i + 1 < len(text) else "\0"
        if in_line_comment:
            if char in "\r\n":
                in_line_comment = False
            else:
                chars[i] = " "
            i += 1
            continue
        if in_block_comment:
            if char == "*" and following == "/":
                chars[i] = " "
                chars[i + 1] = " "
                in_block_comment = False
                i += 2
            else:
                if char not in "\r\n":
                    chars[i] = " "
                i += 1
            continue
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            if char not in "\r\n":
                chars[i] = " "
            i += 1
            continue
        if char == "/" and following == "/":
            chars[i] = " "
            chars[i + 1] = " "
            in_line_comment = True
            i += 2
            continue
        if char == "/" and following == "*":
            chars[i] = " "
            chars[i + 1] = " "
            in_block_comment = True
            i += 2
            continue
        if char == '"':
            chars[i] = " "
            in_string = True
        i += 1
    return "".join(chars)


def matching_brace(text: str, opening: int) -> int:
    depth = 0
    for index in range(opening, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return index
    return -1


def find_forward_call_errors(
    text: str, clean: str | None = None
) -> list[str]:
    clean = mask_galaxy_comments_and_strings(text) if clean is None else clean
    definitions: dict[str, list[tuple[int, int, int]]] = {}
    declarations: dict[str, list[int]] = {}
    for match in FUNCTION_DEF.finditer(clean):
        name = match.group(1)
        opening = match.end() - 1
        closing = matching_brace(clean, opening)
        if closing >= 0:
            definitions.setdefault(name, []).append(
                (match.start(), opening, closing)
            )
    for match in FUNCTION_DECL.finditer(clean):
        declarations.setdefault(match.group(1), []).append(match.start())

    errors: list[str] = []
    reported: set[tuple[str, str]] = set()
    for caller, bodies in definitions.items():
        for _, opening, closing in bodies:
            for call in FUNCTION_CALL.finditer(clean, opening + 1, closing):
                callee = call.group(1)
                if callee not in definitions:
                    continue
                if not any(start > call.start() for start, _, _ in definitions[callee]):
                    continue
                if any(pos < call.start() for pos in declarations.get(callee, [])):
                    continue
                key = (caller, callee)
                if key in reported:
                    continue
                reported.add(key)
                line = text.count("\n", 0, call.start()) + 1
                errors.append(
                    f"{caller}() 在第 {line} 行调用了后定义函数 {callee}()，"
                    "但调用前没有前置声明"
                )
    return errors


def find_literal_array_index_errors(
    text: str, clean: str | None = None
) -> list[str]:
    clean = mask_galaxy_comments_and_strings(text) if clean is None else clean
    arrays: dict[str, int] = {
        match.group(2): int(match.group(1))
        for match in ARRAY_DECL.finditer(clean)
    }
    errors: list[str] = []
    # 单次扫描 + 表查容量：逐个数组各跑一遍正则在主脚本上要花掉几分钟。
    access = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\[\s*(-?\d+)\s*\]")
    for match in access.finditer(clean):
        capacity = arrays.get(match.group(1))
        if capacity is None:
            continue
        index = int(match.group(2))
        if 0 <= index < capacity:
            continue
        line = text.count("\n", 0, match.start()) + 1
        errors.append(
            f"{match.group(1)}[{index}] 超出数组容量 {capacity}（第 {line} 行）"
        )
    # 【板子下标】name[(N * 256) + M] / name[N * 256 + M]：2026-11-22 加第 16 张板子时漏扩数组
    access_expr = re.compile(
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\[\s*\(?\s*(\d+)\s*\*\s*256\s*\)?\s*\+\s*(\d+)\s*\]"
    )
    for match in access_expr.finditer(clean):
        capacity = arrays.get(match.group(1))
        if capacity is None:
            continue
        index = int(match.group(2)) * 256 + int(match.group(3))
        if 0 <= index < capacity:
            continue
        line = text.count("\n", 0, match.start()) + 1
        errors.append(
            f"{match.group(1)}[({match.group(2)} * 256) + {match.group(3)}] = {index} 超出数组容量 {capacity}（第 {line} 行）"
        )
    return errors


LOOP_HEADER = re.compile(
    r"for\s*\(\s*([A-Za-z_]\w*)\s*=\s*(-?\d+)\s*;\s*\1\s*(<=|<)\s*(\d+)"
    r"\s*;\s*\1\s*\+=\s*1\s*\)\s*\{"
)


def find_loop_index_array_errors(
    text: str, clean: str | None = None
) -> list[str]:
    """循环变量直接当数组下标时，循环上限超过容量 → 运行时「访问超过数组边界的元素」。"""
    clean = mask_galaxy_comments_and_strings(text) if clean is None else clean
    declarations: dict[str, list[tuple[int, int]]] = {}
    for match in ARRAY_DECL.finditer(clean):
        declarations.setdefault(match.group(2), []).append(
            (match.start(), int(match.group(1)))
        )

    def capacity_before(name: str, position: int) -> int | None:
        capacity = None
        for start, value in declarations.get(name, []):
            if start >= position:
                break
            capacity = value
        return capacity

    errors: list[str] = []
    reported: set[tuple[str, int]] = set()
    for match in LOOP_HEADER.finditer(clean):
        variable = match.group(1)
        limit = int(match.group(4))
        max_index = limit if match.group(3) == "<=" else limit - 1
        opening = match.end() - 1
        closing = matching_brace(clean, opening)
        if closing < 0:
            continue
        body = clean[opening:closing]
        line = text.count("\n", 0, match.start()) + 1
        for access in re.finditer(
            rf"\b([A-Za-z_]\w*)\s*\[\s*{re.escape(variable)}\s*\]",
            body,
        ):
            name = access.group(1)
            if name == variable:
                continue
            capacity = capacity_before(name, opening + access.start())
            if capacity is None or capacity > max_index:
                continue
            # 循环体内已有 if (变量 < k) / if (变量 <= k) 且 k 不超容量 → 访问受保护。
            guard = re.search(
                rf"if\s*\(\s*{re.escape(variable)}\s*(?:<|<=)\s*(\d+)\s*\)",
                body,
            )
            if guard is not None and int(guard.group(1)) <= capacity:
                continue
            key = (name, line)
            if key in reported:
                continue
            reported.add(key)
            errors.append(
                f"{name} 容量 {capacity}，但第 {line} 行的循环把 {variable} 取到 "
                f"{max_index}：{name}[{variable}] 会越界"
            )
    return errors


def find_non_ascii_in_code_errors(text: str) -> list[str]:
    """Galaxy 代码区（去掉字符串与 // 注释后）出现中文 = 漏写 // 的注释，编译器必报错。"""
    errors: list[str] = []
    for idx, line in enumerate(text.splitlines(), start=1):
        s = re.sub(r'"(?:[^"\\]|\\.)*"', '""', line)
        pos = s.find("//")
        if pos >= 0:
            s = s[:pos]
        if re.search(r"[^\x00-\x7f]", s):
            errors.append(f"第 {idx} 行：代码里出现中文（注释少了 //？）：{line.strip()[:80]}")
    return errors


def find_padding_corruption_errors(text: str) -> list[str]:
    """连续 20 行以上的「只有空格且很长」的行 = 文件曾被截断后用空格补齐，必须还原。"""
    errors: list[str] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        if lines[i].strip() == "" and len(lines[i]) >= 20:
            start = i
            while i < len(lines) and lines[i].strip() == "" and len(lines[i]) >= 20:
                i += 1
            if i - start >= 20:
                errors.append(f"第 {start + 1}~{i} 行整段被空格填充（{i - start} 行），疑似文件被截断")
        else:
            i += 1
    return errors


def find_called_undefined_errors(
    text: str, clean: str | None = None
) -> list[str]:
    """前置声明了、但整份脚本里找不到定义、而且还被调用 → 编译期「函数已声明但尚未定义」。"""
    clean = mask_galaxy_comments_and_strings(text) if clean is None else clean
    pattern = re.compile(
        r"(?m)^[ \t]*(?:void|bool|int|fixed|string|text|color|unit|sound|point|region|"
        r"timer|dialog|playergroup|bank|trigger)\s+([A-Za-z_]\w*)\s*\([^;{)]*\)"
    )
    decls = {m.group(1): m.start() for m in pattern.finditer(clean)}
    defs = {
        m.group(1)
        for m in re.finditer(
            r"(?m)^[ \t]*(?:void|bool|int|fixed|string|text|color|unit|sound|point|region|"
            r"timer|dialog|playergroup|bank|trigger)\s+([A-Za-z_]\w*)\s*\([^;{)]*\)\s*\{",
            clean,
        )
    }
    errors: list[str] = []
    for name in sorted(set(decls) - defs):
        calls = len(re.findall(r"\b" + re.escape(name) + r"\s*\(", clean))
        if calls > 1:
            line = clean.count("\n", 0, decls[name]) + 1
            errors.append(
                f"{name} 只声明（第 {line} 行）没有定义，但有调用；"
                "编译器会报「函数已声明但尚未定义」"
            )
    return errors


def find_reversed_array_declaration_errors(
    text: str, clean: str | None = None
) -> list[str]:
    clean = mask_galaxy_comments_and_strings(text) if clean is None else clean
    errors: list[str] = []
    for match in REVERSED_ARRAY_DECL.finditer(clean):
        type_name = match.group(1)
        var_name = match.group(2)
        capacity = match.group(3)
        if type_name in REVERSED_ARRAY_SKIP_WORDS:
            continue
        line = text.count("\n", 0, match.start()) + 1
        errors.append(
            f"第 {line} 行数组声明把维度写在变量名后：{type_name} {var_name}[{capacity}];，"
            f"应写成 {type_name}[{capacity}] {var_name};"
        )
    return errors


def find_array_capacity_errors(
    text: str, clean: str | None = None
) -> list[str]:
    clean = mask_galaxy_comments_and_strings(text) if clean is None else clean
    arrays: dict[str, int] = {
        match.group(2): int(match.group(1))
        for match in ARRAY_DECL.finditer(clean)
    }
    errors: list[str] = []
    # 【单数组 65536 上限】（用户 2026-12-16）：Galaxy 运行时按 16 位截断超过 65536 的数组，
    #   初始化清空时直接报「数组索引越界」，整个 BOTC_Init 中断、所有自定义按钮不出现。
    for pattern in (ARRAY_DECL, REVERSED_ARRAY_DECL):
        for match in pattern.finditer(clean):
            if pattern is ARRAY_DECL:
                capacity, name = int(match.group(1)), match.group(2)
            else:
                capacity, name = int(match.group(3)), match.group(2)
            if capacity >= 65536:
                line = text.count("\n", 0, match.start()) + 1
                errors.append(
                    f"{name}[{capacity}] 达到或超过 Galaxy 单数组上限 65536"
                    f"（第 {line} 行）：运行时会被截断，初始化报数组越界"
                )

    for names in ARRAY_CAPACITY_GROUPS:
        present = [(name, arrays[name]) for name in names if name in arrays]
        capacities = {capacity for _, capacity in present}
        if len(capacities) > 1:
            detail = ", ".join(f"{name}[{capacity}]" for name, capacity in present)
            errors.append(f"配套数组容量不一致：{detail}")

    for count_name, array_name in ARRAY_COUNT_CAPACITY:
        if count_name not in clean or array_name not in arrays:
            continue
        assignment = re.search(
            rf"\b{re.escape(count_name)}\s*=\s*(\d+)\s*;",
            clean,
        )
        if assignment is None:
            continue
        count = int(assignment.group(1))
        capacity = arrays[array_name]
        if count > capacity:
            line = text.count("\n", 0, assignment.start()) + 1
            errors.append(
                f"{count_name} = {count} 超出 {array_name} "
                f"容量 {capacity}（第 {line} 行）"
            )
    return errors


def find_reserved_identifier_errors(
    text: str, clean: str | None = None
) -> list[str]:
    """SC2 编译器把 actor 当保留类型：用它当变量名会报「语法错误」，但静态规则查不出来。"""
    clean = mask_galaxy_comments_and_strings(text) if clean is None else clean
    errors: list[str] = []
    pattern = re.compile(
        r"^[ \t]*(?:int|bool|string|text|fixed|unit|point|timer|trigger|region|dialog|"
        r"bank|playergroup|unitgroup|soundlink)\s+(actor)\s*[;=]",
        re.MULTILINE,
    )
    for match in pattern.finditer(clean):
        line = text.count("\n", 0, match.start()) + 1
        errors.append(f"第 {line} 行把保留字 {match.group(1)} 当变量名：SC2 编译器会报语法错误")
    return errors


def find_trigger_callback_errors(
    text: str, clean: str | None = None
) -> list[str]:
    """TriggerCreate uses a string, so normal call checks cannot verify its ABI."""
    clean = mask_galaxy_comments_and_strings(text) if clean is None else clean
    signatures = {
        match.group(2): (match.group(1), match.group(3).strip())
        for match in re.finditer(
            r"^(\w+)\s+(\w+)\s*\(([^;{}]*)\)\s*\{", clean, re.MULTILINE
        )
    }
    errors = []
    for call in re.finditer(r"\bTriggerCreate\s*\(\s*", clean):
        # Strings are masked in clean; take the literal from the original text.
        literal = re.match(r'\bTriggerCreate\s*\(\s*"(\w+)"\s*\)', text[call.start():])
        if literal is None:
            continue
        name = literal.group(1)
        if name not in signatures:
            # Included libraries may define callbacks outside this source file.
            if name.startswith("BOTC_"):
                errors.append(f"TriggerCreate 注册了未定义的回调 {name}")
            continue
        result, params = signatures[name]
        types = [param.strip().split()[0] for param in params.split(",") if param.strip()]
        if result != "bool" or types != ["bool", "bool"]:
            line = text.count("\n", 0, call.start()) + 1
            errors.append(
                f"第 {line} 行 TriggerCreate 回调 {name} 的签名为 {result} ({params})，"
                "必须为 bool (bool testConds, bool runActions)"
            )
    return errors


def describe_diagnostic(diagnostic, source: Path) -> str:
    line = max(diagnostic.line - PREAMBLE_LINES, 1)
    detail = f"（{diagnostic.detail}）" if diagnostic.detail else ""
    hint = f" | {diagnostic.hint_zh}" if diagnostic.hint_zh else ""
    return (
        f"{source.name}:{line}:{diagnostic.column} {diagnostic.code} "
        f"{diagnostic.message}{detail}{hint}"
    )


def check_compiler(text: str, source: Path) -> tuple[list[str], list[str]]:
    """调用内置 galaxy-checker 做语法、类型和语义检查。"""
    libs = GALAXY_LIBS
    if not (libs / "TriggerLibs" / "natives.galaxy").is_file():
        raise FileNotFoundError(
            f"galaxy-checker 官方库不完整：{libs}\n"
            "可用 BOTC_GALAXY_LIBS 指向完整的 Build 98370 库目录。"
        )
    result = check_code(
        NATIVES_INCLUDE + "\r\n" + text,
        filename=str(source),
        include_dirs=[str(libs)],
        allow_unknown_externs=True,
    )
    resolved = source.resolve()
    errors: list[str] = []
    warnings: list[str] = []
    for diagnostic, sink in (
        (result.errors, errors),
        (result.warnings, warnings),
    ):
        for item in diagnostic:
            owner = Path(str(item.file))
            if owner.resolve() != resolved:
                continue  # 官方库自身的告警不属于本次改动
            sink.append(describe_diagnostic(item, source))
    return errors, warnings


def group_warnings(warnings: list[str]) -> list[str]:
    """同类告警折叠成一行，避免每次构建刷屏。"""
    codes = [warning.split()[0].split(":")[-1] for warning in warnings]
    counts = Counter(codes)
    grouped: list[str] = []
    seen: set[str] = set()
    for warning, code in zip(warnings, codes):
        if code in seen:
            continue
        seen.add(code)
        extra = counts[code] - 1
        grouped.append(warning if extra <= 0 else f"{warning}（同类共 {counts[code]} 条）")
    return grouped


def find_static_text_initialization_errors(
    text: str, clean: str | None = None
) -> list[str]:
    """静态文案表不得在初始化时批量创建 text 对象。"""
    clean = mask_galaxy_comments_and_strings(text) if clean is None else clean
    assignment = re.compile(
        r"\b(g_tipLine|g_wikiLine|g_artLine)\s*\[[^\]\n]*\]\s*=\s*"
        r"StringToText\s*\("
    )
    errors: list[str] = []
    for match in assignment.finditer(clean):
        line = text.count("\n", 0, match.start()) + 1
        errors.append(
            f"第 {line} 行在 {match.group(1)} 静态文案初始化中调用 StringToText()；"
            "保留 string[]，只在传给 text 参数时转换"
        )
    return errors


# (函数, 第一个调用/赋值, 必须位于其后的调用/赋值；None 表示只要求存在)
LONG_TERM_GUARD_RULES = (
    (
        "BOTC_WakeApply",
        r"BOTC_WakeActionPanelsClose\s*\(\s*q\s*\)",
        r"g_awake\s*\[\s*q\s*\]\s*=\s*false",
    ),
    (
        "BOTC_WinRestart",
        r"BOTC_ClearLeftSeats\s*\(\s*\)",
        r"BOTC_GameStartCancel\s*\(\s*\)",
    ),
    (
        "BOTC_CustomSyncBoardRoles",
        r"BOTC_CustomRoleVisible\s*\(\s*r\s*\)",
        None,
    ),
    # 【牙噶巴卜死亡 token（133 / 槽位 158）】（2026-12-15）：token 158 的「夜间 / 白天」是这一次
    #   落账的属性，必须先算出本次大类（yrow / ykind）再判断镇长替死；顺序反了或把分类写回共享
    #   死亡类型表，白天一次击杀就会把「死亡（牙噶巴卜）」永久改成白天死因，之后的夜间死亡
    #   只剩一枚亮着的 token、不落账也不在天亮补结算。
    (
        "BOTC_SyncDeathFromTokCore",
        r"yrow\s*=\s*-1",
        r"BOTC_MayorInterceptTok\s*\(\s*q\s*,\s*t\s*\)",
    ),
    # 【镇长替死】（2026-12-15）：替死之后必须先把原目标那一格死亡 token / 死亡记账撤掉，
    #   再清镇长状态；否则被打上死亡 token 的人没死，圆桌上却一直留着这枚 token，
    #   下一次天亮还会被当成「挂着死亡标记但没登记」补公布成假死。
    (
        "BOTC_MayorVictimAt",
        r"g_mayorAskTok\s*\]\s*=\s*false",
        r"BOTC_MayorClear\s*\(\s*\)",
    ),
    # 【侍女（24）× 活尸】（2026-12-17）：活尸（赶尸人 148 / 画皮 192）是真实死亡、只对外显示存活，
    #   不可能因自身能力被唤醒。这个判断必须是函数开头的提前返回，晚于 g_wokeTonight[q]
    #   就会在「当夜被唤醒过」时把活尸算进侍女的信息。
    (
        "BOTC_MaidWokeOne",
        r"if\s*\(\s*BOTC_LiveCorpseTokOn\s*\(\s*q\s*\)\s*\)\s*\{\s*return\s+0\s*;",
        r"g_wokeTonight\s*\[\s*q\s*\]",
    ),
    # 活尸 token 有两枚：赶尸人 148 与画皮 192；漏一枚就会在另一条来源上复发。
    (
        "BOTC_LiveCorpseTokOn",
        r"BOTC_ProtectTokOn\s*\(\s*q\s*,\s*148\s*\)",
        r"BOTC_ProtectTokOn\s*\(\s*q\s*,\s*192\s*\)",
    ),
    # 侍女的答案必须两名目标都走 BOTC_MaidWokeOne，不能退回直接读 g_wokeTonight。
    (
        "BOTC_TrueNumAns",
        r"BOTC_MaidWokeOne\s*\(\s*g_skillT1\s*\[\s*seat\s*\]\s*\)",
        r"BOTC_MaidWokeOne\s*\(\s*g_skillT2\s*\[\s*seat\s*\]\s*\)",
    ),
    # 【神谕者（53）× 活尸】（2026-12-17）：BOTC_SeatDead() 对来源有效的活尸返回假，
    #   神谕者的死亡人数必须补判活尸 token；邪恶人数按真实阵营（BOTC_SeatAlign）统计。
    (
        "BOTC_TrueNumAns",
        r"!BOTC_SeatDead\s*\(\s*i\s*\)\s*&&\s*!BOTC_LiveCorpseTokOn\s*\(\s*i\s*\)",
        r"BOTC_SeatAlign\s*\(\s*i\s*\)\s*==\s*1",
    ),
)


def find_guard_order_regression_errors(
    text: str, clean: str | None = None
) -> list[str]:
    """检查少数曾造成事故、且顺序本身就是修复条件的调用。"""
    clean = mask_galaxy_comments_and_strings(text) if clean is None else clean
    wanted = {rule[0] for rule in LONG_TERM_GUARD_RULES}
    bodies: dict[str, list[tuple[int, int, int]]] = {}
    for match in FUNCTION_DEF.finditer(clean):
        name = match.group(1)
        if name not in wanted:
            continue
        opening = match.end() - 1
        closing = matching_brace(clean, opening)
        if closing >= 0:
            bodies.setdefault(name, []).append((opening, closing, match.start()))

    errors: list[str] = []
    for name, first_pattern, second_pattern in LONG_TERM_GUARD_RULES:
        first_re = re.compile(first_pattern)
        second_re = re.compile(second_pattern) if second_pattern else None
        for opening, closing, function_start in bodies.get(name, []):
            body_start = opening + 1
            body = clean[body_start:closing]
            first = first_re.search(body)
            function_line = text.count("\n", 0, function_start) + 1
            if first is None:
                errors.append(
                    f"{name}()（第 {function_line} 行）缺少长期防回归检查要求的 "
                    f"{first_pattern}"
                )
                continue
            if second_re is None:
                continue
            second = second_re.search(body)
            if second is None:
                errors.append(
                    f"{name}()（第 {function_line} 行）缺少长期防回归检查要求的 "
                    f"{second_pattern}"
                )
            elif second.start() < first.start():
                line = text.count("\n", 0, body_start + second.start()) + 1
                errors.append(
                    f"{name}() 第 {line} 行的关键顺序错误："
                    f"{second_pattern} 必须晚于 {first_pattern}"
                )
    return errors


# 【P1⑤ 换位注册表 lint】（2026-12-11）：按格（随人走）的数组必须在换位时对调。
#   新角色接入时最常见的事故就是忘了在 BOTC_SeatSwap / BOTC_SwapPerSeatRuntime 里加一行对调。
#   这里扫描所有显式标注 [SEAT] 的 14 格数组，要求至少出现在这两个换位函数之一里。
SEAT_ARRAY_DECL = re.compile(r"^\s*(?:bool|int|string)\[14\]\s+(g_\w+)", re.MULTILINE)
SWAP_FUNCTIONS = ("BOTC_SeatSwap", "BOTC_SwapPerSeatRuntime", "BOTC_TellerHandover")


def find_seat_array_missing_swap_errors(
    text: str, clean: str | None = None
) -> list[str]:
    clean = mask_galaxy_comments_and_strings(text) if clean is None else clean
    errors: list[str] = []
    # 收集换位函数体（在 clean 上定位，避免注释干扰）
    swap_bodies: list[str] = []
    for name in SWAP_FUNCTIONS:
        for match in FUNCTION_DEF.finditer(clean):
            if match.group(1) != name:
                continue
            opening = match.end() - 1
            closing = matching_brace(clean, opening)
            if closing >= 0:
                swap_bodies.append(clean[opening:closing])
    if not swap_bodies:
        return errors
    # 在**原始 text** 上找声明（[SEAT] 标注在注释里，不能用被 mask 的 clean）
    for match in re.finditer(r"^\s*(bool|int|string)\[\d+\]\s+(g_\w+)\s*;", text, re.MULTILINE):
        line_no = text.count("\n", 0, match.start()) + 1
        # 看上一行或本行行尾有没有 [SEAT] 标注
        line_start = text.rfind("\n", 0, match.start()) + 1
        prev_line_end = text.rfind("\n", 0, line_start)
        prev_line_start = text.rfind("\n", 0, prev_line_end) + 1 if prev_line_end >= 0 else 0
        prev_line = text[prev_line_start:prev_line_end]
        this_line_end = text.find("\n", match.end())
        this_line = text[match.start():this_line_end] if this_line_end >= 0 else text[match.start():]
        if "[SEAT]" not in prev_line and "[SEAT]" not in this_line:
            continue
        arr = match.group(2)
        # 要求它出现在任一换位函数体里（clean 里搜，避免字符串干扰）
        if not any(re.search(rf"\b{re.escape(arr)}\b", body) for body in swap_bodies):
            errors.append(
                f"{arr}（第 {line_no} 行）标注 [SEAT]（按格随人走），"
                f"但未在 {'/'.join(SWAP_FUNCTIONS)} 中对调——换座位时会漏搬，"
                f"请在换位函数里补一行对调，或改标注为 [PLAYER]（按物理玩家记）"
            )
    return errors


# 【P1 规则 B 反向校验】（2026-12-11）：换位函数里对调的数组，必须也标了 [SEAT]。
#   防止"对调了但没标注"——这种数组将来被误标 [PLAYER] 时，lint 不会报警，
#   但它实际上是按格随人走的。
def find_swapped_array_missing_annotation_errors(
    text: str, clean: str | None = None
) -> list[str]:
    clean = mask_galaxy_comments_and_strings(text) if clean is None else clean
    errors: list[str] = []
    # 收集所有标了 [SEAT] 的数组（在原始 text 上，支持任意 [N] 容量）
    seat_tagged: set[str] = set()
    for m in re.finditer(r"^\s*(bool|int|string)\[\d+\]\s+(g_\w+)\s*;", text, re.MULTILINE):
        line_start = text.rfind("\n", 0, m.start()) + 1
        prev_line_end = text.rfind("\n", 0, line_start)
        prev_line_start = text.rfind("\n", 0, prev_line_end) + 1 if prev_line_end >= 0 else 0
        prev_line = text[prev_line_start:prev_line_end]
        # 上一行有 [SEAT] 或本行行尾有 [SEAT]
        this_line = text[line_start:text.find("\n", m.end()) if "\n" in text[m.end():] else len(text)]
        if "[SEAT]" in prev_line or "[SEAT]" in this_line:
            seat_tagged.add(m.group(2))
    # 收集换位函数体里对调的数组（在 clean 上）
    swapped: set[str] = set()
    for name in SWAP_FUNCTIONS:
        for match in FUNCTION_DEF.finditer(clean):
            if match.group(1) != name:
                continue
            opening = match.end() - 1
            closing = matching_brace(clean, opening)
            if closing < 0:
                continue
            body = clean[opening:closing]
            for m in re.finditer(r"\b(g_\w+)\[[xy]\]", body):
                swapped.add(m.group(1))
    # 反向：对调了但没标 [SEAT] 的
    for arr in sorted(swapped):
        if arr not in seat_tagged:
            # 找它的声明行号（支持任意 [N] 容量，不限于 [14]）
            decl = re.search(rf"^\s*(?:bool|int|string)\[\d+\]\s+{re.escape(arr)}\s*;", text, re.MULTILINE)
            line_no = text.count("\n", 0, decl.start()) + 1 if decl else 0
            errors.append(
                f"{arr}（第 {line_no} 行）在 {'/'.join(SWAP_FUNCTIONS)} 中对调了，"
                f"但没标 [SEAT]——它是按格随人走的，请补标注"
            )
    return errors


# 【P1 规则 C 同类型校验】（2026-12-11）：换位函数体里对调的数组，
#   必须用对应类型的临时变量（bool 用 b、int 用 t、string 用 s）。
#   防止把 string 数组用 b = 对调导致类型错误。
def find_swap_type_mismatch_errors(
    text: str, clean: str | None = None
) -> list[str]:
    clean = mask_galaxy_comments_and_strings(text) if clean is None else clean
    errors: list[str] = []
    # 收集所有 [14] 数组的类型（在原始 text 上）
    arr_type: dict[str, str] = {}
    for m in re.finditer(r"^\s*(bool|int|string)\[\d+\]\s+(g_\w+)\s*;", text, re.MULTILINE):
        arr_type[m.group(2)] = m.group(1)
    # 在换位函数体里找对调模式：b = g_xxx[x]; g_xxx[x] = g_xxx[y]; g_xxx[y] = b;
    swap_pattern = re.compile(r"(b|t|s)\s*=\s*(g_\w+)\[[xy]\];\s*(g_\w+)\[[xy]\]\s*=\s*(g_\w+)\[[xy]\];\s*(g_\w+)\[[xy]\]\s*=\s*(b|t|s)\s*;")
    for name in SWAP_FUNCTIONS:
        for match in FUNCTION_DEF.finditer(clean):
            if match.group(1) != name:
                continue
            opening = match.end() - 1
            closing = matching_brace(clean, opening)
            if closing < 0:
                continue
            body = clean[opening:closing]
            for m in swap_pattern.finditer(body):
                tmp_var = m.group(1)
                arr = m.group(2)
                declared_type = arr_type.get(arr)
                if not declared_type:
                    continue
                expected_tmp = {"bool": "b", "int": "t", "string": "s"}[declared_type]
                if tmp_var != expected_tmp:
                    line_no = text.count("\n", 0, opening + m.start()) + 1
                    errors.append(
                        f"{arr}（第 {line_no} 行）是 {declared_type} 型，"
                        f"但换位时用 {tmp_var} = 对调（应用 {expected_tmp} = ）"
                    )
    return errors


def check_script(
    path: Path, deep: bool = True
) -> tuple[list[str], list[str]]:
    path = require_file(Path(path), "Galaxy 脚本")
    raw = path.read_bytes()
    errors: list[str] = []
    warnings: list[str] = []

    if not raw.startswith(b"\xef\xbb\xbf"):
        warnings.append("正式粘贴脚本没有 UTF-8 BOM")
    if b"\x00" in raw:
        errors.append("文件中存在 NUL 字节")

    lf = raw.count(b"\n")
    crlf = raw.count(b"\r\n")
    lone_cr = raw.count(b"\r") - crlf
    if lf != crlf:
        errors.append(f"存在 {lf - crlf} 个单独的 LF，正式脚本必须使用 CRLF")
    if lone_cr:
        errors.append(f"存在 {lone_cr} 个单独的 CR")

    text = raw.decode("utf-8-sig")
    clean = mask_galaxy_comments_and_strings(text)

    names = FUNCTION_DEF.findall(clean)
    duplicates = sorted({name for name in names if names.count(name) > 1})
    for name in duplicates:
        errors.append(f"函数定义重复：{name}")
    errors.extend(find_forward_call_errors(text, clean))
    errors.extend(find_reversed_array_declaration_errors(text, clean))
    errors.extend(find_literal_array_index_errors(text, clean))
    errors.extend(find_loop_index_array_errors(text, clean))
    errors.extend(find_non_ascii_in_code_errors(text))
    errors.extend(find_padding_corruption_errors(text))
    errors.extend(find_called_undefined_errors(text, clean))
    errors.extend(find_array_capacity_errors(text, clean))
    errors.extend(find_reserved_identifier_errors(text, clean))
    errors.extend(find_trigger_callback_errors(text, clean))
    errors.extend(find_static_text_initialization_errors(text, clean))
    errors.extend(find_guard_order_regression_errors(text, clean))
    errors.extend(find_seat_array_missing_swap_errors(text, clean))
    errors.extend(find_swapped_array_missing_annotation_errors(text, clean))
    errors.extend(find_swap_type_mismatch_errors(text, clean))

    if "void BOTC_Init (" not in text and "void BOTC_Init()" not in text:
        errors.append("找不到 BOTC_Init()")
    has_large_role_scan = any(
        match.group(1) == "i"
        and match.group(2) == "0"
        and match.group(3) == "<="
        and int(match.group(4)) >= 163
        for match in LOOP_HEADER.finditer(clean)
    )
    if not has_large_role_scan:
        warnings.append("没有发现角色上限不低于 163 的 i 扫描循环，确认角色表是否已扩展")

    if deep:
        compiler_errors, compiler_warnings = check_compiler(text, path)
        errors.extend(compiler_errors)
        warnings.extend(group_warnings(compiler_warnings))

    return errors, warnings


def check_map(path: Path) -> tuple[list[str], list[str]]:
    """用 galaxy-checker 按图内依赖检查整张地图（包内 MapScript.galaxy）。"""
    from galaxy_checker import check_file

    path = require_file(Path(path), "地图文件")
    result = check_file(str(path), official_libs=str(GALAXY_LIBS))
    errors = [f"{item.code} {item.message}" for item in result.errors]
    warnings = group_warnings(
        [f"{item.code} {item.message}" for item in result.warnings]
    )
    return errors, warnings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="检查 BOTC Galaxy 源脚本")
    parser.add_argument("script", nargs="?", type=Path, default=SCRIPT_PATH)
    parser.add_argument(
        "--fast",
        action="store_true",
        help="只跑项目专有规则，跳过 galaxy-checker 语法类型检查",
    )
    args = parser.parse_args(argv)

    errors, warnings = check_script(args.script, deep=not args.fast)
    for warning in warnings:
        print(f"WARN  {warning}")
    for error in errors:
        print(f"ERROR {error}")

    if errors:
        return 1
    print(f"OK    {args.script}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
