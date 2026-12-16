"""Local and publicly downloadable Battle.net dependencies for Galaxy preflight."""
from __future__ import annotations

import hashlib
from http.client import HTTPException
import json
import re
import shutil
import struct
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Callable
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from .mpq import MPQArchive


REGIONS = {"cn": 5, "us": 1, "eu": 2, "kr": 3}
TRIGGER_LIBRARY_LIST = "triggerlibs/librarylist.xml"
TRIGGER_STRINGS_SUFFIX = ".sc2data/localizeddata/triggerstrings.txt"
VERSION = re.compile(r"[0-9]+\.[0-9]+\Z")
DIGEST = re.compile(r"[a-f0-9]{64}\Z")


def declarations(raw: bytes, source: str) -> list[str]:
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError as exc:
        raise ValueError(f"{source}: invalid DocumentInfo: {exc}") from exc
    if root.tag != "DocInfo":
        raise ValueError(f"{source}: expected DocInfo in DocumentInfo")
    return [v.text.strip() for v in root.findall("Dependencies/Value") if v.text and v.text.strip()]


def published_reference(reference: str) -> tuple[str, str] | None:
    if not reference.startswith("bnet:"):
        return None
    parts = reference[5:].rsplit(",file:", 1)[0].rsplit("/", 2)
    if len(parts) != 3 or not parts[0] or not parts[2].isascii() or not parts[2].isdigit():
        return None
    name, version, _ = parts
    if version.casefold() == "latest" or version == "0.0":
        return name, "latest"
    return (name, version) if VERSION.fullmatch(version) else None


def _version(versions, requested):
    if requested != "latest":
        return requested if requested in versions else None
    numbered = [v for v in versions if VERSION.fullmatch(v) and v != "0.0"]
    return max(numbered, key=lambda v: tuple(map(int, v.split("."))), default="latest" if "latest" in versions else None)


def _request(url):
    return urlopen(Request(url, headers={"User-Agent": "GalaxyChecker/0.1 (SC2 map source preflight)"}), timeout=20)


def _file_hash(path):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(512 * 1024):
            sha.update(chunk)
    return sha.hexdigest()


def _api(endpoint, **query):
    url = "https://sc2arcade.com/api/maps" + endpoint + "?" + urlencode(query)
    with _request(url) as response:
        return json.load(response)


def _published_details(region: str, name: str, version: str) -> dict:
    region_id = REGIONS[region]
    query = dict(regionId=region_id, name=name, type="dependency_mod", orderBy="id", orderDirection="asc")
    seen = set()
    while True:
        page = _api("", **query)
        matches = [r for r in page["results"] if r["regionId"] == region_id and
                   r["type"] == "dependency_mod" and r["name"].casefold() == name.casefold()]
        if matches:
            if len(matches) != 1:
                raise ValueError("ambiguous public mod name")
            map_id = int(matches[0]["bnetId"])
            break
        cursor = page["page"].get("next")
        if not cursor:
            raise ValueError("no public mod with this published name in the selected region")
        if cursor in seen:
            raise ValueError("public catalog returned a repeated page")
        seen.add(cursor)
        query["after"] = cursor
    major, minor = (0, 0) if version == "latest" else map(int, version.split("."))
    info = _api(f"/{region_id}/{map_id}/details", majorVersion=major, minorVersion=minor)
    actual = f"{info['majorVersion']}.{info['minorVersion']}"
    if info["regionId"] != region_id or info["bnetId"] != map_id or not VERSION.fullmatch(actual) or actual == "0.0":
        raise ValueError("public catalog returned a different package or invalid version")
    if version != "latest" and version != actual:
        raise ValueError(f"required {version}, catalog returned {actual}")
    if info.get("isPrivate") is not False or not DIGEST.fullmatch(info.get("archiveHash") or ""):
        raise ValueError("version has no public download")
    if type(info.get("archiveSize")) is not int or info["archiveSize"] <= 0:
        raise ValueError("public archive size unavailable")
    return info


def _fetch_archive(path: Path, region: str, info: dict):
    digest = info["archiveHash"]
    hosts = {"cn": "cn-sc2.depot.battlenet.com.cn", "us": "us-s2-depot.classic.blizzard.com",
             "eu": "eu-s2-depot.classic.blizzard.com", "kr": "kr-s2-depot.classic.blizzard.com"}
    failures = []
    for host in dict.fromkeys([hosts[region], hosts["us"]]):
        try:
            with _request(f"https://{host}/{digest}.s2ma") as response, path.open("wb") as dest:
                size = 0
                while chunk := response.read(512 * 1024):
                    size += len(chunk)
                    if size > info["archiveSize"]:
                        raise ValueError("archive exceeds published size")
                    dest.write(chunk)
            if size != info["archiveSize"]:
                raise ValueError("downloaded archive size mismatch")
            return
        except HTTPError as exc:
            if exc.code not in (404, 502, 503, 504):
                raise
            failures.append(str(exc))
        except (OSError, HTTPException) as exc:
            failures.append(str(exc))
    raise ValueError("depot download failed: " + ", ".join(failures))


