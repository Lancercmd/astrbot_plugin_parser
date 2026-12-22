"""Format Zhihu card text and display metadata."""

import re

from .content import html_to_text, normalize_text

_SENTENCE_ENDS = "。！？；…!?;"


def summarize(*sources: str) -> str | None:
    """Read the first usable source and shorten it for the card.

    Args:
        sources: HTML or plain text in preferred display order.

    Returns:
        A short summary when a source contains readable text.
    """
    for source in sources:
        text = (
            html_to_text(source)
            if re.search(r"<[A-Za-z!/][^>]*>", source)
            else normalize_text(source)
        )
        for prefix in (
            "问题描述:",
            "回答正文:",
            "默认排序首条回答:",
            "专栏:",
            "标题:",
            "问题:",
        ):
            if text.startswith(prefix):
                text = text.removeprefix(prefix).strip()
                break
        if not text:
            continue
        if len(text) <= 80:
            return text
        last_break = max(text[:81].rfind(mark) for mark in _SENTENCE_ENDS)
        if last_break >= 40:
            return text[: last_break + 1].strip()
        return text[:80].rstrip(" ，,；;。！？!?、") + "…"
    return None


def card_info(kind: str, *stats: tuple[str, int | None], column: str = "") -> str:
    """Format the content type and available metrics for a card."""
    tokens = [kind]
    if column:
        tokens.append(column)
    for label, value in stats:
        if value is None:
            continue
        if abs(value) >= 100_000_000:
            count = f"{value / 100_000_000:.1f}".rstrip("0").rstrip(".") + "亿"
        elif abs(value) >= 10_000:
            count = f"{value / 10_000:.1f}".rstrip("0").rstrip(".") + "万"
        else:
            count = str(value)
        tokens.append(f"{label} {count}")
    return " · ".join(tokens)
