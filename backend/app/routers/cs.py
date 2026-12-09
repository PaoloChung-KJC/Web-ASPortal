"""CS 외근 사이트 API (/api/cs) — 외근 직원이 폰으로 CS 건을 보고 현장 기록 · 사진 · 작업 완료 보고를 올린다.

설계: crm-rma docs/superpowers/specs/2026-12-07-cs-field-site-design.md 5-3 · 5-4 · 5-5.
- 로그인은 NAS SSO(oidc/login · oidc/callback) 뿐, 나머지는 모두 get_cs_user(요청마다 '외부 CS 접속' 다시 확인).
- 보이는 건은 cs_rules.visible_cases(구분 CS · 진행 중) 뿐. 그 밖의 번호로 오면 있는지조차 알리지 않고 404.
- as_case 는 ORM 으로 고치지 않는다 — cs_rules 의 Core UPDATE 로 field_* 칸만(updated_at · 동시 저장 확인 그대로).
- 고객용 규칙(case_rules.portal_view)은 쓰지 않는다. 고객 입구(portal.py)는 이 파일을 모른다.
"""
import hmac
import secrets
from datetime import date, datetime, timezone
from typing import Any, Optional
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session, contains_eager

from ..config import OIDC_CLIENT_ID, OIDC_REDIRECT_URI
from ..database import get_db
from ..models import AppUser, AsCase, AsCaseCost, AsCaseLog, AsCasePhoto, CommonCode, CommonCodeGroup, Company
from ..services.photo_name import parse_src, parse_taken
from ..services import photo as as_photo
from ..services import video as as_video
from ..services.case_rules import code_names, today_kst
from ..services.cs_auth import (
    NOT_READY_MSG, create_cs_token, cs_enabled, cs_user_for_username, exchange_code, get_cs_user, oidc_metadata,
    username_from_claims,
)
from ..services.cs_rules import (
    DONE_LOG_TEXT, FIELD_LOG_KINDS, STATUS_LABEL, mark_done, touch_report, visible_cases,
)

router = APIRouter(prefix="/api/cs", tags=["cs"])

STATE_COOKIE = "cs_oidc_state"
STATE_COOKIE_PATH = "/api/cs/oidc"
STATE_BAD_MSG = "SSO 상태값이 유효하지 않습니다"
CASE_NOT_FOUND = "진행 중인 CS 건이 아닙니다"
LOG_NOT_FOUND = "기록을 찾을 수 없습니다"
PHOTO_NOT_FOUND = "사진을 찾을 수 없습니다"
NOT_MY_LOG = "내가 쓴 현장 기록만 고칠 수 있습니다"
NOT_MY_PHOTO = "내가 올린 현장 사진만 지울 수 있습니다"
DONE_ALREADY = "이미 작업 완료 보고를 했습니다"
DONE_NO_DELETE = "작업 완료 보고 전에 올린 사진은 지울 수 없습니다"   # 261208: 완료 뒤에 올린 내 사진은 지울 수 있다
LOG_NOT_MINE_FOR_PHOTO = "같이 올릴 기록을 찾지 못했습니다"
# 현장 비용 (2026-12-08)
COST_GROUP = "AS_COST_KIND"
COST_AMOUNT_MAX = 10_000_000
COST_MEMO_MAX = 200
COST_DEFAULT_CONTENT = "현장 비용"   # 글 없이 비용만 올릴 때 기록 내용
COST_KIND_BAD = "비용 항목을 다시 골라 주세요"
COST_AMOUNT_BAD = f"금액은 1원부터 {COST_AMOUNT_MAX:,}원까지 적을 수 있습니다"
COST_DUP = "같은 비용 항목이 두 번 있습니다"
COST_NOT_MINE = "고칠 수 없는 비용 줄입니다"
COST_MEMO_BAD = f"비용 메모는 {COST_MEMO_MAX}자까지 적을 수 있습니다"
FORMAT_BAD = "입력값 형식이 올바르지 않습니다"
LOG_KIND_GROUP = "AS_LOG_KIND"
PRODUCT_GROUP = "AS_PRODUCT_GROUP"
PHRASE_GROUP = "AS_FIELD_PHRASE"
CONTENT_MAX = 4000
LIST_MAX = 200
SYMPTOM_HEAD = 60


# ---- 공통 ----

def _name(user: AppUser) -> str:
    return (user.display_name or user.username or "")[:60]


