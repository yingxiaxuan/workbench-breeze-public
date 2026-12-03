"""First-run setup orchestration for models and runtime environments.

``SetupManager`` is the single place the wizard, the HTTP layer and the startup
path ask "is this installation usable yet?".  It scans the two drop-in
libraries (``模型库`` for GGUF models, ``environments`` for runtime bundles),
runs installs in background threads with observable jobs, and persists the
user's reminder choice plus the model they finished setup with.

Environment bundles are special: extracting one into ``data/setup`` is not
enough, because :class:`core.environments.EnvironmentManager` only reports
packs listed in ``environments/manifest.json``.  A successful environment
install therefore merges the bundle's manifest entry and copies its runtime
archive into the real environment library before deleting the scratch copy.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import tempfile
import threading
import uuid
from pathlib import Path, PurePosixPath, PureWindowsPath

from core.environment_bundles import extract_environment_bundle, scan_environment_bundles
from core.environments import EnvironmentManager
from core.model_archives import install_model_candidate, scan_model_library
from core.models import ModelUnavailable, get_model, list_models
from core.settings import APP_ROOT, DATA_DIR
from core.setup_state import REMINDER_MODES, SetupPreferences

JOB_STATES = ("queued", "running", "done", "error")


class SetupError(RuntimeError):
    """A user-facing first-run setup problem (bad candidate, busy job, ...)."""


def _free_bytes(path: Path) -> int:
    current = Path(path)
    while not current.exists():
        parent = current.parent
        if parent == current:
            break
        current = parent
    try:
        return int(shutil.disk_usage(str(current)).free)
    except OSError:
        return 0


def _archive_key(value) -> str:
    """Normalise a manifest ``archive`` value only for collision checks."""

    try:
        return _safe_archive_name(value).as_posix()
    except SetupError:
        return str(value or "").replace("\\", "/").strip()


def _safe_archive_name(value) -> Path:
    """Validate a bundle archive name and return it as a relative path."""

    raw = str(value or "").strip()
    normalised = raw.replace("\\", "/")
    if not normalised:
        raise SetupError("环境包清单缺少归档文件名")
    if "\x00" in raw:
        raise SetupError(f"环境包归档路径不安全：{raw}")
    posix = PurePosixPath(normalised)
    windows = PureWindowsPath(raw)
    if posix.is_absolute() or windows.is_absolute() or windows.drive:
        raise SetupError(f"环境包归档路径不安全（绝对路径）：{raw}")
    parts = posix.parts
    if not parts or any(part == ".." for part in parts):
        raise SetupError(f"环境包归档路径不安全（上级目录）：{raw}")
    return Path(*parts)


class SetupManager:
    """Scan libraries, install their packages and remember the first-run choice."""

    def __init__(
        self,
        data_dir: Path | None = None,
        model_library: Path | None = None,
        environments: EnvironmentManager | None = None,
    ) -> None:
        self.data_dir = Path(data_dir) if data_dir is not None else Path(DATA_DIR)
        self.model_library = (
            Path(model_library)
            if model_library is not None
            else Path(APP_ROOT) / "模型库"
        )
        self.environments = environments if environments is not None else EnvironmentManager()
        self.prefs = SetupPreferences(self.data_dir / "setup.json")
        self._lock = threading.RLock()
        self._jobs: dict[str, dict] = {}
        self._scanned = False
        self._models: list[dict] = []
        self._candidates: list[dict] = []
        self._bundles: list[dict] = []
        self._packs: list[dict] = []
        self._model_scan_dir: Path | None = None
        self._environment_scan_dir: Path | None = None

    # ------------------------------------------------------------------ status

    def status(self) -> dict:
        with self._lock:
            if not self._scanned:
                self._collect()
                self._scanned = True
            return self._build_status()

    def scan(
        self,
        model_folder: str | Path | None = None,
        environment_folder: str | Path | None = None,
        reset: bool = False,
    ) -> dict:
        """Refresh the setup libraries.

        The fixed ``模型库`` and ``environments`` folders are always scanned.
        A folder chosen in the wizard is scanned in addition, so packages can
        be installed without first copying them into the install directory.
        Passing ``reset=True`` drops those extra folders.
        """

        with self._lock:
            if reset:
                self._model_scan_dir = None
                self._environment_scan_dir = None
            if model_folder is not None and str(model_folder).strip():
                self._model_scan_dir = self._usable_folder(
                    model_folder, "模型文件夹"
                )
            if environment_folder is not None and str(environment_folder).strip():
                self._environment_scan_dir = self._usable_folder(
                    environment_folder, "环境文件夹"
                )
            self._collect()
            self._scanned = True
            return self._build_status()

    @staticmethod
    def _usable_folder(value: str | Path, label: str) -> Path:
        folder = Path(value).expanduser()
        if not folder.is_dir():
            raise SetupError(f"{label}不存在或不是文件夹：{folder}")
        return folder

    def _collect(self) -> None:
        self._models = list(list_models())
        model_roots: list[Path] = [self.model_library]
        if self._model_scan_dir is not None:
            model_roots.append(self._model_scan_dir)
        seen_models: set[str] = set()
        candidates: list[dict] = []
        for root in model_roots:
            for row in scan_model_library(root):
                key = str(row.get("id") or row.get("path") or "")
                if key and key not in seen_models:
                    seen_models.add(key)
                    candidates.append(row)
        self._candidates = candidates

        env_roots: list[Path] = [Path(self.environments.packs_dir)]
        if self._environment_scan_dir is not None:
            env_roots.append(self._environment_scan_dir)
        seen_bundles: set[str] = set()
        bundles: list[dict] = []
        for root in env_roots:
            for row in scan_environment_bundles(root):
                key = str(row.get("id") or row.get("path") or "")
                if key and key not in seen_bundles:
                    seen_bundles.add(key)
                    bundles.append(row)
        self._bundles = bundles
        self._packs = list(self.environments.list())

    def _build_status(self) -> dict:
        models = copy.deepcopy(self._models)
        candidates = copy.deepcopy(self._candidates)
        bundles = copy.deepcopy(self._bundles)
        packs = copy.deepcopy(list(self.environments.list()))
        model_ready = any(bool(row.get("available")) for row in models)
        environment_ready = any(bool(row.get("installed")) for row in packs)
        setup_required = not (model_ready and environment_ready)
        return {
            "setupRequired": setup_required,
            "modelReady": model_ready,
            "environmentReady": environment_ready,
            "models": models,
            "modelCandidates": candidates,
            "environmentPacks": packs,
            "environmentBundles": bundles,
            "prompt": self.prefs.should_prompt() and setup_required,
            "reminder": self.prefs.reminder(),
            "selectedModelId": self.prefs.selected_model_id(),
            "completed": self.prefs.completed(),
            "paths": {
                "data": str(self.data_dir),
                "modelLibrary": str(self.model_library),
                "modelScan": str(self._model_scan_dir or self.model_library),
                "environmentPacks": str(self.environments.packs_dir),
                "environmentScan": str(
                    self._environment_scan_dir or self.environments.packs_dir
                ),
                "environmentInstall": str(self.environments.install_root),
                "freeBytes": _free_bytes(self.model_library),
            },
        }

    # ------------------------------------------------------------------- jobs

    def install_model(self, candidate_id: str) -> str:
        candidate_id = str(candidate_id or "")
        with self._lock:
            candidate = self._find_candidate(candidate_id)
            if candidate is None:
                self._collect()
                self._scanned = True
                candidate = self._find_candidate(candidate_id)
            if candidate is None:
                raise SetupError("模型库中没有这个候选模型")
            if not candidate.get("available"):
                reason = candidate.get("error") or "未知原因"
                raise SetupError(f"模型不可安装：{reason}")
            self._assert_idle()
            job_id = self._create_job("model")
            snapshot = copy.deepcopy(candidate)
        thread = threading.Thread(
            target=self._model_worker,
            args=(job_id, snapshot),
            daemon=True,
            name=f"setup-model-{job_id}",
        )
        thread.start()
        return job_id

    def install_environment(self, bundle_id: str, pack_id: str) -> str:
        bundle_id = str(bundle_id or "")
        pack_id = str(pack_id or "")
        if not pack_id:
            raise SetupError("必须指定要安装的环境包")
        with self._lock:
            bundle = self._find_bundle(bundle_id)
            if bundle is None:
                self._collect()
                self._scanned = True
                bundle = self._find_bundle(bundle_id)
            if bundle is None:
                raise SetupError("环境库中没有这个环境包")
            if not bundle.get("available"):
                reason = bundle.get("error") or "未知原因"
                raise SetupError(f"环境包不可用：{reason}")
            self._assert_idle()
            job_id = self._create_job("environment")
            snapshot = copy.deepcopy(bundle)
        thread = threading.Thread(
            target=self._environment_worker,
            args=(job_id, snapshot, pack_id),
            daemon=True,
            name=f"setup-environment-{job_id}",
        )
        thread.start()
        return job_id

    def install_model_async(self, candidate_id: str) -> str:
        """Alias for :meth:`install_model`; both return a job id immediately."""

        return self.install_model(candidate_id)

    def install_environment_async(self, bundle_id: str, pack_id: str) -> str:
        """Alias for :meth:`install_environment`; both return immediately."""

        return self.install_environment(bundle_id, pack_id)

    def job(self, job_id: str) -> dict:
        with self._lock:
            job = self._jobs.get(str(job_id or ""))
            if job is None:
                raise SetupError("没有这个安装任务")
            return copy.deepcopy(job)

    def _find_candidate(self, candidate_id: str) -> dict | None:
        for row in self._candidates:
            if str(row.get("id") or "") == candidate_id:
                return row
        return None

    def _find_bundle(self, bundle_id: str) -> dict | None:
        for row in self._bundles:
            if str(row.get("id") or "") == bundle_id:
                return row
        return None

    def _assert_idle(self) -> None:
        for job in self._jobs.values():
            if job.get("state") in ("queued", "running"):
                raise SetupError("已有安装任务在进行")

    def _create_job(self, kind: str) -> str:
        job_id = uuid.uuid4().hex
        self._jobs[job_id] = {
            "id": job_id,
            "kind": kind,
            "state": "queued",
            "progress": 0,
            "message": "排队",
            "error": "",
            "result": None,
        }
        return job_id

    def _update_job(self, job_id: str, **fields) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job.update(fields)

    def _model_worker(self, job_id: str, candidate: dict) -> None:
        try:
            self._update_job(
                job_id, state="running", progress=10, message="准备安装模型"
            )
            self._update_job(job_id, progress=60, message="正在解压并登记模型")
            result = install_model_candidate(candidate, self.model_library / "runtime")
            self._update_job(job_id, progress=90, message="正在刷新模型列表")
            self.scan()
            self._update_job(
                job_id,
                state="done",
                progress=100,
                message="模型安装完成",
                error="",
                result=result,
            )
        except Exception as exc:  # noqa: BLE001 - the message is shown to the user
            self._update_job(
                job_id,
                state="error",
                progress=0,
                message="模型安装失败",
                error=str(exc),
            )

    def _environment_worker(self, job_id: str, bundle: dict, pack_id: str) -> None:
        extracted: Path | None = None
        scratch: Path | None = None
        try:
            self._update_job(
                job_id, state="running", progress=10, message="准备解压环境包"
            )
            extracted = extract_environment_bundle(
                bundle, self.data_dir / "setup" / "env-bundles"
            )
            record = self._pack_record(extracted, pack_id)
            # Validate the merge before touching the real install root: a bad
            # archive name, a foreign archive or a corrupt manifest must leave
            # environments/ exactly as it was.
            plan = self._prepare_environment_merge(extracted, record)
            self._update_job(job_id, progress=60, message="正在安装运行环境")
            install_root = Path(self.environments.install_root)
            install_root.parent.mkdir(parents=True, exist_ok=True)
            scratch = Path(
                tempfile.mkdtemp(prefix=".setup-install-", dir=install_root.parent)
            )
            manager = EnvironmentManager(packs_dir=extracted, install_root=scratch)
            install = manager.install(pack_id, timeout=600)
            if install.get("state") != "done":
                raise SetupError(str(install.get("error") or "环境安装失败"))
            installed = scratch / pack_id
            if not installed.is_dir():
                raise SetupError("环境安装没有生成运行时目录")
            self._update_job(job_id, progress=90, message="正在登记环境包")
            self._commit_environment_pack(plan, installed)
            self.scan()
            with self._lock:
                pack = next(
                    (row for row in self._packs if str(row.get("id") or "") == pack_id),
                    None,
                )
            self._update_job(
                job_id,
                state="done",
                progress=100,
                message="环境安装完成",
                error="",
                result={"packId": pack_id, "pack": pack},
            )
        except Exception as exc:  # noqa: BLE001 - the message is shown to the user
            self._update_job(
                job_id,
                state="error",
                progress=0,
                message="环境安装失败",
                error=str(exc),
            )
        finally:
            if scratch is not None:
                shutil.rmtree(scratch, ignore_errors=True)
            if extracted is not None:
                self._cleanup_extraction(extracted)

    # -------------------------------------------------------------- merging

    def _pack_record(self, extracted: Path, pack_id: str) -> dict:
        path = Path(extracted) / "manifest.json"
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise SetupError(f"环境包清单无法读取：{exc}") from exc
        rows = raw.get("packs") if isinstance(raw, dict) else raw
        if not isinstance(rows, list):
            raise SetupError("环境包清单格式不正确")
        for row in rows:
            if isinstance(row, dict) and str(row.get("id") or "") == pack_id:
                record = dict(row)
                record["id"] = str(record.get("id"))
                return record
        raise SetupError(f"环境包清单中没有这个运行环境：{pack_id}")

    def _prepare_environment_merge(self, extracted: Path, record: dict) -> dict:
        """Validate a bundle merge without writing to the environment library."""
        packs_dir = Path(self.environments.packs_dir)
        archive_rel = _safe_archive_name(record.get("archive"))
        archive_name = archive_rel.as_posix()
        source = Path(extracted) / archive_rel
        try:
            source.resolve().relative_to(Path(extracted).resolve())
        except (OSError, ValueError) as exc:
            raise SetupError(f"环境包归档路径越界：{archive_name}") from exc
        if not source.is_file():
            raise SetupError(f"环境包中缺少归档文件：{archive_name}")

        manifest_path = packs_dir / "manifest.json"
        document, rows, previous = self._read_packs_manifest(packs_dir)
        target = packs_dir / archive_rel
        if target.exists():
            owners = [
                str(row.get("id") or "")
                for row in rows
                if _archive_key(row.get("archive")) == archive_name
            ]
            if not owners or any(owner != str(record.get("id")) for owner in owners):
                raise SetupError(f"环境库中已存在同名归档：{archive_name}")

        new_row = dict(record)
        new_row["id"] = str(record.get("id"))
        new_row["archive"] = archive_name
        merged = [
            row for row in rows if str(row.get("id") or "") != new_row["id"]
        ]
        merged.append(new_row)
        return {
            "pack_id": new_row["id"],
            "packs_dir": packs_dir,
            "archive_source": source,
            "archive_target": target,
            "manifest_path": manifest_path,
            "manifest_previous": previous,
            "document": document,
            "rows": merged,
        }

    def _commit_environment_pack(self, plan: dict, installed_source: Path) -> None:
        """Install the runtime and merge the archive/manifest as one transaction.

        ``installed_source`` lives in a scratch install root, so the real
        ``install_root`` is untouched until every step can succeed.  Existing
        runtime and archive files are renamed aside first and restored when a
        later step fails; this keeps a failed merge from deleting a working
        environment or leaving a half-registered one behind.
        """
        packs_dir = Path(plan["packs_dir"])
        packs_dir.mkdir(parents=True, exist_ok=True)
        install_root = Path(self.environments.install_root)
        created_root = not install_root.exists()
        install_root.mkdir(parents=True, exist_ok=True)
        target = install_root / plan["pack_id"]
        archive_target: Path = plan["archive_target"]
        runtime_backup: Path | None = None
        archive_backup: Path | None = None
        archive_installed = False
        try:
            if target.exists():
                runtime_backup = install_root / (
                    f".{plan['pack_id']}.backup-{uuid.uuid4().hex}"
                )
                os.replace(target, runtime_backup)
            os.replace(Path(installed_source), target)

            archive_target.parent.mkdir(parents=True, exist_ok=True)
            if archive_target.exists():
                archive_backup = archive_target.with_name(
                    f"{archive_target.name}.backup-{uuid.uuid4().hex}"
                )
                os.replace(archive_target, archive_backup)
            part = archive_target.with_name(archive_target.name + ".part")
            try:
                shutil.copy2(plan["archive_source"], part)
                os.replace(part, archive_target)
            except BaseException:
                try:
                    part.unlink()
                except OSError:
                    pass
                raise
            archive_installed = True
            self._write_packs_manifest(
                plan["manifest_path"], plan["document"], plan["rows"]
            )
        except BaseException:
            if archive_installed:
                try:
                    archive_target.unlink()
                except OSError:
                    pass
            if archive_backup is not None:
                try:
                    os.replace(archive_backup, archive_target)
                except OSError:
                    pass
            self._restore_packs_manifest(
                plan["manifest_path"], plan["manifest_previous"]
            )
            shutil.rmtree(target, ignore_errors=True)
            if runtime_backup is not None:
                try:
                    os.replace(runtime_backup, target)
                except OSError:
                    pass
            if created_root:
                try:
                    install_root.rmdir()
                except OSError:
                    pass
            raise
        else:
            if archive_backup is not None:
                try:
                    archive_backup.unlink()
                except OSError:
                    pass
            if runtime_backup is not None:
                shutil.rmtree(runtime_backup, ignore_errors=True)

    def _restore_packs_manifest(self, path: Path, previous: bytes | None) -> None:
        """Best-effort restore of the exact manifest bytes seen before the merge."""
        try:
            if previous is None:
                Path(path).unlink(missing_ok=True)
            else:
                Path(path).write_bytes(previous)
        except OSError:
            pass

    def _read_packs_manifest(
        self, packs_dir: Path
    ) -> tuple[dict | None, list[dict], bytes | None]:
        path = Path(packs_dir) / "manifest.json"
        if not path.is_file():
            return None, [], None
        try:
            previous = path.read_bytes()
            raw = json.loads(previous.decode("utf-8-sig"))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise SetupError(f"环境库清单无法读取：{exc}") from exc
        if isinstance(raw, dict):
            document: dict | None = raw
            rows = raw.get("packs")
        else:
            document = None
            rows = raw
        if not isinstance(rows, list):
            raise SetupError("环境库清单格式不正确")
        clean = [
            dict(row)
            for row in rows
            if isinstance(row, dict) and str(row.get("id") or "")
        ]
        return document, clean, previous

    def _write_packs_manifest(
        self, path: Path, document: dict | None, rows: list[dict]
    ) -> None:
        if document is None:
            payload = rows
        else:
            payload = dict(document)
            payload["packs"] = rows
        text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                dir=path.parent,
                suffix=".tmp",
                delete=False,
            ) as handle:
                temp_path = handle.name
                handle.write(text)
            os.replace(temp_path, path)
        except OSError:
            if temp_path is not None:
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass
            raise

    def _cleanup_extraction(self, extracted: Path) -> None:
        base = (self.data_dir / "setup" / "env-bundles").resolve()
        try:
            current = Path(extracted).resolve()
        except OSError:
            return
        shutil.rmtree(current, ignore_errors=True)
        parent = current.parent
        while parent != base and base in parent.parents:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent

    # -------------------------------------------------------------- reminders

    def set_reminder(self, mode: str) -> dict:
        mode = str(mode or "")
        if mode not in REMINDER_MODES:
            raise SetupError(f"无效的提醒设置：{mode}")
        self.prefs.set_reminder(mode)
        if mode in ("today", "never"):
            self.prefs.mark_prompted()
        return self.status()

    def complete(self, model_id: str) -> dict:
        model_id = str(model_id or "").strip()
        if not model_id:
            raise SetupError("必须指定要使用的模型")
        try:
            model = get_model(model_id)
        except ModelUnavailable as exc:
            raise SetupError(str(exc) or "模型不可用") from exc
        if not isinstance(model, dict) or not model.get("available"):
            raise SetupError("模型不可用")
        self.prefs.set_selected_model(str(model.get("id") or model_id))
        self.prefs.mark_completed()
        self.prefs.set_reminder("never")
        return {"model": model}
