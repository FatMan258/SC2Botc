"""Generate the supported Build 98370 map script sections from a TriggerData document."""
from __future__ import annotations

import hashlib
import json
import math
import re
import struct
from dataclasses import dataclass, field
from textwrap import dedent
from xml.etree import ElementTree as ET

from .trigger_templates import Expansion, TemplateError, expand_template

class TriggerGenerationError(ValueError):
    """The document cannot be reproduced using the available definitions and rules."""


@dataclass
class GeneratedScript:
    text: str
    line_origins: dict[int, str]
    session_generated_names: list[dict[str, str]] = field(default_factory=list)
    warnings: list[dict[str, str]] = field(default_factory=list)


def _session_fallback_identifier(kind: str, obj_id: str) -> str:
    # Build 98370, 0x3D58B0 + 0x3DACA0: SC2Editor generates 16 lowercase ASCII letters [a-z]
    # per session when both <Identifier> and TriggerStrings display name are empty.
    digest = hashlib.sha256(f"{kind}:{obj_id}".encode("utf-8")).digest()
    return "".join(chr(ord("a") + (b % 26)) for b in digest[:16])


def _label(node):
    return " ".join(filter(None, (node.get("Type", node.tag), node.get("Library"), node.get("Id"))))


def _fail(node, reason):
    raise TriggerGenerationError(f"{_label(node)}: {reason}")


def _children(node, allowed):
    repeatable = {"Library", "Element", "Item", "Parameter", "Variable", "FunctionCall", "Condition", "Action",
                  "Event", "ArraySize", "Array", "Label", "ValuePreset", "ValueParam", "ExpressionParam"}
    seen = set()
    if (node.text or "").strip():
        _fail(node, "unexpected text in trigger data")
    for child in node:
        if (child.tag == "NotYetImplemented" and node.get("Type") in {"Category", "Trigger", "FunctionCall", "FunctionDef", "Variable", "Preset", "Structure"} or
                child.tag == "Internal" and node.get("Type") in {"Variable", "Trigger", "FunctionDef"}):
            if child.attrib or len(child) or (child.text or "").strip() or (child.tail or "").strip():
                _fail(node, f"unexpected {child.tag} content")
            if child.tag in seen:
                _fail(node, f"duplicate {child.tag}")
            seen.add(child.tag)
            continue
        if child.tag not in allowed:
            _fail(node, f"unsupported {child.tag}")
        if child.tag in {"Identifier", "ScriptCode", "InitFunc", "Disabled", "InitOff", "Constant", "Deprecated"} or child.tag.startswith("Flag"):
            _attributes(child, set())
            if len(child) or (child.tag not in {"Identifier", "ScriptCode", "InitFunc"} and (child.text or "").strip()):
                _fail(node, f"unsupported {child.tag} content")
        if child.tag in {"ValueType", "ValueGameType", "CustomType"}:
            _attributes(child, {"Type"})
        if child.tag not in repeatable and child.tag in seen:
            _fail(node, f"duplicate {child.tag}")
        if (child.tail or "").strip():
            _fail(node, f"unexpected text after {child.tag}")
        seen.add(child.tag)


def _attributes(node, allowed):
    unknown = node.attrib.keys() - allowed
    if unknown:
        _fail(node, f"unsupported attributes {', '.join(sorted(unknown))}")


def _code(node):
    # XML indentation surrounds multi-line ScriptCode. Keep relative indentation
    # and quoted Galaxy text, including whitespace inside string literals.
    return dedent((node.text or "").strip("\r\n")).strip("\r\n ")


def _quoted(value):
    return json.dumps(value, ensure_ascii=False)


# Build 98370, 0x66D6B0 and the GUI type descriptors at RVA 0x4BF76D0.
# Abstract signature types (e.g. sameas) require a call context.
_GALAXY_TYPES = set(
    "void abilcmd actor actorscope aifilter bank bitmask bool byte camerainfo color datetime "
    "doodad effecthistory fixed generichandle int marker order playergroup point region revealer "
    "sound soundlink string text timer transmissionsource trigger unit unitfilter unitgroup wave "
    "waveinfo wavetarget".split()
)
_INT_TYPES = set("cinematic control conversation datatable dialog difficulty objective path ping planet "
                 "playercolor portrait reply transmission aidefwave".split())
_STRING_TYPES = set("gamelink filepath modelanim modelcamera timeofday water convstateindex convcharacter "
                    "convline actormsg attributegame attributeplayer attributevalue userfield userinstance "
                    "fontstyle aidef reference catalogscope catalogfieldname catalogfieldpath catalogentry "
                    "layoutframe layoutframerel charge cooldown conversationtag gameoption gameoptionvalue".split())
_OBJECT_VALUES = {"camerainfo": "CameraInfoFromId", "point": "PointFromId", "region": "RegionFromId",
                  "unit": "UnitFromId", "unitgroup": "UnitGroupFromId", "doodad": "DoodadFromId"}
# Build 98370, 0x66DBE0: GUI types whose literals emit runtime constructor calls, not Galaxy consts.
_NON_CONST_LITERAL_TYPES = frozenset({
    "abilcmd", "camerainfo", "color", "doodad", "point", "region",
    "soundlink", "text", "unit", "unitfilter", "unitgroup", "targetfilter",
})
# Build 98370, 0x6D8840 bitmask 0x10F0: FunctionDefs with these flags emit no standalone declaration/definition.
_SKIP_FUNCTION_DEF_FLAGS = ("FlagNative", "FlagOperator", "FlagSubFunctions", "FlagCustomScript", "FlagCustomAI")
# Build 98370, 0x6D7500 bitmask 0x3010: FunctionDefs with these flags omit lib<ID>_ and gf_ prefixes.
_NO_PREFIX_FUNCTION_FLAGS = ("FlagNative", "FlagCustomAI", "FlagNoScriptPrefix")


def _layout_frame_stem(path: str) -> str:
    # Build 98370, 0x6170B0 case 0x57 -> 0x1C1DC0 + 0x128DB0 + 0x165980/0x165BB0/0x165C80:
    # strip Windows drive/UNC root, take basename after last / or \, drop extension after last '.'.
    s = path
    if len(s) >= 2 and s[1] == ":":
        s = s[3:] if len(s) >= 3 and s[2] in "\\/" else s[2:]
    elif len(s) >= 2 and s[0] in "\\/" and s[1] in "\\/":
        rest = s[2:]
        for _ in range(2):
            sep = min((i for i, ch in enumerate(rest) if ch in "\\/"), default=len(rest))
            rest = rest[sep + 1:] if sep < len(rest) else ""
        s = rest
    sep = max(s.rfind("/"), s.rfind("\\"))
    base = s[sep + 1:]
    dot = base.rfind(".")
    return base[:dot] if dot != -1 else base


def _default_value_for_type(galaxy_type: str) -> str:
    # Build 98370, 0x3BCC20: default Galaxy expression by normalized base type.
    if galaxy_type == "void":
        return ""
    if galaxy_type == "bool":
        return "false"
    if galaxy_type in {"byte", "fixed", "int"}:
        return "0"
    if galaxy_type == "color":
        return "Color(0, 0, 0)"
    return "null"

# Mask bit numbers follow Build 98370's GameData/Game.galaxy and 0x613FB0.
_TARGET_FILTER_NAMES = (
    "Self Player Ally Neutral Enemy Air Ground Light Armored Biological Robotic Mechanical Psionic Massive "
    "Structure Hover Heroic User1 Worker RawResource HarvestableResource Missile Destructible Item "
    "Uncommandable CanHaveEnergy CanHaveShields PreventDefeat PreventReveal Buried Cloaked Visible Stasis "
    "UnderConstruction Dead Revivable Hidden Hallucination Invulnerable HasEnergy HasShields Benign Passive "
    "Detector Radar Stunned Summoned Unstoppable Outer Resistant Silenced Dazed MapBoss Decaying Raisable "
    "HeroUnit NonBuildingUnit GroundUnit AirUnit Powerup PowerupOrItem NeutralHostile"
).split()


def _unit_filter(param, literal):
    sides = literal.split(";")
    if len(sides) != 2:
        _fail(param, "expected required and excluded target filter lists")
    required, excluded = (set() if side == "-" else {tok.removeprefix("e_targetFilter") for tok in side.split(",")}
                          for side in sides)
    if (required | excluded).difference(_TARGET_FILTER_NAMES):
        _fail(param, "unrecognized target filter flag")
    # 0xE43A40 expresses each required alliance as exclusions of the other
    # three alliances. Self remains an independent flag.
    alliances = {"Player", "Ally", "Neutral", "Enemy"}
    for name in required & alliances:
        excluded.update(alliances - {name})
    required.difference_update(alliances)
    masks = []
    for selected in (required, excluded):
        for start in (0, 32):
            terms = []
            for name in _TARGET_FILTER_NAMES[start:start + 32]:
                if name in selected:
                    symbol = "c_targetFilter" + name
                    shift = f"({symbol} - 32)" if start else symbol
                    terms.append(f"(1 << {shift})")
            masks.append(" | ".join(terms) or "0")
    return "UnitFilter(" + ", ".join(masks) + ")"


def _color(param, literal):
    if re.fullmatch(r"[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?", literal):
        channels = list(bytes.fromhex(literal))
    else:
        fields = [field.strip() for field in literal.split(",")]
        if len(fields) not in (3, 4) or not all(re.fullmatch(r"[0-9]{1,3}", field) for field in fields):
            _fail(param, "unsupported color literal")
        channels = list(map(int, fields))
        if max(channels) > 255:
            _fail(param, "color channel exceeds 255")
    alpha, *rgb = channels if len(channels) == 4 else [255, *channels]
    constructor = "Color"
    if alpha != 255:
        constructor = "ColorWithAlpha"
        rgb.append(alpha)
    return constructor + "(" + ", ".join(f"{value * 100 / 255:.2f}" for value in rgb) + ")"


def _fixed_value(param, literal):
    # The GUI stores a float, formatted with %.4f for Galaxy. Keep the width
    # conversion distinct from Galaxy's later fixed-point literal conversion.
    digits = literal.lstrip("-").replace(".", "").strip("0")
    if len(digits) > 15:
        _fail(param, "unverified rounding for a high-precision GUI fixed literal")
    try:
        number = struct.unpack("<f", struct.pack("<f", float(literal)))[0]
    except (OverflowError, ValueError):
        _fail(param, "GUI fixed literal exceeds binary32 range")
    if not math.isfinite(number):
        _fail(param, "non-finite GUI fixed literal")
    return number


def _galaxy_type(kind):
    if kind in _GALAXY_TYPES:
        return kind
    if kind in _INT_TYPES:
        return "int"
    if kind in _STRING_TYPES:
        return "string"
    return {"animlengthquery": "generichandle", "targetfilter": "unitfilter"}.get(kind)


def _map_value(param, kind, value, identifier):
    # 0x6170B0 dispatches on the GUI type before writing the ID or link index.
    if identifier is None:
        index = 0
    else:
        _attributes(identifier, {"Id"})
        raw = identifier.get("Id", "")
        if len(identifier) or (identifier.text or "").strip() or not re.fullmatch(r"[0-9]{1,10}", raw):
            _fail(param, "invalid ValueId")
        index = int(raw)
        if index > 0xFFFFFFFF:
            _fail(param, "ValueId outside the 32-bit range")
    if value is not None:
        _attributes(value, set())
        if len(value):
            _fail(param, "unsupported nested literal")
        literal = '"' + (value.text or "") + '"'
        if kind == "abilcmd":
            return f"AbilityCommand({literal}, {index})"
        if kind == "soundlink":
            signed_index = ((index - 1 + 2**31) % 2**32) - 2**31
            return f"SoundLink({literal}, {signed_index})"
        if kind == "gamelink":
            return literal
    elif kind in _OBJECT_VALUES and identifier is not None:
        return f"{_OBJECT_VALUES[kind]}({index})"
    elif kind in {"cinematic", "difficulty", "playercolor"} and identifier is not None:
        return str(index)
    _fail(param, f"unsupported ValueId or literal for {kind!r}")


