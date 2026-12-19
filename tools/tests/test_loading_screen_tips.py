from __future__ import annotations

import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
GAME_UI_DATA = (
    PROJECT_ROOT
    / "assets"
    / "game"
    / "Base.SC2Data"
    / "GameData"
    / "GameUIData.xml"
)
GAME_STRINGS = (
    PROJECT_ROOT
    / "assets"
    / "game"
    / "zhCN.SC2Data"
    / "LocalizedData"
    / "GameStrings.txt"
)

KEPT_HELP_KEYS = (
    "LoadingScreen/Help11",
    "LoadingScreen/Help12",
    "LoadingScreen/Help13",
)
# Liberty 60 条（0..59）+ Swarm 追加 60..62，再留余量到 64。
REMOVED_LAST_INDEX = 64


class LoadingScreenTipsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.raw = GAME_UI_DATA.read_bytes()
        root = ET.fromstring(self.raw.decode("utf-8-sig"))
        self.ui = root.find("CGameUI[@id='Dflt']")
        self.assertIsNotNone(self.ui)
        self.entries = self.ui.findall("LoadingScreenHelp")

    def test_kept_slots_are_explicit_and_compact(self) -> None:
        rows = [
            (int(entry.get("index", "-1")), entry.get("Text"), entry.get("removed"))
            for entry in self.entries[:3]
        ]
        self.assertEqual(
            rows,
            [
                (0, KEPT_HELP_KEYS[0], None),
                (1, KEPT_HELP_KEYS[1], None),
                (2, KEPT_HELP_KEYS[2], None),
            ],
        )

    def test_every_base_slot_is_removed(self) -> None:
        indexes = [int(entry.get("index", "-1")) for entry in self.entries]
        self.assertEqual(indexes, list(range(REMOVED_LAST_INDEX + 1)))
        for index, entry in enumerate(self.entries[3:], start=3):
            with self.subTest(index=index):
                self.assertEqual(entry.get("removed"), "1")
                self.assertIsNone(entry.get("Text"))

    def test_kept_texts_are_localized(self) -> None:
        strings = GAME_STRINGS.read_text(encoding="utf-8-sig")
        for key in KEPT_HELP_KEYS:
            with self.subTest(key=key):
                line = next(
                    (row for row in strings.splitlines() if row.startswith(f"{key}=")),
                    "",
                )
                self.assertNotEqual(line.split("=", 1)[-1].strip(), "")


if __name__ == "__main__":
    unittest.main()
