"""配音工作台 MVP launcher.

Run with any Python 3.11+ interpreter:
    python app.pyw
Headless API (for smoke tests):
    python app.pyw --headless
"""

from __future__ import annotations

import argparse
import ctypes
import logging
import shutil
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from core.adapters import AdapterManager  # noqa: E402
from core.design_service import DesignService  # noqa: E402
from core.designs import DesignStore  # noqa: E402
from core.engine import BreezeEngine  # noqa: E402
from core.environments import EnvironmentManager  # noqa: E402
from core.http_api import ApiServer, AppContext  # noqa: E402
from core.models import default_model  # noqa: E402
from core.service import SynthesisService  # noqa: E402
from core.settings import (
    DESIGNS_DIR,
    LOG_DIR,
    TAKES_DIR,
    VOICES_DIR,
    WEB_DIR,
    ensure_dirs,
)
from core.setup import SetupManager  # noqa: E402
from core.startup import start_engine_if_ready  # noqa: E402
from core.store import TakeStore  # noqa: E402
from core.voice import (  # noqa: E402
    DEFAULT_VOICE_ID,
    ensure_default_voice,
    list_voices,
    load_voice,
    voice_pack_bytes,
)

LOG = logging.getLogger("breeze.app")


def setup_logging() -> None:
    ensure_dirs()
    handler = RotatingFileHandler(
        LOG_DIR / "app.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if sys.stderr is not None:
        console = logging.StreamHandler()
        console.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        root.addHandler(console)


def fatal(message: str) -> None:
    LOG.error(message)
    try:
        ctypes.windll.user32.MessageBoxW(0, message, "配音工作台", 0x10)
    except Exception:
        pass


class Bridge:
    """Native methods exposed to the WebView as window.pywebview.api."""

    def __init__(
        self,
        store: TakeStore,
        designs: DesignStore | None = None,
        voices_root: Path | None = None,
    ) -> None:
        self.store = store
        self.designs = designs
        self.voices_root = voices_root

    def export_take(self, take_id: str) -> dict:
        try:
            source = self.store.audio_path(take_id)
            if not source.exists():
                return {"ok": False, "error": "这条录音不存在"}
            import webview

            window = webview.windows[0]
            result = window.create_file_dialog(
                webview.FileDialog.SAVE,
                save_filename=f"配音_{take_id}.wav",
                file_types=("WAV 音频 (*.wav)",),
            )
            if not result:
                return {"ok": False, "cancelled": True}
            target = Path(result[0] if isinstance(result, (list, tuple)) else result)
            if target.suffix.lower() != ".wav":
                target = target.with_suffix(".wav")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            return {"ok": True, "path": str(target)}
        except Exception as exc:  # noqa: BLE001 - returned to the UI
            LOG.exception("export failed")
            return {"ok": False, "error": str(exc)}

    def save_design_candidate(self, batch_id: str, index: int) -> dict:
        try:
            if self.designs is None:
                return {"ok": False, "error": "音色工坊未配置"}
            source = self.designs.candidate_path(batch_id, int(index))
            import webview

            result = webview.windows[0].create_file_dialog(
                webview.FileDialog.SAVE,
                save_filename=f"音色候选_{int(index):02d}.wav",
                file_types=("WAV 音频 (*.wav)",),
            )
            if not result:
                return {"ok": False, "cancelled": True}
            target = Path(result[0] if isinstance(result, (list, tuple)) else result)
            if target.suffix.lower() != ".wav":
                target = target.with_suffix(".wav")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            return {"ok": True, "path": str(target)}
        except Exception as exc:  # noqa: BLE001
            LOG.exception("save design candidate failed")
            return {"ok": False, "error": str(exc)}

    def save_voice_pack(self, voice_id: str) -> dict:
        try:
            if self.voices_root is None:
                return {"ok": False, "error": "音色库未配置"}
            filename, payload = voice_pack_bytes(self.voices_root, voice_id)
            import webview

            result = webview.windows[0].create_file_dialog(
                webview.FileDialog.SAVE,
                save_filename=filename,
                file_types=("音色包 (*.zip)",),
            )
            if not result:
                return {"ok": False, "cancelled": True}
            target = Path(result[0] if isinstance(result, (list, tuple)) else result)
            if target.suffix.lower() != ".zip":
                target = target.with_suffix(".zip")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)
            return {"ok": True, "path": str(target)}
        except Exception as exc:  # noqa: BLE001
            LOG.exception("save voice pack failed")
            return {"ok": False, "error": str(exc)}

    def open_folder(self, path: str) -> dict:
        try:
            import os

            folder = Path(path).parent if Path(path).suffix else Path(path)
            os.startfile(str(folder))
            return {"ok": True}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def pick_import_folder(self) -> dict:
        try:
            import webview

            result = webview.windows[0].create_file_dialog(
                webview.FileDialog.FOLDER,
                allow_multiple=False,
            )
            if not result:
                return {"ok": False, "cancelled": True}
            path = result[0] if isinstance(result, (list, tuple)) else result
            return {"ok": True, "path": str(path)}
        except Exception as exc:  # noqa: BLE001
            LOG.exception("pick voice folder failed")
            return {"ok": False, "error": str(exc)}

    def pick_import_file(self) -> dict:
        try:
            import webview

            result = webview.windows[0].create_file_dialog(
                webview.FileDialog.OPEN,
                allow_multiple=False,
                file_types=("音色包 (*.zip;*.json)", "所有文件 (*.*)"),
            )
            if not result:
                return {"ok": False, "cancelled": True}
            path = result[0] if isinstance(result, (list, tuple)) else result
            return {"ok": True, "path": str(path)}
        except Exception as exc:  # noqa: BLE001
            LOG.exception("pick voice file failed")
            return {"ok": False, "error": str(exc)}


    def pick_gguf_file(self) -> dict:
        try:
            import webview

            result = webview.windows[0].create_file_dialog(
                webview.FileDialog.OPEN,
                allow_multiple=False,
                file_types=("GGUF 模型 (*.gguf)", "所有文件 (*.*)"),
            )
            if not result:
                return {"ok": False, "cancelled": True}
            path = result[0] if isinstance(result, (list, tuple)) else result
            return {"ok": True, "path": str(path)}
        except Exception as exc:  # noqa: BLE001
            LOG.exception("pick gguf file failed")
            return {"ok": False, "error": str(exc)}


