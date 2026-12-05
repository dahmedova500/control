from __future__ import annotations

import re
from calendar import monthrange
from datetime import date, datetime, timedelta
from io import BytesIO

from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.dates import (
    DEFAULT_BLOCK_DAYS,
    DEFAULT_REMINDER_DAYS,
    DEFAULT_TZ,
    block_date,
    days_left,
    is_working_day,
    last_safe_day,
    next_exam_days,
    planned_print_date,
    sheets_needed,
    today_in_tz,
)
from app.models import Audit, Holiday, Setting, Statement, STATUS_LABELS
from app.parser import ParsedRow, unique_key

LOCKED_STATUSES = {"printed", "closed", "blocked", "closed_late"}


def get_setting(db: Session, key: str, default: str = "") -> str:
    row = db.get(Setting, key)
    return row.value if row else default


def set_setting(db: Session, key: str, value: str) -> None:
    row = db.get(Setting, key)
    if row:
        row.value = value
    else:
        db.add(Setting(key=key, value=value))
    db.commit()


def holidays_set(db: Session) -> set[date]:
    return {h.day for h in db.scalars(select(Holiday)).all()}


def tz_name(db: Session) -> str:
    return get_setting(db, "timezone", DEFAULT_TZ)


def block_days(db: Session) -> int:
    return int(get_setting(db, "block_days", str(DEFAULT_BLOCK_DAYS)))


def reminder_days(db: Session) -> int:
    return int(get_setting(db, "reminder_days", str(DEFAULT_REMINDER_DAYS)))


def simulated_today(db: Session) -> date | None:
    raw = get_setting(db, "simulated_today", "")
    if not raw:
        return None
    return date.fromisoformat(raw)


def today(db: Session) -> date:
    return today_in_tz(tz_name(db), simulated_today(db))


def log(db: Session, action: str, statement_id: int | None = None, details: str = "") -> None:
    db.add(Audit(action=action, statement_id=statement_id, details=details))


def refresh_statuses(db: Session) -> None:
    t = today(db)
    days = block_days(db)
    for s in db.scalars(select(Statement).where(Statement.status.in_(["printed", "blocked"]))).all():
        if s.actual_print_date is None:
            continue
        if s.closed_at:
            continue
        if t >= block_date(s.actual_print_date, days):
            if s.status != "blocked":
                s.status = "blocked"
                log(db, "auto_block", s.id, "Автоматически заблокирована")
    db.commit()


def ensure_defaults(db: Session) -> None:
    defaults = {
        "timezone": DEFAULT_TZ,
        "block_days": str(DEFAULT_BLOCK_DAYS),
        "reminder_days": str(DEFAULT_REMINDER_DAYS),
        "simulated_today": "",
        "password": "",
    }
    for k, v in defaults.items():
        if not db.get(Setting, k):
            db.add(Setting(key=k, value=v))
    if db.scalar(select(Holiday).limit(1)) is None:
        for year in (2026, 2027, 2028):
            for d in range(1, 9):
                db.add(Holiday(day=date(year, 1, d), title="Новогодние каникулы"))
    db.commit()


def import_rows(db: Session, rows: list[ParsedRow]) -> dict:
    hol = holidays_set(db)
    created = 0
    skipped = 0
    skipped_locked = 0
    existing = {}
    for s in db.scalars(select(Statement)).all():
        existing[(s.exam_date, s.direction, s.subject, s.course, s.group_name, s.kind)] = s
    for row in rows:
        if not row.ok or not row.exam_date:
            continue
        key = unique_key(row)
        found = existing.get(key)
        if found:
            skipped += 1
            if found.status in LOCKED_STATUSES:
                skipped_locked += 1
            continue
        item = Statement(
            exam_date=row.exam_date,
            exam_time=row.exam_time,
            direction=row.direction,
            subject=row.subject,
            course=str(row.course),
            group_name=row.group_name,
            kind=row.kind,
            form=row.form,
            room=row.room,
            teacher=row.teacher,
            planned_print_date=planned_print_date(row.exam_date, hol),
            status="waiting_print",
        )
        db.add(item)
        existing[key] = item
        created += 1
    log(db, "import", None, f"Создано {created}, пропущено {skipped}")
    db.commit()
    return {"created": created, "skipped": skipped, "skipped_locked": skipped_locked}


def mark_printed(db: Session, sid: int, print_date: date | None = None, sheets: bool | None = None) -> Statement:
    s = db.get(Statement, sid)
    if not s:
        raise ValueError("Ведомость не найдена")
    s.actual_print_date = print_date or today(db)
    s.status = "printed"
    log(db, "print", s.id, f"Печать {s.actual_print_date.isoformat()}")
    db.commit()
    return s


