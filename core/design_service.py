"""Voice-design orchestration on top of the shared Breeze engine."""

from __future__ import annotations

import secrets
import tempfile
import time
from pathlib import Path

from core.designs import DesignStore
from core.service import GenerationCancelled
from core.textsplit import split_text
from core.wavutil import concat_wav_files
from core.settings import (
    DESIGN_COUNT,
    DESIGN_GUIDANCE,
    MAX_SEED,
    MIN_DESIGN_TEXT,
    TEMPERATURE,
    TOP_K,
)


class DesignService:
    def __init__(
        self,
        engine,
        store: DesignStore,
        model_id: str,
        model_name: str,
    ) -> None:
        self.engine = engine
        self.store = store
        self.model_id = model_id
        self.model_name = model_name

    def generate(
        self,
        description: str,
        text: str,
        seed: int | None = None,
        count: int = DESIGN_COUNT,
        guidance_scale: float = DESIGN_GUIDANCE,
        temperature: float = TEMPERATURE,
        top_k: int = TOP_K,
        max_text: int | None = None,
        model_id: str | None = None,
        model_name: str | None = None,
        cancel_check=None,
    ) -> dict:
        prompt = (description or "").strip()
        script = (text or "").strip()
        text_limit = max(MIN_DESIGN_TEXT, int(max_text)) if max_text else 0
        if not prompt:
            raise ValueError("请描述你想要的音色")
        if len(script) < MIN_DESIGN_TEXT:
            raise ValueError(f"试听台词至少 {MIN_DESIGN_TEXT} 字")
        if not 1 <= int(count) <= 4:
            raise ValueError("候选数量必须是 1–4")
        if seed is not None and not 1 <= int(seed) <= MAX_SEED:
            raise ValueError("seed 必须是 1–2147483647 的整数")

        candidates = []
        seeds = []
        for offset in range(int(count)):
            if seed is None:
                candidate_seed = secrets.randbelow(MAX_SEED) + 1
            else:
                candidate_seed = (int(seed) + offset - 1) % MAX_SEED + 1
            seeds.append(candidate_seed)
            self._check_cancel(cancel_check)
            started = time.monotonic()
            audio, degraded = self._design_one(
                script,
                prompt,
                candidate_seed,
                guidance_scale,
                temperature,
                top_k,
                text_limit,
                cancel_check,
            )
            self._check_cancel(cancel_check)
            candidates.append(
                {
                    "seed": candidate_seed,
                    "audio": audio,
                    "elapsed": time.monotonic() - started,
                    "degraded": degraded,
                }
            )

        batch = self.store.create(
            description=prompt,
            text=script,
            model_id=model_id or self.model_id,
            model_name=model_name or self.model_name,
            guidance_scale=guidance_scale,
            candidates=candidates,
        )
        batch["seeds"] = seeds
        batch["degraded"] = any(item.get("degraded") for item in candidates)
        batch["degradedReason"] = (
            "显存不足，已自动把试听台词切段生成"
            if batch["degraded"]
            else ""
        )
        return batch

    @staticmethod
    def _check_cancel(cancel_check) -> None:
        if cancel_check is not None and cancel_check():
            raise GenerationCancelled("已取消生成")

    @staticmethod
    def _capacity_error(error: Exception) -> bool:
        message = str(error).lower()
        return any(
            needle in message
            for needle in (
                "failed to allocate",
                "out of memory",
                "decoder graph",
                "cuda",
                "vulkan",
                "显存",
                "内存不足",
                "oom",
                "timeout",
                "timed out",
                "超时",
                "http 500",
                "http 503",
            )
        )

    def _design_one(
        self,
        script: str,
        prompt: str,
        seed: int,
        guidance_scale: float,
        temperature: float,
        top_k: int,
        text_limit: int,
        cancel_check,
    ) -> tuple[bytes, bool]:
        try:
            return (
                self.engine.design(
                    script, prompt, seed, guidance_scale, temperature, top_k
                ),
                False,
            )
        except Exception as exc:  # noqa: BLE001 - classify backend capacity
            if not self._capacity_error(exc):
                raise
            chunks = split_text(script, max(1, int(text_limit or len(script))))
            if len(chunks) <= 1:
                raise
            self._check_cancel(cancel_check)
            with tempfile.TemporaryDirectory(prefix="design-take-") as temp_dir:
                paths = []
                base = Path(temp_dir)
                for index, chunk in enumerate(chunks):
                    self._check_cancel(cancel_check)
                    audio = self.engine.design(
                        chunk, prompt, seed, guidance_scale, temperature, top_k
                    )
                    self._check_cancel(cancel_check)
                    path = base / f"{index:03d}.wav"
                    path.write_bytes(audio)
                    paths.append(path)
                out = base / "design.wav"
                concat_wav_files(paths, out, 0)
                return out.read_bytes(), True
