"""CS 현장 사이트 앱 (외근 직원용).

이 주소로 닿는 것은 /api/cs/ 와 화면 파일(frontend-cs/)뿐이다. 문서 주소(/docs 등)는 끈다.
고객 입구(app.main)와 같은 방식 — 보안 머리말 · 나머지 /api 는 404 · 시작 때 DB 를 건드리지 않는다(표 구조의 주인은 crm-rma).
실행: uvicorn app.cs_main:app --host 127.0.0.1 --port <포트>   (고객 사이트와 다른 포트 · 다른 DB 계정: deploy/db-account-cs.sql)
"""
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import AS_UPLOAD_DIR, CS_APP_TITLE, CS_FRONTEND_DIR, FFMPEG_PATH
from .routers import cs
from .services.cs_auth import cs_enabled

log = logging.getLogger("aspcs")

SECURITY_HEADERS = {"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if not cs_enabled():
        log.warning("SECRET_KEY 가 설정되지 않아 CS 현장 사이트를 막았습니다. backend/.env 에 SECRET_KEY 를 넣으면 열립니다.")
    upload_dir = Path(AS_UPLOAD_DIR)
    if upload_dir.exists() and not os.access(upload_dir, os.W_OK):
        log.warning("사진 폴더에 쓸 수 없습니다: %s", upload_dir)
    elif not upload_dir.exists():
        log.info("사진 폴더가 아직 없습니다(첫 사진을 올릴 때 만든다): %s", upload_dir)
    if FFMPEG_PATH:
        log.info("영상 자르기 프로그램: %s", FFMPEG_PATH)
    else:
        log.warning("ffmpeg 를 찾지 못했습니다 — 긴 현장 영상도 자르지 않고 원본 그대로 저장됩니다(backend/.env 의 FFMPEG_PATH)")
    yield


def create_cs_app(frontend_dir: Optional[Path] = CS_FRONTEND_DIR) -> FastAPI:
    app = FastAPI(title=CS_APP_TITLE, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response

    app.include_router(cs.router)

    # 이 주소로는 /api/cs/ 만 연다(고객 /api/portal/ 은 여기 없다). 그 밖의 /api/... 는 화면 파일이 대신 나가지 않게 404 로 끝낸다
    @app.api_route("/api", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    async def no_other_api(rest: str = ""):
        return JSONResponse({"detail": "Not Found"}, status_code=404)

    # 화면 파일 (맨 마지막 — API 보다 뒤)
    if frontend_dir is not None and Path(frontend_dir).is_dir():
        app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")
    else:
        log.warning("화면 파일 폴더가 없습니다: %s", frontend_dir)
    return app


app = create_cs_app()
