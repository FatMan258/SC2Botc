"""DDS 图标兜底派生与盘点（纯标准库）。

规则：
- 缺 `botc_night<role>.dds` 时，用角色图派生 85×85、未压缩 BGRA 夜序图（29,028 字节）；
- 缺 `botc_tk<token>.dds` 时，用对应角色图派生 48×48 token 图（9,344 字节）；
- 专用素材优先，派生只补缺；派生文件写到 `work/derived_assets/`，不提交、不进 LFS。

token 图必须按 `g_tokIcon` / `g_tokRole` 映射到角色，不能按文件名后缀猜：
`g_tokRole[177] = 167`、`g_tokRole[220] = 177`、`g_tokRole[222/223] = 178`
这类后缀与角色号错位的槽位只有读表才能配对。
"""

from __future__ import annotations

import re
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from botc_config import (
    DERIVED_ASSETS_DIR,
    LOCAL_ASSETS_DIR,
    MAP_PATH,
    PROJECT_ROOT,
    SCRIPT_PATH,
    TRACKED_ASSETS_DIR,
)

NIGHT_SIZE = 85
TOKEN_SIZE = 48
DDS_HEADER_BYTES = 128
NIGHT_DDS_BYTES = DDS_HEADER_BYTES + NIGHT_SIZE * NIGHT_SIZE * 4
TOKEN_DDS_BYTES = DDS_HEADER_BYTES + TOKEN_SIZE * TOKEN_SIZE * 4

LFS_POINTER_PREFIX = b"version https://git-lfs.github.com/spec/"

# 143..146 是全员追忆占位身份；173 / 175 固定复用 130 的图标，不生成独立素材。
PLACEHOLDER_ROLES = frozenset({143, 144, 145, 146})
SHARED_ICON_ROLES = {173: 130, 175: 130}
CUSTOM_ROLE_MIN = 301
CUSTOM_ROLE_MAX = 500
DLC_ROLE_MIN = 501
DLC_ROLE_MAX = 1000

SOURCE_DIR = PROJECT_ROOT / "assets" / "source"

STATUS_LABELS = {
    "dedicated": "专用素材",
    "derived": "已派生",
    "derivable": "可由兜底派生",
    "blocked": "源图不可用",
    "unknown": "无法判定",
    "missing": "缺失且不可派生",
    "skipped": "无需派生",
}


class ImageError(ValueError):
    """图片无法解码（格式不支持、数据损坏或只是 LFS 指针）。"""


@dataclass(frozen=True)
class Image:
    width: int
    height: int
    rgba: bytes


@dataclass(frozen=True)
class DdsInfo:
    width: int
    height: int
    four_cc: str
    bit_count: int
    payload_bytes: int


@dataclass(frozen=True)
class IconItem:
    kind: str  # role / night / token
    member: str
    roles: tuple[int, ...] = ()


@dataclass
class AssetIndex:
    """素材层：基础地图 > assets/game > data/local_assets > 构建期派生。"""

    base_members: set[str] | None = None
    roots: list[tuple[str, Path]] = field(default_factory=list)
    source_root: Path | None = SOURCE_DIR
    lfs_notified: set[str] = field(default_factory=set)

    @property
    def base_known(self) -> bool:
        return self.base_members is not None

    def locate(self, member: str) -> tuple[str, Path | None] | None:
        key = normalize_member(member)
        if self.base_members is not None and key in self.base_members:
            return ("base", None)
        for layer, root in self.roots:
            path = Path(root) / member
            if path.is_file():
                return (layer, path)
        return None

    def has(self, member: str) -> bool:
        return self.locate(member) is not None


@dataclass
class DeriveResult:
    generated: list[tuple[str, Path]]
    skipped: list[tuple[str, str]]
    counts: dict[str, int]

    @property
    def generated_members(self) -> list[str]:
        return [member for member, _path in self.generated]


def normalize_member(member: str) -> str:
    return member.replace("/", "\\").lower()


def is_lfs_pointer_bytes(raw: bytes) -> bool:
    return raw.startswith(LFS_POINTER_PREFIX)


def is_lfs_pointer(path: Path) -> bool:
    try:
        with Path(path).open("rb") as handle:
            return is_lfs_pointer_bytes(handle.read(len(LFS_POINTER_PREFIX)))
    except OSError:
        return False


def role_icon_member(role: int) -> str:
    """与脚本 BOTC_IconName() 一致：小于 10 的角色号补一个 0。"""
    if role < 10:
        return f"botc_role0{role}.dds"
    return f"botc_role{role}.dds"


def night_icon_member(role: int) -> str:
    """与脚本 BOTC_NightIconName() 一致。"""
    if role < 10:
        return f"botc_night0{role}.dds"
    return f"botc_night{role}.dds"


def icon_base_role(role: int) -> int | None:
    """角色图实际用哪一个编号：占位 / 自定义 / DLC 没有独立素材。"""
    if role in SHARED_ICON_ROLES:
        return SHARED_ICON_ROLES[role]
    if role in PLACEHOLDER_ROLES:
        return None
    if CUSTOM_ROLE_MIN <= role <= CUSTOM_ROLE_MAX:
        return None
    if DLC_ROLE_MIN <= role <= DLC_ROLE_MAX:
        return None
    return role


# --------------------------------------------------------------------------
# PNG 解码
# --------------------------------------------------------------------------


def _paeth(left: int, above: int, corner: int) -> int:
    estimate = left + above - corner
    pa = abs(estimate - left)
    pb = abs(estimate - above)
    pc = abs(estimate - corner)
    if pa <= pb and pa <= pc:
        return left
    if pb <= pc:
        return above
    return corner


