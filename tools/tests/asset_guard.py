"""`assets/` 素材读取守卫（纯标准库，不是用例文件）。

`assets/game` 与 `assets/source` 的图片走 Git LFS。环境没装 LFS 过滤器、
或克隆后没 `git lfs pull` 时，工作区里留着的是 `version https://git-lfs...`
指针文件（约 130 字节）；这时直接做二进制头 / 尺寸断言，会把环境问题
误报成代码失败。统一在这里拦成 skip，真实断言一条都不放宽。
"""

from __future__ import annotations

import unittest
from pathlib import Path

LFS_POINTER_PREFIX = b"version https://git-lfs.github.com/spec/"
LFS_PULL_HINT = "请先 `git lfs install` 安装 LFS 过滤器并 `git lfs pull` 拉取真实素材"


def lfs_pointer_message(path: Path) -> str:
    path = Path(path)
    return (
        f"{path.name} 是 Git LFS 指针（{path.stat().st_size} 字节），"
        f"未拉取真实素材；{LFS_PULL_HINT}"
    )


def read_asset(path: Path) -> bytes:
    """读素材；内容还是 LFS 指针时 skip 当前用例并提示如何拉取。"""
    path = Path(path)
    raw = path.read_bytes()
    if raw.startswith(LFS_POINTER_PREFIX):
        raise unittest.SkipTest(lfs_pointer_message(path))
    return raw
