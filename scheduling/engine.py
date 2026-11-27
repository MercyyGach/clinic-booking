"""Slot engine: plain Python, no database, so it is easy to test.

Rules: Mon-Fri 07:00-19:00 (per-doctor Hours), lunch 13:00-14:00 blocks everything,
first visit = 60 min, follow-up = 45 min, start times on a 15-minute grid.
"""
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Africa/Nairobi")
GRID_MINUTES = 15
VISIT_MINUTES = {"first": 60, "follow_up": 45}
CANCEL_HOURS = 12


@dataclass(frozen=True)
class Hours:
    open: time = time(7, 0)
    close: time = time(19, 0)
    lunch_start: time = time(13, 0)
    lunch_end: time = time(14, 0)
    days: tuple = (0, 1, 2, 3, 4)  # Monday=0 ... Friday=4


@dataclass(frozen=True)
class Slot:
    start: datetime
    end: datetime
    state: str  # open | booked | break | past | too_late


def _at(day, t):
    return datetime.combine(day, t, tzinfo=TZ)


def _overlaps(a0, a1, b0, b1):
    # Touching ends (one finishes at 09:00, next starts at 09:00) do not overlap.
    return a0 < b1 and b0 < a1


def day_grid(day, visit_type, busy, hours=Hours(), now=None, closed_days=()):
    """Every possible start time on `day`, each labelled with why it is or isn't bookable.

    busy: list of (start, end) aware datetimes for active appointments of this doctor.
    """
    if visit_type not in VISIT_MINUTES:
        raise ValueError(f"Unknown visit type: {visit_type!r}")
    if day.weekday() not in hours.days or day in closed_days:
        return []
    now = now or datetime.now(TZ)
    length = timedelta(minutes=VISIT_MINUTES[visit_type])
    lunch = (_at(day, hours.lunch_start), _at(day, hours.lunch_end))
    closing = _at(day, hours.close)
    slots, start = [], _at(day, hours.open)
    while start < closing:
        end = start + length
        if end > closing:
            state = "too_late"
        elif _overlaps(start, end, *lunch):
            state = "break"
        elif start <= now:
            state = "past"
        elif any(_overlaps(start, end, b0, b1) for b0, b1 in busy):
            state = "booked"
        else:
            state = "open"
        slots.append(Slot(start, end, state))
        start += timedelta(minutes=GRID_MINUTES)
    return slots


def generate_slots(day, visit_type, busy, **kwargs):
    return [s for s in day_grid(day, visit_type, busy, **kwargs) if s.state == "open"]


def doctor_status(now, sessions, hours=Hours(), on_leave=False):
    """Available | In Session | On Break | Off Duty. `sessions` = (start, end) pairs running now."""
    t = now.astimezone(TZ)
    day = t.date()
    if on_leave or t.weekday() not in hours.days:
        return "Off Duty"
    if not (_at(day, hours.open) <= t < _at(day, hours.close)):
        return "Off Duty"
    if _at(day, hours.lunch_start) <= t < _at(day, hours.lunch_end):
        return "On Break"
    if any(s <= t < e for s, e in sessions):
        return "In Session"
    return "Available"


def can_cancel(start, now, hours=CANCEL_HOURS):
    return start - now >= timedelta(hours=hours)
