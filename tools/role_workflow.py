from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from botc_config import ROLE_SPEC_DIR, SCRIPT_PATH, require_file
from icon_assets import (
    AssetIndex,
    IconItem,
    build_asset_index,
    is_lfs_pointer,
    note_once,
    parse_token_roles,
    resolve_item,
    verify_asset,
)


TEAM_CODES = {
    "townsfolk": 0,
    "outsider": 1,
    "minion": 2,
    "demon": 3,
    "legend": 4,
    "journey": 5,
}
ALIGN_CODES = {"good": 0, "evil": 1}
ACTION_CODES = {
    "passive": 0,
    "every_night": 1,
    "second_night_plus": 2,
    "public_trigger": 3,
    "triggered": 4,
    "first_night": 5,
    "conditional": 6,
}

# 两张官方夜序表：位次只登记在 BOTC_GrimInitData()，同一索引只能出现一次。
NIGHT_ORDER_FIELDS = ("g_noAllFirst", "g_noAllOther")


def default_spec(index: int, name: str, team: str, alignment: str) -> dict:
    return {
        "schema_version": 2,
        "index": index,
        "name": name,
        "name_en": None,
        "team": team,
        "alignment": alignment,
        "text": "TODO",
        "lore": "TODO",
        "timing": "passive",
        "frequency": "always",
        "action": "passive",
        "target_count": 0,
        "target": {
            "kind": "none",
            "count": 0,
            "living": False,
            "allow_self": False,
            "allow_repeat": True,
        },
        "script": [],
        "collection": None,
        "ability_categories": [],
        "artwork": {
            "source": "TODO",
            "role_icon": f"botc_role{index}.dds",
            "night_icon": f"botc_night{index}.dds",
            "token_icons": [],
        },
        "night_order": None,
        "tokens": [],
        "jinxes": [],
        "effects": [
            {
                "kind": "custom",
                "id": "TODO",
                "notes": "按一句话能力拆成具体效果后再实现",
            }
        ],
        "randomness": {"declared": False, "notes": ""},
        "implementation": {
            "required_functions": [],
            "required_symbols": [],
            "state_fields": [],
            "reset_points": [],
        },
        "tests": [
            "正常流程：能力按文本结算",
            "中毒和醉酒时面板可打开，按规则决定是否生效",
            "换座位后目标选择和确认仍然有效",
            "换说书人只读取新的真值行",
            "第二局不会残留状态和 token",
        ],
    }


