"""Shared persistence for reporter pacing in the bot and the mini app."""

DEFAULT_REPORT_DELAY_SECONDS = 2
MAX_REPORT_DELAY_SECONDS = 3600
REPORT_DELAY_SETTINGS_KEY = "report_interval_seconds"


def _normalize_seconds(value):
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_REPORT_DELAY_SECONDS
    return max(0, min(MAX_REPORT_DELAY_SECONDS, number))


def get_report_delay_seconds(settings_col) -> int:
    doc = settings_col.find_one({"key": REPORT_DELAY_SETTINGS_KEY}) or {}
    raw = doc.get("value", DEFAULT_REPORT_DELAY_SECONDS)
    if isinstance(raw, dict):
        raw = raw.get("seconds", DEFAULT_REPORT_DELAY_SECONDS)
    return _normalize_seconds(raw)


def set_report_delay_seconds(settings_col, seconds: int) -> int:
    if isinstance(seconds, bool) or not isinstance(seconds, int) or not 0 <= seconds <= MAX_REPORT_DELAY_SECONDS:
        raise ValueError(f"seconds must be between 0 and {MAX_REPORT_DELAY_SECONDS}")
    settings_col.update_one(
        {"key": REPORT_DELAY_SETTINGS_KEY},
        {"$set": {"value": seconds}},
        upsert=True,
    )
    return seconds
