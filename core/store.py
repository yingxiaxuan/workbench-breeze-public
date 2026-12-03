"""Small JSON + WAV take store; no database needed for the MVP."""

from __future__ import annotations

import json
import re
from pathlib import Path

from core.settings import MAX_RECENT

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def safe_take_id(take_id: str) -> str:
    if not isinstance(take_id, str) or not _ID_RE.fullmatch(take_id):
        raise ValueError("invalid take id")
    return take_id


class TakeStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def audio_path(self, take_id: str) -> Path:
        return self.root / f"{safe_take_id(take_id)}.wav"

    def meta_path(self, take_id: str) -> Path:
        return self.root / f"{safe_take_id(take_id)}.json"

    def write(self, take: dict, wav_bytes: bytes) -> dict:
        take_id = safe_take_id(take["id"])
        audio = self.audio_path(take_id)
        audio.write_bytes(wav_bytes)
        self._write_meta(take_id, take)
        return take

    def get(self, take_id: str) -> dict:
        path = self.meta_path(take_id)
        if not path.exists():
            raise FileNotFoundError(f"take not found: {take_id}")
        return json.loads(path.read_text(encoding="utf-8"))

    def set_saved(self, take_id: str, saved: bool) -> dict:
        take = self.get(take_id)
        take["saved"] = bool(saved)
        self._write_meta(take_id, take)
        return take

    def list(
        self,
        limit: int | None = None,
        saved: bool | None = None,
    ) -> list[dict]:
        items: list[dict] = []
        for path in self.root.glob("*.json"):
            try:
                take = json.loads(path.read_text(encoding="utf-8"))
                if not take.get("id"):
                    continue
                if saved is not None and bool(take.get("saved")) != saved:
                    continue
                items.append(take)
            except (OSError, ValueError):
                continue
        items.sort(key=lambda item: item.get("createdAt", ""), reverse=True)
        if limit is not None:
            return items[: max(0, limit)]
        return items

    def recent(self, limit: int = MAX_RECENT) -> list[dict]:
        """Unsaved takes only: saving a take moves it to the saved shelf."""
        return self.list(limit=limit, saved=False)

    def saved(self) -> list[dict]:
        """Saved takes are never capped or auto-deleted."""
        return self.list(saved=True)

    def prune_recent(self, limit: int = MAX_RECENT) -> list[str]:
        """Delete the oldest unsaved takes beyond the recent limit."""
        stale = self.list(saved=False)[max(0, limit) :]
        removed: list[str] = []
        for take in reversed(stale):
            take_id = take["id"]
            self.remove(take_id)
            removed.append(take_id)
        return removed

    def remove(self, take_id: str) -> None:
        self.audio_path(take_id).unlink(missing_ok=True)
        self.meta_path(take_id).unlink(missing_ok=True)

    def _write_meta(self, take_id: str, take: dict) -> None:
        path = self.meta_path(take_id)
        temp = path.with_suffix(".json.tmp")
        temp.write_text(
            json.dumps(take, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temp.replace(path)
