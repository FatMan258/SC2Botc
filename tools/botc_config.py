from __future__ import annotations

import os
from pathlib import Path


TOOL_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = TOOL_ROOT.parent

SCRIPT_PATH = Path(
    os.environ.get("BOTC_SCRIPT", str(PROJECT_ROOT / "scripts" / "BOTC.galaxy"))
)
MAP_PATH = Path(
    os.environ.get("BOTC_MAP", str(PROJECT_ROOT / "base" / "BOTC.SC2Map"))
)
BUILD_DIR = Path(
    os.environ.get("BOTC_BUILD_DIR", str(PROJECT_ROOT / "work"))
)
LOCAL_ASSETS_DIR = Path(
    os.environ.get(
        "BOTC_LOCAL_ASSETS", str(PROJECT_ROOT / "data" / "local_assets")
    )
)
TRACKED_ASSETS_DIR = Path(
    os.environ.get(
        "BOTC_TRACKED_ASSETS", str(PROJECT_ROOT / "assets" / "game")
    )
)
# 构建期派生的兜底图标（不提交、不进 LFS），只作为最低优先级素材。
DERIVED_ASSETS_DIR = Path(
    os.environ.get(
        "BOTC_DERIVED_ASSETS", str(BUILD_DIR / "derived_assets")
    )
)
ROLE_SPEC_DIR = PROJECT_ROOT / "roles"
STORM_DLL = TOOL_ROOT / "vendor" / "StormLib.dll"

SC2_ROOT = Path(
    os.environ.get(
        "BOTC_SC2_ROOT", r"C:\Program Files (x86)\StarCraft II"
    )
)
SC2_SWITCHER = SC2_ROOT / "Support64" / "SC2Switcher_x64.exe"
SC2_TEST_DIR = PROJECT_ROOT / "work" / "test"
SC2_SYNC_OUTPUT_DIR = Path(
    os.environ.get(
        "BOTC_SYNC_OUTPUT_DIR",
        str(Path.home() / "Documents" / "StarCraft II" / "Maps" / "Test"),
    )
)
GAME_LOG_DIR = (
    Path.home() / "Documents" / "StarCraft II" / "GameLogs"
)


def require_file(path: Path, label: str) -> Path:
    if not path.is_file():
        raise FileNotFoundError(f"{label}不存在：{path}")
    return path


def ensure_build_dir(path: Path | None = None) -> Path:
    target = path or BUILD_DIR
    target.mkdir(parents=True, exist_ok=True)
    return target
