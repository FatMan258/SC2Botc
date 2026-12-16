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


class InfoChannelTests(unittest.TestCase):
    """玩家情报统一入口（2026-12-16）：通道、模板、回执与口径的静态守卫。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.raw = SCRIPT.read_bytes()
        cls.text = cls.raw.decode("utf-8-sig")
        cls.lines = cls.text.split("\r\n")
        cls.player_lines = [
            line
            for line in cls.lines
            if "BOTC_InfoSend(" in line or "BOTC_PmInfo(g_who" in line
        ]

    def test_script_keeps_bom_and_crlf(self) -> None:
        self.assertEqual(self.raw[:3], b"\xef\xbb\xbf")
        self.assertEqual(self.raw.count(b"\n"), self.raw.count(b"\r\n"))

    def test_unified_entry_defined(self) -> None:
        for signature in (
            "string BOTC_InfoRoleLine (int role) {",
            "string BOTC_InfoSeatLine (int seat) {",
            "string BOTC_SeatNum (int seat) {",
            "string BOTC_InfoSeatNumPairLine (int a, int b) {",
            "string BOTC_InfoSeatPairLine (int a, int b) {",
            "string BOTC_InfoSeatRoleNameLine (int seat, string roleName) {",
            "string BOTC_InfoSeatRoleLine (int seat, int role) {",
            "string BOTC_InfoRoleChangeLine (string shownName) {",
            "string BOTC_InfoAlignLine (int align) {",
            "string BOTC_InfoSeatBecameLine (int seat, int role) {",
            "string BOTC_InfoNumLine (int n) {",
            "void BOTC_InfoSend (int seat, string body, string srcTag) {",
            "void BOTC_TellAlignChange (int seat, int align) {",
        ):
            self.assertIn(signature, self.text, signature)
        # 原型必须在最早的调用点之前
        self.assertLess(
            self.text.index("void   BOTC_InfoSend (int seat, string body, string srcTag);"),
            self.text.index("BOTC_InfoSend(p, BOTC_InfoSeatRoleLine(seat, role)"),
        )

    def test_info_send_wraps_channel_and_optional_receipt(self) -> None:
        block = _function_body(self.text, "BOTC_InfoSend")
        self.assertIn("BOTC_PmInfo(g_who[seat], body);", block)
        self.assertIn("BOTC_PmStore(g_teller,", block)
        self.assertIn("StringLength(srcTag) > 0", block)

    def test_align_change_has_single_template(self) -> None:
        self.assertFalse("【阵营转变】你的阵营转变为" in self.text)
        # 灵言师并入后不再有【信息】口径的阵营转变
        self.assertFalse("你得知自己已转为邪恶" in self.text)
        self.assertEqual(self.text.count("BOTC_TellAlignChange("), 15)

    def test_numeric_info_uses_template(self) -> None:
        self.assertFalse('"【信息】你得知" + IntToString(n)' in self.text)
        self.assertEqual(self.text.count("BOTC_InfoNumLine(n)"), 8)

    def test_seat_number_pair_uses_seat_num_helper(self) -> None:
        self.assertFalse("IntToString(g_lab[g_evil" in self.text)
        self.assertEqual(self.text.count("BOTC_InfoSeatNumPairLine("), 3)

    def test_seat_role_sentence_converged_for_players(self) -> None:
        bad = [
            line
            for line in self.player_lines
            if '" 是" + g_roleName' in line or '" 的角色是：' in line
        ]
        self.assertEqual(bad, [])

    def test_role_change_sentence_converged(self) -> None:
        self.assertFalse('"你的身份转变为："' in self.text)
        self.assertEqual(self.text.count("BOTC_InfoRoleChangeLine("), 4)

    def test_poison_state_not_leaked_to_player(self) -> None:
        self.assertEqual([line for line in self.player_lines if "永久中毒" in line], [])

    def test_dreamer_board_guard_uses_board_count(self) -> None:
        block = _function_body(self.text, "BOTC_ManInfoDreamer")
        self.assertFalse("b > 17" in block)
        self.assertIn("if (!BOTC_BoardValid(b)) {", block)

    def test_role_prefixed_receipts_present(self) -> None:
        for literal in (
            "【寡妇】已告诉",
            "【食人族】已告诉",
            "【落难少女】已告诉",
            "【天使追责】已告诉",
            "【狂热者】已告诉",
        ):
            self.assertTrue(literal in self.text, literal)
        # 由 BOTC_InfoSend 的 srcTag 动态拼出回执前缀
        for src_tag in ('"麻脸巫婆");', '"蛊雕");'):
            self.assertTrue(src_tag in self.text, src_tag)


class SoloTestModeTests(unittest.TestCase):
    """局内单人测试模式（2026-12-16）：P0 情报镜像与 P1 代理面板的静态守卫。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.text = SCRIPT.read_bytes().decode("utf-8-sig")

    def test_fake_seat_info_funneled_through_sink(self) -> None:
        self.assertIn("void BOTC_TestSeatSink (int seat, string body) {", self.text)
        self.assertIn("void BOTC_InfoSeat (int seat, string s) {", self.text)
        send = _function_body(self.text, "BOTC_InfoSend")
        self.assertIn("BOTC_TestSeatSink(seat, body);", send)
        # 只有 InfoSend / InfoSeat 两个真实发送点还保留 BOTC_PmInfo(g_who[...])
        self.assertEqual(self.text.count("BOTC_PmInfo(g_who["), 2)

    def test_test_mode_only_available_with_fake_seats(self) -> None:
        avail = _function_body(self.text, "BOTC_TestSoloAvailable")
        self.assertIn("return g_fakeSeatsOn;", avail)
        self.assertIn("g_specTestBtn = BOTC_NewButton", self.text)
        render = _function_body(self.text, "BOTC_TestSoloRender")
        self.assertIn("BOTC_TestSoloAvailable()", render)

    def test_proxy_seat_reused_by_picker_and_cleared(self) -> None:
        picker = _function_body(self.text, "BOTC_SkillPickerForPlayer")
        self.assertIn("g_proxySeat", picker)
        self.assertGreaterEqual(self.text.count("g_proxySeat = 0;"), 3)


if __name__ == "__main__":
    unittest.main()