def mark_sheets(db: Session, sid: int) -> Statement:
    s = db.get(Statement, sid)
    if not s:
        raise ValueError("Ведомость не найдена")
    if not sheets_needed(s.form):
        return s
    s.sheets_printed = True
    s.sheets_printed_at = today(db)
    log(db, "sheets", s.id, f"Листы {s.sheets_printed_at.isoformat()}")
    db.commit()
    return s


def mark_closed(db: Session, sid: int) -> Statement:
    s = db.get(Statement, sid)
    if not s:
        raise ValueError("Ведомость не найдена")
    t = today(db)
    s.closed_at = t
    if s.actual_print_date and t >= block_date(s.actual_print_date, block_days(db)):
        s.status = "closed_late"
    else:
        s.status = "closed"
    log(db, "close", s.id, f"Закрыта {t.isoformat()}")
    db.commit()
    return s


def undo_status(db: Session, sid: int) -> Statement:
    s = db.get(Statement, sid)
    if not s:
        raise ValueError("Ведомость не найдена")
    if s.status in {"closed", "closed_late"}:
        s.closed_at = None
        s.status = "printed" if s.actual_print_date else "waiting_print"
        log(db, "undo", s.id, "Отмена закрытия")
    elif s.status in {"printed", "blocked"}:
        s.actual_print_date = None
        s.status = "waiting_print"
        log(db, "undo", s.id, "Отмена печати")
    db.commit()
    return s


def recalc_planned_dates(db: Session) -> int:
    """Пересчитать плановые даты печати (после изменения праздников)."""
    hol = holidays_set(db)
    changed = 0
    for s in db.scalars(select(Statement)).all():
        planned = planned_print_date(s.exam_date, hol)
        if s.planned_print_date != planned:
            s.planned_print_date = planned
            changed += 1
    db.commit()
    return changed


def delete_statement(db: Session, sid: int) -> bool:
    s = db.get(Statement, sid)
    if not s:
        return False
    log(db, "delete", s.id, f"{s.exam_date.isoformat()} {s.subject}, гр. {s.group_name}")
    db.delete(s)
    db.commit()
    return True


def undo_sheets(db: Session, sid: int) -> Statement:
    s = db.get(Statement, sid)
    if not s:
        raise ValueError("Ведомость не найдена")
    s.sheets_printed = False
    s.sheets_printed_at = None
    log(db, "undo_sheets", s.id, "Отмена печати листов")
    db.commit()
    return s


def save_statement(db: Session, data: dict, sid: int | None = None) -> Statement:
    hol = holidays_set(db)
    exam_date = date.fromisoformat(data["exam_date"])
    if sid:
        s = db.get(Statement, sid)
        if not s:
            raise ValueError("Ведомость не найдена")
    else:
        s = Statement()
        db.add(s)
    s.exam_date = exam_date
    s.exam_time = data.get("exam_time") or ""
    s.direction = data["direction"].strip()
    s.subject = data["subject"].strip()
    s.course = str(data.get("course") or "").strip()
    s.group_name = str(data["group_name"]).strip()
    s.kind = data.get("kind") or "Экзамен"
    s.form = data.get("form") or "письменно"
    s.room = data.get("room") or ""
    s.teacher = data.get("teacher") or ""
    s.note = data.get("note") or ""
    s.planned_print_date = planned_print_date(exam_date, hol)
    if not s.status:
        s.status = "waiting_print"
    log(db, "edit" if sid else "create", getattr(s, "id", None), s.subject)
    db.commit()
    db.refresh(s)
    return s


def extra(s: Statement, db: Session, t: date | None = None) -> dict:
    t = t or today(db)
    days = block_days(db)
    rem = reminder_days(db)
    need = sheets_needed(s.form)
    blk = block_date(s.actual_print_date, days) if s.actual_print_date else None
    left = days_left(blk, t) if blk else None
    # Ненапечатанная ведомость остаётся просроченной и после экзамена,
    # пока её не напечатают: иначе она пропадает из всех списков.
    overdue_print = s.status == "waiting_print" and s.planned_print_date < t
    overdue_sheets = (
        need
        and not s.sheets_printed
        and s.planned_print_date < t
        and s.exam_date >= t
    )
    if need and s.sheets_printed:
        sheets_state = "printed"
    elif need:
        sheets_state = "needed"
    else:
        sheets_state = "none"
    return {
        "need_sheets": need,
        "block_on": blk,
        "last_safe": last_safe_day(s.actual_print_date, days) if s.actual_print_date else None,
        "days_left": left,
        "soon": s.status == "printed" and left is not None and 0 < left <= rem,
        "overdue": s.status == "blocked" or overdue_print or overdue_sheets,
        "status_label": STATUS_LABELS.get(s.status, s.status),
        "overdue_print": overdue_print,
        "overdue_sheets": overdue_sheets,
        "sheets_state": sheets_state,
    }


