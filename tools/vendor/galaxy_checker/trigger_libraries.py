"""Resolve GUI object references in the dependency context of a map."""
from __future__ import annotations

import re
from functools import cached_property
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

from .battlenet import TRIGGER_LIBRARY_LIST, TRIGGER_STRINGS_SUFFIX
from .official import OfficialLibraries
from .triggers import (
    TriggerGenerationError,
    _NON_CONST_LITERAL_TYPES,
    _NO_PREFIX_FUNCTION_FLAGS,
    _SKIP_FUNCTION_DEF_FLAGS,
    _preset_mode,
    display_identifier,
    preset_number,
)


def _referenced_libraries(document: ET.Element) -> set[str]:
    """Follow local object references from the map's ordered root items."""
    objects = {(e.get("Type"), e.get("Id")): e for e in document.findall("Element")}
    pending = list(document.findall("Root/Item"))
    seen = set()
    external = set()
    while pending:
        node = pending.pop()
        library = node.get("Library")
        if library and library != document.get("Id"):
            external.add(library)
            continue
        key = node.get("Type"), node.get("Id")
        if key in seen or key not in objects or key[0] == "Comment":
            continue
        seen.add(key)
        pending.extend(e for e in objects[key].iter() if e is not objects[key] and "Id" in e.attrib)
    return external


def _has_global_variable(root: ET.Element, library: str) -> bool:
    objects = {(e.get("Type"), e.get("Id")): e for e in root.findall("Element")}
    pending = list(root.findall("Root/Item"))
    seen = set()
    while pending:
        ref = pending.pop()
        key = ref.get("Type"), ref.get("Id")
        if key in seen or ref.get("Library", library) != library:
            continue
        seen.add(key)
        node = objects.get(key)
        if node is None or node.find("Disabled") is not None or node.find("Template") is not None:
            continue
        if key[0] == "Variable":
            return True
        if key[0] == "Category":
            pending.extend(node.findall("Item"))
    return False


class _PresetNames:
    def __init__(self, tables, scripts):
        self.table_paths = tables
        self.script_paths = scripts

    @cached_property
    def tables(self):
        tables = []
        for path in self.table_paths:
            local = {}
            for line in path.read_text(encoding="utf-8-sig").splitlines():
                if line.startswith(("Preset/Name/", "PresetValue/Name/")):
                    key, sep, value = line.partition("=")
                    if sep:
                        local[key] = value if local.get(key, value) == value else None
            tables.append(local)
        return tables

    @cached_property
    def constants(self):
        # Only declarations in the selected library script or its included header.
        constants = {}
        for path in self.script_paths:
            for name, value in re.findall(r"^const[ \t]+int[ \t]+(\w+)[ \t]*=[ \t]*"
                                          r"(-?\d+|0[xX][0-9a-fA-F]+)[ \t]*;",
                                          path.read_text(encoding="utf-8-sig"), re.MULTILINE):
                base = 16 if value.lower().startswith("0x") else 10
                constants[name] = None if name in constants else int(value, base)
        return constants

    def resolve(self, library, group, value, expected):
        matches = set()
        for table in self.tables:
            parts = []
            for node in (group, value):
                kind = node.get("Type")
                key = f"{kind}/Name/lib_{library}_{node.get('Id')}"
                label = table.get(key)
                name = node.findtext("Identifier") or (display_identifier(label, kind) if label else None)
                if not name:
                    break
                parts.append(name)
            if len(parts) == 2:
                symbol = f"lib{library}_ge_{parts[0]}_{parts[1]}"
                if self.constants.get(symbol) == expected:
                    matches.add(symbol)
        if len(matches) == 1:
            return matches.pop()
        reason = "ambiguous exported names" if matches else "no matching localized name and exported constant"
        raise TriggerGenerationError(f"PresetValue {library}/{value.get('Id')} (Preset {group.get('Id')}): {reason}")


