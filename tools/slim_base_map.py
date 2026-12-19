from __future__ import annotations

r"""把基础地图「瘦身」成纯底图：只删除包内的旧 BOTC_CustomLogic.galaxy。

构建器每次 build 都会用源脚本重新写入该成员，因此删掉旧逻辑不影响后续构建；
MapScript.galaxy / Triggers / DocumentInfo / 地形 / UI / 依赖一律不动。

用法：
    py -3 tools\slim_base_map.py                  # 默认处理 base\BOTC.SC2Map
    py -3 tools\slim_base_map.py path\to\map.SC2Map
    py -3 tools\slim_base_map.py --dry-run        # 只预检，不写盘
"""

import argparse
import shutil
import sys
from pathlib import Path

from botc_config import MAP_PATH
from stormlib_mpq import MPQArchive

CUSTOM_LOGIC = "BOTC_CustomLogic.galaxy"
# 构建器依赖的夹具成员，瘦身前后都必须存在且可读。
REQUIRED_MEMBERS = ("MapScript.galaxy", "Triggers")
CUSTOM_TITLE = "// Custom Script: BOTC_Init()"
CUSTOM_END = "// Custom Script Initialization"


def inspect_archive(path: Path) -> dict:
    """回读基础图关键夹具成员，返回诊断信息。"""
    info: dict = {"members": 0, "has_custom_logic": False, "ok": True, "issues": []}
    with MPQArchive(path, writable=False) as archive:
        names = archive.listfile()
        info["members"] = len(names)
        info["has_custom_logic"] = CUSTOM_LOGIC in names
        lower = {name.lower() for name in names}
        for member in REQUIRED_MEMBERS:
            if member.lower() not in lower:
                info["ok"] = False
                info["issues"].append(f"缺少必需成员 {member}")
        map_script = archive.read_text("MapScript.galaxy")
        if map_script.count(CUSTOM_TITLE) != 1:
            info["ok"] = False
            info["issues"].append("MapScript.galaxy 中 Custom Script 起始标记数量异常")
        if map_script.count(CUSTOM_END) != 1:
            info["ok"] = False
            info["issues"].append("MapScript.galaxy 中 Custom Script 结束标记数量异常")
        triggers = archive.read_text("Triggers")
        if f'include "{CUSTOM_LOGIC}"' not in triggers:
            # 旧基线里 Triggers 节点可能仍是内联完整源码，记录但不判死。
            info["issues"].append("Triggers 未发现 include BOTC_CustomLogic（构建时会被改写，仅提示）")
    return info


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("map", nargs="?", type=Path, default=MAP_PATH, help="要瘦身的基础地图")
    parser.add_argument("--dry-run", action="store_true", help="只预检不写盘")
    args = parser.parse_args()

    path = args.map.resolve()
    if not path.is_file():
        print(f"ERROR  地图不存在：{path}")
        return 1

    before = inspect_archive(path)
    print(f"inspect: {path}")
    print(f"members: {before['members']}")
    print(f"custom : {'存在' if before['has_custom_logic'] else '不存在'}（{CUSTOM_LOGIC}）")
    for issue in before["issues"]:
        print(f"note   : {issue}")

    if not before["ok"]:
        print("ERROR  基础图夹具成员异常，已中止，避免破坏构建链路")
        return 2
    if not before["has_custom_logic"]:
        print("OK     基础图已是纯底图，无需瘦身")
        return 0
    if args.dry_run:
        print("DRY    预检通过，未写盘")
        return 0

    backup = path.with_suffix(path.suffix + ".bak")
    if not backup.exists():
        shutil.copy2(path, backup)
        print(f"backup : {backup}")

    with MPQArchive(path, writable=True) as archive:
        archive.remove_file(CUSTOM_LOGIC, compact=True)

    after = inspect_archive(path)
    print(f"after  : members={after['members']} custom_logic={after['has_custom_logic']}")
    if after["has_custom_logic"] or not after["ok"]:
        print("ERROR  瘦身后回读校验失败，请从备份恢复")
        return 3
    print("OK     瘦身完成；MapScript.galaxy / Triggers 夹具完好")
    print(f"next   : 用 {path} 重新运行 tools\\botc.cmd build 验证产物")
    return 0


if __name__ == "__main__":
    sys.exit(main())
