from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from typing import Any, Iterator

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker

from .config import DATABASE_URL, now_iso
from .models import AuditLog, Base, Setting

_connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=_connect_args, pool_pre_ping=True, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)

if DATABASE_URL.startswith("sqlite"):

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_connection, _record):  # pragma: no cover - infra
        cur = dbapi_connection.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=5000")
        cur.close()


def init_db() -> None:
    Base.metadata.create_all(bind=engine)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def get_setting(db: Session, key: str, default: Any = None) -> Any:
    row = db.get(Setting, key)
    if row is None:
        return default
    value = row.value
    if isinstance(value, dict) and "value" in value and len(value) <= 2 and "value" in value:
        return value["value"]
    return value


def set_setting(db: Session, key: str, value: Any, actor: str = "system") -> None:
    row = db.get(Setting, key)
    if row is None:
        row = Setting(key=key, value=value)
        db.add(row)
    else:
        row.value = value
    row.updated_at = now_iso()
    row.updated_by = actor


def get_data_mode(db: Session) -> str:
    return str(get_setting(db, "data_mode", "demo") or "demo")


def add_audit(
    db: Session,
    actor: str,
    role: str,
    action: str,
    target_type: str = "",
    target_id: str = "",
    before: dict | None = None,
    after: dict | None = None,
    result: str = "ok",
    ip: str = "127.0.0.1",
) -> None:
    db.add(
        AuditLog(
            actor=actor,
            role=role,
            action=action,
            target_type=target_type,
            target_id=str(target_id)[:128],
            before=before or {},
            after=after or {},
            result=result,
            ip=ip,
            trace_id=hashlib.md5(f"{now_iso()}{action}{actor}".encode()).hexdigest()[:16],
        )
    )


def stable_hash(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
