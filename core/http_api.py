"""Local HTTP API + static files for the pywebview shell."""

from __future__ import annotations

import json
import logging
import mimetypes
import re
import shutil
import threading
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from core.breeze import BreezeError
from core.designs import DesignError, DesignStore
from core.adapters import AdapterError
from core.engine import EngineError
from core.environments import EnvironmentError, EnvironmentManager
from core.models import (
    ModelDeleteError,
    ModelImportError,
    ModelSelectionRequired,
    ModelUnavailable,
    default_model,
    delete_model,
    get_model,
    import_gguf_file,
    import_models,
    inspect_gguf_file,
    list_models,
    scan_model_folder,
)
from core.limits import LimitStore
from core.seed_favorites import SeedFavorites
from core.service import GenerationCancelled
from core.setup import SetupError, SetupManager
from core.settings import (
    DATA_DIR,
    DEFAULT_DESIGN_TEXT,
    DESIGN_COUNT,
    DESIGN_GUIDANCE,
    GAP_MS_MAX,
    GAP_MS_MIN,
    GUIDANCE_MAX,
    GUIDANCE_MIN,
    MAX_DESIGN_DESCRIPTION,
    MAX_EMOTION_CHARS,
    MAX_RECENT,
    MAX_SEED,
    MAX_TEXT_CHARS,
    MIN_DESIGN_TEXT,
    TEMPERATURE_MAX,
    TEMPERATURE_MIN,
    TOP_K_MAX,
    TOP_K_MIN,
)
from core.voice import (
    DEFAULT_VOICE_ID,
    VoiceDeleteError,
    VoiceImportError,
    delete_voice,
    import_voice,
    list_voices,
    load_voice,
    save_design_voice,
    voice_pack_bytes,
)

LOG = logging.getLogger("breeze.api")


def _free_bytes(path) -> int:
    """Free space for the setup status, without raising on missing folders."""

    raw = str(path or "").strip()
    if not raw:
        return 0
    current = Path(raw)
    while not current.exists() and current != current.parent:
        current = current.parent
    try:
        return int(shutil.disk_usage(str(current)).free)
    except OSError:
        return 0


_TAKE_AUDIO_RE = re.compile(r"^/api/audio/([A-Za-z0-9_-]{1,80})\.wav$")
_TAKE_SAVE_RE = re.compile(r"^/api/takes/([A-Za-z0-9_-]{1,80})/save$")
_ENV_INSTALL_RE = re.compile(r"^/api/environments/([A-Za-z0-9_-]{1,64})/install$")
_ENV_JOB_RE = re.compile(r"^/api/environments/jobs/([a-f0-9]{32})$")
_SETUP_JOB_RE = re.compile(r"^/api/setup/jobs/([a-f0-9]{32})$")
_VOICE_PACK_RE = re.compile(r"^/api/voices/([A-Za-z0-9_-]{1,64})/pack\.zip$")
_DESIGN_AUDIO_RE = re.compile(
    r"^/api/designs/([a-f0-9]{12})/([1-4])\.wav$"
)
_VOICE_REF_RE = re.compile(r"^/api/voices/([A-Za-z0-9_-]{1,64})/ref\.wav$")


class AppContext:
    def __init__(
        self,
        voice: dict,
        engine,
        service,
        store,
        web_dir: Path,
        voices_root: Path | None = None,
        seed_favorites: SeedFavorites | None = None,
        design_store: DesignStore | None = None,
        design_service=None,
        environments: EnvironmentManager | None = None,
        limit_store: LimitStore | None = None,
        setup: SetupManager | None = None,
        adapters=None,
    ) -> None:
        self.voice = voice
        self.engine = engine
        self.service = service
        self.store = store
        self.web_dir = web_dir
        self.voices_root = voices_root
        self.environments = environments or EnvironmentManager()
        self.limit_store = limit_store or LimitStore(DATA_DIR / "detection_limits.json")
        self.setup = setup or SetupManager(environments=self.environments)
        self.adapters = adapters
        self.seed_favorites = seed_favorites or SeedFavorites(
            DATA_DIR / "seed_favorites.json"
        )
        self.design_store = design_store
        self.design_service = design_service
        self.generate_lock = threading.Lock()
        self.generation_id = ""
        self.generation_event: threading.Event | None = None
        self.generation_kind = ""


