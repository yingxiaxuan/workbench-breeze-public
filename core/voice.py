"""Voice manifests, validation, and imports for the dubbing workbench.

A voice is a reference WAV plus the transcript of that WAV and an optional
base delivery instruction.  The app keeps every voice in its own directory:

    data/voices/<voice_id>/voice.json
    data/voices/<voice_id>/ref.wav

The workbench ships exactly one neutral voice (``默认音色``) in
``assets/voices/default``; it is copied into the library on first launch so a
fresh clone always starts with a usable reference.  The importer accepts the
app's native format, generic ``meta.json`` folders, and the ``音色卡.json``
cards.  It deliberately does not import a bare WAV: without its transcript
Breeze cannot clone reliably.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import tempfile
import wave
import zipfile
from datetime import datetime, timezone
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_VOICE_ID = "default"
DEFAULT_VOICE_NAME = "默认音色"
BUNDLED_VOICE_DIR = APP_ROOT / "assets" / "voices" / DEFAULT_VOICE_ID
VOICE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MANIFEST_NAMES = ("voice.json", "meta.json", "音色卡.json")
_ZIP_LIMIT_BYTES = 80 * 1024 * 1024


class VoiceImportError(ValueError):
    """A user-facing import problem."""


class VoiceDeleteError(ValueError):
    """A user-facing delete problem."""


def ensure_default_voice(voices_root: str | Path) -> dict:
    """Copy the bundled neutral voice into the app's voice library.

    Idempotent: an existing ``voice.json`` is never overwritten, so user edits
    survive restarts.  The bundled files are only read, never modified.
    """

    root = Path(voices_root)
    target = root / DEFAULT_VOICE_ID
    manifest_path = target / "voice.json"

    if manifest_path.exists():
        return load_voice(root, DEFAULT_VOICE_ID)

    source = BUNDLED_VOICE_DIR
    source_ref = source / "ref.wav"
    if not source_ref.exists():
        raise FileNotFoundError(
            f"安装包缺少默认音色参考音频: {source_ref}。"
            "请重新安装或手动导入一个音色。"
        )

    target.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source_ref, target / "ref.wav")

    voice = {
        "id": DEFAULT_VOICE_ID,
        "name": DEFAULT_VOICE_NAME,
        "description": "自然、清晰的中文女声，语气平和，吐字清楚，语速自然",
        "ref": "ref.wav",
        "refText": "今天好累啊，但是一想到你回来，我就觉得什么都值得了。",
        "promptLang": "zh",
        "baseInstruct": "自然、清晰的中文女声，语气平和，吐字清楚，语速自然",
        "source": "bundled",
        "importedAt": datetime.now(timezone.utc).isoformat(),
    }
    _write_manifest(manifest_path, voice)
    return load_voice(root, DEFAULT_VOICE_ID)


def list_voices(voices_root: str | Path) -> list[dict]:
    """Return valid voices, newest first except the built-in default first."""

    root = Path(voices_root)
    if not root.exists():
        return []
    voices: list[dict] = []
    for entry in root.iterdir():
        if not entry.is_dir() or not (entry / "voice.json").exists():
            continue
        try:
            voices.append(load_voice(root, entry.name))
        except (OSError, ValueError, json.JSONDecodeError):
            continue
    voices.sort(
        key=lambda voice: (
            voice.get("id") != DEFAULT_VOICE_ID,
            voice.get("name", ""),
        )
    )
    return voices


def load_voice(voices_root: str | Path, voice_id: str = DEFAULT_VOICE_ID) -> dict:
    root = Path(voices_root)
    if not VOICE_ID_RE.fullmatch(voice_id or ""):
        raise ValueError(f"音色 id 不合法: {voice_id!r}")
    voice_dir = (root / voice_id).resolve()
    root_resolved = root.resolve()
    if voice_dir.parent != root_resolved:
        raise ValueError(f"音色路径越界: {voice_id!r}")
    manifest_path = voice_dir / "voice.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"音色 {voice_id} 尚未导入")
    voice = json.loads(manifest_path.read_text(encoding="utf-8"))
    ref_name = str(voice.get("ref") or "ref.wav")
    ref = (voice_dir / ref_name).resolve()
    if voice_dir not in ref.parents:
        raise ValueError("音色参考音频路径不合法")
    if not ref.exists():
        raise FileNotFoundError(f"音色 {voice_id} 的参考音频不存在: {ref}")
    voice["_refPath"] = str(ref)
    return voice


def compose_instruct(voice: dict, emotion: str) -> str:
    """The user's emotion wins; the voice's base prompt is the fallback."""

    cleaned = (emotion or "").strip()
    if cleaned:
        return cleaned
    return (voice.get("baseInstruct") or "").strip()


def delete_voice(voices_root: str | Path, voice_id: str) -> dict:
    """Permanently remove one imported/designed voice from the library.

    The built-in default is protected so the workbench always has a usable
    fallback.  Only the voice's own directory is removed; nothing outside the
    voice root is ever touched.
    """

    root = Path(voices_root)
    if not VOICE_ID_RE.fullmatch(voice_id or ""):
        raise VoiceDeleteError(f"音色 id 不合法: {voice_id!r}")
    if voice_id == DEFAULT_VOICE_ID:
        raise VoiceDeleteError("默认音色不能删除，请先切换并保留一个可用音色")
    voice_dir = (root / voice_id).resolve()
    if voice_dir.parent != root.resolve():
        raise VoiceDeleteError("音色路径越界")
    if not voice_dir.exists():
        raise FileNotFoundError(f"音色 {voice_id} 不存在")
    if not (voice_dir / "voice.json").exists():
        raise VoiceDeleteError(f"{voice_id} 不是可删除的音色目录")
    shutil.rmtree(voice_dir)
    return {"id": voice_id}


def import_voice(
    source_path: str | Path,
    voices_root: str | Path,
    preferred_id: str | None = None,
) -> dict:
    """Import a voice from a folder, a JSON manifest, or a ``.zip`` pack."""

    source = Path(source_path).expanduser()
    root = Path(voices_root)
    root.mkdir(parents=True, exist_ok=True)
    if not source.exists():
        raise VoiceImportError(f"找不到要导入的路径: {source}")

    temp_dir: tempfile.TemporaryDirectory | None = None
    try:
        if source.is_dir():
            manifest = _find_manifest(source)
            if manifest is None:
                raise VoiceImportError(
                    "文件夹里没有 voice.json、meta.json 或 音色卡.json。"
                )
            base = manifest.parent
        elif source.suffix.lower() == ".zip":
            temp_dir = tempfile.TemporaryDirectory(prefix="breeze-voice-")
            base = Path(temp_dir.name)
            _extract_zip(source, base)
            manifest = _find_manifest(base, recursive=True)
            if manifest is None:
                raise VoiceImportError(
                    "压缩包里没有 voice.json、meta.json 或 音色卡.json。"
                )
            base = manifest.parent
        elif source.suffix.lower() == ".json":
            manifest = source
            base = source.parent
        else:
            raise VoiceImportError(
                "只支持文件夹、.json 音色卡或 .zip 音色包；"
                "单独一个 WAV 缺少参考文本，不能直接导入。"
            )

        data = _read_manifest(manifest)
        ref = _resolve_ref(manifest, data)
        _validate_ref_wav(ref)
        ref_text = _first_text(data, "refText", "reference_text", "prompt_text")
        if not ref_text:
            raise VoiceImportError(
                "音色清单缺少参考文本（refText / reference_text / prompt_text）。"
            )
        name = _first_text(data, "name", "role", "title") or "未命名音色"
        voice_id = _choose_id(root, preferred_id or data.get("id") or name)

        target = root / voice_id
        target.mkdir(parents=True, exist_ok=False)
        shutil.copy2(ref, target / "ref.wav")
        voice = {
            "id": voice_id,
            "name": name,
            "description": _first_text(data, "description", "desc", "notes"),
            "ref": "ref.wav",
            "refText": ref_text,
            "promptLang": _first_text(data, "promptLang", "prompt_lang") or "zh",
            "baseInstruct": _first_text(
                data, "baseInstruct", "instruct", "design_instruction"
            ),
            "source": "import",
            "sourcePath": str(manifest.resolve()),
            "importedAt": datetime.now(timezone.utc).isoformat(),
        }
        _write_manifest(target / "voice.json", voice)
        return load_voice(root, voice_id)
    finally:
        if temp_dir is not None:
            temp_dir.cleanup()


def save_design_voice(
    voices_root: str | Path,
    audio_path: str | Path,
    ref_text: str,
    name: str,
    description: str,
    design: dict,
    note: str = "",
) -> dict:
    """Freeze one designed candidate into a normal, reusable reference voice.

    The generated clip becomes ``ref.wav`` and its transcript becomes
    ``refText``.  The description becomes ``baseInstruct``; together they are
    the same anchor Breeze uses for every later dubbing line.
    """

    root = Path(voices_root)
    root.mkdir(parents=True, exist_ok=True)
    ref = Path(audio_path)
    _validate_ref_wav(ref)

    clean_name = (name or "").strip()
    if not clean_name:
        raise VoiceImportError("请给这个音色起一个名字")
    if len(clean_name) > 40:
        raise VoiceImportError("音色名最多 40 字")
    clean_text = (ref_text or "").strip()
    if not clean_text:
        raise VoiceImportError("试听台词为空，无法作为参考文本")
    clean_description = (description or "").strip()
    if not clean_description:
        raise VoiceImportError("音色描述为空")

    voice_id = _choose_id(root, clean_name)
    target = root / voice_id
    target.mkdir(parents=True, exist_ok=False)
    shutil.copy2(ref, target / "ref.wav")
    now = datetime.now(timezone.utc).isoformat()
    voice = {
        "id": voice_id,
        "name": clean_name,
        "description": clean_description,
        "ref": "ref.wav",
        "refText": clean_text,
        "promptLang": "zh",
        "baseInstruct": clean_description,
        "source": "design",
        "sourcePath": str(ref.resolve()),
        "importedAt": now,
        "design": {
            "prompt": clean_description,
            "seed": int(design.get("seed", 0)),
            "modelId": design.get("modelId", ""),
            "modelName": design.get("modelName", ""),
            "guidanceScale": float(design.get("guidanceScale", 4.0)),
            "createdAt": design.get("createdAt", now),
        },
    }
    if (note or "").strip():
        voice["note"] = note.strip()[:200]
    _write_manifest(target / "voice.json", voice)
    return load_voice(root, voice_id)


def voice_pack_bytes(voices_root: str | Path, voice_id: str) -> tuple[str, bytes]:
    """Build a re-importable ZIP (voice.json + ref.wav) in memory."""

    voice = load_voice(voices_root, voice_id)
    manifest = {
        key: value for key, value in voice.items() if not key.startswith("_")
    }
    manifest["ref"] = "ref.wav"
    manifest["source"] = "design-pack"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "voice.json",
            json.dumps(manifest, ensure_ascii=False, indent=2),
        )
        archive.write(voice["_refPath"], "ref.wav")
    safe_name = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", voice.get("name", voice_id))
    return f"{safe_name.strip('_') or voice_id}.zip", buffer.getvalue()


# --------------------------------------------------------------------- internals


def _find_manifest(base: Path, recursive: bool = False) -> Path | None:
    direct = [base / name for name in MANIFEST_NAMES]
    direct += [base / "音色" / name for name in MANIFEST_NAMES]
    for candidate in direct:
        if candidate.is_file():
            return candidate
    if recursive or True:
        for pattern in ("*/voice.json", "*/meta.json", "*/音色卡.json"):
            matches = sorted(base.glob(pattern))
            if matches:
                return matches[0]
    return None


def _read_manifest(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise VoiceImportError(f"音色清单不是合法 JSON: {path.name}") from exc
    if not isinstance(data, dict):
        raise VoiceImportError("音色清单必须是一个 JSON 对象")
    return data


def _resolve_ref(manifest: Path, data: dict) -> Path:
    raw = data.get("voice_ref") or data.get("ref") or "ref.wav"
    ref = Path(str(raw))
    if not ref.is_absolute():
        ref = manifest.parent / ref
    if not ref.exists():
        fallback = manifest.parent / Path(str(raw)).name
        if fallback.exists():
            ref = fallback
    if not ref.exists():
        raise VoiceImportError(f"清单引用的参考音频不存在: {raw}")
    return ref


def _validate_ref_wav(path: Path) -> None:
    if path.suffix.lower() != ".wav":
        raise VoiceImportError("参考音频必须是 WAV 文件")
    try:
        with wave.open(str(path), "rb") as audio:
            channels = audio.getnchannels()
            sampwidth = audio.getsampwidth()
            framerate = audio.getframerate()
            frames = audio.getnframes()
    except (wave.Error, EOFError, OSError) as exc:
        raise VoiceImportError(f"无法读取参考音频: {exc}") from exc
    if channels != 1 or sampwidth != 2 or framerate != 24000:
        raise VoiceImportError(
            "参考音频要求 24 kHz、单声道、16-bit PCM WAV；"
            f"当前是 {framerate} Hz / {channels} 声道 / {sampwidth * 8}-bit。"
        )
    duration = frames / framerate if framerate else 0
    if duration < 1 or duration > 60:
        raise VoiceImportError(
            f"参考音频时长建议 3–30 秒，当前 {duration:.1f} 秒，超出 1–60 秒范围。"
        )


def _first_text(data: dict, *keys: str) -> str:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _choose_id(root: Path, seed: str) -> str:
    raw = str(seed or "").strip().lower()
    raw = re.sub(r"[^a-z0-9_-]+", "_", raw).strip("_-")
    if not raw or not VOICE_ID_RE.fullmatch(raw):
        digest = hashlib.sha1(str(seed).encode("utf-8")).hexdigest()[:10]
        raw = f"voice_{digest}"
    base = raw[:56].strip("_-") or "voice"
    candidate = base
    index = 2
    while (root / candidate).exists():
        candidate = f"{base}_{index}"
        index += 1
    return candidate


def _extract_zip(source: Path, target: Path) -> None:
    try:
        with zipfile.ZipFile(source) as archive:
            total = 0
            for info in archive.infolist():
                name = info.filename
                parts = Path(name).parts
                if info.is_dir():
                    continue
                if name.startswith(("/", "\\")) or ".." in parts:
                    raise VoiceImportError("压缩包包含不安全的路径")
                total += info.file_size
                if total > _ZIP_LIMIT_BYTES:
                    raise VoiceImportError("压缩包解压后超过 80 MB")
                archive.extract(info, target)
    except zipfile.BadZipFile as exc:
        raise VoiceImportError("不是有效的 .zip 压缩包") from exc


def _write_manifest(path: Path, voice: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(voice, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)
