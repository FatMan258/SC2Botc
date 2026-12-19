import json
import re
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = PROJECT_ROOT / "scripts" / "BOTC.galaxy"
SPEC = PROJECT_ROOT / "roles" / "role_050_mathematician.json"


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


class MathematicianMalfTimingTests(unittest.TestCase):
    """数学家（50）「未正常生效」token 86 的打标时机（2026-12-17）。

    口径：信息位被唤醒但还没拿到信息时不计数；真正发出错误信息才记，
    且同一玩家当天只记一格；酒鬼（14）与提线木偶（93）走同一条路径。
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.text = SCRIPT.read_bytes().decode("utf-8-sig")

    def test_wake_marks_only_effect_roles(self) -> None:
        wake = _function_body(self.text, "BOTC_WakeApply")
        self.assertIn(
            "if (!BOTC_SkillWorks(q) && g_roleTargets[r] > 0 && !BOTC_MalfInfoRole(r)) {",
            wake,
        )
        # 提线木偶不再“一被唤醒就记一格”
        self.assertNotIn("|| BOTC_IsMarionette(q)", wake)
        # 旧的白名单式排除（24 / 50 / 55 / 27 / 128）已由 BOTC_MalfInfoRole 接管
        self.assertNotIn("r != 24 && r != 50", self.text)
        self.assertNotIn("提线木偶被唤醒就代表能力未正常生效", self.text)

    def test_info_role_table_covers_answer_roles(self) -> None:
        body = _function_body(self.text, "BOTC_MalfInfoRole")
        roles = {int(n) for n in re.findall(r"r == (\d+)", body)}
        for r in (5, 8, 24, 27, 48, 50, 55, 105, 116, 128, 156):
            self.assertIn(r, roles, r)
        # 要选人产生效果的角色仍走唤醒时那条通用规则
        for r in (7, 17, 21, 23, 39, 103, 107, 121, 134):
            self.assertNotIn(r, roles, r)

    def test_wrong_answer_is_marked_when_info_is_sent(self) -> None:
        number = _function_body(self.text, "BOTC_ManInfoOk")
        self.assertIn("tru = BOTC_TrueNumAns(role, seat);", number)
        self.assertIn("BOTC_MalfNote(seat, \"填的数字和真身不符\");", number)
        yesno = _function_body(self.text, "BOTC_ManInfoYesNo")
        self.assertIn("tru = BOTC_TrueYesNoAns(g_miRole, seat);", yesno)
        self.assertIn("BOTC_MalfNote(seat, \"答的和真身不符\");", yesno)
        self.assertIn("tru = BOTC_TrueYesNoAns(5, seat);", yesno)
        self.assertIn("BOTC_MalfNote(seat, \"占卜师的答案和真身不符\");", yesno)
        first_night = _function_body(self.text, "BOTC_MiFnSend")
        self.assertIn("BOTC_MalfNote(seat, \"首夜信息位报的身份和真身都不符\");", first_night)
        # 打标必须发生在真正发送信息的那条路径上（P1 起正文走 BOTC_InfoSend）
        self.assertLess(
            first_night.index("BOTC_InfoSend(seat, \"【信息】你得知\""),
            first_night.index("BOTC_MalfNote(seat, \"首夜信息位报的身份和真身都不符\");"),
        )

    def test_mark_is_once_per_day_and_cleared_at_dawn(self) -> None:
        mark = _function_body(self.text, "BOTC_MalfMark")
        self.assertIn("BOTC_SeatTrueRole(q) == 50", mark)
        self.assertIn("256) + 86]) {", mark)
        self.assertIn("256) + 86] = true;", mark)
        count = _function_body(self.text, "BOTC_MalfCount")
        self.assertIn("256) + 86]", count)
        answer = _function_body(self.text, "BOTC_TrueNumAns")
        self.assertIn("if (role == 50) {", answer)
        self.assertIn("n = BOTC_MalfCount(seat);", answer)
        # 唯一的天亮清除点：同一天内重复发错信息也只算一格
        self.assertEqual(self.text.count("256) + 86] = false;"), 1)

    def test_marionette_effect_role_still_counts(self) -> None:
        skill = _function_body(self.text, "BOTC_SkillWorks")
        self.assertIn("if (BOTC_IsMarionette(q)) {", skill)
        wake = _function_body(self.text, "BOTC_WakeApply")
        self.assertIn("!BOTC_SkillWorks(q) && g_roleTargets[r] > 0", wake)

    def test_token_name_matches_spec(self) -> None:
        self.assertIn(
            'g_tokName[86] = "未正常生效（数学家）";',
            self.text,
        )
        spec = json.loads(SPEC.read_text(encoding="utf-8"))
        token = [t for t in spec["tokens"] if t["index"] == 86][0]
        self.assertEqual(token["name"], "未正常生效（数学家）")
        self.assertEqual(token["short"], "未正常生效")


if __name__ == "__main__":
    unittest.main()