def _group_key(name: str) -> tuple:
    """Группы по порядку: 2 раньше 10, «1_ПД» рядом с 1."""
    m = re.match(r"\d+", name or "")
    return (int(m.group()) if m else 10**6, name or "")


def prep_target(t: date, prep_days: list[date], exam_dates: set[date]) -> dict:
    """На какой день сегодня готовят ведомости и листы — подписи для экрана «Сегодня»."""
    tomorrow = t + timedelta(days=1)
    dates = sorted(exam_dates) or prep_days[-1:]
    if len(dates) == 1:
        day = dates[0]
        if day == tomorrow:
            title = f"На завтра — {weekday_ru(day)}, {day_month(day)}"
            short = "на завтра"
        else:
            title = f"На {weekday_acc(day)}, {day_month(day)}"
            short = f"на {weekday_acc(day)}"
    else:
        title = "На ближайшие дни — " + ", ".join(day_month(d) for d in dates)
        short = "на ближайшие дни"
    note = ""
    if len(prep_days) > 1:
        note = f"Завтра выходной, поэтому всё на {weekday_acc(prep_days[-1])} печатают сегодня."
    return {"title": title, "short": short, "note": note, "dates": dates, "multi": len(dates) > 1}


def dashboard(db: Session) -> dict:
    refresh_statuses(db)
    t = today(db)
    rem = reminder_days(db)
    # Экзамены, к которым готовятся сегодня: завтрашние, а перед выходным — до первого рабочего дня.
    prep_days = next_exam_days(t, holidays_set(db))
    ahead_days = set(prep_days)
    items = list(db.scalars(select(Statement).order_by(Statement.exam_date, Statement.exam_time)).all())
    close_soon, waiting, overdue, tomorrow, closed_today = [], [], [], [], []
    vedomosti_today, sheets_today = [], []
    for s in items:
        info = extra(s, db, t)
        rec = (s, info)
        ahead = s.exam_date in ahead_days
        # Ведомость есть у любого экзамена, зачёта и дифзачёта — в блок попадают все формы.
        if ahead:
            vedomosti_today.append(rec)
        # Экзаменационные листы (с QR-кодами) печатают только на письменные.
        # Считается отдельно: статус ведомости на этот блок не влияет.
        if ahead and info["need_sheets"]:
            sheets_today.append(rec)
        if s.status == "printed" and info["soon"]:
            close_soon.append(rec)
        elif s.status == "printed" and info["days_left"] is not None and info["days_left"] > rem:
            waiting.append(rec)
        # То, что уже стоит в блоках «на завтра», в «Просрочено» не дублируется.
        late = (info["overdue_print"] or info["overdue_sheets"]) and not ahead
        if s.status == "blocked" or late:
            overdue.append(rec)
        if s.exam_date == t + timedelta(days=1):
            tomorrow.append(rec)
        if s.status in {"closed", "closed_late"} and s.closed_at == t:
            closed_today.append(rec)
    close_soon.sort(key=lambda x: x[1]["days_left"] or 99)

    def _task_sort(done):
        return lambda rec: (
            1 if done(rec[0]) else 0,
            rec[0].exam_date,
            rec[0].exam_time or "",
            rec[0].subject,
            _group_key(rec[0].group_name),
        )

    vedomosti_today.sort(key=_task_sort(lambda s: s.status != "waiting_print"))
    sheets_today.sort(key=_task_sort(lambda s: s.sheets_printed))
    vedomosti_left = sum(1 for s, _ in vedomosti_today if s.status == "waiting_print")
    sheets_left = sum(1 for s, _ in sheets_today if not s.sheets_printed)
    urgent = vedomosti_left + sheets_left + len(close_soon) + len(overdue)
    return {
        "today": t,
        "target": prep_target(t, prep_days, {s.exam_date for s, _ in vedomosti_today}),
        "vedomosti_today": vedomosti_today,
        "sheets_today": sheets_today,
        "vedomosti_left": vedomosti_left,
        "sheets_left": sheets_left,
        "close_soon": close_soon,
        "waiting": waiting,
        "closed_today": closed_today,
        "overdue": overdue,
        "tomorrow": tomorrow,
        "urgent": urgent,
        "done": urgent == 0,
    }


