"""고객 A/S 사이트가 쓰는 표만. 칸 이름·형식은 crm-rma/backend/app/models 와 같아야 한다.

crm-rma 와 다른 점은 넷뿐이다 (tests/test_crm_schema_match.py 가 나머지를 대조한다):
  1. company 는 id · name 두 칸만 둔다 (읽기 전용)
  2. as_case.item_id · rma_id 는 외래키 선언 없는 정수 칸 (item · rma 표를 여기서 정의하지 않는다)
  3. app_user 는 id · username · display_name · use_yn · deleted_yn · cs_field_yn 여섯 칸만 둔다 (읽기 전용 — 외근 직원 이름 · 접속 허용 확인용)
  4. 그 밖의 표는 정의하지 않는다
시각 칸은 모두 timezone=True (PostgreSQL 9시간 오차 방지).
"""
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import relationship

from .database import Base


class Company(Base):
    __tablename__ = "company"
    id = Column(Integer, primary_key=True)
    name = Column(String(120), nullable=False)


class AppUser(Base):
    """사용자 일부 칸만 (읽기 전용). cs_field_yn = 외부 CS 접속 (2026-12-07) — Y 인 사람만 CS 외근 사이트에 들어간다."""
    __tablename__ = "app_user"
    id = Column(Integer, primary_key=True)
    username = Column(String(60), unique=True, nullable=False)
    display_name = Column(String(60), nullable=False)
    use_yn = Column(String(1), default="Y")
    deleted_yn = Column(String(1), default="N")
    cs_field_yn = Column(String(1), nullable=False, default="N", server_default="N")


class CommonCodeGroup(Base):
    __tablename__ = "common_code_group"
    id = Column(Integer, primary_key=True)
    group_code = Column(String(40), unique=True, nullable=False)
    group_name = Column(String(80), nullable=False)
    codes = relationship("CommonCode", back_populates="group")


class CommonCode(Base):
    __tablename__ = "common_code"
    id = Column(Integer, primary_key=True)
    group_id = Column(Integer, ForeignKey("common_code_group.id"), nullable=False)
    code = Column(String(40), nullable=False)
    display_name = Column(String(80), nullable=False)
    sort_order = Column(Integer, default=0)
    use_yn = Column(String(1), default="Y")
    group = relationship("CommonCodeGroup", back_populates="codes")


class AutoNumberRule(Base):
    __tablename__ = "auto_number_rule"
    id = Column(Integer, primary_key=True)
    doc_code = Column(String(40), unique=True, nullable=False)
    doc_name = Column(String(120), nullable=False)
    auto_yn = Column(String(1), default="Y")
    text_prefix = Column(String(20), default="")
    date_format = Column(String(20), default="YYMMDD")
    number_length = Column(Integer, default=10)
    use_yn = Column(String(1), default="Y")


class RecordRevision(Base):
    """수정 번호 표 — 직원 화면과 동시 저장 확인을 맞춘다 (scope "as.case")."""
    __tablename__ = "record_revision"
    scope = Column(String(40), primary_key=True)
    ref_key = Column(String(60), primary_key=True)
    rev = Column(Integer, nullable=False, default=0)
    updated_by = Column(String(50))
    updated_by_name = Column(String(50))
    updated_at = Column(DateTime(timezone=True))


class AsPortalAccount(Base):
    __tablename__ = "as_portal_account"

    id = Column(Integer, primary_key=True)
    company_id = Column(Integer, ForeignKey("company.id"), nullable=False, index=True)
    login_id = Column(String(30), nullable=False, unique=True)
    hashed_password = Column(String(255), nullable=False)
    label = Column(String(120))
    use_yn = Column(String(1), nullable=False, default="Y")
    must_change_pw = Column(String(1), nullable=False, default="Y")
    fail_count = Column(Integer, nullable=False, default=0)
    locked_until = Column(DateTime(timezone=True))
    token_ver = Column(Integer, nullable=False, default=0)
    last_login_at = Column(DateTime(timezone=True))
    last_login_ip = Column(String(64))
    pw_changed_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    created_by_name = Column(String(60))

    company = relationship("Company")


