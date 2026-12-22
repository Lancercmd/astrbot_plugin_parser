"""Parse durations and format times for compact display."""

from datetime import datetime, tzinfo
from time import time


def parse_duration(value: object) -> int | None:
    """Read seconds or a platform duration formatted as minutes and seconds.

    Args:
        value: Duration in seconds, or a clock string with optional hours.

    Returns:
        Whole seconds, or None if the value is unavailable or malformed.
    """
    if type(value) is int:
        return value if value >= 0 else None
    if not isinstance(value, str):
        return None
    parts = value.strip().split(":")
    if len(parts) > 3 or not all(part.isascii() and part.isdecimal() for part in parts):
        return None
    try:
        seconds = 0
        for part in parts:
            seconds = seconds * 60 + int(part)
        return seconds
    except ValueError:
        return None


def format_duration(seconds: int | None) -> str:
    """Format a positive duration as a clock string.

    Args:
        seconds: Duration in whole seconds.

    Returns:
        A clock string, or an empty string if the duration is unavailable or zero.
    """
    if seconds is None or seconds <= 0:
        return ""
    minutes, seconds = divmod(seconds, 60)
    hours, minutes_remainder = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes_remainder:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def format_friendly_time(
    timestamp: int | float | None, timezone: tzinfo, *, now: float | None = None
) -> str:
    """Format a Unix timestamp as a short Chinese time label.

    Args:
        timestamp: Time in seconds since the Unix epoch.
        timezone: Timezone used to determine calendar dates and clock times.
        now: Optional reference time in Unix seconds. Defaults to the current time.

    Returns:
        A relative or compact calendar label, or an empty string for missing or
        invalid timestamps.
    """
    display = get_friendly_time(timestamp, timezone, now=now)
    if isinstance(display, str):
        return display
    amount, unit = display
    if unit == "second":
        return "刚刚"
    if unit == "day" and amount == 1:
        return "昨天"
    unit_name = {"minute": "分钟", "hour": "小时", "day": "天"}[unit]
    return f"{amount}{unit_name}前"


def get_friendly_time(
    timestamp: int | float | None, timezone: tzinfo, *, now: float | None = None
) -> str | tuple[int, str]:
    """Choose a compact calendar label or a relative age for localization.

    Args:
        timestamp: Time in seconds since the Unix epoch.
        timezone: Timezone used for calendar dates and clock times.
        now: Optional reference time in Unix seconds.

    Returns:
        A compact calendar label, an age and its unit, or an empty string.
    """
    if timestamp is None:
        return ""
    now = time() if now is None else now
    try:
        posted_at = datetime.fromtimestamp(timestamp, timezone)
        current = datetime.fromtimestamp(now, timezone)
    except (OverflowError, OSError, ValueError):
        return ""

    elapsed = now - timestamp
    days_ago = (current.date() - posted_at.date()).days
    if 0 <= elapsed < 60:
        return 0, "second"
    if 60 <= elapsed < 3600:
        return int(elapsed // 60), "minute"
    if 3600 <= elapsed < 6 * 3600:
        return int(elapsed // 3600), "hour"
    if days_ago == 0:
        return posted_at.strftime("%H:%M")
    if 1 <= days_ago < 7:
        return days_ago, "day"
    if posted_at.year == current.year:
        return posted_at.strftime("%m-%d")
    return posted_at.strftime("%Y-%m-%d")
