"""Safe model-library scanning and installation for first-run setup.

The library may contain raw ``.gguf`` files or zips with a single GGUF in
them.  Scanning is read-only and tolerant: a broken or incompatible item is
reported with ``available=False`` instead of aborting the whole library.
Installation validates every archive path component before writing, copies
through a ``.part`` file so a failure never leaves a half-written model, and
records an ``install.json`` manifest next to the installed file.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import zipfile
import zlib
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath

from .models import (
    ModelImportError,
    import_gguf_file,
    inspect_gguf_file,
    inspect_gguf_stream,
)

MAX_MODEL_BYTES = 8 * 1024**3
SPACE_MARGIN = 256 * 1024 * 1024
CHUNK = 1024 * 1024


class ModelArchiveError(RuntimeError):
    """Raised when a model archive cannot be scanned or installed safely."""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _slug(text: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in text or "")
    return cleaned.strip("-_").lower() or "model"


def _source_key(path: Path, member: str = "") -> str:
    resolved = str(Path(path).resolve())
    return f"{resolved}|{member}" if member else resolved


def _inside_runtime(path: Path, runtime: Path) -> bool:
    try:
        Path(path).resolve().relative_to(runtime.resolve())
        return True
    except (OSError, ValueError):
        return False


def _zip_entries(path: Path) -> tuple[list[zipfile.ZipInfo], list[zipfile.ZipInfo]]:
    with zipfile.ZipFile(path) as archive:
        files = [info for info in archive.infolist() if not info.is_dir()]
    members = [
        info for info in files if PurePosixPath(info.filename).suffix.lower() == ".gguf"
    ]
    return files, members


def _candidate_row(
    path: Path,
    member: str = "",
    *,
    size: int | None = None,
    error: str = "",
    kind: str | None = None,
) -> dict:
    source = _source_key(path, member)
    stem = Path(member).stem if member else path.stem
    return {
        "id": "model-" + hashlib.sha1(source.encode("utf-8")).hexdigest()[:12],
        "name": stem,
        "kind": kind or ("zip" if member else "gguf"),
        "path": str(path),
        "member": member,
        "size": size if size is not None else 0,
        "adapter": "breeze",
        "family": "breeze_tts",
        "available": False,
        "installed": False,
        "error": error,
    }


def _candidate(path: Path, member: str = "", *, size: int | None = None) -> dict:
    declared = size
    if declared is None and not member:
        try:
            declared = path.stat().st_size
        except OSError:
            declared = 0
    row = _candidate_row(path, member, size=declared or 0)
    try:
        if member:
            with zipfile.ZipFile(path) as archive:
                info = archive.getinfo(member)
                with archive.open(info) as stream:
                    inspected = inspect_gguf_stream(stream, member)
        else:
            with path.open("rb") as stream:
                inspected = inspect_gguf_stream(stream, str(path))
    except (
        ModelImportError,
        OSError,
        ValueError,
        RuntimeError,
        zipfile.BadZipFile,
        zlib.error,
        NotImplementedError,
    ) as exc:
        row["error"] = str(exc)
        return row
    row.update(
        name=inspected["name"],
        adapter=inspected["adapter"],
        family=inspected["family"],
        available=True,
        error="",
    )
    return row


def _installed_sources(runtime: Path) -> set[str]:
    found: set[str] = set()
    if not runtime.is_dir():
        return found
    for manifest in runtime.glob("*/install.json"):
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        source = data.get("source")
        if isinstance(source, str) and source:
            found.add(source)
    return found


def scan_model_library(root: Path) -> list[dict]:
    """List GGUF models in ``root`` without extracting or modifying anything."""

    base = Path(root).expanduser()
    if not base.is_dir():
        return []
    runtime = base / "runtime"
    candidates: list[dict] = []
    for path in sorted(base.rglob("*.gguf")):
        if not path.is_file() or _inside_runtime(path, runtime):
            continue
        candidates.append(_candidate(path))
    for path in sorted(base.rglob("*.zip")):
        if not path.is_file() or _inside_runtime(path, runtime):
            continue
        try:
            entries, members = _zip_entries(path)
        except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
            candidates.append(_candidate_row(path, error=str(exc), kind="zip"))
            continue
        if not members:
            candidates.append(
                _candidate_row(path, error="压缩包里没有 GGUF 模型", kind="zip")
            )
            continue
        if len(entries) != 1:
            candidates.append(
                _candidate_row(
                    path,
                    members[0].filename,
                    size=members[0].file_size,
                    kind="zip",
                    error=f"压缩包必须只包含一个 GGUF 文件（当前 {len(entries)} 个文件）",
                )
            )
            continue
        info = entries[0]
        candidates.append(_candidate(path, info.filename, size=info.file_size))
    installed = _installed_sources(runtime)
    for row in candidates:
        row["installed"] = _source_key(Path(row["path"]), row["member"]) in installed
    candidates.sort(key=lambda row: (row["kind"] != "gguf", row["name"].lower(), row["path"]))
    return candidates


def _validate_member(member: str) -> None:
    if not member or "\x00" in member:
        raise ModelArchiveError("压缩包内路径不安全：路径为空")
    if "\\" in member:
        raise ModelArchiveError(f"压缩包内路径不安全（含反斜杠）：{member}")
    posix = PurePosixPath(member)
    windows = PureWindowsPath(member)
    if posix.is_absolute() or windows.is_absolute() or windows.drive:
        raise ModelArchiveError(f"压缩包内路径不安全（绝对路径）：{member}")
    if any(part == ".." for part in posix.parts):
        raise ModelArchiveError(f"压缩包内路径不安全（上级目录）：{member}")


def _validate_archive(path: Path) -> zipfile.ZipInfo:
    try:
        with zipfile.ZipFile(path) as archive:
            files = [info for info in archive.infolist() if not info.is_dir()]
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        raise ModelArchiveError(f"无法读取压缩包：{exc}") from exc
    if not files:
        raise ModelArchiveError("压缩包里没有模型文件")
    if len(files) != 1:
        raise ModelArchiveError("一次只能安装一个 GGUF：压缩包里包含多个文件")
    info = files[0]
    _validate_member(info.filename)
    # ZipInfo.filename is separator-normalized by Python; the original name
    # in the archive header is the one that may still carry a backslash.
    original = str(getattr(info, "orig_filename", "") or "")
    if "\\" in original:
        raise ModelArchiveError(f"压缩包内路径不安全（含反斜杠）：{original}")
    if info.external_attr and stat.S_ISLNK(info.external_attr >> 16):
        raise ModelArchiveError(f"压缩包里包含符号链接，已拒绝：{info.filename}")
    if not info.filename.lower().endswith(".gguf"):
        raise ModelArchiveError(f"压缩包里的文件不是 GGUF：{info.filename}")
    if info.file_size > MAX_MODEL_BYTES:
        raise ModelArchiveError(f"模型超过 8 GiB 上限：{info.filename}")
    return info


def _free_bytes(path: Path) -> int:
    current = path
    while not current.exists():
        parent = current.parent
        if parent == current:
            break
        current = parent
    usage = shutil.disk_usage(str(current))
    free = getattr(usage, "free", None)
    if free is None:
        free = usage[2]
    return int(free)


def _copy_zip(path: Path, info: zipfile.ZipInfo, part: Path) -> str:
    digest = hashlib.sha256()
    total = 0
    with zipfile.ZipFile(path) as archive:
        current = archive.getinfo(info.filename)
        with archive.open(current) as stream, part.open("wb") as out:
            while True:
                chunk = stream.read(CHUNK)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_MODEL_BYTES:
                    raise ModelArchiveError(
                        f"模型超过 8 GiB 上限：{current.filename}"
                    )
                digest.update(chunk)
                out.write(chunk)
    return digest.hexdigest()


def _copy_plain(path: Path, part: Path) -> str:
    shutil.copy2(path, part)
    digest = hashlib.sha256()
    with part.open("rb") as stream:
        while True:
            chunk = stream.read(CHUNK)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def install_model_candidate(
    candidate: dict,
    dest_root: Path,
    register=None,
) -> dict:
    """Install one scanned candidate into ``dest_root`` and register it."""

    if not candidate.get("available"):
        reason = candidate.get("error") or "未知原因"
        raise ModelArchiveError(f"模型不可安装：{reason}")
    kind = str(candidate.get("kind") or "")
    source = Path(str(candidate.get("path") or ""))
    member = str(candidate.get("member") or "")
    declared = int(candidate.get("size") or 0)
    if declared > MAX_MODEL_BYTES:
        raise ModelArchiveError(
            f"模型超过 8 GiB 上限：{candidate.get('name') or source.name}"
        )

    info: zipfile.ZipInfo | None = None
    if kind == "zip" or member:
        info = _validate_archive(source)
        member = info.filename
        size = info.file_size
    else:
        if not source.is_file():
            raise ModelArchiveError(f"模型文件不存在：{source}")
        if source.suffix.lower() != ".gguf":
            raise ModelArchiveError("只能安装 .gguf 模型")
        size = source.stat().st_size
        if size > MAX_MODEL_BYTES:
            raise ModelArchiveError(f"模型超过 8 GiB 上限：{source.name}")

    dest_root = Path(dest_root).expanduser()
    if _free_bytes(dest_root) < size + SPACE_MARGIN:
        raise ModelArchiveError(
            f"磁盘空间不足：安装需要约 {(size + SPACE_MARGIN) // (1024 * 1024)} MB"
        )

    dest_dir = dest_root / _slug(str(candidate.get("id") or candidate.get("name") or "model"))
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / (Path(member).name if info is not None else source.name)
    part = target.with_name(target.name + ".part")
    try:
        digest = _copy_zip(source, info, part) if info is not None else _copy_plain(source, part)
        os.replace(part, target)
        model_info = inspect_gguf_file(str(target))
    except BaseException:
        for leftover in (part, target):
            try:
                leftover.unlink()
            except OSError:
                pass
        raise

    manifest = {
        "source": _source_key(source, member),
        "sha256": digest,
        "installedAt": _now(),
        "name": model_info.get("name"),
        "file": target.name,
    }
    (dest_dir / "install.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    model = dict(model_info)
    model["serverPath"] = str(target)
    try:
        if register is None:
            registered = import_gguf_file(str(target))
        else:
            registered = register(target) or {}
    except Exception as exc:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise ModelArchiveError(f"注册模型失败：{exc}") from exc
    return {"path": str(target), "sha256": digest, "model": registered}
