"""Session-scoped voice-design candidates.

A design batch lives only for the current app run: the launcher clears
``data/designs`` on startup.  The audio is kept on disk (not in memory) so the
UI can stream it and the native save dialog can copy it, just like a take.
"""

from __future__ import annotations

import json
import re
import secrets
import shutil
from datetime import datetime, timezone
from pathlib import Path

from core.wavutil import duration_seconds, peaks_from_wav

BATCH_ID_RE = re.compile(r"^[a-f0-9]{12}$")


class DesignError(ValueError):
    """A user-facing design/session problem."""


class DesignStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def cleanup(self) -> None:
        """Discard drafts from an earlier app run."""
        if self.root.exists():
            shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True, exist_ok=True)

    def create(
        self,
        description: str,
        text: str,
        model_id: str,
        model_name: str,
        guidance_scale: float,
        candidates: list[dict],
    ) -> dict:
        if not candidates:
            raise DesignError("没有可保存的候选")
        self.root.mkdir(parents=True, exist_ok=True)
        batch_id = secrets.token_hex(6)
        batch_dir = self.root / batch_id
        batch_dir.mkdir(parents=True, exist_ok=False)
        try:
            items = []
            for index, candidate in enumerate(candidates, start=1):
                audio = candidate.get("audio")
                if not isinstance(audio, (bytes, bytearray)) or not audio:
                    raise DesignError("候选音频为空")
                filename = f"candidate_{index}.wav"
                path = batch_dir / filename
                path.write_bytes(audio)
                items.append(
                    {
                        "index": index,
                        "seed": int(candidate["seed"]),
                        "elapsed": round(float(candidate.get("elapsed", 0)), 2),
                        "duration": round(duration_seconds(path), 2),
                        "peaks": peaks_from_wav(path, 56),
                        "file": filename,
                    }
                )
            batch = {
                "batchId": batch_id,
                "description": description,
                "text": text,
                "modelId": model_id,
                "modelName": model_name,
                "guidanceScale": float(guidance_scale),
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "candidates": items,
            }
            self._write_json(batch_dir / "batch.json", batch)
            return batch
        except Exception:
            shutil.rmtree(batch_dir, ignore_errors=True)
            raise

    def load(self, batch_id: str) -> dict:
        if not BATCH_ID_RE.fullmatch(batch_id or ""):
            raise DesignError("候选批次不存在")
        batch_dir = (self.root / batch_id).resolve()
        if batch_dir.parent != self.root.resolve():
            raise DesignError("候选批次路径不合法")
        path = batch_dir / "batch.json"
        if not path.is_file():
            raise DesignError("候选批次不存在或已过期")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DesignError("候选批次数据损坏") from exc
        if data.get("batchId") != batch_id:
            raise DesignError("候选批次身份不一致")
        return data

    def candidate_path(self, batch_id: str, index: int) -> Path:
        batch = self.load(batch_id)
        for item in batch.get("candidates", []):
            if item.get("index") == index:
                path = (self.root / batch_id / item["file"]).resolve()
                if path.parent != (self.root / batch_id).resolve():
                    raise DesignError("候选音频路径不合法")
                if not path.is_file():
                    raise DesignError("候选音频不存在")
                return path
        raise DesignError("候选编号不存在")

    @staticmethod
    def _write_json(path: Path, data: dict) -> None:
        temp = path.with_suffix(".json.tmp")
        temp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temp.replace(path)