def _emits_function(fn):
    # Build 98370, 0x6D8840 checks (flags & 0x10F0) != 0. FlagRestricted (0x800)
    # and FlagInline (0x4000) are NOT skipped here and still emit normally.
    return not any(fn.find(flag) is not None for flag in _SKIP_FUNCTION_DEF_FLAGS)


def _can_inline_function(fn):
    # Build 98370, 0x6D5F50: eligible for call-site FlagInline expansion iff
    # not Deprecated, no 0x10F0 flags, not FlagCreateThread, no local Variables,
    # and exactly one FunctionCall child in its body.
    if fn.find("Deprecated") is not None or fn.find("FlagCreateThread") is not None:
        return False
    if any(fn.find(flag) is not None for flag in _SKIP_FUNCTION_DEF_FLAGS):
        return False
    if fn.find("Variable") is not None:
        return False
    calls = [c for c in fn.findall("FunctionCall") if c.get("Type") == "FunctionCall"]
    return len(calls) == 1


_PRESET_MODES = {"PresetInteger", "PresetBitFlag", "PresetCustom"}


def _preset_mode(group):
    modes = [child.tag for child in group if child.tag in _PRESET_MODES]
    if len(modes) > 1:
        _fail(group, "unconfirmed preset value mode")
    return modes[0] if modes else "PresetInteger"


def _preset_base(group):
    base = group.find("BaseType")
    return "int" if base is None else base.get("Value", "")


def preset_number(mode, rank):
    if mode == "PresetInteger":
        return rank
    return 1 << rank if 0 <= rank <= 30 else 0


def _preset_literal_number(mode, rank):
    number = preset_number(mode, rank)
    return str(number) if mode == "PresetInteger" else f"0x{number:08X}"


def display_identifier(display, kind):
    # 600990 keeps ASCII letters, digits and underscores, and escapes UTF-8 bytes.
    raw = display.encode("utf-8")
    parts = []
    for byte in raw:
        if byte >= 127:
            parts.append(f"{byte:02X}")
        elif chr(byte).isalnum() or byte == 95:
            parts.append(chr(byte))
    identifier = "".join(parts)
    if not identifier:
        return "_" + raw.hex().upper()
    if identifier[0].isdigit():
        return "_" + identifier
    if kind in {"Variable", "ParamDef"}:
        return identifier[:1].lower() + identifier[1:]
    return identifier


