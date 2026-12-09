"""사진 이름 · 찍은 시각 (2026-12-09) — crm-rma backend/app/services/photo_name.py 와 같은 파일(복사본). 고치면 둘 다.

이름 = `{올린 yymmddhhmmss}-{찍은 yymmddhhmmss}-{번호 3자리}.{확장자}` (한국 시간).
찍은 시각을 모르면 올린 시각으로 채우고(사용자 지정), 올린 시각도 없으면 000000000000.
저장 파일 이름(uuid)은 그대로 — 이 이름은 화면 · 내려받기에만 쓴다.
"""
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

KST = timezone(timedelta(hours=9))
NO_STAMP = "000000000000"
_TAKEN_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})$")
_EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif",
        "video/mp4": "mp4", "video/quicktime": "mov", "video/webm": "webm", "video/3gpp": "3gp",
        "video/x-matroska": "mkv", "video/x-msvideo": "avi"}


def parse_taken(raw, now: Optional[datetime] = None) -> Optional[datetime]:
    """브라우저가 EXIF 에서 읽어 보낸 'YYYY-MM-DDTHH:MM:SS'(시간대 없음 = 한국 시간). 틀리거나 2000년 전 · 내일 뒤면 None.
    올리기를 막지 않는다 — 못 읽은 값은 조용히 버린다."""
    m = _TAKEN_RE.match(str(raw or "").strip())
    if not m:
        return None
    try:
        dt = datetime(*(int(x) for x in m.groups()), tzinfo=KST)
    except ValueError:
        return None
    now = now or datetime.now(KST)
    if dt < datetime(2000, 1, 1, tzinfo=KST) or dt > now + timedelta(days=1):
        return None
    return dt


def parse_src(raw, taken) -> Optional[str]:
    """찍은 시각의 출처(2026-12-09). 'file' = 사진 속 정보가 없어 파일 수정 날짜를 대신 쓴 것(화면에 '파일 날짜').
    None = 사진 속 정보(EXIF) — 기존 줄도 None. 찍은 시각이 없으면 늘 None."""
    return "file" if taken is not None and str(raw or "").strip() == "file" else None


def stamp(dt: Optional[datetime], naive_tz=timezone.utc) -> str:
    """한국 시간 yymmddhhmmss. 시간대 없는 값은 naive_tz 로 본다(SQLite)."""
    if dt is None:
        return NO_STAMP
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=naive_tz)
    return dt.astimezone(KST).strftime("%y%m%d%H%M%S")


def ext_of(content_type) -> str:
    return _EXT.get((content_type or "").split(";")[0].strip().lower(), "bin")


def display_name(created_at, taken_at, seq: int, content_type, naive_tz=timezone.utc) -> str:
    up = stamp(created_at, naive_tz)
    shot = stamp(taken_at, naive_tz) if taken_at is not None else up
    return f"{up}-{shot}-{int(seq):03d}.{ext_of(content_type)}"


def seq_map(rows) -> dict:
    """{id: 번호} — 올린 순서(created_at, id). 시각 없는 옛 사진은 맨 앞."""
    def key(r):
        at = r.created_at
        if at is not None and at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        return (at is not None, at or datetime.min.replace(tzinfo=timezone.utc), r.id)
    return {r.id: i for i, r in enumerate(sorted(rows, key=key), 1)}


def iso(dt: Optional[datetime], naive_tz=timezone.utc) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=naive_tz)
    return dt.isoformat()