def _bootstrap_voice() -> dict:
    """Return the startup voice, installing the bundled default when needed.

    Every release ships exactly one neutral voice, so a fresh install always
    has a usable reference without any machine-specific configuration.
    """

    try:
        return ensure_default_voice(VOICES_DIR)
    except (OSError, ValueError):
        pass

    try:
        return load_voice(VOICES_DIR, DEFAULT_VOICE_ID)
    except (OSError, ValueError):
        pass

    voices = list_voices(VOICES_DIR)
    if voices:
        return voices[0]

    raise RuntimeError(
        "没有可用音色。安装包缺少 assets/voices/default/ref.wav，"
        "请重新安装，或在设置向导中导入一个音色。"
    )


def build_context() -> tuple[AppContext, ApiServer, AdapterManager]:
    ensure_dirs()
    voice = _bootstrap_voice()
    if not voice.get("id"):
        raise RuntimeError("默认音色导入异常")

    store = TakeStore(TAKES_DIR)
    removed = store.prune_recent()
    if removed:
        LOG.info("pruned %s old recent takes", len(removed))
    model = default_model()
    engine = AdapterManager(model)
    voices = list_voices(VOICES_DIR)
    service = SynthesisService(
        voice=voice,
        backend=engine,
        store=store,
        voice_lookup=lambda voice_id: load_voice(VOICES_DIR, voice_id),
        model_id=model["id"],
        model_name=model["name"],
    )
    design_store = DesignStore(DESIGNS_DIR)
    design_store.cleanup()
    design_service = DesignService(
        engine=engine,
        store=design_store,
        model_id=model["id"],
        model_name=model["name"],
    )
    environments = EnvironmentManager()
    setup = SetupManager(environments=environments)
    context = AppContext(
        voice=voice,
        engine=engine,
        service=service,
        store=store,
        web_dir=WEB_DIR,
        voices_root=VOICES_DIR,
        design_store=design_store,
        design_service=design_service,
        environments=environments,
        setup=setup,
        adapters=engine,
    )
    LOG.info("voice library: %s", ", ".join(v.get("name", "?") for v in voices))
    api = ApiServer(context)
    return context, api, engine


def run_headless(context: AppContext, api: ApiServer, engine: AdapterManager) -> None:
    port = api.start()
    engine.start_async()
    print(f"API_PORT={port}", flush=True)
    print(f"VOICE={context.voice.get('name')}", flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        engine.stop()
        api.stop()


_SINGLETON_MUTEX = None
_MUTEX_NAME = "Local\\BreezeWorkbenchGui"


def _focus_existing_window() -> bool:
    """Bring an already-running workbench window to the foreground."""
    user32 = ctypes.windll.user32
    for _ in range(20):
        hwnd = user32.FindWindowW(None, "配音工作台")
        if hwnd:
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            user32.BringWindowToTop(hwnd)
            return True
        time.sleep(0.15)
    return False


def run_gui(context: AppContext, api: ApiServer, engine: AdapterManager) -> None:
    import webview

    port = api.start()
    start_engine_if_ready(context, engine)
    bridge = Bridge(
        context.store,
        designs=context.design_store,
        voices_root=context.voices_root,
    )
    window = webview.create_window(
        "配音工作台",
        f"http://127.0.0.1:{port}/",
        width=1180,
        height=860,
        min_size=(960, 720),
        background_color="#111318",
        js_api=bridge,
    )
    try:
        webview.start(debug=False)
    finally:
        engine.stop()
        api.stop()
        LOG.info("app closed")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()

    if not args.headless:
        global _SINGLETON_MUTEX
        kernel32 = ctypes.windll.kernel32
        _SINGLETON_MUTEX = kernel32.CreateMutexW(None, False, _MUTEX_NAME)
        if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            _focus_existing_window()
            return 0

    setup_logging()
    try:
        context, api, engine = build_context()
    except Exception as exc:  # noqa: BLE001
        fatal(f"启动失败：{exc}")
        return 1

    if args.headless:
        run_headless(context, api, engine)
    else:
        run_gui(context, api, engine)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
