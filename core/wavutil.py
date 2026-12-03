"""Tiny WAV helpers: duration, concatenation, and preview peaks."""

from __future__ import annotations

import wave
from array import array
from pathlib import Path
from typing import Iterable


def duration_seconds(path: str | Path) -> float:
    try:
        with wave.open(str(path), "rb") as wav:
            rate = wav.getframerate()
            if rate <= 0:
                return 0.0
            return wav.getnframes() / float(rate)
    except (OSError, EOFError, wave.Error):
        return 0.0


def concat_wav_files(
    paths: Iterable[str | Path],
    out_path: str | Path,
    gap_ms: int = 400,
) -> float:
    """Concatenate mono/stereo PCM WAVs, inserting ``gap_ms`` of silence."""

    sources = [Path(p) for p in paths]
    if not sources:
        raise ValueError("at least one WAV is required")

    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)

    with wave.open(str(sources[0]), "rb") as first:
        channels = first.getnchannels()
        sampwidth = first.getsampwidth()
        rate = first.getframerate()
        frames = [first.readframes(first.getnframes())]

    for source in sources[1:]:
        with wave.open(str(source), "rb") as wav:
            if (
                wav.getnchannels() != channels
                or wav.getsampwidth() != sampwidth
                or wav.getframerate() != rate
            ):
                raise ValueError(f"WAV format mismatch: {source}")
            frames.append(wav.readframes(wav.getnframes()))

    silence_frames = max(0, int(rate * gap_ms / 1000))
    silence = b"\x00" * (silence_frames * channels * sampwidth)
    payload = silence.join(frames)

    with wave.open(str(target), "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(sampwidth)
        out.setframerate(rate)
        out.writeframes(payload)

    return duration_seconds(target)


def peaks_from_wav(path: str | Path, bars: int = 64) -> list[float]:
    """Return normalized absolute peaks for a simple waveform preview."""

    if bars <= 0:
        return []
    try:
        with wave.open(str(path), "rb") as wav:
            channels = wav.getnchannels()
            width = wav.getsampwidth()
            frames = wav.getnframes()
            raw = wav.readframes(frames)
    except (OSError, EOFError, wave.Error):
        return [0.0] * bars

    if width != 2 or frames <= 0:
        return [0.0] * bars

    samples = array("h")
    samples.frombytes(raw)
    if channels > 1:
        samples = array("h", samples[::channels])
    if not samples:
        return [0.0] * bars

    bucket = max(1, len(samples) // bars)
    peaks: list[float] = []
    for index in range(bars):
        start = index * bucket
        end = len(samples) if index == bars - 1 else min(len(samples), start + bucket)
        chunk = samples[start:end]
        peak = max((abs(value) for value in chunk), default=0)
        peaks.append(peak)

    ceiling = max(peaks, default=0)
    if ceiling <= 0:
        return [0.0] * bars
    return [round(value / ceiling, 4) for value in peaks]