class _HeaderAlignment:
    """Recover missing library element identifiers by 1-to-1 DFS alignment against Lib*_h.galaxy.

    SC2Editor emits library headers in Root DFS order (0x38B910 + 0x6C2CA0). Retail Blizzard
    libraries such as SwarmCampaignLib and Lib281DEC45 omit English TriggerStrings.txt, so
    aligning active XML declarations against the shipped *_h.galaxy header recovers exact
    identifiers deterministically whenever section counts and known identifiers match.
    """

    def __init__(self, library: str, root: ET.Element, header_path: Path | None):
        self.library = library
        self.root = root
        self.header_path = header_path

    @cached_property
    def _tables(self) -> tuple[dict[tuple[str, str], str], dict[str, str]]:
        identifiers: dict[tuple[str, str], str] = {}
        preset_symbols: dict[str, str] = {}
        if self.header_path is None:
            return identifiers, preset_symbols
        try:
            text = self.header_path.read_text(encoding="utf-8-sig")
        except OSError:
            return identifiers, preset_symbols

        root_node = self.root.find("Root")
        if root_node is None:
            return identifiers, preset_symbols
        elems = {(e.get("Type"), e.get("Id")): e for e in self.root.findall("Element")}
        seen = set()
        items: list[ET.Element] = []

        def dfs(parent: ET.Element):
            for ref in parent.findall("Item"):
                key = (ref.get("Type"), ref.get("Id"))
                if ref.get("Library") and key not in elems:
                    continue
                item = elems.get(key)
                if item is None or item in seen:
                    continue
                seen.add(item)
                if item.find("Disabled") is not None or item.find("Template") is not None or key[0] == "Comment":
                    continue
                if key[0] == "Category":
                    dfs(item)
                else:
                    items.append(item)

        dfs(root_node)

        # Parse header sections
        sections: dict[str | None, list[str]] = {}
        cur: str | None = None
        for raw_line in text.splitlines():
            s = raw_line.strip()
            if s.startswith("// "):
                cur = s[3:].strip()
                sections.setdefault(cur, [])
                continue
            if not s or s.startswith("//") or s.startswith("include "):
                continue
            sections.setdefault(cur, []).append(s)

        lib = re.escape(self.library)

        # 1. Preset Declarations -> exact lib<ID>_ge_<Group>_<Value> symbols
        xml_preset_vals: list[tuple[ET.Element, ET.Element, int]] = []
        has_extended = False
        for it in items:
            if it.get("Type") != "Preset":
                continue
            if it.find("PresetExtends") is not None:
                has_extended = True
                continue
            mode = _preset_mode(it)
            if mode == "PresetCustom":
                continue
            ordinal = 0
            for ref in it.findall("Item"):
                pv = elems.get((ref.get("Type"), ref.get("Id")))
                if pv is None or pv.get("Type") != "PresetValue":
                    continue
                enabled = pv.find("Disabled") is None
                val_num = preset_number(mode, ordinal if enabled else -1)
                xml_preset_vals.append((it, pv, val_num))
                if enabled:
                    ordinal += 1
        if not has_extended:
            h_presets = []
            for line in sections.get("Preset Declarations", []):
                m = re.match(rf"^const\s+int\s+(lib{lib}_ge_\w+)\s*=\s*(-?\d+|0[xX][0-9a-fA-F]+)\s*;$", line)
                if m:
                    base = 16 if m.group(2).lower().startswith("0x") else 10
                    h_presets.append((m.group(1), int(m.group(2), base)))
            if len(xml_preset_vals) == len(h_presets) and xml_preset_vals:
                valid = True
                for (grp, pv, expected_num), (sym, actual_num) in zip(xml_preset_vals, h_presets):
                    if actual_num != expected_num:
                        valid = False
                        break
                    gi = grp.findtext("Identifier")
                    vi = pv.findtext("Identifier")
                    if gi and vi and sym != f"lib{self.library}_ge_{gi}_{vi}":
                        valid = False
                        break
                if valid:
                    for (_, pv, _), (sym, _) in zip(xml_preset_vals, h_presets):
                        preset_symbols[pv.get("Id")] = sym

        # 2. Constants & Variable Declarations (0x6E3400 compile-time const split)
        def is_compile_const(var: ET.Element) -> bool:
            if var.find("VariableType/Constant") is None or var.find("VariableType/ArraySize") is not None:
                return False
            val_ref = var.find("Value")
            if val_ref is None:
                return True
            if val_ref.get("Library"):
                return True
            init_p = elems.get(("Param", val_ref.get("Id")))
            if init_p is None:
                return True
            if init_p.find("FunctionCall") is not None:
                return False
            gui_t = var.find("VariableType/Type")
            gui_name = gui_t.get("Value", "") if gui_t is not None else ""
            is_lit = (init_p.find("Variable") is None and init_p.find("Parameter") is None
                      and init_p.find("Preset") is None and init_p.find("ExpressionType") is None)
            return not (is_lit and gui_name in _NON_CONST_LITERAL_TYPES)

        xml_consts = [it for it in items if it.get("Type") == "Variable" and is_compile_const(it)]
        xml_vars = [it for it in items if it.get("Type") == "Variable" and not is_compile_const(it)]

        h_consts = []
        for line in sections.get("Constants", []):
            m = re.match(rf"^const\s+.+?\s+lib{lib}_gv_(\w+)\s*=", line)
            if m:
                h_consts.append(m.group(1))
        if len(xml_consts) == len(h_consts) and xml_consts:
            if all(not it.findtext("Identifier") or it.findtext("Identifier") == name
                   for it, name in zip(xml_consts, h_consts)):
                for it, name in zip(xml_consts, h_consts):
                    identifiers[("Variable", it.get("Id"))] = name

        h_vars = []
        for line in sections.get("Variable Declarations", []):
            m = re.match(rf"^.+?\s+lib{lib}_gv_(\w+)\s*;$", line)
            if m:
                h_vars.append(m.group(1))
        if len(xml_vars) == len(h_vars) and xml_vars:
            if all(not it.findtext("Identifier") or it.findtext("Identifier") == name
                   for it, name in zip(xml_vars, h_vars)):
                for it, name in zip(xml_vars, h_vars):
                    identifiers[("Variable", it.get("Id"))] = name

        # 3. Structures & fields
        xml_structs = [it for it in items if it.get("Type") == "Structure"]
        h_structs: list[tuple[str, list[str]]] = []
        cur_struct: tuple[str, list[str]] | None = None
        for line in sections.get("Structures", []):
            m = re.match(rf"^struct\s+lib{lib}_gs_(\w+)\s*\{{$", line)
            if m:
                cur_struct = (m.group(1), [])
                continue
            if cur_struct is not None:
                if line == "};":
                    h_structs.append(cur_struct)
                    cur_struct = None
                else:
                    fm = re.match(r"^.+?\s+lv_(\w+)\s*;$", line)
                    if fm:
                        cur_struct[1].append(fm.group(1))
        if len(xml_structs) == len(h_structs) and xml_structs:
            if all(not it.findtext("Identifier") or it.findtext("Identifier") == sname
                   for it, (sname, _) in zip(xml_structs, h_structs)):
                for it, (sname, fields) in zip(xml_structs, h_structs):
                    identifiers[("Structure", it.get("Id"))] = sname
                    xml_fields = []
                    for ref in it.findall("Variable"):
                        f = elems.get(("Variable", ref.get("Id")))
                        if f is not None and f.find("Disabled") is None:
                            xml_fields.append(f)
                    if len(xml_fields) == len(fields):
                        if all(not f.findtext("Identifier") or f.findtext("Identifier") == fname
                               for f, fname in zip(xml_fields, fields)):
                            for f, fname in zip(xml_fields, fields):
                                identifiers[("Variable", f.get("Id"))] = fname

        # 4. Function Declarations
        xml_funcs = [it for it in items if it.get("Type") == "FunctionDef"
                     and not any(it.find(flag) is not None for flag in _SKIP_FUNCTION_DEF_FLAGS)]
        h_funcs: list[tuple[str, str, int]] = []
        for line in sections.get("Function Declarations", []):
            m = re.match(rf"^[\w<>]+\s+(lib{lib}_gf_(\w+)|(\w+))\s*\(([^)]*)\)\s*;$", line)
            if not m:
                continue
            full_name = m.group(1)
            if re.match(rf"^lib{lib}_ge_\w+_Ident$", full_name):
                continue
            short_name = m.group(2) or m.group(3)
            p_raw = m.group(4).strip()
            arity = 0 if not p_raw else len(p_raw.split(","))
            h_funcs.append((full_name, short_name, arity))
        if len(xml_funcs) == len(h_funcs) and xml_funcs:
            valid = True
            for fn, (full_name, short_name, arity) in zip(xml_funcs, h_funcs):
                expected_arity = (sum(1 for p in fn.findall("Parameter") if p.get("Type") != "Comment")
                                  + (1 if fn.find("FlagEvent") is not None else 0))
                if arity != expected_arity:
                    valid = False
                    break
                ident = fn.findtext("Identifier")
                if ident:
                    plain = any(fn.find(flag) is not None for flag in _NO_PREFIX_FUNCTION_FLAGS)
                    if (plain and full_name != ident) or (not plain and short_name != ident):
                        valid = False
                        break
            if valid:
                for fn, (full_name, short_name, _) in zip(xml_funcs, h_funcs):
                    plain = any(fn.find(flag) is not None for flag in _NO_PREFIX_FUNCTION_FLAGS)
                    identifiers[("FunctionDef", fn.get("Id"))] = full_name if plain else short_name

        # 5. Trigger Declarations
        xml_trigs = [it for it in items if it.get("Type") == "Trigger"]
        h_trigs = []
        for line in sections.get("Trigger Declarations", []):
            m = re.match(rf"^trigger\s+lib{lib}_gt_(\w+)\s*;$", line)
            if m:
                h_trigs.append(m.group(1))
        if len(xml_trigs) == len(h_trigs) and xml_trigs:
            if all(not it.findtext("Identifier") or it.findtext("Identifier") == tname
                   for it, tname in zip(xml_trigs, h_trigs)):
                for it, tname in zip(xml_trigs, h_trigs):
                    identifiers[("Trigger", it.get("Id"))] = tname

        return identifiers, preset_symbols

    def identifier_for(self, kind: str, obj_id: str) -> str | None:
        return self._tables[0].get((kind, obj_id))

    def preset_symbol_for(self, value_id: str) -> str | None:
        return self._tables[1].get(value_id)


