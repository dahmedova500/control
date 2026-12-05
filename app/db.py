from __future__ import annotations

from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models import Base

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)
DB_PATH = DATA_DIR / "vedomosti.db"
DATABASE_URL = f"sqlite:///{DB_PATH}"

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


def init_db() -> None:
    Base.metadata.create_all(engine)
    with engine.connect() as conn:
        cols = [row[1] for row in conn.execute(text("PRAGMA table_info(statements)"))]
        if "sheets_printed" not in cols:
            conn.execute(text("ALTER TABLE statements ADD COLUMN sheets_printed BOOLEAN NOT NULL DEFAULT 0"))
        if "sheets_printed_at" not in cols:
            conn.execute(text("ALTER TABLE statements ADD COLUMN sheets_printed_at DATE"))
        conn.commit()


def get_session() -> Session:
    return SessionLocal()
