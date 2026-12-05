"""Расчёт рабочих дней, даты печати и блокировки ведомости."""

from __future__ import annotations

from datetime import date, timedelta
from zoneinfo import ZoneInfo

DEFAULT_TZ = "Europe/Moscow"
DEFAULT_BLOCK_DAYS = 7
DEFAULT_REMINDER_DAYS = 3
# Столько нерабочих дней подряд просматриваем в поисках следующего рабочего.
MAX_DAYS_OFF = 60

# Формы, для которых печатаются экзаменационные листы.
WRITTEN_FORMS = {"письменно", "письменная", "письм."}

# Прочие формы — только ведомость.
OTHER_FORMS = {
    "комп. экз.",
    "комп.экз.",
    "комп экзамен",
    "компьютерный экзамен",
    "защита",
    "устно",
    "показ",
}


def today_in_tz(tz_name: str = DEFAULT_TZ, simulated: date | None = None) -> date:
    if simulated:
        return simulated
    return date.today() if tz_name == "local" else _now_date(tz_name)


def _now_date(tz_name: str) -> date:
    from datetime import datetime

    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo(DEFAULT_TZ)
    return datetime.now(tz).date()


def normalize_form(value: str | None) -> str:
    raw = (value or "").strip().lower()
    raw = raw.replace("ё", "е")
    aliases = {
        "письменно": "письменно",
        "письменная": "письменно",
        "письм.": "письменно",
        "письм": "письменно",
        "комп. экз.": "комп. экз.",
        "комп.экз.": "комп. экз.",
        "комп экз": "комп. экз.",
        "комп.экзамен": "комп. экз.",
        "комп. экзамен": "комп. экз.",
        "компьютерный экзамен": "комп. экз.",
        "защита": "защита",
        "устно": "устно",
        "устная": "устно",
        "показ": "показ",
    }
    compact = " ".join(raw.split())
    if compact in aliases:
        return aliases[compact]
    # «письменный экзамен», «письменная работа», «устный зачёт» — та же форма другими словами.
    if compact.startswith("письм"):
        return "письменно"
    if compact.startswith("устн"):
        return "устно"
    return compact or "письменно"


def sheets_needed(form: str | None) -> bool:
    return normalize_form(form) == "письменно"


def is_working_day(day: date, holidays: set[date] | None = None) -> bool:
    """Пн–Сб рабочие, воскресенье и праздники — нет."""
    holidays = holidays or set()
    if day in holidays:
        return False
    return day.weekday() != 6  # 6 = воскресенье


def previous_working_day(day: date, holidays: set[date] | None = None) -> date:
    cursor = day
    while not is_working_day(cursor, holidays):
        cursor -= timedelta(days=1)
    return cursor


def planned_print_date(exam_date: date, holidays: set[date] | None = None) -> date:
    """За день до экзамена; если день нерабочий — сдвиг назад."""
    return previous_working_day(exam_date - timedelta(days=1), holidays)


def next_exam_days(today: date, holidays: set[date] | None = None) -> list[date]:
    """Дни экзаменов, к которым готовятся сегодня.

    Обычно это только завтра. Если завтра выходной, сюда входят и выходные,
    и первый рабочий день после них: в субботу готовят понедельник.
    """
    days: list[date] = []
    cursor = today + timedelta(days=1)
    for _ in range(MAX_DAYS_OFF):
        days.append(cursor)
        if is_working_day(cursor, holidays):
            break
        cursor += timedelta(days=1)
    return days


def block_date(actual_print: date, block_days: int = DEFAULT_BLOCK_DAYS) -> date:
    return actual_print + timedelta(days=block_days)


def last_safe_day(actual_print: date, block_days: int = DEFAULT_BLOCK_DAYS) -> date:
    return block_date(actual_print, block_days) - timedelta(days=1)


def days_left(block_on: date, today: date) -> int:
    return (block_on - today).days


def is_blocked(today: date, actual_print: date | None, closed: bool, block_days: int = DEFAULT_BLOCK_DAYS) -> bool:
    if closed or actual_print is None:
        return False
    return today >= block_date(actual_print, block_days)


def is_soon(
    today: date,
    actual_print: date | None,
    closed: bool,
    reminder_days: int = DEFAULT_REMINDER_DAYS,
    block_days: int = DEFAULT_BLOCK_DAYS,
) -> bool:
    if closed or actual_print is None:
        return False
    left = days_left(block_date(actual_print, block_days), today)
    return 0 < left <= reminder_days