def safe_member_parts(name: str):
    parts = name.replace("\\", "/").split("/")
    for part in parts:
        if (not part or part in (".", "..") or part.endswith((" ", ".")) or PureWindowsPath(part).is_reserved()
                or re.search(r'[:*?"<>|\x00-\x1f]', part)):
            raise ValueError(f"invalid Galaxy member path {name!r}")
    return parts


def _extract(archive: Path, dest: Path, *, require_document: bool = True):
    with MPQArchive(str(archive)) as mpq:
        names = mpq.list_files(max_bytes=16 << 20)
        if not names:
            raise ValueError("archive member list unavailable")
        raw = mpq.read_file("DocumentInfo", max_bytes=8 << 20)
        if raw is None and require_document:
            raise ValueError("dependency archive is missing DocumentInfo")
        if raw is not None:
            declarations(raw, str(archive))
            (dest / "DocumentInfo").write_bytes(raw)
        written = set()
        for member in names:
            name = member.replace("\\", "/").casefold()
            if not (name in (TRIGGER_LIBRARY_LIST, "base.sc2data/" + TRIGGER_LIBRARY_LIST)
                    or name.endswith((".galaxy", ".sc2lib", ".triggerlib"))
                    or name == "triggers" or name.endswith(TRIGGER_STRINGS_SUFFIX)):
                continue
            parts = safe_member_parts(member)
            if any(p.lower().endswith((".sc2map", ".sc2maps", ".sc2assets")) for p in parts[:-1]):
                continue
            key = "/".join(parts).casefold()
            if key in written:
                continue
            written.add(key)
            data = mpq.read_file(member, max_bytes=64 << 20)
            if data is None:
                raise ValueError(f"listed dependency member missing: {member}")
            path = dest.joinpath(*parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)


@dataclass
class Package:
    name: str
    version: str
    channel: str
    root: Path
    digest: str | None
    private_archive: Path | None = None
    has_trigger_inventory: bool = True
    has_library_registration: bool = True

    def sources(self):
        # Base.SC2Data is a mount point. Root-level members take precedence.
        files = {}
        base = next((p for p in self.root.iterdir() if p.name.casefold() == "base.sc2data" and p.is_dir()), None)
        for root in (base, self.root):
            if root is None:
                continue
            for p in root.rglob("*"):
                relative = p.relative_to(root)
                rel = relative.as_posix().casefold()
                if (root == self.root and len(relative.parts) == 3
                        and rel.endswith(TRIGGER_STRINGS_SUFFIX) and p.is_file()):
                    files[rel] = p
                    continue
                if (p.suffix.casefold() not in (".galaxy", ".sc2lib", ".triggerlib")
                        and p.name.casefold() not in ("triggers", "librarylist.xml")) or not p.is_file():
                    continue
                if any(part.lower().endswith((".sc2data", ".sc2assets", ".sc2maps", ".sc2map", ".sc2mod"))
                       for part in relative.parts[:-1]):
                    continue
                files[rel] = p
        doc = next((p for p in self.root.iterdir() if p.name.casefold() == "documentinfo"), None)
        if self.channel == "local":
            members = list(files.values())
            if doc is not None:
                members.append(doc)
            if any(not path.resolve().is_relative_to(self.root) for path in members):
                raise ValueError(f"{self.root}: local package member outside package directory")
        parents = declarations(doc.read_bytes(), str(doc)) if doc else None
        return files, parents


