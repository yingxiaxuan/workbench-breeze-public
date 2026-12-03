"""Local model registry.

A model row is a *reference* to a Breeze/AudioCPP GGUF file, not a copy of
the file.  Importing a folder scans it, lets the caller pick one or more
candidates, and writes the chosen rows to ``data/models.json``.  Deleting a
row only unregisters it; the GGUF on disk is never touched.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import struct
from datetime import datetime, timezone
from pathlib import Path

from core.settings import (
    BREEZE_MODEL,
    BREEZE_MODEL_ID,
    CHUNK_MAX,
    CHUNK_MIN,
    DATA_DIR,
)

MODELS_FILE = DATA_DIR / "models.json"
MODEL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MODEL_BACKEND = "breeze"
MODEL_FAMILY = "breeze_tts"
MODEL_ADAPTERS = {"breeze", "index_tts2"}
DEFAULT_MAX_CHARS = 0
DEFAULT_SAMPLE_RATE = 24000


class ModelUnavailable(ValueError):
    """Raised when a requested model is not registered."""


class ModelImportError(ValueError):
    """A user-facing model import problem."""


class ModelSelectionRequired(ModelImportError):
    """A folder contains several models and the caller must choose."""

    def __init__(self, candidates: list[dict]) -> None:
        self.candidates = candidates
        super().__init__(
            f"该文件夹找到 {len(candidates)} 个模型候选，请选择要导入的模型"
        )


class ModelDeleteError(ValueError):
    """A user-facing model deletion problem."""


def _capabilities(adapter: str) -> dict:
    if adapter == "index_tts2":
        return {
            "design": False,
            "reference": True,
            "emotion": "prompt",
            "seed": "best-effort",
        }
    return {"design": True, "reference": True, "emotion": "prompt", "seed": True}


def _available(adapter: str, path: Path) -> bool:
    if adapter == "breeze":
        return path.is_file()
    return path.is_dir()


def _builtin_model() -> dict:
    path = Path(BREEZE_MODEL)
    return {
        "id": BREEZE_MODEL_ID,
        "name": "Breeze TTS 2 · Q4_0",
        "backend": MODEL_BACKEND,
        "family": MODEL_FAMILY,
        "adapter": "breeze",
        "capabilities": _capabilities("breeze"),
        "python": "",
        "config": "",
        "serverPath": "",
        "default": True,
        "builtin": True,
        "imported": False,
        "available": path.is_file(),
        "path": str(path),
        "maxChars": DEFAULT_MAX_CHARS,
        "sampleRate": DEFAULT_SAMPLE_RATE,
        "note": "本地 Breeze GGUF；单次字数与音频格式由模型决定",
        "source": "builtin",
    }


def _normalize_row(item: dict) -> dict | None:
    model_id = str(item.get("id", "")).strip()
    if not MODEL_ID_RE.fullmatch(model_id):
        return None
    raw_path = str(item.get("path", "")).strip()
    if not raw_path:
        return None
    path = Path(raw_path)
    try:
        max_chars = int(item.get("maxChars") or 0)
    except (TypeError, ValueError):
        max_chars = 0
    try:
        sample_rate = int(item.get("sampleRate") or DEFAULT_SAMPLE_RATE)
    except (TypeError, ValueError):
        sample_rate = DEFAULT_SAMPLE_RATE
    if max_chars > 0:
        max_chars = max(CHUNK_MIN, min(CHUNK_MAX, max_chars))
    sample_rate = max(8000, min(96000, sample_rate))
    adapter = str(item.get("adapter") or "breeze").strip().lower()
    if adapter not in MODEL_ADAPTERS:
        adapter = "breeze"
    return {
        "id": model_id,
        "name": str(item.get("name") or model_id),
        "backend": str(item.get("backend") or adapter),
        "family": str(item.get("family") or ("index_tts2" if adapter == "index_tts2" else MODEL_FAMILY)),
        "adapter": adapter,
        "capabilities": _capabilities(adapter),
        "python": str(item.get("python") or ""),
        "config": str(item.get("config") or ""),
        "serverPath": str(item.get("serverPath") or ""),
        "default": False,
        "builtin": False,
        "imported": True,
        "available": _available(adapter, path),
        "path": str(path),
        "maxChars": max_chars,
        "sampleRate": sample_rate,
        "note": str(item.get("note") or ""),
        "source": str(item.get("source") or "folder"),
        "importedAt": str(item.get("importedAt") or ""),
    }


def _extra_rows() -> list[dict]:
    if not MODELS_FILE.exists():
        return []
    try:
        raw = json.loads(MODELS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(raw, dict):
        return []
    items = raw.get("models", [])
    if not isinstance(items, list):
        return []
    rows: list[dict] = []
    known = {_builtin_model()["id"]}
    for item in items:
        if not isinstance(item, dict):
            continue
        row = _normalize_row(item)
        if row is None or row["id"] in known:
            continue
        rows.append(row)
        known.add(row["id"])
    return rows


def _write_extra_rows(rows: list[dict]) -> None:
    MODELS_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "models": [
            {
                key: row[key]
                for key in (
                    "id",
                    "name",
                    "backend",
                    "family",
                    "adapter",
                    "python",
                    "config",
                    "serverPath",
                    "path",
                    "maxChars",
                    "sampleRate",
                    "note",
                    "source",
                    "importedAt",
                )
            }
            for row in rows
        ],
    }
    temp = MODELS_FILE.with_suffix(".json.tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(MODELS_FILE)


def list_models() -> list[dict]:
    return [_builtin_model(), *_extra_rows()]


def get_model(model_id: str | None = None) -> dict:
    wanted = (model_id or BREEZE_MODEL_ID).strip()
    for model in list_models():
        if model["id"] == wanted:
            return model
    raise ModelUnavailable(f"未知模型: {wanted}")


def default_model() -> dict:
    from core.setup_state import SetupPreferences

    preferred = SetupPreferences().selected_model_id()
    rows = list_models()
    for row in rows:
        if row.get("id") == preferred and row.get("available", True):
            return row
    for row in rows:
        if row.get("available", True):
            return row
    return get_model(BREEZE_MODEL_ID)


def _slug(value: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", value or "").strip("_")
    if not slug:
        slug = "model_" + hashlib.sha1((value or "model").encode("utf-8")).hexdigest()[:8]
    if not slug[0].isalnum():
        slug = "m_" + slug
    return slug[:56]


def _manifest_for(gguf: Path, root: Path) -> tuple[Path | None, dict]:
    candidates = [
        gguf.parent / "model.json",
        root / "model.json",
        gguf.parent / "config.json",
        root / "config.json",
    ]
    seen: set[Path] = set()
    for path in candidates:
        resolved = path.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            return path, data
    return None, {}


def _int_setting(data: dict, key: str, fallback: int, low: int, high: int) -> int:
    try:
        value = int(data.get(key, fallback))
    except (TypeError, ValueError):
        value = fallback
    return max(low, min(high, value))


def _size_label(size: int) -> str:
    if size >= 1024**3:
        return f"{size / 1024**3:.2f} GB"
    if size >= 1024**2:
        return f"{size / 1024**2:.0f} MB"
    return f"{size / 1024:.0f} KB"


def _read_gguf_meta(stream, max_bytes: int = 2 * 1024 * 1024) -> dict:
    """Read the small GGUF metadata block without loading model weights.

    Breeze stores its family in ``audiocpp.model_spec.family``; Wan/Qwen image
    and video GGUFs use a different ``general.architecture``.  A bounded read
    is enough because all scalar/string metadata sits before the tensor data.
    """

    try:
        data = stream.read(max_bytes)
    except (OSError, ValueError):
        return {}
    if not data:
        return {}
    stream = io.BytesIO(data)

    def take(count: int) -> bytes:
        chunk = stream.read(count)
        if len(chunk) != count:
            raise EOFError
        return chunk

    def u32() -> int:
        return struct.unpack("<I", take(4))[0]

    def u64() -> int:
        return struct.unpack("<Q", take(8))[0]

    def string() -> str:
        length = u64()
        if length > 1024 * 1024:
            raise EOFError
        return take(length).decode("utf-8", "replace")

    def skip_value(value_type: int) -> None:
        if value_type in (0, 1, 7):
            take(1)
        elif value_type in (2, 3):
            take(2)
        elif value_type in (4, 5, 6):
            take(4)
        elif value_type in (10, 11, 12):
            take(8)
        elif value_type == 8:
            string()
        elif value_type == 9:
            element_type = u32()
            count = u64()
            if count > 1_000_000:
                raise EOFError
            if element_type == 8:
                for _ in range(count):
                    string()
            else:
                sizes = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
                size = sizes.get(element_type)
                if size is None:
                    raise EOFError
                take(size * count)
        else:
            raise EOFError

    try:
        if take(4) != b"GGUF":
            return {}
        take(4)  # version
        take(8)  # tensor count
        kv_count = u64()
        wanted = {
            "general.architecture",
            "audiocpp.model_spec.family",
        }
        result: dict[str, str] = {}
        for _ in range(min(kv_count, 256)):
            key = string()
            value_type = u32()
            if key in wanted and value_type == 8:
                result[key] = string()
            else:
                skip_value(value_type)
            if len(result) == len(wanted):
                break
        return result
    except (EOFError, struct.error, ValueError):
        return {}


def _gguf_compat_from_meta(meta: dict) -> tuple[bool, str]:
    architecture = str(meta.get("general.architecture", "")).strip().lower()
    family = str(meta.get("audiocpp.model_spec.family", "")).strip().lower()
    if architecture != "audiocpp":
        detail = architecture or "未知"
        return False, f"它不是 AudioCPP/Breeze 模型（general.architecture={detail}）"
    if family != MODEL_FAMILY:
        detail = family or "未知"
        return False, f"它不是 Breeze TTS 模型（family={detail}）"
    return True, ""


def _gguf_compat(path: Path) -> tuple[bool, str]:
    try:
        with path.open("rb") as stream:
            meta = _read_gguf_meta(stream)
    except OSError:
        meta = {}
    return _gguf_compat_from_meta(meta)


def _scan_adapter_candidates(root: Path) -> list[dict]:
    """Find non-Breeze adapter folders (currently IndexTTS2)."""
    manifests: list[Path] = []
    for pattern in ("model.json", "adapter.json", "*/model.json", "*/*/model.json"):
        manifests.extend(path for path in root.glob(pattern) if path.is_file())

    candidates: list[dict] = []
    seen_dirs: set[Path] = set()
    unsupported: list[str] = []
    for manifest in manifests:
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        adapter = str(data.get("adapter") or "").strip().lower()
        if not adapter or adapter == "breeze":
            continue
        if adapter != "index_tts2":
            unsupported.append(f"{manifest.name}: adapter={adapter}")
            continue
        folder = manifest.parent.resolve()
        if folder in seen_dirs:
            continue
        seen_dirs.add(folder)
        config_value = data.get("config") or data.get("cfg") or ""
        if config_value:
            config = Path(str(config_value))
            if not config.is_absolute():
                config = folder / config
        else:
            config = next(
                (
                    folder / rel
                    for rel in ("config.yaml", "checkpoints/config.yaml")
                    if (folder / rel).is_file()
                ),
                folder / "config.yaml",
            )
        if not config.is_file():
            continue
        candidates.append(
            _adapter_candidate(
                folder,
                adapter="index_tts2",
                name=str(data.get("name") or folder.name),
                model_id=str(data.get("id") or folder.name),
                config=config,
                python=str(data.get("python") or ""),
                max_chars=_int_setting(
                    data, "maxChars", 120, CHUNK_MIN, CHUNK_MAX
                ),
                sample_rate=_int_setting(data, "sampleRate", 24000, 8000, 96000),
                note=str(data.get("note") or ""),
            )
        )

    # A portable IndexTTS2 folder may omit model.json.  Only look for the
    # conventional signature to avoid treating arbitrary folders as models.
    if not candidates:
        for candidate_root, config in (
            (root, root / "config.yaml"),
            (root / "checkpoints", root / "checkpoints" / "config.yaml"),
        ):
            if config.is_file() and (candidate_root / "gpt.pth").is_file():
                candidates.append(
                    _adapter_candidate(
                        candidate_root,
                        adapter="index_tts2",
                        name=candidate_root.name,
                        model_id=candidate_root.name,
                        config=config,
                        python="",
                        max_chars=120,
                        sample_rate=24000,
                        note="",
                    )
                )
                break

    if not candidates and unsupported:
        raise ModelImportError(
            "暂不支持该适配器：" + "；".join(unsupported[:3])
        )
    return candidates


def _adapter_candidate(
    root: Path,
    *,
    adapter: str,
    name: str,
    model_id: str,
    config: Path,
    python: str,
    max_chars: int,
    sample_rate: int,
    note: str,
) -> dict:
    size = 0
    for pattern in ("*.pth", "*.safetensors", "*.ckpt"):
        for path in root.glob(pattern):
            if path.is_file():
                size += path.stat().st_size
    rel = root.relative_to(root.parent).as_posix() if root.parent else root.name
    slug = _slug(model_id)
    return {
        "key": f"adapter:{rel}",
        "name": name,
        "id": slug,
        "backend": adapter,
        "family": adapter,
        "adapter": adapter,
        "path": str(root.resolve()),
        "config": str(config.resolve()),
        "python": python,
        "size": size,
        "sizeLabel": _size_label(size) if size else "目录",
        "maxChars": max_chars,
        "sampleRate": sample_rate,
        "note": note,
        "capabilities": _capabilities(adapter),
        "manifest": str(config),
    }


def scan_model_folder(folder: str | Path) -> list[dict]:
    """Find Breeze GGUF candidates under *folder*.

    A folder may contain one model or several.  ``model.json`` is optional;
    when present its fields provide name/id/maxChars/sampleRate defaults.
    """

    root = Path(folder).expanduser()
    if not root.is_dir():
        raise ModelImportError("请选择模型文件夹")

    gguf_files = sorted(
        (path for path in root.rglob("*.gguf") if path.is_file()),
        key=lambda path: path.as_posix().lower(),
    )
    manifest_hint = root / "model.json"
    hint_data: dict = {}
    if manifest_hint.is_file():
        try:
            raw = json.loads(manifest_hint.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                hint_data = raw
        except (OSError, json.JSONDecodeError):
            hint_data = {}
    pointed = hint_data.get("gguf") or hint_data.get("model")
    if not gguf_files and isinstance(pointed, str) and pointed.strip():
        pointed_path = Path(pointed)
        if not pointed_path.is_absolute():
            pointed_path = root / pointed_path
        if pointed_path.is_file():
            gguf_files = [pointed_path]

    if not gguf_files:
        gguf_files = []

    multiple = len(gguf_files) > 1
    used_ids: set[str] = set()
    candidates: list[dict] = []
    rejected: list[str] = []
    for gguf in gguf_files:
        ok, reason = _gguf_compat(gguf)
        if not ok:
            rejected.append(f"{gguf.name}: {reason}")
            continue
        manifest_path, data = _manifest_for(gguf, root)
        if not data:
            data = {}
        base = str(data.get("name") or gguf.stem)
        raw_id = str(data.get("id") or gguf.stem)
        if multiple:
            if data.get("name"):
                name = f"{base} · {gguf.stem}"
            else:
                name = gguf.stem
            if data.get("id"):
                model_id = _slug(f"{raw_id}_{gguf.stem}")
            else:
                model_id = _slug(gguf.stem)
        else:
            name = base
            model_id = _slug(raw_id)
        suffix = 2
        base_id = model_id
        while model_id in used_ids:
            model_id = f"{base_id}_{suffix}"
            suffix += 1
        used_ids.add(model_id)
        size = gguf.stat().st_size
        try:
            rel = gguf.relative_to(root).as_posix()
        except ValueError:
            rel = gguf.name
        candidates.append(
            {
                "key": rel,
                "name": name,
                "id": model_id,
                "backend": str(data.get("backend") or MODEL_BACKEND),
                "family": str(data.get("family") or MODEL_FAMILY),
                "adapter": "breeze",
                "capabilities": _capabilities("breeze"),
                "path": str(gguf.resolve()),
                "size": size,
                "sizeLabel": _size_label(size),
                "maxChars": _int_setting(data, "maxChars", DEFAULT_MAX_CHARS, 0, CHUNK_MAX),
                "sampleRate": _int_setting(data, "sampleRate", DEFAULT_SAMPLE_RATE, 8000, 96000),
                "note": str(data.get("note") or ""),
                "manifest": str(manifest_path) if manifest_path else "",
            }
        )
    for candidate in _scan_adapter_candidates(root):
        candidate_id = str(candidate.get("id") or "")
        suffix = 2
        base_id = candidate_id
        while candidate_id in used_ids:
            candidate_id = f"{base_id}_{suffix}"
            suffix += 1
        candidate["id"] = candidate_id
        used_ids.add(candidate_id)
        candidates.append(candidate)

    if not candidates:
        detail = "；".join(rejected[:3]) or "没有可导入的模型"
        raise ModelImportError("没有找到兼容的语音模型：" + detail)
    return candidates


def inspect_gguf_stream(stream, source: str = "<stream>") -> dict:
    """Inspect a GGUF from an open binary stream.

    ``source`` is only used for the returned name/path fields and error
    reporting, so a ``zip`` member name works as well as a file path.
    """

    meta = _read_gguf_meta(stream)
    ok, detail = _gguf_compat_from_meta(meta)
    if not ok:
        raise ModelImportError(detail)
    try:
        max_chars = int(meta.get("audiocpp.model_spec.max_chars") or 0)
    except (TypeError, ValueError):
        max_chars = 0
    try:
        sample_rate = int(meta.get("audiocpp.model_spec.sample_rate") or DEFAULT_SAMPLE_RATE)
    except (TypeError, ValueError):
        sample_rate = DEFAULT_SAMPLE_RATE
    if max_chars > 0:
        max_chars = max(CHUNK_MIN, min(CHUNK_MAX, max_chars))
    sample_rate = max(8000, min(96000, sample_rate))
    stem = Path(str(source)).stem or "model"
    return {
        "key": str(source),
        "name": stem,
        "id": _slug(stem),
        "adapter": "breeze",
        "backend": MODEL_BACKEND,
        "family": MODEL_FAMILY,
        "path": str(source),
        "maxChars": max_chars,
        "sampleRate": sample_rate,
        "note": "直接从 GGUF 导入；需要 Breeze AudioCPP 运行时",
    }


def inspect_gguf_file(path: str | Path) -> dict:
    """Inspect a single GGUF and return the Breeze import candidate."""

    target = Path(path).expanduser()
    if not target.is_file():
        raise ModelImportError(f"找不到 GGUF 文件: {target}")
    if target.suffix.lower() != ".gguf":
        raise ModelImportError("请选择一个 .gguf 模型文件")
    resolved = str(target.resolve())
    with target.open("rb") as stream:
        info = inspect_gguf_stream(stream, resolved)
    info["sizeLabel"] = f"{target.stat().st_size / (1024 * 1024):.1f} MB"
    return info


def import_gguf_file(path: str | Path, server_path: str = "") -> dict:
    """Register one GGUF after its environment is installed."""

    candidate = inspect_gguf_file(path)
    extras = _extra_rows()
    known_ids = {_builtin_model()["id"], *(row["id"] for row in extras)}
    known_paths = {str(Path(row["path"]).resolve()).lower() for row in extras}
    target = Path(candidate["path"]).resolve()
    if str(target).lower() in known_paths:
        raise ModelImportError(f"该模型已导入: {candidate['name']}")
    model_id = _slug(str(candidate["id"]))
    suffix = 2
    base_id = model_id
    while model_id in known_ids:
        model_id = f"{base_id}_{suffix}"
        suffix += 1
    row = {
        "id": model_id,
        "name": str(candidate.get("name") or model_id),
        "backend": MODEL_BACKEND,
        "family": MODEL_FAMILY,
        "adapter": "breeze",
        "capabilities": _capabilities("breeze"),
        "python": "",
        "config": "",
        "serverPath": str(server_path or ""),
        "default": False,
        "builtin": False,
        "imported": True,
        "available": target.is_file(),
        "path": str(target),
        "maxChars": int(candidate.get("maxChars") or DEFAULT_MAX_CHARS),
        "sampleRate": int(candidate.get("sampleRate") or DEFAULT_SAMPLE_RATE),
        "note": str(candidate.get("note") or ""),
        "source": "gguf",
        "importedAt": datetime.now(timezone.utc).isoformat(),
    }
    extras.append(row)
    _write_extra_rows(extras)
    return row


def import_models(
    folder: str | Path,
    selected_keys: list[str] | None = None,
    server_path: str = "",
) -> list[dict]:
    candidates = scan_model_folder(folder)
    if selected_keys is None:
        if len(candidates) > 1:
            raise ModelSelectionRequired(candidates)
        selected = candidates
    else:
        wanted = {str(key) for key in selected_keys}
        selected = [item for item in candidates if item["key"] in wanted]
        if not selected:
            raise ModelImportError("请选择至少一个模型候选")

    extras = _extra_rows()
    known_ids = {_builtin_model()["id"], *(row["id"] for row in extras)}
    known_paths = {str(Path(row["path"]).resolve()).lower() for row in extras}
    imported: list[dict] = []
    for candidate in selected:
        adapter = str(candidate.get("adapter") or "breeze").strip().lower()
        path = Path(candidate["path"]).resolve()
        if adapter not in MODEL_ADAPTERS:
            raise ModelImportError(f"暂不支持适配器: {adapter}")
        if adapter == "breeze":
            if not path.is_file():
                raise ModelImportError(f"模型文件不存在: {path}")
            if candidate.get("backend") != MODEL_BACKEND:
                raise ModelImportError(
                    "Breeze 适配器只接受 AudioCPP / Breeze GGUF（backend=breeze）"
                )
        elif not path.is_dir():
            raise ModelImportError(f"IndexTTS2 模型目录不存在: {path}")
        if str(path).lower() in known_paths:
            raise ModelImportError(f"该模型已导入: {candidate['name']}")
        model_id = _slug(str(candidate["id"]))
        suffix = 2
        base_id = model_id
        while model_id in known_ids:
            model_id = f"{base_id}_{suffix}"
            suffix += 1
        row = {
            "id": model_id,
            "name": str(candidate.get("name") or model_id),
            "backend": adapter,
            "family": str(candidate.get("family") or adapter),
            "adapter": adapter,
            "capabilities": _capabilities(adapter),
            "python": str(candidate.get("python") or ""),
            "config": str(candidate.get("config") or ""),
            "serverPath": str(candidate.get("serverPath") or server_path or ""),
            "default": False,
            "builtin": False,
            "imported": True,
            "available": _available(adapter, path),
            "path": str(path),
            "maxChars": int(candidate.get("maxChars") or DEFAULT_MAX_CHARS),
            "sampleRate": int(candidate.get("sampleRate") or DEFAULT_SAMPLE_RATE),
            "note": str(candidate.get("note") or ""),
            "source": "folder",
            "importedAt": datetime.now(timezone.utc).isoformat(),
        }
        extras.append(row)
        imported.append(row)
        known_ids.add(model_id)
        known_paths.add(str(path).lower())

    _write_extra_rows(extras)
    return imported


def delete_model(model_id: str) -> dict:
    wanted = str(model_id or "").strip()
    if not wanted:
        raise ModelDeleteError("缺少要删除的模型 id")
    if wanted == BREEZE_MODEL_ID:
        raise ModelDeleteError("默认模型不能删除")
    extras = _extra_rows()
    row = next((item for item in extras if item["id"] == wanted), None)
    if row is None:
        raise ModelDeleteError("模型不存在或已删除")
    _write_extra_rows([item for item in extras if item["id"] != wanted])
    return row
