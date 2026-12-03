"""Recognise, inspect and safely unpack model-environment bundles.

A model-environment bundle is a zip that carries a ``manifest.json`` (at its
root or inside a single top-level directory) plus one runtime archive per pack
declared in that manifest.  Users drop the bundle into ``environments/`` and the
first-run wizard extracts it before handing the directory to
:class:`core.environments.EnvironmentManager`.

Scanning is read-only and tolerant: anything without a manifest is not a bundle
and is skipped, while a bundle with a broken manifest or a missing archive is
reported with ``available=False`` and an ``error``.  Extraction validates every
member (absolute paths, ``..``, backslashes, symlinks, member count and the
4 GiB per-archive limit) before writing into a temporary directory, so a hostile
archive can never escape the destination.  A failed extraction removes its
temporary directory.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import uuid
import zipfile
import zlib
from pathlib import Path, PurePosixPath, PureWindowsPath

MANIFEST_NAME = "manifest.json"
MAX_PACK_BYTES = 4 * 1024**3
MAX_MEMBERS = 5000
MAX_MANIFEST_BYTES = 1024 * 1024
CHUNK = 1024 * 1024
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class EnvironmentBundleError(RuntimeError):
    """Raised when an environment bundle cannot be inspected or unpacked safely."""


def _bundle_id(path: Path) -> str:
    resolved = str(Path(path).resolve())
    return "env-" + hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:12]


def _row(
    path: Path,
    *,
    size: int = 0,
    packs: list[dict] | None = None,
    available: bool = False,
    error: str = "",
) -> dict:
    return {
        "id": _bundle_id(path),
        "name": Path(path).stem,
        "path": str(path),
        "size": size,
        "packs": list(packs or []),
        "available": available,
        "error": error,
    }


def _locate_manifest(names: list[str]) -> tuple[str | None, str]:
    """Return the manifest member, preferring the archive root.

    The second item is a diagnostic when several manifests make the bundle
    ambiguous.  A bundle is recognised by the presence of ``manifest.json``;
    its location is only needed to resolve the pack archives.
    """

    candidates = sorted({name for name in names if PurePosixPath(name).name == MANIFEST_NAME})
    if not candidates:
        return None, ""
    if MANIFEST_NAME in candidates:
        return MANIFEST_NAME, ""
    if len(candidates) == 1:
        return candidates[0], ""
    return None, "压缩包内存在多个 manifest.json，无法确定环境包"


def _member_path(base: PurePosixPath, archive: str) -> str | None:
    """Resolve a manifest archive value to a member name inside the zip."""

    raw = archive.replace("\\", "/").strip()
    if not raw:
        return None
    if raw.startswith("/") or PureWindowsPath(archive).is_absolute() or PureWindowsPath(archive).drive:
        return None
    parts: list[str] = []
    combined = (base / raw).parts if str(base) != "." else PurePosixPath(raw).parts
    for part in combined:
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                return None
            parts.pop()
            continue
        parts.append(part)
    return "/".join(parts) or None


def _packs_from_manifest(document, manifest_name: str, names: list[str]) -> tuple[list[dict], str]:
    records = document.get("packs") if isinstance(document, dict) else document
    if not isinstance(records, list):
        return [], "环境包清单格式不正确"
    base = PurePosixPath(manifest_name).parent
    name_set = set(names)
    packs: list[dict] = []
    problem = ""
    for record in records:
        if not isinstance(record, dict) or not record.get("id"):
            continue
        archive = str(record.get("archive") or record.get("archivePath") or "").strip()
        packs.append(
            {
                "id": str(record["id"]),
                "name": str(record.get("name") or record.get("label") or record["id"]),
                "adapter": str(record.get("adapter") or "").lower(),
                "archive": archive,
            }
        )
        member = _member_path(base, archive)
        if not archive:
            problem = problem or f"环境包缺少归档文件字段：{record['id']}"
        elif member is None or member not in name_set:
            problem = problem or f"清单里的环境包不存在于压缩包：{archive}"
    if not packs:
        return [], "清单里没有可用的环境包"
    return packs, problem


def _inspect(path: Path) -> tuple[bool, dict]:
    """Return ``(recognised_as_bundle, row)`` without extracting anything."""

    path = Path(path)
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    row = _row(path, size=size)
    if not path.is_file():
        if path.exists():
            row["error"] = f"环境包不是文件：{path}"
        else:
            row["error"] = f"环境包不存在：{path}"
        return False, row
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            names = [info.filename for info in infos]
            manifest_name, locate_error = _locate_manifest(names)
            if manifest_name is None:
                row["error"] = locate_error or "压缩包里缺少 manifest.json"
                return bool(locate_error), row
            if len(infos) > MAX_MEMBERS:
                row["error"] = f"环境包成员数量超过上限（{MAX_MEMBERS}）"
                return True, row
            for info in infos:
                if not info.is_dir() and info.file_size > MAX_PACK_BYTES:
                    row["error"] = f"环境包超过单个归档大小上限：{info.filename}"
                    return True, row
            manifest = archive.getinfo(manifest_name)
            if manifest.file_size > MAX_MANIFEST_BYTES:
                row["error"] = f"环境包清单文件过大：{manifest_name}"
                return True, row
            data = archive.read(manifest)
    except (
        OSError,
        RuntimeError,
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        zlib.error,
    ) as exc:
        row["error"] = f"无法读取压缩包：{exc}"
        return False, row
    try:
        document = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        row["error"] = f"环境包清单无法读取：{exc}"
        return True, row
    packs, problem = _packs_from_manifest(document, manifest_name, names)
    row["packs"] = packs
    if problem:
        row["error"] = problem
        return True, row
    row["available"] = True
    return True, row


def inspect_environment_bundle(path: Path) -> dict:
    """Inspect one bundle zip without extracting it.

    Returns the fixed fields ``id, name, path, size, packs, available, error``.
    A plain environment archive (no manifest) is reported as unavailable
    instead of raising, so callers can scan a directory tolerantly.
    """

    return _inspect(Path(path))[1]


def scan_environment_bundles(root: Path) -> list[dict]:
    """List recognised environment bundles under ``root``.

    Only zips with a ``manifest.json`` are returned; plain environment archives
    such as ``breeze-audiocpp-vulkan.zip`` are skipped.  Corrupt zips and
    unreadable entries are skipped as well.
    """

    base = Path(root).expanduser()
    if not base.is_dir():
        return []
    bundles: list[dict] = []
    for path in sorted(base.rglob("*")):
        if not path.is_file() or path.suffix.lower() != ".zip":
            continue
        recognised, row = _inspect(path)
        if recognised:
            bundles.append(row)
    bundles.sort(key=lambda row: (row["name"].lower(), row["path"]))
    return bundles


def _validate_member(info: zipfile.ZipInfo) -> None:
    """Reject any member name or mode that could escape the destination."""

    name = info.filename
    original = str(getattr(info, "orig_filename", "") or "")
    for value in (name, original):
        if not value:
            raise EnvironmentBundleError("压缩包内路径不安全：路径为空")
        if "\x00" in value:
            raise EnvironmentBundleError(f"压缩包内路径不安全（含空字符）：{value}")
        if "\\" in value:
            raise EnvironmentBundleError(f"压缩包内路径不安全（含反斜杠）：{value}")
        posix = PurePosixPath(value)
        windows = PureWindowsPath(value)
        if posix.is_absolute() or windows.is_absolute() or windows.drive:
            raise EnvironmentBundleError(f"压缩包内路径不安全（绝对路径）：{value}")
        if any(part == ".." for part in posix.parts):
            raise EnvironmentBundleError(f"压缩包内路径不安全（上级目录）：{value}")
    mode = info.external_attr >> 16
    if mode and stat.S_ISLNK(mode):
        raise EnvironmentBundleError(f"压缩包里包含符号链接，已拒绝：{name}")


def _validate_archive(infos: list[zipfile.ZipInfo]) -> str:
    if len(infos) > MAX_MEMBERS:
        raise EnvironmentBundleError(f"环境包成员数量超过上限（{MAX_MEMBERS}）")
    for info in infos:
        _validate_member(info)
        if not info.is_dir() and info.file_size > MAX_PACK_BYTES:
            raise EnvironmentBundleError(f"环境包超过单个归档大小上限：{info.filename}")
    manifest_name, locate_error = _locate_manifest([info.filename for info in infos])
    if manifest_name is None:
        raise EnvironmentBundleError(locate_error or "压缩包里缺少 manifest.json")
    return manifest_name


def _extract_zip(source: Path, temp: Path) -> str:
    try:
        with zipfile.ZipFile(source) as archive:
            infos = archive.infolist()
            manifest_name = _validate_archive(infos)
            root = temp.resolve()
            temp.mkdir(parents=True, exist_ok=True)
            for info in infos:
                destination = temp.joinpath(*PurePosixPath(info.filename).parts)
                try:
                    destination.resolve().relative_to(root)
                except ValueError as exc:
                    raise EnvironmentBundleError(
                        f"压缩包内路径越界：{info.filename}"
                    ) from exc
                if info.is_dir():
                    destination.mkdir(parents=True, exist_ok=True)
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                written = 0
                with archive.open(info) as stream, destination.open("wb") as out:
                    while True:
                        chunk = stream.read(CHUNK)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > MAX_PACK_BYTES:
                            raise EnvironmentBundleError(
                                f"环境包超过单个归档大小上限：{info.filename}"
                            )
                        out.write(chunk)
    except EnvironmentBundleError:
        raise
    except (OSError, RuntimeError, zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error) as exc:
        raise EnvironmentBundleError(f"无法解压环境包：{exc}") from exc
    return manifest_name


def extract_environment_bundle(bundle: dict, dest_root: Path) -> Path:
    """Safely extract ``bundle`` under ``dest_root`` and return its manifest dir.

    Extraction goes to ``dest_root / ".tmp-<uuid>"`` first; only after every
    member has been validated and written is it moved to ``dest_root / <id>``.
    Any failure removes the temporary directory.  The returned path is the
    directory that directly contains ``manifest.json`` (the root for a flat
    bundle, the single top-level directory for a nested one).
    """

    source = Path(str(bundle.get("path") or ""))
    if not source.is_file():
        raise EnvironmentBundleError(f"环境包不存在：{source}")
    bundle_id = str(bundle.get("id") or "").strip()
    if not _SAFE_ID.match(bundle_id):
        bundle_id = _bundle_id(source)

    dest_root = Path(dest_root).expanduser()
    dest_root.mkdir(parents=True, exist_ok=True)
    temp = dest_root / f".tmp-{uuid.uuid4().hex}"
    try:
        manifest_name = _extract_zip(source, temp)
        target = dest_root / bundle_id
        if target.exists():
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
        os.replace(temp, target)
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise

    relative = PurePosixPath(manifest_name).parent
    if str(relative) == ".":
        return target
    return target.joinpath(*relative.parts)
