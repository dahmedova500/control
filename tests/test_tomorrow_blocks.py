"""Блоки «Ведомости» и «Экзаменационные листы» на экране «Сегодня».

Правило заказчика: ведомость есть у каждого экзамена, зачёта и дифзачёта,
а экзаменационные листы (с QR-кодами) — только у письменных. В обоих блоках
стоят экзамены на завтра, и считаются блоки отдельно друг от друга.
"""

import re
from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app.dates import planned_print_date
from app.models import Base, Holiday, Statement
from app.services import (
    dashboard,
    ensure_defaults,
    mark_closed,
    mark_printed,
    mark_sheets,
    set_setting,
)

MONDAY = date(2026, 12, 7)
TUESDAY = date(2026, 12, 8)  # «завтра восьмое число»


def _db(today: date = MONDAY) -> Session:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    ensure_defaults(db)
    set_setting(db, "simulated_today", today.isoformat())
    return db


def _add(db: Session, exam: date, subject: str, form: str, kind: str = "Экзамен", group: str = "1") -> Statement:
    s = Statement(
        exam_date=exam,
        exam_time="09:00",
        direction="ИСиП",
        subject=subject,
        course="1",
        group_name=group,
        kind=kind,
        form=form,
        planned_print_date=planned_print_date(exam, set()),
        status="waiting_print",
    )
    db.add(s)
    db.commit()
    db.refresh(s)
    return s


def _subjects(rows) -> list[str]:
    return sorted(s.subject for s, _ in rows)


def test_written_in_both_blocks_oral_only_in_vedomosti():
    db = _db()
    _add(db, TUESDAY, "Математика", "письменно")
    _add(db, TUESDAY, "Русский язык", "устно")
    _add(db, TUESDAY, "Информатика", "комп. экз.")
    data = dashboard(db)
    assert _subjects(data["vedomosti_today"]) == ["Информатика", "Математика", "Русский язык"]
    assert _subjects(data["sheets_today"]) == ["Математика"]
    assert data["vedomosti_left"] == 3
    assert data["sheets_left"] == 1
    assert data["target"]["title"] == "На завтра — вторник, 8 декабря"
    assert data["target"]["short"] == "на завтра"


def test_every_kind_gets_vedomost():
    db = _db()
    for kind in ("Экзамен", "Зачет", "Дифф. зачет"):
        _add(db, TUESDAY, kind, "устно", kind=kind)
    data = dashboard(db)
    assert _subjects(data["vedomosti_today"]) == ["Дифф. зачет", "Зачет", "Экзамен"]
    assert data["sheets_today"] == []


def test_only_tomorrow_is_listed():
    db = _db()
    _add(db, date(2026, 12, 4), "Прошлая неделя", "письменно")
    _add(db, MONDAY, "Сегодня", "письменно")
    _add(db, TUESDAY, "Завтра", "письменно")
    _add(db, date(2026, 12, 9), "Послезавтра", "письменно")
    data = dashboard(db)
    assert _subjects(data["vedomosti_today"]) == ["Завтра"]
    assert _subjects(data["sheets_today"]) == ["Завтра"]


def test_blocks_are_counted_separately():
    db = _db()
    math = _add(db, TUESDAY, "Математика", "письменно")
    rus = _add(db, TUESDAY, "Русский язык", "устно")

    # Ведомость напечатана — листы по-прежнему нужно печатать.
    mark_printed(db, math.id, MONDAY)
    data = dashboard(db)
    assert data["vedomosti_left"] == 1
    assert data["sheets_left"] == 1
    assert _subjects(data["sheets_today"]) == ["Математика"]

    # Листы напечатаны — на счётчик ведомостей это не влияет.
    mark_sheets(db, math.id)
    data = dashboard(db)
    assert data["vedomosti_left"] == 1
    assert data["sheets_left"] == 0
    assert _subjects(data["vedomosti_today"]) == ["Математика", "Русский язык"]

    mark_printed(db, rus.id, MONDAY)
    assert dashboard(db)["vedomosti_left"] == 0


def test_closed_vedomost_keeps_sheets_task():
    db = _db()
    math = _add(db, TUESDAY, "Математика", "письменно")
    mark_printed(db, math.id, MONDAY)
    mark_closed(db, math.id)
    data = dashboard(db)
    assert _subjects(data["vedomosti_today"]) == ["Математика"]
    assert data["vedomosti_left"] == 0
    assert _subjects(data["sheets_today"]) == ["Математика"]
    assert data["sheets_left"] == 1


def test_saturday_prepares_monday():
    db = _db(date(2026, 12, 5))
    _add(db, MONDAY, "Математика", "письменно")
    _add(db, MONDAY, "Русский язык", "устно")
    _add(db, TUESDAY, "Физика", "письменно")
    data = dashboard(db)
    assert _subjects(data["vedomosti_today"]) == ["Математика", "Русский язык"]
    assert _subjects(data["sheets_today"]) == ["Математика"]
    assert data["target"]["title"] == "На понедельник, 7 декабря"
    assert data["target"]["short"] == "на понедельник"
    assert "выходной" in data["target"]["note"]