def create_spec(
    output: Path,
    index: int,
    name: str,
    team: str,
    alignment: str,
    force: bool,
    script_path: Path,
) -> Path:
    if team not in TEAM_CODES:
        raise ValueError(f"未知阵营：{team}")
    if alignment not in ALIGN_CODES:
        raise ValueError(f"未知阵营倾向：{alignment}")
    if index < 0:
        raise ValueError("角色索引不能小于 0")
    if output.exists() and not force:
        raise FileExistsError(f"规格已存在：{output}")
    script = require_file(Path(script_path), "Galaxy 脚本").read_text(
        encoding="utf-8-sig"
    )
    if _assignment(script, "g_roleName", index) is not None and not force:
        raise ValueError(f"角色索引 {index} 已在脚本中使用；确认要复用时加 --force")

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(
            default_spec(index, name, team, alignment),
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return output


def list_roles(script_path: Path) -> int:
    script = require_file(Path(script_path), "Galaxy 脚本").read_text(
        encoding="utf-8-sig"
    )
    pattern = re.compile(r"g_roleName\s*\[\s*(\d+)\s*\]\s*=\s*\"((?:[^\"\\]|\\.)*)\"")
    roles = sorted((int(index), name) for index, name in pattern.findall(script))
    for index, name in roles:
        print(f"{index:3d}  {name}")
    used = {index for index, _ in roles}
    next_index = 0
    while next_index in used:
        next_index += 1
    print(f"NEXT      : {next_index}")
    print(f"MAX       : {max(used, default=-1)}")
    return 0


def _assignments(script: str, field: str, index: int) -> list[str]:
    """同一索引的全部赋值（按脚本出现顺序）。

    覆盖式写法（先写一张、后面再整段覆盖）在脚本里曾经把夜序表写了两遍，
    只取第一条会把已失效的旧值当成真值，所以这里必须保留全部。
    """
    pattern = rf"\b{re.escape(field)}\s*\[\s*{index}\s*\]\s*=\s*([^;]+);"
    return [match.group(1).strip() for match in re.finditer(pattern, script)]


def _assignment(script: str, field: str, index: int) -> str | None:
    """取最后一次赋值 = 运行时实际生效值；没有赋值返回 None。"""
    values = _assignments(script, field, index)
    return values[-1] if values else None


# 规格在 artwork.source / prompt 里明确写明素材待补时，缺图只报 warning，
# 不让「179..181 图标尚未入库」这类已知状态把 role audit 的整体门禁打红。
PENDING_ARTWORK_MARKERS = ("尚未提供", "未入库", "待补", "TODO")


def _declares_pending_artwork(artwork: dict) -> bool:
    text = " ".join(
        str(artwork.get(key) or "") for key in ("source", "prompt")
    )
    return any(marker in text for marker in PENDING_ARTWORK_MARKERS)


def _audit_artwork(
    index: int,
    spec: dict,
    assets: AssetIndex,
    token_roles: dict[str, frozenset[int]],
    errors: list[str],
    warnings: list[str],
) -> None:
    """按规格 artwork 核对角色图 / 夜序图 / token 图。

    结论三分：有专用素材（并核尺寸 / 格式 / 字节数）、可由兜底派生（只告警）、
    确实缺失且不可派生（error，规格注明待补时降为 warning）。
    """
    artwork = spec.get("artwork")
    if not isinstance(artwork, dict):
        return
    pending = _declares_pending_artwork(artwork)
    targets: list[tuple[str, str, tuple[int, ...], str]] = []
    role_icon = artwork.get("role_icon")
    if role_icon:
        targets.append(("角色图", str(role_icon), (index,), "role"))
    night_icon = artwork.get("night_icon")
    if night_icon:
        targets.append(("夜序图", str(night_icon), (index,), "night"))
    token_icons = artwork.get("token_icons") or []
    if isinstance(token_icons, list):
        for name in token_icons:
            if not name:
                continue
            member = str(name)
            targets.append(
                (
                    "token 图",
                    member,
                    token_roles.get(member.lower(), ()),
                    "token",
                )
            )

    for label, member, roles, kind in targets:
        item = IconItem(kind=kind, member=member, roles=roles)
        status, detail = resolve_item(item, assets)
        if status in {"dedicated", "derived"}:
            located = assets.locate(member)
            path = located[1] if located else None
            if path is None:
                continue  # 基础地图内成员：构建后由 inspect 核对
            if is_lfs_pointer(path):
                note_once(
                    assets,
                    "lfs-tracked",
                    "assets/game 等目录存在 Git LFS 指针（未拉取真实素材），"
                    "本轮跳过图标尺寸 / 格式 / 字节数核验",
                    warnings,
                )
                continue
            for problem in verify_asset(member, path, kind):
                errors.append(f"{label}：{problem}")
        elif status == "derivable":
            warnings.append(
                f"{label} {member} 缺失，构建期会用角色图兜底派生（{detail}）"
            )
        elif status == "blocked":
            note_once(
                assets,
                "lfs-source",
                f"{label} {member} 的角色源图是 Git LFS 指针（未拉取真实素材），"
                "兜底派生暂不生成",
                warnings,
            )
        elif status == "missing":
            message = f"{label} {member} 缺失且不可兜底派生（{detail}）"
            if pending:
                warnings.append(message + "；规格 artwork.source 已注明素材待补")
            else:
                errors.append(message)
        # derived / unknown / skipped：无需处理


def audit_spec(
    spec_path: Path,
    script_path: Path,
    map_path: Path | None,
    resources: set[str] | None = None,
    assets: AssetIndex | None = None,
    token_roles: dict[str, frozenset[int]] | None = None,
) -> tuple[list[str], list[str]]:
    spec_path = require_file(Path(spec_path), "角色规格")
    script_path = require_file(Path(script_path), "Galaxy 脚本")
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    script = script_path.read_text(encoding="utf-8-sig")

    index = int(spec["index"])
    name = str(spec["name"])
    team = str(spec["team"])
    alignment = str(spec["alignment"])
    action = str(spec["action"])
    target_count = int(spec.get("target_count", 0))
    errors: list[str] = []
    warnings: list[str] = []
    if assets is None:
        assets = build_asset_index(map_path, warnings)
    if resources is None:
        resources = assets.base_members or set()

    init_body = _grim_init_body(script) or script

    def scalar(field: str) -> str | None:
        """角色标量只读 BOTC_GrimInitData() 里的登记，同一索引取末值。

        运行期改写（疯子 38 复制恶魔目标数、利维坦 127 的相克开关）不是规格真值，
        既不参与比对也不报重复；初始化里若同一索引写了两次不同的值，
        说明存在被覆盖的死赋值，取末值并报警告。
        """
        values = _assignments(init_body, field, index)
        if not values:
            # g_roleKey 这类表不在 BOTC_GrimInitData() 里登记，退回全脚本，
            # 否则会被误判成「缺少赋值」。
            values = _assignments(script, field, index)
        if len(set(values)) > 1:
            warnings.append(
                f"{field}[{index}] 在 BOTC_GrimInitData() 里被赋值 {len(values)} 次且值不同"
                f"（{', '.join(values)}），已按最后一次 {values[-1]} 核对；请删掉被覆盖的那条"
            )
        return values[-1] if values else None

    role_name = scalar("g_roleName")
    if role_name != json.dumps(name, ensure_ascii=False):
        errors.append(f"g_roleName[{index}] 应为 \"{name}\"，实际为 {role_name}")

    expected_team = TEAM_CODES.get(team, -999)
    actual_team = _role_teams(script).get(index)
    if actual_team != expected_team:
        errors.append(
            f"g_roleTeam[{index}] 应为 {expected_team}，实际为 {actual_team}"
        )
    expected_align = ALIGN_CODES.get(alignment, -999)
    actual_align = _role_aligns(script).get(index)
    if actual_align != expected_align:
        errors.append(
            f"g_roleAlign[{index}] 应为 {expected_align}，实际为 {actual_align}"
        )

    expected_targets = str(target_count)
    actual_targets = scalar("g_roleTargets")
    if actual_targets not in (None, expected_targets):
        errors.append(f"g_roleTargets[{index}] 应为 {expected_targets}，实际为 {actual_targets}")
    elif actual_targets is None and expected_targets != "0":
        errors.append(f"缺少 g_roleTargets[{index}] = {expected_targets}")

    expected_act = str(ACTION_CODES.get(action, -999))
    actual_act = scalar("g_roleAct")
    if actual_act not in (None, expected_act):
        errors.append(f"g_roleAct[{index}] 应为 {expected_act}，实际为 {actual_act}")
    elif actual_act is None and expected_act != "0":
        errors.append(f"缺少 g_roleAct[{index}] = {expected_act}")

    role_tag = int(spec.get("role_tag", 0))
    if role_tag:
        if scalar("g_roleTag") != str(role_tag):
            errors.append(f"g_roleTag[{index}] 应为 {role_tag}")

    keywords = str(spec.get("role_keywords", ""))
    if keywords and scalar("g_roleKey") != json.dumps(
        keywords, ensure_ascii=False
    ):
        errors.append(f"g_roleKey[{index}] 应为 \"{keywords}\"")

    first_order = spec.get("first_night_order")
    other_order = spec.get("other_night_order")
    night_order = spec.get("night_order") or {}
    # 规格内两套编号（night_order.first/other 与 first/other_night_order）必须一致，
    # 否则「同一角色多套编号」会让夜序以哪一份为准变得不可判断。
    for key, plain in (("first", "first_night_order"), ("other", "other_night_order")):
        detail = night_order.get(key)
        declared = spec.get(plain)
        if detail is None:
            continue
        if declared is None:
            errors.append(f"night_order.{key}={detail} 已填写，但 {plain} 为空")
        elif int(detail) != int(declared):
            errors.append(
                f"night_order.{key}={detail} 与 {plain}={declared} 不一致"
            )
    # 规格编号必须等于脚本「最后一次赋值」（= 运行时生效值），不是第一条。
    #   只看 BOTC_GrimInitData() 里的登记：运行期的相克 / 兜底改写（利维坦、小怪宝）
    #   不算真值，也不该反过来要求规格跟着变。
    night_body = _grim_init_body(script) or script
    for field, declared, label in (
        ("g_noAllFirst", first_order, "first_night_order"),
        ("g_noAllOther", other_order, "other_night_order"),
    ):
        values = _assignments(night_body, field, index)
        if len(values) > 1:
            warnings.append(
                f"{field}[{index}] 在夜序表里登记了 {len(values)} 次"
                f"（{', '.join(values)}），已按最后一次 {values[-1]} 核对；"
                f"请合并成一条"
            )
        actual = values[-1] if values else None
        if declared is None:
            if actual is not None and int(actual) != 0:
                errors.append(
                    f"{field}[{index}] 脚本为 {actual}，但规格没有声明夜序"
                    f"（{label} 为空）；请补规格或清掉脚本里的位次"
                )
            continue
        if int(declared) == 0 and (actual is None or int(actual) == 0):
            continue
        if actual is None or int(actual) != int(declared):
            errors.append(
                f"{field}[{index}] 应为 {declared}（运行时生效值），实际为 {actual}"
            )

    has_detail_page = bool(spec.get("detail_page", True))
    tip_missing = [
        field
        for field in ("g_tipAbility", "g_tipRoleAt", "g_tipRoleN")
        if f"{field}[{index}]" not in script
    ]
    for field in tip_missing:
        message = f"缺少 {field}[{index}]"
        if has_detail_page:
            errors.append(message)
        else:
            warnings.append(message + "（规格声明 detail_page=false）")
    for fragment in spec.get("ability_fragments", []):
        if fragment not in script:
            errors.append(f"能力文本片段未找到：{fragment}")

    for token in spec.get("tokens", []):
        slot = int(token["slot"])
        for key, field in (
            ("name", "g_tokName"),
            ("short", "g_tokShort"),
            ("icon", "g_tokIcon"),
        ):
            value = token.get(key)
            if value is not None and _assignment(script, field, slot) != json.dumps(
                str(value), ensure_ascii=False
            ):
                errors.append(f"{field}[{slot}] 应为 \"{value}\"")
        if _assignment(script, "g_tokName", slot) is None:
            errors.append(f"缺少 token 名称 g_tokName[{slot}]")
        if _assignment(script, "g_tokRole", slot) != str(index):
            errors.append(f"g_tokRole[{slot}] 应绑定角色 {index}")

    death_slot = spec.get("death_token_slot")
    if death_slot is not None:
        if _assignment(script, "g_roleDeathTok", index) != str(death_slot):
            errors.append(f"g_roleDeathTok[{index}] 应为 {death_slot}")

    board_roles = _board_roles(script)
    for board in spec.get("boards", []):
        board = int(board)
        if index not in board_roles.get(board, set()):
            warnings.append(f"未在板子 {board} 的 g_boardRole 中找到角色 {index}")

    impl = spec.get("implementation", {})
    for symbol in impl.get("required_functions", []):
        pattern = rf"\b(?:void|bool|int|fixed|string|text)\s+{re.escape(symbol)}\s*\("
        if not re.search(pattern, script):
            errors.append(f"缺少函数：{symbol}")
    for symbol in impl.get("required_symbols", []):
        if symbol not in script:
            errors.append(f"缺少实现符号：{symbol}")

    if resources:
        for key, value in spec.get("resources", {}).items():
            values = value if isinstance(value, list) else [value]
            for resource in values:
                if not resource:
                    continue
                if resource.replace("/", "\\").lower() not in resources:
                    warnings.append(f"地图内未找到资源：{resource}")

    if token_roles is None:
        token_roles = parse_token_roles(script)
    _audit_artwork(
        index, spec, assets, token_roles, errors, warnings
    )

    if index >= 148:
        match = re.search(r"string\[(\d+)\]\s+g_roleName", script)
        if not match or int(match.group(1)) < index + 1:
            errors.append(f"角色索引 {index} 已超过当前数组容量，需要同步扩展角色数组和扫描上限")

    return errors, warnings


def spec_paths(spec_dir: Path) -> list[Path]:
    """roles/ 下的正式规格；示例文件（*.example.json）不参与审计。"""
    return sorted(
        path
        for path in Path(spec_dir).glob("role_*.json")
        if ".example." not in path.name
    )


def _grim_init_body(script: str) -> str:
    """BOTC_GrimInitData() 的函数体；角色标量、夜序表都只允许在这里登记。"""
    start = script.find("void BOTC_GrimInitData (")
    if start < 0:
        return ""
    tail = script[start + 1:]
    match = re.search(r"^void ", tail, re.M)
    return tail[: match.start()] if match else tail


def check_night_order_tables(script: str) -> tuple[list[str], list[str]]:
    """夜序表在初始化函数里每个索引只能出现一次。

    历史上 g_noAllFirst / g_noAllOther 被写成「先登记一张、后面再整段覆盖一张」，
    只有最后一次赋值生效，前面的修复会被静默覆盖；这条检查防止那种写法复活。
    """
    errors: list[str] = []
    warnings: list[str] = []
    body = _grim_init_body(script)
    if not body:
        warnings.append("未找到 BOTC_GrimInitData()，跳过夜序表重复检查")
        return errors, warnings
    for field in NIGHT_ORDER_FIELDS:
        counts: dict[int, list[str]] = {}
        for match in re.finditer(
            rf"\b{field}\s*\[\s*(\d+)\s*\]\s*=\s*([^;]+);", body
        ):
            counts.setdefault(int(match.group(1)), []).append(
                match.group(2).strip()
            )
        for index, values in sorted(counts.items()):
            if len(values) > 1:
                errors.append(
                    f"{field}[{index}] 在 BOTC_GrimInitData() 里被赋值 "
                    f"{len(values)} 次（{', '.join(values)}）：夜序表只能有一份，"
                    f"请合并成一条，否则前面的值会被静默覆盖"
                )
        # 同一张表里位次必须唯一：两个角色排在同一位次时，谁先醒由扫描顺序决定，
        #   说书人看到的表和实际唤醒顺序会对不上。利维坦相克（其他夜 8）这类
        #   运行期偏移由 BOTC_NoOtherOf 现算、不写表，因此不在表里，也不算重复。
        positions: dict[int, list[int]] = {}
        for index, values in sorted(counts.items()):
            try:
                value = int(values[-1])
            except ValueError:
                continue
            if value > 0:
                positions.setdefault(value, []).append(index)
        for position, indexes in sorted(positions.items()):
            if len(indexes) < 2:
                continue
            errors.append(
                f"{field} 的位次 {position} 被多个角色占用"
                f"（索引 {'、'.join(str(i) for i in indexes)}）：同一张表里位次必须唯一；"
                f"运行期偏移（利维坦相克的第 8 位）不写表，不算重复"
            )
    return errors, warnings


def audit_all(spec_dir: Path, script_path: Path, map_path: Path | None) -> int:
    specs = spec_paths(spec_dir)
    if not specs:
        print(f"ERROR : 目录内没有角色规格：{spec_dir}")
        return 1
    resource_warnings: list[str] = []
    assets = build_asset_index(map_path, resource_warnings)
    resources = assets.base_members or set()
    for warning in resource_warnings:
        print(f"WARN  {warning}")
    total_errors = 0
    total_warnings = len(resource_warnings)
    script_text = require_file(Path(script_path), "Galaxy 脚本").read_text(
        encoding="utf-8-sig"
    )
    token_roles = parse_token_roles(script_text)
    table_errors, table_warnings = check_night_order_tables(script_text)
    total_errors += len(table_errors)
    total_warnings += len(table_warnings)
    for error in table_errors:
        print(f"ERROR 夜序表: {error}")
    for warning in table_warnings:
        print(f"WARN  夜序表: {warning}")
    for path in specs:
        errors, warnings = audit_spec(
            path,
            script_path,
            map_path,
            resources,
            assets=assets,
            token_roles=token_roles,
        )
        total_errors += len(errors)
        total_warnings += len(warnings)
        for error in errors:
            print(f"ERROR {path.name}: {error}")
        for warning in warnings:
            print(f"WARN  {path.name}: {warning}")
        if not errors:
            print(f"OK    {path.name}")
    print(
        f"审计 {len(specs)} 个规格：{total_errors} 个错误，"
        f"{total_warnings} 个警告"
    )
    return 1 if total_errors else 0


WIKI_INDEX_PATH = ROLE_SPEC_DIR.parent / "docs" / "wiki" / "BOTC角色页索引.md"

TEAM_LABELS = {
    0: "镇民",
    1: "外来者",
    2: "爪牙",
    3: "恶魔",
    4: "传奇角色",
    5: "奇遇",
}

# 脚本里有索引、但按设计不属于 wiki 角色页的角色：
# 143..146 是全员追忆占位身份，173 邪恶茶会 / 175 疯子助手是规则型奇遇。
WIKI_INDEX_EXEMPT = {143, 144, 145, 146, 173, 175}

WIKI_INDEX_COLUMNS = (
    "中文名",
    "英文名",
    "阵营",
    "角色能力类别",
    "脚本索引",
    "规格",
    "所属剧本或合集",
)


def _role_names(script: str) -> dict[int, str]:
    return {
        int(index): name
        for index, name in re.findall(
            r"g_roleName\s*\[\s*(\d+)\s*\]\s*=\s*\"([^\"]*)\"", script
        )
    }


def _role_scalars(script: str, field: str) -> dict[int, int]:
    """按源码顺序复算整型角色表：先应用 for 循环里的 i 赋值，再应用显式下标。"""
    values: dict[int, int] = {}
    stack: list[tuple[int, int, int]] = []
    inner_pattern = re.compile(rf"{field}\[i\]\s*=\s*(-?\d+)")
    explicit_pattern = re.compile(rf"{field}\[(\d+)\]\s*=\s*(-?\d+)")
    depth = 0
    for line in script.splitlines():
        loop = re.match(r"\s*for \(i = (\d+); i <= (\d+); i \+= 1\) \{", line)
        if loop:
            depth += line.count("{") - line.count("}")
            stack.append((int(loop.group(1)), int(loop.group(2)), depth - 1))
            continue
        inner = inner_pattern.search(line)
        if inner and stack:
            start, end, _ = stack[-1]
            for index in range(start, end + 1):
                values[index] = int(inner.group(1))
        explicit = explicit_pattern.search(line)
        if explicit:
            values[int(explicit.group(1))] = int(explicit.group(2))
        depth += line.count("{") - line.count("}")
        while stack and depth <= stack[-1][2]:
            stack.pop()
    return values


def _role_teams(script: str) -> dict[int, int]:
    return _role_scalars(script, "g_roleTeam")


def _role_aligns(script: str) -> dict[int, int]:
    return _role_scalars(script, "g_roleAlign")


def _board_roles(script: str) -> dict[int, set[int]]:
    boards: dict[int, set[int]] = {}
    for board, _slot, role in re.findall(
        r"g_boardRole\[\((\d+)\s*\*\s*256\)\s*\+\s*(\d+)\s*\]\s*=\s*(\d+)", script
    ):
        boards.setdefault(int(board), set()).add(int(role))
    # 1–3 号官方剧本用循环整段填充：g_boardRole[(板 * 256) + i] = i + 偏移
    for match in re.finditer(
        r"for \(i = (\d+); i (<|<=) (\d+); i \+= 1\) \{\s*"
        r"g_boardRole\[\((\d+)\s*\*\s*256\) \+ i\]\s*=\s*i(?:\s*\+\s*(\d+))?;",
        script,
    ):
        start, operator, end, board, offset = match.groups()
        start, end = int(start), int(end)
        stop = end + 1 if operator == "<=" else end
        shift = int(offset or 0)
        for index in range(start, stop):
            boards.setdefault(int(board), set()).add(index + shift)
    return boards


def _board_names(script: str) -> dict[int, str]:
    """只解析 BOTC_BoardName() 函数体，避免误读 BOTC_BoardPic() 的图片名。"""
    match_def = re.search(r"string BOTC_BoardName \(int b\) \{", script)
    if not match_def:
        return {}
    next_def = re.search(r"string BOTC_BoardPic \(int b\) \{", script)
    end = next_def.start() if next_def and next_def.start() > match_def.end() else len(script)
    chunk = script[match_def.end() : end]
    names: dict[int, str] = {}
    for match in re.finditer(
        r"if \(b == (\d+)\) \{(?P<body>(?:[^{}]|\{[^{}]*\})*)\}", chunk
    ):
        label = re.search(r'return "([^"]+)"', match.group("body"))
        if label:
            names[int(match.group(1))] = label.group(1)
    return names


def parse_wiki_index(path: Path) -> list[dict[str, str]]:
    """读取 wiki 角色页索引 Markdown 表；按表头列名取值。"""
    rows: list[dict[str, str]] = []
    columns: dict[str, int] | None = None
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            columns = None
            continue
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if columns is None:
            if "中文名" in cells:
                columns = {name: position for position, name in enumerate(cells)}
            continue
        if all(set(cell) <= {"-", ":", " "} for cell in cells):
            continue
        row = {}
        for name in WIKI_INDEX_COLUMNS:
            position = columns.get(name)
            if position is not None and position < len(cells):
                row[name] = cells[position]
        if row.get("中文名"):
            rows.append(row)
    return rows


def check_role_index(
    script_path: Path,
    spec_dir: Path,
    wiki_path: Path | None,
) -> tuple[list[str], list[str], str]:
    """核对脚本角色表、roles/ 规格与 wiki 角色页索引三方的编号/名称/阵营/板子。"""
    script = require_file(Path(script_path), "Galaxy 脚本").read_text(
        encoding="utf-8-sig"
    )
    names = _role_names(script)
    teams = _role_teams(script)
    board_roles = _board_roles(script)
    board_names = _board_names(script)
    errors: list[str] = []
    warnings: list[str] = []

    specs: dict[int, dict] = {}
    for path in spec_paths(spec_dir):
        spec = json.loads(path.read_text(encoding="utf-8"))
        index = int(spec.get("index", -1))
        if index in specs:
            errors.append(f"规格索引重复：{index}（{path.name} 与已有规格）")
            continue
        specs[index] = spec
        if index not in names:
            errors.append(f"{path.name} 的索引 {index} 在脚本中没有 g_roleName")
            continue
        if spec.get("name") != names[index]:
            errors.append(
                f"{path.name} 名称应为 {names[index]}，实际为 {spec.get('name')}"
            )
        team_code = TEAM_CODES.get(str(spec.get("team")))
        if team_code is not None and teams.get(index) != team_code:
            errors.append(
                f"{path.name} 阵营应为 {teams.get(index)}，"
                f"规格 {spec.get('team')} 对应 {team_code}"
            )
        declared = spec.get("script")
        if isinstance(declared, list):
            actual = sorted(
                board_names.get(board, str(board))
                for board in board_roles
                if index in board_roles[board]
            )
            if sorted(str(item) for item in declared) != actual:
                errors.append(
                    f"{path.name} script 声明为 {declared}，"
                    f"实际板子为 {actual}（脚本登记）"
                )

    wiki_count = 0
    wiki_names: set[str] = set()
    if wiki_path and Path(wiki_path).is_file():
        for row in parse_wiki_index(Path(wiki_path)):
            wiki_count += 1
            name = row.get("中文名", "")
            wiki_names.add(name)
            raw_index = row.get("脚本索引", "—").strip("` ")
            if raw_index.isdigit():
                index = int(raw_index)
                if names.get(index) != name:
                    errors.append(
                        f"wiki「{name}」标注索引 {index}，脚本该索引为 "
                        f"{names.get(index)!r}"
                    )
                label = row.get("阵营", "")
                expected_team = next(
                    (code for code, text in TEAM_LABELS.items() if text == label),
                    None,
                )
                if expected_team is not None and teams.get(index) != expected_team:
                    errors.append(
                        f"wiki「{name}」阵营为 {label}，"
                        f"脚本 g_roleTeam[{index}]={teams.get(index)}"
                    )
                has_spec = row.get("规格", "—").strip("` ") in {"有", "是", "Y", "y"}
                if has_spec != (index in specs):
                    errors.append(
                        f"wiki「{name}」规格列标注为 {row.get('规格')}，"
                        f"实际{'有' if index in specs else '没有'}规格"
                    )
                collection = row.get("所属剧本或合集", "—").strip("` ")
                spec = specs.get(index)
                if (
                    spec is not None
                    and collection not in {"", "—"}
                    and not spec.get("collection")
                ):
                    errors.append(
                        f"wiki「{name}」合集为 {collection}，规格 collection 为空"
                    )
            else:
                existing = next(
                    (code for code, value in names.items() if value == name), None
                )
                if existing is not None:
                    errors.append(
                        f"wiki「{name}」标为未接入，脚本已使用索引 {existing}"
                    )
    elif wiki_path:
        warnings.append(f"未找到 wiki 索引：{wiki_path}，跳过 wiki 对照")

    if wiki_names:
        for index, name in sorted(names.items()):
            if index in WIKI_INDEX_EXEMPT:
                continue
            if name not in wiki_names:
                errors.append(f"脚本角色「{name}」（{index}）未登记到 wiki 角色页索引")
    missing_specs = [
        index for index in names if index not in specs and index not in WIKI_INDEX_EXEMPT
    ]
    if missing_specs:
        warnings.append(
            f"{len(missing_specs)} 个已接入角色还没有 roles/ 规格，"
            f"前几个：{missing_specs[:8]}"
            "（不计 143–146 全员追忆占位与 173/175 规则型奇遇）"
        )
    detail = (
        f"脚本 {len(names)} 个索引、规格 {len(specs)} 个、wiki {wiki_count} 行"
    )
    return errors, warnings, detail


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="botc.py role", description="BOTC 角色规格工具"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    new_parser = sub.add_parser("new", help="创建角色规格")
    new_parser.add_argument("--index", type=int, required=True)
    new_parser.add_argument("--name", required=True)
    new_parser.add_argument(
        "--team", choices=sorted(TEAM_CODES), default="townsfolk"
    )
    new_parser.add_argument(
        "--alignment", choices=sorted(ALIGN_CODES), default="good"
    )
    new_parser.add_argument("--out", type=Path)
    new_parser.add_argument("--script", type=Path, default=SCRIPT_PATH)
    new_parser.add_argument("--force", action="store_true")

    audit_parser = sub.add_parser("audit", help="对照源码审计角色规格")
    audit_parser.add_argument("spec", type=Path, nargs="?")
    audit_parser.add_argument(
        "--all", action="store_true", help="审计 roles/ 下全部正式规格"
    )
    audit_parser.add_argument("--specs", type=Path, default=ROLE_SPEC_DIR)
    audit_parser.add_argument("--script", type=Path, default=SCRIPT_PATH)
    audit_parser.add_argument(
        "--map",
        type=Path,
        default=None,
        help="可选：SC2Map，用于核对地图内资源；缺省时跳过资源核对",
    )

    list_parser = sub.add_parser("list", help="列出脚本中已使用的角色索引")
    list_parser.add_argument("--script", type=Path, default=SCRIPT_PATH)

    index_parser = sub.add_parser(
        "index", help="核对脚本、角色规格与 wiki 角色页索引"
    )
    index_parser.add_argument(
        "--check", action="store_true", help="质量门模式：有差异时返回非零"
    )
    index_parser.add_argument("--script", type=Path, default=SCRIPT_PATH)
    index_parser.add_argument("--specs", type=Path, default=ROLE_SPEC_DIR)
    index_parser.add_argument("--wiki", type=Path, default=WIKI_INDEX_PATH)

    args = parser.parse_args(argv)
    if args.command == "new":
        output = args.out or (ROLE_SPEC_DIR / f"role_{args.index:03d}.json")
        result = create_spec(
            output,
            args.index,
            args.name,
            args.team,
            args.alignment,
            args.force,
            args.script,
        )
        print(f"OK       : {result}")
        return 0

    if args.command == "list":
        return list_roles(args.script)

    if args.command == "index":
        errors, warnings, detail = check_role_index(
            args.script, args.specs, args.wiki
        )
        for warning in warnings:
            print(f"WARN  {warning}")
        for error in errors:
            print(f"ERROR {error}")
        print(f"核对 {detail}：{len(errors)} 个错误，{len(warnings)} 个警告")
        return 1 if errors else 0

    if args.command == "audit":
        if args.all:
            return audit_all(args.specs, args.script, args.map)
        if args.spec is None:
            print("ERROR : 未指定规格文件；批量审计请使用 role audit --all")
            return 2
        errors, warnings = audit_spec(args.spec, args.script, args.map)
        for warning in warnings:
            print(f"WARN  {warning}")
        for error in errors:
            print(f"ERROR {error}")
        if errors:
            return 1
        print(f"OK    {args.spec}")
        return 0

    print(f"ERROR : 未知子命令 {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