def month_cells(db: Session, year: int, month: int) -> list[dict]:
    t = today(db)
    hol = holidays_set(db)
    first = date(year, month, 1)
    start_wd = first.weekday()  # Mon=0
    days = monthrange(year, month)[1]
    items = list(db.scalars(select(Statement)).all())
    by_exam: dict[date, list] = {}
    by_print: dict[date, list] = {}
    by_block: dict[date, list] = {}
    written: dict[date, int] = {}
    for s in items:
        by_exam.setdefault(s.exam_date, []).append(s)
        by_print.setdefault(s.planned_print_date, []).append(s)
        info = extra(s, db, t)
        if info["block_on"]:
            by_block.setdefault(info["block_on"], []).append(s)
        if sheets_needed(s.form):
            written[s.exam_date] = written.get(s.exam_date, 0) + 1
    cells = []
    # leading blanks from Monday
    for _ in range(start_wd):
        cells.append(None)
    for d in range(1, days + 1):
        day = date(year, month, d)
        cells.append(
            {
                "date": day,
                "is_today": day == t,
                "off": not is_working_day(day, hol),
                "exams": len(by_exam.get(day, [])),
                "print": len(by_print.get(day, [])),
                "block": len(by_block.get(day, [])),
                "written": written.get(day, 0),
            }
        )
    return cells


def day_details(db: Session, day: date) -> dict:
    t = today(db)
    nxt = day + timedelta(days=1)
    items = list(db.scalars(select(Statement)).all())
    exams, prints, blocks = [], [], []
    print_sheets_day, next_print_sheets = [], []
    next_exams, next_prints, next_blocks = [], [], []
    for s in items:
        info = extra(s, db, t)
        rec = (s, info)
        if s.exam_date == day:
            exams.append(rec)
        if s.planned_print_date == day:
            prints.append(rec)
            if info["need_sheets"]:
                print_sheets_day.append(rec)
        if info["block_on"] == day:
            blocks.append(rec)
        if s.exam_date == nxt:
            next_exams.append(rec)
        if s.planned_print_date == nxt:
            next_prints.append(rec)
            if info["need_sheets"]:
                next_print_sheets.append(rec)
        if info["block_on"] == nxt:
            next_blocks.append(rec)
    return {
        "date": day,
        "exams": exams,
        "prints": prints,
        "print_sheets": print_sheets_day,
        "blocks": blocks,
        "next_date": nxt,
        "next_label": format_long(nxt),
        "next_exams": next_exams,
        "next_prints": next_prints,
        "next_print_sheets": next_print_sheets,
        "next_blocks": next_blocks,
    }


def export_xlsx(rows: list[tuple[Statement, dict]]) -> BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = "Ведомости"
    ws.append(
        [
            "Дата экзамена",
            "Время",
            "Направление",
            "Предмет",
            "Курс",
            "Группа",
            "Вид",
            "Форма",
            "Плановая печать",
            "Факт. печать",
            "Статус",
            "Осталось дней",
            "Дата блокировки",
            "Преподаватель",
            "Листы нужны",
            "Листы напечатаны",
        ]
    )
    for s, info in rows:
        ws.append(
            [
                s.exam_date.isoformat(),
                s.exam_time,
                s.direction,
                s.subject,
                s.course,
                s.group_name,
                s.kind,
                s.form,
                s.planned_print_date.isoformat(),
                s.actual_print_date.isoformat() if s.actual_print_date else "",
                info["status_label"],
                info["days_left"] if info["days_left"] is not None else "",
                info["block_on"].isoformat() if info["block_on"] else "",
                s.teacher or "",
                "да" if info["need_sheets"] else "нет",
                "да" if s.sheets_printed else "нет",
            ]
        )
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def plural(n: int, one: str, few: str, many: str) -> str:
    """«1 ведомость», «3 ведомости», «12 ведомостей»."""
    n10, n100 = abs(n) % 10, abs(n) % 100
    if n10 == 1 and n100 != 11:
        word = one
    elif 2 <= n10 <= 4 and not 12 <= n100 <= 14:
        word = few
    else:
        word = many
    return f"{n} {word}"


def weekday_ru(d: date) -> str:
    names = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
    return names[d.weekday()]


def weekday_acc(d: date) -> str:
    """Для подписи «на понедельник», «на среду»."""
    names = ["понедельник", "вторник", "среду", "четверг", "пятницу", "субботу", "воскресенье"]
    return names[d.weekday()]


def day_month(d: date) -> str:
    return f"{d.day} {month_ru(d.month)}"


def month_ru(n: int) -> str:
    names = [
        "",
        "января",
        "февраля",
        "марта",
        "апреля",
        "мая",
        "июня",
        "июля",
        "августа",
        "сентября",
        "октября",
        "ноября",
        "декабря",
    ]
    return names[n]


def format_long(d: date) -> str:
    return f"{weekday_ru(d)}, {d.day} {month_ru(d.month)}"