class BattleNetLibraries:
    def __init__(self, root: Path | None = None, region: str = "cn",
                 candownload: bool | Callable[[str], bool] = False):
        source = Path(__file__).resolve().parent.parent / "libraries"
        default = source / "battlenet" if (source / "blizzard" / "98370" / "catalog.json").is_file() else Path.home() / ".galaxy-checker" / "libraries"
        self.root = (root or default).resolve()
        if region not in REGIONS:
            raise ValueError(f"unknown Battle.net region: {region}")
        self.region = region
        self.candownload = candownload
        config = self.root / "private.json"
        self.bindings = {}
        if config.is_file():
            regions = json.loads(config.read_text(encoding="utf-8-sig"))
            if not isinstance(regions, dict) or not isinstance(regions.get(region, {}), dict):
                raise ValueError(f"{config}: expected region objects")
            for name, versions in regions.get(region, {}).items():
                if not isinstance(versions, dict) or not all(
                    (v == "latest" or VERSION.fullmatch(v) and v != "0.0") and isinstance(p, str) and p for v, p in versions.items()
                ):
                    raise ValueError(f"{config}: expected versions mapped to local paths for {name}")
                self.bindings[name.casefold()] = versions

    @staticmethod
    def _snapshot(target: Path, meta: dict, prepare, *, require_document: bool = True):
        if target.is_dir():
            if not (target / "package.json").is_file() or (require_document and not (target / "DocumentInfo").is_file()):
                raise ValueError(f"incomplete cached package: {target}")
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".import-", dir=target.parent) as tmp:
            stage = Path(tmp)
            ready = stage / "ready"
            ready.mkdir()
            archive = stage / "download.s2ma"
            prepare(archive)
            if _file_hash(archive) != meta["sha256"]:
                raise ValueError("dependency archive SHA-256 mismatch")
            _extract(archive, ready, require_document=require_document)
            (ready / "package.json").write_text(json.dumps({**meta, "trigger_documents": True,
                "library_registration": True}, ensure_ascii=False), encoding="utf-8")
            try:
                ready.rename(target)
            except OSError:
                if not (target / "package.json").is_file():
                    raise

    def resolve(self, name: str, requested: str) -> Package:
        try:
            return self._resolve(name, requested)
        except (OSError, EOFError, HTTPException, KeyError, TypeError, struct.error, zlib.error) as exc:
            raise ValueError(f"dependency unavailable: {exc}") from exc

    def _cache_local_archive(self, path: Path, channel: str) -> tuple[Path, str]:
        digest = _file_hash(path)
        target = self.root / (channel + "-cache") / digest
        self._snapshot(target, {"sha256": digest}, lambda dest: shutil.copyfile(path, dest),
                       require_document=channel != "local")
        return target, digest

    def local_package(self, path: Path) -> Package:
        if path.is_dir():
            return Package(path.name, "local", "local", path, None)
        try:
            root, digest = self._cache_local_archive(path, "local")
        except (EOFError, struct.error, zlib.error) as exc:
            raise ValueError(f"{path}: cannot read local package: {exc}") from exc
        return Package(path.name, "local", "local", root, digest)

    def _resolve(self, name: str, requested: str) -> Package:
        key = name.casefold()
        if key in self.bindings:
            versions = self.bindings[key]
            version = _version(versions, requested)
            if version is None:
                raise ValueError(f"private library has no {requested} binding")
            path = (self.root / versions[version]).resolve(strict=True)
            digest = None
            archive = None
            if path.is_file():
                archive = path
                path, digest = self._cache_local_archive(path, "private")
            meta = {} if archive is None else json.loads((path / "package.json").read_text(encoding="utf-8"))
            return Package(name, version, "private", path, digest, archive,
                           archive is None or meta.get("trigger_documents") is True,
                           archive is None or meta.get("library_registration") is True)
        base = self.root / "public" / self.region / hashlib.sha256(key.encode()).hexdigest()
        cached = [p.name for p in base.iterdir() if (p / "package.json").is_file()] if base.is_dir() else []
        version = _version(cached, requested)
        if version is None:
            allow = self.candownload
            if not (allow(f"{self.region}/{name} ({requested})") if callable(allow) else allow):
                raise ValueError("download not approved; no matching local version")
            info = _published_details(self.region, name, requested)
            version = f"{info['majorVersion']}.{info['minorVersion']}"
            meta = {"name": name, "region": self.region, "version": version,
                    "bnet_id": info["bnetId"], "sha256": info["archiveHash"]}
            self._snapshot(base / version, meta, lambda dest: _fetch_archive(dest, self.region, info))
        root = base / version
        if not (root / "DocumentInfo").is_file():
            raise ValueError(f"incomplete cached package: {root}")
        meta = json.loads((root / "package.json").read_text(encoding="utf-8"))
        if (meta["name"].casefold() != key or meta["region"] != self.region or meta["version"] != version
                or not DIGEST.fullmatch(meta["sha256"])):
            raise ValueError("cached package identity mismatch")
        return Package(name, version, "public", root, meta["sha256"],
                       has_trigger_inventory=meta.get("trigger_documents") is True,
                       has_library_registration=meta.get("library_registration") is True)

    def trigger_package(self, package: Package, *, registration: bool = False) -> Package:
        """Upgrade a legacy script-only snapshot when a trigger document needs library metadata."""
        if package.has_trigger_inventory and (not registration or package.has_library_registration):
            return package
        meta = json.loads((package.root / "package.json").read_text(encoding="utf-8"))
        target = self.root / "trigger-cache" / package.channel / package.digest
        sidecar_meta = target / "package.json"
        if registration and sidecar_meta.is_file():
            if json.loads(sidecar_meta.read_text(encoding="utf-8")).get("library_registration") is not True:
                target = target.with_name(target.name + ".with-registry")

        def prepare(dest):
            if package.private_archive is not None:
                shutil.copyfile(package.private_archive, dest)
                return
            label = f"{self.region}/{package.name} ({package.version}, trigger definitions)"
            allow = self.candownload
            if not (allow(label) if callable(allow) else allow):
                detail = ("cached snapshot lacks the library registration list" if registration else
                          "cached snapshot contains Galaxy sources only; trigger definitions unavailable")
                raise ValueError(f"{package.name}: {detail}")
            info = _published_details(self.region, package.name, package.version)
            if info["archiveHash"] != package.digest:
                raise ValueError(f"{package.name}: current archive differs from cached SHA-256")
            _fetch_archive(dest, self.region, info)

        try:
            self._snapshot(target, meta, prepare)
        except (OSError, EOFError, HTTPException, KeyError, TypeError, struct.error, zlib.error) as exc:
            raise ValueError(f"{package.name}: unable to refresh trigger definitions: {exc}") from exc
        return Package(package.name, package.version, package.channel, target, package.digest)