class TriggerLibraries:
    """Index by (library ID, object type, object ID), independent of localized labels."""

    def __init__(self, official: OfficialLibraries | None = None):
        self._official = official
        self._lookup_issues: dict[str, tuple[str, ...]] = {}
        self._objects: dict[tuple[str, str, str], ET.Element] = {}
        self._preset_owners = {}
        self._preset_names = {}
        self._header_alignments: dict[str, _HeaderAlignment] = {}
        self._locale_paths: dict[str, tuple[Path, ...]] = {}
        self._locale_tables: dict[str, dict[str, str]] = {}
        self.library_scripts: tuple[tuple[str, str | None], ...] = ()
        self.embedded_variable_initializers: dict[str, tuple[str, ...]] = {}
        self.issues: tuple[str, ...] = ()

    def __getitem__(self, key: tuple[str, str, str]) -> ET.Element:
        element = self._get_object(*key)
        if element is None:
            raise KeyError(key)
        return element

    def _get_object(self, library, kind, identifier):
        self._ensure_definitions(library)
        return self._objects.get((library, kind, identifier))

    def items(self):
        return self._objects.items()

    def _ensure_definitions(self, library: str):
        if self._official is None:
            return
        if library not in self._lookup_issues:
            # A formal, its default or a preset base may live in another mounted library.
            # Looking it up does not add an include or an InitLib call to the map.
            _, issues = self._load({library}, for_map=False)
            self._lookup_issues[library] = issues
        if self._lookup_issues[library]:
            raise TriggerGenerationError("GUI library resolution: " + " | ".join(self._lookup_issues[library]))

    def preset_owners(self, library: str, identifier: str):
        self._ensure_definitions(library)
        return self._preset_owners.get((library, identifier), ())

    def _locale_table(self, library: str) -> dict[str, str]:
        if library not in self._locale_tables:
            paths = self._locale_paths.get(library, ())
            # Prefer enUS if present, otherwise first available TriggerStrings.txt.
            ordered = sorted(paths, key=lambda p: ("enus.sc2data" not in p.as_posix().casefold(), p.as_posix()))
            merged: dict[str, str] = {}
            for path in ordered:
                try:
                    for line in path.read_text(encoding="utf-8-sig").splitlines():
                        key, sep, value = line.partition("=")
                        if sep and key and value and key not in merged:
                            merged[key] = value
                except OSError:
                    continue
            self._locale_tables[library] = merged
        return self._locale_tables[library]

    def resolved_identifier(self, library: str, node: ET.Element) -> str | None:
        kind = node.get("Type", "")
        obj_id = node.get("Id", "")
        alignment = self._header_alignments.get(library)
        if alignment is not None:
            aligned = alignment.identifier_for(kind, obj_id)
            if aligned:
                return aligned
        if library in self._locale_paths:
            key = f"{kind}/Name/lib_{library}_{obj_id}"
            label = self._locale_table(library).get(key)
            if label:
                return display_identifier(label, kind)
        return None

    def _preset_enabled_count(self, library: str, group: ET.Element, seen=None) -> int:
        seen = set() if seen is None else seen
        key = (library, group.get("Id"))
        if key in seen:
            raise TriggerGenerationError(f"Preset {library}/{group.get('Id')}: cyclic PresetExtends")
        seen.add(key)
        count = 0
        extends = group.find("PresetExtends")
        if extends is not None:
            base_lib = extends.get("Library", library)
            base_group = self._get_object(base_lib, "Preset", extends.get("Id"))
            if base_group is None:
                raise TriggerGenerationError(f"Preset {library}/{group.get('Id')}: unresolved PresetExtends")
            count += self._preset_enabled_count(base_lib, base_group, seen)
        for ref in group.findall('Item[@Type="PresetValue"]'):
            member_lib = ref.get("Library", library)
            item = self._get_object(member_lib, "PresetValue", ref.get("Id"))
            if item is None:
                raise TriggerGenerationError(f"PresetValue {member_lib}/{ref.get('Id')}: missing inherited member")
            if item.find("Disabled") is None:
                count += 1
        return count

    def localized_preset_symbol(self, library, group, value):
        alignment = self._header_alignments.get(library)
        if alignment is not None:
            aligned = alignment.preset_symbol_for(value.get("Id", ""))
            if aligned:
                return aligned
        rank = 0
        extends = group.find("PresetExtends")
        if extends is not None:
            base_lib = extends.get("Library", library)
            base_group = self._get_object(base_lib, "Preset", extends.get("Id"))
            if base_group is None:
                raise TriggerGenerationError(f"Preset {library}/{group.get('Id')}: unresolved PresetExtends")
            rank = self._preset_enabled_count(base_lib, base_group)
        for ref in group.findall('Item[@Type="PresetValue"]'):
            member_lib = ref.get("Library", library)
            item = self._get_object(member_lib, "PresetValue", ref.get("Id"))
            if item is None:
                break
            if item is value and library in self._preset_names:
                mode = "PresetBitFlag" if group.find("PresetBitFlag") is not None else "PresetInteger"
                return self._preset_names[library].resolve(library, group, value, preset_number(mode, rank))
            if item.find("Disabled") is None:
                rank += 1
        raise TriggerGenerationError(f"PresetValue {library}/{value.get('Id')}: incomplete library preset declaration")

    @classmethod
    def from_context(cls, official: OfficialLibraries, triggers: bytes | ET.Element) -> TriggerLibraries:
        result = cls(official)
        document = ET.fromstring(triggers) if isinstance(triggers, bytes) else triggers
        required = _referenced_libraries(document)
        embedded_refs = {}
        if document.find("Root") is not None:
            embedded_refs = {lib.get("Id"): _referenced_libraries(lib) for lib in document.findall("Library")}
        for refs in embedded_refs.values():
            required.update(refs)
        required.difference_update(embedded_refs)
        if required:
            result.library_scripts, result.issues = result._load(required, for_map=True, embedded_refs=embedded_refs)
            result._lookup_issues.update((library, ()) for library in required)
        else:
            result.library_scripts = (("TriggerLibs/natives", None),)
        return result

    def _load(self, required: set[str], *, for_map: bool, embedded_refs=None):
        official = self._official
        mounted = official.report["packages_low_to_high"]
        found: dict[str, tuple[str, str]] = {}
        library_roots: dict[str, ET.Element] = {}
        registrations: dict[str, Path] = {}
        locales: dict[str, list[Path]] = {}
        embedded: set[str] = set()
        issues: list[str] = []
        processed: set[Path] = set()

        def load(package: str, *, upgrade: bool = False):
            try:
                for relative, path in official.trigger_documents(package, upgrade=upgrade).items():
                    if path in processed:
                        continue
                    processed.add(path)
                    if relative == TRIGGER_LIBRARY_LIST:
                        registrations[package] = path
                        continue
                    if relative.endswith(TRIGGER_STRINGS_SUFFIX):
                        locales.setdefault(package, []).append(path)
                        continue
                    for library, root, include in _definitions(relative, path, required):
                        if library in found:
                            issues.append(f"multiple GUI libraries declare {library}: {found[library][0]}, {package}")
                            continue
                        found[library] = package, include
                        library_roots[library] = root
                        if relative == "triggers":
                            embedded.add(library)
                        for e in root.findall("Element"):
                            kind, identifier = e.get("Type"), e.get("Id")
                            if kind and identifier:
                                key = library, kind, identifier
                                if key in self._objects:
                                    issues.append(f"duplicate trigger definition: {library}/{kind}/{identifier}")
                                self._objects[key] = e
                                if kind == "Preset":
                                    for member in e.findall('Item[@Type="PresetValue"]'):
                                        owner_key = member.get("Library", library), member.get("Id")
                                        self._preset_owners.setdefault(owner_key, []).append((library, e))
            except (OSError, ValueError, ET.ParseError) as exc:
                issues.append(f"{package}: cannot load trigger library definitions: {exc}")

        for package in mounted:
            load(package)

        # Previous releases cached only Galaxy and DocumentInfo. Look up the
        # package owning a missing Lib<ID>.galaxy before considering a refresh.
        owners = {hit[0] for library in required - found.keys()
                  if (hit := official.find(f"Lib{library}.galaxy")) is not None}
        legacy = sorted(official.legacy_trigger_packages(),
                        key=lambda p: (p not in owners, official.report["published_packages"][p]["channel"] != "private"))
        for package in legacy:
            if required <= found.keys():
                break
            load(package, upgrade=True)

        if for_map:
            for library in sorted(required - found.keys()):
                issues.append(f"missing trigger library definition: {library}")

        # Names in an indirect definition can use the same locale and header evidence as
        # direct definitions. A literal stored in XML needs neither a script nor an initializer.
        initializers = {}
        for library, (package, include) in found.items():
            source = official.find(include + ".galaxy")
            if locales.get(package):
                self._locale_paths[library] = tuple(locales[package])
            if source is None or source[0] != package:
                if for_map:
                    issues.append(f"{package}: matching generated library script unavailable: {include}.galaxy")
                continue
            try:
                data = source[1].read_bytes()
            except OSError as exc:
                issues.append(f"{package}: cannot read {source[1]}: {exc}")
                continue
            if for_map:
                init = f"lib{library}_InitLib"
                if not re.search(rb"^void\s+" + re.escape(init.encode()) + rb"\s*\(\s*\)\s*\{", data, re.MULTILINE):
                    issues.append(f"{package}: initialization function unconfirmed: {init}")
                    continue
                initializers[library] = init
            scripts_with_constants = [source[1]]
            header = official.find(include + "_h.galaxy")
            if header and header[0] == package:
                included = re.findall(rb'^[ \t]*include[ \t]+"([^"\r\n]+)"', data, re.MULTILINE)
                if (include + "_h").encode().lower() in {s.lower().replace(b"\\", b"/") for s in included}:
                    scripts_with_constants.append(header[1])
                    self._header_alignments[library] = _HeaderAlignment(library, library_roots[library], header[1])
            self._preset_names[library] = _PresetNames(locales.get(package, ()), scripts_with_constants)
        if not for_map:
            return (), tuple(issues)

        # A release that cached SC2Lib definitions could still have discarded
        # LibraryList.xml. Only the owner of a selected standalone definition
        # needs a registration lookup. Embedded mod libraries use Triggers.
        standalone_owners = {owner for library, (owner, _) in found.items() if library not in embedded}
        for package in official.legacy_registration_packages():
            if package in standalone_owners and package not in registrations:
                try:
                    documents = official.trigger_documents(package, upgrade=True, registration=True)
                    if TRIGGER_LIBRARY_LIST in documents:
                        registrations[package] = documents[TRIGGER_LIBRARY_LIST]
                except (OSError, ValueError, ET.ParseError) as exc:
                    issues.append(f"{package}: cannot load library registrations: {exc}")

        scripts = []
        initialize_variables = []
        referenced = {ref for refs in (embedded_refs or {}).values() for ref in refs}
        for package in mounted:
            members = [(library, include) for library, (owner, include) in found.items() if owner == package]
            paths = []
            if package in standalone_owners and package in registrations:
                try:
                    paths = _registration_paths(registrations[package])
                except (OSError, ValueError, ET.ParseError) as exc:
                    issues.append(f"{package}: cannot read LibraryList.xml: {exc}")
            standalone = [(library, include) for library, include in members if library not in embedded]
            local_embedded = [(library, include) for library, include in members if library in embedded]
            if standalone:
                if all(paths.count(include.casefold()) == 1 for _, include in standalone):
                    standalone.sort(key=lambda member: paths.index(member[1].casefold()))
                else:
                    missing_reg = ", ".join(include for _, include in standalone if paths.count(include.casefold()) != 1)
                    issues.append(f"{package}: missing or ambiguous LibraryList.xml registration for {missing_reg}")
            # Build 98370, 0x6605A0: standalone libraries from LibraryList.xml load first,
            # followed by embedded Triggers libraries in XML sibling order.
            members = standalone + local_embedded
            for library, include in members:
                if library in embedded and not _canonical_embedded_id(library):
                    issues.append(f"{package}: embedded library ID {library} has no confirmed external script name")
                    continue
                if library in initializers:
                    scripts.append((include, initializers[library]))
                    if library in referenced and _has_global_variable(library_roots[library], library):
                        initialize_variables.append(library)
        for owner, refs in (embedded_refs or {}).items():
            self.embedded_variable_initializers[owner] = tuple(
                f"lib{lib}_InitVariables" for lib in initialize_variables if lib in refs)
        return tuple(scripts), tuple(issues)


