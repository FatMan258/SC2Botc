"""Resolve Galaxy includes through the official packages selected by a map."""
from __future__ import annotations

import json
from pathlib import Path
from .battlenet import (BattleNetLibraries, TRIGGER_LIBRARY_LIST, TRIGGER_STRINGS_SUFFIX, declarations,
                        published_reference, safe_member_parts)
from .mpq import MPQArchive

PACKAGE_SUFFIXES = {".sc2map", ".sc2mod", ".sc2campaign"}

def default_build_dir() -> Path:
    package = Path(__file__).resolve().parent
    installed = package / "_blizzard_98370"
    return installed if installed.is_dir() else package.parent / "libraries" / "blizzard" / "98370"


def is_map(path: Path) -> bool:
    return path.is_dir() or path.suffix.casefold() in PACKAGE_SUFFIXES


def _local_package(reference: str) -> str | None:
    # A Battle.net display name can contain commas. Only the file locator is a path.
    _, separator, tail = reference.rpartition(",file:")
    if separator:
        path = tail
    elif reference.startswith("file:"):
        path = reference[5:]
    else:
        return None
    return path.strip().replace("\\", "/").casefold()


def _map_dependencies(target: Path, archive: MPQArchive | None) -> tuple[str, list[str]]:
    source = str(target.resolve())
    if archive is not None:
        raw = archive.read_file("DocumentInfo")
        source += "!DocumentInfo"
    elif target.is_dir():
        document = next((p for p in target.iterdir() if p.name.casefold() == "documentinfo"), None)
        raw = document.read_bytes() if document else None
        source = str((document or target / "DocumentInfo").resolve())
    elif is_map(target):
        with MPQArchive(str(target)) as archive:
            return _map_dependencies(target, archive)
    else:
        raw = target.read_bytes()
    if raw is None:
        raise ValueError(f"{target}: DocumentInfo is missing; cannot select official libraries")
    return source, declarations(raw, source)


def _project_root(target: Path) -> Path:
    target = target.resolve()
    for parent in target.parents:
        if parent.name.casefold() in {"maps", "mods", "campaigns"}:
            return parent.parent
    if not is_map(target) and target.parent.suffix.casefold() in PACKAGE_SUFFIXES:
        return target.parent.parent
    return target.parent


def _locate_package(root: Path, package: str) -> Path | None:
    parts = safe_member_parts(package)
    if Path(parts[-1]).suffix.casefold() not in {".sc2mod", ".sc2campaign"}:
        return None
    current = root
    for part in parts:
        candidate = current / part
        if not candidate.exists():
            if not current.is_dir():
                return None
            matches = [p for p in current.iterdir() if p.name.casefold() == part]
            if len(matches) > 1:
                raise ValueError(f"ambiguous package path {package!r} below {root}")
            if not matches:
                return None
            candidate = matches[0]
        current = candidate.resolve()
        if not current.is_relative_to(root):
            raise ValueError(f"local package outside {root}: {package!r}")
    return current


