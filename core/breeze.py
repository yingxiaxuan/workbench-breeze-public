"""Minimal Breeze TTS 2 HTTP client for the MVP."""

from __future__ import annotations

from typing import Any

import requests


class BreezeError(RuntimeError):
    pass


def build_design_payload(
    model: str,
    text: str,
    instruction: str,
    seed: int,
    guidance_scale: float = 4.0,
    temperature: float = 0.9,
    top_k: int = 50,
) -> dict[str, Any]:
    """Payload for Breeze's native voice-design mode (no reference audio)."""
    cleaned = (text or "").strip()
    prompt = (instruction or "").strip()
    if not cleaned:
        raise ValueError("试听台词不能为空")
    if not prompt:
        raise ValueError("音色描述不能为空")
    return {
        "model": model,
        "input": cleaned,
        "response_format": "wav",
        "instruct": prompt,
        "seed": int(seed),
        "top_k": int(top_k),
        "temperature": float(temperature),
        "guidance_scale": float(guidance_scale),
    }


def build_payload(
    model: str,
    voice: dict,
    text: str,
    instruct: str,
    seed: int,
    guidance_scale: float = 3.0,
    temperature: float = 0.9,
    top_k: int = 50,
) -> dict[str, Any]:
    cleaned = (text or "").strip()
    if not cleaned:
        raise ValueError("text is empty")
    if not voice.get("_refPath"):
        raise ValueError("voice has no reference audio path")

    return {
        "model": model,
        "input": cleaned,
        "response_format": "wav",
        "voice_ref": voice["_refPath"],
        "reference_text": voice.get("refText", ""),
        "instruct": (instruct or "").strip(),
        "seed": int(seed),
        "top_k": int(top_k),
        "temperature": float(temperature),
        "guidance_scale": float(guidance_scale),
    }


class BreezeClient:
    def __init__(
        self,
        base_url: str,
        model: str,
        timeout: float = 300.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.session = requests.Session()

    def health(self, timeout: float = 2.0) -> dict:
        response = self.session.get(f"{self.base_url}/health", timeout=timeout)
        if response.status_code != 200:
            raise BreezeError(f"Breeze health HTTP {response.status_code}")
        return response.json()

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
        payload = build_payload(
            self.model,
            voice,
            text,
            instruct,
            seed,
            guidance_scale,
            temperature,
            top_k,
        )
        return self._post(payload, "合成", timeout=timeout)

    def design(
        self,
        text: str,
        instruction: str,
        seed: int,
        guidance_scale: float = 4.0,
        temperature: float = 0.9,
        top_k: int = 50,
    ) -> bytes:
        payload = build_design_payload(
            self.model,
            text,
            instruction,
            seed,
            guidance_scale,
            temperature,
            top_k,
        )
        return self._post(payload, "音色生成")

    def _post(
        self, payload: dict, operation: str, timeout: float | None = None
    ) -> bytes:
        try:
            response = self.session.post(
                f"{self.base_url}/v1/audio/speech",
                json=payload,
                timeout=timeout or self.timeout,
            )
        except requests.RequestException as exc:
            raise BreezeError(f"无法连接 Breeze 引擎: {exc}") from exc

        if response.status_code != 200:
            detail = (response.text or "").strip()[:400]
            raise BreezeError(
                f"Breeze {operation}失败（HTTP {response.status_code}）：{detail}"
            )

        audio = response.content
        if not audio.startswith(b"RIFF"):
            raise BreezeError("Breeze 返回的不是 WAV 音频")
        return audio
