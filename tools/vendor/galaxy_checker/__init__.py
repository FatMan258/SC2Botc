"""Standalone syntax and semantic checker for StarCraft II Galaxy trigger scripts."""
from __future__ import annotations
import hashlib
import os
from contextlib import nullcontext
from pathlib import Path
from typing import Optional
from xml.etree import ElementTree as ET

from .battlenet import BattleNetLibraries
from .compiler import GalaxyCompiler
from .diagnostics import CheckResult, Diagnostic
from .mpq import MPQArchive
from .official import OfficialLibraries, is_map

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "GalaxyCompiler",
    "OfficialLibraries",
    "BattleNetLibraries",
    "CheckResult",
    "Diagnostic",
    "check_code",
    "check_file",
    "check_files",
    "check_sc2map",
]


def check_code(
    source: str,
    filename: str = "<inline.galaxy>",
    include_dirs: Optional[list[str]] = None,
    strict_includes: bool = False,
    load_builtin_natives: bool = True,
    allow_unknown_externs: Optional[bool] = None,
    official: Optional[OfficialLibraries] = None,
) -> CheckResult:
    """Check a complete Galaxy source string (top-level declarations + functions)."""
    comp = GalaxyCompiler(
        include_dirs=include_dirs,
        load_builtin_natives=load_builtin_natives,
        strict_includes=strict_includes,
        allow_unknown_externs=allow_unknown_externs,
        official=official,
    )
    return comp.compile(filename, source)


def check_file(
    path: str,
    include_dirs: Optional[list[str]] = None,
    strict_includes: bool = False,
    load_builtin_natives: bool = True,
    allow_unknown_externs: Optional[bool] = None,
    entry: Optional[str] = None,
    official: Optional[OfficialLibraries] = None,
    *,
    document_info: str | Path | None = None,
    official_libs: str | Path | None = None,
    package_root: str | Path | None = None,
    battlenet: BattleNetLibraries | None = None,
    trigger_locale: str | None = None,
) -> CheckResult:
    """Check a script with optional library context, or a map with its embedded dependencies."""
    if official is not None and any(x is not None for x in (document_info, official_libs, package_root, battlenet)):
        raise ValueError("a preselected OfficialLibraries context already specifies the document and libraries")
    if is_map(Path(path)):
        if document_info is not None:
            raise ValueError("maps read their own DocumentInfo; --document-info applies to standalone scripts")
        return check_sc2map(
            path,
            include_dirs=include_dirs,
            strict_includes=strict_includes,
            load_builtin_natives=load_builtin_natives,
            allow_unknown_externs=allow_unknown_externs,
            official=official,
            official_libs=official_libs,
            package_root=package_root,
            battlenet=battlenet,
            trigger_locale=trigger_locale,
            entry=entry,
        )
    if trigger_locale:
        raise ValueError("--trigger-locale applies to a map's Triggers document")
    if official is None:
        official = _script_libraries(document_info, official_libs, battlenet, package_root)
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        src = f.read()
    compiler = GalaxyCompiler(
        standalone_script=True,
        include_dirs=include_dirs,
        strict_includes=strict_includes,
        load_builtin_natives=load_builtin_natives,
        allow_unknown_externs=allow_unknown_externs,
        official=official,
    )
    result = compiler.compile(os.path.abspath(path), src)
    result.source = {"kind": "file", "path": result.file}
    return result


def _script_libraries(document_info: str | Path | None, official_libs: str | Path | None,
                      battlenet: BattleNetLibraries | None, package_root: str | Path | None) -> OfficialLibraries | None:
    if document_info is None:
        if official_libs is not None:
            raise ValueError("--official-libs requires --document-info to select packages")
        if package_root is not None:
            raise ValueError("--package-root requires --document-info to select packages")
        return None
    if is_map(Path(document_info)):
        raise ValueError("--document-info expects the map's DocumentInfo XML file")
    return OfficialLibraries(Path(official_libs) if official_libs is not None else None,
                             Path(document_info), battlenet=battlenet, package_root=package_root)


