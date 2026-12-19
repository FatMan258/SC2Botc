from __future__ import annotations

import json
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path


TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL_ROOT))

import icon_assets as ia  # noqa: E402
from role_workflow import audit_spec  # noqa: E402


LFS_POINTER = (
    b"version https://git-lfs.github.com/spec/v1\n"
    b"oid sha256:" + b"0" * 64 + b"\n"
)


def png_chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


def make_png(width: int, height: int, colour=(200, 40, 40, 255)) -> bytes:
    """生成 8 位 RGBA、非隔行的最小 PNG。"""
    stride = b"\x00" + bytes(colour) * width
    raw = stride * height
    return (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + png_chunk(b"IDAT", zlib.compress(raw))
        + png_chunk(b"IEND", b"")
    )


def make_dds(width: int, height: int, colour=(10, 20, 30, 255)) -> bytes:
    """未压缩 BGRA DDS，用于角色图解码路径。"""
    body = bytes(
        (colour[2], colour[1], colour[0], colour[3]) * (width * height)
    )
    return ia.dds_header(width, height) + body


def make_dxt5(width: int, height: int, colour=(250, 120, 10, 255)) -> bytes:
    """单块 DXT5：alpha 全 255、颜色全 c0，覆盖真实角色图的压缩格式。"""
    value = (
        ((colour[0] >> 3) << 11)
        | ((colour[1] >> 2) << 5)
        | (colour[2] >> 3)
    )
    alpha = bytes([255, 0]) + (0).to_bytes(6, "little")
    color = struct.pack("<HH", value, value) + (0).to_bytes(4, "little")
    blocks = (alpha + color) * ((width + 3) // 4) * ((height + 3) // 4)
    header = bytearray(ia.dds_header(width, height))
    struct.pack_into("<I", header, 88, 0)  # dwRGBBitCount = 0（压缩格式不带位深）
    struct.pack_into("<4s", header, 84, b"DXT5")  # fourCC 位于像素格式偏移 84
    return bytes(header) + blocks


SIMPLE_SCRIPT = """string[200] g_roleName;
int[200] g_roleTeam;
int[200] g_roleAlign;
int[200] g_roleTargets;
int[200] g_roleAct;

void BOTC_GrimInitData () {
    g_roleName[148] = "食人魔";
    g_roleTeam[148] = 1;
    g_roleAlign[148] = 0;
    g_roleTargets[148] = 1;
    g_roleAct[148] = 5;
    g_tokIcon[207] = "botc_tk148.dds";
    g_tokRole[207] = 148;
}
"""


def spec_payload(artwork: dict) -> dict:
    return {
        "schema_version": 2,
        "index": 148,
        "name": "食人魔",
        "team": "outsider",
        "alignment": "good",
        "action": "first_night",
        "target_count": 1,
        "detail_page": False,
        "artwork": artwork,
    }


class IconAssetTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.tracked = self.root / "game"
        self.local = self.root / "local"
        self.derived = self.root / "derived"
        self.source = self.root / "source"
        self.script_path = self.root / "BOTC.galaxy"
        self.script_path.write_text(SIMPLE_SCRIPT, encoding="utf-8")
        for path in (self.tracked, self.local, self.derived, self.source):
            path.mkdir()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def index(self, base: set[str] | None = None) -> ia.AssetIndex:
        return ia.AssetIndex(
            base_members=base,
            roots=[
                ("tracked", self.tracked),
                ("local", self.local),
                ("derived", self.derived),
            ],
            source_root=self.source,
        )

    def add_source_png(self, role: int, width: int = 20, height: int = 10) -> Path:
        path = self.source / f"role_{role:03d}_test.png"
        path.write_bytes(make_png(width, height))
        return path

    # ---- DDS 头 / 尺寸 / 字节数 ----

    def test_night_derivation_has_standard_header_and_size(self) -> None:
        self.add_source_png(148, 20, 10)
        result = ia.derive_missing(SIMPLE_SCRIPT, self.index(set()), self.derived)
        self.assertEqual(
            result.generated_members, ["botc_night148.dds", "botc_tk148.dds"]
        )
        data = (self.derived / "botc_night148.dds").read_bytes()
        self.assertEqual(len(data), ia.NIGHT_DDS_BYTES)
        self.assertEqual(len(data), 29028)
        info = ia.dds_info(data)
        self.assertEqual((info.width, info.height), (85, 85))
        self.assertEqual(info.four_cc, "")
        self.assertEqual(info.bit_count, 32)
        self.assertEqual(info.payload_bytes, 85 * 85 * 4)
        self.assertEqual(data[:4], b"DDS ")
        self.assertEqual(struct.unpack_from("<I", data, 4)[0], 124)
        self.assertEqual(struct.unpack_from("<I", data, 12)[0], 85)  # height
        self.assertEqual(struct.unpack_from("<I", data, 16)[0], 85)  # width
        self.assertEqual(struct.unpack_from("<I", data, 20)[0], 85 * 4)  # pitch
        self.assertEqual(struct.unpack_from("<I", data, 0x58)[0], 32)  # bit count

    def test_token_derivation_has_token_dimensions(self) -> None:
        self.add_source_png(148)
        result = ia.derive_missing(SIMPLE_SCRIPT, self.index(set()), self.derived)
        self.assertIn("botc_tk148.dds", result.generated_members)
        data = (self.derived / "botc_tk148.dds").read_bytes()
        self.assertEqual(len(data), ia.TOKEN_DDS_BYTES)
        self.assertEqual(len(data), 9344)
        info = ia.dds_info(data)
        self.assertEqual((info.width, info.height), (48, 48))

    def test_contain_keeps_aspect_without_stretching(self) -> None:
        image = ia.decode_png(make_png(20, 10))
        fitted = ia.fit_contain(image, 85)
        self.assertEqual(fitted.width, 85)
        self.assertEqual(fitted.height, 85)
        top_alpha = fitted.rgba[3]
        middle = (42 * 85 + 42) * 4
        self.assertEqual(top_alpha, 0)
        self.assertEqual(fitted.rgba[middle + 3], 255)

    # ---- 优先级：专用素材优先，派生只补缺 ----

    def test_dedicated_night_icon_is_not_overwritten(self) -> None:
        self.add_source_png(148)
        dedicated = self.tracked / "botc_night148.dds"
        original = make_dds(85, 85)
        dedicated.write_bytes(original)
        result = ia.derive_missing(SIMPLE_SCRIPT, self.index(set()), self.derived)
        self.assertNotIn("botc_night148.dds", result.generated_members)
        self.assertEqual(dedicated.read_bytes(), original)
        self.assertFalse((self.derived / "botc_night148.dds").exists())

    def test_base_map_member_wins_over_derived(self) -> None:
        self.add_source_png(148)
        index = self.index({"botc_night148.dds"})
        self.assertEqual(ia.resolve_item(
            ia.IconItem("night", "botc_night148.dds", (148,)), index
        )[0], "dedicated")

    # ---- 两条角色图来源 ----

    def test_source_png_path_is_preferred(self) -> None:
        self.add_source_png(148, 8, 8)
        (self.tracked / "botc_role148.dds").write_bytes(make_dds(16, 16))
        image, reason = ia.load_role_image(148, self.index(set()))
        self.assertIsNotNone(image)
        self.assertIn(".png", reason)

    def test_role_dds_path_is_used_without_source_png(self) -> None:
        (self.tracked / "botc_role148.dds").write_bytes(make_dxt5(8, 8))
        image, reason = ia.load_role_image(148, self.index(set()))
        self.assertIsNotNone(image)
        self.assertIn("botc_role148.dds", reason)
        result = ia.derive_missing(SIMPLE_SCRIPT, self.index(set()), self.derived)
        self.assertIn("botc_night148.dds", result.generated_members)

    # ---- token 映射与旁路 ----

    def test_token_mapping_uses_token_table_not_suffix(self) -> None:
        script = """
void BOTC_Tok () {
    g_tokIcon[177] = "botc_tk177.dds"; g_tokRole[177] = 167;
    g_tokIcon[220] = "botc_tk220.dds"; g_tokRole[220] = 177;
    g_tokIcon[223] = "botc_tk223.dds"; g_tokRole[223] = 178;
}
"""
        mapping = ia.parse_token_roles(script)
        self.assertEqual(sorted(mapping["botc_tk177.dds"]), [167])
        self.assertEqual(sorted(mapping["botc_tk220.dds"]), [177])
        self.assertEqual(sorted(mapping["botc_tk223.dds"]), [178])

    def test_empty_and_generic_tokens_are_skipped(self) -> None:
        script = """
void BOTC_Tok () {
    g_tokIcon[10] = ""; g_tokRole[10] = -1;
    g_tokIcon[22] = ""; g_tokRole[22] = -1;
    g_tokIcon[176] = ""; g_tokRole[176] = -1;
    g_tokIcon[212] = ""; g_tokRole[212] = -1;
    g_tokIcon[224] = ""; g_tokRole[224] = -1;
    g_tokIcon[24] = "botc_tk14.dds"; g_tokRole[24] = -1;
}
"""
        mapping = ia.parse_token_roles(script)
        self.assertEqual(mapping, {})
        item = ia.IconItem("token", "botc_tk14.dds", ())
        status, _detail = ia.resolve_item(item, self.index(set()))
        self.assertEqual(status, "skipped")

    def test_placeholder_shared_and_custom_roles_have_no_asset(self) -> None:
        for role in (143, 144, 145, 146, 301, 500, 501, 1000):
            self.assertIsNone(ia.icon_base_role(role), role)
        self.assertEqual(ia.icon_base_role(173), 130)
        self.assertEqual(ia.icon_base_role(175), 130)
        self.assertEqual(ia.icon_base_role(174), 174)

    def test_small_role_numbers_use_two_digit_padding(self) -> None:
        self.assertEqual(ia.role_icon_member(0), "botc_role00.dds")
        self.assertEqual(ia.night_icon_member(9), "botc_night09.dds")
        self.assertEqual(ia.night_icon_member(148), "botc_night148.dds")

    # ---- 无图不崩溃 ----

    def test_inventory_without_any_asset_does_not_crash(self) -> None:
        rows = ia.inventory(SIMPLE_SCRIPT, self.index(set()))
        statuses = {item.member: status for item, status, _detail in rows}
        self.assertEqual(statuses["botc_night148.dds"], "missing")
        self.assertEqual(statuses["botc_tk148.dds"], "missing")
        result = ia.derive_missing(SIMPLE_SCRIPT, self.index(set()), self.derived)
        self.assertEqual(result.generated, [])
        self.assertTrue(result.skipped)

    def test_lfs_pointer_source_is_blocked(self) -> None:
        (self.source / "role_148_ogre.png").write_bytes(LFS_POINTER)
        status, detail = ia.resolve_item(
            ia.IconItem("night", "botc_night148.dds", (148,)),
            self.index(set()),
        )
        self.assertEqual(status, "blocked")
        self.assertIn("Git LFS", detail)

    # ---- 尺寸 / 格式 / 字节数核对 ----

    def test_verify_asset_reports_wrong_size_and_format(self) -> None:
        bad = self.tracked / "botc_night148.dds"
        bad.write_bytes(b"not a dds at all")
        problems = ia.verify_asset("botc_night148.dds", bad, "night")
        self.assertTrue(any("不是有效 DDS" in item for item in problems))

        wrong_size = self.tracked / "botc_tk148.dds"
        wrong_size.write_bytes(make_dds(64, 64))
        problems = ia.verify_asset("botc_tk148.dds", wrong_size, "token")
        self.assertTrue(any("尺寸为 64×64" in item for item in problems))
        self.assertTrue(any("应为 9344 字节" in item for item in problems))

    def test_verify_asset_accepts_derived_output(self) -> None:
        self.add_source_png(148)
        ia.derive_missing(SIMPLE_SCRIPT, self.index(set()), self.derived)
        self.assertEqual(
            ia.verify_asset(
                "botc_night148.dds", self.derived / "botc_night148.dds", "night"
            ),
            [],
        )

    # ---- role audit artwork 结论 ----

    def audit(self, artwork: dict, index: ia.AssetIndex):
        spec_path = self.root / "role_148.json"
        spec_path.write_text(
            json.dumps(spec_payload(artwork), ensure_ascii=False), encoding="utf-8"
        )
        return audit_spec(
            spec_path,
            self.script_path,
            None,
            set(),
            assets=index,
            token_roles=ia.parse_token_roles(SIMPLE_SCRIPT),
        )

    def test_audit_reports_missing_artwork_as_error(self) -> None:
        errors, _warnings = self.audit(
            {"role_icon": "botc_role148.dds", "night_icon": "botc_night148.dds"},
            self.index(set()),
        )
        self.assertTrue(any("botc_role148.dds 缺失" in error for error in errors))
        self.assertTrue(any("botc_night148.dds 缺失" in error for error in errors))

    def test_audit_treats_derivable_artwork_as_warning(self) -> None:
        self.add_source_png(148)
        errors, warnings = self.audit(
            {"role_icon": "botc_role148.dds", "night_icon": "botc_night148.dds"},
            self.index(set()),
        )
        self.assertFalse(any("botc_night148.dds" in error for error in errors))
        self.assertTrue(
            any("兜底派生" in warning and "botc_night148" in warning for warning in warnings)
        )

    def test_audit_accepts_dedicated_artwork(self) -> None:
        errors, warnings = self.audit(
            {
                "role_icon": "botc_role148.dds",
                "night_icon": "botc_night148.dds",
                "token_icons": ["botc_tk148.dds"],
            },
            self.index(
                {
                    "botc_role148.dds",
                    "botc_night148.dds",
                    "botc_tk148.dds",
                }
            ),
        )
        self.assertEqual(errors, [])
        self.assertFalse(any("botc_night148" in item for item in warnings))

    def test_audit_pending_artwork_is_warning_not_error(self) -> None:
        errors, warnings = self.audit(
            {
                "source": "本轮尚未提供图标：botc_role148.dds",
                "role_icon": "botc_role148.dds",
                "night_icon": "botc_night148.dds",
            },
            self.index(set()),
        )
        self.assertEqual(errors, [])
        self.assertTrue(any("素材待补" in warning for warning in warnings))

    def test_audit_unknown_base_map_does_not_error(self) -> None:
        errors, warnings = self.audit(
            {"role_icon": "botc_role000.dds", "night_icon": "botc_night000.dds"},
            self.index(None),
        )
        self.assertEqual(errors, [])
        self.assertFalse(any("botc_night000" in warning for warning in warnings))

    def test_audit_rejects_wrong_sized_dedicated_asset(self) -> None:
        (self.tracked / "botc_night148.dds").write_bytes(make_dds(64, 64))
        errors, _warnings = self.audit(
            {"night_icon": "botc_night148.dds"},
            self.index(set()),
        )
        self.assertTrue(any("尺寸为 64×64" in error for error in errors))

    def test_audit_token_icon_maps_to_bound_role(self) -> None:
        self.add_source_png(148)
        errors, warnings = self.audit(
            {"role_icon": "botc_role148.dds", "token_icons": ["botc_tk148.dds"]},
            self.index(set()),
        )
        self.assertFalse(any("botc_tk148.dds" in error for error in errors))
        self.assertTrue(any("botc_tk148" in warning for warning in warnings))

    def test_spec_without_artwork_is_compatible(self) -> None:
        spec_path = self.root / "role_148.json"
        payload = spec_payload({})
        payload.pop("artwork")
        spec_path.write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
        errors, _warnings = audit_spec(
            spec_path, self.script_path, None, set(), assets=self.index(set())
        )
        self.assertEqual(errors, [])

    # ---- P0：孤儿素材已删除且无人引用 ----

    def test_orphan_assets_removed_and_unreferenced(self) -> None:
        project = TOOL_ROOT.parent
        orphans = (
            "botc_tk149.dds",
            "botc_tk150.dds",
            "botc_tk156.dds",
            "botc_tk158.dds",
            "ui_sess_knob.dds",
            "ui_sess_track.dds",
        )
        for name in orphans:
            self.assertFalse((project / "assets" / "game" / name).exists(), name)
        for name in ("ui_sess_knob.png", "ui_sess_track.png"):
            self.assertFalse((project / "assets" / "source" / name).exists(), name)

        script = (project / "scripts" / "BOTC.galaxy").read_text(
            encoding="utf-8-sig"
        )
        for suffix in ("149", "150", "156", "158"):
            self.assertNotIn(f"botc_tk{suffix}.dds", script)
        self.assertNotIn("ui_sess_knob", script)
        self.assertNotIn("ui_sess_track", script)
        for spec_name in ("role_156_guide.json", "role_158_half_immortal.json"):
            spec = json.loads(
                (project / "roles" / spec_name).read_text(encoding="utf-8")
            )
            self.assertEqual(spec["artwork"]["token_icons"], [], spec_name)


    # ---- P1：DXT5 / BC3 压缩（显式开启） ----

    def test_dxt5_header_and_length(self) -> None:
        image = ia.decode_png(make_png(20, 10))
        night = ia.encode_dds_dxt5(image, 85)
        self.assertEqual(len(night), ia.DDS_HEADER_BYTES + 22 * 22 * 16)
        info = ia.dds_info(night)
        self.assertEqual(info.four_cc, "DXT5")
        self.assertEqual((info.width, info.height), (85, 85))
        self.assertEqual(info.payload_bytes, 22 * 22 * 16)
        self.assertEqual(night[:4], b"DDS ")
        self.assertEqual(struct.unpack_from("<I", night, 8)[0] & 0x80000, 0x80000)
        self.assertEqual(struct.unpack_from("<I", night, 20)[0], 22 * 22 * 16)
        self.assertEqual(struct.unpack_from("<I", night, 88)[0], 0)  # bit count
        self.assertEqual(night[84:88], b"DXT5")
        token = ia.encode_dds_dxt5(image, 48)
        self.assertEqual(len(token), ia.DDS_HEADER_BYTES + 12 * 12 * 16)

    def test_dxt5_roundtrip_colour_and_alpha(self) -> None:
        source = ia.Image(
            width=4,
            height=4,
            rgba=bytes((240, 60, 20, 255)) * 16,
        )
        decoded = ia.decode_dds(ia.encode_dds_dxt5(source, 4))
        self.assertEqual(len(decoded.rgba), 4 * 4 * 4)
        red, green, blue, alpha = decoded.rgba[0:4]
        self.assertLessEqual(abs(red - 240), 12)
        self.assertLessEqual(abs(green - 60), 12)
        self.assertLessEqual(abs(blue - 20), 12)
        self.assertEqual(alpha, 255)

    def test_dxt5_keeps_transparent_padding(self) -> None:
        image = ia.decode_png(make_png(20, 10))
        night = ia.encode_dds_dxt5(image, 85)
        decoded = ia.decode_dds(night)
        self.assertEqual(decoded.rgba[3], 0)  # 顶部留白仍是全透明
        middle = (42 * 85 + 42) * 4
        self.assertEqual(decoded.rgba[middle + 3], 255)

    def test_alpha_edge_report_flags_mixed_blocks(self) -> None:
        fitted = ia.fit_contain(ia.decode_png(make_png(20, 10)), 85)
        report = ia.alpha_edge_report(fitted)
        self.assertGreater(report.mixed_blocks, 0)
        self.assertGreater(report.transparent, 0)
        self.assertNotIn("无：", report.risk)

    def test_compress_writes_separate_directory_and_reports(self) -> None:
        self.add_source_png(148)
        result = ia.compress_derived_icons(
            SIMPLE_SCRIPT, self.index(set()), self.derived
        )
        members = [entry.member for entry in result.files]
        self.assertEqual(members, ["botc_night148.dds", "botc_tk148.dds"])
        self.assertTrue((self.derived / "dxt5" / "botc_night148.dds").is_file())
        self.assertFalse((self.derived / "botc_night148.dds").exists())
        night = result.files[0]
        self.assertEqual(night.uncompressed_bytes, ia.NIGHT_DDS_BYTES)
        self.assertLess(night.compressed_bytes, night.uncompressed_bytes)
        self.assertEqual(night.saving, "73%")
        self.assertTrue(night.edge.risk)

    # ---- P2：复用角色图（默认关闭，派生优先） ----

    def test_reuse_is_skipped_when_derivation_is_possible(self) -> None:
        self.add_source_png(148)
        (self.tracked / "botc_role148.dds").write_bytes(make_dds(16, 16))
        result = ia.reuse_role_icons(
            SIMPLE_SCRIPT, self.index(set()), self.derived
        )
        self.assertEqual(result.files, [])
        self.assertFalse((self.derived / "reuse").exists())

    def test_reuse_copies_role_dds_when_decode_fails(self) -> None:
        broken = make_dds(16, 16)[:200]
        (self.tracked / "botc_role148.dds").write_bytes(broken)
        result = ia.reuse_role_icons(
            SIMPLE_SCRIPT, self.index(set()), self.derived
        )
        members = [entry.member for entry in result.files]
        self.assertEqual(members, ["botc_night148.dds", "botc_tk148.dds"])
        reused = self.derived / "reuse" / "botc_night148.dds"
        self.assertEqual(reused.read_bytes(), broken)
        self.assertEqual(result.files[0].source_width, 16)
        self.assertEqual(result.files[0].target_size, 85)

    def test_reuse_does_not_touch_dedicated_assets(self) -> None:
        dedicated = self.tracked / "botc_night148.dds"
        original = make_dds(85, 85)
        dedicated.write_bytes(original)
        result = ia.reuse_role_icons(
            SIMPLE_SCRIPT, self.index({"botc_role148.dds"}), self.derived
        )
        self.assertNotIn("botc_night148.dds", [e.member for e in result.files])
        self.assertEqual(dedicated.read_bytes(), original)

    def test_build_entry_default_has_no_reuse(self) -> None:
        (self.tracked / "botc_role148.dds").write_bytes(make_dds(16, 16)[:200])
        payloads = ia.derive_for_build(
            SIMPLE_SCRIPT,
            set(),
            self.tracked,
            self.local,
            self.derived,
            source_root=self.source,
        )
        self.assertEqual(payloads, [])
        with_reuse = ia.derive_for_build(
            SIMPLE_SCRIPT,
            set(),
            self.tracked,
            self.local,
            self.derived,
            source_root=self.source,
            reuse=True,
        )
        self.assertIn(
            "botc_night148.dds", [member for member, _path in with_reuse]
        )

    # ---- P3：构建期图片 magic / 头部校验 ----

    def test_validate_rejects_lfs_pointer_and_empty(self) -> None:
        pointer = self.tracked / "botc_night148.dds"
        pointer.write_bytes(LFS_POINTER)
        message = ia.validate_image_payload("botc_night148.dds", pointer)
        self.assertIn("Git LFS 指针", message)
        self.assertIn("git lfs pull", message)

        empty = self.tracked / "botc_role148.dds"
        empty.write_bytes(b"")
        self.assertIn("空文件", ia.validate_image_payload("botc_role148.dds", empty))

    def test_validate_rejects_invalid_dds_and_png(self) -> None:
        bad_dds = self.tracked / "botc_tk148.dds"
        bad_dds.write_bytes(b"not a dds")
        self.assertIn(
            "不是有效 DDS", ia.validate_image_payload("botc_tk148.dds", bad_dds)
        )
        bad_png = self.source / "role_148_ogre.png"
        bad_png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 10)
        self.assertIn(
            "PNG", ia.validate_image_payload("role_148_ogre.png", bad_png)
        )

    def test_validate_accepts_valid_images(self) -> None:
        dds = self.tracked / "botc_night148.dds"
        dds.write_bytes(ia.encode_dds(ia.decode_png(make_png(8, 8)), 85))
        self.assertIsNone(ia.validate_image_payload("botc_night148.dds", dds))
        png = self.source / "role_148_ogre.png"
        png.write_bytes(make_png(8, 8))
        self.assertIsNone(ia.validate_image_payload("role_148_ogre.png", png))
        self.assertIsNone(
            ia.validate_image_payload("x.ogg", self.tracked / "missing.ogg")
        )

    def test_validate_rejects_truncated_dds(self) -> None:
        broken = self.tracked / "botc_night148.dds"
        broken.write_bytes(make_dds(85, 85)[:1000])
        message = ia.validate_image_payload("botc_night148.dds", broken)
        self.assertIn("截断", message)
        other = self.tracked / "audio.ogg"
        other.write_bytes(b"OggS")
        self.assertEqual(
            ia.validate_asset_payloads(
                [("botc_night148.dds", broken), ("audio.ogg", other)]
            ),
            [message],
        )


if __name__ == "__main__":
    unittest.main()
