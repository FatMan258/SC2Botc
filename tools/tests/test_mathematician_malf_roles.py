import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = PROJECT_ROOT / "scripts" / "BOTC.galaxy"


def _function_body(text: str, name: str) -> str:
    """定位函数定义（跳过原型声明），返回到行首 } 为止的函数体。"""
    needle = f" {name} ("
    pos = 0
    while True:
        pos = text.index(needle, pos)
        line_end = text.index("\r\n", pos)
        if text[line_end - 1] == "{":
            start = text.rindex("\n", 0, pos) + 1
            return text[start:text.find("\r\n}", line_end)]
        pos = line_end


def _block_start(text: str, needle: str) -> str:
    pos = text.index(needle)
    return text[pos:text.find("\r\n}", pos)]


class MathematicianMalfRoleTests(unittest.TestCase):
    """数学家（50）对筑梦师 / 守鸦人 / 郎中 / 村夫 / 引路人的自动统计口径（2026-12-17）。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.text = SCRIPT.read_bytes().decode("utf-8-sig")

    def test_dreamer_marks_the_dreamer_not_the_target(self) -> None:
        body = _function_body(self.text, "BOTC_MiDreamerSend")
        self.assertIn('BOTC_MalfNote(seat, "筑梦师给的两个身份都不是目标的真身");', body)
        self.assertNotIn("BOTC_MalfNote(target,", body)
        # 真值口径保持原样：两个身份里一个对得上就不记
        self.assertIn(
            "BOTC_SeatTrueRole(target) != g_miRoleA && BOTC_SeatTrueRole(target) != g_miRoleB",
            body,
        )

    def test_ravenkeeper_checks_picked_role_against_registration(self) -> None:
        pick = _block_start(self.text, "if (g_pickMode[ob] == 42) {")
        self.assertIn("BOTC_ActRoleOf(infoSeat) == 8", pick)
        self.assertIn("BOTC_RegRoleOf(g_skillT1[infoSeat]) != idx", pick)
        self.assertIn("g_ravPickedRole = idx;", pick)
        self.assertIn('BOTC_MalfNote(infoSeat, "守鸦人', pick)
        confirm = _block_start(self.text, "if (r == 8 && g_skillT1[p] >= 2) {")
        self.assertIn("g_ravPickedRole >= 0", confirm)
        self.assertIn("BOTC_RegRoleOf(g_skillT1[p]) != g_ravPickedRole", confirm)
        self.assertIn('BOTC_MalfNote(p, "守鸦人', confirm)
        wake = _block_start(self.text, "if (r == 8) {")
        self.assertIn("g_ravPickedRole = -1;", wake)

    def test_villager_checks_alignment_against_registration(self) -> None:
        pos = self.text.index("BOTC_ManInfoOpen(p, 105,")
        branch = self.text[pos:pos + 700]
        self.assertIn("g_miTarget = t;", branch)
        self.assertIn("g_miTargetAlign = BOTC_SeatRegAlign(t);", branch)
        answer = _block_start(self.text, "if (g_miRole == 105) {")
        self.assertIn("(yes != 0) != (g_miTargetAlign == 0)", answer)
        self.assertIn('BOTC_MalfNote(seat, "村夫答的阵营和 " + BOTC_NameStr(g_miTarget) + " 的真身（含登记层）不符");', answer)
        self.assertIn("g_miTargetAlign = -1;", answer)

    def test_doctor_is_manual_because_word_is_free_text(self) -> None:
        branch = _block_start(self.text, "if (r == 116) {")
        self.assertIn("手动放「未正常生效」标记", branch)
        self.assertNotIn("BOTC_MalfNote", branch)

    def test_guide_marks_only_on_hard_evidence(self) -> None:
        branch = self.text[self.text.index("if (r == 156) {"):]
        branch = branch[:branch.index("if (r == 155) {")]
        self.assertEqual(branch.count("guideReal = true;"), 3)
        self.assertIn("g_guideAutoHit = 1;", branch)
        self.assertIn("g_guideAutoHit = 0;", branch)
        answer = _block_start(self.text, "if (g_miRole == 156) {")
        self.assertIn("if (g_guideAutoHit != 0 && yes == 0", answer)
        self.assertIn('BOTC_MalfNote(seat, "引路人：', answer)

    def test_panel_globals_reset_between_questions(self) -> None:
        reset = _function_body(self.text, "BOTC_MiSeatFieldsReset")
        self.assertIn("g_miTarget = 0;", reset)
        self.assertIn("g_miTargetAlign = -1;", reset)
        self.assertIn("g_guideAutoHit = 0;", reset)


if __name__ == "__main__":
    unittest.main()