class AsCase(Base):
    __tablename__ = "as_case"
    __table_args__ = (UniqueConstraint("portal_account_id", "client_key", name="uq_as_case_account_client_key"),)

    id = Column(Integer, primary_key=True)
    as_no = Column(String(16), nullable=False, unique=True, index=True)
    source = Column(String(10), nullable=False, default="staff")  # portal / staff
    company_id = Column(Integer, ForeignKey("company.id"), nullable=False, index=True)
    portal_account_id = Column(Integer, ForeignKey("as_portal_account.id"), index=True)
    client_key = Column(String(40))
    status = Column(String(10), nullable=False, default="received", index=True)  # received/open/hold/done/closed
    method = Column(String(30))
    received_date = Column(String(10), nullable=False)  # YYYY-MM-DD
    reporter_name = Column(String(60))
    reporter_phone = Column(String(40))
    product_group = Column(String(60))  # 공통코드 AS_PRODUCT_GROUP
    model_text = Column(String(200))
    item_id = Column(Integer)           # crm-rma: item.id 를 가리킨다 (여기서는 값만 그대로 둔다)
    part_no = Column(String(100))
    item_name = Column(String(200))
    qty = Column(Integer, nullable=False, default=1)
    symptom = Column(Text, nullable=False)
    site_name = Column(String(120))
    site_address = Column(String(255))
    site_address_detail = Column(String(200))  # 상세주소 (2026-11-24 — crm-rma 가 먼저 열을 더한다)
    site_phone = Column(String(40))
    action_note = Column(Text)          # 고객에게 안 보임
    delivery_note = Column(Text)        # 고객에게 안 보임
    replace_date = Column(String(10))
    manager_name = Column(String(60))
    rma_id = Column(Integer)            # crm-rma: rma.id 를 가리킨다 (여기서는 값만 그대로 둔다)
    rma_no_text = Column(String(60))
    replaced_parts = Column(Text)
    origin = Column(String(60))
    fault = Column(String(60))
    customer_notice = Column(Text)      # 고객에게 보이는 유일한 직원 입력 칸
    confirmed_at = Column(DateTime(timezone=True))
    confirmed_by_name = Column(String(60))
    closed_at = Column(DateTime(timezone=True))
    canceled_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    created_by_name = Column(String(60))
    updated_by_name = Column(String(60))
    # ── CS 외근 사이트 현장 보고 (2026-12-07, crm-rma 가 먼저 열을 더한다) ──
    field_report_at = Column(DateTime(timezone=True))   # 작업 완료 보고 시각
    field_seen_at = Column(DateTime(timezone=True))     # 사무실이 확인한 시각
    field_done_at = Column(DateTime(timezone=True))     # 현장 작업 완료 시각
    field_done_by_name = Column(String(60))             # 완료 보고한 외근 직원
    from_dlv_item_id = Column(Integer, index=True)       # 납품 일정 수리 회수에서 자동으로 만든 접수 (crm-rma 와 같게, 여기선 안 씀)

    company = relationship("Company")
    photos = relationship("AsCasePhoto", cascade="all, delete-orphan", order_by="AsCasePhoto.id")
    logs = relationship("AsCaseLog", cascade="all, delete-orphan", order_by="AsCaseLog.log_date, AsCaseLog.id")


class AsCasePhoto(Base):
    __tablename__ = "as_case_photo"

    id = Column(Integer, primary_key=True)
    case_id = Column(Integer, ForeignKey("as_case.id"), nullable=False, index=True)
    stored_name = Column(String(80), nullable=False)
    orig_name = Column(String(255))
    content_type = Column(String(100))
    size = Column(Integer)
    uploaded_by = Column(String(10), nullable=False)  # customer / staff
    uploaded_by_name = Column(String(60))
    uploaded_by_user_id = Column(Integer)  # 현장 직원이 올린 사진의 주인(app_user.id)
    log_id = Column(Integer)  # 같이 올린 현장 기록(as_case_log.id) — FK 없음. 칸 주인은 CRM(seed 가 더함, 2026-12-08)
    taken_at = Column(DateTime(timezone=True))  # 찍은 시각(EXIF, 브라우저가 읽어 보냄). 칸 주인은 CRM(seed, 2026-12-09)
    taken_src = Column(String(10))  # 'file' = 파일 수정 날짜로 대신. NULL = EXIF. 칸 주인은 CRM (2026-12-09)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class AsCaseCost(Base):
    """현장 비용(2026-12-08) — 한 줄 = 한 항목 한 금액(원). 표 주인은 CRM(seed 가 만든다). CS 사이트는 현장 보고와 같이 적고 고친다.
    log_id 는 FK 없음 — 기록이 지워져도 비용은 남는다. 고객 사이트는 이 표를 읽지 않는다."""
    __tablename__ = "as_case_cost"

    id = Column(Integer, primary_key=True)
    case_id = Column(Integer, ForeignKey("as_case.id"), nullable=False, index=True)
    log_id = Column(Integer, index=True)
    cost_date = Column(String(10), nullable=False)
    kind = Column(String(40), nullable=False)   # crm-rma 와 같게 — 공통코드 코드 칸 40자
    amount = Column(Integer, nullable=False)
    memo = Column(String(200))
    source = Column(String(10))
    created_by_user_id = Column(Integer)
    created_by_name = Column(String(60))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    updated_by_name = Column(String(60))


class AsCaseLog(Base):
    """처리 기록. 고객에게는 내보내지 않는다 (고객 사이트는 취소할 때 한 줄을 더하기만 한다)."""
    __tablename__ = "as_case_log"

    id = Column(Integer, primary_key=True)
    case_id = Column(Integer, ForeignKey("as_case.id"), nullable=False, index=True)
    log_date = Column(String(10), nullable=False)
    kind = Column(String(20))
    content = Column(Text, nullable=False)
    issue_class = Column(String(10))
    issue_type = Column(String(20))
    source = Column(String(10))  # 'field' = CS 외근 사이트에서 적은 기록. 비면 사무실 기록
    created_by_user_id = Column(Integer)  # 적은 사람(app_user.id)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    created_by_name = Column(String(60))
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    updated_by_name = Column(String(60))
