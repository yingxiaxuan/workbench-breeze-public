"""Small JSON store for favourite seeds and their notes."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

from core.settings import MAX_SEED, MAX_SEED_NOTE


class SeedFavoriteError(ValueError):
    """Invalid seed or note."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_seed(value) -> int:
    if isinstance(value, bool):
        raise SeedFavoriteError("seed 必须是 1–2147483647 的整数")
    try:
        seed = int(value)
    except (TypeError, ValueError) as exc:
        raise SeedFavoriteError("seed 必须是 1–2147483647 的整数") from exc
    if not 1 <= seed <= MAX_SEED:
        raise SeedFavoriteError("seed 必须是 1–2147483647 的整数")
    return seed


def _normalize_note(value) -> str:
    note = str(value or "").strip()
    if len(note) > MAX_SEED_NOTE:
        raise SeedFavoriteError(f"备注最多 {MAX_SEED_NOTE} 字")
    return note


class SeedFavorites:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = Lock()

    def _read(self) -> list[dict]:
        if not self.path.exists():
            return []
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        items = raw.get("items", []) if isinstance(raw, dict) else []
        if not isinstance(items, list):
            return []
        cleaned = []
        for item in items:
            if not isinstance(item, dict):
                continue
            try:
                seed = _normalize_seed(item.get("seed"))
            except SeedFavoriteError:
                continue
            cleaned.append(
                {
                    "seed": seed,
                    "note": _normalize_note(item.get("note")),
                    "createdAt": str(item.get("createdAt") or _now()),
                    "updatedAt": str(item.get("updatedAt") or ""),
                }
            )
        return cleaned

    def _write(self, items: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"version": 1, "items": items}, ensure_ascii=False, indent=2
        )
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, self.path)

    def list(self) -> list[dict]:
        with self._lock:
            items = self._read()
        items.sort(key=lambda item: item.get("updatedAt") or "", reverse=True)
        return items

    def get(self, seed: int) -> dict | None:
        wanted = _normalize_seed(seed)
        return next((item for item in self.list() if item["seed"] == wanted), None)

    def upsert(self, seed, note="") -> dict:
        normalized_seed = _normalize_seed(seed)
        normalized_note = _normalize_note(note)
        with self._lock:
            items = self._read()
            existing = next(
                (item for item in items if item["seed"] == normalized_seed), None
            )
            now = _now()
            if existing:
                existing["note"] = normalized_note
                existing["updatedAt"] = now
                result = existing
            else:
                result = {
                    "seed": normalized_seed,
                    "note": normalized_note,
                    "createdAt": now,
                    "updatedAt": now,
                }
                items.append(result)
            self._write(items)
        return dict(result)

    def remove(self, seed) -> bool:
        normalized_seed = _normalize_seed(seed)
        with self._lock:
            items = self._read()
            kept = [item for item in items if item["seed"] != normalized_seed]
            if len(kept) == len(items):
                return False
            self._write(kept)
        return True