def _missing_entry_result(
    map_path: str,
    entry_name: str,
    attempted: list[str],
    available_galaxy_files: list[str],
    load_builtin_natives: bool,
    include_dirs: Optional[list[str]],
) -> CheckResult:
    avail_preview = ", ".join(available_galaxy_files[:8])
    if len(available_galaxy_files) > 8:
        avail_preview += f" (+{len(available_galaxy_files) - 8} more)"
    if available_galaxy_files:
        detail = (
            f"entry '{entry_name}' not found inside {map_path}; "
            f"available .galaxy scripts: {avail_preview} (use --entry <path> to check one)"
        )
        hint_zh = (
            f"未在地图/模组中找到入口脚本 '{entry_name}'（纯库型 .SC2Mod 通常不含 MapScript.galaxy）。"
            f"可用 --entry 指定内部 .galaxy 路径，或用 -I 将其解包目录作为依赖搜索路径。"
        )
    else:
        detail = f"entry '{entry_name}' not found inside {map_path} (no .galaxy scripts discovered)"
        hint_zh = f"未在 {map_path} 中找到入口脚本 '{entry_name}' 或任何 .galaxy 脚本文件。"

    diag = Diagnostic(
        severity="error",
        code="e_cantFindInclude",
        code_id=537329674,
        file=map_path,
        line=0,
        column=0,
        message=f"Entry script '{entry_name}' not found in map/mod container",
        hint_zh=hint_zh,
        detail=detail,
        category="dependency",
    )
    return CheckResult(
        ok=False,
        verified=False,
        status="failed",
        file=map_path,
        source={"kind": "component" if os.path.isdir(map_path) else "archive",
                "path": os.path.abspath(map_path), "requested_entry": entry_name, "entry": None},
        errors=[diag],
        warnings=[],
        dependencies={
            "complete": False,
            "include_dirs": [os.path.abspath(d) for d in include_dirs or []],
            "builtin_natives_loaded": 2874 if load_builtin_natives else 0,
            "loaded_includes": [],
            "missing_includes": [{"include": entry_name, "attempted_paths": attempted}],
            "stubbed_includes": [],
            "inferred_externs": [],
            "available_galaxy_files": available_galaxy_files,
        },
        coverage={
            "lexer": False,
            "parser_lalr1": False,
            "type_and_semantics": False,
            "referenced_functions_defined": False,
            "global_local_memory_limits": False,
            "jump_offset_bounds": False,
            "bytecode_size_limit_8mb": False,
        },
        stats={
            "tokens": 0,
            "globals": 0,
            "functions": 0,
            "structs": 0,
            "typedefs": 0,
            "global_memory_bytes": 0,
            "loaded_includes_count": 0,
            "missing_includes": [entry_name],
            "stubbed_includes": [],
            "external_symbols_count": 0,
        },
    )


def _discover_data_roots(paths: list[str]) -> list[str]:
    """Collect SC2 data root prefixes (e.g. Base.SC2Data/, enUS.SC2Data/, Base.SC2Assets/) in priority order."""
    roots: list[str] = ["", "Base.SC2Data/", "Base.SC2Assets/"]
    seen = {r.lower() for r in roots}
    for p in paths:
        norm = p.replace("\\", "/").lstrip("/")
        if "/" in norm:
            first = norm.split("/", 1)[0]
            fl = first.lower()
            if fl.endswith((".sc2data", ".sc2assets")) and (fl + "/") not in seen:
                seen.add(fl + "/")
                roots.append(first + "/")
    return roots


