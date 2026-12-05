from datetime import date

from app.dates import (
    block_date,
    days_left,
    is_blocked,
    is_soon,
    planned_print_date,
    sheets_needed,
)


def test_exam_tuesday_print_monday():
    # 8 декабря 2026 — вторник
    assert planned_print_date(date(2026, 12, 8)) == date(2026, 12, 7)


def test_exam_monday_print_saturday():
    # 7 декабря 2026 — понедельник
    assert planned_print_date(date(2026, 12, 7)) == date(2026, 12, 5)


def test_exam_sunday_print_saturday():
    # 6 декабря 2026 — воскресенье
    assert planned_print_date(date(2026, 12, 6)) == date(2026, 12, 5)


def test_exam_after_holiday_shifts_back():
    holidays = {date(2026, 1, 10)}
    # 11 января 2026 — воскресенье; 10 января праздник → печать 9 января (пятница)
    assert planned_print_date(date(2026, 1, 11), holidays) == date(2026, 1, 9)


def test_print_then_block_and_reminder():
    printed = date(2026, 1, 10)
    blocked = block_date(printed, 7)
    assert blocked == date(2026, 1, 17)
    assert days_left(blocked, date(2026, 1, 14)) == 3
    assert is_soon(date(2026, 1, 14), printed, closed=False, reminder_days=3)
    assert is_blocked(date(2026, 1, 17), printed, closed=False)
    assert not is_blocked(date(2026, 1, 16), printed, closed=False)


def test_sheets_only_for_written():
    assert sheets_needed("письменно") is True
    assert sheets_needed("комп. экз.") is False
    assert sheets_needed("защита") is False
    assert sheets_needed("устно") is False
    assert sheets_needed("показ") is False
