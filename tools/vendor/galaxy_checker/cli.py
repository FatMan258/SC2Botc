"""Command-line interface for the SC2 Galaxy Trigger Syntax & Semantic Checker."""
from __future__ import annotations
import argparse
import json
import os
import sys
from pathlib import Path

from . import BattleNetLibraries, OfficialLibraries, __version__, check_code, check_file, check_files
from .battlenet import REGIONS
from .official import is_map


def _load_project(path: Path) -> dict:
    with path.open(encoding="utf-8-sig") as f:
        project = json.load(f)
    if not isinstance(project, dict):
        raise ValueError("expected a JSON object")
    unknown = project.keys() - {"target", "entry", "include_dirs", "strict", "official_libs", "document_info", "region", "library_dir", "package_root"}
    if unknown:
        raise ValueError(f"unknown project option(s): {', '.join(sorted(unknown))}")
    for key in ("target", "entry", "official_libs", "document_info", "region", "library_dir", "package_root"):
        if key == "target" or key in project:
            if not isinstance(project.get(key), str) or not project[key].strip():
                raise ValueError(f"{key} must be a nonempty path")
    dirs = project.get("include_dirs", [])
    if not isinstance(dirs, list) or not all(isinstance(d, str) and d.strip() for d in dirs):
        raise ValueError("include_dirs must be a list of nonempty directory paths")
    if "strict" in project and not isinstance(project["strict"], bool):
        raise ValueError("strict must be true or false")
    project["target"] = str((path.parent / project["target"]).resolve())
    for key in ("official_libs", "document_info", "library_dir", "package_root"):
        if key in project:
            project[key] = (path.parent / project[key]).resolve()
    project["include_dirs"] = [str((path.parent / d).resolve()) for d in dirs]
    return project


