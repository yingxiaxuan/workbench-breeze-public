"""The MVP's one-shot dubbing flow: split, synthesize, join, store."""

from __future__ import annotations

import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from core.settings import (
    CHUNK_MIN,
    CHUNK_GAP_MS,
    GUIDANCE_SCALE,
    NO_REFERENCE_INSTRUCTS,
    NO_REFERENCE_VOICE_NAME,
    TEMPERATURE,
    TOP_K,
)
from core.store import TakeStore
from core.textsplit import split_text
from core.voice import compose_instruct
from core.wavutil import concat_wav_files, peaks_from_wav


class GenerationCancelled(RuntimeError):
    """Raised when the user stops a running generation."""


class SynthesisService:
    def __init__(
        self,
        voice: dict,
        backend,
        store: TakeStore,
        chunk_chars: int = 0,
        gap_ms: int = CHUNK_GAP_MS,
        guidance_scale: float = GUIDANCE_SCALE,
        temperature: float = TEMPERATURE,
        top_k: int = TOP_K,
        voice_lookup=None,
        model_id: str = "",
        model_name: str = "",
    ) -> None:
        self.voice = voice
        self.backend = backend
        self.store = store
        self.chunk_chars = chunk_chars
        self.gap_ms = gap_ms
        self.guidance_scale = guidance_scale
        self.temperature = temperature
        self.top_k = top_k
        self.voice_lookup = voice_lookup
        self.model_id = model_id
        self.model_name = model_name

    def _voice_for(self, voice_id: str | None) -> dict:
        voice = self.voice
        if voice_id and voice_id != voice.get("id"):
            if self.voice_lookup is None:
                raise ValueError(f"未知音色: {voice_id}")
            voice = self.voice_lookup(voice_id)
        return voice

    @staticmethod
    def _check_cancel(cancel_check) -> None:
        if cancel_check is not None and cancel_check():
            raise GenerationCancelled("已取消生成")

    @staticmethod
    def _is_capacity_error(error: Exception) -> bool:
        message = str(error).lower()
        needles = (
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
        return any(needle in message for needle in needles)

    def generate(
        self,
        emotion: str,
        text: str,
        seed: int | None = None,
        voice_id: str | None = None,
        no_reference: bool = False,
        model_id: str | None = None,
        model_name: str | None = None,
        guidance_scale: float | None = None,
        temperature: float | None = None,
        top_k: int | None = None,
        gap_ms: int | None = None,
        auto_chunk: bool = False,
        chunk_chars: int | None = None,
        cancel_check=None,
    ) -> dict:
        cleaned_text = (text or "").strip()
        if not cleaned_text:
            raise ValueError("请输入要配音的内容")
        cleaned_emotion = (emotion or "").strip()
        no_reference = bool(no_reference)
        voice = None if no_reference else self._voice_for(voice_id)

        # There is no product-level character limit.  When auto chunk is on we
        # split at the requested (manually set or detected) size; when it is off
        # we send the whole text once and only degrade after a real backend
        # capacity failure.
        limit = int(chunk_chars or self.chunk_chars or 0)
        if auto_chunk and limit <= 0:
            raise ValueError("请设置自动分段字数，或先执行本机检测")
        chunks = [cleaned_text] if not auto_chunk else split_text(cleaned_text, limit)
        if not chunks:
            raise ValueError("请输入要配音的内容")

        seed = int(seed) if seed is not None else _new_seed()
        guidance = self.guidance_scale if guidance_scale is None else float(guidance_scale)
        temperature_value = (
            self.temperature if temperature is None else float(temperature)
        )
        candidates = self.top_k if top_k is None else int(top_k)
        gap = self.gap_ms if gap_ms is None else int(gap_ms)
        resolved_model_id = model_id or self.model_id
        resolved_model_name = model_name or self.model_name
        if no_reference:
            # A random seed chooses both the take seed and one of the neutral
            # timbre descriptions; a user-supplied emotion wins instead.
            instruct = (
                cleaned_emotion
                or NO_REFERENCE_INSTRUCTS[seed % len(NO_REFERENCE_INSTRUCTS)]
            ).strip()
        else:
            instruct = compose_instruct(voice, cleaned_emotion)

        self._check_cancel(cancel_check)
        try:
            return self._render(
                cleaned_text,
                cleaned_emotion,
                voice,
                instruct,
                chunks,
                limit,
                auto_chunk,
                seed,
                guidance,
                temperature_value,
                candidates,
                gap,
                resolved_model_id,
                resolved_model_name,
                cancel_check,
                degraded=False,
                degraded_reason="",
                no_reference=no_reference,
            )
        except GenerationCancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - classify real backend failures
            if not self._is_capacity_error(exc):
                raise
            self._check_cancel(cancel_check)

            # Degrade instead of blocking: first halve an auto-chunk limit, or
            # split a previously unsplit request at a conservative fallback.
            fallback_limit = None
            fallback_reason = ""
            if auto_chunk and limit > CHUNK_MIN:
                fallback_limit = max(CHUNK_MIN, min(limit - 1, limit // 2))
                fallback_reason = (
                    f"性能不足，已自动把分段字数从 {limit} 降到 {fallback_limit}"
                )
            elif not auto_chunk:
                fallback_limit = max(
                    CHUNK_MIN,
                    min(200, max(CHUNK_MIN, len(cleaned_text) // 4)),
                )
                fallback_reason = (
                    f"整句生成超出当前性能，已自动按每段 {fallback_limit} 字降级生成"
                )
            if fallback_limit is None:
                raise
            fallback_chunks = split_text(cleaned_text, fallback_limit)
            if len(fallback_chunks) <= 1:
                raise
            self._check_cancel(cancel_check)
            return self._render(
                cleaned_text,
                cleaned_emotion,
                voice,
                instruct,
                fallback_chunks,
                fallback_limit,
                True,
                seed,
                guidance,
                temperature_value,
                candidates,
                gap,
                resolved_model_id,
                resolved_model_name,
                cancel_check,
                degraded=True,
                degraded_reason=fallback_reason,
                no_reference=no_reference,
            )

    def _render(
        self,
        cleaned_text: str,
        cleaned_emotion: str,
        voice: dict | None,
        instruct: str,
        chunks: list[str],
        limit: int,
        auto_chunk: bool,
        seed: int,
        guidance: float,
        temperature_value: float,
        candidates: int,
        gap: int,
        resolved_model_id: str,
        resolved_model_name: str,
        cancel_check,
        *,
        degraded: bool,
        degraded_reason: str,
        no_reference: bool = False,
    ) -> dict:
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="breeze-take-") as temp_dir:
            temp = Path(temp_dir)
            chunk_files: list[Path] = []
            for index, chunk in enumerate(chunks):
                self._check_cancel(cancel_check)
                if no_reference:
                    audio = self.backend.design(
                        chunk,
                        instruct,
                        seed,
                        guidance,
                        temperature_value,
                        candidates,
                    )
                else:
                    audio = self.backend.synthesize(
                        voice,
                        chunk,
                        instruct,
                        seed,
                        guidance,
                        temperature_value,
                        candidates,
                    )
                self._check_cancel(cancel_check)
                chunk_path = temp / f"{index:03d}.wav"
                chunk_path.write_bytes(audio)
                chunk_files.append(chunk_path)

            take_id = _new_take_id()
            final_path = temp / "final.wav"
            duration = concat_wav_files(chunk_files, final_path, gap)
            wav_bytes = final_path.read_bytes()
            peaks = peaks_from_wav(final_path, bars=64)

        elapsed = round(time.monotonic() - started, 2)
        take = {
            "id": take_id,
            "createdAt": datetime.now(timezone.utc).isoformat(),
            "text": cleaned_text,
            "emotion": cleaned_emotion,
            "instruct": instruct,
            "instructSource": (
                "emotion" if cleaned_emotion else ("random" if no_reference else "voice")
            ),
            "voiceId": "" if no_reference else voice.get("id", ""),
            "voiceName": (
                NO_REFERENCE_VOICE_NAME if no_reference else voice.get("name", "")
            ),
            "noReference": bool(no_reference),
            "modelId": resolved_model_id,
            "modelName": resolved_model_name,
            "seed": seed,
            "chunks": chunks,
            "chunkCount": len(chunks),
            "autoChunk": bool(auto_chunk),
            "chunkChars": limit,
            "duration": round(duration, 3),
            "elapsed": elapsed,
            "guidanceScale": guidance,
            "temperature": temperature_value,
            "topK": candidates,
            "gapMs": gap,
            "saved": False,
            "peaks": peaks,
            "degraded": bool(degraded),
            "degradedReason": degraded_reason,
        }
        self.store.write(take, wav_bytes)
        self.store.prune_recent()
        take["audioUrl"] = f"/api/audio/{take_id}.wav"
        return take

    def detect_limit(
        self,
        voice_id: str | None = None,
        start: int = 15,
        step: int = 15,
        ceiling: int = 300,
        cancel_check=None,
        probe_timeout: float = 45.0,
    ) -> dict:
        """Probe the active model in +step increments and return the last
        length that completed without a backend/capacity error."""

        voice = self._voice_for(voice_id)
        instruct = compose_instruct(voice, "")
        last_ok = 0
        attempts: list[dict] = []
        step = max(1, int(step))
        start = max(1, int(start))
        ceiling = max(start, int(ceiling))
        for length in range(start, ceiling + 1, step):
            self._check_cancel(cancel_check)
            started = time.monotonic()
            try:
                try:
                    self.backend.synthesize(
                        voice,
                        _probe_text(length),
                        instruct,
                        1234567,
                        self.guidance_scale,
                        self.temperature,
                        self.top_k,
                        timeout=probe_timeout,
                    )
                except TypeError:
                    # Test doubles and older engines may not accept timeout.
                    self.backend.synthesize(
                        voice,
                        _probe_text(length),
                        instruct,
                        1234567,
                        self.guidance_scale,
                        self.temperature,
                        self.top_k,
                    )
            except Exception as exc:  # noqa: BLE001 - this is a capability probe
                if cancel_check is not None and cancel_check():
                    raise GenerationCancelled("已取消检测") from exc
                attempts.append(
                    {
                        "chars": length,
                        "ok": False,
                        "elapsed": round(time.monotonic() - started, 2),
                        "error": str(exc),
                    }
                )
                return {
                    "limit": last_ok,
                    "capped": False,
                    "attempts": attempts,
                    "error": str(exc),
                }
            last_ok = length
            attempts.append(
                {
                    "chars": length,
                    "ok": True,
                    "elapsed": round(time.monotonic() - started, 2),
                }
            )
            self._check_cancel(cancel_check)
        return {
            "limit": last_ok,
            "capped": last_ok >= ceiling,
            "attempts": attempts,
            "error": "",
        }


def _probe_text(length: int) -> str:
    base = "今天天气很好，我们慢慢把这句话说完整。"
    length = max(1, int(length))
    text = (base * (length // len(base) + 2))[:length]
    return text or "你好。"

def _new_seed() -> int:
    return uuid.uuid4().int % 2_147_483_647 + 1


def _new_take_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"{stamp}_{uuid.uuid4().hex[:6]}"