class _Generator:
    def __init__(self, root, strings, libraries, game_text=None, *, allow_session_names=False, embedded=None):
        self.embedded = embedded if embedded is not None else {}
        self.namespace = root.get("Id", "") if root.tag == "Library" else ""
        if root.tag == "TriggerData" and not root.findall("Root") and root.findall("Library"):
            _fail(root, "SC2Mod embedded <Library> Triggers rebuild is outside local map-script generation; "
                        "pass --entry Lib<ID>.galaxy to check saved mod scripts or rebuild in SC2Editor")
        if root.tag not in {"TriggerData", "Library"} or len(root.findall("Root")) != 1:
            _fail(root, "expected a TriggerData document with one Root")
        _attributes(root, {"Id"} if self.namespace else set())
        _attributes(root.find("Root"), set())
        _children(root, {"Root", "Element"} if self.namespace else {"Root", "Element", "Library"})
        self.elements = {}
        for element in root.findall("Element"):
            key = (element.get("Type"), element.get("Id"))
            if not all(key) or key in self.elements:
                _fail(element, "missing or duplicate element identity")
            self.elements[key] = element
        self.libraries = libraries if libraries is not None else {}
        self.game_text = game_text
        self.allow_session_names = allow_session_names
        self.session_generated_names: list[dict[str, str]] = []
        self._session_name_cache: dict[tuple[str, str], str] = {}
        self.warnings: list[dict[str, str]] = []
        self.text_setup = None
        self.expression_value_only = False
        self.preset_values = {}
        self.library_preset_owners = None
        self.strings = (dict(line.split("=", 1) for line in strings.lstrip("\ufeff").splitlines() if "=" in line)
                        if isinstance(strings, str) else strings)
        self.active = set()
        self.items = []
        self._walk(root.find("Root"), set())
        self.prefixes = {item: "gv_" for item in self.items if item.get("Type") == "Variable"}
        names = set()
        for item in self.items:
            if item.get("Type") == "FunctionDef" and not _emits_function(item):
                continue
            prefix = {"Variable": "gv_", "FunctionDef": "gf_", "Trigger": "gt_", "Structure": "gs_"}.get(item.get("Type"))
            if prefix:
                if item.get("Type") == "FunctionDef" and any(item.find(f) is not None for f in _NO_PREFIX_FUNCTION_FLAGS):
                    prefix = ""
                name = self.name(item, prefix)
                if name in names:
                    _fail(item, f"ambiguous generated identifier {name}")
                names.add(name)
        self.lines = []
        self.origins = {}
        self.auto_vars = None
        self.call_stack = []
        self.inline_stack = []
        self.return_type = None

    def lookup(self, ref, expected=None, library=None):
        if ref is None:
            raise TriggerGenerationError(f"missing object reference ({expected or 'unknown type'})")
        _attributes(ref, {"Type", "Library", "Id", "Dim"} if ref.tag == "ArraySize" else {"Type", "Library", "Id"})
        if len(ref) or (ref.text or "").strip():
            _fail(ref, "unexpected content in object reference")
        kind = ref.get("Type")
        library = ref.get("Library", self.namespace if library is None else library)
        if expected is not None and kind != expected:
            _fail(ref, f"expected a {expected} reference")
        try:
            if library == self.namespace:
                return self.elements[kind, ref.get("Id")]
            if library in self.embedded:
                return self.embedded[library].elements[kind, ref.get("Id")]
            return self.libraries[library, kind, ref.get("Id")]
        except KeyError:
            _fail(ref, f"unresolved reference in {library or 'map'}")

    def _walk(self, parent, seen):
        _children(parent, {"Item", "Identifier", "Label"})
        for ref in parent.findall("Item"):
            item = self.lookup(ref)
            if item in seen:
                _fail(item, "cyclic or repeated Root/Category item")
            seen.add(item)
            kind = item.get("Type")
            if item.find("Disabled") is not None or kind == "Comment":
                continue
            marker = item.find("Template")
            if marker is not None:
                if marker.attrib or len(marker) or (marker.text or "").strip() or len(item.findall("Template")) != 1:
                    _fail(item, "invalid Template marker")
                continue
            _attributes(item, {"Type", "Id"})
            if ref.get("Library", self.namespace) != self.namespace:
                _fail(ref, "external Root item")
            if kind == "Category":
                self._walk(item, seen)
            elif kind in {"CustomScript", "Trigger", "Variable", "FunctionDef", "Structure", "Preset"}:
                self.items.append(item)
            else:
                _fail(item, "unsupported Root item")

    def name(self, node, prefix, library=""):
        if library != self.namespace and library in self.embedded:
            return self.embedded[library].name(node, prefix)
        local = self.elements.get((node.get("Type"), node.get("Id"))) is node
        if self.namespace and local and prefix in {"gv_", "gf_", "gs_", "gt_", "ge_"}:
            prefix = f"lib{self.namespace}_" + prefix
        identifier = node.findtext("Identifier")
        if not identifier:
            if not local:
                resolved = (self.libraries.resolved_identifier(library, node)
                            if library and hasattr(self.libraries, "resolved_identifier") else None)
                if not resolved:
                    _fail(node, "missing script identifier or localized name for this library object")
                identifier = resolved
            else:
                key = self.string_key(node, "Name")
                display = self.strings.get(key, "")
                if display is None:
                    _fail(node, f"localized names differ for {key}; --trigger-locale selects one locale")
                if not display:
                    if not self.allow_session_names:
                        _fail(node, f"missing script name in Identifier/TriggerStrings ({key}); "
                                    "the editor uses a session-generated name when the display name is empty")
                    cache_key = (node.get("Type", ""), node.get("Id", ""))
                    if cache_key not in self._session_name_cache:
                        fallback = _session_fallback_identifier(cache_key[0], key if self.namespace else cache_key[1])
                        self._session_name_cache[cache_key] = fallback
                        self.session_generated_names.append({
                            "type": cache_key[0],
                            "id": cache_key[1],
                            "key": key,
                            **({"library": self.namespace} if self.namespace else {}),
                            "fallback_identifier": prefix + fallback,
                        })
                        self.warnings.append({
                            "code": "session_generated_name",
                            "trigger_object": _label(node),
                            "message": f"Unnamed {cache_key[0]} {cache_key[1]} uses a deterministic fallback identifier",
                            "hint": "SC2Editor 为无名触发器对象每次会话生成随机 16 字母标识符；如需稳定脚本名请设置名称或 Identifier。",
                            "detail": (f"{_label(node)}: missing script name in Identifier/TriggerStrings ({key}); "
                                       f"synthesized deterministic fallback '{prefix}{fallback}' "
                                       "(the editor uses a session-generated name when the display name is empty)"),
                        })
                    identifier = self._session_name_cache[cache_key]
                else:
                    identifier = display_identifier(display, node.get("Type"))
        if not re.fullmatch(r"[A-Za-z_][a-zA-Z0-9_]*", prefix + identifier):
            _fail(node, f"unsupported script identifier {identifier!r}")
        return prefix + identifier

    def string_key(self, node, field):
        owner = f"lib_{self.namespace}_" if self.namespace else ""
        return f"{node.get('Type')}/{field}/{owner}{node.get('Id')}"

    def origin(self, node):
        return f"Library {self.namespace} / {_label(node)}" if self.namespace else _label(node)

    def emit(self, text, origin=None):
        for line in text.split("\n"):
            self.lines.append(line)
            if origin is not None:
                self.origins[len(self.lines)] = self.origin(origin)

    def section(self, title):
        self.emit("\n//" + "-" * 98 + "\n// " + title + "\n//" + "-" * 98)

    def type_name(self, node, containertag, library=None, *, reference=False):
        library = self.namespace if library is None else library
        descriptor = node.find(containertag)
        if descriptor is None or descriptor.find("Type") is None:
            _fail(node, f"missing {containertag}/Type")
        _attributes(descriptor, set())
        _children(descriptor, {"Type", "Constant", "GameType", "TypeElement", "ArraySize", "AssetType", "UserType"})
        _attributes(descriptor.find("Type"), {"Value"})
        kind = descriptor.find("Type").get("Value", "")
        if kind == "struct":
            te = descriptor.find("TypeElement")
            slib = te.get("Library", library) if te is not None else library
            structure = self.lookup(te, "Structure", library)
            if slib == self.namespace and structure not in self.items:
                _fail(node, "structure type outside the map's active declarations")
            sname = self.name(structure, f"lib{slib}_gs_" if slib else "gs_", slib)
            kind = f"structref<{sname}>" if reference else sname
        else:
            reference_el = descriptor.find("TypeElement")
            if kind == "preset":
                preset = self.lookup(reference_el, "Preset", library)
                kind = _preset_base(preset)
            elif reference_el is not None and kind not in {"userinstance", "userfield", "catalogfieldpath", "catalogentry", "gamelink"}:
                _fail(node, f"unsupported {containertag} TypeElement for {kind!r}")
            canonical = _galaxy_type(kind)
            if canonical is None:
                _fail(node, f"unsupported {containertag} {kind!r}")
            kind = canonical
        for bound in self.array_bounds(node, containertag, library):
            length = str(int(bound) + 1) if bound.isdigit() else bound + " + 1"
            kind += "[" + length + "]"
        return kind

    def array_bounds(self, node, containertag, library=None):
        for dim, size in enumerate(node.findall(containertag + "/ArraySize")):
            if containertag != "VariableType" or size.get("Dim") != str(dim):
                _fail(node, "unsupported array dimensions")
            literal = size.get("Value")
            if literal is not None:
                _attributes(size, {"Dim", "Value"})
                if not re.fullmatch(r"[0-9]{1,9}", literal):
                    _fail(node, "unsupported array upper bound")
                yield str(int(literal))
            else:
                var = self.lookup(size, "Variable", library)
                scope = size.get("Library", self.namespace if library is None else library)
                owner = self.embedded.get(scope, self)
                if var not in owner.prefixes or var.find("VariableType/Constant") is None:
                    _fail(node, "array bound must reference a supported map constant")
                yield owner.name(var, "gv_")

    def variable(self, ref, environment, library):
        var = self.lookup(ref, library=library)
        namespace = ref.get("Library", library)
        if var in environment:
            return self.name(var, environment[var], namespace)
        if namespace and namespace != self.namespace:
            return self.name(var, f"lib{namespace}_gv_", namespace)
        prefix = environment.get(var, self.prefixes.get(var))
        if prefix is None:
            _fail(var, "variable or parameter is outside this scope")
        return self.name(var, prefix)

    def _preset_enabled_count(self, preset, library="", seen=None):
        seen = set() if seen is None else seen
        key = (library, preset.get("Id"))
        if key in seen:
            _fail(preset, "cyclic PresetExtends chain")
        seen.add(key)
        count = 0
        extends = preset.find("PresetExtends")
        if extends is not None:
            base_lib = extends.get("Library", library)
            base_group = self.lookup(extends, "Preset", library)
            count += self._preset_enabled_count(base_group, base_lib, seen)
        for ref in preset.findall("Item"):
            if ref.get("Type") == "Comment":
                continue
            item = self.lookup(ref, library=library)
            if item.get("Type") == "PresetValue" and item.find("Disabled") is None:
                count += 1
        return count

    def preset_declarations(self, presets):
        declarations = []
        ident_functions = []
        names = set()
        for preset in presets:
            _children(preset, _PRESET_MODES | {"Identifier", "Label", "Item", "BaseType", "PresetGenConstVar",
                                               "PresetGenIdentFunc", "PresetExtends", "PresetShowAsBasic", "PresetAsBits"})
            for flag in preset:
                if flag.tag.startswith("Preset") and flag.tag != "PresetExtends" and (
                        flag.attrib or len(flag) or (flag.text or "").strip()):
                    _fail(preset, f"unexpected {flag.tag} content")
            mode = _preset_mode(preset)
            numbered = mode != "PresetCustom"
            if numbered and _preset_base(preset) != "int":
                _fail(preset, "unconfirmed base type for integer preset")
            gen_ident = preset.find("PresetGenIdentFunc") is not None
            enumerator = self.name(preset, "ge_") if (numbered or gen_ident) else None
            ordinal = 0
            extends = preset.find("PresetExtends")
            if extends is not None:
                base_lib = extends.get("Library", self.namespace)
                base_group = self.lookup(extends, "Preset")
                ordinal = self._preset_enabled_count(base_group, base_lib)
            ident_cases = []
            for ref in preset.findall("Item"):
                value = self.lookup(ref)
                if value.get("Type") == "Comment":
                    continue
                if ref.get("Library", self.namespace) != self.namespace or value.get("Type") != "PresetValue":
                    _fail(value, "unsupported entry in map preset")
                _children(value, {"Identifier", "Label", "DefinesDefault", "Value", "Disabled"})
                if value in self.preset_values:
                    _fail(value, "repeated preset value")
                enabled = value.find("Disabled") is None
                if numbered:
                    name = self.name(value, enumerator + "_")
                    if name in names:
                        _fail(value, "ambiguous generated preset identifier")
                    # 6DF9F0 declares disabled members too. 6E0AA0 counts
                    # enabled members only and emits a raw value for a disabled reference.
                    number = _preset_literal_number(mode, ordinal if enabled else -1)
                    self.preset_values[value] = name if enabled else number
                    declarations.append((value, f"const int {name} = {number};"))
                    names.add(name)
                    if enabled:
                        if gen_ident:
                            val_ident = value.findtext("Identifier") or self.name(value, "")
                            ident_cases.append((value, name, val_ident))
                        ordinal += 1
                else:
                    raw_val = value.findtext("Value")
                    self.preset_values[value] = raw_val
                    if gen_ident and enabled and raw_val is not None:
                        val_ident = value.findtext("Identifier") or self.name(value, "")
                        ident_cases.append((value, raw_val, val_ident))
            if gen_ident:
                # Build 98370, 0x6DEC30 / 0x6DEDD0: string <ge_Name>_Ident (<base> lp_val)
                base_type = _galaxy_type(_preset_base(preset)) or "int"
                sig = f"string {enumerator}_Ident ({base_type} lp_val)"
                declarations.append((preset, sig + ";"))
                body = [(preset, sig + " {")]
                for val_node, val_expr, val_ident in ident_cases:
                    body.append((val_node, f"    if (lp_val == {val_expr}) {{ return {_quoted(val_ident)}; }}"))
                body.append((preset, "    return null;"))
                body.append((preset, "}"))
                ident_functions.append(body)
        return declarations, ident_functions

    def _append_param_suffixes(self, param, name, current, ref_library, environment, library):
        seen = {param}
        while True:
            descriptor = current.find("VariableType")
            if descriptor is None:
                descriptor = current.find("ParameterType")
            indices = param.findall("Array")
            if indices and (descriptor is None or len(indices) > len(descriptor.findall("ArraySize"))):
                _fail(param, "array index exceeds the declared dimensions")
            for index in indices:
                name += "[" + self.expression(index, environment, library) + "]"
            member = param.find("StructMember")
            if member is None:
                return name
            if descriptor is None or descriptor.find("TypeElement") is None:
                _fail(param, "member reference on a non-structure")
            if len(indices) != len(descriptor.findall("ArraySize")):
                _fail(param, "member reference on an unindexed array")
            structure = self.lookup(descriptor.find("TypeElement"), "Structure", ref_library)
            param = self.lookup(member, "Param", library)
            if param in seen:
                _fail(param, "cyclic structure member reference")
            seen.add(param)
            _children(param, {"Variable", "StructMember", "Array"})
            ref = param.find("Variable")
            current = self.lookup(ref, "Variable", member.get("Library", library))
            ref_library = ref.get("Library", library)
            fields = [self.lookup(item, library=ref_library) for item in structure.findall("Variable")]
            if current not in fields:
                _fail(current, f"field outside {_label(structure)}")
            name += "." + self.name(current, "lv_", ref_library)

    def variable_path(self, param, ref, environment, library):
        name = self.variable(ref, environment, library)
        current = self.lookup(ref, library=library)
        return self._append_param_suffixes(param, name, current, ref.get("Library", library), environment, library)

    def expression(self, ref, environment, library=None, *, setup_only=False):
        library = self.namespace if library is None else library
        param = self.lookup(ref, "Param", library)
        namespace = ref.get("Library", library)
        if param in self.active:
            _fail(param, "cyclic parameter expression")
        self.active.add(param)
        try:
            if setup_only and param.find('ExpressionType[@Type="text"]') is None:
                nested = param.find("FunctionCall")
                if nested is not None:
                    self.call(nested, environment, namespace, setup_only=True)
                return ""
            return self.param_value(param, environment, namespace, token=ref.tag == "ExpressionParam")
        finally:
            self.active.remove(param)

    def gui_expression(self, param, environment, library):
        expr_type = param.find("ExpressionType")
        _attributes(expr_type, {"Type"})
        kind = expr_type.get("Type")
        if len(expr_type) or expr_type.text or kind not in {"int", "fixed", "string", "text"}:
            _fail(param, f"unsupported GUI expression type {kind!r}")
        template = param.find("ExpressionText")
        if kind == "text":
            if template is not None:
                _fail(param, "mixed localized and inline expression text")
            key = "Param/Expression/" + (f"lib_{library}_" if library else "") + param.get("Id")
            source = self.game_text.get(key) if self.game_text is not None else None
            if not isinstance(source, str):
                _fail(param, f"localized expression unavailable or ambiguous for {key}; check --trigger-locale")
        else:
            if template is None or template.attrib or len(template):
                _fail(param, "missing or unsupported ExpressionText")
            source = template.text
        if not source or source.count("~") % 2:
            _fail(param, "empty GUI expression or unmatched token delimiter")
        refs = {}
        for ref in param.findall("ExpressionParam"):
            child = self.lookup(ref, "Param", library)
            code = child.find("ExpressionCode")
            if code is None or set(code.attrib) != {"Value"} or len(code) or code.text or not code.get("Value"):
                _fail(child, "missing or invalid expression token name")
            refs.setdefault(code.get("Value"), ref)
        parts = []
        setters = []
        for index, piece in enumerate(source.split("~")):
            if index % 2 and piece:
                if piece not in refs:
                    _fail(param, f"unresolved GUI expression token {piece!r}")
                if kind == "text" and self.expression_value_only:
                    continue
                # 8BC060 propagates mode 5 through text tokens only. In a
                # string or numeric expression each referenced child gets mode 1.
                previous = self.expression_value_only
                self.expression_value_only = previous or kind != "text"
                try:
                    value = self.expression(refs[piece], environment, library)
                finally:
                    self.expression_value_only = previous
                if kind == "text":
                    if self.text_setup is None:
                        _fail(param, "text expression token setup outside a supported action")
                    if any(ch in piece for ch in '"\\\r\n'):
                        _fail(param, "unsupported characters in text expression token name")
                    setters.append((f"TextExpressionSetToken({_quoted(key)}, {_quoted(piece)}, {value});\n", param))
                else:
                    parts.append(value)
            elif piece or index % 2:
                literal = piece or "~"
                parts.append('"' + literal + '"' if kind == "string" else literal)
        if kind == "text":
            if setters:
                self.text_setup.extend(setters)
            return f"TextExpressionAssemble({_quoted(key)})"
        return "(" + (" + " if kind == "string" else "").join(parts) + ")"

    def param_value(self, param, environment, library, *, token=False):
        if param.find("ExpressionType") is not None:
            allowed = {"ParameterDef", "ExpressionType", "ExpressionText", "ExpressionParam"}
            _children(param, allowed | ({"ExpressionCode"} if token else set()))
            return self.gui_expression(param, environment, library)
        _children(param, {"ParameterDef", "Preset", "ValuePreset", "Variable", "Parameter", "Value",
                          "ValueType", "ValueGameType", "FunctionCall", "CustomType", "ScriptCode",
                          "Array", "StructMember", "ValueId", "ValueElement", "ValueContext", "ValueParam",
                          "ValueTypeInfo", "DisplayText"} | ({"ExpressionCode"} if token else set()))
        values = [x for x in param if x.tag in {"Preset", "ValuePreset", "Variable", "Parameter", "Value",
                                                "FunctionCall", "ScriptCode", "ValueElement"}]
        kind = param.find("ValueType")
        kind = kind.get("Type", "") if kind is not None else ""
        index = param.find("ValueId")
        indexed = param.find("Array") is not None or param.find("StructMember") is not None
        display = param.find("DisplayText")
        if display is not None and (kind not in {"attributevalue", "attributegame", "attributeplayer"} or
                                    display.attrib or len(display) or len(values) != 1 or values[0].tag != "Value"):
            _fail(param, f"unsupported DisplayText for {kind!r}")
        for tag, kinds in (("ValueTypeInfo", {"filepath", "abilcmd", "reference"}),
                           ("ValueContext", {"catalogfieldpath", "userfield", "userinstance", "gamelink", "reference", "aidefwave"})):
            metadata = param.find(tag)
            if metadata is not None:
                if (kind not in kinds or set(metadata.attrib) != {"Value"} or len(metadata) or
                        metadata.text or not values or values[0].tag != "Value"):
                    _fail(param, f"unsupported {tag} for {kind!r}")
        if param.find("ValueParam") is not None and values and values[0].tag == "Value" and (
                kind != "catalogfieldpath" or len(values) != 1):
            _fail(param, "indexed value parameters require a catalog field path")
        if (kind == "preset" and not indexed and index is None and
                all(v.tag in {"ValueElement", "ValuePreset"} for v in values)):
            group = param.find("ValueElement")
            if group is not None:
                self.lookup(group, "Preset", library)
            flags = [self.preset_literal(v, library) for v in param.findall("ValuePreset")]
            return " | ".join(flags) or "0"
        if index is not None or (kind in {"abilcmd", "soundlink"} and param.find("Value") is not None):
            if indexed or any(v.tag != "Value" for v in values):
                _fail(param, "mixed object ID and expression")
            return _map_value(param, kind, param.find("Value"), index)
        if kind == "string" and not values and not indexed:
            return '""'
        if kind == "text" and not values:
            key = (f"Param/Value/lib_{library}_" if library else "Param/Value/") + param.get("Id")
            if self.game_text is None or (library and library not in self.embedded and key not in self.game_text):
                _fail(param, f"GameStrings context unavailable for {key}")
            present = self.game_text.get(key, False)
            if present is None:
                _fail(param, f"GameStrings translations disagree on whether {key} is empty; check --trigger-locale")
            return f"StringExternal({_quoted(key)})" if present else 'StringToText("")'
        if len(values) != 1:
            _fail(param, f"expected one supported parameter value (type {kind!r})")
        value = values[0]
        if (param.find("Array") is not None or param.find("StructMember") is not None) and value.tag not in {"Variable", "Parameter"}:
            _fail(param, "unsupported array or member base")
        if value.tag in {"Preset", "ValuePreset"}:
            return self.preset_literal(value, library)
        if value.tag == "Parameter" and self.inline_stack:
            # 0x6170B0 case 2 -> 0x6D0EA0: substitute formal ParamDef from enclosing FlagInline call.
            formal = self.lookup(value, "ParamDef", library)
            formal_key = (value.get("Library", library), value.get("Id"))
            inline_named = self.inline_stack[-1]
            if formal_key in inline_named:
                substituted = ", ".join(inline_named[formal_key])
                if indexed:
                    # Append any array / struct suffixes after inline substitution.
                    return self._append_param_suffixes(param, substituted, formal, value.get("Library", library), environment, library)
                return substituted
        if value.tag in {"Variable", "Parameter"}:
            return self.variable_path(param, value, environment, library)
        if value.tag == "ValueElement":
            if kind != "trigger":
                _fail(param, f"unsupported ValueElement for {kind!r}")
            target = self.lookup(value, "Trigger", library)
            namespace = value.get("Library", library)
            if target.find("Disabled") is not None:
                _fail(target, "unconfirmed trigger reference")
            return self.name(target, f"lib{namespace}_gt_" if namespace else "gt_", namespace)
        if value.tag == "FunctionCall":
            return self.call(value, environment, library)
        if value.tag == "ScriptCode":
            return _code(value)
        _attributes(value, set())
        if len(value):
            _fail(param, "unsupported nested literal")
        literal = value.text or ""
        # 0x6170B0 uses the escape helper for paths and actor messages, but
        # wraps raw catalog/data identifiers directly in double quotes.
        if kind in {"string", "filepath", "convline", "actormsg", "fontstyle", "aidef",
                    "layoutframe", "charge", "cooldown", "conversationtag", "gameoption", "gameoptionvalue"}:
            return '"' + literal.replace('\\', '\\\\').replace('"', '\\"') + '"'
        if kind in {"gamelink", "timeofday", "water", "userfield", "userinstance", "reference",
                    "catalogscope", "catalogfieldname", "catalogentry"}:
            return '"' + literal + '"'
        if kind == "catalogfieldpath":
            params = param.findall("ValueParam")
            pieces = re.split(r"(\[[0-9]+\])", literal)
            for n, part in enumerate(pieces):
                if n % 2:
                    slot = int(part[1:-1])
                    if slot >= len(params):
                        _fail(param, "catalog field path index has no ValueParam")
                    expr = self.expression(params[slot], environment, library)
                    pieces[n] = '[" + IntToString(' + expr + ') + "]'
                elif "[" in part or "]" in part:
                    _fail(param, "unsupported catalog field path index")
            return '"' + ''.join(pieces) + '"'
        if kind in {"unitfilter", "targetfilter"}:
            return _unit_filter(param, literal)
        if kind == "color":
            return _color(param, literal)
        if kind in {"attributegame", "attributeplayer"}:
            # 0x6170B0 (49/4A) copies Value, already quoted. Editor script
            # checking at 0x50A600 uses no document namespace remap.
            selector = re.fullmatch(r'"(0|[1-9][0-9]{0,9})"', literal)
            if selector and int(selector[1]) <= 0xFFFFFFFF:
                return literal
            _fail(param, "unsupported attribute selector or document namespace remap")
        if kind == "attributevalue":
            # 6170B0 case 4B parses the attribute selector, then emits only
            # the four-byte option as a string, irrespective of DisplayText.
            option = re.fullmatch(r'"[0-9]+\|([A-Za-z0-9]{4})"', literal)
            if option:
                return '"' + option[1] + '"'
            _fail(param, "unsupported attribute option selector")
        if kind in {"modelanim", "modelcamera", "convstateindex", "convcharacter"}:
            # 0x6170B0 default branch: editor stores these XML values already quoted (or raw token).
            if re.fullmatch(r'"(?:[^"\\]|\\.)*"', literal):
                return literal
            _fail(param, f"unsupported literal of type {kind!r}")
        if kind == "datetime":
            # 0x6170B0 default branch: SC2Editor stores datetime values as raw Galaxy expressions
            # such as IntToDateTime(...) or StringToDateTime(...) or null.
            if re.fullmatch(r'(?:IntToDateTime\(-?[0-9]+\)|StringToDateTime\("(?:[^"\\]|\\.)*"\)|null)', literal):
                return literal
            _fail(param, f"unsupported literal of type {kind!r}")
        if kind == "layoutframerel":
            # 0x6170B0 case 0x57 -> 0x1C1DC0 + 0x128DB0: basename stem, escaped and quoted.
            stem = _layout_frame_stem(literal)
            return '"' + stem.replace('\\', '\\\\').replace('"', '\\"') + '"'
        if kind == "fixed" and re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", literal):
            number = _fixed_value(param, literal)
            if (abs(number) * 10000) % 1 == 0.5:
                _fail(param, "unverified GUI formatter rounding at an exact decimal tie")
            whole, fraction = f"{number:.4f}".split(".")
            return whole + "." + (fraction.rstrip("0") or "0")
        if ((kind == "bool" and literal in {"true", "false"}) or
                ((kind in {"int", "byte", "bitmask"} or kind in _INT_TYPES) and
                 re.fullmatch(r"-?(?:0|[1-9][0-9]*)|0[xX][0-9a-fA-F]+", literal))):
            return literal
        _fail(param, f"unsupported literal of type {kind!r}")

    def _external_preset_owners(self, library, identifier):
        if library in self.embedded:
            owner = self.embedded[library]
            return [(library, group) for group in owner.items if group.get("Type") == "Preset"
                    and any(ref.get("Id") == identifier and ref.get("Library", library) == library
                            for ref in group.findall('Item[@Type="PresetValue"]'))]
        if hasattr(self.libraries, "preset_owners"):
            return self.libraries.preset_owners(library, identifier)
        if self.library_preset_owners is None:
            self.library_preset_owners = {}
            for (owner, kind, _), group in self.libraries.items():
                if kind == "Preset":
                    for item in group.findall('Item[@Type="PresetValue"]'):
                        key = item.get("Library", owner), item.get("Id")
                        self.library_preset_owners.setdefault(key, []).append((owner, group))
        return self.library_preset_owners.get((library, identifier), ())

    def preset_literal(self, value, library):
        preset = self.lookup(value, "PresetValue", library)
        namespace = value.get("Library", library)
        if namespace in self.embedded:
            owner = self.embedded[namespace]
            literal = owner.preset_values.get(preset, preset.findtext("Value"))
            if literal:
                return literal
            _fail(preset, f"missing preset Galaxy value in Library {namespace}")
        if namespace:
            owners = self._external_preset_owners(namespace, value.get("Id"))
            if owners:
                if len(owners) != 1:
                    _fail(preset, "ambiguous library preset owner")
                owner_lib, group = owners[0]
                mode = _preset_mode(group)
                if mode != "PresetCustom":
                    if owner_lib != namespace or group.find("Disabled") is not None:
                        _fail(preset, "unsupported library preset owner")
                    if preset.find("Disabled") is not None:
                        if group.find("PresetExtends") is not None:
                            _fail(group, "unverified disabled value in an extended preset")
                        return _preset_literal_number(mode, -1)
                    # 6E1900 requests the symbolic form for an enabled member.
                    # The display flags and stored Value do not select this branch.
                    if (not group.findtext("Identifier") or not preset.findtext("Identifier")) and hasattr(
                            self.libraries, "localized_preset_symbol"):
                        return self.libraries.localized_preset_symbol(namespace, group, preset)
                    prefix = self.name(group, f"lib{namespace}_ge_", namespace) + "_"
                    return self.name(preset, prefix, namespace)
        literal = self.preset_values.get(preset, preset.findtext("Value"))
        if literal:
            return literal
        _fail(preset, "missing preset Galaxy value")

    def call(self, ref, environment, library=None, event_trigger=None, sibling_index=None, *, setup_only=False):
        library = self.namespace if library is None else library
        call = self.lookup(ref, "FunctionCall", library)
        if call in self.active:
            _fail(call, "cyclic function call")
        namespace = ref.get("Library", library)
        definition = call.find("FunctionDef")
        fn = self.lookup(definition, "FunctionDef", namespace)
        # A call is already an ancestor while evaluating its arguments. This
        # matters when the input of an inner group loop asks for its current unit.
        self.call_stack.append((call, fn, definition.get("Library", namespace)))
        self.active.add(call)
        try:
            if setup_only:
                self.arguments(call, fn, environment, namespace, definition.get("Library", namespace), setup_only=True)
                return ""
            return self.call_text(call, environment, namespace, event_trigger, sibling_index)
        finally:
            self.call_stack.pop()
            self.active.remove(call)

    def arguments(self, call, fn, environment, namespace, library, template=None, *, setup_only=False):
        params = {}
        for arg in call.findall("Parameter"):
            actual = self.lookup(arg, "Param", namespace)
            slot = actual.find("ParameterDef")
            if slot is None:
                _fail(actual, "call argument missing ParameterDef")
            key = (slot.get("Library", arg.get("Library", namespace)), slot.get("Id"))
            params.setdefault(key, []).append(arg)
        args = []
        named = {}
        inputs = {}
        used = None
        exact_names = None
        if template is not None:
            source = template.text or ""
            requested = set(re.findall(r"#PARAM\(\s*(\w+)", source, re.I))
            requested.update(re.findall(r"#INITAUTOVAR\([^,]+,\s*(\w+)", source, re.I))
            requested.update(re.findall(r"#PRESETIDENT\(\s*(\w+)", source, re.I))
            requested.update(re.findall(r"#AUTOVAR\([^,]+,\s*param:(\w+)", source, re.I))
            used = {n.lower() for n in requested}
            if (not library or library in self.embedded) and fn.find("FlagCustomScript") is not None:
                exact_names = requested.copy()
        by_key = {}
        for slot in fn.findall("Parameter"):
            if slot.get("Type") == "Comment":
                continue
            key = (slot.get("Library", library), slot.get("Id"))
            formal = self.lookup(slot, "ParamDef", library)
            if formal.find("Disabled") is not None:
                continue
            passed = params.pop(key, [])
            identifier = formal.findtext("Identifier", "")
            if not identifier and used and key[0] in self.embedded:
                identifier = self.name(formal, "lp_", key[0])[3:]
            elif not identifier and key[0] and hasattr(self.libraries, "resolved_identifier"):
                identifier = self.libraries.resolved_identifier(key[0], formal) or ""
            if exact_names is not None and used:
                if not identifier:
                    identifier = self.name(formal, "lp_", key[0])[3:]
                exact_names.discard(identifier)
            identifier = identifier.lower()
            if setup_only or (used is not None and identifier not in used):
                # The editor walks all formal slots in mode 5, even when the
                # template does not substitute a value for a slot in mode 1.
                if not self.expression_value_only:
                    default = formal.find("Default")
                    for ref in passed or ([default] if default is not None else []):
                        self.expression(ref, environment, namespace if passed else key[0], setup_only=True)
                continue
            if passed:
                if len(passed) > 1 and formal.find("ParamFlagMultiple") is None:
                    _fail(call, f"duplicate argument for {_label(formal)}")
                refs, ref_library = passed, namespace
            else:
                if exact_names is not None:
                    _fail(call, "missing stored template argument for " + _label(formal))
                default = formal.find("Default")
                if default is None and formal.find("ParamFlagMultiple") is None:
                    _fail(call, "missing argument for " + _label(formal))
                refs, ref_library = ([default] if default is not None else []), key[0]
            values = [self.expression(ref, environment, ref_library) for ref in refs]
            actuals = [(self.lookup(ref, "Param", ref_library), ref.get("Library", ref_library)) for ref in refs]
            if formal.find("ParamFlagReference") is not None and formal.find('ParameterType/Type[@Value="unit"]') is not None:
                values = [self.unit_reference(param, expr) for (param, _), expr in zip(actuals, values)]
            args.extend(values)
            by_key[key] = values
            if identifier:
                if identifier in named:
                    _fail(call, "ambiguous formal parameter " + identifier)
                named[identifier] = values
                inputs[identifier] = actuals
        if exact_names:
            _fail(call, "unknown template parameter " + ", ".join(sorted(exact_names)))
        if params:
            _fail(call, "argument does not match a declared ParameterDef")
        return args, named, inputs, by_key

    def unit_reference(self, param, expression):
        # Build 98370, 0x6170B0 -> 0x3BF1C0 / 0x3BF3A0 (only wraps type 30 == unit):
        # kind 3 (Variable, including array/struct paths) -> UnitRefFromVariable("...")
        # kind 0 (FunctionCall) or kind 4 (Value literal) -> UnitRefFromUnit(...)
        # kind 1 (Preset, e.g. c_unitNull -> null), kind 2 (Parameter), kind 5/6 -> unwrapped
        if param.find("FunctionCall") is not None:
            return f"UnitRefFromUnit({expression})"
        if param.find("Variable") is not None:
            return f"UnitRefFromVariable({_quoted(expression)})"
        if param.find("Preset") is not None or param.find("Parameter") is not None:
            return expression
        if param.find("ExpressionType") is not None or param.find("ScriptCode") is not None:
            return expression
        return f"UnitRefFromUnit({expression})"

    def subfunctions(self, call, fn, environment, namespace, library):
        slots, groups, restrictions = {}, {}, {}
        for slot in fn.findall("SubFunctionType"):
            spec = self.lookup(slot, "SubFuncType", library)
            key = slot.get("Library", library), slot.get("Id")
            name = spec.findtext("Identifier", "")
            if not name and key[0] in self.embedded:
                name = self.name(spec, "", key[0])
            elif not name and key[0] and hasattr(self.libraries, "resolved_identifier"):
                name = self.libraries.resolved_identifier(key[0], spec) or ""
            name = name.lower()
            kinds = [kind for kind in ("Action", "Condition") if spec.find(kind) is not None]
            if not name or len(kinds) != 1 or name in groups:
                _fail(call, f"unsupported subfunction slot {_label(spec)}")
            slots[key] = name
            groups[name] = (kinds[0], [])
            required = spec.find("FunctionDef")
            if required is not None:
                restrictions[key] = self.lookup(required, "FunctionDef", key[0])
        for ref in call.findall("FunctionCall"):
            obj = self.lookup(ref, library=namespace)
            if obj.find("Disabled") is not None or obj.get("Type") == "Comment":
                continue
            role = obj.find("SubFunctionType")
            if role is None:
                _fail(obj, "nested call missing SubFunctionType")
            key = role.get("Library", ref.get("Library", namespace)), role.get("Id")
            if key not in slots:
                _fail(obj, f"subfunction slot {key} is not declared by {_label(fn)}")
            if key in restrictions and self.lookup(obj.find("FunctionDef"), "FunctionDef", ref.get("Library", namespace)) is not restrictions[key]:
                _fail(obj, f"function does not meet the restriction for subfunction slot {key}")
            kind, children = groups[slots[key]]
            def build(ref=ref, kind=kind, idx=len(children), siblings=children):
                position = (idx, len(siblings))
                if kind == "Condition":
                    return self.call(ref, environment, namespace, sibling_index=position)
                return self.action_text(ref, environment, namespace, position)
            children.append((build, obj))
        return groups

    def call_text(self, call, environment, namespace, event_trigger, sibling_index):
        _children(call, {"FunctionDef", "Parameter", "ScriptCode", "Label", "SubFunctionType", "FunctionCall"})
        if call.find("SubFunctionType") is not None and sibling_index is None:
            _fail(call, "subfunction call outside its parent")
        ref = call.find("FunctionDef")
        _, fn, library = self.call_stack[-1]
        name = fn.findtext("Identifier")
        template = fn.find("ScriptCode")
        local_custom = (not library or library in self.embedded) and fn.find("FlagCustomScript") is not None
        inline = template is not None and (local_custom or library and (
            fn.find("FlagOperator") is not None or fn.find("FlagSubFunctions") is not None
            or fn.find("FlagCustomAI") is not None))
        args, named, inputs, by_key = self.arguments(call, fn, environment, namespace, library, template if inline else None)
        if not inline and (call.find("ScriptCode") is not None or fn.find("FlagCustomScript") is not None):
            if call.find("FunctionCall") is None and (fn.find("FlagCustomScript") is not None):
                code_el = call.find("ScriptCode")
                return Expansion([(_code(code_el), call)]) if code_el is not None else Expansion([])
            _fail(call, "unsupported embedded script call")
        # Build 98370, 0x6CD740: FlagCustomAI (0x1000) without custom AI falls back to ScriptCode or default return.
        if fn.find("FlagCustomAI") is not None and template is None:
            ret = self.type_name(fn, "ReturnType") if fn.find("ReturnType") is not None else "void"
            return _default_value_for_type(ret)
        if inline:
            if event_trigger is not None:
                _fail(call, "unsupported template event")
            supported_flags = {"FlagAction", "FlagSubFunctions", "FlagOperator", "FlagAllowBreak", "FlagCall",
                               "FlagCondition", "FlagCustomScript", "FlagHidden", "FlagRestricted", "FlagCustomAI"}
            unknown = [c.tag for c in fn if c.tag.startswith("Flag") and c.tag not in supported_flags]
            if unknown:
                _fail(call, "unsupported template flags " + ", ".join(unknown))
            if fn.find("FlagAction") is None and _code(template).rstrip().endswith(";"):
                _fail(call, "expression template with an unverified statement terminator")
            groups = self.subfunctions(call, fn, environment, namespace, library)
            try:
                def command(cmd_name, arguments):
                    return self.template_command(call, cmd_name, arguments, named, inputs)
                return expand_template(_code(template), call, named, groups, sibling_index=sibling_index,
                                       command=command)
            except TemplateError as exc:
                _fail(call, str(exc))
        # Build 98370, 0x6CD740: FlagSubFunctions (0x40) without ScriptCode expands all SubFunctionType slots in order.
        if template is None and fn.find("FlagSubFunctions") is not None:
            groups = self.subfunctions(call, fn, environment, namespace, library)
            parts = []
            for slot_name in groups:
                expanded = expand_template(f"#SUBFUNCS({slot_name})", call, {}, groups, sibling_index=sibling_index)
                if expanded:
                    if parts:
                        parts.append(("\n", call))
                    parts.extend(expanded.parts)
            return Expansion(parts)
        if any(self.lookup(c, library=namespace).get("Type") != "Comment"
               and self.lookup(c, library=namespace).find("Disabled") is None
               for c in call.findall("FunctionCall")):
            _fail(call, f"unsupported nested actions for {_label(fn)}")
        # Build 98370, 0x6CD740 -> 0x6D1340: FlagOperator (0x20) without ScriptCode joins all params with " " in (...).
        if template is None and fn.find("FlagOperator") is not None:
            return "(" + " ".join(args) + ")"
        # Build 98370, 0x6CD740 + 0x6D5F50: FlagInline (0x4000) expands eligible single-call body inline.
        if template is None and fn.find("FlagInline") is not None and _can_inline_function(fn):
            body_ref = next(c for c in fn.findall("FunctionCall") if c.get("Type") == "FunctionCall")
            self.inline_stack.append(by_key)
            try:
                return self.call(body_ref, environment, library, event_trigger=event_trigger, sibling_index=sibling_index)
            finally:
                self.inline_stack.pop()
        allowed_flags = {"FlagAction", "FlagCondition", "FlagCall", "FlagEvent", "FlagNative",
                         "FlagNoScriptPrefix", "FlagHidden", "FlagRestricted", "FlagInline",
                         "FlagAllowBreak", "FlagCreateThread"}
        unsupported = [c.tag for c in fn if c.tag.startswith("Flag") and c.tag not in allowed_flags]
        if unsupported or fn.find("SubFunctionType") is not None or fn.find("ScriptCode") is not None:
            _fail(call, f"unsupported function expansion for {_label(fn)} ({', '.join(unsupported)})")
        if (fn.find("FlagEvent") is not None) != (event_trigger is not None):
            _fail(call, "event function used outside event initialization or non-event used as event")
        if event_trigger is not None:
            args.insert(0, event_trigger)
        plain = any(fn.find(flag) is not None for flag in _NO_PREFIX_FUNCTION_FLAGS)
        prefix = "" if plain else (f"lib{library}_gf_" if library else "gf_")
        return f"{self.name(fn, prefix, library)}({', '.join(args)})"

    def _param_galaxy_type(self, value, namespace):
        # Build 98370, 0x5FFF70 + 0x66D8F0: resolve a Param element's Galaxy type string and (gui_type, is_const_literal).
        var = value.find("Variable")
        formal = value.find("Parameter")
        fncall = value.find("FunctionCall")
        preset = value.find("Preset")
        expr_type = value.find("ExpressionType")
        literal = value.find("ValueType")
        member = value.find("StructMember")
        if member is not None:
            # Follow final StructMember's Variable type.
            cur = member
            cur_lib = namespace
            while True:
                p = self.lookup(cur, "Param", cur_lib)
                next_m = p.find("StructMember")
                if next_m is None:
                    vref = p.find("Variable")
                    vdecl = self.lookup(vref, "Variable", cur.get("Library", cur_lib))
                    return self.type_name(vdecl, "VariableType").split("[", 1)[0], False
                cur_lib = cur.get("Library", cur_lib)
                cur = next_m
        if fncall is not None:
            nested = self.lookup(fncall, "FunctionCall", namespace)
            nlib = fncall.get("Library", namespace)
            fref = nested.find("FunctionDef")
            nfn = self.lookup(fref, "FunctionDef", nlib)
            return self.type_name(nfn, "ReturnType", library=fref.get("Library", nlib)), False
        if var is not None:
            decl = self.lookup(var, "Variable", namespace)
            vlib = var.get("Library", namespace)
            vtype = self.type_name(decl, "VariableType", library=vlib).split("[", 1)[0]
            # 0x6E3400: const Variable is compile-time const iff <Constant/> and its init is not a FunctionCall or non-const literal.
            is_const = False
            if decl.find("VariableType/Constant") is not None:
                init_ref = decl.find("Value")
                if init_ref is None:
                    is_const = True
                else:
                    init_p = self.lookup(init_ref, "Param", vlib)
                    if init_p.find("FunctionCall") is None:
                        gui_t = decl.find("VariableType/Type")
                        gui_name = gui_t.get("Value", "") if gui_t is not None else ""
                        is_literal_init = (init_p.find("Variable") is None and init_p.find("Parameter") is None
                                           and init_p.find("Preset") is None and init_p.find("ExpressionType") is None)
                        is_const = not (is_literal_init and gui_name in _NON_CONST_LITERAL_TYPES)
            return vtype, is_const
        if formal is not None:
            fdecl = self.lookup(formal, "ParamDef", namespace)
            return self.type_name(fdecl, "ParameterType", library=formal.get("Library", namespace)), False
        if preset is not None:
            # Resolve PresetValue -> owning Preset -> BaseType.
            p_ns = preset.get("Library", namespace)
            p_id = preset.get("Id")
            if p_ns:
                for owner_lib, group in self._external_preset_owners(p_ns, p_id):
                    if owner_lib == p_ns:
                        base = _galaxy_type(_preset_base(group))
                        if base:
                            return base, True
            for (kind, _), group in self.elements.items():
                if kind == "Preset" and not p_ns:
                    if any(it.get("Id") == p_id for it in group.findall('Item[@Type="PresetValue"]')):
                        base = _galaxy_type(_preset_base(group))
                        if base:
                            return base, True
            return "int", True
        if expr_type is not None:
            ekind = _galaxy_type(expr_type.get("Type", ""))
            if ekind:
                return ekind, False
        if literal is not None:
            gui_kind = literal.get("Type", "")
            if gui_kind == "preset":
                ve = value.find("ValueElement")
                if ve is not None:
                    grp = self.lookup(ve, "Preset", namespace)
                    return _galaxy_type(_preset_base(grp)) or "int", True
                return "int", True
            gtype = _galaxy_type(gui_kind)
            if gtype:
                return gtype, gui_kind not in _NON_CONST_LITERAL_TYPES
        if value.find("ScriptCode") is not None:
            pdef_ref = value.find("ParameterDef")
            if pdef_ref is not None:
                pdef = self.lookup(pdef_ref, "ParamDef", namespace)
                return self.type_name(pdef, "ParameterType", library=pdef_ref.get("Library", namespace)), False
        return None, False

    def _param_preset_group(self, value, namespace):
        # 0x6D14B0: resolve whether a Param's type is a Preset (type 60) and return (library, group).
        literal = value.find("ValueType")
        if literal is not None and literal.get("Type") == "preset":
            ve = value.find("ValueElement")
            if ve is not None:
                return ve.get("Library", namespace), self.lookup(ve, "Preset", namespace)
        preset = value.find("Preset")
        if preset is not None:
            p_ns = preset.get("Library", namespace)
            p_id = preset.get("Id")
            if p_ns:
                for owner_lib, group in self._external_preset_owners(p_ns, p_id):
                    if owner_lib == p_ns:
                        return owner_lib, group
            else:
                for (kind, _), group in self.elements.items():
                    if kind == "Preset":
                        if any(it.get("Id") == p_id for it in group.findall('Item[@Type="PresetValue"]')):
                            return "", group
        for tag, target_kind, container in (("Variable", "Variable", "VariableType"),
                                            ("Parameter", "ParamDef", "ParameterType")):
            ref = value.find(tag)
            if ref is not None:
                decl = self.lookup(ref, target_kind, namespace)
                t = decl.find(container + "/Type")
                if t is not None and t.get("Value") == "preset":
                    te = decl.find(container + "/TypeElement")
                    if te is not None:
                        return te.get("Library", ref.get("Library", namespace)), self.lookup(te, "Preset", ref.get("Library", namespace))
        return None, None

    def template_command(self, call, macro, args, parameters, inputs):
        if macro == "CUSTOM":
            code = call.find("ScriptCode")
            return _code(code) if code is not None else ""
        if macro == "DEFRETURN":
            # Build 98370, 0x6CE680 -> 0x3BCC20.
            if self.return_type == "trigger callback":
                return "true"
            return _default_value_for_type(self.return_type or "void")
        if macro == "PRESETIDENT":
            # Build 98370, 0x6D14B0 -> 0x6DEC30: <preset_name>_Ident(<expr>) if PresetGenIdentFunc, else null.
            if len(args) != 1:
                _fail(call, "invalid #PRESETIDENT arguments")
            key = args[0].lower()
            if not inputs.get(key) or not parameters.get(key):
                return "null"
            p_lib, group = self._param_preset_group(*inputs[key][0])
            if group is not None and group.find("PresetGenIdentFunc") is not None:
                prefix = f"lib{p_lib}_ge_" if p_lib else "ge_"
                return f"{self.name(group, prefix, p_lib)}_Ident({parameters[key][0]})"
            return "null"
        if macro in ("SMARTBREAK", "SMARTCONTINUE"):
            # Build 98370, 0x6C54B0 + 0x6C7C20 + 0x3BC840/0x3BCB70:
            # walk current call & parent FunctionCalls while each child has SubFunctionType;
            # emit break;/continue; if ANY FunctionDef on that chain has FlagAllowBreak (0x200).
            idx = len(self.call_stack) - 1
            while idx >= 0:
                cur_call, cur_fn, _ = self.call_stack[idx]
                if cur_fn.find("FlagAllowBreak") is not None:
                    return "break;" if macro == "SMARTBREAK" else "continue;"
                if cur_call.find("SubFunctionType") is None:
                    break
                idx -= 1
            return ""
        if macro not in {"AUTOVAR", "INITAUTOVAR"} or self.auto_vars is None or len(args) not in (1, 2):
            _fail(call, "unsupported GUI command #" + macro)
        key = args[0]
        if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", key):
            _fail(call, "invalid automatic variable name")
        declaring_call = call
        outside_context = False
        if len(args) == 2 and args[1].lower() == "parent":
            if macro != "AUTOVAR" or len(self.call_stack) < 2:
                _fail(call, "missing parent automatic variable")
            declaring_call = self.call_stack[-2][0]
        if len(args) == 2 and args[1].lower().startswith("ancestor:"):
            target_name = args[1].split(":", 1)[1].lower()
            for ancestor, fn, _ in reversed(self.call_stack[:-1]):
                if fn.findtext("Identifier", "").lower() == target_name:
                    declaring_call = ancestor
                    break
            else:
                # Build 98370, 0x6CE680 LABEL_215..LABEL_250: emits EDSTR_WARNING_FUNCTIONOUTSIDECONTEXT,
                # keeps v219 = current call ID, and declares '<arg2> auto<ID>_<key>;' locally.
                outside_context = True
                cur_fn = self.call_stack[-1][1] if self.call_stack else call
                fn_label = cur_fn.findtext("Identifier") or _label(cur_fn)
                self.warnings.append({
                    "code": "function_outside_context",
                    "trigger_object": _label(call),
                    "message": f"Function '{fn_label}' used outside enclosing '{args[1].split(':', 1)[1]}'",
                    "hint": "SC2Editor Build 98370 对此发出 EDSTR_WARNING_FUNCTIONOUTSIDECONTEXT 并输出非法声明，请检查循环上下文。",
                    "detail": f"{_label(call)}: no enclosing {args[1]} for automatic variable '{key}'",
                })
        name = "auto" + declaring_call.get("Id") + "_" + key
        if declaring_call is not call:
            self.auto_references.setdefault(name, call)
            return name
        if macro == "AUTOVAR" and len(args) == 1 and name in self.auto_vars:
            return name
        kind = args[1] if len(args) == 2 else "int"
        if macro == "AUTOVAR" and len(args) == 2 and kind.lower().startswith("param:"):
            # Build 98370, 0x6CE680: #AUTOVAR(var, param:<ParamName>) resolves actual param's Galaxy type.
            pname = kind.split(":", 1)[1].lower()
            if not inputs.get(pname):
                _fail(call, f"unresolved #AUTOVAR param:{pname}")
            resolved, _ = self._param_galaxy_type(*inputs[pname][0])
            if not resolved:
                _fail(call, f"cannot determine type for #AUTOVAR param:{pname}")
            kind = resolved
        assignment = initial = None
        if macro == "INITAUTOVAR":
            if len(args) != 2 or len(parameters.get(kind.lower(), ())) != 1:
                _fail(call, "unresolved #INITAUTOVAR input")
            expression = parameters[kind.lower()][0]
            resolved_type, is_const = self._param_galaxy_type(*inputs[kind.lower()][0])
            if not resolved_type:
                _fail(call, "unsupported #INITAUTOVAR input type")
            kind = resolved_type
            if is_const:
                initial = expression
            else:
                assignment = expression
        if not outside_context and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_<>]*", kind):
            _fail(call, "unsupported automatic variable type " + kind)
        decl = f"{kind} {name};" if initial is None else f"const {kind} {name} = {initial};"
        if name in self.auto_vars and self.auto_vars[name][0] != decl:
            _fail(call, "conflicting declarations of " + name)
        self.auto_vars[name] = (decl, declaring_call)
        if macro == "AUTOVAR":
            return name
        return f"{name} = {assignment};" if assignment is not None else ""

    def enabled_refs(self, owner, tag, library=None):
        for ref in owner.findall(tag):
            item = self.lookup(ref, library=library)
            if item.get("Type") != "Comment" and item.find("Disabled") is None:
                yield ref

    def action_text(self, ref, env, namespace=None, sibling_index=None):
        namespace = self.namespace if namespace is None else namespace
        parent_setup = self.text_setup
        self.text_setup = []
        try:
            result = self.call(ref, env, namespace, sibling_index=sibling_index)
            node = self.lookup(ref, library=namespace)
            if not isinstance(result, Expansion):
                result += ";"
            if not self.text_setup:
                return result
            parts = result.parts if isinstance(result, Expansion) else [(result, node)]
            return Expansion([*self.text_setup, *parts])
        finally:
            self.text_setup = parent_setup

    def statement(self, ref, env, indent):
        node = self.lookup(ref)
        result = self.action_text(ref, env)
        if not isinstance(result, Expansion):
            result = Expansion([(result, node)])
        for line, origin in result.lines_with_owners(node):
            self.emit(indent + line, origin)

    def variables(self, items, env, local=False):
        statements = []
        declarations = []
        counter_slots = {}
        for var in items:
            _children(var, {"Identifier", "VariableType", "Value", "Label"})
            kind = self.type_name(var, "VariableType")
            const = var.find("VariableType/Constant") is not None
            name = self.name(var, "lv_" if local else "gv_")
            value = var.find("Value")
            declaration = kind + " " + name
            if const:
                if value is None:
                    _fail(var, "missing constant initializer")
                if "[" in kind:
                    _fail(var, "unsupported constant array initializer")
                declaration = "const " + declaration + " = " + self.expression(value, env)
            else:
                statements.extend(self.initialization(var, name, env, counter_slots, ()))
            declarations.append((var, ("    " if local else "") + declaration + ";"))
        counters = dict(counter_slots[key] for key in sorted(counter_slots))
        if local:
            for counter, origin in counters.items():
                self.emit("    int " + counter + ";", origin)
        for var, declaration in declarations:
            self.emit(declaration, var)
        return statements, counters

    def initialization(self, var, name, env, counters, structures, library=None):
        # 6E4600 opens array loops for the instance. 6E24A0 visits each
        # enabled member with the instance's qualified name and depth + 1.
        library = self.namespace if library is None else library
        bounds = list(self.array_bounds(var, "VariableType", library))
        depth = len(structures)
        indices = [base + (str(depth) if depth else "") for base in ("init_i", "init_j", "init_k")][:len(bounds)]
        target = name + "".join(f"[{index}]" for index in indices)
        descriptor = var.find("VariableType/Type")
        value = var.find("Value")
        if descriptor is not None and descriptor.get("Value") == "struct":
            if value is not None:
                _fail(var, "unverified explicit structure initializer")
            type_ref = var.find("VariableType/TypeElement")
            struct = self.lookup(type_ref, "Structure", library)
            struct_library = type_ref.get("Library", library)
            if struct in structures:
                _fail(var, "recursive structure initializer")
            body = []
            for ref in self.enabled_refs(struct, "Variable", struct_library):
                field_library = ref.get("Library", struct_library)
                field = self.lookup(ref, "Variable", struct_library)
                field_name = target + "." + self.name(field, "lv_", field_library)
                body.extend(self.initialization(field, field_name, env, counters, (*structures, struct), field_library))
        else:
            if value is None:
                return []
            expression = self.expression(value, env, library)
            if self.default_value(value, expression, library):
                return []
            body = [(var, f"{target} = {expression};")]
        if not body:
            return []
        if len(bounds) > len(indices):
            _fail(var, "array initialization supports up to three dimensions")
        for dimension in reversed(range(len(bounds))):
            index, limit = indices[dimension], bounds[dimension]
            counters.setdefault((depth, dimension), (index, var))
            head = f"for ({index} = 0; {index} <= {limit}; {index} += 1) {{"
            body = [(var, head), *((owner, "    " + line) for owner, line in body), (var, "}")]
        return body

    def default_value(self, ref, initializer, library=None):
        # 6E3A50 delegates to the initializer object's virtual method. In
        # particular a zero-valued bit preset and a direct zero have different
        # results even though their rendered Galaxy expressions are identical.
        param = self.lookup(ref, "Param", library)
        defaults = {"0", "false", "null"}
        if param.find("Preset") is not None:
            return initializer.lower() in defaults
        if param.find("ScriptCode") is not None:
            return _code(param.find("ScriptCode")).lower() in defaults
        if any(param.find(tag) is not None for tag in ("FunctionCall", "Variable", "Parameter")):
            return False
        descriptor = param.find("ValueType")
        if descriptor is None:
            return False
        kind = descriptor.get("Type")
        literal = param.findtext("Value", "")
        if kind == "fixed":
            return _fixed_value(param, literal) == 0
        if kind in {"cinematic", "difficulty", "playercolor"}:
            return initializer == "0"
        if kind in {"abilcmd", "camerainfo", "color", "datetime", "doodad", "point", "region", "soundlink",
                    "text", "trigger", "unit", "unitfilter", "unitgroup", "preset", "gamelink", "filepath",
                    "timeofday", "water", "targetfilter", "attributevalue", "userfield", "userinstance",
                    "reference", "catalogscope", "catalogfieldname", "catalogfieldpath", "catalogentry",
                    "layoutframerel"}:
            return False
        return literal.lower() in defaults

    def structure(self, item):
        _children(item, {"Identifier", "Label", "Variable"})
        self.emit("struct " + self.name(item, "gs_") + " {", item)
        field_names = set()
        for ref in self.enabled_refs(item, "Variable"):
            field = self.lookup(ref, "Variable")
            _children(field, {"Identifier", "Label", "VariableType", "Value"})
            kind = self.type_name(field, "VariableType")
            if field.find("VariableType/Constant") is not None:
                _fail(field, "unsupported constant structure field")
            name = self.name(field, "lv_")
            if name in field_names:
                _fail(field, f"ambiguous structure field {name}")
            field_names.add(name)
            self.emit(f"    {kind} {name};", field)
        self.emit("};", item)

    def function_signature(self, fn):
        _children(fn, {"Identifier", "FlagAction", "FlagCall", "FlagCondition", "FlagCreateThread",
                       "FlagRestricted", "FlagHidden", "FlagInline", "FlagAllowBreak", "FlagNoScriptPrefix",
                       "FlagEvent", "Deprecated", "Parameter", "ReturnType", "Variable", "FunctionCall", "Label"})
        kind = self.type_name(fn, "ReturnType") if fn.find("ReturnType") is not None else "void"
        params = {}
        formals = []
        if fn.find("FlagEvent") is not None:
            # 0x6D8EC0: FlagEvent injects 'trigger t' as the first formal parameter.
            formals.append("trigger t")
        for slot in fn.findall("Parameter"):
            if slot.get("Type") == "Comment":
                continue
            param = self.lookup(slot, "ParamDef")
            if param.find("Disabled") is not None:
                continue
            owner = slot.get("Library", self.namespace)
            params[param] = "lp_"
            # 0x6DE360 -> 0x3BF8B0: struct (type 61) formal params emit structref<gs_...>.
            ptype = param.find("ParameterType/Type")
            is_struct = ptype is not None and ptype.get("Value") == "struct"
            formal = self.type_name(param, "ParameterType", owner, reference=is_struct)
            formal += " " + self.name(param, "lp_", owner)
            formals.append(formal)
        plain = any(fn.find(flag) is not None for flag in _NO_PREFIX_FUNCTION_FLAGS)
        prefix = "" if plain else "gf_"
        return f"{kind} {self.name(fn, prefix)} ({', '.join(formals)})", params

    def begin_thread_function(self, fn, signature, env):
        plain = any(fn.find(flag) is not None for flag in _NO_PREFIX_FUNCTION_FLAGS)
        name = self.name(fn, "" if plain else "gf_")
        trigger = "auto_" + name + "_Trigger"
        callback = trigger + "Func"
        params = [(param, self.type_name(param, "ParameterType"), self.name(param, prefix))
                  for param, prefix in env.items()]
        self.emit(f"trigger {trigger} = null;", fn)
        for param, kind, ident in params:
            self.emit(f"{kind} auto_{name}_{ident};", param)
        self.emit(signature + " {", fn)
        for param, _, ident in params:
            self.emit(f"    auto_{name}_{ident} = {ident};", param)
        self.emit(f"    if ({trigger} == null) {{", fn)
        self.emit(f'        {trigger} = TriggerCreate("{callback}");', fn)
        self.emit("    }", fn)
        self.emit(f"    TriggerExecute({trigger}, false, false);", fn)
        self.emit("}", fn)
        self.emit(f"bool {callback} (bool testConds, bool runActions) {{", fn)
        for param, kind, ident in params:
            self.emit(f"    {kind} {ident} = auto_{name}_{ident};", param)

    def function(self, fn):
        signature, env = self.function_signature(fn)
        threaded = fn.find("FlagCreateThread") is not None and fn.find("FlagAction") is not None
        if threaded:
            if fn.find("ReturnType") is not None and self.type_name(fn, "ReturnType") != "void":
                _fail(fn, "thread action with a non-void signature")
            self.begin_thread_function(fn, signature, env)
        else:
            self.emit(signature + " {", fn)
        self.locals(fn, env)
        calls = list(self.enabled_refs(fn, "FunctionCall"))
        if fn.find("Deprecated") is not None:
            # Build 98370, 0x6D8B70: Deprecated wrapper emits only the last FunctionCall,
            # prepending 'return ' if the function returns a non-void value.
            if calls:
                last_ref = calls[-1]
                ret = self.type_name(fn, "ReturnType") if fn.find("ReturnType") is not None else "void"
                if not threaded and ret != "void":
                    node = self.lookup(last_ref)
                    expr = self.call(last_ref, env)
                    self.emit(f"    return {expr};", node)
                else:
                    self.statement(last_ref, env, "    ")
        else:
            for ref in calls:
                self.statement(ref, env, "    ")
        if threaded:
            self.emit("    return true;", fn)
        self.emit("}", fn)
        self.finish_locals()

    def locals(self, owner, env):
        self.auto_vars = {}
        self.auto_references = {}
        self.auto_owner = owner
        bool_default = owner.get("Type") == "Trigger" or owner.find("FlagCreateThread") is not None
        self.return_type = ("trigger callback" if bool_default else
                            self.type_name(owner, "ReturnType") if owner.find("ReturnType") is not None else "void")
        variables = [self.lookup(ref, "Variable") for ref in self.enabled_refs(owner, "Variable")]
        env.update({v: "lv_" for v in variables})
        assignments, _ = self.variables(variables, env, local=True)
        self.auto_position = len(self.lines)
        for variable, assignment in assignments:
            self.emit("    " + assignment, variable)

    def finish_locals(self):
        for name, call in self.auto_references.items():
            if name not in self.auto_vars:
                _fail(call, "unresolved automatic variable " + name)
        if self.auto_vars:
            count = len(self.auto_vars)
            for line in range(len(self.lines), self.auto_position, -1):
                if line in self.origins:
                    self.origins[line + count] = self.origins.pop(line)
            declarations = []
            ordered = self.ordered_automatic_variables()
            for index, (text, owner) in enumerate(ordered, self.auto_position + 1):
                declarations.append("    " + text)
                self.origins[index] = self.origin(owner)
            self.lines[self.auto_position:self.auto_position] = declarations
        self.auto_vars = None
        self.return_type = None

    def ordered_automatic_variables(self):
        # Declaration discovery follows stored child order. The later body pass
        # emits in template slot order, which can visit Then before an earlier Else.
        by_call = {}
        for entry in self.auto_vars.values():
            by_call.setdefault(entry[1], []).append(entry)
        ordered = []
        visited = set()
        pending = [(self.auto_owner, self.namespace)]
        edge_tags = {"Event", "Condition", "Action", "FunctionCall", "Parameter", "Value",
                     "Variable", "Array", "StructMember"}
        while pending and by_call:
            obj, namespace = pending.pop()
            if obj in visited or obj.find("Disabled") is not None:
                continue
            visited.add(obj)
            ordered.extend(by_call.pop(obj, ()))
            for ref in reversed(list(obj)):
                if ref.tag in edge_tags and ref.get("Type") in {"FunctionCall", "Param", "Variable"}:
                    pending.append((self.lookup(ref, library=namespace), ref.get("Library", namespace)))
        if by_call:
            _fail(self.auto_owner, "cannot determine automatic variable declaration order")
        return ordered

    def trigger(self, item):
        _children(item, {"Identifier", "Label", "Variable", "Event", "Condition", "Action", "InitOff"})
        name = self.name(item, "gt_")
        self.section("Trigger: " + (self.strings.get(self.string_key(item, "Name")) or name))
        self.emit(f"bool {name}_Func (bool testConds, bool runActions) {{", item)
        env = {}
        self.locals(item, env)
        conditions = list(self.enabled_refs(item, "Condition"))
        if conditions:
            self.emit("    if (testConds) {", item)
            for ref in conditions:
                self.emit("        if (!(" + self.call(ref, env) + ")) {\n            return false;\n        }", self.lookup(ref))
            self.emit("    }", item)
        actions = list(self.enabled_refs(item, "Action"))
        if actions:
            self.emit("    if (!runActions) {\n        return true;\n    }", item)
            for ref in actions:
                self.statement(ref, env, "    ")
        self.emit("    return true;\n}", item)
        self.finish_locals()
        self.emit(f"\nvoid {name}_Init () {{\n    {name} = TriggerCreate(\"{name}_Func\");", item)
        if item.find("InitOff") is not None:
            self.emit(f"    TriggerEnable({name}, false);", item)
        for ref in self.enabled_refs(item, "Event"):
            self.emit("    " + self.call(ref, {}, event_trigger=name) + ";", self.lookup(ref))
        self.emit("}", item)

    def custom_scripts(self, customs, init):
        for item in customs:
            _children(item, {"Identifier", "Label", "ScriptCode", "InitFunc"})
            self.section("Custom Script: " + (self.strings.get(self.string_key(item, "Name")) or ""))
            for code in item.findall("ScriptCode"):
                self.emit(_code(code), item)
        self.section("Custom Script Initialization")
        self.emit(f"void {init} () {{")
        for item in customs:
            function = item.findtext("InitFunc", "").strip()
            if function:
                if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", function):
                    _fail(item, "invalid custom script initializer")
                self.emit(f"    {function}();", item)
        self.emit("}")

    def trigger_bodies(self, triggers, init):
        for item in triggers:
            self.trigger(item)
        self.section("Trigger Initialization")
        self.emit(f"void {init} () {{")
        for item in triggers:
            self.emit("    " + self.name(item, "gt_") + "_Init();", item)
        self.emit("}")

    def guarded_initializer(self, name, statements, counters=()):
        self.emit(f"bool {name}_completed = false;\n\nvoid {name} () {{")
        for counter, origin in counters:
            self.emit("    int " + counter + ";", origin)
        self.emit(f"    if ({name}_completed) {{\n        return;\n    }}\n    {name}_completed = true;")
        for origin, statement in statements:
            self.emit("    " + statement, origin)
        self.emit("}")

    def generate_library(self, preset_output):
        # 0x6605A0 calls the declaration and implementation passes for each sibling.
        prefix = f"lib{self.namespace}_"
        title = "Library: " + (self.strings.get("Library/Name/" + self.namespace) or "")
        self.section(title)
        declarations, ident_functions = preset_output
        if declarations:
            self.emit("// Preset Declarations")
            for origin, declaration in declarations:
                self.emit(declaration, origin)
        variables = [item for item in self.items if item.get("Type") == "Variable"]
        constants = [item for item in variables if item.find("VariableType/Constant") is not None]
        globals_ = [item for item in variables if item.find("VariableType/Constant") is None]
        if constants:
            self.emit("// Constants")
            self.variables(constants, {})
        structures = [item for item in self.items if item.get("Type") == "Structure"]
        if structures:
            self.emit("// Structures")
            for item in structures:
                self.structure(item)
        assignments, counters = [], {}
        if globals_:
            self.emit("// Variable Declarations")
            assignments, counters = self.variables(globals_, {})
        functions = [item for item in self.items if item.get("Type") == "FunctionDef" and _emits_function(item)]
        if functions:
            self.emit("// Function Declarations")
            for fn in functions:
                self.emit(self.function_signature(fn)[0] + ";", fn)
        triggers = [item for item in self.items if item.get("Type") == "Trigger"]
        if triggers:
            self.emit("// Trigger Declarations")
            for item in triggers:
                self.emit("trigger " + self.name(item, "gt_") + ";", item)
        if variables:
            self.emit("// Library Initialization\nvoid " + prefix + "InitVariables ();")

        self.section(title)
        initializers = []
        deps = getattr(self.libraries, "embedded_variable_initializers", {}).get(self.namespace, ())
        if deps:
            self.emit("// External Library Initialization\nvoid " + prefix + "InitLibraries () {")
            for init in deps:
                self.emit(f"    {init}();")
            self.emit("}")
            initializers.append(prefix + "InitLibraries")
        if variables:
            self.emit("// Variable Initialization")
            self.guarded_initializer(prefix + "InitVariables", assignments, counters.values())
            initializers.append(prefix + "InitVariables")
        customs = [item for item in self.items if item.get("Type") == "CustomScript"]
        if customs:
            self.custom_scripts(customs, prefix + "InitCustomScript")
            initializers.append(prefix + "InitCustomScript")
        for lines in ident_functions:
            for origin, line in lines:
                self.emit(line, origin)
        if functions:
            self.emit("// Functions")
            for fn in functions:
                self.function(fn)
        if triggers:
            self.trigger_bodies(triggers, prefix + "InitTriggers")
            initializers.append(prefix + "InitTriggers")
        self.section("Library Initialization")
        self.guarded_initializer(prefix + "InitLib", [(None, f"{init}();") for init in initializers])
        return prefix + "InitLib"

    def generate(self, library_scripts):
        def items(kind):
            return [e for e in self.items if e.get("Type") == kind]

        customs, triggers, variables, functions = map(items, ("CustomScript", "Trigger", "Variable", "FunctionDef"))
        functions = [fn for fn in functions if _emits_function(fn)]
        presets = items("Preset")
        preset_declarations, preset_ident_funcs = self.preset_declarations(presets)
        initializers = []
        self.emit("// Generated Map Script")
        lib_inits = []
        for path, init in library_scripts:
            if not re.fullmatch(r'[A-Za-z0-9_./\\-]+', path):
                raise TriggerGenerationError(f"unsupported library include path: {path!r}")
            self.emit(f'include "{path}"')
            if init:
                if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", init):
                    raise TriggerGenerationError(f"unsupported library initializer: {init!r}")
                lib_inits.append(init)
        # Populate sibling preset values before any library body can reference them.
        preset_outputs = {ident: lib.preset_declarations([item for item in lib.items if item.get("Type") == "Preset"])
                          for ident, lib in self.embedded.items()}
        for ident, lib in self.embedded.items():
            try:
                lib_inits.append(lib.generate_library(preset_outputs[ident]))
            except TriggerGenerationError as exc:
                raise TriggerGenerationError(f"Library {ident}: {exc}") from exc
            offset = len(self.lines)
            self.origins.update((offset + n, origin) for n, origin in lib.origins.items())
            self.lines.extend(lib.lines)
        if lib_inits:
            initializers.append("InitLibs")
            self.section("Library Initialization")
            self.emit("void InitLibs () {")
            for init in lib_inits:
                self.emit(f"    {init}();")
            self.emit("}")
        constants = [v for v in variables if v.find("VariableType/Constant") is not None]
        globals_ = [v for v in variables if v.find("VariableType/Constant") is None]
        if constants:
            self.section("Constants")
            self.variables(constants, {})
        if items("Structure"):
            self.section("Global Structures")
            for structure in items("Structure"):
                self.structure(structure)
        if presets:
            self.section("Global Preset Declarations")
            for value, declaration in preset_declarations:
                self.emit(declaration, value)
        if globals_:
            self.section("Global Variables")
            assignments, counters = self.variables(globals_, {})
            self.emit("\nvoid InitGlobals () {")
            for counter, origin in counters.items():
                self.emit("    int " + counter + ";", origin)
            for var, assignment in assignments:
                self.emit("    " + assignment, var)
            self.emit("}")
            initializers.append("InitGlobals")
        if functions:
            self.section("Global Function Declarations")
            for fn in functions:
                self.emit(self.function_signature(fn)[0] + ";", fn)
        if triggers:
            self.section("Trigger Variables")
            for item in triggers:
                self.emit("trigger " + self.name(item, "gt_") + ";", item)
        if customs:
            self.custom_scripts(customs, "InitCustomScript")
            initializers.append("InitCustomScript")
        if presets:
            self.section("Global Presets")
            for func_lines in preset_ident_funcs:
                for origin, line in func_lines:
                    self.emit(line, origin)
        if functions:
            self.section("Global Functions")
            for fn in functions:
                self.function(fn)
        if triggers:
            self.trigger_bodies(triggers, "InitTriggers")
            initializers.append("InitTriggers")
        self.section("Map Initialization")
        self.emit("void InitMap () {")
        for init in initializers:
            self.emit(f"    {init}();")
        self.emit("}")
        for lib in self.embedded.values():
            self.session_generated_names.extend(lib.session_generated_names)
            for warn in lib.warnings:
                self.warnings.append({**warn, "trigger_object": f"Library {lib.namespace} / {warn['trigger_object']}"})
        return GeneratedScript("\n".join(self.lines) + "\n", self.origins, self.session_generated_names, self.warnings)


