"""Paths and constants for the MVP. Environment variables are optional."""

from __future__ import annotations

import json
import os
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
# Machine-specific locations never live in the repository.  They come from the
# BREEZE_TTS_* environment variables, or from this git-ignored file.
LOCAL_SETTINGS_PATH = APP_ROOT / "settings.local.json"


def _local_setting(key: str) -> str:
    """Return the environment override, else the local file value, else ''."""
    env = os.environ.get(key)
    if env:
        return env
    try:
        data = json.loads(LOCAL_SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    value = data.get(key)
    return value if isinstance(value, str) else ""


DATA_DIR = Path(os.environ.get("BREEZE_TTS_DATA", APP_ROOT / "data"))
VOICES_DIR = DATA_DIR / "voices"
TAKES_DIR = DATA_DIR / "takes"
DESIGNS_DIR = DATA_DIR / "designs"
RUN_DIR = DATA_DIR / "run"
LOG_DIR = DATA_DIR / "logs"
ENV_PACKS_DIR = APP_ROOT / "environments"
ENVS_DIR = DATA_DIR / "environments"
WEB_DIR = APP_ROOT / "web"

DEFAULT_VOICE_ID = "default"

AUDIOCPP_SERVER = Path(_local_setting("BREEZE_TTS_SERVER"))
BREEZE_MODEL = Path(_local_setting("BREEZE_TTS_MODEL"))
BREEZE_MODEL_ID = os.environ.get("BREEZE_TTS_MODEL_ID", "breeze_tts_2_q4_0")
BREEZE_PORT = int(os.environ.get("BREEZE_TTS_PORT", "18080"))

# Auto-splitting is driven by a per-device, per-model detection result.
# There is intentionally no product default such as 48; CHUNK_CHARS=0 means
# "unknown until the device/model pair has been measured".
CHUNK_CHARS = 0
CHUNK_MIN = 8
CHUNK_MAX = 200
CHUNK_GAP_MS = 400
GUIDANCE_SCALE = 3.0
TEMPERATURE = 0.9
TOP_K = 50
# Text length is deliberately not a hard product limit: the active model,
# available VRAM and user settings decide what can be generated.  These are
# only safe defaults for the optional auto-split path and the limit probe.
MAX_TEXT_CHARS = None
MAX_EMOTION_CHARS = 200
MAX_RECENT = 15
MAX_SEED = 2_147_483_647
MAX_SEED_NOTE = 120
MAX_DESIGN_DESCRIPTION = 500
MAX_DESIGN_TEXT = 0
MIN_DESIGN_TEXT = 8
DETECT_START_CHARS = 15
DETECT_STEP_CHARS = 15
DETECT_CEILING_CHARS = 300
DESIGN_COUNT = 3
DESIGN_GUIDANCE = 4.0
DEFAULT_DESIGN_TEXT = "今天的风很轻，窗外的树叶慢慢晃动，一切都显得安静而从容。"
# Breeze can synthesize from a text description without a reference clip.
# These neutral descriptions give the no-reference mode a different, plausible
# timbre per seed instead of always producing the same voice.
NO_REFERENCE_VOICE_NAME = "无参考音色（随机）"
NO_REFERENCE_INSTRUCTS = (
    "自然、清晰的中文女声，语气平和，吐字清楚，语速自然",
    "沉稳温和的中文男声，音色干净，节奏舒缓，叙述感强",
    "年轻明亮的中文女声，声音通透，像在讲故事",
    "低沉松弛的中文男声，音色有质感，吐字沉稳",
    "中性、干净的中文声音，语气自然，适合日常旁白",
)
GUIDANCE_MIN, GUIDANCE_MAX = 1.0, 10.0
TEMPERATURE_MIN, TEMPERATURE_MAX = 0.1, 2.0
TOP_K_MIN, TOP_K_MAX = 1, 200
GAP_MS_MIN, GAP_MS_MAX = 0, 2000

ENGINE_START_TIMEOUT = 240.0


def ensure_dirs() -> None:
    for path in (DATA_DIR, VOICES_DIR, TAKES_DIR, DESIGNS_DIR, RUN_DIR, LOG_DIR, ENVS_DIR):
        path.mkdir(parents=True, exist_ok=True)