def _get_case(db: Session, case_id: int) -> AsCase:
    c = visible_cases(db).filter(AsCase.id == case_id).first()
    if not c:
        raise HTTPException(404, CASE_NOT_FOUND)
    return c


def _head(text: Optional[str]) -> str:
    return (text or "").strip().split("\n", 1)[0].strip()[:SYMPTOM_HEAD]


def _row(c: AsCase) -> dict:
    return {
        "id": c.id, "as_no": c.as_no, "company_name": c.company.name if c.company else None,
        "site_name": c.site_name, "model_text": c.model_text, "symptom_head": _head(c.symptom), "received_date": c.received_date,
        "status_label": STATUS_LABEL.get(c.status, c.status), "field_done_at": c.field_done_at,
    }


def _log_dict(l: AsCaseLog, kinds: dict, me: AppUser) -> dict:
    return {
        "id": l.id, "log_date": l.log_date, "source": l.source, "kind": l.kind,
        "kind_name": kinds.get(l.kind, l.kind) if l.kind else None, "content": l.content,
        "created_by_name": l.created_by_name,
        # 고친 적이 있으면 '수정됨(날짜 · 이름)' — updated_by_name 은 고칠 때만 채운다
        "updated": {"at": l.updated_at, "by_name": l.updated_by_name} if l.updated_by_name else None,
        "mine": _is_mine_log(l, me),
    }


def _is_mine_log(l: AsCaseLog, me: AppUser) -> bool:
    return l.source == "field" and l.created_by_user_id == me.id


def _is_mine_photo(p: AsCasePhoto, me: AppUser) -> bool:
    return p.uploaded_by == "field" and p.uploaded_by_user_id == me.id


# ---- 현장 비용 (2026-12-08) ----

def _active_cost_kinds(db: Session) -> list:
    rows = (db.query(CommonCode.code, CommonCode.display_name)
            .join(CommonCodeGroup, CommonCodeGroup.id == CommonCode.group_id)
            .filter(CommonCodeGroup.group_code == COST_GROUP, CommonCode.use_yn == "Y")
            .order_by(CommonCode.sort_order, CommonCode.id).all())
    return [{"code": c, "name": n} for c, n in rows]


def _cost_dict(r: AsCaseCost, names: dict, my_log_ids: set, me: AppUser) -> dict:
    return {"id": r.id, "log_id": r.log_id, "cost_date": r.cost_date, "kind": r.kind,
            "kind_name": names.get(r.kind, r.kind), "amount": r.amount, "memo": r.memo, "source": r.source,
            "created_by_name": r.created_by_name,
            # 내 줄 = 내가 현장에서 적었고, 묶인 기록이 아직 있는 내 현장 기록 — 그 기록의 [고치기]로만 고친다
            "mine": r.source == "field" and r.created_by_user_id == me.id and r.log_id in my_log_ids}


def _my_log_costs(db: Session, log: AsCaseLog, me: AppUser) -> list:
    return (db.query(AsCaseCost)
            .filter(AsCaseCost.case_id == log.case_id, AsCaseCost.log_id == log.id,
                    AsCaseCost.source == "field", AsCaseCost.created_by_user_id == me.id)
            .order_by(AsCaseCost.id).all())


def _clean_costs(db: Session, raw, existing: list) -> list:
    """보낸 비용 줄을 검사해 [{id|None, kind, amount, memo}] 로. 실패는 400(아무것도 저장하지 않는다).
    id 는 이 기록의 내 줄만. 항목은 새 줄이거나 바꿀 때만 '사용 중인 코드'를 본다. 한 기록 안에서 같은 항목은 한 번."""
    if not isinstance(raw, list) or not all(isinstance(x, dict) for x in raw):
        raise HTTPException(400, FORMAT_BAD)
    by_id = {r.id: r for r in existing}
    active = None
    out, seen = [], set()
    for x in raw:
        rid = x.get("id")
        if rid is not None:
            if isinstance(rid, bool) or not isinstance(rid, int) or rid not in by_id:
                raise HTTPException(400, COST_NOT_MINE)
        kind = x.get("kind")
        if not isinstance(kind, str) or not kind.strip():
            raise HTTPException(400, COST_KIND_BAD)
        kind = kind.strip()
        if rid is None or by_id[rid].kind != kind:
            if active is None:
                active = {k["code"] for k in _active_cost_kinds(db)}
            if kind not in active:
                raise HTTPException(400, COST_KIND_BAD)
        amount = x.get("amount")
        if isinstance(amount, bool) or not isinstance(amount, int) or not 1 <= amount <= COST_AMOUNT_MAX:
            raise HTTPException(400, COST_AMOUNT_BAD)
        memo = x.get("memo")
        if memo is not None and not isinstance(memo, str):
            raise HTTPException(400, FORMAT_BAD)
        memo = (memo or "").strip() or None
        if memo and len(memo) > COST_MEMO_MAX:
            raise HTTPException(400, COST_MEMO_BAD)
        if kind in seen:
            raise HTTPException(400, COST_DUP)
        seen.add(kind)
        out.append({"id": rid, "kind": kind, "amount": amount, "memo": memo})
    return out


