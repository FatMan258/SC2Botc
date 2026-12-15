"""生成测试地图前清理当天之前的旧测试地图。

只处理工具受管目录中、由本工具按固定命名规则生成的测试地图：
目录与文件名必须同时命中，其余文件（源码、`base/`、正式地图、用户手放的文件）
一律不动。当天生成的测试地图始终保留。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Callable

from botc_config import BUILD_DIR, SC2_SYNC_OUTPUT_DIR, SC2_TEST_DIR


TEST_MAP_PREFIXES = (
    "血染钟楼_build_",
    "botc-test-",
    "BOTC_sync_",
)
TEST_MAP_PATTERN = re.compile(
    "(?:"
    + "|".join(re.escape(prefix) for prefix in TEST_MAP_PREFIXES)
    + r")(?P<date>\d{8})-\d{6}\.SC2Map$"
)
MANAGED_MAP_DIRS = (BUILD_DIR, SC2_TEST_DIR, SC2_SYNC_OUTPUT_DIR)


@dataclass
class CleanupReport:
    directory: Path
    today: date
    candidates: list[Path] = field(default_factory=list)
    deleted: list[Path] = field(default_factory=list)
    failed: list[tuple[Path, str]] = field(default_factory=list)


def parse_test_map_date(name: str) -> date | None:
    """按固定命名规则取出测试地图的生成日期，不匹配或日期非法时返回 None。"""
    match = TEST_MAP_PATTERN.match(name)
    if match is None:
        return None
    try:
        return datetime.strptime(match.group("date"), "%Y%m%d").date()
    except ValueError:
        return None


def is_managed_map_dir(directory: Path | str) -> bool:
    """判断目录是否为工具负责生成测试地图的受管目录。"""
    target = Path(directory).resolve()
    return any(target == Path(item).resolve() for item in MANAGED_MAP_DIRS)


def stale_test_maps(directory: Path | str, today: date) -> list[Path]:
    """列出目录中早于 today 的工具测试地图。"""
    target = Path(directory)
    if not target.is_dir():
        return []
    stale: list[Path] = []
    for path in sorted(target.iterdir()):
        if not path.is_file():
            continue
        map_date = parse_test_map_date(path.name)
        if map_date is not None and map_date < today:
            stale.append(path)
    return stale


def cleanup_stale_test_maps(
    directory: Path | str,
    *,
    today: date | None = None,
    dry_run: bool = False,
    echo: Callable[[str], None] = print,
) -> CleanupReport:
    """删除目录中当天之前生成的工具测试地图，并输出清单与结果。"""
    target = Path(directory)
    current = today or date.today()
    report = CleanupReport(directory=target, today=current)
    report.candidates = stale_test_maps(target, current)
    if not report.candidates:
        echo(f"cleanup  : {target} 无早于 {current:%Y-%m-%d} 的旧测试地图")
        return report

    echo(
        f"cleanup  : 待清理 {len(report.candidates)} 个旧测试地图"
        f"（早于 {current:%Y-%m-%d}）"
    )
    for path in report.candidates:
        echo(f"cleanup  : - {path.name}")
    if dry_run:
        echo("cleanup  : 预检模式，未删除任何文件")
        return report

    for path in report.candidates:
        try:
            path.unlink()
        except OSError as error:
            report.failed.append((path, str(error)))
            echo(f"cleanup  : 失败 {path.name}：{error}")
            continue
        report.deleted.append(path)
    echo(
        f"cleanup  : 已删除 {len(report.deleted)} 个，失败 {len(report.failed)} 个，"
        "当天生成的地图保留"
    )
    return report