def check_files(
    paths: list[str | Path],
    *,
    document_info: str | Path | None = None,
    official_libs: str | Path | None = None,
    package_root: str | Path | None = None,
    battlenet: BattleNetLibraries | None = None,
    official: OfficialLibraries | None = None,
    include_dirs: Optional[list[str]] = None,
    strict_includes: bool = False,
    load_builtin_natives: bool = True,
    allow_unknown_externs: Optional[bool] = None,
) -> CheckResult:
    """Check requested scripts in the map's include order, or through a shared explicit entry."""
    scripts = list(dict.fromkeys(Path(p).resolve(strict=True) for p in paths))
    if not scripts or any(not p.is_file() or p.suffix.casefold() not in (".galaxy", ".galaxyscript") for p in scripts):
        raise ValueError("check_files expects Galaxy script files")
    if official is None:
        official = _script_libraries(document_info, official_libs, battlenet, package_root)
    elif any(x is not None for x in (document_info, official_libs, package_root, battlenet)):
        raise ValueError("a preselected OfficialLibraries context already specifies the document and libraries")
    options = dict(official=official, include_dirs=include_dirs, strict_includes=strict_includes,
                   load_builtin_natives=load_builtin_natives, allow_unknown_externs=allow_unknown_externs)

    def unread(result: CheckResult) -> list[Path]:
        loaded = {Path(i["resolved_path"]).resolve() for i in result.dependencies["loaded_includes"]}
        if result.source.get("entry") is not None or result.source["kind"] == "file":
            loaded.add(Path(result.file).resolve())
        return [p for p in scripts if p not in loaded]

    context = official.report["map"] if official is not None else None

    if context is not None:
        # A supplied saved map entry is itself one of the files the caller asked to check.
        context_path = Path(context)
        saved = [p.relative_to(context_path).as_posix() for p in scripts
                 if p.is_relative_to(context_path) and p.name.casefold() == "mapscript.galaxy"]
        if len(saved) > 1:
            raise ValueError("multiple MapScript.galaxy entries supplied; select a single map entry")
        result = check_sc2map(str(context), entry=saved[0] if saved else None, **options)
    else:
        # A detached DocumentInfo contains mod dependencies but no script execution order.
        # Use a real supplied entry and the compiler's include trace, never a guessed symbol order.
        entries = [p for p in scripts if p.name.casefold() == "mapscript.galaxy"]
        if len(entries) > 1:
            raise ValueError("multiple MapScript.galaxy entries supplied; select one map context")
        if entries:
            result = check_file(str(entries[0]), **options)
        else:
            for entry in sorted(scripts):
                result = check_file(str(entry), **options)
                if not unread(result):
                    if any(Path(i["resolved_path"]).resolve() == entry for i in result.dependencies["loaded_includes"]):
                        raise ValueError("cyclic script entry; supply the map's MapScript.galaxy to establish load order")
                    break
            else:
                raise ValueError("no MapScript.galaxy or common include entry reached all requested files; "
                                 "supply its saved MapScript.galaxy, select a map project, or check the scripts individually")

    missing = unread(result)
    result.source["requested_scripts"] = [str(p) for p in scripts]
    result.dependencies["unreached_scripts"] = [str(p) for p in missing]
    if missing:
        for p in missing:
            result.errors.append(Diagnostic(
                severity="error", code="script_not_loaded", code_id=None, file=str(p), line=0, column=0,
                message="Requested script was not reached while checking the entry",
                hint_zh="请检查入口的 include 路径和更早的编译错误。", detail=result.file, category="dependency",
            ))
        result.dependencies["complete"] = False
        result.ok = result.verified = False
        result.status = "failed"
    return result


def _trigger_strings(names, read_member, locale):
    suffix = "/localizeddata/triggerstrings.txt"
    candidates = sorted(n for n in names if n.lower().endswith(suffix))
    if locale:
        prefix = locale.casefold() + ".sc2data/"
        selected = [n for n in candidates if n.casefold().startswith(prefix)]
        if candidates and not selected:
            raise ValueError(f"TriggerStrings for locale {locale!r} is unavailable")
        candidates = selected

    # A display name can supply the Galaxy identifier. Use unambiguous keys only.
    values = {}
    conflicts = set()
    common_keys = None
    for name in candidates:
        data = read_member(name)
        if data is None:
            continue
        local = {}
        for line in data.decode("utf-8-sig").splitlines():
            key, sep, value = line.partition("=")
            if sep and key:
                local[key] = value
        common_keys = set(local) if common_keys is None else common_keys.intersection(local)
        for key, value in local.items():
            if key in values and values[key] != value:
                conflicts.add(key)
            values[key] = value
    return {key: value if key in common_keys and key not in conflicts else None for key, value in values.items()}


