from datetime import date

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.dates import planned_print_date
from app.models import Base, Holiday, Statement
from app.services import (
    delete_statement,
    recalc_planned_dates,
    dashboard,
    extra,
    ensure_defaults,
    mark_printed,
    mark_sheets,
    plural,
    set_setting,
)


def _db() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    ensure_defaults(db)
    return db


def _add(db: Session, exam: date, form: str, subject="Предмет", group="1") -> Statement:
    s = Statement(
        exam_date=exam,
        exam_time="08:30",
        direction="ИСиП",
        subject=subject,
        course="3",
        group_name=group,
        kind="Экзамен",
        form=form,
        planned_print_date=planned_print_date(exam, set()),
        status="waiting_print",
    )
    db.add(s)
    db.commit()
    db.refresh(s)
    return s


def test_written_tomorrow_in_both_blocks():
    db = _db()
    today = date(2026, 12, 9)
    set_setting(db, "simulated_today", today.isoformat())
    exam = date(2026, 12, 10)
    s = _add(db, exam, "письменно")
    assert s.planned_print_date == today
    data = dashboard(db)
    ids_v = {x[0].id for x in data["vedomosti_today"]}
    ids_s = {x[0].id for x in data["sheets_today"]}
    assert s.id in ids_v
    assert s.id in ids_s


def test_non_written_only_in_vedomosti():
    db = _db()
    today = date(2026, 12, 9)
    set_setting(db, "simulated_today", today.isoformat())
    exam = date(2026, 12, 10)
    items = []
    for form, g in [("комп. экз.", "1"), ("защита", "2"), ("устно", "3"), ("показ", "4")]:
        items.append(_add(db, exam, form, subject=form, group=g))
    data = dashboard(db)
    ids_v = {x[0].id for x in data["vedomosti_today"]}
    ids_s = {x[0].id for x in data["sheets_today"]}
    for s in items:
        assert s.id in ids_v
        assert s.id not in ids_s


def test_sheets_do_not_start_block_countdown():
    db = _db()
    today = date(2026, 12, 9)
    set_setting(db, "simulated_today", today.isoformat())
    s = _add(db, date(2026, 12, 10), "письменно")
    mark_sheets(db, s.id)
    s2 = db.get(Statement, s.id)
    assert s2.sheets_printed is True
    assert s2.sheets_printed_at == today
    assert s2.status == "waiting_print"
    assert s2.actual_print_date is None
    info = extra(s2, db, today)
    assert info["days_left"] is None


def test_print_starts_countdown_and_keeps_sheets():
    db = _db()
    today = date(2026, 12, 9)
    set_setting(db, "simulated_today", today.isoformat())
    s = _add(db, date(2026, 12, 10), "письменно")
    assert s.sheets_printed is False
    mark_printed(db, s.id, today)
    s2 = db.get(Statement, s.id)
    assert s2.status == "printed"
    assert s2.actual_print_date == today
    assert s2.sheets_printed is False
    info = extra(s2, db, today)
    assert info["days_left"] == 7


def test_monday_exam_shown_on_saturday():
    db = _db()
    saturday = date(2026, 12, 5)
    monday = date(2026, 12, 7)
    set_setting(db, "simulated_today", saturday.isoformat())
    s = _add(db, monday, "письменно")
    assert s.planned_print_date == saturday
    data = dashboard(db)
    ids_v = {x[0].id for x in data["vedomosti_today"]}
    ids_s = {x[0].id for x in data["sheets_today"]}
    assert s.id in ids_v
    assert s.id in ids_s


def test_past_exam_sheets_not_overdue():
    db = _db()
    today = date(2026, 12, 9)
    set_setting(db, "simulated_today", today.isoformat())
    s = _add(db, date(2026, 12, 3), "письменно")
    s.sheets_printed = False
    db.commit()
    mark_printed(db, s.id, today)
    info = extra(s, db, today)
    assert info["overdue_sheets"] is False
    data = dashboard(db)
    overdue_ids = {x[0].id for x in data["overdue"]}
    assert s.id not in overdue_ids


def test_unprinted_stays_overdue_after_exam():
    db = _db()
    today = date(2026, 12, 9)
    set_setting(db, "simulated_today", today.isoformat())
    s = _add(db, date(2026, 12, 3), "устно")
    info = extra(s, db, today)
    assert info["overdue_print"] is True
    assert s.id in {x[0].id for x in dashboard(db)["overdue"]}
    mark_printed(db, s.id, today)
    assert s.id not in {x[0].id for x in dashboard(db)["overdue"]}


def test_holiday_change_moves_print_date():
    db = _db()
    s = _add(db, date(2026, 12, 10), "устно")
    assert s.planned_print_date == date(2026, 12, 9)
    db.add(Holiday(day=date(2026, 12, 9)))
    db.commit()
    assert recalc_planned_dates(db) == 1
    assert db.get(Statement, s.id).planned_print_date == date(2026, 12, 8)


def test_delete_statement():
    db = _db()
    s = _add(db, date(2026, 12, 10), "устно")
    assert delete_statement(db, s.id) is True
    assert db.get(Statement, s.id) is None
    assert delete_statement(db, s.id) is False


def test_counters_and_printed_rows_go_down():
    db = _db()
    today = date(2026, 12, 9)
    set_setting(db, "simulated_today", today.isoformat())
    first = _add(db, date(2026, 12, 10), "письменно", subject="А", group="1")
    second = _add(db, date(2026, 12, 10), "письменно", subject="Б", group="2")
    oral = _add(db, date(2026, 12, 10), "устно", subject="В", group="3")
    mark_printed(db, first.id, today)
    mark_sheets(db, second.id)
    data = dashboard(db)
    assert len(data["vedomosti_today"]) == 3
    assert data["vedomosti_left"] == 2
    assert len(data["sheets_today"]) == 2
    assert data["sheets_left"] == 1
    assert data["vedomosti_today"][-1][0].id == first.id
    assert data["sheets_today"][-1][0].id == second.id
    assert oral.id not in {x[0].id for x in data["sheets_today"]}


def test_overdue_sheets_before_exam():
    db = _db()
    today = date(2026, 12, 9)
    set_setting(db, "simulated_today", today.isoformat())
    s = _add(db, date(2026, 12, 11), "письменно")
    s.planned_print_date = date(2026, 12, 8)
    db.commit()
    mark_printed(db, s.id, date(2026, 12, 8))
    info = extra(s, db, today)
    assert info["overdue_sheets"] is True
    assert info["overdue_print"] is False
    assert s.id in {x[0].id for x in dashboard(db)["overdue"]}
    mark_sheets(db, s.id)
    assert s.id not in {x[0].id for x in dashboard(db)["overdue"]}


def test_plural():
    assert plural(1, "ведомость", "ведомости", "ведомостей") == "1 ведомость"
    assert plural(3, "ведомость", "ведомости", "ведомостей") == "3 ведомости"
    assert plural(12, "ведомость", "ведомости", "ведомостей") == "12 ведомостей"
