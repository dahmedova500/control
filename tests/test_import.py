from datetime import date

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.models import Base, Statement
from app.parser import ParsedRow
from app.services import import_rows, mark_printed


def _session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _row(**kwargs):
    base = dict(
        exam_date=date(2026, 12, 10),
        exam_time="08:30",
        direction="ИСиП",
        subject="Модули",
        course="3",
        group_name="1",
        kind="Дифф. зачет",
        form="письменно",
    )
    base.update(kwargs)
    return ParsedRow(**base)


def test_reimport_does_not_duplicate():
    db: Session = _session()
    rows = [_row(), _row(group_name="4", exam_time="08:30")]
    first = import_rows(db, rows)
    assert first["created"] == 2
    second = import_rows(db, rows)
    assert second["created"] == 0
    assert second["skipped"] == 2
    assert len(list(db.scalars(select(Statement)))) == 2


def test_reimport_does_not_overwrite_printed():
    db: Session = _session()
    import_rows(db, [_row()])
    s = db.scalar(select(Statement))
    mark_printed(db, s.id, date(2026, 12, 9))
    import_rows(db, [_row(exam_time="99:99")])
    s2 = db.scalar(select(Statement))
    assert s2.exam_time == "08:30"
    assert s2.status == "printed"
