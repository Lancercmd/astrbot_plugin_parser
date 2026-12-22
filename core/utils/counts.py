"""Normalize counts reported by platforms."""


def interaction_count_labels(value: object) -> dict[str, str]:
    """Read the source labels for approximate post interaction counts.

    Args:
        value: The parser's approximate count mapping.

    Returns:
        Non-empty source labels keyed by interaction field.
    """
    if not isinstance(value, dict):
        return {}
    return {
        key: label
        for key, label in value.items()
        if key in {"like_count", "favorite_count", "share_count"}
        and isinstance(label, str)
        and label.strip()
    }


def parse_count(value: object) -> int | None:
    """Read a nonnegative integer reported as a number or decimal string.

    Args:
        value: Raw count from the platform.

    Returns:
        The exact count when available, or None.
    """
    if type(value) is int:
        return value if value >= 0 else None
    if isinstance(value, str) and (digits := value.strip()).isdecimal():
        try:
            return int(digits)
        except ValueError:
            return None
    return None


def parse_rating_value(value: object) -> float | None:
    """Read a finite nonnegative rating or scale from source data.

    Args:
        value: Raw score or maximum score.

    Returns:
        The reported value, or None when it is unavailable.
    """
    if type(value) not in (str, int, float):
        return None
    try:
        rating = float(value)
    except (ValueError, OverflowError):
        return None
    return rating if 0 <= rating < float("inf") else None
