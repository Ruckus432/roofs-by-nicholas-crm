"""Date formatting that works the same on Windows, Mac and Linux.
(Python's "%-d" no-padding code is Linux/Mac only and crashes on Windows.)"""


def long_date(d):
    """November 5, 2026"""
    return f"{d.strftime('%B')} {d.day}, {d.year}" if d else ""


def short_date(d):
    """Nov 5, 2026"""
    return f"{d.strftime('%b')} {d.day}, {d.year}" if d else ""


def numeric_date(d):
    """11/5/2026"""
    return f"{d.month}/{d.day}/{d.year}" if d else ""


def time12(dt):
    """9:05 AM"""
    if not dt:
        return ""
    h = dt.hour % 12 or 12
    return f"{h}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


def day_label(d):
    """Mon, Dec 1"""
    return f"{d.strftime('%a, %b')} {d.day}" if d else ""
