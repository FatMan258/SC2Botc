from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch


TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL_ROOT))

from botc_config import BUILD_DIR, SC2_SYNC_OUTPUT_DIR, SC2_TEST_DIR
from map_cleanup import (
    cleanup_stale_test_maps,
    is_managed_map_dir,
    parse_test_map_date,
    stale_test_maps,
)


TODAY = date(2026, 12, 15)


class ParseTestMapDateTests(unittest.TestCase):
    def test_recognizes_tool_map_names(self) -> None:
        self.assertEqual(
            parse_test_map_date("血染钟楼_build_20261214-093000.SC2Map"),
            date(2026, 12, 14),
        )
        self.assertEqual(
            parse_test_map_date("botc-test-20261215-235959.SC2Map"), TODAY
        )
        self.assertEqual(
            parse_test_map_date("BOTC_sync_20261101-120000.SC2Map"),
            date(2026, 11, 1),
        )

    def test_rejects_other_names(self) -> None:
        for name in (
            "BOTC.SC2Map",
            "BOTC_BOTC1.SC2Map",
            "血染钟楼_build_manual.SC2Map",
            "血染钟楼_build_20261214-093000.SC2Map.bak",
            "backup_血染钟楼_build_20261214-093000.SC2Map",
            "血染钟楼_build_20261214-093000.SC2Mapx",
            "血染钟楼_build_20261301-093000.SC2Map",
            "botc-test-.SC2Map",
        ):
            with self.subTest(name=name):
                self.assertIsNone(parse_test_map_date(name))


class ManagedDirTests(unittest.TestCase):
    def test_tool_output_dirs_are_managed(self) -> None:
        for directory in (BUILD_DIR, SC2_TEST_DIR, SC2_SYNC_OUTPUT_DIR):
            with self.subTest(directory=directory):
                self.assertTrue(is_managed_map_dir(directory))

    def test_other_dirs_are_not_managed(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            for directory in (root, root / "base", root / "scripts"):
                with self.subTest(directory=directory):
                    self.assertFalse(is_managed_map_dir(directory))


class CleanupStaleTestMapsTests(unittest.TestCase):
    def make_files(self, root: Path, names: list[str]) -> list[Path]:
        created: list[Path] = []
        for name in names:
            path = root / name
            path.write_bytes(b"MPQ\x1a")
            created.append(path)
        return created

    def test_deletes_only_older_tool_maps(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            old_build = root / "血染钟楼_build_20261214-093000.SC2Map"
            old_test = root / "botc-test-20240101-000000.SC2Map"
            old_sync = root / "BOTC_sync_20261213-200000.SC2Map"
            today_build = root / "血染钟楼_build_20261215-080000.SC2Map"
            today_test = root / "botc-test-20261215-093000.SC2Map"
            untouched = [
                root / "BOTC.SC2Map",
                root / "BOTC_BOTC1.SC2Map",
                root / "README.md",
                root / "血染钟楼_build_manual.SC2Map",
                root / "botc-test-20240101-000000.SC2Map.bak",
                root / "血染钟楼_草稿.SC2Map",
            ]
            self.make_files(
                root,
                [
                    old_build.name,
                    old_test.name,
                    old_sync.name,
                    today_build.name,
                    today_test.name,
                    *[path.name for path in untouched],
                ],
            )
            (root / "子目录").mkdir()

            messages: list[str] = []
            report = cleanup_stale_test_maps(
                root, today=TODAY, echo=messages.append
            )

            self.assertEqual(
                sorted(path.name for path in report.candidates),
                sorted([old_build.name, old_test.name, old_sync.name]),
            )
            self.assertEqual(len(report.deleted), 3)
            self.assertEqual(report.failed, [])
            for path in (old_build, old_test, old_sync):
                self.assertFalse(path.exists())
            for path in (today_build, today_test):
                self.assertTrue(path.exists(), f"当天地图被误删：{path.name}")
            for path in untouched:
                self.assertTrue(path.exists(), f"非匹配文件被误删：{path.name}")
            self.assertTrue((root / "子目录").is_dir())

            listing = [line for line in messages if line.startswith("cleanup  : - ")]
            self.assertEqual(len(listing), 3)
            self.assertTrue(
                any("已删除 3 个，失败 0 个" in line for line in messages)
            )

    def test_keeps_today_maps_and_reports_none(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            today_map = root / "血染钟楼_build_20261215-120000.SC2Map"
            self.make_files(root, [today_map.name])

            messages: list[str] = []
            report = cleanup_stale_test_maps(
                root, today=TODAY, echo=messages.append
            )

            self.assertEqual(report.candidates, [])
            self.assertTrue(today_map.exists())
            self.assertTrue(any("无早于 2026-12-15" in line for line in messages))

    def test_dry_run_lists_without_deleting(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            old_map = root / "血染钟楼_build_20261201-120000.SC2Map"
            self.make_files(root, [old_map.name])

            messages: list[str] = []
            report = cleanup_stale_test_maps(
                root, today=TODAY, dry_run=True, echo=messages.append
            )

            self.assertEqual(len(report.candidates), 1)
            self.assertEqual(report.deleted, [])
            self.assertTrue(old_map.exists())
            self.assertTrue(any("预检模式" in line for line in messages))

    def test_reports_failed_deletions(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            old_map = root / "血染钟楼_build_20261210-120000.SC2Map"
            other_old = root / "botc-test-20261210-120000.SC2Map"
            self.make_files(root, [old_map.name, other_old.name])

            real_unlink = Path.unlink

            def fake_unlink(self: Path, *args: object, **kwargs: object) -> None:
                if self.name == old_map.name:
                    raise PermissionError("文件被占用")
                real_unlink(self, *args, **kwargs)

            messages: list[str] = []
            with patch.object(Path, "unlink", fake_unlink):
                report = cleanup_stale_test_maps(
                    root, today=TODAY, echo=messages.append
                )

            self.assertEqual(len(report.failed), 1)
            self.assertEqual(report.failed[0][0].name, old_map.name)
            self.assertIn("文件被占用", report.failed[0][1])
            self.assertEqual([path.name for path in report.deleted], [other_old.name])
            self.assertTrue(old_map.exists())
            self.assertFalse(other_old.exists())
            self.assertTrue(
                any("已删除 1 个，失败 1 个" in line for line in messages)
            )

    def test_missing_directory_is_noop(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            missing = Path(temp_dir) / "not-created"
            self.assertEqual(stale_test_maps(missing, TODAY), [])
            report = cleanup_stale_test_maps(
                missing, today=TODAY, echo=lambda _line: None
            )
            self.assertEqual(report.candidates, [])
            self.assertFalse(missing.exists())


if __name__ == "__main__":
    unittest.main()
