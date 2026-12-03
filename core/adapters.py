"""Model adapters.

The app keeps one active adapter.  Breeze is the default; IndexTTS2 runs in
its own Python environment through ``adapters/index_tts2_server.py`` because
its package and PyTorch dependencies must not leak into the workbench process.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from core.engine import BreezeEngine, EngineError
from core.settings import APP_ROOT, AUDIOCPP_SERVER, ENGINE_START_TIMEOUT, LOG_DIR, RUN_DIR

LOG = logging.getLogger("breeze.adapters")


class AdapterError(RuntimeError):
    """A user-facing adapter problem."""


class Adapter:
    id = "base"
    supports_design = False

    def status(self) -> dict:
        raise NotImplementedError

    def use_model(self, model: dict) -> None:
        raise NotImplementedError

    def start_async(self) -> None:
        raise NotImplementedError

    def ensure_ready(self, timeout: float = ENGINE_START_TIMEOUT) -> None:
        raise NotImplementedError

    def retry_async(self) -> None:
        raise NotImplementedError

    def stop(self) -> None:
        raise NotImplementedError

    def synthesize(self, voice, text, instruct, seed, guidance_scale, temperature, top_k) -> bytes:
        raise NotImplementedError


class BreezeAdapter(Adapter):
    id = "breeze"
    supports_design = True

    def __init__(self, engine: BreezeEngine | None = None) -> None:
        self.engine = engine or BreezeEngine()

    def status(self) -> dict:
        data = dict(self.engine.status())
        data.update({"adapter": self.id, "design": True})
        return data

    def use_model(self, model: dict) -> None:
        try:
            self.engine.use_model(model)
        except EngineError as exc:
            raise AdapterError(str(exc)) from exc

    def start_async(self) -> None:
        self.engine.start_async()

    def ensure_ready(self, timeout: float = ENGINE_START_TIMEOUT) -> None:
        try:
            self.engine.ensure_ready(timeout)
        except EngineError as exc:
            raise AdapterError(str(exc)) from exc

    def retry_async(self) -> None:
        self.engine.retry_async()

    def stop(self) -> None:
        self.engine.stop()

    def synthesize(self, voice, text, instruct, seed, guidance_scale, temperature, top_k) -> bytes:
        self.ensure_ready()
        try:
            return self.engine.synthesize(
                voice, text, instruct, seed, guidance_scale, temperature, top_k
            )
        except EngineError as exc:
            raise AdapterError(str(exc)) from exc

    def design(self, text, instruction, seed, guidance_scale, temperature, top_k) -> bytes:
        self.ensure_ready()
        try:
            return self.engine.design(
                text, instruction, seed, guidance_scale, temperature, top_k
            )
        except EngineError as exc:
            raise AdapterError(str(exc)) from exc


class IndexTTS2Adapter(Adapter):
    """Run IndexTTS2 in a model-owned Python environment.

    The model folder may be a portable bundle with ``.venv`` or point at a
    Python executable in its manifest.  The workbench never imports torch or
    indextts itself.
    """

    id = "index_tts2"
    supports_design = False
    default_max_chars = 120

    def __init__(self, model: dict) -> None:
        self.model = dict(model)
        self._lock = threading.RLock()
        self._state = "idle"
        self._detail = "等待启动"
        self._error = ""
        self._port = 0
        self._process: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._log_handle = None

    def status(self) -> dict:
        with self._lock:
            return {
                "state": self._state,
                "detail": self._detail,
                "error": self._error,
                "port": self._port,
                "owned": self._process is not None,
                "adapter": self.id,
                "design": False,
                "model": self.model.get("id", ""),
            }

    def use_model(self, model: dict) -> None:
        if self.model.get("id") == model.get("id") and self.model.get("path") == model.get("path"):
            self.ensure_ready()
            return
        self.stop()
        self.model = dict(model)
        self.start_async()

    def start_async(self) -> None:
        with self._lock:
            if self._state == "ready":
                return
            if self._thread and self._thread.is_alive():
                return
            self._state = "starting"
            self._detail = "正在加载 IndexTTS2…"
            self._error = ""
            self._thread = threading.Thread(
                target=self._bootstrap, name="index-tts2-adapter", daemon=True
            )
            self._thread.start()

    def ensure_ready(self, timeout: float = ENGINE_START_TIMEOUT) -> None:
        with self._lock:
            if self._state == "ready":
                return
            if self._state == "error":
                raise AdapterError(self._error or "IndexTTS2 启动失败")
            if self._state in ("idle", "stopped"):
                self.start_async()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                if self._state == "ready":
                    return
                if self._state == "error":
                    raise AdapterError(self._error or "IndexTTS2 启动失败")
            time.sleep(0.5)
        raise AdapterError("IndexTTS2 启动超时，请查看 data/logs/adapters/ 日志")

    def retry_async(self) -> None:
        self.stop()
        with self._lock:
            self._state = "idle"
            self._detail = "准备重试"
            self._error = ""
        self.start_async()

    def stop(self) -> None:
        with self._lock:
            process = self._process
            self._process = None
            if self._log_handle:
                try:
                    self._log_handle.close()
                except Exception:
                    pass
                self._log_handle = None
            if self._state != "error":
                self._state = "stopped"
                self._detail = "IndexTTS2 已停止"
        if process and process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=8)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass

    def synthesize(self, voice, text, instruct, seed, guidance_scale, temperature, top_k) -> bytes:
        self.ensure_ready()
        ref = voice.get("_refPath") or voice.get("refPath") or ""
        if not ref:
            raise AdapterError("当前音色没有参考音频")
        payload = {
            "text": text,
            "ref_audio": str(ref),
            "emo_text": (instruct or "").strip(),
            "seed": int(seed),
            "emo_alpha": 0.6,
            "duration_factor": 1.0,
        }
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{self._port}/synthesize",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                body = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:1200]
            raise AdapterError(f"IndexTTS2 生成失败：{detail}") from exc
        except Exception as exc:
            raise AdapterError(f"无法连接 IndexTTS2 服务：{exc}") from exc
        if not body.startswith(b"RIFF"):
            raise AdapterError("IndexTTS2 没有返回 WAV 音频")
        return body

    def design(self, *args, **kwargs):
        raise AdapterError("IndexTTS2 不支持文字描述生成音色；请使用 Breeze 音色工坊")

    # ------------------------------------------------------------------ private

    def _bootstrap(self) -> None:
        try:
            root = Path(str(self.model.get("path") or "")).resolve()
            config = Path(str(self.model.get("config") or root / "config.yaml")).resolve()
            python = self._find_python(root)
            if not root.is_dir():
                raise AdapterError(f"模型目录不存在: {root}")
            if not config.is_file():
                raise AdapterError(f"找不到 IndexTTS2 配置: {config}")
            bridge = APP_ROOT / "adapters" / "index_tts2_server.py"
            if not bridge.is_file():
                raise AdapterError("缺少 IndexTTS2 桥接脚本: adapters/index_tts2_server.py")

            port = self._free_port()
            log_dir = LOG_DIR / "adapters"
            log_dir.mkdir(parents=True, exist_ok=True)
            log_path = log_dir / f"index_tts2_{port}.log"
            self._log_handle = open(log_path, "ab", buffering=0)
            env = os.environ.copy()
            env["PYTHONUTF8"] = "1"
            env["PYTHONUNBUFFERED"] = "1"
            command = [
                str(python),
                "-u",
                str(bridge),
                "--config",
                str(config),
                "--model-dir",
                str(root),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ]
            if self.model.get("fp16"):
                command.append("--fp16")
            creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            with self._lock:
                self._port = port
                self._process = subprocess.Popen(
                    command,
                    cwd=str(root),
                    stdout=self._log_handle,
                    stderr=subprocess.STDOUT,
                    env=env,
                    creationflags=creationflags,
                )
                self._detail = "IndexTTS2 正在装载模型…"
            self._wait_health(port, ENGINE_START_TIMEOUT)
            with self._lock:
                self._state = "ready"
                self._detail = "IndexTTS2 就绪"
                self._error = ""
        except Exception as exc:  # noqa: BLE001 - surfaced in the UI
            message = str(exc) or exc.__class__.__name__
            with self._lock:
                self._state = "error"
                self._error = message
                self._detail = "IndexTTS2 启动失败"
            self._stop_process()

    def _find_python(self, root: Path) -> Path:
        explicit = self.model.get("python")
        candidates: list[Path] = []
        if explicit:
            candidates.append(Path(str(explicit)))
        candidates.extend(
            [
                root / ".venv" / "Scripts" / "python.exe",
                root / "venv" / "Scripts" / "python.exe",
                root / ".venv" / "bin" / "python",
                root / "venv" / "bin" / "python",
                root.parent / ".venv" / "Scripts" / "python.exe",
                root.parent / ".venv" / "bin" / "python",
            ]
        )
        for path in candidates:
            if path.is_file():
                return path
        raise AdapterError(
            "找不到 IndexTTS2 的 Python 环境。请在模型目录放 .venv，"
            "或在 model.json 中填写 python 可执行文件路径。"
        )

    def _wait_health(self, port: int, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._health(port):
                return
            process = self._process
            if process is not None and process.poll() is not None:
                raise AdapterError(self._log_tail())
            time.sleep(1.0)
        raise AdapterError(
            f"IndexTTS2 在 {int(timeout)} 秒内没有就绪；请查看 {LOG_DIR / 'adapters'}"
        )

    def _health(self, port: int) -> bool:
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/health", timeout=2
            ) as response:
                data = json.loads(response.read().decode("utf-8"))
                return data.get("status") == "ok"
        except Exception:
            return False

    def _log_tail(self, limit: int = 2000) -> str:
        path = LOG_DIR / "adapters" / f"index_tts2_{self._port}.log"
        try:
            return path.read_bytes()[-limit:].decode("utf-8", errors="replace").strip()
        except OSError:
            return ""

    def _stop_process(self) -> None:
        with self._lock:
            process = self._process
            self._process = None
            if self._log_handle:
                try:
                    self._log_handle.close()
                except Exception:
                    pass
                self._log_handle = None
        if process and process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=5)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass

    @staticmethod
    def _free_port() -> int:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("127.0.0.1", 0))
            return int(sock.getsockname()[1])
        finally:
            sock.close()


def build_adapter(model: dict) -> Adapter:
    adapter_id = str(model.get("adapter") or "breeze").strip().lower()
    if adapter_id == "breeze":
        engine = BreezeEngine(
            server_exe=Path(str(model.get("serverPath") or "") or AUDIOCPP_SERVER),
            model_path=Path(str(model.get("path") or "") or "").expanduser(),
            model_id=str(model.get("id") or ""),
            model_family=str(model.get("family") or "breeze_tts"),
        )
        return BreezeAdapter(engine)
    if adapter_id == "index_tts2":
        return IndexTTS2Adapter(model)
    raise AdapterError(f"不支持的模型适配器: {adapter_id}")


class AdapterManager:
    """The single active model adapter."""

    def __init__(self, model: dict | None = None, adapter_factory=None) -> None:
        if model is None:
            from core.models import default_model

            model = default_model()
        self.current_model = dict(model)
        self._factory = adapter_factory or build_adapter
        self._adapter: Adapter = self._factory(self.current_model)
        self._lock = threading.RLock()

    def status(self) -> dict:
        data = dict(self._adapter.status())
        data["adapter"] = getattr(self._adapter, "id", "breeze")
        data["model"] = self.current_model.get("id", "")
        data["modelName"] = self.current_model.get("name", "")
        return data

    def use_model(self, model: dict) -> None:
        model = dict(model)
        adapter_id = str(model.get("adapter") or "breeze").lower()
        with self._lock:
            current_id = getattr(self._adapter, "id", "breeze")
            if adapter_id == current_id:
                self._adapter.use_model(model)
                self.current_model = model
                return
            self._adapter.stop()
            self.current_model = model
            self._adapter = self._factory(model)
            self._adapter.start_async()

    def use_model_async(self, model: dict) -> None:
        """Switch models on a daemon thread.

        Starting an engine can take 30--60 seconds, so HTTP requests that finish
        first-run setup must not wait for it.  There is no request left to
        report failures to, so they are logged instead of raised.
        """

        snapshot = dict(model)

        def run() -> None:
            try:
                self.use_model(snapshot)
            except Exception:  # noqa: BLE001 - logged, no caller to answer
                LOG.exception(
                    "switching adapter to model %s failed", snapshot.get("id", "")
                )

        threading.Thread(
            target=run, name="adapter-use-model", daemon=True
        ).start()

    def start_async(self) -> None:
        self._adapter.start_async()

    def ensure_ready(self, timeout: float = ENGINE_START_TIMEOUT) -> None:
        self._adapter.ensure_ready(timeout)

    def retry_async(self) -> None:
        self._adapter.retry_async()

    def stop(self) -> None:
        self._adapter.stop()

    def synthesize(self, voice, text, instruct, seed, guidance_scale, temperature, top_k) -> bytes:
        return self._adapter.synthesize(
            voice, text, instruct, seed, guidance_scale, temperature, top_k
        )

    def design(
        self,
        text,
        instruction,
        seed,
        guidance_scale: float = 4.0,
        temperature: float = 0.9,
        top_k: int = 50,
    ) -> bytes:
        if not getattr(self._adapter, "supports_design", False):
            raise AdapterError("当前模型不支持文字描述生成音色")
        return self._adapter.design(
            text, instruction, seed, guidance_scale, temperature, top_k
        )