def _game_text(names, read_member, locale):
    tables = {}
    for name in names:
        if not name.casefold().endswith("/localizeddata/gamestrings.txt"):
            continue
        raw = read_member(name)
        if raw is None:
            continue
        entries = {}
        for line in raw.decode("utf-8-sig").splitlines():
            if line.startswith(("Param/Value/", "Param/Expression/")):
                key, sep, value = line.partition("=")
                if sep:
                    entries[key] = value if key.startswith("Param/Expression/") else bool(value)
        tables[name.split("/", 1)[0].casefold()] = entries
    if not tables:
        return {}
    result = {}
    selected = tables.get(locale.casefold() + ".sc2data", {}) if locale else {}
    for key in set().union(*tables.values()):
        values = {table.get(key) for table in tables.values()}
        if key.startswith("Param/Value/"):
            if locale:
                result[key] = bool(selected.get(key))
            elif True in values:
                result[key] = True if values == {True} else None
        elif locale:
            result[key] = selected.get(key)
        else:
            # Only the presence of text and the ordered substitution codes affect
            # emitted Galaxy. Localized prose stays in GameStrings at runtime.
            shapes = {(bool(value), tuple(value.split("~")[1::2]), value.count("~") % 2)
                      for value in values if value is not None}
            result[key] = next(iter(tables.values())).get(key) if None not in values and len(shapes) == 1 else None
    return result