def _canonical_embedded_id(library: str) -> bool:
    # 389ED0 only creates a Lib<ID> path above the editor's local numeric
    # range. 3C0FE0 emits four alphanumeric bytes or eight uppercase hex digits.
    if re.fullmatch(r"[A-Za-z0-9]{4}", library):
        return True
    if not re.fullmatch(r"[0-9A-F]{8}", library):
        return False
    return int(library, 16) >= 1000 and not bytes.fromhex(library).isalnum()


def _registration_paths(path: Path) -> list[str]:
    root = ET.parse(path).getroot()
    if root.tag.casefold() != "triggerdata":
        raise ValueError(f"{path}: expected TriggerData library registration list")
    paths = []
    ids = set()
    for e in root:
        if e.tag.casefold() == "library":
            attrs = {key.casefold(): value for key, value in e.attrib.items()}
            identifier = attrs.get("id")
            if not identifier or identifier in ids:
                raise ValueError(f"{path}: missing or duplicate registration ID {identifier!r}")
            ids.add(identifier)
            external = attrs.get("external")
            if external:
                paths.append(external.replace("\\", "/").casefold())
    return paths


def _definitions(relative: str, path: Path, required: set[str]):
    if relative == "triggers":
        doc = ET.parse(path).getroot()
        for library in doc.findall("Library"):
            identifier = library.get("Id")
            if identifier in required and not any(k.casefold() == "external" for k in library.attrib):
                yield identifier, library, "Lib" + identifier
        return
    # Standalone editor libraries identify themselves with the first Standard
    # record. Reading that record avoids loading large unused packages.
    with path.open("rb") as stream:
        for _, e in ET.iterparse(stream, events=("start",)):
            if e.tag == "Standard":
                identifier = e.get("Id")
                break
            if e.tag in ("Root", "Element"):
                return
        else:
            return
    if identifier not in required:
        return
    parts = len(PurePosixPath(relative).parts)
    include = PurePosixPath(*path.parts[-parts:]).with_suffix("").as_posix()
    yield identifier, ET.parse(path).getroot(), include