def test_sunday_shows_monday_once():
    db = _db(date(2026, 12, 6))
    math = _add(db, MONDAY, "Математика", "письменно")
    data = dashboard(db)
    assert _subjects(data["vedomosti_today"]) == ["Математика"]
    assert _subjects(data["sheets_today"]) == ["Математика"]
    assert data["target"]["title"] == "На завтра — понедельник, 7 декабря"
    # В блоках «на завтра» уже стоит — в «Просрочено» не дублируется.
    assert math.id not in {s.id for s, _ in data["overdue"]}
    assert data["urgent"] == 2


def test_holiday_tomorrow_prepares_next_working_day():
    db = _db()
    db.add(Holiday(day=TUESDAY, title="Нерабочий день"))
    db.commit()
    _add(db, date(2026, 12, 9), "Математика", "письменно")
    data = dashboard(db)
    assert _subjects(data["vedomosti_today"]) == ["Математика"]
    assert data["target"]["title"] == "На среду, 9 декабря"


def test_no_exams_tomorrow():
    db = _db()
    _add(db, date(2026, 12, 10), "Математика", "письменно")
    data = dashboard(db)
    assert data["vedomosti_today"] == []
    assert data["sheets_today"] == []
    assert data["target"]["title"] == "На завтра — вторник, 8 декабря"


def test_printed_rows_sorted_last_groups_in_order():
    db = _db()
    for g in ("10", "2", "1"):
        _add(db, TUESDAY, "Математика", "письменно", group=g)
    first = dashboard(db)["vedomosti_today"][0][0]
    assert first.group_name == "1"
    mark_printed(db, first.id, MONDAY)
    order = [s.group_name for s, _ in dashboard(db)["vedomosti_today"]]
    assert order == ["2", "10", "1"]


def _section(html: str, block_id: str) -> str:
    m = re.search(rf'<section class="card print-block" id="{block_id}">(.*?)</section>', html, re.S)
    assert m, f"нет блока {block_id}"
    return m.group(1)


def _today_page(db: Session) -> str:
    from app.main import app, home

    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "query_string": b"skip_modal=1",
            "headers": [],
            "scheme": "http",
            "server": ("testserver", 80),
            "root_path": "",
            "app": app,
        }
    )
    return home(request, db).body.decode("utf-8")


def _request() -> Request:
    return Request({"type": "http", "method": "POST", "path": "/", "query_string": b"", "headers": []})


def test_mark_all_buttons_touch_only_their_block():
    from app.main import do_print_all, do_sheets_all

    db = _db()
    math = _add(db, TUESDAY, "Математика", "письменно")
    rus = _add(db, TUESDAY, "Русский язык", "устно")
    later = _add(db, date(2026, 12, 9), "Физика", "письменно")

    do_sheets_all(_request(), db, confirm="yes")
    db.expire_all()
    assert db.get(Statement, math.id).sheets_printed is True
    assert db.get(Statement, math.id).status == "waiting_print"
    assert db.get(Statement, later.id).sheets_printed is False

    do_print_all(_request(), db, confirm="yes")
    db.expire_all()
    assert db.get(Statement, math.id).status == "printed"
    assert db.get(Statement, rus.id).status == "printed"
    assert db.get(Statement, rus.id).sheets_printed is False
    assert db.get(Statement, later.id).status == "waiting_print"

    data = dashboard(db)
    assert data["vedomosti_left"] == 0
    assert data["sheets_left"] == 0


def test_mark_all_needs_confirmation():
    from app.main import do_print_all

    db = _db()
    math = _add(db, TUESDAY, "Математика", "письменно")
    do_print_all(_request(), db, confirm="")
    db.expire_all()
    assert db.get(Statement, math.id).status == "waiting_print"


def test_two_exam_days_show_dates_in_rows():
    # Суббота: экзамены и в воскресенье, и в понедельник — в строках видна дата.
    db = _db(date(2026, 12, 5))
    _add(db, date(2026, 12, 6), "Математика", "письменно")
    _add(db, MONDAY, "Русский язык", "устно")
    data = dashboard(db)
    assert data["target"]["multi"] is True
    assert data["target"]["title"] == "На ближайшие дни — 6 декабря, 7 декабря"
    html = _today_page(db)
    vedomosti = _section(html, "vedomosti")
    assert "06.12 · 09:00" in vedomosti and "07.12 · 09:00" in vedomosti


def test_today_page_shows_two_separate_blocks():
    db = _db()
    _add(db, TUESDAY, "Математика", "письменно")
    _add(db, TUESDAY, "Русский язык", "устно")
    html = _today_page(db)
    assert "На завтра — вторник, 8 декабря" in html
    vedomosti = _section(html, "vedomosti")
    sheets = _section(html, "sheets")
    assert "Математика" in vedomosti and "Русский язык" in vedomosti
    assert "Математика" in sheets and "Русский язык" not in sheets
    assert "QR-код" in sheets
    assert "Осталось напечатать: 2 из 2" in vedomosti
    assert "Осталось напечатать: 1 из 1" in sheets


def test_today_page_says_when_qr_not_needed():
    db = _db()
    _add(db, TUESDAY, "Русский язык", "устно")
    sheets = _section(_today_page(db), "sheets")
    assert "Письменных экзаменов на завтра нет" in sheets
    assert "печатать не нужно" in sheets