def check_sc2map(
    map_path: str,
    include_dirs: Optional[list[str]] = None,
    strict_includes: bool = False,
    load_builtin_natives: bool = True,
    allow_unknown_externs: Optional[bool] = None,
    entry: Optional[str] = None,
    official: Optional[OfficialLibraries] = None,
    *,
    official_libs: str | Path | None = None,
    package_root: str | Path | None = None,
    battlenet: BattleNetLibraries | None = None,
    trigger_locale: str | None = None,
) -> CheckResult:
    """Check current TriggerData when present, or a saved source selected by entry."""
    if official is not None and any(x is not None for x in (official_libs, package_root, battlenet)):
        raise ValueError("a preselected OfficialLibraries context already specifies the libraries")
    path = Path(map_path).absolute()
    kind = "component" if path.is_dir() else "archive"
    container = MPQArchive(map_path) if kind == "archive" else nullcontext(None)
    with container as archive:
        if archive is None:
            names = [os.path.relpath(os.path.join(root, name), path).replace(os.sep, "/")
                     for root, _, files in os.walk(path) for name in files]
        else:
            names = [name.replace("\\", "/") for name in archive.list_files()]
        members = {name.casefold(): name for name in names}
        data_roots = _discover_data_roots(names)

        def read_member(name):
            actual = members.get(name.casefold(), name)
            if archive is not None:
                return archive.read_file(actual)
            if name.casefold() in members:
                return (path / actual).read_bytes()
            return None

        def display(name):
            return f"{path}!{name}" if archive is not None else str(path / name)

        def find_member(relative):
            attempted = []
            for prefix in data_roots:
                candidate = prefix + relative
                actual = members.get(candidate.casefold(), candidate)
                attempted.append(display(actual))
                data = read_member(actual)
                if data is not None:
                    return (actual, data), attempted
            return None, attempted

        def resolve_include(name):
            hit, resolve_include.last_attempted = find_member(name.replace("\\", "/").lstrip("/"))
            if hit is not None:
                member, raw = hit
                return display(member), raw.decode("utf-8-sig", errors="replace")
            return None

        entry_name = (entry or "MapScript.galaxy").replace("\\", "/").lstrip("/")
        if entry is not None and trigger_locale:
            raise ValueError("--trigger-locale applies to generation from Triggers; omit --entry")
        document = read_member("Triggers") if entry is None else None
        generated = None
        generation_problem = None
        libraries = official

        if document is not None:
            from .triggers import TriggerGenerationError, generate_map_script
            from .trigger_libraries import TriggerLibraries

            if libraries is None:
                libraries = OfficialLibraries(Path(official_libs) if official_libs else None, path,
                                              archive=archive, battlenet=battlenet, package_root=package_root)
            try:
                root = ET.fromstring(document)
                if path.suffix.casefold() == ".sc2mod" and root.find("Library") is not None:
                    raise TriggerGenerationError("SC2Mod library generation requires separate header and implementation "
                                                 "scripts; pass --entry Lib<ID>.galaxy to check the saved implementation")
                definitions = TriggerLibraries.from_context(libraries, root)
                strings = _trigger_strings(names, read_member, trigger_locale)
                game_text = _game_text(names, read_member, trigger_locale)
                generated = generate_map_script(root, trigger_strings=strings, libraries=definitions,
                                                game_text=game_text, allow_session_names=True)
            except (ET.ParseError, ValueError, OSError) as exc:
                generation_problem = str(exc)

        if generated is not None:
            actual_entry = "MapScript.galaxy"
            source_file = f"{path}!Triggers#MapScript.galaxy"
            source = generated.text
        else:
            hit, attempted = find_member(entry_name)
            if hit is None:
                scripts = sorted(n for n in names if n.casefold().endswith(".galaxy"))
                result = _missing_entry_result(str(path), entry_name, attempted, scripts, load_builtin_natives, include_dirs)
                if generation_problem is not None:
                    result.errors = [_generation_issue(display("Triggers"), generation_problem, "error")]
                    result.coverage["trigger_generation"] = False
                    result.source["trigger_generation"] = {"status": "unavailable", "detail": generation_problem}
                    result.dependencies["missing_includes"] = []
                    result.stats["missing_includes"] = []
                return result
            actual_entry, raw = hit
            source_file = display(actual_entry)
            source = raw.decode("utf-8-sig", errors="replace")

        if libraries is None:
            libraries = OfficialLibraries(Path(official_libs) if official_libs else None, path,
                                          archive=archive, battlenet=battlenet, package_root=package_root)
        compiler = GalaxyCompiler(include_dirs=include_dirs, include_resolver=resolve_include,
                                  strict_includes=strict_includes, allow_unknown_externs=allow_unknown_externs,
                                  load_builtin_natives=load_builtin_natives, official=libraries)
        result = compiler.compile(source_file, source)
        result.source = {"kind": kind, "path": str(path), "requested_entry": entry_name, "entry": actual_entry}
        if generated is not None:
            result.coverage["trigger_generation"] = True
            gen_meta = {"status": "generated", "document": display("Triggers"),
                        "source_sha256": hashlib.sha256(source.encode("utf-8")).hexdigest()}
            if generated.session_generated_names:
                gen_meta["session_generated_names"] = generated.session_generated_names
                gen_meta["editor_verification_note"] = (
                    "One or more unnamed trigger objects used deterministic fallback identifiers; "
                    "SC2Editor assigns random 16-letter names per session."
                )
            result.source["trigger_generation"] = gen_meta
            for diagnostic in result.errors + result.warnings:
                if diagnostic.file == source_file:
                    diagnostic.trigger_object = generated.line_origins.get(diagnostic.line)
            for warn in generated.warnings:
                diag = Diagnostic(
                    "warning", warn["code"], None, display("Triggers"), 0, 0,
                    warn["message"], warn.get("hint", "请在编辑器中核对对应触发器对象。"),
                    detail=warn.get("detail"), category="generation",
                )
                diag.trigger_object = warn.get("trigger_object")
                result.warnings.append(diag)
        elif generation_problem is not None:
            result.coverage["trigger_generation"] = False
            result.source["trigger_generation"] = {"status": "saved_fallback", "detail": generation_problem}
            result.warnings.insert(0, _generation_issue(display("Triggers"), generation_problem, "warning"))
            result.verified = False
            if result.ok:
                result.status = "incomplete"
        return result


def _generation_issue(document: str, detail: str, severity: str) -> Diagnostic:
    return Diagnostic(severity, "trigger_generation_unavailable", None, document, 0, 0,
                      "Could not generate the current TriggerData", "请查看触发器对象、库依赖和生成原因。",
                      detail=detail, category="generation")