def generate_map_script(triggers: bytes | ET.Element, *, trigger_strings: str | dict[str, str | None] = "", libraries=None,
                        library_scripts=None, game_text: dict[str, str | bool | None] | None = None,
                        allow_session_names: bool = False) -> GeneratedScript:
    """Generate code in memory; raise with the object identity if a reachable rule is unknown."""
    try:
        root = triggers if isinstance(triggers, ET.Element) else ET.fromstring(triggers)
        if getattr(libraries, "issues", ()):
            raise TriggerGenerationError("GUI library resolution: " + " | ".join(libraries.issues))
        if root.tag != "TriggerData":
            _fail(root, "expected TriggerData")
        embedded = {}
        if root.find("Root") is not None:
            for node in root.findall("Library"):
                ident = node.get("Id", "")
                if not re.fullmatch(r"(?:0|[1-9][0-9]{0,2}|[A-Za-z0-9]{4}|[A-F0-9]{8})", ident) or ident in embedded:
                    _fail(node, "invalid or duplicate embedded library ID")
                embedded[ident] = _Generator(node, trigger_strings, libraries, game_text,
                                             allow_session_names=allow_session_names, embedded=embedded)
        generator = _Generator(root, trigger_strings, libraries, game_text, allow_session_names=allow_session_names,
                               embedded=embedded)
        if library_scripts is None:
            library_scripts = libraries.library_scripts if libraries is not None else (("TriggerLibs/natives", None),)
        return generator.generate(library_scripts)
    except ET.ParseError as exc:
        raise TriggerGenerationError(f"invalid Triggers XML: {exc}") from exc
    except RecursionError as exc:
        raise TriggerGenerationError("trigger object nesting exceeds the supported depth") from exc
