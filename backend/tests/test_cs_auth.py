"""CS 외근 사이트 로그인(NAS SSO) · 토큰 검증: 메모리 SQLite, 실제 네트워크 · 운영 DB 접근 없음."""
import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from jose import jwt
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import parse_tls_verify
from app.database import Base
from app.models import AppUser, AsPortalAccount
from app.services import cs_auth, portal_auth
from app.services.cs_auth import (
    CS_DENIED_MSG, create_cs_token, cs_enabled, cs_user_for_username, exchange_code, get_cs_user,
    oidc_metadata, username_from_claims,
)
from app.services.portal_auth import create_portal_token, get_portal_account, hash_password


def cred(token):
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


def raw_token(payload):
    data = {"exp": datetime.now(timezone.utc) + timedelta(hours=1), **payload}
    return jwt.encode(data, cs_auth.SECRET_KEY, algorithm="HS256")


class CsAuthTest(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        self.db = sessionmaker(bind=engine)()

    def tearDown(self):
        self.db.close()

    def make_user(self, username="kim", **kw):
        vals = {"display_name": "김기사", "use_yn": "Y", "deleted_yn": "N", "cs_field_yn": "Y", **kw}
        u = AppUser(username=username, **vals)
        self.db.add(u)
        self.db.commit()
        return u

    def status_of(self, fn, *a, **kw):
        with self.assertRaises(HTTPException) as cm:
            fn(*a, **kw)
        return cm.exception.status_code, cm.exception.detail

    # ── 토큰 ──
    def test_token_round_trip(self):
        u = self.make_user()
        token = create_cs_token(u)
        payload = jwt.get_unverified_claims(token)
        self.assertEqual(payload["aud"], "cs")
        self.assertEqual(payload["sub"], str(u.id))
        self.assertLessEqual(abs(payload["iat"] - datetime.now(timezone.utc).timestamp()), 5)
        days = (datetime.fromtimestamp(payload["exp"], timezone.utc) - datetime.now(timezone.utc)).days
        self.assertIn(days, (29, 30))
        self.assertEqual(get_cs_user(cred(token), self.db).id, u.id)

    def test_customer_token_rejected(self):
        acc = AsPortalAccount(company_id=1, login_id="maejang", hashed_password=hash_password("Passw0rd!x"))
        self.db.add(acc)
        self.db.commit()
        self.make_user()   # id 1 — 고객 계정 id 와 같아도 넘어가면 안 된다
        self.assertEqual(self.status_of(get_cs_user, cred(create_portal_token(acc)), self.db),
                         (401, CS_DENIED_MSG))

    def test_cs_token_rejected_by_customer_entrance(self):
        u = self.make_user()
        acc = AsPortalAccount(company_id=1, login_id="maejang", hashed_password=hash_password("Passw0rd!x"))
        self.db.add(acc)
        self.db.commit()
        code, _ = self.status_of(get_portal_account, cred(create_cs_token(u)), self.db)
        self.assertEqual(code, 401)

    def test_bad_tokens_rejected(self):
        u = self.make_user()
        bad = [
            None,
            cred("garbage"),
            cred(raw_token({"sub": str(u.id)})),                       # aud 없음
            cred(raw_token({"sub": str(u.id), "aud": "portal"})),      # 다른 aud
            cred(raw_token({"sub": "x", "aud": "cs"})),
            cred(jwt.encode({"sub": str(u.id), "aud": "cs",
                             "exp": datetime.now(timezone.utc) + timedelta(hours=1)}, "other-key", algorithm="HS256")),
            cred(raw_token({"sub": str(u.id), "aud": "cs",
                            "exp": datetime.now(timezone.utc) - timedelta(seconds=5)})),
            cred(raw_token({"sub": "999", "aud": "cs"})),
        ]
        for c in bad:
            self.assertEqual(self.status_of(get_cs_user, c, self.db), (401, CS_DENIED_MSG), c)

    def test_flags_checked_on_every_request(self):
        for field, value in (("cs_field_yn", "N"), ("use_yn", "N"), ("deleted_yn", "Y")):
            with self.subTest(field=field):
                u = self.make_user(username="u_" + field)
                token = create_cs_token(u)
                self.assertEqual(get_cs_user(cred(token), self.db).id, u.id)
                setattr(u, field, value)   # CRM 에서 끈 것과 같음
                self.db.commit()
                self.assertEqual(self.status_of(get_cs_user, cred(token), self.db), (401, CS_DENIED_MSG))

    def test_disabled_with_default_secret_on_server_db(self):
        u = self.make_user()
        token = create_cs_token(u)
        with patch.object(cs_auth, "SECRET_KEY_IS_DEFAULT", True), patch.object(cs_auth, "IS_SQLITE", False):
            self.assertFalse(cs_enabled())
            self.assertEqual(self.status_of(get_cs_user, cred(token), self.db)[0], 503)
            with self.assertRaises(RuntimeError):
                create_cs_token(u)
        with patch.object(cs_auth, "SECRET_KEY_IS_DEFAULT", False), patch.object(cs_auth, "IS_SQLITE", False):
            self.assertTrue(cs_enabled())

    # ── username → 사용자 ──
    def test_user_for_username(self):
        u = self.make_user()
        self.assertEqual(cs_user_for_username(self.db, "kim").id, u.id)

    def test_user_for_username_rejects_and_never_creates(self):
        self.make_user("off", cs_field_yn="N")
        self.make_user("stop", use_yn="N")
        self.make_user("gone", deleted_yn="Y")
        for name in ("off", "stop", "gone", "nobody", ""):
            self.assertEqual(self.status_of(cs_user_for_username, self.db, name), (403, CS_DENIED_MSG), name)
        self.assertEqual(self.db.query(AppUser).count(), 3)

    def test_username_claim_order(self):
        full = {"username": "a", "preferred_username": "b", "uid": "c", "email": "d@x", "sub": "e"}
        order = ["username", "preferred_username", "uid", "email", "sub"]
        for i, key in enumerate(order):
            claims = {k: full[k] for k in order[i:]}
            self.assertEqual(username_from_claims(claims), full[key])
        self.assertEqual(username_from_claims({"username": "", "uid": "c"}), "c")
        code, _ = self.status_of(username_from_claims, {"name": "홍길동"})
        self.assertEqual(code, 401)


# ── OIDC (httpx 를 가짜로 바꿔서) ──
DISCOVERY = "https://sso.example.test/webman/sso/.well-known/openid-configuration"
INTERNAL = "http://sso-internal.example.test/webman/sso/.well-known/openid-configuration"
META = {
    "issuer": "http://sso-internal.example.test/webman/sso",
    "authorization_endpoint": "http://sso-internal.example.test/webman/sso/SSOOauth.cgi",
    "token_endpoint": "http://sso-internal.example.test/webman/sso/SSOAccessToken.cgi",
    "userinfo_endpoint": "http://sso-internal.example.test/webman/sso/SSOUserInfo.cgi",
}


class OidcTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.userinfo_status = 200
        self.id_claims = {"iss": META["issuer"], "aud": "cs-client", "sub": "e", "email": "kim@x", "name": "김",
                          "exp": int((datetime.now(timezone.utc) + timedelta(minutes=5)).timestamp())}
        self.userinfo = {"sub": "e", "username": "kim"}
        for name, value in (("OIDC_DISCOVERY_URL", DISCOVERY), ("OIDC_INTERNAL_DISCOVERY_URL", INTERNAL),
                            ("OIDC_CLIENT_ID", "cs-client"), ("OIDC_CLIENT_SECRET", "cs-secret"),
                            ("OIDC_REDIRECT_URI", "https://cs.example.test/api/cs/oidc/callback")):
            p = patch.object(cs_auth, name, value)
            p.start()
            self.addCleanup(p.stop)
        def handler(request: httpx.Request):
            self.calls.append(request)
            url = str(request.url)
            if url == INTERNAL:
                return httpx.Response(200, json=dict(META))
            if url == META["token_endpoint"]:
                id_token = jwt.encode(self.id_claims, "idp-key", algorithm="HS256")
                return httpx.Response(200, json={"access_token": "at-1", "id_token": id_token})
            if url == META["userinfo_endpoint"]:
                return httpx.Response(self.userinfo_status, json=self.userinfo)
            return httpx.Response(404)

        p = patch.object(cs_auth.httpx, "AsyncClient", side_effect=lambda *a, **kw: _client_with(handler, *a, **kw))
        p.start()
        self.addCleanup(p.stop)

    def test_metadata_rewrites_public_endpoints(self):
        meta = asyncio.run(oidc_metadata())
        self.assertEqual(meta["authorization_endpoint"], "https://sso.example.test/webman/sso/SSOOauth.cgi")
        self.assertEqual(meta["issuer"], "https://sso.example.test/webman/sso")
        self.assertEqual(meta["token_endpoint"], META["token_endpoint"])   # 서버끼리는 안쪽 주소 그대로

    def test_metadata_needs_config(self):
        with patch.object(cs_auth, "OIDC_CLIENT_SECRET", ""):
            with self.assertRaises(HTTPException) as cm:
                asyncio.run(oidc_metadata())
        self.assertEqual(cm.exception.status_code, 500)
        self.assertEqual(self.calls, [])

    def test_exchange_code_token_then_userinfo(self):
        claims = asyncio.run(exchange_code("abc"))
        self.assertEqual(claims["username"], "kim")       # userinfo 가 id_token 위에 덮인다
        self.assertEqual(claims["email"], "kim@x")
        self.assertEqual(username_from_claims(claims), "kim")
        token_req = self.calls[1]
        self.assertEqual(token_req.method, "POST")
        body = dict(httpx.QueryParams(token_req.content.decode()))
        self.assertEqual(body, {
            "grant_type": "authorization_code", "code": "abc",
            "redirect_uri": "https://cs.example.test/api/cs/oidc/callback",
            "client_id": "cs-client", "client_secret": "cs-secret",
        })
        self.assertEqual(self.calls[2].headers["Authorization"], "Bearer at-1")

    def test_exchange_code_userinfo_failure_keeps_id_token_claims(self):
        self.userinfo_status = 500
        claims = asyncio.run(exchange_code("abc"))
        self.assertEqual(username_from_claims(claims), "kim@x")

    def test_exchange_code_token_error(self):
        # 토큰 주소가 4xx (코드 만료 등) → 401, 사용자 정보는 묻지 않는다
        async def bad_meta():
            return dict(META, token_endpoint="http://sso-internal.example.test/nowhere")
        with patch.object(cs_auth, "oidc_metadata", bad_meta):
            with self.assertRaises(HTTPException) as cm:
                asyncio.run(exchange_code("abc"))
        self.assertEqual(cm.exception.status_code, 401)
        self.assertFalse(any(str(c.url) == META["userinfo_endpoint"] for c in self.calls))

    def bad_response(self):
        with self.assertRaises(HTTPException) as cm:
            asyncio.run(exchange_code("abc"))
        return cm.exception.status_code, cm.exception.detail

    def test_id_token_public_issuer_and_aud_list_accepted(self):
        self.id_claims.update(iss="https://sso.example.test/webman/sso", aud=["other", "cs-client"])
        self.assertEqual(username_from_claims(asyncio.run(exchange_code("abc"))), "kim")

    def test_id_token_iss_mismatch(self):
        self.id_claims["iss"] = "https://evil.example.test/webman/sso"
        self.assertEqual(self.bad_response(), (401, cs_auth.SSO_BAD_RESPONSE_MSG))

    def test_id_token_aud_mismatch(self):
        self.id_claims["aud"] = "crm-client"
        self.assertEqual(self.bad_response(), (401, cs_auth.SSO_BAD_RESPONSE_MSG))

    def test_id_token_expired_or_missing_exp(self):
        self.id_claims["exp"] = int((datetime.now(timezone.utc) - timedelta(seconds=5)).timestamp())
        self.assertEqual(self.bad_response(), (401, cs_auth.SSO_BAD_RESPONSE_MSG))
        del self.id_claims["exp"]
        self.assertEqual(self.bad_response(), (401, cs_auth.SSO_BAD_RESPONSE_MSG))

    def test_userinfo_sub_mismatch(self):
        self.userinfo = {"sub": "someone-else", "username": "boss"}
        self.assertEqual(self.bad_response(), (401, cs_auth.SSO_BAD_RESPONSE_MSG))
        self.userinfo = {"username": "boss"}   # sub 없음도 거절
        self.assertEqual(self.bad_response(), (401, cs_auth.SSO_BAD_RESPONSE_MSG))

    def test_tls_verify_used_for_every_call(self):
        seen = []
        real = cs_auth.httpx.AsyncClient.side_effect
        with patch.object(cs_auth, "OIDC_TLS_VERIFY", "C:/certs/nas-ca.pem"),                 patch.object(cs_auth.httpx, "AsyncClient",
                             side_effect=lambda *a, **kw: (seen.append(kw.get("verify")), real(*a, **kw))[1]):
            asyncio.run(exchange_code("abc"))
        self.assertEqual(seen, ["C:/certs/nas-ca.pem", "C:/certs/nas-ca.pem"])

    def test_unreachable_sso_server(self):
        def boom(request):
            raise httpx.ConnectError("down")
        with patch.object(cs_auth.httpx, "AsyncClient", side_effect=lambda *a, **kw: _client_with(boom, *a, **kw)):
            with self.assertRaises(HTTPException) as cm:
                asyncio.run(oidc_metadata())
        self.assertEqual(cm.exception.status_code, 502)


class TlsVerifySettingTest(unittest.TestCase):
    def test_parse(self):
        for raw in (None, "", " 1 ", "true", "TRUE"):
            self.assertIs(parse_tls_verify(raw), True, raw)
        for raw in ("0", "false", "False"):
            self.assertIs(parse_tls_verify(raw), False, raw)
        self.assertEqual(parse_tls_verify(" C:/certs/nas-ca.pem "), "C:/certs/nas-ca.pem")


_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _client_with(handler, *a, **kw):
    kw["transport"] = httpx.MockTransport(handler)
    return _REAL_ASYNC_CLIENT(*a, **kw)


if __name__ == "__main__":
    unittest.main()
