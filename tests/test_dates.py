from datetime import date

from app.dates import (
    block_date,
    days_left,
    is_blocked,
    is_soon,
    next_exam_days,
    normalize_form,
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


def test_written_form_spelled_differently():
    for form in ("Письменно", "письменный экзамен", "Письменная работа", "письм."):
        assert sheets_needed(form) is True
    assert normalize_form("Устный зачёт") == "устно"
    assert sheets_needed("Комп. экзамен") is False


def test_next_exam_days_weekday_is_tomorrow():
    # 7 декабря 2026 — понедельник
    assert next_exam_days(date(2026, 12, 7)) == [date(2026, 12, 8)]


def test_next_exam_days_saturday_covers_monday():
    assert next_exam_days(date(2026, 12, 5)) == [date(2026, 12, 6), date(2026, 12, 7)]


def test_next_exam_days_skip_holidays():
    holidays = {date(2027, 1, d) for d in range(1, 9)}
    # 31 декабря 2026 — четверг; 1–8 января праздники, 9 января — рабочая суббота
    days = next_exam_days(date(2026, 12, 31), holidays)
    assert days[0] == date(2027, 1, 1)
    assert days[-1] == date(2027, 1, 9)


def test_next_exam_days_match_print_rule():
    # В рабочий день «к каким экзаменам готовимся» — это ровно те, у кого день печати сегодня.
    holidays = {date(2027, 1, d) for d in range(1, 9)}
    day = date(2026, 12, 1)
    while day < date(2027, 2, 1):
        ahead = set(next_exam_days(day, holidays))
        for offset in range(1, 20):
            exam = date.fromordinal(day.toordinal() + offset)
            printed_today = planned_print_date(exam, holidays) == day
            if day.weekday() != 6 and day not in holidays:
                assert (exam in ahead) == printed_today
        day = date.fromordinal(day.toordinal() + 1)
