from __future__ import annotations

import argparse
import os
import re
import sys
from collections import Counter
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
NATIVES_INCLUDE = 'include "TriggerLibs/natives"'
PREAMBLE_LINES = 1

if str(VENDOR_DIR) not in sys.path:
    sys.path.insert(0, str(VENDOR_DIR))

from galaxy_checker import check_code  # noqa: E402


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
ARRAY_DECL = re.compile(
    rf"^[ \t]*(?:{'|'.join(RETURN_TYPES)})\s*"
    r"\[\s*(\d+)\s*\]\s+([A-Za-z_][A-Za-z0-9_]*)\s*;",
    re.MULTILINE,
)
ARRAY_CAPACITY_GROUPS = (
    ("g_jinxA", "g_jinxB", "g_jinxText", "g_jinxText2", "g_jinxText3"),
)
ARRAY_COUNT_CAPACITY = (("g_jinxCount", "g_jinxA"),)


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


def find_array_capacity_errors(
    text: str, clean: str | None = None
) -> list[str]:
    clean = mask_galaxy_comments_and_strings(text) if clean is None else clean
    arrays: dict[str, int] = {
        match.group(2): int(match.group(1))
        for match in ARRAY_DECL.finditer(clean)
    }
    errors: list[str] = []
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

    errors.extend(find_literal_array_index_errors(text, clean))
    errors.extend(find_padding_corruption_errors(text))
    errors.extend(find_array_capacity_errors(text, clean))
    errors.extend(find_trigger_callback_errors(text, clean))

    if "void BOTC_Init (" not in text and "void BOTC_Init()" not in text:
        errors.append("找不到 BOTC_Init()")
    if ("for (i = 0; i <= 163; i += 1)" not in text
            and "for (i = 0; i <= 164; i += 1)" not in text
            and "for (i = 0; i <= 165; i += 1)" not in text
            and "for (i = 0; i <= 166; i += 1)" not in text):
        warnings.append("没有发现角色上限 163～166 的扫描循环，确认是否已扩展")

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
