from __future__ import annotations

import os
import shutil
from datetime import date, timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware

from app.db import DB_PATH, ROOT, get_session, init_db
from app.models import FORM_LABELS, STATUS_LABELS, Holiday, Statement
from app.parser import parse_file
from app.seed import seed_if_empty
from app.services import (
    dashboard,
    day_details,
    ensure_defaults,
    export_xlsx,
    extra,
    format_long,
    holidays_set,
    import_rows,
    log,
    mark_closed,
    mark_printed,
    mark_sheets,
    month_cells,
    month_ru,
    plural,
    planned_print_date,
    refresh_statuses,
    reminder_days,
    save_statement,
    set_setting,
    simulated_today,
    today,
    tz_name,
    undo_status,
    undo_sheets,
    weekday_ru,
    block_days,
    delete_statement,
    recalc_planned_dates,
)

TEMPLATES = Path(__file__).parent / "templates"
STATIC = Path(__file__).parent / "static"
UPLOADS = ROOT / "uploads"
UPLOADS.mkdir(exist_ok=True)

app = FastAPI(title="Контроль ведомостей")
app.add_middleware(SessionMiddleware, secret_key=os.environ.get("SECRET_KEY", "vedomosti-local"))
app.mount("/static", StaticFiles(directory=STATIC), name="static")
templates = Jinja2Templates(directory=str(TEMPLATES))


def db_dep():
    db = get_session()
    try:
        yield db
    finally:
        db.close()


@app.on_event("startup")
def startup():
    init_db()
    db = get_session()
    try:
        ensure_defaults(db)
        # Демо-данные только по явной просьбе: в рабочей базе их быть не должно.
        if os.environ.get("VEDOMOSTI_DEMO") == "1":
            seed_if_empty(db)
        refresh_statuses(db)
    finally:
        db.close()


def render(request: Request, name: str, db: Session, **ctx):
    dash = dashboard(db)
    ctx.update(
        request=request,
        today=dash["today"],
        today_label=format_long(dash["today"]),
        urgent=dash["urgent"],
        bell={
            "vedomosti": dash["vedomosti_left"],
            "sheets": dash["sheets_left"],
            "close": len(dash["close_soon"]),
            "overdue": len(dash["overdue"]),
        },
        plural=plural,
        status_labels=STATUS_LABELS,
        form_labels=FORM_LABELS,
        weekday_ru=weekday_ru,
        format_long=format_long,
    )
    return templates.TemplateResponse(request, name, ctx)


@app.get("/", response_class=HTMLResponse)
def home(request: Request, db: Session = Depends(db_dep)):
    data = dashboard(db)
    show_modal = request.query_params.get("skip_modal") != "1"
    return render(request, "today.html", db, **data, show_modal=show_modal)


@app.post("/print/{sid}")
def do_print(sid: int, request: Request, db: Session = Depends(db_dep), print_date: str = Form(default="")):
    d = date.fromisoformat(print_date) if print_date else today(db)
    mark_printed(db, sid, d)
    return RedirectResponse(request.headers.get("referer") or "/", status_code=303)


@app.post("/print-all")
def do_print_all(request: Request, db: Session = Depends(db_dep), confirm: str = Form(default=""), scope: str = Form(default="all")):
    if confirm == "yes":
        data = dashboard(db)
        items = data.get("print_today") or []
        for s, info in items:
            if scope == "written" and not info["need_sheets"]:
                continue
            if scope == "oral" and info["need_sheets"]:
                continue
            mark_printed(db, s.id, today(db), sheets=None)
    return RedirectResponse("/", status_code=303)


@app.post("/sheets-all")
def do_sheets_all(request: Request, db: Session = Depends(db_dep), confirm: str = Form(default="")):
    if confirm == "yes":
        data = dashboard(db)
        for s, _ in data["sheets_today"]:
            if not s.sheets_printed:
                mark_sheets(db, s.id)
    return RedirectResponse("/", status_code=303)


@app.post("/sheets/{sid}")
def do_sheets(sid: int, request: Request, db: Session = Depends(db_dep)):
    mark_sheets(db, sid)
    return RedirectResponse(request.headers.get("referer") or "/", status_code=303)


@app.post("/close/{sid}")
def do_close(sid: int, request: Request, db: Session = Depends(db_dep)):
    mark_closed(db, sid)
    return RedirectResponse(request.headers.get("referer") or "/", status_code=303)


@app.post("/undo/{sid}")
def do_undo(sid: int, request: Request, db: Session = Depends(db_dep)):
    undo_status(db, sid)
    return RedirectResponse(request.headers.get("referer") or "/", status_code=303)


@app.post("/undo-sheets/{sid}")
def do_undo_sheets(sid: int, request: Request, db: Session = Depends(db_dep)):
    undo_sheets(db, sid)
    return RedirectResponse(request.headers.get("referer") or "/", status_code=303)


