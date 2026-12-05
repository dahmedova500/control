"""Разбор Excel/CSV расписания и колонки «Группы и время»."""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import Path

from openpyxl import load_workbook

from app.dates import normalize_form, planned_print_date, sheets_needed

GROUP_CHUNK = re.compile(
    r"(?:гр\.?\s*)?([^:]+?)\s*:\s*(\d{1,2}[:.\-]\d{2})",
    re.IGNORECASE,
)
RANGE_RE = re.compile(r"^(\d+)\s*[–\-]\s*(\d+)$")


@dataclass
class ParsedRow:
    exam_date: date | None
    exam_time: str
    direction: str
    subject: str
    course: str
    group_name: str
    kind: str
    form: str
    room: str = ""
    teacher: str = ""
    source_line: str = ""
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def parse_groups_and_time(text: str) -> list[tuple[str, str]]:
    """Вернуть список (группа, время)."""
    raw = (text or "").strip()
    if not raw:
        return []
    result: list[tuple[str, str]] = []
    for piece in re.split(r"[;]+", raw):
        piece = piece.strip()
        if not piece:
            continue
        m = GROUP_CHUNK.search(piece)
        if not m:
            continue
        groups_part, time_part = m.group(1), m.group(2)
        t = _norm_time(time_part)
        for g in expand_groups(groups_part):
            result.append((g, t))
    return result


def expand_groups(text: str) -> list[str]:
    parts = [p.strip() for p in (text or "").split(",") if p.strip()]
    out: list[str] = []
    for part in parts:
        part = part.replace("гр.", "").replace("гр", "").strip()
        m = RANGE_RE.match(part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a > b:
                a, b = b, a
            for n in range(a, b + 1):
                out.append(str(n))
        else:
            out.append(part)
    return out


def _norm_time(value) -> str:
    if isinstance(value, time):
        return value.strftime("%H:%M")
    if isinstance(value, datetime):
        return value.strftime("%H:%M")
    s = str(value or "").strip().replace(".", ":").replace("-", ":")
    m = re.match(r"^(\d{1,2}):(\d{2})", s)
    if not m:
        return s
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def _as_date(value) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


def _header_map(headers: list[str]) -> dict[str, int]:
    aliases = {
        "дата": "date",
        "направление": "direction",
        "направление (код)": "dir_code",
        "код специальности": "spec_code",
        "предмет": "subject",
        "курс": "course",
        "вид": "kind",
        "форма проведения": "form",
        "форма": "form",
        "группы и время": "groups",
        "группа": "group",
        "время": "time",
        "аудитория": "room",
        "преподаватель": "teacher",
        "экзаменатор": "examiner",
        "ассистент": "assistant",
        "ещё преподаватель": "teacher2",
    }
    mapping: dict[str, int] = {}
    for i, h in enumerate(headers):
        key = aliases.get(" ".join(str(h or "").strip().lower().split()))
        if key and key not in mapping:
            mapping[key] = i
    return mapping


def _cell(row: list, idx: int | None) -> str:
    if idx is None or idx >= len(row):
        return ""
    v = row[idx]
    return "" if v is None else str(v).strip()


def parse_table(rows: list[list], holidays: set[date] | None = None) -> tuple[list[ParsedRow], list[str]]:
    notices: list[str] = []
    if not rows:
        return [], ["Файл пустой."]
    headers = [str(c or "").strip() for c in rows[0]]
    col = _header_map(headers)
    if "date" not in col or "subject" not in col or ("groups" not in col and "group" not in col):
        return [], ["Не найдены обязательные колонки: Дата, Предмет и Группы и время (или Группа)."]
    if "direction" not in col and "dir_code" not in col:
        return [], ["Нет колонки «Направление»."]
    form_missing = "form" not in col
    if form_missing:
        notices.append("В файле нет колонки «Форма проведения». Для всех строк принято «письменно».")

    parsed: list[ParsedRow] = []
    for i, raw in enumerate(rows[1:], start=2):
        if not raw or all(c is None or str(c).strip() == "" for c in raw):
            continue
        exam_date = _as_date(raw[col["date"]] if col["date"] < len(raw) else None)
        direction = _cell(raw, col.get("direction"))
        dir_code = _cell(raw, col.get("dir_code"))
        spec = _cell(raw, col.get("spec_code"))
        if dir_code and direction and dir_code not in direction:
            direction = f"{dir_code} ({spec} {direction})".replace("  ", " ").strip()
        elif dir_code and not direction:
            direction = dir_code
        subject = _cell(raw, col.get("subject"))
        course = _cell(raw, col.get("course"))
        kind = _cell(raw, col.get("kind")) or "Экзамен"
        form_raw = _cell(raw, col.get("form")) if not form_missing else "письменно"
        groups_text = _cell(raw, col.get("groups"))
        room = _cell(raw, col.get("room"))
        teacher_bits = [
            _cell(raw, col.get("teacher")),
            _cell(raw, col.get("examiner")),
            _cell(raw, col.get("assistant")),
            _cell(raw, col.get("teacher2")),
        ]
        teacher = ", ".join(x for x in teacher_bits if x)
        source = f"строка {i}"

        if groups_text:
            pairs = parse_groups_and_time(groups_text)
        else:
            g = _cell(raw, col.get("group"))
            t = _norm_time(_cell(raw, col.get("time")))
            pairs = [(g, t)] if g else []
        warnings: list[str] = []
        errors: list[str] = []
        if exam_date is None:
            errors.append("Пустая или непонятная дата.")
        if not direction:
            errors.append("Не указано направление.")
        if not subject:
            errors.append("Не указан предмет.")
        if not pairs:
            errors.append(f"Не распознаны группы и время: «{groups_text}».")
            warnings.append("Подозрительная ячейка «Группы и время».")
            parsed.append(
                ParsedRow(
                    exam_date=exam_date,
                    exam_time="",
                    direction=direction,
                    subject=subject,
                    course=course,
                    group_name="",
                    kind=kind,
                    form=normalize_form(form_raw),
                    room=room,
                    teacher=teacher,
                    source_line=source,
                    warnings=warnings,
                    errors=errors,
                )
            )
            continue
        form = normalize_form(form_raw)
        for group_name, exam_time in pairs:
            parsed.append(
                ParsedRow(
                    exam_date=exam_date,
                    exam_time=exam_time,
                    direction=direction,
                    subject=subject,
                    course=course,
                    group_name=group_name,
                    kind=kind,
                    form=form,
                    room=room,
                    teacher=teacher,
                    source_line=source,
                    warnings=list(warnings),
                    errors=list(errors),
                )
            )
    return parsed, notices


def parse_file(path: str | Path, holidays: set[date] | None = None) -> tuple[list[ParsedRow], list[str]]:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in {".xlsx", ".xlsm"}:
        wb = load_workbook(path, data_only=True, read_only=True)
        ws = wb[wb.sheetnames[0]]
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        wb.close()
        return parse_table(rows, holidays)
    if suffix == ".csv":
        text = path.read_text(encoding="utf-8-sig")
        reader = csv.reader(io.StringIO(text), delimiter=";")
        rows = [row for row in reader]
        if len(rows[0]) == 1 and "," in rows[0][0]:
            reader = csv.reader(io.StringIO(text), delimiter=",")
            rows = [row for row in reader]
        return parse_table(rows, holidays)
    return [], [f"Неподдерживаемый формат: {suffix}"]


def unique_key(row: ParsedRow) -> tuple:
    return (row.exam_date, row.direction, row.subject, str(row.course), row.group_name, row.kind)