def _ask_download(label: str, *, stdin_is_source: bool = False) -> bool:
    print(f"本地缺少 {label}，允许查询公开目录并下载此依赖吗？[y/N] ", file=sys.stderr, end="", flush=True)
    try:
        if stdin_is_source and not sys.stdin.isatty():
            if not sys.stderr.isatty():
                print("无交互终端，已跳过。", file=sys.stderr)
                return False
            with open("CONIN$" if os.name == "nt" else "/dev/tty") as terminal:
                reply = terminal.readline()
        else:
            reply = sys.stdin.readline()
    except (EOFError, OSError):
        return False
    return reply.strip().casefold() in {"y", "yes", "是", "同意"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="galaxy-check",
        description="Standalone StarCraft II Galaxy trigger script compiler front-end and syntax/semantic checker.",
    )
    parser.add_argument(
        "targets", metavar="TARGET",
        nargs="*",
        help="Galaxy script(s), one map/mod archive or component folder, or '-' to read from stdin",
    )
    parser.add_argument(
        "--project", type=Path, help="Read the target, document_info and other settings from a project JSON file",
    )
    parser.add_argument(
        "--document-info", type=Path, metavar="FILE",
        help="Optional DocumentInfo XML to select libraries for standalone scripts",
    )
    parser.add_argument(
        "--official-libs", type=Path, help="Override the bundled build 98370 official library catalog",
    )
    parser.add_argument(
        "--code",
        help="Check a complete Galaxy script supplied as text",
    )
    parser.add_argument(
        "--entry",
        help="Check this saved script inside a map/mod. By default, maps with Triggers generate Galaxy in memory.",
    )
    parser.add_argument(
        "-I", "--include-dir",
        action="append",
        default=[],
        help="Directory to search for `include \"...\"` files (for `include \"TriggerLibs/...\"`, pass the parent directory containing TriggerLibs)",
    )
    parser.add_argument(
        "--strict",
        action=argparse.BooleanOptionalAction,
        help="Shorthand for --strict-includes --strict-externs (recommended for AI/CI verification)",
    )
    parser.add_argument(
        "--strict-includes",
        action="store_true",
        help="Treat missing `include` files as errors instead of warnings",
    )
    parser.add_argument(
        "--allow-unknown-externs",
        action="store_true",
        default=None,
        help="Allow undeclared external constants/functions (auto-enabled when an include is missing)",
    )
    parser.add_argument(
        "--strict-externs",
        action="store_true",
        help="Reject unresolved names when script includes are missing. Unavailable mods alone produce warnings.",
    )
    parser.add_argument(
        "--require-verified",
        action="store_true",
        help="Exit with code 1 if dependencies are incomplete or any external symbols were inferred",
    )
    parser.add_argument(
        "--no-builtin-natives",
        action="store_true",
        help="Do not pre-load the 2,874 SC2 engine native signatures",
    )
    parser.add_argument(
        "-V", "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    parser.add_argument(
        "--show-includes", action="store_true", help="Print each loaded include and its resolved source path",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output structured JSON diagnostics (recommended for AI agent integration)",
    )

    parser.add_argument("--candownload", action="store_true", help="Allow public dependency lookup and download without prompting")
    parser.add_argument("--region", choices=REGIONS, help="Battle.net publishing region (default: cn)")
    parser.add_argument("--trigger-locale", metavar="LOCALE", help="Select a map TriggerStrings locale when generating from Triggers (e.g. zhCN)")
    parser.add_argument("--library-dir", type=Path, help="Battle.net library directory containing private.json and public snapshots")
    parser.add_argument("--package-root", type=Path, help="Project or installation root for local file: dependencies (contains Mods/)")
    args = parser.parse_intermixed_args(argv)
    args.target = args.targets[0] if args.targets else None
    multiple = len(args.targets) > 1
    if multiple and (args.entry or args.code is not None or "-" in args.targets or
                     any(is_map(Path(p)) for p in args.targets)):
        parser.error("multiple targets must be standalone Galaxy files checked together")

    project = {}
    if args.project:
        try:
            project = _load_project(args.project)
        except (OSError, ValueError) as exc:
            parser.error(f"{args.project}: {exc}")
        if args.target is None and args.code is None:
            args.target = project["target"]
            if args.entry is None:
                args.entry = project.get("entry")
        args.include_dir.extend(project["include_dirs"])
        if args.official_libs is None:
            args.official_libs = project.get("official_libs")
        if args.package_root is None:
            args.package_root = project.get("package_root")
        if args.strict is None:
            args.strict = project.get("strict", False)

    if args.strict:
        args.strict_includes = True
        args.strict_externs = True

    if args.allow_unknown_externs and args.strict_externs:
        parser.error("--allow-unknown-externs and --strict-externs cannot be used together")

    if args.entry and (args.code is not None or args.target == "-"):
        parser.error("--entry can only be used when checking a .SC2Map/.SC2Mod archive or folder")

    allow_externs = False if args.strict_externs else (True if args.allow_unknown_externs else None)
    options = dict(
        include_dirs=args.include_dir,
        strict_includes=args.strict_includes,
        load_builtin_natives=not args.no_builtin_natives,
        allow_unknown_externs=allow_externs,
    )
    try:
        approval = True if args.candownload else lambda label: _ask_download(label, stdin_is_source=args.target == "-")
        path = Path(args.target) if args.target not in (None, "-") else None
        map_target = path is not None and is_map(path)
        if args.trigger_locale and (not map_target or args.code is not None or args.entry):
            parser.error("--trigger-locale applies to a map's default trigger-generated entry")
        store = None
        if map_target and args.code is None:
            if args.document_info is not None:
                parser.error("maps read their own DocumentInfo; --document-info applies to standalone scripts")
            context = path
        else:
            context = args.document_info or project.get("document_info")
            if context is not None and is_map(context):
                parser.error("--document-info expects the map's DocumentInfo XML file")
            if context is None:
                project_target = Path(project["target"]) if project else None
                if map_target:
                    context = path
                elif project_target is not None and is_map(project_target):
                    context = project_target
        if context is not None:
            store = BattleNetLibraries(args.library_dir or project.get("library_dir"),
                                       args.region or project.get("region", "cn"), approval)
            if not map_target or args.code is not None:
                options["official"] = OfficialLibraries(args.official_libs, context, battlenet=store, package_root=args.package_root)
        elif args.official_libs is not None:
            parser.error("--official-libs requires --document-info to select packages")
        elif args.package_root is not None:
            parser.error("--package-root requires a map or --document-info to select packages")
        if multiple:
            res = check_files(args.targets, **options)
        elif args.code is not None:
            res = check_code(args.code, **options)
        elif args.target == "-":
            res = check_code(sys.stdin.read(), filename="<stdin>", **options)
            res.source["kind"] = "stdin"
        elif args.target:
            if args.entry and not map_target:
                parser.error("--entry requires a map/mod archive or component folder")
            res = check_file(args.target, entry=args.entry, official_libs=args.official_libs if map_target else None,
                             battlenet=store if map_target else None, trigger_locale=args.trigger_locale,
                             package_root=args.package_root if map_target else None, **options)
        else:
            parser.print_help()
            return 2
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    if args.json:
        print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
    else:
        source = res.source
        if source["kind"] in ("component", "archive"):
            entry = source["entry"]
            generation = source.get("trigger_generation", {}).get("status")
            if generation == "generated":
                print(f"[Source] Galaxy generated from current Triggers: {source['path']}!Triggers")
            elif generation == "saved_fallback":
                print(f"[Source] Saved Galaxy (trigger generation incomplete): {source['path']}!{entry}")
            elif generation == "unavailable":
                print(f"[Source] Could not generate Galaxy from {source['path']}!Triggers")
            elif entry is None:
                print(f"[Source] {source['path']} (entry '{source['requested_entry']}' not found)")
            else:
                print(f"[Source] Saved Galaxy in {source['kind']}: {source['path']}!{entry}")
        else:
            print(f"[Source] {source['kind']}: {source['path']}")
        official = res.dependencies.get("official_libraries")
        if official:
            print(f"[Libraries] {official['build']}, {len(official['packages_low_to_high'])} packages, region {official['region']}")
            for item in official["published_packages"].values():
                version = "local copy, version unspecified" if item["version"] == "latest" else item["version"]
                print(f"[Mod] {item['name']} ({item['requested']} -> {version}, {item['channel']})")
            if official["unmapped"] or official["unknown_parents"]:
                print(f"[Libraries] {len(official['unmapped'])} dependencies outside the local catalog, "
                      f"{len(official['unknown_parents'])} packages with unknown parents (see --json)")
        if args.show_includes:
            for inc in res.dependencies["loaded_includes"]:
                owner = inc.get("local_package") or inc.get("published_package") or inc.get("official_package")
                package = f" [{owner}]" if owner else ""
                print(f"[Include] {inc['from_file']}:{inc['line']} -> {inc['resolved_path']}{package}")
        for d in res.errors + res.warnings:
            print(d.format_human())
        inferred = res.dependencies["inferred_externs"]
        if inferred and not any(d.code in ("unresolved_external", "unresolved_function_declaration")
                                for d in res.errors + res.warnings):
            preview = ", ".join(ext["name"] for ext in inferred[:5])
            print(f"[Context] {len(inferred)} unresolved name(s): {preview}. See --json for each name's first use.")
        if not res.ok and source.get("trigger_generation", {}).get("status") == "unavailable":
            label = "TRIGGER GENERATION INCOMPLETE"
        elif not res.ok and all(d.category != "source" for d in res.errors):
            label = "INCOMPLETE / DEPENDENCIES REQUIRED"
        elif not res.ok:
            label = "FAILED"
        elif res.verified:
            label = "FRONTEND OK"
        else:
            label = "INCOMPLETE / UNVERIFIED"
        extra = ""
        if res.ok and not res.verified:
            miss = len(res.stats.get("missing_includes", []))
            ext = res.stats.get("external_symbols_count", 0)
            mods = len(official["unmapped"]) if official else 0
            extra = f" [missing_includes={miss}, unresolved_mods={mods}, inferred_externs={ext}]"
        print(
            f"\n[{label}] {res.file}: {len(res.errors)} error(s), {len(res.warnings)} warning(s) "
            f"(tokens={res.stats['tokens']}, funcs={res.stats['functions']}, globals={res.stats['globals']}){extra}"
        )
        boundaries = res.editor_verification_boundaries()
        triggered_notes = [item["id"] + (f"({item['count']})" if "count" in item else "")
                           for item in boundaries["triggered_in_this_run"]]
        always_notes = "jump_offset_bounds, bytecode_size_limit_8mb, runtime_game_data"
        if triggered_notes:
            print(f"[Editor Verify] triggered: {', '.join(triggered_notes)} | always: {always_notes}")
        elif res.ok:
            print(f"[Editor Verify] frontend checked; still verify in SC2Editor: {always_notes}")

    passed = res.verified if args.require_verified else res.ok
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
