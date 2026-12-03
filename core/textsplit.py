"""Small, dependency-free text splitter for model-sized chunks.

The splitter is intentionally conservative: it prefers sentence boundaries,
then commas, and only hard-splits as a last resort. Punctuation inside paired
quotes / brackets is not treated as a boundary.
"""

from __future__ import annotations

SENTENCE_END = set("。！？!?；;…\n")
COMMA_BREAK = set("，,、；;：:")
OPEN_TO_CLOSE = {
    "“": "”",
    "‘": "’",
    "「": "」",
    "『": "』",
    "（": "）",
    "(": ")",
    "《": "》",
    "【": "】",
    "[": "]",
    "{": "}",
}
CLOSERS = set(OPEN_TO_CLOSE.values())


def split_text(text: str, max_chars: int) -> list[str]:
    """Split ``text`` into chunks no longer than ``max_chars``.

    Empty / whitespace-only input returns an empty list. The returned chunks
    preserve order and, for normal prose without newlines, preserve all
    non-boundary characters.
    """

    if max_chars <= 0:
        raise ValueError("max_chars must be positive")

    cleaned = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        return []

    units: list[str] = []
    for sentence in _sentence_units(cleaned):
        if len(sentence) <= max_chars:
            units.append(sentence)
        else:
            units.extend(_split_long_unit(sentence, max_chars))

    return _pack(units, max_chars)


def _sentence_units(text: str) -> list[str]:
    units: list[str] = []
    stack: list[str] = []
    start = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if ch in OPEN_TO_CLOSE:
            stack.append(OPEN_TO_CLOSE[ch])
        elif stack and ch == stack[-1]:
            stack.pop()
        elif ch in SENTENCE_END and not stack:
            j = i + 1
            while j < len(text) and text[j] in SENTENCE_END:
                j += 1
            while j < len(text) and text[j] in CLOSERS:
                j += 1
            unit = text[start:j].strip()
            if unit:
                units.append(unit)
            start = j
            i = j
            continue
        i += 1

    tail = text[start:].strip()
    if tail:
        units.append(tail)
    return units


def _split_long_unit(unit: str, max_chars: int) -> list[str]:
    comma_parts = _comma_parts(unit)
    out: list[str] = []
    for part in comma_parts:
        if len(part) <= max_chars:
            out.append(part)
        else:
            out.extend(part[i : i + max_chars] for i in range(0, len(part), max_chars))
    return out


def _comma_parts(unit: str) -> list[str]:
    parts: list[str] = []
    stack: list[str] = []
    start = 0
    i = 0
    while i < len(unit):
        ch = unit[i]
        if ch in OPEN_TO_CLOSE:
            stack.append(OPEN_TO_CLOSE[ch])
        elif stack and ch == stack[-1]:
            stack.pop()
        elif ch in COMMA_BREAK and not stack:
            part = unit[start : i + 1].strip()
            if part:
                parts.append(part)
            start = i + 1
        i += 1
    tail = unit[start:].strip()
    if tail:
        parts.append(tail)
    return parts or [unit]


def _pack(units: list[str], max_chars: int) -> list[str]:
    chunks: list[str] = []
    current = ""
    for unit in units:
        if not unit:
            continue
        if not current:
            current = unit
        elif len(current) + len(unit) <= max_chars:
            current += unit
        else:
            chunks.append(current)
            current = unit
    if current:
        chunks.append(current)
    return chunks
