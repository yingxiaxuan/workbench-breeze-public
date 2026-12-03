"""Own (or reuse) the local AudioCPP Breeze server."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
import time
from pathlib import Path

from core.breeze import BreezeClient, BreezeError
from core.settings import (
    AUDIOCPP_SERVER,
    BREEZE_MODEL,
    BREEZE_MODEL_ID,
    BREEZE_PORT,
    ENGINE_START_TIMEOUT,
    LOG_DIR,
    RUN_DIR,
)


class EngineError(RuntimeError):
    pass


class BreezeEngine:
    def __init__(
        self,
        server_exe: Path = AUDIOCPP_SERVER,
        model_path: Path = BREEZE_MODEL,
        model_id: str = BREEZE_MODEL_ID,
        preferred_port: int = BREEZE_PORT,
        model_family: str = "breeze_tts",
    ) -> None:
        self.server_exe = Path(server_exe)
        self.model_path = Path(model_path)
        self.model_id = model_id
        self.model_family = model_family
        self.preferred_port = preferred_port
        self._prefer_external = model_id == BREEZE_MODEL_ID
        self._lock = threading.RLock()
        self._state = "idle"
        self._detail = "等待启动"
        self._error = ""
        self._port = 0
        self._owned = False
        self._process: subprocess.Popen | None = None
        self._log_handle = None
        self._thread: threading.Thread | None = None
        self._client: BreezeClient | None = None

    # ------------------------------------------------------------------ state

    def status(self) -> dict:
        with self._lock:
            return {
                "state": self._state,
                "detail": self._detail,
                "error": self._error,
                "port": self._port,
                "owned": self._owned,
                "model": self.model_id,
            }

    def use_model(self, model: dict) -> None:
        """Switch the local engine to a registered model.

        The built-in model may reuse a server that is already running (for
        example one started by another app).  Imported models force an
        app-owned server because an external server cannot be assumed to have
        that GGUF loaded.
        """

        model_id = str(model.get("id") or "")
        raw_path = str(model.get("path") or "")
        if not model_id or not raw_path:
            raise EngineError("模型配置不完整")
        target = Path(raw_path)
        if not target.is_file():
            raise EngineError(f"找不到模型文件: {target}")

        with self._lock:
            if (
                model_id == self.model_id
                and self.model_path == target
                and self._state == "ready"
            ):
                return
            if (
                model_id == self.model_id
                and self.model_path == target
                and self._state in ("starting", "idle")
            ):
                same = True
            else:
                same = False

        if not same:
            self.stop()
            with self._lock:
                self.model_path = target
                self.model_id = model_id
                self.model_family = str(model.get("family") or "breeze_tts")
                server_path = str(model.get("serverPath") or "").strip()
                if server_path:
                    server = Path(server_path).expanduser()
                    if not server.is_file():
                        raise EngineError(f"模型环境里找不到 Breeze 引擎: {server}")
                    self.server_exe = server
                self._prefer_external = model_id == BREEZE_MODEL_ID
                self._client = None
                self._state = "idle"
                self._detail = "准备装载模型"
                self._error = ""
                self._port = 0
        self.ensure_ready()

    @property
    def base_url(self) -> str:
        port = self._port or self.preferred_port
        return f"http://127.0.0.1:{port}"

    def client(self) -> BreezeClient:
        with self._lock:
            if self._client is None:
                self._client = BreezeClient(self.base_url, self.model_id)
            return self._client

    def synthesize(
        self,
        voice: dict,
        text: str,
        instruct: str,
        seed: int,
        guidance_scale: float = 3.0,
        temperature: float = 0.9,
        top_k: int = 50,
        timeout: float | None = None,
    ) -> bytes:
        self.ensure_ready()
        return self.client().synthesize(
            voice,
            text,
            instruct,
            seed,
            guidance_scale,
            temperature,
            top_k,
            timeout=timeout,
        )

    def design(
        self,
        text: str,
        instruction: str,
        seed: int,
        guidance_scale: float = 4.0,
        temperature: float = 0.9,
        top_k: int = 50,
    ) -> bytes:
        self.ensure_ready()
        return self.client().design(
            text,
            instruction,
            seed,
            guidance_scale,
            temperature,
            top_k,
        )

    # --------------------------------------------------------------- lifecycle

    def start_async(self) -> None:
        with self._lock:
            if self._state == "ready":
                return
            if self._thread and self._thread.is_alive():
                return
            self._state = "starting"
            self._detail = "正在检查引擎…"
            self._error = ""
            self._thread = threading.Thread(
                target=self._bootstrap, name="breeze-engine", daemon=True
            )
            self._thread.start()

    def ensure_ready(self, timeout: float = ENGINE_START_TIMEOUT) -> None:
        with self._lock:
            if self._state == "ready":
                return
            if self._state == "error":
                raise EngineError(self._error or "引擎启动失败")
            if self._state in ("idle", "stopped"):
                self.start_async()

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                if self._state == "ready":
                    return
                if self._state == "error":
                    raise EngineError(self._error or "引擎启动失败")
            time.sleep(0.4)
        raise EngineError("引擎启动超时，请查看设置里的日志")

    def retry_async(self) -> None:
        self.stop()
        with self._lock:
            self._state = "idle"
            self._detail = "准备重试"
            self._error = ""
            self._client = None
        self.start_async()

    def stop(self) -> None:
        with self._lock:
            process = self._process
            owned = self._owned
            self._process = None
            self._owned = False
            if owned and process and process.poll() is None:
                try:
                    process.terminate()
                    process.wait(timeout=6)
                except Exception:
                    try:
                        process.kill()
                    except Exception:
                        pass
            if self._log_handle:
                try:
                    self._log_handle.close()
                except Exception:
                    pass
                self._log_handle = None
            if self._state != "error":
                self._state = "stopped"
                self._detail = "引擎已停止"

    # ----------------------------------------------------------------- private

    def _bootstrap(self) -> None:
        try:
            port, external = self._resolve_port()
            with self._lock:
                self._port = port
                self._client = BreezeClient(f"http://127.0.0.1:{port}", self.model_id)
                self._detail = (
                    "已复用正在运行的 Breeze"
                    if external
                    else "正在启动 Breeze（首次装载模型可能需要一些时间）"
                )

            if not external:
                self._spawn(port)
                self._wait_health(port, ENGINE_START_TIMEOUT)
            else:
                self._wait_health(port, 8)

            with self._lock:
                self._state = "ready"
                self._detail = "引擎就绪"
                self._error = ""
        except Exception as exc:  # noqa: BLE001 - surfaced in the UI
            message = str(exc) or exc.__class__.__name__
            with self._lock:
                self._state = "error"
                self._error = message
                self._detail = "引擎启动失败"
            self._stop_owned_process()

    def _resolve_port(self) -> tuple[int, bool]:
        if not self.server_exe.exists():
            raise EngineError(f"找不到 Breeze 引擎: {self.server_exe}")
        if not self.model_path.exists():
            raise EngineError(f"找不到 Breeze 模型: {self.model_path}")

        # Reuse an already-running server first, if one is serving this model.
        # Imported models force an app-owned server so the selected GGUF is
        # actually loaded instead of accidentally reusing another model.
        if self._prefer_external and self._health_ok(self.preferred_port):
            return self.preferred_port, True

        if self._port_is_free(self.preferred_port):
            return self.preferred_port, False

        # The preferred port is occupied but not answering as Breeze. Do not
        # kill another app; try a nearby port instead.
        for port in range(self.preferred_port + 1, self.preferred_port + 10):
            if self._health_ok(port):
                return port, True
            if self._port_is_free(port):
                return port, False
        raise EngineError(
            f"端口 {self.preferred_port} 被其他程序占用，且附近没有可用端口"
        )

    def _health_ok(self, port: int, timeout: float = 2.0) -> bool:
        try:
            data = BreezeClient(
                f"http://127.0.0.1:{port}", self.model_id
            ).health(timeout=timeout)
            return data.get("status") in ("ok", "ready")
        except (BreezeError, Exception):
            return False

    def _port_is_free(self, port: int) -> bool:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False
        finally:
            sock.close()

    def _spawn(self, port: int) -> None:
        RUN_DIR.mkdir(parents=True, exist_ok=True)
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        config_path = RUN_DIR / f"breeze_server_{port}.json"
        config = {
            "models": [
                {
                    "path": str(self.model_path),
                    "family": self.model_family,
                    "id": self.model_id,
                    "mode": "offline",
                }
            ]
        }
        config_path.write_text(
            json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        log_path = LOG_DIR / f"breeze_server_{port}.log"
        self._log_handle = open(log_path, "ab", buffering=0)
        command = [
            str(self.server_exe),
            "--config",
            str(config_path),
            "--backend",
            "vulkan",
            "--device",
            "0",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--max-loaded-models",
            "1",
            "--min-free-memory-mb",
            "0",
            "--no-ui",
        ]
        creationflags = (
            subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        )
        with self._lock:
            self._process = subprocess.Popen(
                command,
                cwd=str(self.server_exe.parent),
                stdout=self._log_handle,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
            )
            self._owned = True
            self._detail = "正在启动 Breeze…"
        time.sleep(0.8)
        if self._process.poll() is not None:
            raise EngineError(self._log_tail() or "Breeze 进程提前退出")

    def _wait_health(self, port: int, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._health_ok(port, timeout=2):
                return
            process = self._process
            if process is not None and process.poll() is not None:
                raise EngineError(self._log_tail() or "Breeze 进程提前退出")
            time.sleep(1.0)
        raise EngineError(
            f"Breeze 在 {int(timeout)} 秒内没有就绪；请查看日志 "
            f"{LOG_DIR / f'breeze_server_{port}.log'}"
        )

    def _log_tail(self, limit: int = 1800) -> str:
        path = LOG_DIR / f"breeze_server_{self._port or self.preferred_port}.log"
        try:
            data = path.read_bytes()[-limit:]
            return data.decode("utf-8", errors="replace").strip()
        except OSError:
            return ""

    def _stop_owned_process(self) -> None:
        with self._lock:
            process = self._process
            owned = self._owned
            self._process = None
            self._owned = False
            if self._log_handle:
                try:
                    self._log_handle.close()
                except Exception:
                    pass
                self._log_handle = None
        if owned and process and process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=5)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass
