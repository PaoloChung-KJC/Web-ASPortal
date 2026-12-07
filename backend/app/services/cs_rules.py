"""CS 외근 사이트 규칙 — 보이는 건 · 현장 기록 종류 · as_case 현장 칸 쓰기.

as_case 는 Core UPDATE 로 field_* 칸만 고친다(설계 5-5). 모델 AsCase 의 updated_at 에 onupdate 가 걸려 있어
AsCase.__table__ 으로 UPDATE 하면 Core 에서도 updated_at 이 같이 바뀐다 → 현장 칸만 가진 가벼운 표(FIELD_TABLE)로 쓴다.
(CS DB 계정은 as_case 에서 이 세 칸만 UPDATE 권한이 있다 — 설계 5-6)
"""
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Integer, MetaData, String, Table, update
from sqlalchemy.orm import Query, Session

from ..models import AsCase

FIELD_LOG_KINDS = ("VISIT", "PICKUP", "MEMO")          # 현장에서 고를 수 있는 기록 종류(코드 고정, 첫째가 기본)
OPEN_STATUSES = ("received", "open", "hold")           # 진행 중 — 완료(done) · 자체클로징(closed)은 안 보인다
DONE_LOG_TEXT = "현장 작업 완료 보고"
STATUS_LABEL = {"received": "접수됨", "open": "미결", "hold": "보류"}   # crm-rma services/as_case.STATUS_LABEL 과 같은 이름

# as_case 의 현장 칸만 (onupdate 없음 — updated_at 을 건드리지 않는다)
FIELD_TABLE = Table(
    "as_case", MetaData(),
    Column("id", Integer, primary_key=True),
    Column("field_report_at", DateTime(timezone=True)),
    Column("field_done_at", DateTime(timezone=True)),
    Column("field_done_by_name", String(60)),
)


def visible_cases(db: Session) -> Query:
    """CS 사이트에 보이는 건: 구분 CS 이고 진행 중. 구분이 빈 건은 사무실이 CS 로 정해야 나온다."""
    return db.query(AsCase).filter(AsCase.method == "CS", AsCase.status.in_(OPEN_STATUSES))


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def touch_report(db: Session, case_id: int) -> None:
    """현장 보고 시각(field_report_at)만 갱신 — CRM 에 '새 현장 보고'가 뜬다. 커밋은 부른 쪽."""
    db.execute(update(FIELD_TABLE).where(FIELD_TABLE.c.id == case_id).values(field_report_at=now_utc()))


def mark_done(db: Session, case_id: int, by_name: str) -> bool:
    """작업 완료 보고 칸을 채운다. 이미 보고된 건(field_done_at 있음)이면 아무것도 안 하고 False — 동시에 눌러도 한 번만."""
    now = now_utc()
    res = db.execute(update(FIELD_TABLE)
                     .where(FIELD_TABLE.c.id == case_id, FIELD_TABLE.c.field_done_at.is_(None))
                     .values(field_done_at=now, field_done_by_name=(by_name or "")[:60], field_report_at=now))
    return res.rowcount == 1