def _apply_costs(db: Session, log: AsCaseLog, cleaned: list, existing: list, user: AppUser) -> None:
    """그 기록의 내 비용 줄을 cleaned 로 맞춘다 — id 로 맞춰 고치고, 없던 줄은 새로, 보내지 않은 줄은 지운다.
    금액 · 항목 · 메모가 그대로인 줄은 손대지 않아 사무실이 고친 이름이 남는다. 날짜는 늘 기록 날짜를 따른다."""
    keep = {x["id"] for x in cleaned if x["id"] is not None}
    for r in existing:
        if r.id not in keep:
            db.delete(r)
    by_id = {r.id: r for r in existing}
    for x in cleaned:
        if x["id"] is None:
            db.add(AsCaseCost(case_id=log.case_id, log_id=log.id, cost_date=log.log_date, kind=x["kind"],
                              amount=x["amount"], memo=x["memo"], source="field", created_by_user_id=user.id,
                              created_by_name=_name(user)))
            continue
        r = by_id[x["id"]]
        if (r.kind, r.amount, r.memo) != (x["kind"], x["amount"], x["memo"]):
            r.kind, r.amount, r.memo = x["kind"], x["amount"], x["memo"]
            r.updated_by_name = _name(user)
        if r.cost_date != log.log_date:
            r.cost_date = log.log_date


def _log_out(db: Session, log: AsCaseLog, me: AppUser) -> dict:
    """기록 추가 · 고치기 응답 — 그 기록의 비용 줄을 같이."""
    d = _log_dict(log, code_names(db, LOG_KIND_GROUP), me)
    names = code_names(db, COST_GROUP)
    rows = (db.query(AsCaseCost).filter(AsCaseCost.case_id == log.case_id, AsCaseCost.log_id == log.id)
            .order_by(AsCaseCost.id).all())
    mine = {log.id} if _is_mine_log(log, me) else set()
    d["costs"] = [_cost_dict(r, names, mine, me) for r in rows]
    return d


def _utc_naive(dt):
    """시각 비교용 — PG(시간대 있음) · SQLite(없음, UTC) 를 같은 모양으로."""
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt


def _after_done(p: AsCasePhoto, c: AsCase) -> bool:
    """작업 완료 보고 뒤에 올린 사진인가(261208 — 완료 뒤에도 더 올릴 수 있다)."""
    done, at = _utc_naive(c.field_done_at), _utc_naive(p.created_at)
    return bool(done and at and at > done)


def _detail(db: Session, c: AsCase, me: AppUser) -> dict:
    db.refresh(c)   # Core UPDATE 로 바꾼 field_* 를 다시 읽는다
    kinds = code_names(db, LOG_KIND_GROUP)
    d = _row(c)
    d.update({f: getattr(c, f) for f in (
        "site_address", "site_address_detail", "site_phone", "reporter_name", "reporter_phone",
        "item_name", "part_no", "qty", "symptom", "field_done_by_name", "product_group")})
    d["product_group_name"] = (code_names(db, PRODUCT_GROUP).get(c.product_group, c.product_group)
                               if c.product_group else None)
    logs = (db.query(AsCaseLog).filter(AsCaseLog.case_id == c.id)
            .order_by(AsCaseLog.log_date, AsCaseLog.id).all())
    photos = db.query(AsCasePhoto).filter(AsCasePhoto.case_id == c.id).order_by(AsCasePhoto.id).all()
    d["logs"] = [_log_dict(l, kinds, me) for l in logs]
    d["photos"] = [{"id": p.id, "uploaded_by": p.uploaded_by, "content_type": p.content_type,
                    "uploaded_by_name": p.uploaded_by_name, "mine": _is_mine_photo(p, me),
                    "log_id": p.log_id, "created_at": p.created_at, "after_done": _after_done(p, c)} for p in photos]
    my_logs = {l.id for l in logs if _is_mine_log(l, me)}
    cost_names = code_names(db, COST_GROUP)
    costs = (db.query(AsCaseCost).filter(AsCaseCost.case_id == c.id)
             .order_by(AsCaseCost.cost_date, AsCaseCost.id).all())
    d["costs"] = [_cost_dict(r, cost_names, my_logs, me) for r in costs]
    d["cost_total"] = sum(r.amount or 0 for r in costs)
    return d