@app.get("/calendar", response_class=HTMLResponse)
def calendar_page(request: Request, db: Session = Depends(db_dep), year: int | None = None, month: int | None = None):
    t = today(db)
    year = year or t.year
    month = month or t.month
    if month < 1:
        month, year = 12, year - 1
    if month > 12:
        month, year = 1, year + 1
    prev_m, prev_y = (12, year - 1) if month == 1 else (month - 1, year)
    next_m, next_y = (1, year + 1) if month == 12 else (month + 1, year)
    months = ["", "январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"]
    return render(
        request,
        "calendar.html",
        db,
        year=year,
        month=month,
        month_name=months[month],
        cells=month_cells(db, year, month),
        prev_y=prev_y,
        prev_m=prev_m,
        next_y=next_y,
        next_m=next_m,
        selected=None,
    )


@app.get("/calendar/{iso}", response_class=HTMLResponse)
def calendar_day(iso: str, request: Request, db: Session = Depends(db_dep)):
    day = date.fromisoformat(iso)
    t = today(db)
    months = ["", "январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"]
    return render(
        request,
        "calendar.html",
        db,
        year=day.year,
        month=day.month,
        month_name=months[day.month],
        cells=month_cells(db, day.year, day.month),
        prev_y=day.year if day.month > 1 else day.year - 1,
        prev_m=day.month - 1 if day.month > 1 else 12,
        next_y=day.year if day.month < 12 else day.year + 1,
        next_m=day.month + 1 if day.month < 12 else 1,
        selected=day_details(db, day),
    )


@app.get("/statements", response_class=HTMLResponse)
def statements_page(
    request: Request,
    db: Session = Depends(db_dep),
    date_from: str = "",
    date_to: str = "",
    direction: str = "",
    course: str = "",
    status: str = "",
    form: str = "",
    q: str = "",
    sheets: str = "",
):
    refresh_statuses(db)
    stmt = select(Statement)
    if date_from:
        stmt = stmt.where(Statement.exam_date >= date.fromisoformat(date_from))
    if date_to:
        stmt = stmt.where(Statement.exam_date <= date.fromisoformat(date_to))
    if direction:
        stmt = stmt.where(Statement.direction.contains(direction))
    if course:
        stmt = stmt.where(Statement.course == course)
    if status:
        stmt = stmt.where(Statement.status == status)
    if form:
        stmt = stmt.where(Statement.form == form)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(Statement.subject.like(like), Statement.group_name.like(like), Statement.direction.like(like)))
    stmt = stmt.order_by(Statement.exam_date, Statement.exam_time)
    rows = [(s, extra(s, db)) for s in db.scalars(stmt).all()]
    if sheets == "needed":
        rows = [r for r in rows if r[1]["sheets_state"] == "needed"]
    elif sheets == "printed":
        rows = [r for r in rows if r[1]["sheets_state"] == "printed"]
    elif sheets == "none":
        rows = [r for r in rows if r[1]["sheets_state"] == "none"]
    dirs = sorted({row[0] for row in db.execute(select(Statement.direction).distinct()).all() if row[0]})
    return render(
        request,
        "statements.html",
        db,
        rows=rows,
        dirs=dirs,
        filters={"date_from": date_from, "date_to": date_to, "direction": direction, "course": course, "status": status, "form": form, "q": q, "sheets": sheets},
    )


@app.get("/statements/export")
def statements_export(
    db: Session = Depends(db_dep),
    date_from: str = "",
    date_to: str = "",
    direction: str = "",
    course: str = "",
    status: str = "",
    form: str = "",
    q: str = "",
    sheets: str = "",
):
    stmt = select(Statement)
    if date_from:
        stmt = stmt.where(Statement.exam_date >= date.fromisoformat(date_from))
    if date_to:
        stmt = stmt.where(Statement.exam_date <= date.fromisoformat(date_to))
    if direction:
        stmt = stmt.where(Statement.direction.contains(direction))
    if course:
        stmt = stmt.where(Statement.course == course)
    if status:
        stmt = stmt.where(Statement.status == status)
    if form:
        stmt = stmt.where(Statement.form == form)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(Statement.subject.like(like), Statement.group_name.like(like)))
    rows = [(s, extra(s, db)) for s in db.scalars(stmt.order_by(Statement.exam_date)).all()]
    if sheets == "needed":
        rows = [r for r in rows if r[1]["sheets_state"] == "needed"]
    elif sheets == "printed":
        rows = [r for r in rows if r[1]["sheets_state"] == "printed"]
    elif sheets == "none":
        rows = [r for r in rows if r[1]["sheets_state"] == "none"]
    buf = export_xlsx(rows)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=vedomosti.xlsx"},
    )


@app.get("/statements/new", response_class=HTMLResponse)
def statement_new(request: Request, db: Session = Depends(db_dep)):
    return render(request, "statement_form.html", db, item=None)


