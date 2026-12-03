"""Per-device, per-model stable text length detection results.

The result is deliberately bound to both the machine and the model.  A GPU
upgrade, a driver change, or a different GGUF can all change the largest
stable request, so a single global ``48`` is never used as a fallback.
"""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import threading
import time
from pathlib import Path

from .settings import DATA_DIR


def _run(*args: str) -> str:
    try:
        completed = subprocess.run(
            list(args),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if completed.returncode != 0:
        return ""
    return (completed.stdout or "").strip()


def _device_identity_uncached() -> dict:
    raw = _run(
        "nvidia-smi",
        "--query-gpu=uuid,name,memory.total,driver_version",
        "--format=csv,noheader,nounits",
    )
    line = raw.splitlines()[0] if raw.splitlines() else ""
    parts = [part.strip() for part in line.split(",")]
    if len(parts) >= 4 and parts[0]:
        uuid, name, memory, driver = parts[:4]
        key = hashlib.sha256(f"{uuid}|{name}|{memory}".encode("utf-8")).hexdigest()[:20]
        return {
            "key": f"gpu-{key}",
            "label": f"{name} · {memory} MB",
            "gpu": name,
            "vramMb": memory,
            "driver": driver,
            "source": "nvidia-smi",
        }
    host = platform.node() or "unknown-host"
    key = hashlib.sha256(f"{host}|{platform.machine()}".encode("utf-8")).hexdigest()[:20]
    return {
        "key": f"host-{key}",
        "label": host,
        "gpu": "",
        "vramMb": "",
        "driver": "",
        "source": "hostname",
    }


_DEVICE_CACHE: dict | None = None
_DEVICE_LOCK = threading.Lock()


def device_identity() -> dict:
    global _DEVICE_CACHE
    with _DEVICE_LOCK:
        if _DEVICE_CACHE is None:
            _DEVICE_CACHE = _device_identity_uncached()
        return dict(_DEVICE_CACHE)


class LimitStore:
    """Small JSON store: device -> model -> stable limit."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path or (DATA_DIR / "detection_limits.json"))
        self._lock = threading.RLock()

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"version": 1, "devices": {}}
        if not isinstance(data, dict) or not isinstance(data.get("devices"), dict):
            return {"version": 1, "devices": {}}
        data.setdefault("version", 1)
        return data

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        tmp.replace(self.path)

    def current_device(self) -> dict:
        return device_identity()

    def list_for_current_device(self) -> dict:
        device = self.current_device()
        with self._lock:
            data = self._read()
            row = data["devices"].get(device["key"]) or {}
        models = row.get("models") if isinstance(row.get("models"), dict) else {}
        return {
            "device": device,
            "limits": models,
        }

    def get(self, model_id: str, device_key: str | None = None) -> dict | None:
        key = device_key or self.current_device()["key"]
        with self._lock:
            data = self._read()
            row = data["devices"].get(key) or {}
            models = row.get("models") or {}
            record = models.get(str(model_id or ""))
        return dict(record) if isinstance(record, dict) else None

    def put(self, model_id: str, result: dict, model_name: str = "") -> dict:
        model_id = str(model_id or "").strip()
        if not model_id:
            raise ValueError("modelId 不能为空")
        try:
            limit = int(result.get("limit") or 0)
        except (TypeError, ValueError):
            limit = 0
        if limit <= 0:
            raise ValueError("检测结果没有有效字数")
        device = self.current_device()
        checked_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        raw_attempts = result.get("attempts") or 0
        if isinstance(raw_attempts, (list, tuple)):
            # detect_limit() reports one row per probe; persist just the count.
            attempts = len(raw_attempts)
        else:
            try:
                attempts = int(raw_attempts)
            except (TypeError, ValueError):
                attempts = 0
        record = {
            "modelId": model_id,
            "modelName": str(model_name or model_id),
            "deviceKey": device["key"],
            "deviceLabel": device["label"],
            "limit": limit,
            "capped": bool(result.get("capped")),
            "attempts": attempts,
            "error": str(result.get("error") or ""),
            "checkedAt": checked_at,
        }
        with self._lock:
            data = self._read()
            devices = data.setdefault("devices", {})
            row = devices.setdefault(device["key"], {"device": device, "models": {}})
            row["device"] = device
            models = row.setdefault("models", {})
            models[model_id] = record
            self._write(data)
        return dict(record)
