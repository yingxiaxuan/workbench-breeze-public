"""Portable model environments shipped next to the application.

A GGUF file is only a model weight.  It still needs a runtime (for Breeze that
is AudioCPP + Vulkan, for other brands a Python/torch bundle).  The environment
library is a directory of zip packs plus a manifest, so the model import flow
can offer "install the matching environment" before registering a model.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Callable

from core.settings import ENV_PACKS_DIR, ENVS_DIR


class EnvironmentError(RuntimeError):
    """A user-facing environment pack problem."""


class EnvironmentManager:
    def __init__(
        self,
        packs_dir: Path | None = None,
        install_root: Path | None = None,
    ) -> None:
        self.packs_dir = Path(packs_dir or ENV_PACKS_DIR)
        self.install_root = Path(install_root or ENVS_DIR)
        self._lock = threading.RLock()
        self._jobs: dict[str, dict] = {}

    # ------------------------------------------------------------------ packs

    def _manifest(self) -> list[dict]:
        path = self.packs_dir / "manifest.json"
        if not path.is_file():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise EnvironmentError(f"环境库清单无法读取: {exc}") from exc
        rows = raw.get("packs") if isinstance(raw, dict) else raw
        if not isinstance(rows, list):
            raise EnvironmentError("环境库清单格式不正确")
        result = []
        for row in rows:
            if not isinstance(row, dict) or not row.get("id"):
                continue
            item = dict(row)
            item["id"] = str(item["id"])
            item["adapter"] = str(item.get("adapter") or "").lower()
            item["archivePath"] = str(self.packs_dir / str(item.get("archive") or ""))
            result.append(item)
        return result

    def list(self) -> list[dict]:
        return [self.status(pack["id"]) for pack in self._manifest()]

    def get(self, pack_id: str) -> dict:
        for pack in self._manifest():
            if pack["id"] == pack_id:
                return pack
        raise EnvironmentError(f"环境库中没有这个环境包: {pack_id}")

    def find_for_adapter(self, adapter: str) -> dict | None:
        adapter = str(adapter or "").lower()
        for pack in self._manifest():
            if pack.get("adapter") == adapter:
                return pack
        return None

    def status(self, pack_id: str) -> dict:
        pack = self.get(pack_id)
        install_dir = self.install_root / pack["id"]
        marker = install_dir / ".installed.json"
        server = install_dir / str(pack.get("server") or "")
        installed = marker.is_file() and server.is_file()
        archive = Path(pack["archivePath"])
        data = dict(pack)
        data.update(
            {
                "installed": installed,
                "installPath": str(install_dir),
                "serverPath": str(server) if installed else "",
                "archiveExists": archive.is_file(),
                "archiveSize": archive.stat().st_size if archive.is_file() else 0,
                "installedAt": "",
            }
        )
        if marker.is_file():
            try:
                data["installedAt"] = str(json.loads(marker.read_text(encoding="utf-8")).get("installedAt") or "")
            except (OSError, ValueError):
                pass
        return data

    def installed_server(self, adapter: str) -> Path | None:
        pack = self.find_for_adapter(adapter)
        if not pack:
            return None
        status = self.status(pack["id"])
        return Path(status["serverPath"]) if status["installed"] else None

    # ------------------------------------------------------------------ install

    def install_async(self, pack_id: str) -> str:
        pack = self.get(pack_id)
        archive = Path(pack["archivePath"])
        if not archive.is_file():
            raise EnvironmentError(f"找不到环境包压缩文件: {archive}")
        job_id = uuid.uuid4().hex
        with self._lock:
            self._jobs[job_id] = {
                "id": job_id,
                "packId": pack["id"],
                "state": "queued",
                "percent": 0,
                "phase": "排队",
                "message": "",
                "error": "",
                "startedAt": time.time(),
            }
        thread = threading.Thread(target=self._install_worker, args=(job_id, pack), daemon=True)
        thread.start()
        return job_id

    def job(self, job_id: str) -> dict:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                raise EnvironmentError(f"没有这个安装任务: {job_id}")
            return dict(job)

    def install(self, pack_id: str, timeout: float = 300.0) -> dict:
        """Synchronous helper for tests and command-line use."""

        job_id = self.install_async(pack_id)
        deadline = time.time() + timeout
        while time.time() < deadline:
            job = self.job(job_id)
            if job["state"] in ("done", "error"):
                return job
            time.sleep(0.1)
        raise EnvironmentError("环境安装超时")

    def _set_job(self, job_id: str, **fields) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job:
                job.update(fields)

    def _install_worker(self, job_id: str, pack: dict) -> None:
        archive = Path(pack["archivePath"])
        install_dir = self.install_root / pack["id"]
        temp = self.install_root / f".tmp-{pack['id']}-{job_id}"
        try:
            self._set_job(job_id, state="running", phase="校验环境包", percent=2)
            self._verify_archive(archive, str(pack.get("sha256") or ""), job_id)
            self._set_job(job_id, phase="解压运行时", percent=5, message="")
            with zipfile.ZipFile(archive) as zf:
                infos = [info for info in zf.infolist() if not info.is_dir()]
                total = sum(max(1, info.file_size) for info in infos) or 1
                written = 0
                temp.mkdir(parents=True, exist_ok=True)
                for info in infos:
                    dest = (temp / info.filename).resolve()
                    root = temp.resolve()
                    if not str(dest).startswith(str(root)):
                        raise EnvironmentError(f"环境包包含越界路径: {info.filename}")
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info) as src, dest.open("wb") as out:
                        while True:
                            chunk = src.read(1024 * 1024)
                            if not chunk:
                                break
                            out.write(chunk)
                            written += len(chunk)
                            percent = 5 + int(90 * min(1.0, written / total))
                            self._set_job(job_id, percent=percent)
            self._set_job(job_id, phase="校验运行时", percent=96)
            server = temp / str(pack.get("server") or "")
            if not server.is_file():
                raise EnvironmentError(f"环境包解压后找不到运行时: {pack.get('server')}")
            marker = {
                "id": pack["id"],
                "adapter": pack.get("adapter"),
                "family": pack.get("family"),
                "archive": archive.name,
                "installedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            }
            (temp / ".installed.json").write_text(
                json.dumps(marker, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            if install_dir.exists():
                shutil.rmtree(install_dir)
            temp.rename(install_dir)
            self._set_job(
                job_id,
                state="done",
                phase="完成",
                percent=100,
                message="环境已安装，可以直接导入同品牌的模型。",
            )
        except Exception as exc:  # noqa: BLE001 - the message is shown to the user
            shutil.rmtree(temp, ignore_errors=True)
            self._set_job(job_id, state="error", phase="失败", error=str(exc), percent=0)

    def _verify_archive(self, archive: Path, expected: str, job_id: str) -> None:
        if not expected:
            return
        digest = hashlib.sha256()
        total = max(1, archive.stat().st_size)
        done = 0
        with archive.open("rb") as handle:
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
                done += len(chunk)
                self._set_job(job_id, percent=1 + int(3 * min(1.0, done / total)))
        if digest.hexdigest().lower() != expected.lower():
            raise EnvironmentError("环境包校验失败：文件可能不完整或被修改")
