"""CS 현장 사이트 앱 검증: 이 주소로 닿는 것은 /api/cs/ 와 화면 파일뿐이고, 고객 입구와 서로 넘나들 수 없다."""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.pool import StaticPool

from app import cs_main
from app.cs_main import create_cs_app
from app.main import create_app
from app.services import cs_auth

MARK = "<h1>cs</h1>"


class CsAppTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "index.html").write_text(f"<html>{MARK}</html>", encoding="utf-8")
        self.client = TestClient(create_cs_app(frontend_dir=self.tmp))
        self.customer = TestClient(create_app(frontend_dir=self.tmp))

    def test_title_and_default_frontend_dir(self):
        from app.config import BASE_DIR, CS_APP_TITLE, CS_FRONTEND_DIR
        self.assertEqual(CS_APP_TITLE, "KJC CS 현장 사이트")
        self.assertEqual(CS_FRONTEND_DIR, BASE_DIR.parent / "frontend-cs")
        self.assertEqual(cs_main.app.title, CS_APP_TITLE)

    def test_docs_are_closed(self):
        for path in ("/docs", "/redoc", "/openapi.json"):
            self.assertEqual(self.client.get(path).status_code, 404, path)

    # 사이트 넘나들기: 각 입구에서 다른 쪽 경로는 404 (JSON, 화면 파일이 대신 나가지 않는다)
    def test_cs_entrance_has_no_portal_api(self):
        for path in ("/api/portal/login", "/api/portal/health", "/api/portal/cases", "/api/as/cases", "/api/", "/api"):
            for method in ("get", "post", "put", "delete"):
                r = getattr(self.client, method)(path)
                self.assertEqual(r.status_code, 404, f"{method} {path}")
                self.assertNotIn(MARK, r.text)
                self.assertEqual(r.headers["content-type"], "application/json", path)

    def test_customer_entrance_has_no_cs_api(self):
        for path in ("/api/cs/me", "/api/cs/cases", "/api/cs/oidc/login"):
            for method in ("get", "post"):
                r = getattr(self.customer, method)(path)
                self.assertEqual(r.status_code, 404, f"{method} {path}")
                self.assertEqual(r.headers["content-type"], "application/json", path)

    def test_cs_api_is_open_and_needs_login(self):
        r = self.client.get("/api/cs/me")
        self.assertEqual(r.status_code, 401)

    def test_security_headers_on_every_response(self):
        for path in ("/", "/api/cs/me", "/api/portal/health", "/nope", "/docs"):
            h = self.client.get(path).headers
            self.assertEqual((h.get("x-content-type-options"), h.get("x-frame-options")), ("nosniff", "DENY"), path)

    def test_default_secret_on_server_db_blocks_cs_api(self):
        with patch.object(cs_auth, "SECRET_KEY_IS_DEFAULT", True), patch.object(cs_auth, "IS_SQLITE", False):
            r = self.client.get("/api/cs/me")
        self.assertEqual(r.status_code, 503)

    def test_root_serves_frontend_and_unknown_page_is_404(self):
        r = self.client.get("/")
        self.assertEqual((r.status_code, MARK in r.text), (200, True))
        self.assertEqual(self.client.get("/nope.html").status_code, 404)
        self.assertEqual(self.client.get("/../backend/.env").status_code, 404)

    def test_frontend_dir_missing_still_starts(self):
        client = TestClient(create_cs_app(frontend_dir=self.tmp / "nope"))
        self.assertEqual(client.get("/api/cs/me").status_code, 401)
        self.assertEqual(client.get("/").status_code, 404)

    def test_startup_creates_no_tables(self):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        with patch.object(cs_main, "engine", engine, create=True):
            with TestClient(create_cs_app(frontend_dir=self.tmp)) as client:
                self.assertEqual(client.get("/api/cs/me").status_code, 401)
        self.assertEqual(inspect(engine).get_table_names(), [])


if __name__ == "__main__":
    unittest.main()