# ---- 입력 검증 ----

def _clean_content(v) -> str:
    if not isinstance(v, str) or not v.strip():
        raise HTTPException(400, "내용을 입력해 주세요")
    s = v.strip()
    if len(s) > CONTENT_MAX:
        raise HTTPException(400, f"내용은 {CONTENT_MAX:,}자까지 입력할 수 있습니다")
    return s


def _clean_kind(v) -> str:
    if v in (None, ""):
        return FIELD_LOG_KINDS[0]
    if not isinstance(v, str) or v not in FIELD_LOG_KINDS:
        raise HTTPException(400, "기록 종류를 확인해 주세요")
    return v


def _clean_date(v) -> str:
    if v in (None, ""):
        return today_kst().isoformat()
    try:
        if not isinstance(v, str) or len(v) != 10:
            raise ValueError
        return date.fromisoformat(v).isoformat()
    except ValueError:
        raise HTTPException(400, "날짜를 YYYY-MM-DD 형식으로 입력해 주세요")


def _body(payload) -> dict:
    if payload is None:
        return {}
    if not isinstance(payload, dict):
        raise HTTPException(400, "입력값 형식이 올바르지 않습니다")
    return payload


# ---- 로그인 (NAS SSO) ----

def _front(**fragment) -> RedirectResponse:
    """화면으로 돌려보낸다. 토큰 · 오류는 # 뒤(fragment)에 — 서버 로그 · Referer 에 남지 않게(CRM _frontend_redirect 와 같은 방식)."""
    res = RedirectResponse("/#" + urlencode(fragment, quote_via=quote), status_code=302)
    res.delete_cookie(STATE_COOKIE, path=STATE_COOKIE_PATH)
    return res


@router.get("/oidc/login")
async def oidc_login(request: Request):
    if not cs_enabled():
        return _front(error=NOT_READY_MSG)
    try:
        meta = await oidc_metadata()
    except HTTPException as e:
        return _front(error=str(e.detail))
    state = secrets.token_urlsafe(24)
    params = {
        "client_id": OIDC_CLIENT_ID,
        "redirect_uri": OIDC_REDIRECT_URI,
        "response_type": "code",
        "scope": "openid profile email",
        "state": state,
    }
    res = RedirectResponse(meta["authorization_endpoint"] + "?" + urlencode(params), status_code=302)
    # https 로 돌아오는 주소면 secure (IIS 뒤에서는 요청이 http 로 보일 수 있어 돌아올 주소도 본다)
    secure = request.url.scheme == "https" or OIDC_REDIRECT_URI.lower().startswith("https://")
    res.set_cookie(STATE_COOKIE, state, httponly=True, samesite="lax", max_age=600, path=STATE_COOKIE_PATH,
                   secure=secure)
    return res


@router.get("/oidc/callback")
async def oidc_callback(request: Request, code: str = "", state: str = "", db: Session = Depends(get_db)):
    expected = request.cookies.get(STATE_COOKIE) or ""
    if not (state and expected and hmac.compare_digest(state.encode(), expected.encode())):
        return _front(error=STATE_BAD_MSG)
    if not cs_enabled():
        return _front(error=NOT_READY_MSG)
    try:
        claims = await exchange_code(code)
        user = cs_user_for_username(db, username_from_claims(claims))
    except HTTPException as e:
        return _front(error=str(e.detail))
    return _front(token=create_cs_token(user))


# ---- 나 · 선택 목록 ----

@router.get("/me")
def me(user: AppUser = Depends(get_cs_user)):
    return {"id": user.id, "display_name": user.display_name}


@router.get("/options")
def options(db: Session = Depends(get_db), user: AppUser = Depends(get_cs_user)):
    phrases = (db.query(CommonCode.display_name).join(CommonCodeGroup, CommonCodeGroup.id == CommonCode.group_id)
               .filter(CommonCodeGroup.group_code == PHRASE_GROUP, CommonCode.use_yn == "Y")
               .order_by(CommonCode.sort_order, CommonCode.id).all())
    names = code_names(db, LOG_KIND_GROUP)
    return {"phrases": [p for (p,) in phrases],
            "kinds": [{"code": k, "name": names.get(k, k)} for k in FIELD_LOG_KINDS],
            "cost_kinds": _active_cost_kinds(db)}


