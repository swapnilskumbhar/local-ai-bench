"""Repeating bookings."""
import calendar
from datetime import timedelta


def add_month(day):
    year, month = (day.year + 1, 1) if day.month == 12 else (day.year, day.month + 1)
    last = calendar.monthrange(year, month)[1]
    return day.replace(year=year, month=month, day=min(day.day, last))


def occurrences(start, every, count):
    """Return `count` dates starting at `start`; `every` is 'week' or 'month'."""
    if every not in ("week", "month"):
        raise ValueError(f"unknown interval: {every}")
    result = []
    current = start
    for _ in range(count):
        result.append(current)
        current = current + timedelta(weeks=1) if every == "week" else add_month(current)
    return result