def _unfilter(
    filter_type: int, line: bytearray, prev: bytearray, bpp: int
) -> None:
    if filter_type == 0:
        return
    if filter_type == 1:
        for index in range(bpp, len(line)):
            line[index] = (line[index] + line[index - bpp]) & 0xFF
        return
    if filter_type == 2:
        for index in range(len(line)):
            line[index] = (line[index] + prev[index]) & 0xFF
        return
    if filter_type == 3:
        for index in range(len(line)):
            left = line[index - bpp] if index >= bpp else 0
            line[index] = (line[index] + ((left + prev[index]) >> 1)) & 0xFF
        return
    if filter_type == 4:
        for index in range(len(line)):
            left = line[index - bpp] if index >= bpp else 0
            corner = prev[index - bpp] if index >= bpp else 0
            line[index] = (
                line[index] + _paeth(left, prev[index], corner)
            ) & 0xFF
        return
    raise ImageError(f"PNG 过滤类型不支持：{filter_type}")


def decode_png(data: bytes) -> Image:
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ImageError("不是 PNG")
    position = 8
    header: tuple[int, ...] | None = None
    palette: bytes | None = None
    transparency: bytes | None = None
    payload = bytearray()
    while position + 8 <= len(data):
        length = struct.unpack(">I", data[position : position + 4])[0]
        chunk_type = data[position + 4 : position + 8]
        chunk = data[position + 8 : position + 8 + length]
        position += 12 + length
        if chunk_type == b"IHDR":
            header = struct.unpack(">IIBBBBB", chunk)
        elif chunk_type == b"PLTE":
            palette = chunk
        elif chunk_type == b"tRNS":
            transparency = chunk
        elif chunk_type == b"IDAT":
            payload += chunk
        elif chunk_type == b"IEND":
            break
    if header is None:
        raise ImageError("PNG 缺少 IHDR")
    width, height, depth, color_type, _compression, _filter, interlace = header
    if depth != 8:
        raise ImageError(f"PNG 位深不支持：{depth}")
    if interlace != 0:
        raise ImageError("PNG 隔行扫描不支持")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color_type)
    if channels is None:
        raise ImageError(f"PNG 颜色类型不支持：{color_type}")
    if color_type == 3 and palette is None:
        raise ImageError("PNG 调色板缺失")

    try:
        raw = zlib.decompress(bytes(payload))
    except zlib.error as error:
        raise ImageError(f"PNG 数据解压失败：{error}") from error

    stride = width * channels
    expected = (stride + 1) * height
    if len(raw) < expected:
        raise ImageError("PNG 像素数据不完整")

    rows: list[bytearray] = []
    previous = bytearray(stride)
    offset = 0
    for _row in range(height):
        filter_type = raw[offset]
        offset += 1
        line = bytearray(raw[offset : offset + stride])
        offset += stride
        _unfilter(filter_type, line, previous, channels)
        rows.append(line)
        previous = line

    out = bytearray(width * height * 4)
    for y, line in enumerate(rows):
        for x in range(width):
            source = x * channels
            target = (y * width + x) * 4
            if color_type == 0:
                gray = line[source]
                out[target : target + 4] = bytes((gray, gray, gray, 255))
            elif color_type == 4:
                gray = line[source]
                out[target : target + 4] = bytes(
                    (gray, gray, gray, line[source + 1])
                )
            elif color_type == 2:
                out[target : target + 4] = bytes(
                    line[source : source + 3] + b"\xff"
                )
            elif color_type == 6:
                out[target : target + 4] = bytes(line[source : source + 4])
            else:
                index = line[source]
                base = index * 3
                if palette is None or base + 2 >= len(palette):
                    raise ImageError("PNG 调色板索引越界")
                alpha = 255
                if transparency is not None and index < len(transparency):
                    alpha = transparency[index]
                out[target : target + 4] = bytes(
                    (palette[base], palette[base + 1], palette[base + 2], alpha)
                )
    return Image(width=width, height=height, rgba=bytes(out))


# --------------------------------------------------------------------------
# DDS 解码 / 编码
# --------------------------------------------------------------------------

_DDS_MAIN_HEADER = struct.Struct("<4sIIIIIII")


def _mask_shift(mask: int) -> tuple[int, int]:
    if mask == 0:
        return (0, 0)
    shift = 0
    while not (mask >> shift) & 1:
        shift += 1
    bits = 0
    value = mask >> shift
    while value & 1:
        bits += 1
        value >>= 1
    return (shift, bits)


def _extract(pixel: int, mask: int) -> int:
    shift, bits = _mask_shift(mask)
    if bits == 0:
        return 0
    return (pixel >> shift) & ((1 << bits) - 1)


