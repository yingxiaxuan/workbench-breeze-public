"""First-run setup preferences persisted in ``data/setup.json``."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from core.settings import DATA_DIR

SETUP_FILE = DATA_DIR / "setup.json"
REMINDER_MODES = ("always", "today", "never")

_REMINDER_FIELD = "reminder"
_LAST_PROMPT_DATE_FIELD = "lastPromptDate"
_SELECTED_MODEL_FIELD = "selectedModelId"
_COMPLETED_FIELD = "completed"


def _reminder_mode(data: dict[str, Any]) -> str:
    mode = data.get(_REMINDER_FIELD)
    return mode if mode in REMINDER_MODES else REMINDER_MODES[0]


class SetupPreferences:
    """Small JSON store for the first-run wizard's reminder and model choice."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or SETUP_FILE

    def load(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def reminder(self) -> str:
        return _reminder_mode(self.load())

    def set_reminder(self, mode: str) -> None:
        if mode not in REMINDER_MODES:
            raise ValueError(f"invalid reminder mode: {mode}")
        data = self.load()
        data[_REMINDER_FIELD] = mode
        self._save(data)

    def should_prompt(self, now: datetime | None = None) -> bool:
        data = self.load()
        if data.get(_COMPLETED_FIELD):
            return False
        mode = _reminder_mode(data)
        if mode == "never":
            return False
        if mode == "today":
            current = now or datetime.now()
            return data.get(_LAST_PROMPT_DATE_FIELD) != current.date().isoformat()
        return True

    def mark_prompted(self, now: datetime | None = None) -> None:
        data = self.load()
        current = now or datetime.now()
        data[_LAST_PROMPT_DATE_FIELD] = current.date().isoformat()
        self._save(data)

    def selected_model_id(self) -> str:
        model_id = self.load().get(_SELECTED_MODEL_FIELD)
        return model_id if isinstance(model_id, str) else ""

    def set_selected_model(self, model_id: str) -> None:
        data = self.load()
        data[_SELECTED_MODEL_FIELD] = str(model_id)
        self._save(data)

    def completed(self) -> bool:
        return bool(self.load().get(_COMPLETED_FIELD))

    def mark_completed(self) -> None:
        data = self.load()
        data[_COMPLETED_FIELD] = True
        self._save(data)

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                dir=self.path.parent,
                suffix=".tmp",
                delete=False,
            ) as handle:
                temp_path = handle.name
                json.dump(data, handle, ensure_ascii=False, indent=2)
            os.replace(temp_path, self.path)
        except OSError:
            if temp_path is not None:
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass
            raise