# ---- 건 ----

@router.get("/cases")
def list_cases(q: str = "", db: Session = Depends(get_db), user: AppUser = Depends(get_cs_user)):
    qry = (visible_cases(db).outerjoin(Company, Company.id == AsCase.company_id)
           .options(contains_eager(AsCase.company)))   # 줄마다 회사를 따로 읽지 않게
    q = (q or "").strip()
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        qry = qry.filter(or_(Company.name.ilike(like, escape="\\"), AsCase.site_name.ilike(like, escape="\\"),
                             AsCase.as_no.ilike(like, escape="\\")))
    rows = qry.order_by(AsCase.received_date.desc(), AsCase.id.desc()).limit(LIST_MAX).all()
    return {"rows": [_row(c) for c in rows]}


@router.get("/cases/{case_id}")
def get_case(case_id: int, db: Session = Depends(get_db), user: AppUser = Depends(get_cs_user)):
    return _detail(db, _get_case(db, case_id), user)


# ---- 현장 기록 ----

@router.post("/cases/{case_id}/logs", status_code=201)
def add_log(case_id: int, payload: Any = Body(None), db: Session = Depends(get_db),
            user: AppUser = Depends(get_cs_user)):
    c = _get_case(db, case_id)
    payload = _body(payload)
    costs = _clean_costs(db, payload.get("costs"), []) if payload.get("costs") is not None else []
    content = payload.get("content")
    if costs and (content is None or (isinstance(content, str) and not content.strip())):
        content = COST_DEFAULT_CONTENT   # 글 없이 비용만 — 비용을 보고 단위로 묶기 위해 기록 하나를 만든다
    log = AsCaseLog(case_id=c.id, source="field", created_by_user_id=user.id, created_by_name=_name(user),
                    content=_clean_content(content), kind=_clean_kind(payload.get("kind")),
                    log_date=_clean_date(payload.get("log_date")))
    db.add(log)
    db.flush()
    _apply_costs(db, log, costs, [], user)
    touch_report(db, c.id)
    db.commit()
    return _log_out(db, log, user)


@router.put("/cases/{case_id}/logs/{log_id}")
def edit_log(case_id: int, log_id: int, payload: Any = Body(None), db: Session = Depends(get_db),
             user: AppUser = Depends(get_cs_user)):
    c = _get_case(db, case_id)
    log = db.get(AsCaseLog, log_id)
    if not log or log.case_id != c.id:
        raise HTTPException(404, LOG_NOT_FOUND)
    if not _is_mine_log(log, user):
        raise HTTPException(403, NOT_MY_LOG)
    payload = _body(payload)
    content = _clean_content(payload.get("content"))
    kind = _clean_kind(payload.get("kind")) if "kind" in payload else log.kind
    log_date = _clean_date(payload.get("log_date")) if "log_date" in payload else log.log_date
    # 비용은 'costs' 키가 있을 때만 바꾼다. 검사를 먼저 끝내고 나서 고친다(실패하면 아무것도 안 바뀜)
    existing = _my_log_costs(db, log, user)
    costs = _clean_costs(db, payload.get("costs"), existing) if "costs" in payload else None
    log.content, log.kind, log.log_date = content, kind, log_date
    log.updated_by_name = _name(user)
    if costs is not None:
        _apply_costs(db, log, costs, existing, user)
    else:
        for r in existing:   # 비용은 그대로 — 날짜만 기록을 따라간다
            if r.cost_date != log.log_date:
                r.cost_date = log.log_date
    db.flush()
    touch_report(db, c.id)
    db.commit()
    db.refresh(log)
    return _log_out(db, log, user)


# ---- 사진 · 영상 ----

def _photo_log_id(db: Session, c: AsCase, raw: Optional[str], user: AppUser) -> Optional[int]:
    """사진을 묶을 기록 — 이 건의 내 현장 기록만. 비었으면 묶지 않는다."""
    if raw in (None, ""):
        return None
    try:
        lid = int(raw)
    except (TypeError, ValueError):
        raise HTTPException(400, LOG_NOT_MINE_FOR_PHOTO)
    log = db.get(AsCaseLog, lid)
    if not log or log.case_id != c.id or not _is_mine_log(log, user):
        raise HTTPException(400, LOG_NOT_MINE_FOR_PHOTO)
    return lid