class ApiServer:
    def __init__(self, context: AppContext, host: str = "127.0.0.1") -> None:
        self.context = context
        self.host = host
        self.httpd: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None

    def start(self) -> int:
        handler = _make_handler(self.context)
        self.httpd = ThreadingHTTPServer((self.host, 0), handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(
            target=self.httpd.serve_forever,
            name="breeze-http",
            daemon=True,
        )
        self.thread.start()
        return self.httpd.server_address[1]

    def stop(self) -> None:
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()


def _make_handler(context: AppContext):
    class Handler(BaseHTTPRequestHandler):
        server_version = "BreezeWorkbench/0.2.2"

        def log_message(self, format, *args):  # noqa: A002
            LOG.info("%s - %s", self.address_string(), format % args)

        # ------------------------------------------------------------- routing

        def do_GET(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            try:
                if path == "/api/status":
                    self._json(self._status())
                elif path == "/api/setup/status":
                    self._json(self._setup_status())
                elif _SETUP_JOB_RE.match(path):
                    job_id = _SETUP_JOB_RE.match(path).group(1)
                    try:
                        job = context.setup.job(job_id)
                    except SetupError as exc:
                        self._error(HTTPStatus.NOT_FOUND, str(exc))
                    else:
                        self._json({"ok": True, "job": job})
                elif path == "/api/takes":
                    takes = context.store.list(MAX_RECENT)
                    for take in takes:
                        take["audioUrl"] = f"/api/audio/{take['id']}.wav"
                    self._json({"ok": True, "takes": takes})
                elif path == "/api/library":
                    recent = context.store.recent(MAX_RECENT)
                    saved = context.store.saved()
                    for take in [*recent, *saved]:
                        take["audioUrl"] = f"/api/audio/{take['id']}.wav"
                    self._json(
                        {
                            "ok": True,
                            "recent": recent,
                            "saved": saved,
                            "limits": {"recent": MAX_RECENT},
                        }
                    )
                elif path == "/api/voices":
                    self._json(self._voices())
                elif path == "/api/design/meta":
                    self._json(self._design_meta())
                elif path == "/api/models":
                    self._json(self._models())
                elif path == "/api/limits":
                    self._json(
                        {
                            "ok": True,
                            **context.limit_store.list_for_current_device(),
                        }
                    )
                elif path == "/api/environments":
                    self._json({"ok": True, "environments": context.environments.list()})
                elif _ENV_JOB_RE.match(path):
                    job_id = _ENV_JOB_RE.match(path).group(1)
                    self._json({"ok": True, "job": context.environments.job(job_id)})
                elif path == "/api/seed-favorites":
                    self._json(
                        {"ok": True, "favorites": context.seed_favorites.list()}
                    )
                elif _VOICE_REF_RE.match(path):
                    voice_id = _VOICE_REF_RE.match(path).group(1)
                    voice = load_voice(context.voices_root, voice_id)
                    self._audio(Path(voice["_refPath"]))
                elif _VOICE_PACK_RE.match(path):
                    voice_id = _VOICE_PACK_RE.match(path).group(1)
                    filename, payload = voice_pack_bytes(
                        context.voices_root, voice_id
                    )
                    self._download(filename, payload, "application/zip")
                elif _DESIGN_AUDIO_RE.match(path):
                    match = _DESIGN_AUDIO_RE.match(path)
                    if context.design_store is None:
                        raise DesignError("音色工坊未配置")
                    self._audio(
                        context.design_store.candidate_path(
                            match.group(1), int(match.group(2))
                        )
                    )
                elif path == "/api/health":
                    self._json({"ok": True})
                elif _TAKE_AUDIO_RE.match(path):
                    take_id = _TAKE_AUDIO_RE.match(path).group(1)
                    self._audio(context.store.audio_path(take_id))
                else:
                    self._static(path)
            except (FileNotFoundError, DesignError):
                self._error(HTTPStatus.NOT_FOUND, "文件不存在")
            except Exception as exc:  # noqa: BLE001
                LOG.exception("GET %s failed", path)
                self._error(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc))

        def do_POST(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            try:
                if path == "/api/generate":
                    self._generate()
                elif path == "/api/generate/cancel":
                    self._cancel_generation()
                elif path == "/api/detect-limit":
                    self._detect_limit()
                elif path == "/api/design/generate":
                    self._design_generate()
                elif path == "/api/design/save":
                    self._design_save()
                elif path == "/api/design/cancel":
                    self._cancel_generation()
                elif path == "/api/models/scan":
                    self._scan_models()
                elif path == "/api/setup/scan":
                    self._setup_scan()
                elif path == "/api/setup/models/install":
                    self._setup_install_model()
                elif path == "/api/setup/environments/install":
                    self._setup_install_environment()
                elif path == "/api/setup/reminder":
                    self._setup_reminder()
                elif path == "/api/setup/complete":
                    self._setup_complete()
                elif path == "/api/models/inspect-gguf":
                    self._inspect_gguf()
                elif path == "/api/models/import-gguf":
                    self._import_gguf()
                elif _ENV_INSTALL_RE.match(path):
                    pack_id = _ENV_INSTALL_RE.match(path).group(1)
                    job_id = context.environments.install_async(pack_id)
                    self._json({"ok": True, "jobId": job_id, "job": context.environments.job(job_id)})
                elif path == "/api/models/import":
                    self._import_models()
                elif path == "/api/models/delete":
                    self._delete_model()
                elif path == "/api/voices/import":
                    self._import_voice()
                elif path == "/api/voices/delete":
                    self._delete_voice()
                elif path == "/api/seed-favorites":
                    self._save_seed_favorite()
                elif path == "/api/seed-favorites/remove":
                    self._remove_seed_favorite()
                elif path == "/api/engine/retry":
                    context.engine.retry_async()
                    self._json({"ok": True, "engine": context.engine.status()})
                elif _TAKE_SAVE_RE.match(path):
                    take_id = _TAKE_SAVE_RE.match(path).group(1)
                    body = self._body()
                    saved = bool(body.get("saved", True))
                    take = context.store.set_saved(take_id, saved)
                    removed = context.store.prune_recent()
                    take["audioUrl"] = f"/api/audio/{take['id']}.wav"
                    self._json(
                        {
                            "ok": True,
                            "take": take,
                            "removed": removed,
                            "deleted": take_id in removed,
                        }
                    )
                else:
                    self._error(HTTPStatus.NOT_FOUND, "接口不存在")
            except GenerationCancelled as exc:
                self._error(HTTPStatus.CONFLICT, str(exc))
            except ModelSelectionRequired as exc:
                self._json(
                    {
                        "ok": False,
                        "error": str(exc),
                        "selectionRequired": True,
                        "candidates": exc.candidates,
                    },
                    HTTPStatus.CONFLICT,
                )
            except (ValueError, KeyError, DesignError, SetupError) as exc:
                self._error(HTTPStatus.BAD_REQUEST, str(exc))
            except FileNotFoundError as exc:
                self._error(HTTPStatus.NOT_FOUND, str(exc))
            except (BreezeError, EngineError, AdapterError, EnvironmentError) as exc:
                self._error(HTTPStatus.SERVICE_UNAVAILABLE, str(exc))
            except Exception as exc:  # noqa: BLE001
                LOG.exception("POST %s failed", path)
                self._error(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc))

        # -------------------------------------------------------------- actions

        def _status(self) -> dict:
            return {
                "ok": True,
                "engine": context.engine.status(),
                "voice": {
                    "id": context.voice.get("id"),
                    "name": context.voice.get("name"),
                    "baseInstruct": context.voice.get("baseInstruct", ""),
                },
                "voices": self._voice_list(),
                "limits": {
                    "maxTextChars": MAX_TEXT_CHARS,
                    "maxEmotionChars": MAX_EMOTION_CHARS,
                    "autoChunkDefault": False,
                },
            }

        # ---------------------------------------------------------------- setup

        def _setup_status(self) -> dict:
            """Return first-run status, degrading instead of failing the request.

            ``SetupManager.status()`` raises ``EnvironmentError`` when
            ``environments/manifest.json`` is corrupt.  The wizard is exactly
            the place a user fixes that, so answer 200 with a status that keeps
            the model library usable and marks the environment library broken
            rather than returning an error the UI cannot render.
            """

            try:
                status = context.setup.status()
            except EnvironmentError as exc:
                LOG.exception("setup status degraded")
                models = list_models()
                prefs = getattr(context.setup, "prefs", None)

                def preference(name: str, default):
                    reader = getattr(prefs, name, None) if prefs is not None else None
                    if not callable(reader):
                        return default
                    try:
                        return reader()
                    except (OSError, ValueError):
                        return default

                def folder(name: str) -> str:
                    value = getattr(context.setup, name, "")
                    return str(value) if value else ""

                model_library = folder("model_library")
                return {
                    "ok": True,
                    "degraded": True,
                    "error": str(exc),
                    "setupRequired": True,
                    "modelReady": any(bool(model.get("available")) for model in models),
                    "environmentReady": False,
                    "models": models,
                    "modelCandidates": [],
                    "environmentPacks": [],
                    "environmentBundles": [],
                    "prompt": bool(preference("should_prompt", True)),
                    "reminder": preference("reminder", "always"),
                    "selectedModelId": preference("selected_model_id", ""),
                    "completed": preference("completed", False),
                    "paths": {
                        "data": folder("data_dir"),
                        "modelLibrary": model_library,
                        "modelScan": model_library,
                        "environmentPacks": str(
                            getattr(context.environments, "packs_dir", "")
                        ),
                        "environmentScan": str(
                            getattr(context.environments, "packs_dir", "")
                        ),
                        "environmentInstall": str(
                            getattr(context.environments, "install_root", "")
                        ),
                        "freeBytes": _free_bytes(model_library),
                    },
                }
            return {"ok": True, **status}

        def _setup_scan(self) -> None:
            body = self._body()
            model_folder = body.get("modelFolder")
            environment_folder = body.get("environmentFolder")
            for value, label in (
                (model_folder, "modelFolder"),
                (environment_folder, "environmentFolder"),
            ):
                if value is not None and not isinstance(value, str):
                    raise ValueError(f"{label} 必须是字符串")
            self._json(
                {
                    "ok": True,
                    **context.setup.scan(
                        model_folder=model_folder,
                        environment_folder=environment_folder,
                        reset=bool(body.get("reset")),
                    ),
                }
            )

        def _setup_install_model(self) -> None:
            body = self._body()
            candidate_id = body.get("candidateId")
            if not isinstance(candidate_id, str) or not candidate_id.strip():
                raise ValueError("缺少 candidateId")
            job_id = context.setup.install_model(candidate_id.strip())
            self._json(
                {
                    "ok": True,
                    "jobId": job_id,
                    "job": context.setup.job(job_id),
                }
            )

        def _setup_install_environment(self) -> None:
            body = self._body()
            bundle_id = body.get("bundleId")
            pack_id = body.get("packId")
            if not isinstance(bundle_id, str) or not bundle_id.strip():
                raise ValueError("缺少 bundleId")
            if not isinstance(pack_id, str) or not pack_id.strip():
                raise ValueError("缺少 packId")
            job_id = context.setup.install_environment(
                bundle_id.strip(), pack_id.strip()
            )
            self._json(
                {
                    "ok": True,
                    "jobId": job_id,
                    "job": context.setup.job(job_id),
                }
            )

        def _setup_reminder(self) -> None:
            body = self._body()
            mode = body.get("mode")
            if not isinstance(mode, str) or not mode:
                raise ValueError("缺少 mode")
            self._json({"ok": True, **context.setup.set_reminder(mode)})

        def _setup_complete(self) -> None:
            body = self._body()
            model_id = body.get("modelId")
            if not isinstance(model_id, str) or not model_id.strip():
                raise ValueError("缺少 modelId")
            result = context.setup.complete(model_id.strip())
            if context.adapters is not None:
                context.adapters.use_model_async(
                    self._model_with_environment(result["model"])
                )
            self._json({"ok": True, **result})

        def _voice_list(self) -> list[dict]:
            if context.voices_root is None:
                return [self._voice_summary(context.voice)]
            try:
                voices = list_voices(context.voices_root)
            except OSError:
                voices = []
            return [self._voice_summary(voice) for voice in voices]

        def _voice_summary(self, voice: dict) -> dict:
            voice_id = voice.get("id", "")
            return {
                "id": voice_id,
                "name": voice.get("name", ""),
                "description": voice.get("description", ""),
                "refText": voice.get("refText", ""),
                "baseInstruct": voice.get("baseInstruct", ""),
                "isDefault": voice_id == DEFAULT_VOICE_ID,
                "source": voice.get("source", ""),
                "note": voice.get("note", ""),
                "refUrl": f"/api/voices/{voice_id}/ref.wav" if voice_id else "",
                "packUrl": f"/api/voices/{voice_id}/pack.zip" if voice_id else "",
            }

        def _voices(self) -> dict:
            return {
                "ok": True,
                "voices": self._voice_list(),
                "default": DEFAULT_VOICE_ID,
            }

        def _models(self) -> dict:
            return {
                "ok": True,
                "models": list_models(),
                "default": default_model()["id"],
            }

        def _scan_models(self) -> None:
            body = self._body()
            raw_path = body.get("path", "")
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise ModelImportError("请选择模型文件夹")
            candidates = scan_model_folder(raw_path.strip())
            environment = None
            for item in candidates:
                adapter = str(item.get("adapter") or "breeze")
                candidate_environment = self._environment_for(adapter)
                item["environment"] = candidate_environment
                item["environmentRequired"] = bool(
                    candidate_environment and not candidate_environment.get("installed")
                )
                item["environmentMissing"] = candidate_environment is None
                if item["environmentRequired"] and environment is None:
                    environment = candidate_environment
            self._json(
                {
                    "ok": True,
                    "candidates": candidates,
                    "count": len(candidates),
                    "environment": environment,
                    "environmentRequired": bool(environment and not environment.get("installed")),
                }
            )

        def _environment_for(self, adapter: str) -> dict | None:
            pack = context.environments.find_for_adapter(adapter)
            if not pack:
                return None
            return context.environments.status(pack["id"])

        def _model_with_environment(self, model: dict) -> dict:
            environment = self._environment_for(str(model.get("adapter") or "breeze"))
            if environment and environment.get("installed") and environment.get("serverPath"):
                model = dict(model)
                model["serverPath"] = environment["serverPath"]
            return model

        def _inspect_gguf(self) -> None:
            body = self._body()
            raw_path = body.get("path", "")
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise ModelImportError("请选择 GGUF 文件")
            candidate = inspect_gguf_file(raw_path.strip())
            environment = self._environment_for(str(candidate.get("adapter") or "breeze"))
            self._json(
                {
                    "ok": True,
                    "candidate": candidate,
                    "environment": environment,
                    "environmentRequired": bool(environment and not environment.get("installed")),
                }
            )

        def _import_gguf(self) -> None:
            body = self._body()
            raw_path = body.get("path", "")
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise ModelImportError("请选择 GGUF 文件")
            candidate = inspect_gguf_file(raw_path.strip())
            environment = self._environment_for(str(candidate.get("adapter") or "breeze"))
            if environment is None:
                raise ModelImportError(
                    "没有找到该模型对应的运行环境，请先放入环境包并安装"
                )
            if not environment.get("installed"):
                self._json(
                    {
                        "ok": False,
                        "error": "这个模型需要先安装运行环境",
                        "environmentRequired": True,
                        "pack": environment,
                    },
                    HTTPStatus.CONFLICT,
                )
                return
            imported = import_gguf_file(
                candidate["path"], server_path=str(environment.get("serverPath") or "")
            )
            self._json(
                {
                    "ok": True,
                    "imported": imported,
                    "models": list_models(),
                }
            )

        def _import_models(self) -> None:
            body = self._body()
            raw_path = body.get("path", "")
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise ModelImportError("请选择模型文件夹")
            raw_keys = body.get("keys")
            if raw_keys is not None and not isinstance(raw_keys, list):
                raise ModelImportError("keys 必须是数组")
            keys = [str(key) for key in raw_keys] if raw_keys is not None else None
            candidates = scan_model_folder(raw_path.strip())
            selected = (
                candidates
                if keys is None
                else [item for item in candidates if item.get("key") in set(keys)]
            )
            if not selected:
                raise ModelImportError("请选择至少一个模型候选")
            server_path = ""
            for adapter in sorted({str(item.get("adapter") or "breeze") for item in selected}):
                environment = self._environment_for(adapter)
                if environment is None:
                    raise ModelImportError(
                        "没有找到该模型对应的运行环境，请先放入环境包并安装"
                    )
                if not environment.get("installed"):
                    self._json(
                        {
                            "ok": False,
                            "error": "这个模型需要先安装运行环境",
                            "environmentRequired": True,
                            "pack": environment,
                        },
                        HTTPStatus.CONFLICT,
                    )
                    return
                if adapter == "breeze":
                    server_path = str(environment.get("serverPath") or "")
            imported = import_models(raw_path.strip(), keys, server_path=server_path)
            self._json(
                {
                    "ok": True,
                    "imported": imported,
                    "models": list_models(),
                }
            )

        def _delete_model(self) -> None:
            body = self._body()
            model_id = body.get("id", "")
            if not isinstance(model_id, str) or not model_id.strip():
                raise ModelDeleteError("缺少要删除的模型 id")
            deleted = delete_model(model_id.strip())
            self._json(
                {
                    "ok": True,
                    "deleted": deleted,
                    "models": list_models(),
                }
            )

        def _design_meta(self) -> dict:
            return {
                "ok": True,
                "defaultText": DEFAULT_DESIGN_TEXT,
                "count": DESIGN_COUNT,
                "guidanceScale": DESIGN_GUIDANCE,
                "limits": {
                    "description": MAX_DESIGN_DESCRIPTION,
                    "textMin": MIN_DESIGN_TEXT,
                    "textMax": None,
                },
                "models": list_models(),
                "defaultModelId": default_model()["id"],
                "voices": self._voice_list(),
            }

        def _design_generate(self) -> None:
            if context.design_service is None:
                raise ValueError("音色工坊未配置")
            body = self._body()
            description = body.get("description", "")
            text = body.get("text", "")
            if not isinstance(description, str) or not isinstance(text, str):
                raise ValueError("description 与 text 必须是字符串")
            try:
                model = get_model(body.get("modelId") or None)
            except ModelUnavailable as exc:
                raise ValueError(str(exc)) from exc
            if not model.get("available"):
                raise ValueError(f"模型文件不存在: {model.get('path', '')}")
            if hasattr(context.engine, "use_model"):
                context.engine.use_model(self._model_with_environment(model))
            seed = self._optional_seed(body.get("seed"))
            guidance = self._optional_number(
                body, "guidanceScale", float, GUIDANCE_MIN, GUIDANCE_MAX,
                "guidanceScale",
            )
            temperature = self._optional_number(
                body, "temperature", float, TEMPERATURE_MIN, TEMPERATURE_MAX,
                "temperature",
            )
            top_k = self._optional_number(
                body, "topK", int, TOP_K_MIN, TOP_K_MAX, "topK"
            )
            raw_count = body.get("count", DESIGN_COUNT)
            if isinstance(raw_count, bool):
                raise ValueError("候选数量必须是 1–4")
            try:
                count = int(raw_count)
            except (TypeError, ValueError) as exc:
                raise ValueError("候选数量必须是 1–4") from exc
            if not 1 <= count <= 4:
                raise ValueError("候选数量必须是 1–4")

            generation_id = self._generation_id(body)
            if not context.generate_lock.acquire(blocking=False):
                self._error(HTTPStatus.CONFLICT, "正在生成，请稍等")
                return
            event = threading.Event()
            context.generation_id = generation_id
            context.generation_event = event
            context.generation_kind = "design"
            try:
                batch = context.design_service.generate(
                    description,
                    text,
                    seed=seed,
                    count=count,
                    guidance_scale=guidance if guidance is not None else DESIGN_GUIDANCE,
                    temperature=temperature if temperature is not None else 0.9,
                    top_k=top_k if top_k is not None else 50,
                    max_text=None,
                    model_id=model["id"],
                    model_name=model["name"],
                    cancel_check=event.is_set,
                )
            finally:
                context.generate_lock.release()
                if context.generation_id == generation_id:
                    context.generation_id = ""
                    context.generation_event = None
                    context.generation_kind = ""

            candidates = []
            for item in batch.get("candidates", []):
                candidates.append(
                    {
                        **item,
                        "audioUrl": (
                            f"/api/designs/{batch['batchId']}/{item['index']}.wav"
                        ),
                    }
                )
            self._json(
                {
                    "ok": True,
                    "batch": {
                        key: batch.get(key)
                        for key in (
                            "batchId",
                            "description",
                            "text",
                            "modelId",
                            "modelName",
                            "guidanceScale",
                            "createdAt",
                        )
                    },
                    "candidates": candidates,
                }
            )

        def _design_save(self) -> None:
            if context.design_store is None or context.voices_root is None:
                raise ValueError("音色工坊未配置")
            body = self._body()
            batch_id = body.get("batchId", "")
            if not isinstance(batch_id, str):
                raise ValueError("batchId 必须是字符串")
            try:
                index = int(body.get("index"))
            except (TypeError, ValueError) as exc:
                raise ValueError("候选编号不合法") from exc
            name = body.get("name", "")
            if not isinstance(name, str):
                raise ValueError("音色名必须是字符串")
            note = body.get("note", "")
            if not isinstance(note, str):
                raise ValueError("备注必须是字符串")
            batch = context.design_store.load(batch_id)
            candidate = next(
                (
                    item
                    for item in batch.get("candidates", [])
                    if item.get("index") == index
                ),
                None,
            )
            if candidate is None:
                raise ValueError("候选编号不存在")
            audio = context.design_store.candidate_path(batch_id, index)
            voice = save_design_voice(
                context.voices_root,
                audio,
                ref_text=batch["text"],
                name=name,
                description=batch["description"],
                design={
                    "seed": candidate.get("seed", 0),
                    "modelId": batch.get("modelId", ""),
                    "modelName": batch.get("modelName", ""),
                    "guidanceScale": batch.get("guidanceScale", 4.0),
                    "createdAt": batch.get("createdAt", ""),
                },
                note=note,
            )
            self._json(
                {
                    "ok": True,
                    "voice": self._voice_summary(voice),
                    "voices": self._voice_list(),
                }
            )

        def _save_seed_favorite(self) -> None:
            body = self._body()
            favorite = context.seed_favorites.upsert(
                body.get("seed"), body.get("note", "")
            )
            self._json(
                {
                    "ok": True,
                    "favorite": favorite,
                    "favorites": context.seed_favorites.list(),
                }
            )

        def _remove_seed_favorite(self) -> None:
            body = self._body()
            removed = context.seed_favorites.remove(body.get("seed"))
            self._json(
                {
                    "ok": True,
                    "removed": removed,
                    "favorites": context.seed_favorites.list(),
                }
            )

        def _import_voice(self) -> None:
            if context.voices_root is None:
                raise ValueError("音色目录未配置")
            body = self._body()
            raw_path = body.get("path", "")
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise VoiceImportError("请选择音色文件夹、音色卡 JSON 或音色包 ZIP")
            voice = import_voice(raw_path.strip(), context.voices_root)
            self._json(
                {
                    "ok": True,
                    "voice": self._voice_summary(voice),
                    "voices": self._voice_list(),
                }
            )

        def _delete_voice(self) -> None:
            if context.voices_root is None:
                raise ValueError("音色目录未配置")
            body = self._body()
            voice_id = body.get("id", "")
            if not isinstance(voice_id, str) or not voice_id.strip():
                raise VoiceDeleteError("缺少要删除的音色 id")
            delete_voice(context.voices_root, voice_id.strip())
            self._json(
                {
                    "ok": True,
                    "deleted": voice_id.strip(),
                    "voices": self._voice_list(),
                }
            )

        def _generate(self) -> None:
            body = self._body()
            text = body.get("text", "")
            emotion = body.get("emotion", "")
            voice_id = body.get("voiceId") or None
            if not isinstance(text, str) or not isinstance(emotion, str):
                raise ValueError("text 与 emotion 必须是字符串")
            if voice_id is not None and not isinstance(voice_id, str):
                raise ValueError("voiceId 必须是字符串")
            no_reference = body.get("noReference", False)
            if not isinstance(no_reference, bool):
                raise ValueError("noReference 必须是布尔值")
            if no_reference:
                voice_id = None
            if len(emotion.strip()) > MAX_EMOTION_CHARS:
                raise ValueError(f"情绪描述最多 {MAX_EMOTION_CHARS} 字")
            if not text.strip():
                raise ValueError("请输入要配音的内容")

            model_id = body.get("modelId")
            if model_id is not None and not isinstance(model_id, str):
                raise ValueError("modelId 必须是字符串")
            try:
                model = get_model(model_id or None)
            except ModelUnavailable as exc:
                raise ValueError(str(exc)) from exc
            if not model.get("available"):
                raise ValueError(f"模型文件不存在: {model.get('path', '')}")
            if no_reference and not (model.get("capabilities") or {}).get("design"):
                raise ValueError(
                    "当前模型不支持无参考音色，请选择 Breeze 模型或具体音色"
                )
            if hasattr(context.engine, "use_model"):
                context.engine.use_model(self._model_with_environment(model))

            seed = self._optional_seed(body.get("seed"))
            guidance = self._optional_number(
                body, "guidanceScale", float, GUIDANCE_MIN, GUIDANCE_MAX,
                "guidanceScale",
            )
            temperature = self._optional_number(
                body, "temperature", float, TEMPERATURE_MIN, TEMPERATURE_MAX,
                "temperature",
            )
            top_k = self._optional_number(
                body, "topK", int, TOP_K_MIN, TOP_K_MAX, "topK"
            )
            gap_ms = self._optional_number(
                body, "gapMs", int, GAP_MS_MIN, GAP_MS_MAX, "gapMs"
            )
            auto_chunk = body.get("autoChunk", False)
            if not isinstance(auto_chunk, bool):
                raise ValueError("autoChunk 必须是布尔值")
            chunk_chars = None
            if auto_chunk:
                # Detection is now optional: the user may type a per-segment
                # size directly. A saved detection still acts as the recommended
                # ceiling and as the fallback when no size is supplied.
                record = context.limit_store.get(model["id"])
                detected_limit = int(record["limit"]) if record else 0
                raw_chunk = body.get("chunkChars")
                if raw_chunk in (None, ""):
                    if not detected_limit:
                        raise ValueError(
                            "请设置每段字数，或先执行本机自动检测"
                        )
                    chunk_chars = detected_limit
                else:
                    if isinstance(raw_chunk, bool):
                        raise ValueError("分段字数必须是整数")
                    try:
                        chunk_chars = int(raw_chunk)
                    except (TypeError, ValueError) as exc:
                        raise ValueError("分段字数必须是整数") from exc
                    if chunk_chars < 1:
                        raise ValueError("分段字数必须大于 0")
                    if detected_limit and chunk_chars > detected_limit:
                        raise ValueError(
                            f"分段字数不能超过本机检测值 {detected_limit} 字"
                        )

            generation_id = self._generation_id(body)
            if not context.generate_lock.acquire(blocking=False):
                self._error(HTTPStatus.CONFLICT, "正在生成，请稍等")
                return
            event = threading.Event()
            context.generation_id = generation_id
            context.generation_event = event
            context.generation_kind = "dub"
            try:
                take = context.service.generate(
                    emotion,
                    text,
                    seed=seed,
                    voice_id=voice_id,
                    no_reference=no_reference,
                    model_id=model["id"],
                    model_name=model["name"],
                    guidance_scale=guidance,
                    temperature=temperature,
                    top_k=top_k,
                    gap_ms=gap_ms,
                    auto_chunk=auto_chunk,
                    chunk_chars=chunk_chars,
                    cancel_check=event.is_set,
                )
            finally:
                context.generate_lock.release()
                if context.generation_id == generation_id:
                    context.generation_id = ""
                    context.generation_event = None
                    context.generation_kind = ""

            take["audioUrl"] = f"/api/audio/{take['id']}.wav"
            self._json({"ok": True, "generationId": generation_id, "take": take})

        def _generation_id(self, body: dict) -> str:
            raw = body.get("generationId")
            if raw is None or raw == "":
                return uuid.uuid4().hex
            if not isinstance(raw, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", raw):
                raise ValueError("generationId 不合法")
            return raw

        def _cancel_generation(self) -> None:
            body = self._body()
            requested = body.get("generationId")
            active = context.generation_id
            if not active or (requested and requested != active):
                self._json(
                    {
                        "ok": True,
                        "cancelled": False,
                        "message": "当前没有可取消的生成",
                    }
                )
                return
            event = context.generation_event
            if event is not None:
                event.set()
            try:
                context.engine.stop()
            except Exception:  # noqa: BLE001 - cancellation must still answer
                LOG.exception("stopping engine for cancellation failed")
            self._json(
                {
                    "ok": True,
                    "cancelled": True,
                    "generationId": active,
                    "kind": context.generation_kind,
                }
            )

        def _detect_limit(self) -> None:
            body = self._body()
            voice_id = body.get("voiceId") or None
            if voice_id is not None and not isinstance(voice_id, str):
                raise ValueError("voiceId 必须是字符串")
            model_id = body.get("modelId")
            if model_id is not None and not isinstance(model_id, str):
                raise ValueError("modelId 必须是字符串")
            try:
                model = get_model(model_id or None)
            except ModelUnavailable as exc:
                raise ValueError(str(exc)) from exc
            if not model.get("available"):
                raise ValueError(f"模型文件不存在: {model.get('path', '')}")
            if hasattr(context.engine, "use_model"):
                context.engine.use_model(self._model_with_environment(model))

            generation_id = self._generation_id(body)
            if not context.generate_lock.acquire(blocking=False):
                self._error(HTTPStatus.CONFLICT, "正在生成，请稍等")
                return
            event = threading.Event()
            context.generation_id = generation_id
            context.generation_event = event
            context.generation_kind = "detect"
            try:
                result = context.service.detect_limit(
                    voice_id=voice_id,
                    cancel_check=event.is_set,
                )
            finally:
                context.generate_lock.release()
                if context.generation_id == generation_id:
                    context.generation_id = ""
                    context.generation_event = None
                    context.generation_kind = ""
            record = None
            if result.get("limit"):
                record = context.limit_store.put(
                    model["id"],
                    result,
                    model_name=model.get("name") or model["id"],
                )
            self._json(
                {
                    "ok": True,
                    "generationId": generation_id,
                    "result": result,
                    "persisted": bool(record),
                    "detection": record,
                    "device": context.limit_store.current_device(),
                }
            )

        def _optional_seed(self, raw) -> int | None:
            if raw is None or raw == "":
                return None
            if isinstance(raw, bool):
                raise ValueError("seed 必须是 1–2147483647 的整数")
            try:
                seed = int(raw)
            except (TypeError, ValueError) as exc:
                raise ValueError("seed 必须是 1–2147483647 的整数") from exc
            if not 1 <= seed <= MAX_SEED:
                raise ValueError("seed 必须是 1–2147483647 的整数")
            return seed

        def _optional_number(self, body, key, cast, low, high, label):
            raw = body.get(key)
            if raw is None or raw == "":
                return None
            if isinstance(raw, bool):
                raise ValueError(f"{label} 超出范围")
            try:
                value = cast(raw)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{label} 超出范围") from exc
            if not low <= value <= high:
                raise ValueError(f"{label} 必须在 {low}–{high} 之间")
            return value

        # --------------------------------------------------------------- output

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length > 1_000_000:
                raise ValueError("请求体过大")
            raw = self.rfile.read(length) if length else b"{}"
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError("请求不是合法 JSON") from exc
            return data if isinstance(data, dict) else {}

        def _json(self, data: dict, status: int = 200) -> None:
            payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

        def _error(self, status: int, message: str) -> None:
            self._json({"ok": False, "error": message}, int(status))

        def _download(
            self, filename: str, payload: bytes, content_type: str
        ) -> None:
            safe = re.sub(r"[^A-Za-z0-9._-]+", "_", filename or "download")[:80]
            if not safe:
                safe = "download.zip"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header(
                "Content-Disposition", f'attachment; filename="{safe}"'
            )
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

        def _static(self, path: str) -> None:
            if path in ("", "/"):
                relative = "index.html"
            else:
                relative = path.lstrip("/")
            target = (context.web_dir / relative).resolve()
            web_root = context.web_dir.resolve()
            if web_root not in target.parents and target != web_root:
                self._error(HTTPStatus.FORBIDDEN, "禁止访问")
                return
            if not target.is_file():
                self._error(HTTPStatus.NOT_FOUND, "页面不存在")
                return
            data = target.read_bytes()
            content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            if content_type.startswith("text/") or content_type in (
                "application/javascript",
                "application/json",
            ):
                content_type += "; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _audio(self, path: Path) -> None:
            if not path.is_file():
                raise FileNotFoundError(path)
            size = path.stat().st_size
            start = 0
            end = size - 1
            range_header = self.headers.get("Range")
            status = 200
            if range_header and range_header.startswith("bytes="):
                try:
                    raw_start, raw_end = range_header[6:].split("-", 1)
                    start = int(raw_start) if raw_start else 0
                    end = int(raw_end) if raw_end else size - 1
                    end = min(end, size - 1)
                    if start < 0 or start > end:
                        raise ValueError
                    status = 206
                except ValueError:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
            length = end - start + 1
            self.send_response(status)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            with path.open("rb") as audio:
                audio.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = audio.read(min(65536, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)

    return Handler
