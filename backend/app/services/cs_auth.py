"""CS 외근 사이트 로그인 — NAS SSO(OIDC) 로 들어온 직원에게 CS 전용 토큰을 준다.

비밀번호는 받지 않는다(잠금 · 2단계 인증은 NAS 가 한다). OIDC 흐름은 crm-rma routers/auth.py 의
_oidc_metadata · oidc_callback 과 같은 순서. CRM 과 달리 app_user 에 없는 아이디는 새로 만들지 않고 거절한다.
토큰은 aud="cs" 로 고객 토큰(typ="portal")과 섞이지 않게 하고, 요청마다 cs_field_yn · use_yn · deleted_yn 을 다시 본다
→ CRM 에서 '외부 CS 접속'을 끄면 다음 요청부터 끊긴다.

SSO 응답을 믿는 근거: SSO 서버와는 TLS 인증서를 확인한 통로로만 주고받고(OIDC_TLS_VERIFY, 기본 확인),
id_token 은 iss(설정 문서의 issuer) · aud(OIDC_CLIENT_ID) · exp 를 확인하며, userinfo 는 sub 가 id_token 과 같을 때만 덮는다.
id_token 서명(JWKS)은 보지 않는다 — 이 서버가 확인된 통로로 토큰 주소에서 직접 받은 것이라서.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

import logging

import httpx
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from ..config import (
    CS_TOKEN_DAYS, IS_SQLITE, OIDC_CLIENT_ID, OIDC_CLIENT_SECRET, OIDC_DISCOVERY_URL, OIDC_INTERNAL_DISCOVERY_URL,
    OIDC_REDIRECT_URI, OIDC_TLS_VERIFY, SECRET_KEY, SECRET_KEY_IS_DEFAULT,
)
from ..database import get_db
from ..models import AppUser

ALGORITHM = "HS256"
AUDIENCE = "cs"

CS_DENIED_MSG = "외부 CS 접속이 허용되지 않은 계정입니다"
NOT_READY_MSG = "서비스 준비 중입니다. 담당자에게 문의해 주세요"
SSO_CONFIG_MSG = "OIDC 설정이 필요합니다"
SSO_UNREACHABLE_MSG = "SSO 서버에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요"
SSO_FAIL_MSG = "SSO 인증에 실패했습니다. 다시 로그인해 주세요"
SSO_NO_USER_MSG = "SSO 사용자 정보를 확인할 수 없습니다"
SSO_BAD_RESPONSE_MSG = "SSO 응답을 확인하지 못했습니다"

log = logging.getLogger(__name__)

cs_bearer = HTTPBearer(auto_error=False)


def cs_enabled() -> bool:
    """운영 DB 인데 SECRET_KEY 가 기본값이면 토큰 위조가 가능하므로 CS 입구를 막는다(portal_enabled 와 같은 방식)."""
    return not (SECRET_KEY_IS_DEFAULT and not IS_SQLITE)


def _require_enabled() -> None:
    if not cs_enabled():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, NOT_READY_MSG)


def _allowed(user: Optional[AppUser]) -> bool:
    return (user is not None and user.cs_field_yn == "Y" and user.use_yn == "Y"
            and user.deleted_yn != "Y")


def create_cs_token(user: AppUser) -> str:
    if not cs_enabled():
        raise RuntimeError("SECRET_KEY 가 기본값이라 CS 토큰을 만들 수 없습니다")
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user.id),
        "aud": AUDIENCE,
        "iat": now,
        "exp": now + timedelta(days=CS_TOKEN_DAYS),
    }
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def get_cs_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(cs_bearer),
    db: Session = Depends(get_db),
) -> AppUser:
    def deny():
        return HTTPException(status.HTTP_401_UNAUTHORIZED, CS_DENIED_MSG, headers={"WWW-Authenticate": "Bearer"})

    _require_enabled()
    if not credentials:
        raise deny()
    try:
        payload = jwt.decode(credentials.credentials, SECRET_KEY, algorithms=[ALGORITHM], audience=AUDIENCE)
        # jose 는 aud 가 아예 없는 토큰(고객 토큰)을 audience 검사에서 통과시킨다 → 직접 확인
        if payload.get("aud") != AUDIENCE:
            raise deny()
        user_id = int(payload.get("sub"))
    except HTTPException:
        raise
    except (JWTError, ValueError, TypeError):
        raise deny()
    user = db.get(AppUser, user_id)
    if not _allowed(user):
        raise deny()
    return user


def cs_user_for_username(db: Session, username: str) -> AppUser:
    """SSO 로 돌아온 아이디의 직원. 없거나 허용되지 않았으면 403 — 새로 만들지 않는다."""
    user = db.query(AppUser).filter_by(username=username).first() if username else None
    if not _allowed(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, CS_DENIED_MSG)
    return user


def username_from_claims(claims: dict) -> str:
    """CRM _sync_oidc_user 와 같은 키 순서."""
    username = (
        claims.get("username")
        or claims.get("preferred_username")
        or claims.get("uid")
        or claims.get("email")
        or claims.get("sub")
    )
    if not username:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, SSO_NO_USER_MSG)
    return str(username)


async def oidc_metadata() -> dict:
    """SSO 서버 설정 읽기. 서버끼리는 안쪽 주소로 읽고, 폰이 여는 주소(authorization 등)만 바깥 주소로 바꾼다."""
    if not (OIDC_CLIENT_ID and OIDC_CLIENT_SECRET and OIDC_REDIRECT_URI and OIDC_INTERNAL_DISCOVERY_URL):
        raise HTTPException(500, SSO_CONFIG_MSG)
    try:
        async with _sso_client() as client:
            r = await client.get(OIDC_INTERNAL_DISCOVERY_URL)
            r.raise_for_status()
            meta = r.json()
        meta["_served_issuer"] = meta.get("issuer")   # 바깥 주소로 바꾸기 전 값 (id_token iss 비교용)
    except (httpx.HTTPError, ValueError):
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, SSO_UNREACHABLE_MSG)
    public_base = OIDC_DISCOVERY_URL.rsplit("/.well-known/openid-configuration", 1)[0] if OIDC_DISCOVERY_URL else ""
    internal_base = OIDC_INTERNAL_DISCOVERY_URL.rsplit("/.well-known/openid-configuration", 1)[0]
    if public_base and public_base != internal_base:
        for key in ["authorization_endpoint", "end_session_endpoint", "issuer"]:
            if isinstance(meta.get(key), str):
                meta[key] = meta[key].replace(internal_base, public_base, 1)
    return meta


def _sso_client() -> httpx.AsyncClient:
    if OIDC_TLS_VERIFY is False:
        log.warning("OIDC_TLS_VERIFY=0 — SSO 서버 TLS 인증서를 확인하지 않습니다")
    return httpx.AsyncClient(verify=OIDC_TLS_VERIFY, timeout=8)


def _check_id_token(claims: dict, meta: dict) -> None:
    """id_token 의 iss · aud · exp 확인. 안 맞으면 401."""
    issuers = {meta.get("issuer"), meta.get("_served_issuer")} - {None, ""}
    aud = claims.get("aud")
    auds = aud if isinstance(aud, list) else [aud]
    try:
        exp_ok = float(claims.get("exp")) > datetime.now(timezone.utc).timestamp()
    except (TypeError, ValueError):
        exp_ok = False
    if not (issuers and claims.get("iss") in issuers and OIDC_CLIENT_ID in auds and exp_ok):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, SSO_BAD_RESPONSE_MSG)


async def exchange_code(code: str) -> dict:
    """인증 코드 → 토큰 → 사용자 정보. id_token 내용 위에 userinfo 를 덮는다(CRM oidc_callback 과 같은 순서).

    id_token 은 꼭 있어야 하고 iss · aud · exp 를 확인한다. userinfo 는 sub 가 같을 때만 덮는다(모듈 설명 참고).
    """
    if not code:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, SSO_FAIL_MSG)
    meta = await oidc_metadata()
    try:
        async with _sso_client() as client:
            token_res = await client.post(
                meta["token_endpoint"],
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": OIDC_REDIRECT_URI,
                    "client_id": OIDC_CLIENT_ID,
                    "client_secret": OIDC_CLIENT_SECRET,
                },
                headers={"Accept": "application/json"},
            )
            token_res.raise_for_status()
            token_data = token_res.json()

            if not token_data.get("id_token"):
                raise HTTPException(status.HTTP_401_UNAUTHORIZED, SSO_BAD_RESPONSE_MSG)
            claims = dict(jwt.get_unverified_claims(token_data["id_token"]))
            _check_id_token(claims, meta)
            if token_data.get("access_token") and meta.get("userinfo_endpoint"):
                user_res = await client.get(
                    meta["userinfo_endpoint"],
                    headers={"Authorization": "Bearer " + token_data["access_token"]},
                )
                if user_res.status_code < 400:
                    info = user_res.json()
                    if str(info.get("sub") or "") != str(claims.get("sub") or "") or not claims.get("sub"):
                        raise HTTPException(status.HTTP_401_UNAUTHORIZED, SSO_BAD_RESPONSE_MSG)
                    claims.update(info)
    except HTTPException:
        raise
    except httpx.HTTPStatusError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, SSO_FAIL_MSG)
    except httpx.HTTPError:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, SSO_UNREACHABLE_MSG)
    except (JWTError, ValueError, KeyError, TypeError, AttributeError):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, SSO_FAIL_MSG)
    return claims