@router.post("/cases/{case_id}/photos")
def upload_photo(case_id: int, file: UploadFile = File(...), trim_start: Optional[str] = Form(None),
                 trim_end: Optional[str] = Form(None), log_id: Optional[str] = Form(None),
                 taken_at: Optional[str] = Form(None), taken_src: Optional[str] = Form(None),
                 db: Session = Depends(get_db), user: AppUser = Depends(get_cs_user)):
    # trim_start · trim_end: 1분이 넘는 영상에서 고른 구간(초). 있으면 그 구간(최대 1분)만 남긴다
    trim = as_video.parse_trim(trim_start, trim_end)
    c = _get_case(db, case_id)
    # 261208: 작업 완료 보고 뒤에도 올린다 — 화면에 '완료 뒤 추가'로 보이고, 사무실에는 새 현장 보고로 알린다
    link = _photo_log_id(db, c, log_id, user)   # 파일을 받기 전에 본다
    try:
        # log_id · created_at 은 INSERT 에 같이 넣는다 — CS DB 계정은 as_case_photo 에 UPDATE 권한이 없다 (261209 운영 500)
        # created_at: 완료 시각과 같은 시계로(DB 기본값은 SQLite 에서 초 단위)
        p = as_video.receive_upload(db, c, file, trim, "field", _name(user), user.id,
                                    log_id=link, created_at=datetime.now(timezone.utc),
                                    taken_at=(t := parse_taken(taken_at)), taken_src=parse_src(taken_src, t))   # 찍은 시각(EXIF) — 영상은 쓰지 않는다
        touch_report(db, c.id)
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return {"id": p.id, "orig_name": p.orig_name, "kind": "video" if as_video.is_video(p.content_type) else "photo",
            "log_id": p.log_id}


@router.delete("/cases/{case_id}/photos/{pid}")
def delete_photo(case_id: int, pid: int, db: Session = Depends(get_db), user: AppUser = Depends(get_cs_user)):
    c = _get_case(db, case_id)
    p = db.get(AsCasePhoto, pid)
    if not p or p.case_id != c.id:
        raise HTTPException(404, PHOTO_NOT_FOUND)
    if not _is_mine_photo(p, user):
        raise HTTPException(403, NOT_MY_PHOTO)
    if c.field_done_at is not None and not _after_done(p, c):
        raise HTTPException(409, DONE_NO_DELETE)
    as_photo.trash_photo(p)
    db.delete(p)
    db.commit()
    return {"ok": True}


@router.get("/photos/{pid}")
def get_photo(pid: int, db: Session = Depends(get_db), user: AppUser = Depends(get_cs_user)):
    """보이는 건의 사진 · 영상(고객 · 직원 · 현장 모두)."""
    p = db.get(AsCasePhoto, pid)
    if not p or not visible_cases(db).filter(AsCase.id == p.case_id).first():
        raise HTTPException(404, PHOTO_NOT_FOUND)
    path = as_photo.photo_path(p)
    if not path.is_file():
        raise HTTPException(404, PHOTO_NOT_FOUND)
    # 올린 사람이 정한 파일명은 머리글 · 경로에 쓰지 않는다
    return FileResponse(path, media_type=p.content_type, headers={"X-Content-Type-Options": "nosniff"})


# ---- 작업 완료 보고 ----

@router.post("/cases/{case_id}/done")
def report_done(case_id: int, payload: Any = Body(None), db: Session = Depends(get_db),
                user: AppUser = Depends(get_cs_user)):
    c = _get_case(db, case_id)
    note = _body(payload).get("note")
    if note is not None and not isinstance(note, str):
        raise HTTPException(400, "입력값 형식이 올바르지 않습니다")
    note = (note or "").strip()
    content = DONE_LOG_TEXT + ("\n" + note if note else "")
    if len(content) > CONTENT_MAX:
        raise HTTPException(400, f"내용은 {CONTENT_MAX:,}자까지 입력할 수 있습니다")
    if not mark_done(db, c.id, _name(user)):   # 이미 보고됨(동시에 두 번 눌러도 한 번만)
        db.rollback()
        raise HTTPException(409, DONE_ALREADY)
    db.add(AsCaseLog(case_id=c.id, source="field", kind="MEMO", content=content, log_date=today_kst().isoformat(),
                     created_by_user_id=user.id, created_by_name=_name(user)))
    db.commit()
    return _detail(db, c, user)