def _scale_channel(value: int, bits: int) -> int:
    if bits == 8:
        return value
    maximum = (1 << bits) - 1
    return (value * 255 + maximum // 2) // maximum


def dds_info(data: bytes) -> DdsInfo:
    if len(data) < DDS_HEADER_BYTES or not data.startswith(b"DDS "):
        raise ImageError("不是 DDS")
    (
        _magic,
        size,
        _flags,
        height,
        width,
        _pitch,
        _depth,
        _mip,
    ) = _DDS_MAIN_HEADER.unpack_from(data, 0)
    if size != 124:
        raise ImageError("DDS 头长度异常")
    pf_size, _pf_flags, four_cc, bit_count, r_mask, g_mask, b_mask, a_mask = (
        struct.unpack_from("<IIIIIIII", data, 76)
    )
    if pf_size != 32:
        raise ImageError("DDS 像素格式长度异常")
    if four_cc:
        name = struct.pack("<I", four_cc).decode("ascii", "replace")
        if name not in {"DXT1", "DXT3", "DXT5"}:
            raise ImageError(f"DDS 压缩格式不支持：{name}")
        return DdsInfo(
            width=width,
            height=height,
            four_cc=name,
            bit_count=0,
            payload_bytes=len(data) - DDS_HEADER_BYTES,
        )
    if bit_count != 32 or not (r_mask and g_mask and b_mask):
        raise ImageError(f"DDS 像素格式不支持：{bit_count} 位")
    return DdsInfo(
        width=width,
        height=height,
        four_cc="",
        bit_count=bit_count,
        payload_bytes=len(data) - DDS_HEADER_BYTES,
    )


def _rgb565(value: int) -> tuple[int, int, int]:
    red = _scale_channel((value >> 11) & 0x1F, 5)
    green = _scale_channel((value >> 5) & 0x3F, 6)
    blue = _scale_channel(value & 0x1F, 5)
    return (red, green, blue)


def _decode_dxt(data: bytes, width: int, height: int, dxt5: bool) -> bytes:
    block_bytes = 16 if dxt5 else 8
    out = bytearray(width * height * 4)
    offset = DDS_HEADER_BYTES
    blocks_x = (width + 3) // 4
    blocks_y = (height + 3) // 4
    for block_y in range(blocks_y):
        for block_x in range(blocks_x):
            if offset + block_bytes > len(data):
                raise ImageError("DDS 像素数据不完整")
            block = data[offset : offset + block_bytes]
            offset += block_bytes
            colors = _dxt_color_table(
                block[8:16] if dxt5 else block[0:8], four_color=dxt5
            )
            alphas: list[int]
            if dxt5:
                alphas = _dxt5_alphas(block[0:8])
            else:
                alphas = [255] * 16
            for pixel in range(16):
                x = block_x * 4 + (pixel % 4)
                y = block_y * 4 + (pixel // 4)
                if x >= width or y >= height:
                    continue
                red, green, blue, color_alpha = colors[pixel]
                target = (y * width + x) * 4
                out[target : target + 4] = bytes(
                    (red, green, blue, color_alpha if not dxt5 else alphas[pixel])
                )
    return bytes(out)


def _dxt_color_table(
    block: bytes, four_color: bool = False
) -> list[tuple[int, int, int, int]]:
    value0, value1 = struct.unpack("<HH", block[0:4])
    palette = [
        (*_rgb565(value0), 255),
        (*_rgb565(value1), 255),
    ]
    if value0 > value1 or four_color:
        palette.append(
            (
                (2 * palette[0][0] + palette[1][0]) // 3,
                (2 * palette[0][1] + palette[1][1]) // 3,
                (2 * palette[0][2] + palette[1][2]) // 3,
                255,
            )
        )
        palette.append(
            (
                (palette[0][0] + 2 * palette[1][0]) // 3,
                (palette[0][1] + 2 * palette[1][1]) // 3,
                (palette[0][2] + 2 * palette[1][2]) // 3,
                255,
            )
        )
    else:
        palette.append(
            (
                (palette[0][0] + palette[1][0]) // 2,
                (palette[0][1] + palette[1][1]) // 2,
                (palette[0][2] + palette[1][2]) // 2,
                255,
            )
        )
        palette.append((0, 0, 0, 0))
    indices = struct.unpack("<I", block[4:8])[0]
    return [palette[(indices >> (2 * pixel)) & 0x3] for pixel in range(16)]


def _dxt5_alphas(block: bytes) -> list[int]:
    alpha0 = block[0]
    alpha1 = block[1]
    table = [alpha0, alpha1]
    if alpha0 > alpha1:
        for index in range(1, 7):
            table.append(
                ((7 - index) * alpha0 + index * alpha1) // 7
            )
    else:
        for index in range(1, 5):
            table.append(((5 - index) * alpha0 + index * alpha1) // 5)
        table.extend([0, 255])
    bits = int.from_bytes(block[2:8], "little")
    return [table[(bits >> (3 * pixel)) & 0x7] for pixel in range(16)]


def decode_dds(data: bytes) -> Image:
    info = dds_info(data)
    if info.four_cc:
        rgba = _decode_dxt(
            data, info.width, info.height, dxt5=info.four_cc == "DXT5"
        )
        return Image(width=info.width, height=info.height, rgba=rgba)
    _size, _flags, _four, _bits, r_mask, g_mask, b_mask, a_mask = (
        struct.unpack_from("<IIIIIIII", data, 76)
    )
    expected = info.width * info.height * 4
    if info.payload_bytes < expected:
        raise ImageError("DDS 像素数据不完整")
    out = bytearray(expected)
    source = DDS_HEADER_BYTES
    for index in range(info.width * info.height):
        pixel = struct.unpack_from("<I", data, source)[0]
        source += 4
        target = index * 4
        out[target] = _scale_channel(_extract(pixel, r_mask), _mask_shift(r_mask)[1])
        out[target + 1] = _scale_channel(
            _extract(pixel, g_mask), _mask_shift(g_mask)[1]
        )
        out[target + 2] = _scale_channel(
            _extract(pixel, b_mask), _mask_shift(b_mask)[1]
        )
        out[target + 3] = (
            _scale_channel(_extract(pixel, a_mask), _mask_shift(a_mask)[1])
            if a_mask
            else 255
        )
    return Image(width=info.width, height=info.height, rgba=bytes(out))


# --------------------------------------------------------------------------
# 缩放与编码
# --------------------------------------------------------------------------


def _resample(image: Image, width: int, height: int) -> Image:
    if width == image.width and height == image.height:
        return image
    source = image.rgba
    out = bytearray(width * height * 4)
    scale_x = image.width / width
    scale_y = image.height / height
    for y in range(height):
        source_y = (y + 0.5) * scale_y - 0.5
        y0 = max(0, min(image.height - 1, int(source_y)))
        y1 = max(0, min(image.height - 1, y0 + 1))
        fy = max(0.0, min(1.0, source_y - y0))
        for x in range(width):
            source_x = (x + 0.5) * scale_x - 0.5
            x0 = max(0, min(image.width - 1, int(source_x)))
            x1 = max(0, min(image.width - 1, x0 + 1))
            fx = max(0.0, min(1.0, source_x - x0))
            channels = [0.0, 0.0, 0.0, 0.0]
            for (sx, sy, weight) in (
                (x0, y0, (1 - fx) * (1 - fy)),
                (x1, y0, fx * (1 - fy)),
                (x0, y1, (1 - fx) * fy),
                (x1, y1, fx * fy),
            ):
                offset = (sy * image.width + sx) * 4
                alpha = source[offset + 3] / 255.0
                channels[0] += source[offset] * alpha * weight
                channels[1] += source[offset + 1] * alpha * weight
                channels[2] += source[offset + 2] * alpha * weight
                channels[3] += source[offset + 3] * weight
            target = (y * width + x) * 4
            alpha_out = channels[3]
            if alpha_out <= 0.0:
                out[target : target + 4] = b"\x00\x00\x00\x00"
                continue
            factor = 255.0 / alpha_out
            out[target] = max(0, min(255, int(channels[0] * factor + 0.5)))
            out[target + 1] = max(0, min(255, int(channels[1] * factor + 0.5)))
            out[target + 2] = max(0, min(255, int(channels[2] * factor + 0.5)))
            out[target + 3] = max(0, min(255, int(alpha_out + 0.5)))
    return Image(width=width, height=height, rgba=bytes(out))


def fit_contain(image: Image, size: int) -> Image:
    """等比缩放进正方形画布，留透明边，不拉伸。"""
    if image.width <= 0 or image.height <= 0:
        raise ImageError("图片尺寸非法")
    scale = min(size / image.width, size / image.height)
    target_width = max(1, min(size, int(round(image.width * scale))))
    target_height = max(1, min(size, int(round(image.height * scale))))
    scaled = _resample(image, target_width, target_height)
    canvas = bytearray(size * size * 4)
    offset_x = (size - target_width) // 2
    offset_y = (size - target_height) // 2
    row_bytes = target_width * 4
    for y in range(target_height):
        source = y * row_bytes
        target = ((y + offset_y) * size + offset_x) * 4
        canvas[target : target + row_bytes] = scaled.rgba[source : source + row_bytes]
    return Image(width=size, height=size, rgba=bytes(canvas))


def dds_header(width: int, height: int) -> bytes:
    flags = 0x1 | 0x2 | 0x4 | 0x8 | 0x1000
    pixel_format = struct.pack(
        "<IIIIIIII",
        32,
        0x1 | 0x40,
        0,
        32,
        0x00FF0000,
        0x0000FF00,
        0x000000FF,
        0xFF000000,
    )
    return (
        struct.pack(
            "<4sIIIIIII",
            b"DDS ",
            124,
            flags,
            height,
            width,
            width * 4,
            0,
            0,
        )
        + b"\x00" * 44
        + pixel_format
        + struct.pack("<IIIII", 0x1000, 0, 0, 0, 0)
    )


def encode_dds(image: Image, size: int) -> bytes:
    """未压缩 BGRA DDS，128 字节标准头；像素按 B,G,R,A 顺序写入。"""
    fitted = fit_contain(image, size)
    body = bytearray(size * size * 4)
    for index in range(size * size):
        source = index * 4
        target = index * 4
        body[target] = fitted.rgba[source + 2]
        body[target + 1] = fitted.rgba[source + 1]
        body[target + 2] = fitted.rgba[source]
        body[target + 3] = fitted.rgba[source + 3]
    return dds_header(size, size) + bytes(body)


# --------------------------------------------------------------------------
# DXT5 / BC3 压缩（P1：显式开启，默认不批量替换）
# --------------------------------------------------------------------------

DXT5_BLOCK_BYTES = 16
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
IMAGE_EXTENSIONS = {".dds", ".png"}


def dxt5_header(width: int, height: int) -> bytes:
    """DXT5 头：DDSD_LINEARSIZE，pitchOrLinearSize = 块数 × 16。"""
    blocks = ((width + 3) // 4) * ((height + 3) // 4)
    flags = 0x1 | 0x2 | 0x4 | 0x80000 | 0x1000
    pixel_format = (
        struct.pack("<II", 32, 0x4)
        + b"DXT5"
        + struct.pack("<IIIII", 0, 0, 0, 0, 0)
    )
    return (
        struct.pack(
            "<4sIIIIIII",
            b"DDS ",
            124,
            flags,
            height,
            width,
            blocks * 16,
            0,
            0,
        )
        + b"\x00" * 44
        + pixel_format
        + struct.pack("<IIIII", 0x1000, 0, 0, 0, 0)
    )


def _pack565(red: int, green: int, blue: int) -> int:
    return (
        (((red * 31 + 127) // 255) << 11)
        | (((green * 63 + 127) // 255) << 5)
        | ((blue * 31 + 127) // 255)
    )


def _dxt5_block(
    pixels: list[tuple[int, int, int]], alphas: list[int]
) -> bytes:
    """4×4 块：alpha 用 8 级插值，颜色端点只取不透明像素，降低透明边缘发暗。"""
    alpha0 = max(alphas)
    alpha1 = min(alphas)
    if alpha0 == alpha1:
        alpha_block = bytes((alpha0, alpha1, 0, 0, 0, 0, 0, 0))
    else:
        table = [alpha0, alpha1] + [
            ((7 - index) * alpha0 + index * alpha1) // 7
            for index in range(1, 7)
        ]
        bits = 0
        for index, alpha in enumerate(alphas):
            best = min(range(8), key=lambda slot: abs(table[slot] - alpha))
            bits |= best << (3 * index)
        alpha_block = bytes((alpha0, alpha1)) + bits.to_bytes(6, "little")

    solid = [
        pixel for pixel, alpha in zip(pixels, alphas) if alpha >= 8
    ] or pixels
    low = tuple(min(pixel[c] for pixel in solid) for c in range(3))
    high = tuple(max(pixel[c] for pixel in solid) for c in range(3))
    value0 = _pack565(*high)
    value1 = _pack565(*low)
    color0 = _rgb565(value0)
    color1 = _rgb565(value1)
    palette = [
        color0,
        color1,
        tuple((2 * color0[c] + color1[c]) // 3 for c in range(3)),
        tuple((color0[c] + 2 * color1[c]) // 3 for c in range(3)),
    ]
    bits = 0
    for index, pixel in enumerate(pixels):
        best = min(
            range(4),
            key=lambda slot: sum(
                (palette[slot][c] - pixel[c]) ** 2 for c in range(3)
            ),
        )
        bits |= best << (2 * index)
    return (
        alpha_block
        + struct.pack("<HH", value0, value1)
        + bits.to_bytes(4, "little")
    )


def encode_dds_dxt5(image: Image, size: int) -> bytes:
    """DXT5 / BC3 压缩 DDS：128 字节头 + 每 4×4 块 16 字节。"""
    fitted = fit_contain(image, size)
    source = fitted.rgba
    blocks = bytearray()
    for block_y in range(0, size, 4):
        for block_x in range(0, size, 4):
            pixels: list[tuple[int, int, int]] = []
            alphas: list[int] = []
            for row in range(4):
                for column in range(4):
                    x = min(size - 1, block_x + column)
                    y = min(size - 1, block_y + row)
                    offset = (y * size + x) * 4
                    pixels.append(
                        (source[offset], source[offset + 1], source[offset + 2])
                    )
                    alphas.append(source[offset + 3])
            blocks += _dxt5_block(pixels, alphas)
    return dxt5_header(size, size) + bytes(blocks)


@dataclass(frozen=True)
class AlphaEdge:
    transparent: int
    semi: int
    mixed_blocks: int
    risk: str


def alpha_edge_report(image: Image) -> AlphaEdge:
    """透明边缘风险：DXT5 的 alpha 只有 8 级，跨界块颜色也可能变暗。"""
    source = image.rgba
    transparent = 0
    semi = 0
    for index in range(image.width * image.height):
        alpha = source[index * 4 + 3]
        if alpha == 0:
            transparent += 1
        elif alpha < 255:
            semi += 1
    mixed = 0
    for block_y in range(0, image.height, 4):
        for block_x in range(0, image.width, 4):
            has_clear = False
            has_solid = False
            for row in range(min(4, image.height - block_y)):
                for column in range(min(4, image.width - block_x)):
                    offset = (
                        (block_y + row) * image.width + block_x + column
                    ) * 4
                    alpha = source[offset + 3]
                    if alpha == 0:
                        has_clear = True
                    else:
                        has_solid = True
            if has_clear and has_solid:
                mixed += 1
    if mixed == 0:
        risk = "无：没有跨透明边界的块"
    elif semi > transparent:
        risk = "高：半透明像素多，8 级 alpha 会有台阶"
    else:
        risk = "中：跨透明边界的块可能出现深色描边"
    return AlphaEdge(
        transparent=transparent, semi=semi, mixed_blocks=mixed, risk=risk
    )


def validate_image_payload(member: str, path: Path) -> str | None:
    """P3：构建期图片 magic / 头部校验；返回 None 表示通过。"""
    path = Path(path)
    if path.suffix.lower() not in IMAGE_EXTENSIONS:
        return None
    try:
        raw = path.read_bytes()
    except OSError as error:
        return f"{member}：无法读取（{error}）"
    if not raw:
        return f"{member}：空文件（0 字节），请重新导出或执行 git lfs pull"
    if is_lfs_pointer_bytes(raw):
        return (
            f"{member}：是 Git LFS 指针（{len(raw)} 字节），"
            "请先执行 git lfs pull 再构建"
        )
    if path.suffix.lower() == ".dds":
        try:
            info = dds_info(raw)
        except ImageError as error:
            return (
                f"{member}：不是有效 DDS（{error}），"
                "请重新导出或执行 git lfs pull"
            )
        blocks = ((info.width + 3) // 4) * ((info.height + 3) // 4)
        expected = blocks * 16 if info.four_cc else info.width * info.height * 4
        if info.payload_bytes != expected:
            return (
                f"{member}：DDS 数据 {info.payload_bytes} 字节与 "
                f"{info.width}×{info.height} 不符，文件可能被截断，请重新导出"
            )
        return None
    if not raw.startswith(PNG_SIGNATURE):
        return f"{member}：PNG magic 不正确，请重新导出或执行 git lfs pull"
    if len(raw) < 33 or raw[12:16] != b"IHDR":
        return f"{member}：PNG 缺少 IHDR，请重新导出"
    return None


def validate_asset_payloads(
    payloads: list[tuple[str, Path]]
) -> list[str]:
    problems: list[str] = []
    for member, path in payloads:
        message = validate_image_payload(member, path)
        if message:
            problems.append(message)
    return problems


# --------------------------------------------------------------------------
# 角色表 / token 表解析
# --------------------------------------------------------------------------


def parse_role_indices(script: str) -> list[int]:
    return sorted(
        {
            int(index)
            for index in re.findall(
                r'g_roleName\s*\[\s*(\d+)\s*\]\s*=\s*"', script
            )
        }
    )


def parse_token_roles(script: str) -> dict[str, frozenset[int]]:
    """token 图标文件名 → 绑定的角色集合（以脚本最后一次赋值为准）。

    不能按文件名后缀猜角色：`botc_tk177.dds` 绑 167（梼杌）、
    `botc_tk220.dds` 绑 177（天使）、`botc_tk223.dds` 绑 178（革命者）。
    """
    icons: dict[int, str] = {}
    for slot, name in re.findall(
        r'g_tokIcon\s*\[\s*(\d+)\s*\]\s*=\s*"([^"]*)"\s*;', script
    ):
        icons[int(slot)] = name
    roles: dict[int, int] = {}
    for slot, role in re.findall(
        r"g_tokRole\s*\[\s*(\d+)\s*\]\s*=\s*(-?\d+)\s*;", script
    ):
        roles[int(slot)] = int(role)
    mapping: dict[str, set[int]] = {}
    for slot, name in icons.items():
        if not name:
            continue
        role = roles.get(slot, -1)
        if role < 0:
            continue
        mapping.setdefault(name.lower(), set()).add(role)
    return {
        name: frozenset(values) for name, values in sorted(mapping.items())
    }


def collect_items(script: str) -> list[IconItem]:
    """盘点对象：角色图、夜序图、token 图（同一文件只列一次）。"""
    items: list[IconItem] = []
    seen: set[tuple[str, str]] = set()
    for role in parse_role_indices(script):
        if role in SHARED_ICON_ROLES:
            continue
        for kind, member in (
            ("role", role_icon_member(role)),
            ("night", night_icon_member(role)),
        ):
            key = (kind, member.lower())
            if key in seen:
                continue
            seen.add(key)
            items.append(IconItem(kind=kind, member=member, roles=(role,)))
    for member, roles in parse_token_roles(script).items():
        key = ("token", member)
        if key in seen:
            continue
        seen.add(key)
        items.append(
            IconItem(kind="token", member=member, roles=tuple(sorted(roles)))
        )
    return items


# --------------------------------------------------------------------------
# 素材定位、解码与状态判定
# --------------------------------------------------------------------------


def build_asset_index(
    map_path: Path | None,
    warnings: list[str] | None = None,
    *,
    tracked_root: Path | None = None,
    local_root: Path | None = None,
    derived_root: Path | None = None,
    source_root: Path | None = None,
) -> AssetIndex:
    """按优先级建立素材索引；基础地图读不出时按「未知」处理，不中断审计。"""
    warnings = warnings if warnings is not None else []
    base_members: set[str] | None = None
    if map_path is None:
        warnings.append("未提供 --map，跳过地图资源核对")
    else:
        try:
            from stormlib_mpq import MPQArchive

            with MPQArchive(Path(map_path), writable=False) as archive:
                base_members = {
                    normalize_member(name) for name in archive.listfile()
                }
        except Exception as error:  # noqa: BLE001 - 环境差异需要降级而不是崩溃
            warnings.append(
                f"无法读取地图资源（{error}），基础地图按未知处理"
            )
            base_members = None
        else:
            if not base_members:
                warnings.append("地图内没有可用资源清单，基础地图按未知处理")
                base_members = None
    roots = [
        ("tracked", Path(tracked_root or TRACKED_ASSETS_DIR)),
        ("local", Path(local_root or LOCAL_ASSETS_DIR)),
        ("derived", Path(derived_root or DERIVED_ASSETS_DIR)),
    ]
    return AssetIndex(
        base_members=base_members,
        roots=roots,
        source_root=Path(source_root) if source_root else SOURCE_DIR,
    )


def find_role_source(role: int, index: AssetIndex) -> Path | None:
    base = icon_base_role(role)
    if base is None or index.source_root is None:
        return None
    root = Path(index.source_root)
    if not root.is_dir():
        return None
    for pattern in (f"role_{base:03d}_*.png", f"role_{base}_*.png"):
        for path in sorted(root.glob(pattern)):
            if path.is_file():
                return path
    return None


def find_role_dds(role: int, index: AssetIndex) -> Path | None:
    base = icon_base_role(role)
    if base is None:
        return None
    member = role_icon_member(base)
    located = index.locate(member)
    if located is None or located[1] is None:
        return None
    return located[1]


def load_role_image(
    role: int, index: AssetIndex
) -> tuple[Image | None, str]:
    """角色图来源：assets/source 原图优先，其次 assets/game 的 botc_role<id>.dds。"""
    source = find_role_source(role, index)
    if source is not None:
        raw = source.read_bytes()
        if is_lfs_pointer_bytes(raw):
            return (None, f"{source.name} 是 Git LFS 指针，未拉取真实素材")
        try:
            return (decode_png(raw), source.name)
        except ImageError as error:
            return (None, f"{source.name} 解码失败：{error}")
    dds = find_role_dds(role, index)
    if dds is not None:
        raw = dds.read_bytes()
        if is_lfs_pointer_bytes(raw):
            return (None, f"{dds.name} 是 Git LFS 指针，未拉取真实素材")
        try:
            return (decode_dds(raw), dds.name)
        except ImageError as error:
            return (None, f"{dds.name} 解码失败：{error}")
    return (None, "没有可用的角色图")


def resolve_item(item: IconItem, index: AssetIndex) -> tuple[str, str]:
    """返回 (状态, 说明)。状态见 STATUS_LABELS。"""
    located = index.locate(item.member)
    if located is not None:
        layer, path = located
        if layer == "derived":
            return ("derived", f"{path}")
        if path is not None and is_lfs_pointer(path):
            return ("dedicated", f"{layer}（Git LFS 指针，未拉取）")
        return ("dedicated", layer)
    if item.kind == "role":
        eligible = [role for role in item.roles if icon_base_role(role) is not None]
        if not eligible:
            return ("skipped", "占位 / 自定义 / DLC 角色没有独立角色图")
        reasons = []
        for role in eligible:
            image, reason = load_role_image(role, index)
            if image is not None:
                return ("missing", f"角色图 {reason} 存在但未生成 DDS")
            reasons.append(reason)
        if any("Git LFS" in reason for reason in reasons):
            return ("blocked", "；".join(reasons))
        if not index.base_known:
            return ("unknown", "基础地图不可读，无法判定")
        return ("missing", "；".join(reasons))
    eligible = [role for role in item.roles if icon_base_role(role) is not None]
    if not eligible:
        return ("skipped", "通用 / 空图标 token，不生成独立素材")
    reasons = []
    for role in eligible:
        image, reason = load_role_image(role, index)
        if image is not None:
            return ("derivable", f"角色 {role} 图（{reason}）")
        reasons.append(f"角色 {role}：{reason}")
    if any("Git LFS" in reason for reason in reasons):
        return ("blocked", "；".join(reasons))
    if not index.base_known:
        return ("unknown", "基础地图不可读，无法判定")
    return ("missing", "；".join(reasons))


def verify_asset(member: str, path: Path, kind: str) -> list[str]:
    """尺寸 / 格式 / 字节数核对；返回问题列表（空 = 通过）。"""
    raw = path.read_bytes()
    if is_lfs_pointer_bytes(raw):
        return [f"{member} 是 Git LFS 指针，未拉取真实素材"]
    try:
        info = dds_info(raw)
    except ImageError as error:
        return [f"{member} 不是有效 DDS：{error}"]
    problems: list[str] = []
    expected = {
        "night": (NIGHT_SIZE, NIGHT_SIZE, NIGHT_DDS_BYTES),
        "token": (TOKEN_SIZE, TOKEN_SIZE, TOKEN_DDS_BYTES),
    }.get(kind)
    if expected is not None:
        width, height, size = expected
        if (info.width, info.height) != (width, height):
            problems.append(
                f"{member} 尺寸为 {info.width}×{info.height}，应为 {width}×{height}"
            )
        if len(raw) != size:
            problems.append(f"{member} 为 {len(raw)} 字节，应为 {size} 字节")
        if info.four_cc:
            problems.append(f"{member} 为压缩格式 {info.four_cc}，应为未压缩 BGRA")
        elif info.bit_count != 32:
            problems.append(f"{member} 为 {info.bit_count} 位，应为 32 位 BGRA")
    return problems


# --------------------------------------------------------------------------
# 盘点与派生
# --------------------------------------------------------------------------


def inventory(
    script: str, index: AssetIndex
) -> list[tuple[IconItem, str, str]]:
    return [
        (item, *resolve_item(item, index)) for item in collect_items(script)
    ]


def note_once(
    index: AssetIndex, key: str, message: str, warnings: list[str]
) -> None:
    """同一类环境问题（如 LFS 未拉取）在一次审计里只提示一次。"""
    if key in index.lfs_notified:
        return
    index.lfs_notified.add(key)
    warnings.append(message)


@dataclass
class CompressedIcon:
    member: str
    path: Path
    source: str
    target_size: int
    source_bytes: int
    uncompressed_bytes: int
    compressed_bytes: int
    edge: AlphaEdge

    @property
    def saving(self) -> str:
        if not self.uncompressed_bytes:
            return "—"
        ratio = 1 - self.compressed_bytes / self.uncompressed_bytes
        return f"{ratio:.0%}"


@dataclass
class CompressResult:
    files: list[CompressedIcon]
    skipped: list[tuple[str, str]]


def compress_derived_icons(
    script: str, index: AssetIndex, out_dir: Path
) -> CompressResult:
    """P1：把「本来要派生的」夜序 / token 图额外压成 DXT5，默认不替换未压缩派生。"""
    files: list[CompressedIcon] = []
    skipped: list[tuple[str, str]] = []
    out_dir = Path(out_dir)
    for item in collect_items(script):
        if item.kind not in {"night", "token"}:
            skipped.append((item.member, "角色图不参与压缩派生"))
            continue
        status, detail = resolve_item(item, index)
        if status not in {"derivable", "derived"}:
            skipped.append((item.member, f"{STATUS_LABELS[status]}：{detail}"))
            continue
        image = None
        used = ""
        for role in item.roles:
            image, reason = load_role_image(role, index)
            if image is not None:
                used = reason
                break
        if image is None:
            skipped.append((item.member, "没有可解码的角色图"))
            continue
        size = TOKEN_SIZE if item.kind == "token" else NIGHT_SIZE
        data = encode_dds_dxt5(image, size)
        target = out_dir / "dxt5" / item.member
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        source_bytes = 0
        for role in item.roles:
            path = find_role_source(role, index) or find_role_dds(role, index)
            if path is not None:
                source_bytes = path.stat().st_size
                break
        files.append(
            CompressedIcon(
                member=item.member,
                path=target,
                source=used,
                target_size=size,
                source_bytes=source_bytes,
                uncompressed_bytes=(
                    TOKEN_DDS_BYTES if item.kind == "token" else NIGHT_DDS_BYTES
                ),
                compressed_bytes=len(data),
                edge=alpha_edge_report(fit_contain(image, size)),
            )
        )
    return CompressResult(files=files, skipped=skipped)


@dataclass
class ReusedIcon:
    member: str
    path: Path
    source: str
    source_width: int
    source_height: int
    target_size: int


@dataclass
class ReuseResult:
    files: list[ReusedIcon]
    skipped: list[tuple[str, str]]


def reuse_role_icons(
    script: str, index: AssetIndex, out_dir: Path
) -> ReuseResult:
    """P2：派生不可用时，直接复制角色 DDS 顶替缺失的夜序 / token 图。

    优先级低于派生（派生能解码就优先等比缩放）；默认关闭，因为 SC2 图片控件
    只裁剪不缩放，256×256 塞进 85×85 / 48×48 会只显示中心一小块。
    """
    files: list[ReusedIcon] = []
    skipped: list[tuple[str, str]] = []
    out_dir = Path(out_dir)
    for item in collect_items(script):
        if item.kind not in {"night", "token"}:
            skipped.append((item.member, "角色图不参与复用"))
            continue
        status, detail = resolve_item(item, index)
        if status in {"dedicated", "derived", "derivable"}:
            skipped.append((item.member, "已有专用 / 可派生素材，不覆盖"))
            continue
        if status == "skipped":
            skipped.append((item.member, f"{STATUS_LABELS[status]}：{detail}"))
            continue
        reused = None
        for role in item.roles:
            dds = find_role_dds(role, index)
            if dds is None:
                continue
            raw = dds.read_bytes()
            if is_lfs_pointer_bytes(raw):
                continue
            try:
                info = dds_info(raw)
            except ImageError:
                continue
            reused = (dds, info)
            break
        if reused is None:
            skipped.append((item.member, "没有可复制的角色 DDS"))
            continue
        dds, info = reused
        target = out_dir / "reuse" / item.member
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(dds.read_bytes())
        size = TOKEN_SIZE if item.kind == "token" else NIGHT_SIZE
        files.append(
            ReusedIcon(
                member=item.member,
                path=target,
                source=dds.name,
                source_width=info.width,
                source_height=info.height,
                target_size=size,
            )
        )
    return ReuseResult(files=files, skipped=skipped)


def derive_for_build(
    script: str,
    base_members: set[str],
    tracked_root: Path | None,
    local_root: Path | None,
    out_dir: Path,
    source_root: Path | None = None,
    compress: bool = False,
    reuse: bool = False,
) -> list[tuple[str, Path]]:
    """构建期入口：基础地图 / 仓库 / 本地素材都没有的图标才派生。

    compress=True 用 DXT5 替代未压缩派生；reuse=True 在派生不出时复制角色图。
    """
    index = AssetIndex(
        base_members={normalize_member(name) for name in base_members},
        roots=[
            ("tracked", Path(tracked_root or TRACKED_ASSETS_DIR)),
            ("local", Path(local_root or LOCAL_ASSETS_DIR)),
        ],
        source_root=Path(source_root) if source_root else SOURCE_DIR,
    )
    payloads = derive_missing(script, index, out_dir, compress=compress).generated
    if reuse:
        occupied = {member.lower() for member, _path in payloads}
        for entry in reuse_role_icons(script, index, out_dir).files:
            if entry.member.lower() in occupied:
                continue
            payloads.append((entry.member, entry.path))
    return payloads


def derive_missing(
    script: str,
    index: AssetIndex,
    out_dir: Path,
    compress: bool = False,
) -> DeriveResult:
    """只在专用素材缺失且角色图可用时写文件；已存在的派生文件按同样规则重算。"""
    generated: list[tuple[str, Path]] = []
    skipped: list[tuple[str, str]] = []
    counts: dict[str, int] = {}
    out_dir = Path(out_dir)
    for item in collect_items(script):
        status, detail = resolve_item(item, index)
        counts[status] = counts.get(status, 0) + 1
        if status not in {"derivable", "derived"}:
            skipped.append((item.member, f"{STATUS_LABELS[status]}：{detail}"))
            continue
        image = None
        for role in item.roles:
            image, _reason = load_role_image(role, index)
            if image is not None:
                break
        if image is None:
            skipped.append((item.member, "没有可解码的角色图"))
            continue
        size = TOKEN_SIZE if item.kind == "token" else NIGHT_SIZE
        data = encode_dds_dxt5(image, size) if compress else encode_dds(image, size)
        target = out_dir / item.member
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        generated.append((item.member, target))
        counts[status] = counts.get(status, 0) - 1
        counts["generated"] = counts.get("generated", 0) + 1
    return DeriveResult(generated=generated, skipped=skipped, counts=counts)


def icon_main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="botc.py icons", description="盘点 / 派生角色图标兜底素材"
    )
    parser.add_argument("--script", type=Path, default=SCRIPT_PATH)
    parser.add_argument("--map", type=Path, default=MAP_PATH)
    parser.add_argument("--assets", type=Path, default=TRACKED_ASSETS_DIR)
    parser.add_argument("--local-assets", type=Path, default=LOCAL_ASSETS_DIR)
    parser.add_argument("--source", type=Path, default=SOURCE_DIR)
    parser.add_argument("--out", type=Path, default=DERIVED_ASSETS_DIR)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="真正写入派生文件；默认只盘点、不写文件",
    )
    parser.add_argument(
        "--compress",
        action="store_true",
        help="额外输出 DXT5 压缩版派生图标（写入 <out>/dxt5，不替换默认未压缩派生）",
    )
    parser.add_argument(
        "--reuse-role-image",
        action="store_true",
        help="派生不可用时复制角色 DDS 顶替缺失的夜序 / token 图（默认关闭）",
    )
    args = parser.parse_args(argv)

    script = Path(args.script).read_text(encoding="utf-8-sig")
    warnings: list[str] = []
    index = build_asset_index(
        args.map,
        warnings,
        tracked_root=args.assets,
        local_root=args.local_assets,
        derived_root=args.out,
        source_root=args.source,
    )
    for warning in warnings:
        print(f"WARN  {warning}")

    if args.compress:
        result = compress_derived_icons(script, index, args.out)
        for entry in result.files:
            print(
                f"压缩  {entry.member}：{entry.source} → DXT5 "
                f"{entry.target_size}×{entry.target_size}，"
                f"{entry.uncompressed_bytes} → {entry.compressed_bytes} 字节"
                f"（省 {entry.saving}），原图 {entry.source_bytes} 字节；"
                f"透明边缘风险{entry.edge.risk}"
                f"（半透明 {entry.edge.semi} 像素、跨界块 {entry.edge.mixed_blocks}）"
            )
        for member, reason in result.skipped:
            print(f"跳过  {member}：{reason}")
        print(
            f"压缩完成：{len(result.files)} 个，跳过 {len(result.skipped)} 个；"
            "未替换默认派生或专用素材"
        )
        return 0

    if args.reuse_role_image:
        result = reuse_role_icons(script, index, args.out)
        for entry in result.files:
            visible = (entry.target_size / max(entry.source_width, 1)) ** 2
            print(
                f"复用  {entry.member}：{entry.source} "
                f"{entry.source_width}×{entry.source_height} → "
                f"控件 {entry.target_size}×{entry.target_size}；"
                f"只裁剪不缩放，约保留 {visible:.0%} 画面，"
                "且无 mipmap（缩小时可能发虚）"
            )
        for member, reason in result.skipped:
            print(f"跳过  {member}：{reason}")
        print(
            f"复用完成：{len(result.files)} 个，跳过 {len(result.skipped)} 个；"
            "默认构建仍优先派生，专用素材不受影响"
        )
        return 0

    if args.apply:
        result = derive_missing(script, index, args.out)
        for member, path in result.generated:
            print(
                f"生成  {member}（{path.stat().st_size} 字节） -> {path}"
            )
        for member, reason in result.skipped:
            print(f"跳过  {member}：{reason}")
        print(f"派生完成：{len(result.generated)} 个，跳过 {len(result.skipped)} 个")
        return 0

    rows = inventory(script, index)
    counts: dict[str, int] = {}
    lfs_count = 0
    for item, status, _detail in rows:
        counts[f"{item.kind}/{status}"] = counts.get(f"{item.kind}/{status}", 0) + 1
        if status != "dedicated":
            continue
        located = index.locate(item.member)
        if located is not None and located[1] is not None and is_lfs_pointer(located[1]):
            lfs_count += 1
    if lfs_count:
        print(
            f"WARN  {lfs_count} 个专用素材是 Git LFS 指针（未拉取真实素材），"
            "未核尺寸 / 格式 / 字节数"
        )
    for kind, label in (("role", "角色图"), ("night", "夜序图"), ("token", "token 图")):
        detail = "、".join(
            f"{STATUS_LABELS[status]} {counts[f'{kind}/{status}']}"
            for status in STATUS_LABELS
            if counts.get(f"{kind}/{status}")
        )
        print(f"{label}：{detail or '无'}")
    for item, status, detail in rows:
        if status in {"dedicated", "skipped"}:
            continue
        print(f"{STATUS_LABELS[status]}  {item.member}：{detail}")
    print(f"合计：{sum(counts.values())} 个图标文件")
    return 0