class OfficialLibraries:
    """A build snapshot mounted in the dependency context of one local map."""

    def __init__(self, build_dir: Path | None, map_path: Path, *, archive: MPQArchive | None = None,
                 battlenet: BattleNetLibraries | None = None, package_root: str | Path | None = None):
        source, declared = _map_dependencies(map_path, archive)
        package_root = Path(package_root).resolve() if package_root is not None else _project_root(map_path)
        if not package_root.is_dir():
            raise ValueError(f"package root is not a directory: {package_root}")
        self.root = (build_dir or default_build_dir()).resolve()
        catalog = json.loads((self.root / "catalog.json").read_text(encoding="utf-8"))
        graph = json.loads((self.root / "package-dependencies.json").read_text(encoding="utf-8"))
        installed = set(graph["installed_packages"])
        standard = graph["standard_dependencies"]
        documents = graph["document_info"]
        catalog_with_parents = standard.keys() | documents.keys() | {"mods/core.sc2mod"}
        mounted: list[str] = []
        visited: set[str] = set()
        visiting: set[str] = set()
        unmapped: dict[str, str] = {}
        unknown_parents: list[str] = []
        store = battlenet or BattleNetLibraries()
        self._store = store
        self._published = {}
        external: dict[str, dict] = {}
        failures: dict[str, str] = {}
        local_packages: dict[str, dict] = {}
        local_errors: dict[str, str] = {}
        local_sources = {}
        self.unavailable_mods: set[str] = set()
        by_package: dict[str, dict[str, tuple[str, Path]]] = {}
        direct_pins = {}
        for reference in declared:
            parsed = published_reference(reference)
            if parsed and parsed[1] != "latest":
                direct_pins.setdefault(parsed[0].casefold(), parsed[1])
        pins = direct_pins.copy()
        passes = set()
        snapshots = {}

        def visit(reference: str) -> None:
            if reference in failures or reference in local_errors:
                return
            package = _local_package(reference)
            parsed = published_reference(reference)
            local_path = None
            package_parents = None
            allow_local = reference.startswith("file:") or (
                parsed and parsed[1] == "latest" and parsed[0].casefold() not in pins
                and parsed[0].casefold() not in store.bindings)
            if allow_local and package and package not in catalog_with_parents:
                try:
                    local_path = _locate_package(package_root, package)
                    if local_path is not None:
                        if local_path not in local_sources:
                            selected = store.local_package(local_path)
                            files, parents = selected.sources()
                            local_sources[local_path] = files, parents, selected.digest
                        files, package_parents, digest = local_sources[local_path]
                        by_package[package] = {rel: (package, p) for rel, p in files.items()}
                        local_packages[package] = {"path": str(local_path), "sha256": digest}
                except (OSError, ValueError) as exc:
                    local_errors[reference] = str(exc)
                    return
            if parsed and local_path is None and (
                    package not in installed or parsed[1] != "latest" or parsed[0].casefold() in pins
                    or parsed[0].casefold() in store.bindings):
                name, version = parsed
                key = name.casefold()
                package = "bnet:" + key
                if version != "latest":
                    required = discovered.setdefault(key, version)
                    pin_refs[key] = reference
                    if required != version:
                        failures[reference] = f"conflicting version also required: {required}"
                        return
                if package in external and version not in ("latest", external[package]["version"]):
                    failures[reference] = f"conflicting version already selected: {external[package]['version']}"
                    return
                if package not in external:
                    selection = key, pins.get(key, discovered.get(key, version))
                    if selection not in snapshots:
                        try:
                            selected = store.resolve(name, selection[1])
                            files, parents = selected.sources()
                            snapshots[selection] = selected, files, parents
                        except (OSError, ValueError) as exc:
                            snapshots[selection] = str(exc)
                    snapshot = snapshots[selection]
                    if isinstance(snapshot, str):
                        self.unavailable_mods.add(reference)
                        failures[reference] = snapshot
                        return
                    selected, files, package_parents = snapshot
                    self._published[package] = selected
                    external[package] = {"name": name, "requested": version, "version": selected.version,
                                         "channel": selected.channel, "path": str(selected.root), "sha256": selected.digest}
                    by_package[package] = {rel: (package, p) for rel, p in files.items()}
            elif reference.startswith("bnet:") and parsed is None:
                failures[reference] = "invalid published dependency version or identity"
                return
            elif local_path is None and package not in installed:
                unmapped[reference] = "dependency is outside the selected local package catalog"
                return
            if package in visiting:
                if local_path is not None:
                    local_errors[reference] = f"cycle in local package dependencies at {package}"
                    return
                if parsed:
                    failures[reference] = f"cycle in package dependencies at {package}"
                    return
                raise ValueError(f"cycle in official package dependencies at {package}")
            if package in visited:
                return
            visiting.add(package)
            if package_parents is not None:
                for parent in package_parents:
                    visit(parent)
            elif package in standard:
                for parent in standard[package]:
                    visit("file:" + parent)
            elif package in documents:
                for parent in documents[package]["dependencies"]:
                    visit(parent)
            elif package != "mods/core.sc2mod":
                unknown_parents.append(package)
            visiting.remove(package)
            visited.add(package)
            mounted.append(package)

        while True:
            passes.add(frozenset(pins.items()))
            discovered = direct_pins.copy()
            pin_refs = {}
            visit("file:Mods/Core.SC2Mod")
            for reference in declared:
                visit(reference)
            if pins == discovered:
                break
            if frozenset(discovered.items()) in passes:
                for key, reference in pin_refs.items():
                    if pins.get(key) != discovered[key]:
                        failures[reference] = "transitive version requirements do not converge"
                if not failures:
                    raise ValueError("transitive version requirements do not converge")
                break
            # Rebuild from reachable declarations only. Replacing a latest release
            # may introduce or remove pins in its own DocumentInfo.
            pins = discovered
            for state in (mounted, visited, external, failures, self._published, self.unavailable_mods, unmapped,
                          unknown_parents, by_package, local_errors, local_packages):
                state.clear()
        self.unavailable_mods.update(unmapped)
        self.unresolved_mods = unmapped | local_errors | failures
        self.report = {"build": catalog["build"], "map": str(map_path.resolve()) if is_map(map_path) else None,
                       "document_info": source, "declared": declared,
                       "packages_low_to_high": mounted, "unmapped": list(self.unresolved_mods), "unknown_parents": unknown_parents,
                       "region": store.region, "library_dir": str(store.root), "published_packages": external,
                       "package_root": str(package_root), "local_packages": local_packages,
                       "unresolved_published": failures}
        self.includes: dict[str, tuple[str, Path]] = {}
        for virtual_path, file in catalog["files"].items():
            virtual = virtual_path.casefold()
            if virtual.endswith(TRIGGER_STRINGS_SUFFIX):
                package = virtual.rsplit("/", 3)[0]
                relative = virtual[len(package) + 1:]
            elif virtual.endswith("/triggers"):
                package, relative = virtual.rsplit("/", 1)
            else:
                package, marker, relative = virtual.partition("/base.sc2data/")
                if not marker or (relative != TRIGGER_LIBRARY_LIST and
                                  not relative.endswith((".galaxy", ".sc2lib", ".triggerlib"))):
                    continue
            if package in visited and package not in local_packages:
                by_package.setdefault(package, {})[relative] = (package, self.root / file["path"])
        self._trigger_documents = {}
        for package in mounted:
            documents = {}
            for relative, (owner, path) in by_package.get(package, {}).items():
                if relative.endswith(".galaxy"):
                    self.includes[relative] = (owner, path)
                elif relative in ("triggers", TRIGGER_LIBRARY_LIST) or relative.endswith(
                        (".sc2lib", ".triggerlib", TRIGGER_STRINGS_SUFFIX)):
                    documents[relative] = path
            self._trigger_documents[package] = documents

    def trigger_documents(self, package: str, *, upgrade: bool = False, registration: bool = False) -> dict[str, Path]:
        if upgrade and package in self._published:
            selected = self._published[package]
            gui = self._store.trigger_package(selected, registration=registration)
            if gui.root != selected.root:
                files, _ = gui.sources()
                return {rel: p for rel, p in files.items() if rel in ("triggers", TRIGGER_LIBRARY_LIST)
                        or rel.endswith((".sc2lib", ".triggerlib", TRIGGER_STRINGS_SUFFIX))}
        return self._trigger_documents[package]

    def legacy_trigger_packages(self) -> list[str]:
        return [owner for owner, package in self._published.items() if not package.has_trigger_inventory]

    def legacy_registration_packages(self) -> list[str]:
        return [owner for owner, package in self._published.items() if not package.has_library_registration]

    def find(self, include: str) -> tuple[str, Path] | None:
        return self.includes.get(include.replace("\\", "/").casefold())