@app.get("/statements/{sid}/edit", response_class=HTMLResponse)
def statement_edit(sid: int, request: Request, db: Session = Depends(db_dep)):
    item = db.get(Statement, sid)
    return render(request, "statement_form.html", db, item=item)


@app.post("/statements/save")
def statement_save(
    request: Request,
    db: Session = Depends(db_dep),
    sid: str = Form(default=""),
    exam_date: str = Form(),
    exam_time: str = Form(default=""),
    direction: str = Form(),
    subject: str = Form(),
    course: str = Form(default=""),
    group_name: str = Form(),
    kind: str = Form(default="Экзамен"),
    form: str = Form(default="письменно"),
    room: str = Form(default=""),
    teacher: str = Form(default=""),
    note: str = Form(default=""),
):
    save_statement(
        db,
        {
            "exam_date": exam_date,
            "exam_time": exam_time,
            "direction": direction,
            "subject": subject,
            "course": course,
            "group_name": group_name,
            "kind": kind,
            "form": form,
            "room": room,
            "teacher": teacher,
            "note": note,
        },
        int(sid) if sid else None,
    )
    return RedirectResponse("/statements", status_code=303)


@app.post("/statements/{sid}/delete")
def statement_delete(sid: int, db: Session = Depends(db_dep)):
    delete_statement(db, sid)
    return RedirectResponse("/statements", status_code=303)


@app.get("/upload", response_class=HTMLResponse)
def upload_page(request: Request, db: Session = Depends(db_dep)):
    return render(request, "upload.html", db, preview=None, notices=[], error="")


@app.post("/upload/preview", response_class=HTMLResponse)
async def upload_preview(request: Request, db: Session = Depends(db_dep), file: UploadFile = File(...)):
    dest = UPLOADS / (file.filename or "schedule.xlsx")
    dest.write_bytes(await file.read())
    request.session["upload_path"] = str(dest)
    rows, notices = parse_file(dest, holidays_set(db))
    ok = [r for r in rows if r.ok]
    bad = [r for r in rows if not r.ok]
    warn = [r for r in rows if r.warnings]
    preview = {"ok": ok, "bad": bad, "warn": warn, "total": len(ok), "filename": dest.name}
    return render(request, "upload.html", db, preview=preview, notices=notices, error="")


@app.post("/upload/confirm")
def upload_confirm(request: Request, db: Session = Depends(db_dep)):
    path = request.session.get("upload_path")
    if not path:
        return RedirectResponse("/upload", status_code=303)
    rows, _ = parse_file(path, holidays_set(db))
    stats = import_rows(db, [r for r in rows if r.ok])
    request.session.pop("upload_path", None)
    return RedirectResponse(f"/statements?imported={stats['created']}&skipped={stats['skipped']}", status_code=303)


@app.post("/upload/cancel")
def upload_cancel(request: Request):
    request.session.pop("upload_path", None)
    return RedirectResponse("/upload", status_code=303)


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, db: Session = Depends(db_dep), saved: str = ""):
    hol = list(db.scalars(select(Holiday).order_by(Holiday.day)).all())
    return render(
        request,
        "settings.html",
        db,
        holidays=hol,
        timezone=tz_name(db),
        block_days=block_days(db),
        reminder_days=reminder_days(db),
        simulated=get_sim(db),
        saved=saved,
    )


def get_sim(db: Session) -> str:
    from app.services import get_setting

    return get_setting(db, "simulated_today", "")


@app.post("/settings/save")
def settings_save(
    db: Session = Depends(db_dep),
    timezone: str = Form(),
    block_days_val: int = Form(alias="block_days"),
    reminder_days_val: int = Form(alias="reminder_days"),
    simulated_today_val: str = Form(alias="simulated_today", default=""),
):
    set_setting(db, "timezone", timezone)
    set_setting(db, "block_days", str(block_days_val))
    set_setting(db, "reminder_days", str(reminder_days_val))
    set_setting(db, "simulated_today", simulated_today_val)
    recalc_planned_dates(db)
    return RedirectResponse("/settings?saved=1", status_code=303)


@app.post("/settings/holiday")
def add_holiday(db: Session = Depends(db_dep), day: str = Form(), title: str = Form(default="Нерабочий день")):
    d = date.fromisoformat(day)
    if not db.scalar(select(Holiday).where(Holiday.day == d)):
        db.add(Holiday(day=d, title=title or "Нерабочий день"))
        db.commit()
        recalc_planned_dates(db)
    return RedirectResponse("/settings?saved=1", status_code=303)


@app.post("/settings/holiday/{hid}/delete")
def del_holiday(hid: int, db: Session = Depends(db_dep)):
    h = db.get(Holiday, hid)
    if h:
        db.delete(h)
        db.commit()
        recalc_planned_dates(db)
    return RedirectResponse("/settings?saved=1", status_code=303)


@app.get("/backup")
def backup():
    if not DB_PATH.exists():
        return RedirectResponse("/settings")
    return FileResponse(DB_PATH, filename="vedomosti-backup.db", media_type="application/octet-stream")
