"""CS 외근 사이트 API(/api/cs) 검증: 메모리 SQLite + 임시 사진 폴더, 운영 DB · 네트워크 접근 없음.

토큰은 진짜 create_cs_token 으로 만들고 get_cs_user 를 그대로 쓴다(직원 플래그를 요청마다 다시 보는지까지 함께).
앱은 cs 라우터만 붙인 FastAPI() — CS 입구(Task 10)는 아직 없다.
"""
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, unquote, urlsplit

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, update
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.models import AppUser, AsCase, AsCaseCost, AsCaseLog, AsCasePhoto, CommonCode, CommonCodeGroup, Company
from app.routers import cs as cs_mod
from app.routers.cs import router
from app.services import photo as photo_mod
from app.services import video as video_mod
from app.services.case_rules import today_kst
from app.services.cs_auth import CS_DENIED_MSG, create_cs_token
from app.services.cs_rules import DONE_LOG_TEXT, FIELD_TABLE

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 100
MP4 = b"\x00\x00\x00\x18ftypisom" + b"0" * 200
OLD = datetime(2026, 1, 2, 3, 4, 5)   # as_case.updated_at — 현장 보고가 바꾸면 안 되는 값


class CsApiTest(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        self.db = sessionmaker(bind=engine)()
        self.db.add_all([Company(id=1, name="가마트"), Company(id=2, name="나식당")])
        codes = {
            "AS_LOG_KIND": [("VISIT", "방문"), ("IN", "입수"), ("PICKUP", "회수"), ("MEMO", "메모"), ("CANCEL", "고객 취소")],
            "AS_PRODUCT_GROUP": [("T10", "T10형")],
            "AS_FIELD_PHRASE": [("F02", "증상 재현 안 됨", 1, "Y"), ("F01", "증상 확인함", 0, "Y"), ("F03", "안 쓰는 문구", 2, "N")],
            "AS_COST_KIND": [("FUEL", "유류비"), ("TOLL", "통행료"), ("MEAL", "식대"), ("KTX", "KTX"), ("TAXI", "택시비"),
                             ("PARKING", "주차비"), ("RENT", "렌트비"), ("LODGING", "숙박비")],
        }
        for gc, rows in codes.items():
            grp = CommonCodeGroup(group_code=gc, group_name=gc)
            self.db.add(grp)
            self.db.flush()
            for n, r in enumerate(rows):
                code, name = r[0], r[1]
                sort, use = (r[2], r[3]) if len(r) > 2 else (n, "Y")
                self.db.add(CommonCode(group_id=grp.id, code=code, display_name=name, sort_order=sort, use_yn=use))
        self.kim = self.user("kim", "김기사")
        self.lee = self.user("lee", "이기사")
        self.db.commit()
        self.tmp = Path(tempfile.mkdtemp())
        for target, name, value in ((photo_mod, "AS_UPLOAD_DIR", self.tmp), (video_mod, "AS_UPLOAD_DIR", self.tmp),
                                    (video_mod, "VIDEO_WORK_DIR", self.tmp / "_work"), (video_mod, "FFMPEG_PATH", "")):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = lambda: self.db
        self.client = TestClient(app)
        self.tokK = create_cs_token(self.kim)
        self.tokL = create_cs_token(self.lee)

    def tearDown(self):
        self.db.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---- 도우미 ----
    def user(self, username, name, cs="Y"):
        u = AppUser(username=username, display_name=name, use_yn="Y", deleted_yn="N", cs_field_yn=cs)
        self.db.add(u)
        self.db.flush()
        return u

    _n = 0

    def case(self, method="CS", status="open", company_id=1, received="2026-12-01", **kw):
        CsApiTest._n += 1
        c = AsCase(as_no=f"AS2612{CsApiTest._n:04d}", source="staff", company_id=company_id, method=method,
                   status=status, received_date=received, symptom=kw.pop("symptom", "화면이 안 나와요\n둘째 줄"),
                   qty=1, updated_at=OLD, updated_by_name="직원1", **kw)
        self.db.add(c)
        self.db.commit()
        return c.id

    def h(self, tok=None):
        return {"Authorization": f"Bearer {tok or self.tokK}"}

    def row(self, cid):
        self.db.expire_all()
        return self.db.get(AsCase, cid)

    def add_log(self, cid, tok=None, **body):
        body.setdefault("content", "현장 방문함")
        return self.client.post(f"/api/cs/cases/{cid}/logs", json=body, headers=self.h(tok))

    def photo(self, cid, tok=None, data=JPEG, name="a.jpg"):
        return self.client.post(f"/api/cs/cases/{cid}/photos", headers=self.h(tok), files={"file": (name, data, "application/octet-stream")})

    def assert_untouched(self, cid):
        r = self.row(cid)
        self.assertEqual(r.updated_at.replace(tzinfo=None), OLD)
        self.assertEqual(r.updated_by_name, "직원1")

    # ---- 로그인 필요 ----
    def test_requires_cs_token(self):
        cid = self.case()
        for method, url in (("get", "/api/cs/me"), ("get", "/api/cs/options"), ("get", "/api/cs/cases"),
                            ("get", f"/api/cs/cases/{cid}"), ("post", f"/api/cs/cases/{cid}/done"),
                            ("get", "/api/cs/photos/1")):
            r = getattr(self.client, method)(url)
            self.assertEqual((r.status_code, r.json()["detail"]), (401, CS_DENIED_MSG), url)
        self.kim.cs_field_yn = "N"   # CRM 에서 끈 것과 같음
        self.db.commit()
        self.assertEqual(self.client.get("/api/cs/cases", headers=self.h()).status_code, 401)

    def test_me(self):
        r = self.client.get("/api/cs/me", headers=self.h())
        self.assertEqual(r.json(), {"id": self.kim.id, "display_name": "김기사"})

    def test_options(self):
        j = self.client.get("/api/cs/options", headers=self.h()).json()
        self.assertEqual(j["phrases"], ["증상 확인함", "증상 재현 안 됨"])
        self.assertEqual(j["kinds"], [{"code": "VISIT", "name": "방문"}, {"code": "PICKUP", "name": "회수"},
                                      {"code": "MEMO", "name": "메모"}])

    # ---- 목록 · 상세 (Review Focus 3) ----
    def test_list_only_open_cs_cases(self):
        ok = [self.case(status=s, received=f"2026-12-0{i + 1}") for i, s in enumerate(("received", "open", "hold"))]
        hidden = [self.case(status="done"), self.case(status="closed"), self.case(method="AS"),
                  self.case(method=None, status="received")]
        rows = self.client.get("/api/cs/cases", headers=self.h()).json()["rows"]
        self.assertEqual([r["id"] for r in rows], list(reversed(ok)))   # 접수일 최근순
        first = rows[-1]
        self.assertEqual(first["status_label"], "접수됨")
        self.assertEqual(first["company_name"], "가마트")
        self.assertEqual(first["symptom_head"], "화면이 안 나와요")
        self.assertIsNone(first["field_done_at"])
        self.assertEqual(rows[0]["status_label"], "보류")
        for cid in hidden:
            r = self.client.get(f"/api/cs/cases/{cid}", headers=self.h())
            self.assertEqual((r.status_code, r.json()["detail"]), (404, "진행 중인 CS 건이 아닙니다"), cid)
            self.assertEqual(self.add_log(cid).status_code, 404)
            self.assertEqual(self.photo(cid).status_code, 404)
            self.assertEqual(self.client.post(f"/api/cs/cases/{cid}/done", headers=self.h()).status_code, 404)
        self.assertEqual(self.client.get("/api/cs/cases/99999", headers=self.h()).status_code, 404)

    def test_list_search(self):
        a = self.case(company_id=1, site_name="강남점")
        b = self.case(company_id=2, site_name="판교 본점")
        as_no_b = self.db.get(AsCase, b).as_no
        def ids(q):
            return [r["id"] for r in self.client.get("/api/cs/cases", params={"q": q}, headers=self.h()).json()["rows"]]
        self.assertEqual(ids("가마"), [a])
        self.assertEqual(ids("판교"), [b])
        self.assertEqual(ids(as_no_b[-4:]), [b])
        self.assertEqual(ids("%"), [])
        self.assertEqual(sorted(ids("")), sorted([a, b]))

    def test_detail(self):
        cid = self.case(site_name="강남점", site_address="서울 강남구 테헤란로 1", site_address_detail="2층",
                        site_phone="02-000-0000", reporter_name="홍길동", reporter_phone="010-1111-2222",
                        item_name="키오스크", part_no="KJC-1", model_text="고객이 쓴 모델", product_group="T10")
        self.db.add_all([
            AsCaseLog(case_id=cid, log_date="2026-12-03", kind="IN", content="사무실 기록", created_by_name="직원1"),
            AsCaseLog(case_id=cid, log_date="2026-12-02", kind="VISIT", content="이기사 기록", source="field",
                      created_by_user_id=self.lee.id, created_by_name="이기사"),
            AsCasePhoto(case_id=cid, stored_name="c.jpg", content_type="image/jpeg", uploaded_by="customer",
                        uploaded_by_name="고객:홍길동"),
        ])
        self.db.commit()
        self.assertEqual(self.add_log(cid, content="내 기록", log_date="2026-12-04").status_code, 201)
        self.assertEqual(self.photo(cid).status_code, 200)
        d = self.client.get(f"/api/cs/cases/{cid}", headers=self.h()).json()
        for k, v in (("company_name", "가마트"), ("site_name", "강남점"), ("site_address", "서울 강남구 테헤란로 1"),
                     ("site_address_detail", "2층"), ("site_phone", "02-000-0000"), ("reporter_name", "홍길동"),
                     ("reporter_phone", "010-1111-2222"), ("item_name", "키오스크"), ("part_no", "KJC-1"),
                     ("qty", 1), ("symptom", "화면이 안 나와요\n둘째 줄"), ("status_label", "미결"),
                     ("field_done_by_name", None), ("model_text", "고객이 쓴 모델"), ("product_group", "T10"),
                     ("product_group_name", "T10형")):
            self.assertEqual(d[k], v, k)
        self.assertEqual([(l["content"], l["source"], l["kind_name"], l["mine"]) for l in d["logs"]],
                         [("이기사 기록", "field", "방문", False), ("사무실 기록", None, "입수", False),
                          ("내 기록", "field", "방문", True)])
        self.assertIsNone(d["logs"][0]["updated"])
        self.assertEqual([(p["uploaded_by"], p["mine"]) for p in d["photos"]], [("customer", False), ("field", True)])
        self.assertEqual(d["photos"][1]["uploaded_by_name"], "김기사")
        row = self.client.get("/api/cs/cases", headers=self.h()).json()["rows"][0]
        self.assertEqual(row["model_text"], "고객이 쓴 모델")
        blank = self.case()
        d = self.client.get(f"/api/cs/cases/{blank}", headers=self.h()).json()
        self.assertEqual((d["model_text"], d["product_group"], d["product_group_name"]), (None, None, None))

    def test_list_loads_companies_in_one_query(self):
        for i in range(5):
            self.case(company_id=1 + i % 2)
        self.db.expire_all()
        from sqlalchemy import event
        stmts = []
        listener = lambda *a: stmts.append(a[2])
        event.listen(self.db.get_bind(), "before_cursor_execute", listener)
        try:
            rows = self.client.get("/api/cs/cases", headers=self.h()).json()["rows"]
        finally:
            event.remove(self.db.get_bind(), "before_cursor_execute", listener)
        self.assertEqual(len(rows), 5)
        self.assertEqual([r["company_name"] for r in rows].count("가마트"), 3)
        self.assertEqual(len([q for q in stmts if "company" in q]), 1, stmts)   # 목록 한 번 — 회사를 줄마다 따로 읽지 않는다

    def test_non_object_body_is_korean_400(self):
        cid = self.case()
        mine = self.add_log(cid).json()["id"]
        for method, url in (("post", f"/api/cs/cases/{cid}/logs"), ("put", f"/api/cs/cases/{cid}/logs/{mine}"),
                            ("post", f"/api/cs/cases/{cid}/done")):
            for body in ([1, 2], "글", 3):
                r = self.client.request(method.upper(), url, json=body, headers=self.h())
                self.assertEqual((r.status_code, r.json()["detail"]), (400, "입력값 형식이 올바르지 않습니다"), (url, body))
        self.assertIsNone(self.row(cid).field_done_at)
        r = self.client.post(f"/api/cs/cases/{cid}/logs", headers=self.h())   # 몸통 없음 → 내용 없음
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "내용을 입력해 주세요"))

    # ---- 현장 기록 ----
    def test_add_log(self):
        cid = self.case()
        r = self.add_log(cid, content="  전원 점검  ")
        self.assertEqual(r.status_code, 201, r.text)
        log = self.db.get(AsCaseLog, r.json()["id"])
        self.assertEqual((log.source, log.created_by_user_id, log.created_by_name, log.kind, log.log_date, log.content),
                         ("field", self.kim.id, "김기사", "VISIT", today_kst().isoformat(), "전원 점검"))
        row = self.row(cid)
        self.assertIsNotNone(row.field_report_at)
        self.assertIsNone(row.field_done_at)
        self.assert_untouched(cid)
        r = self.add_log(cid, kind="PICKUP", log_date="2026-12-05", content="회수함")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(self.db.get(AsCaseLog, r.json()["id"]).log_date, "2026-12-05")

    def test_add_log_validation(self):
        cid = self.case()
        for body in ({"content": "  "}, {"content": None}, {"content": "x", "kind": "CANCEL"},
                     {"content": "x", "kind": "IN"}, {"content": "x", "log_date": "2026/12/05"},
                     {"content": "x", "log_date": "2026-13-40"}, {"content": "x" * 4001}):
            r = self.client.post(f"/api/cs/cases/{cid}/logs", json=body, headers=self.h())
            self.assertEqual(r.status_code, 400, body)
        self.assertEqual(self.db.query(AsCaseLog).count(), 0)
        self.assertIsNone(self.row(cid).field_report_at)

    def test_edit_own_log_only(self):
        cid = self.case()
        mine = self.add_log(cid).json()["id"]
        theirs = self.add_log(cid, tok=self.tokL).json()["id"]
        office = AsCaseLog(case_id=cid, log_date="2026-12-01", kind="MEMO", content="사무실", created_by_name="직원1",
                           created_by_user_id=self.kim.id)   # source 없음 = 사무실 기록 (작성자 id 가 같아도)
        self.db.add(office)
        self.db.commit()
        for lid in (theirs, office.id):
            r = self.client.put(f"/api/cs/cases/{cid}/logs/{lid}", json={"content": "고침"}, headers=self.h())
            self.assertEqual((r.status_code, r.json()["detail"]), (403, "내가 쓴 현장 기록만 고칠 수 있습니다"), lid)
        self.db.execute(update(FIELD_TABLE).where(FIELD_TABLE.c.id == cid).values(field_report_at=None))
        self.db.commit()
        r = self.client.put(f"/api/cs/cases/{cid}/logs/{mine}", json={"content": "고친 내용", "kind": "MEMO",
                                                                       "log_date": "2026-12-06"}, headers=self.h())
        self.assertEqual(r.status_code, 200, r.text)
        self.db.expire_all()
        log = self.db.get(AsCaseLog, mine)
        self.assertEqual((log.content, log.kind, log.log_date, log.updated_by_name), ("고친 내용", "MEMO", "2026-12-06", "김기사"))
        self.assertIsNotNone(self.row(cid).field_report_at)
        self.assert_untouched(cid)
        d = self.client.get(f"/api/cs/cases/{cid}", headers=self.h()).json()
        edited = [l for l in d["logs"] if l["id"] == mine][0]
        self.assertEqual(edited["updated"]["by_name"], "김기사")
        bad = self.client.put(f"/api/cs/cases/{cid}/logs/{mine}", json={"content": "x", "kind": "CANCEL"}, headers=self.h())
        self.assertEqual(bad.status_code, 400)
        # 작업 완료 보고 뒤에도 고칠 수 있고, 사무실이 완료하면(목록에서 빠지면) 404
        self.assertEqual(self.client.post(f"/api/cs/cases/{cid}/done", headers=self.h()).status_code, 200)
        self.assertEqual(self.client.put(f"/api/cs/cases/{cid}/logs/{mine}", json={"content": "또"}, headers=self.h()).status_code, 200)
        self.db.query(AsCase).filter_by(id=cid).update({"status": "done"})
        self.db.commit()
        self.assertEqual(self.client.put(f"/api/cs/cases/{cid}/logs/{mine}", json={"content": "또"}, headers=self.h()).status_code, 404)
        # 다른 건의 기록 번호로는 404
        other = self.case()
        self.assertEqual(self.client.put(f"/api/cs/cases/{other}/logs/{theirs}", json={"content": "x"}, headers=self.h(self.tokL)).status_code, 404)

    # ---- 사진 · 영상 ----
    def test_photo_upload_and_delete(self):
        cid = self.case()
        r = self.photo(cid)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["kind"], "photo")
        p = self.db.get(AsCasePhoto, r.json()["id"])
        self.assertEqual((p.uploaded_by, p.uploaded_by_name, p.uploaded_by_user_id), ("field", "김기사", self.kim.id))
        self.assertTrue((self.tmp / str(cid) / p.stored_name).is_file())
        self.assertIsNotNone(self.row(cid).field_report_at)
        self.assert_untouched(cid)
        g = self.client.get(f"/api/cs/photos/{p.id}", headers=self.h(self.tokL))
        self.assertEqual((g.status_code, g.content, g.headers["x-content-type-options"]), (200, JPEG, "nosniff"))
        self.assertEqual(self.photo(cid, data=b"not an image").status_code, 400)
        # 남의 사진 · 고객 사진은 못 지운다
        r = self.client.delete(f"/api/cs/cases/{cid}/photos/{p.id}", headers=self.h(self.tokL))
        self.assertEqual(r.status_code, 403)
        cust = AsCasePhoto(case_id=cid, stored_name="c.jpg", content_type="image/jpeg", uploaded_by="customer")
        self.db.add(cust)
        self.db.commit()
        self.assertEqual(self.client.delete(f"/api/cs/cases/{cid}/photos/{cust.id}", headers=self.h()).status_code, 403)
        r = self.client.delete(f"/api/cs/cases/{cid}/photos/{p.id}", headers=self.h())
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(self.db.get(AsCasePhoto, p.id))
        self.assertTrue((self.tmp / "_trash" / p.stored_name).is_file())

    def test_photo_with_log_id(self):
        cid = self.case()
        lid = self.add_log(cid).json()["id"]
        r = self.client.post(f"/api/cs/cases/{cid}/photos", headers=self.h(),
                             files={"file": ("a.jpg", JPEG, "application/octet-stream")}, data={"log_id": str(lid)})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["log_id"], lid)
        self.assertEqual(self.db.get(AsCasePhoto, r.json()["id"]).log_id, lid)
        d = self.client.get(f"/api/cs/cases/{cid}", headers=self.h()).json()
        ph = [p for p in d["photos"] if p["id"] == r.json()["id"]][0]
        self.assertEqual(ph["log_id"], lid)
        self.assertTrue(ph["created_at"])
        # log_id 없이 올리면 묶이지 않는다
        r2 = self.photo(cid)
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertIsNone(self.db.get(AsCasePhoto, r2.json()["id"]).log_id)

    def test_photo_upload_never_updates_photo_row(self):
        """CS DB 계정은 as_case_photo 에 SELECT · INSERT · DELETE 만 있다(UPDATE 없음, deploy/db-account-cs.sql).
        올리기는 INSERT 한 번으로 끝나야 한다 — 261209 운영에서 넣은 뒤 created_at · log_id 를 고치다 권한 거절(500)."""
        from sqlalchemy import event
        seen = []
        engine = self.db.get_bind()
        listen = lambda conn, cur, stmt, params, ctx, many: seen.append(stmt)
        event.listen(engine, "before_cursor_execute", listen)
        self.addCleanup(event.remove, engine, "before_cursor_execute", listen)
        cid = self.case()
        lid = self.add_log(cid).json()["id"]
        rs = [self.photo(cid),
              self.client.post(f"/api/cs/cases/{cid}/photos", headers=self.h(),
                               files={"file": ("a.jpg", JPEG, "application/octet-stream")},
                               data={"log_id": str(lid), "taken_at": "2026-12-01T10:14:12"}),
              self.client.post(f"/api/cs/cases/{cid}/photos", headers=self.h(),
                               files={"file": ("v.mp4", MP4, "video/mp4")}, data={"log_id": str(lid)})]
        for r in rs:
            self.assertEqual(r.status_code, 200, r.text)
        bad = [x for x in seen if x.lstrip().upper().startswith("UPDATE AS_CASE_PHOTO")]
        self.assertEqual(bad, [])
        rows = [self.db.get(AsCasePhoto, r.json()["id"]) for r in rs]
        self.assertEqual([x.log_id for x in rows], [None, lid, lid])
        self.assertTrue(all(x.created_at is not None for x in rows))
        # 찍은 시각(2026-12-09): 사진만 · INSERT 에 같이. 저장은 UTC(SQLite 는 시간대를 버림)
        self.assertEqual([x.taken_at.replace(tzinfo=None) if x.taken_at else None for x in rows],
                         [None, datetime(2026, 12, 1, 1, 14, 12), None])

    def test_photo_file_date_source(self):
        cid = self.case()
        r = self.client.post(f"/api/cs/cases/{cid}/photos", headers=self.h(), files={"file": ("a.jpg", JPEG, "image/jpeg")},
                             data={"taken_at": "2026-11-24T11:28:20", "taken_src": "file"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.db.get(AsCasePhoto, r.json()["id"]).taken_src, "file")

    def test_photo_bad_taken_at_is_ignored(self):
        cid = self.case()
        for v in ("2099-01-01T00:00:00", "nonsense", ""):
            r = self.client.post(f"/api/cs/cases/{cid}/photos", headers=self.h(),
                                 files={"file": ("a.jpg", JPEG, "image/jpeg")}, data={"taken_at": v})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertIsNone(self.db.get(AsCasePhoto, r.json()["id"]).taken_at)

    def test_photo_log_id_must_be_my_field_log_of_this_case(self):
        cid = self.case()
        other = self.case()
        theirs = self.add_log(cid, self.tokL).json()["id"]
        mine_other_case = self.add_log(other).json()["id"]
        office = AsCaseLog(case_id=cid, content="사무실 메모", log_date="2026-12-01")
        self.db.add(office)
        self.db.commit()
        n0 = self.db.query(AsCasePhoto).count()
        files0 = sorted(p.name for p in self.tmp.rglob("*") if p.is_file())
        for bad in (str(theirs), str(mine_other_case), str(office.id), "999999", "abc"):
            r = self.client.post(f"/api/cs/cases/{cid}/photos", headers=self.h(),
                                 files={"file": ("a.jpg", JPEG, "application/octet-stream")}, data={"log_id": bad})
            self.assertEqual(r.status_code, 400, (bad, r.text))
            self.assertEqual(r.json()["detail"], cs_mod.LOG_NOT_MINE_FOR_PHOTO)
        self.db.expire_all()
        self.assertEqual(self.db.query(AsCasePhoto).count(), n0)
        self.assertEqual(sorted(p.name for p in self.tmp.rglob("*") if p.is_file()), files0)

    def test_video_upload(self):
        cid = self.case()
        with self.assertLogs(video_mod.log, "WARNING"):   # ffmpeg 없음 → 자르지 못한다는 경고
            r = self.client.post(f"/api/cs/cases/{cid}/photos", headers=self.h(),
                                 files={"file": ("v.mp4", MP4, "video/mp4")}, data={"trim_start": "10", "trim_end": "70"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["kind"], "video")
        p = self.db.get(AsCasePhoto, r.json()["id"])
        self.assertEqual((p.uploaded_by, p.content_type, p.uploaded_by_user_id), ("field", "video/mp4", self.kim.id))
        self.assertEqual((self.tmp / str(cid) / p.stored_name).read_bytes(), MP4)   # ffmpeg 없음 → 원본 그대로
        self.assertEqual(list((self.tmp / "_work").iterdir()), [])                   # 작업 파일은 지운다
        bad = self.client.post(f"/api/cs/cases/{cid}/photos", headers=self.h(),
                               files={"file": ("v.mp4", MP4, "video/mp4")}, data={"trim_start": "abc"})
        self.assertEqual(bad.status_code, 400)

    def test_photo_of_hidden_case_is_404(self):
        cid = self.case()
        pid = self.photo(cid).json()["id"]
        self.db.query(AsCase).filter_by(id=cid).update({"status": "done"})
        self.db.commit()
        self.assertEqual(self.client.get(f"/api/cs/photos/{pid}", headers=self.h()).status_code, 404)
        self.assertEqual(self.client.delete(f"/api/cs/cases/{cid}/photos/{pid}", headers=self.h()).status_code, 404)
        self.assertEqual(self.client.get("/api/cs/photos/99999", headers=self.h()).status_code, 404)

    # ---- 작업 완료 보고 (Review Focus 5) ----
    def test_done_once_then_reopen(self):
        cid = self.case()
        pid = self.photo(cid).json()["id"]
        r = self.client.post(f"/api/cs/cases/{cid}/done", json={"note": " 부품 교체 "}, headers=self.h())
        self.assertEqual(r.status_code, 200, r.text)
        row = self.row(cid)
        self.assertIsNotNone(row.field_done_at)
        self.assertIsNotNone(row.field_report_at)
        self.assertEqual(row.field_done_by_name, "김기사")
        self.assert_untouched(cid)
        log = self.db.query(AsCaseLog).filter_by(case_id=cid).one()
        self.assertEqual((log.kind, log.source, log.content, log.created_by_user_id),
                         ("MEMO", "field", DONE_LOG_TEXT + "\n부품 교체", self.kim.id))
        again = self.client.post(f"/api/cs/cases/{cid}/done", headers=self.h(self.tokL))
        self.assertEqual((again.status_code, again.json()["detail"]), (409, "이미 작업 완료 보고를 했습니다"))
        self.assertEqual(self.db.query(AsCaseLog).filter_by(case_id=cid).count(), 1)
        # 261208: 완료 뒤에도 사진을 더 올린다 — '완료 뒤 추가' 표시, 사무실에 새 보고 표시, 완료 전 사진만 잠근다
        self.db.execute(update(FIELD_TABLE).where(FIELD_TABLE.c.id == cid).values(field_report_at=None))
        self.db.commit()
        up = self.photo(cid)
        self.assertEqual(up.status_code, 200, up.text)
        self.assertIsNotNone(self.row(cid).field_report_at)
        late = up.json()["id"]
        r = self.client.delete(f"/api/cs/cases/{cid}/photos/{pid}", headers=self.h())
        self.assertEqual((r.status_code, r.json()["detail"]), (409, "작업 완료 보고 전에 올린 사진은 지울 수 없습니다"))
        d = self.client.get(f"/api/cs/cases/{cid}", headers=self.h()).json()
        flags = {p["id"]: (p["after_done"], bool(p["created_at"])) for p in d["photos"]}
        self.assertEqual(flags, {pid: (False, True), late: (True, True)})
        self.assertEqual(self.client.delete(f"/api/cs/cases/{cid}/photos/{late}", headers=self.h(self.tokL)).status_code, 403)
        self.assertEqual(self.client.delete(f"/api/cs/cases/{cid}/photos/{late}", headers=self.h()).status_code, 200)
        d = self.client.get(f"/api/cs/cases/{cid}", headers=self.h()).json()
        self.assertEqual(d["field_done_by_name"], "김기사")
        self.assertIsNotNone(d["field_done_at"])
        # 사무실이 완료 → 재진행하면 field_done_at 을 비운다(CRM) → 다시 보고할 수 있다
        self.db.query(AsCase).filter_by(id=cid).update({"field_done_at": None, "field_done_by_name": None})
        self.db.commit()
        r = self.client.post(f"/api/cs/cases/{cid}/done", headers=self.h(self.tokL))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.row(cid).field_done_by_name, "이기사")
        self.assertEqual(self.db.query(AsCaseLog).filter_by(case_id=cid).order_by(AsCaseLog.id.desc()).first().content,
                         DONE_LOG_TEXT)

    # ---- SSO 로그인 ----
    # ---- 현장 비용 (2026-12-08) ----
    def costs_of(self, cid, tok=None):
        return self.client.get(f"/api/cs/cases/{cid}", headers=self.h(tok)).json()

    def test_options_cost_kinds(self):
        j = self.client.get("/api/cs/options", headers=self.h()).json()
        self.assertEqual([k["code"] for k in j["cost_kinds"]],
                         ["FUEL", "TOLL", "MEAL", "KTX", "TAXI", "PARKING", "RENT", "LODGING"])
        self.assertEqual(j["cost_kinds"][0], {"code": "FUEL", "name": "유류비"})

    def test_log_with_costs(self):
        cid = self.case()
        r = self.add_log(cid, log_date="2026-12-07", costs=[{"kind": "FUEL", "amount": 9700},
                                                             {"kind": "MEAL", "amount": 21000, "memo": "2인"}])
        self.assertEqual(r.status_code, 201, r.text)
        lid = r.json()["id"]
        self.assertEqual([(c["kind"], c["amount"]) for c in r.json()["costs"]], [("FUEL", 9700), ("MEAL", 21000)])
        d = self.costs_of(cid)
        self.assertEqual(d["cost_total"], 30700)
        self.assertEqual([(c["kind_name"], c["amount"], c["memo"], c["log_id"], c["cost_date"], c["source"], c["mine"],
                           c["created_by_name"]) for c in d["costs"]],
                         [("유류비", 9700, None, lid, "2026-12-07", "field", True, "김기사"),
                          ("식대", 21000, "2인", lid, "2026-12-07", "field", True, "김기사")])
        self.assert_untouched(cid)
        self.assertIsNotNone(self.row(cid).field_report_at)

    def test_cost_only_log_gets_default_content(self):
        cid = self.case()
        r = self.client.post(f"/api/cs/cases/{cid}/logs", json={"costs": [{"kind": "TOLL", "amount": 2900}]}, headers=self.h())
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["content"], "현장 비용")
        # 글도 비용도 없으면 지금처럼 400
        r = self.client.post(f"/api/cs/cases/{cid}/logs", json={"content": "", "costs": []}, headers=self.h())
        self.assertEqual(r.status_code, 400)

    def test_edit_log_costs_by_id(self):
        cid = self.case()
        lid = self.add_log(cid, costs=[{"kind": "FUEL", "amount": 9700}, {"kind": "TOLL", "amount": 2900},
                                       {"kind": "MEAL", "amount": 21000}]).json()["id"]
        rows = {c["kind"]: c["id"] for c in self.costs_of(cid)["costs"]}
        fuel = self.db.get(AsCaseCost, rows["FUEL"])
        fuel.updated_by_name = "사무실"   # 사무실이 CRM 에서 고쳐 둔 줄
        self.db.commit()
        body = {"content": "현장 방문함", "log_date": "2026-12-06",
                "costs": [{"id": rows["FUEL"], "kind": "FUEL", "amount": 9700},       # 그대로
                          {"id": rows["TOLL"], "kind": "TOLL", "amount": 3100},       # 금액 바꿈
                          {"kind": "PARKING", "amount": 2000}]}                        # 새로 · MEAL 은 뺌
        r = self.client.put(f"/api/cs/cases/{cid}/logs/{lid}", json=body, headers=self.h())
        self.assertEqual(r.status_code, 200, r.text)
        self.db.expire_all()
        got = {c.kind: c for c in self.db.query(AsCaseCost).filter_by(case_id=cid)}
        self.assertEqual(sorted(got), ["FUEL", "PARKING", "TOLL"])
        self.assertEqual(got["FUEL"].updated_by_name, "사무실")
        self.assertEqual((got["TOLL"].amount, got["TOLL"].updated_by_name), (3100, "김기사"))
        self.assertEqual({c.cost_date for c in got.values()}, {"2026-12-06"})   # 기록 날짜를 따라간다
        self.assertEqual(got["PARKING"].log_id, lid)

    def test_edit_log_without_costs_key_keeps_costs(self):
        cid = self.case()
        lid = self.add_log(cid, costs=[{"kind": "FUEL", "amount": 9700}]).json()["id"]
        r = self.client.put(f"/api/cs/cases/{cid}/logs/{lid}", json={"content": "글만 고침"}, headers=self.h())
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.costs_of(cid)["cost_total"], 9700)
        r = self.client.put(f"/api/cs/cases/{cid}/logs/{lid}", json={"content": "비용 다 뺌", "costs": []}, headers=self.h())
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.costs_of(cid)["cost_total"], 0)

    def test_edit_log_cost_ids_of_others_rejected(self):
        cid = self.case()
        mine = self.add_log(cid, costs=[{"kind": "FUEL", "amount": 9700}]).json()["id"]
        theirs = self.add_log(cid, tok=self.tokL, costs=[{"kind": "TOLL", "amount": 2900}]).json()["id"]
        office = AsCaseCost(case_id=cid, cost_date="2026-12-01", kind="MEAL", amount=8000, created_by_name="직원1")
        self.db.add(office)
        self.db.commit()
        their_cost = [c for c in self.costs_of(cid)["costs"] if c["log_id"] == theirs][0]["id"]
        for bad in (office.id, their_cost, 999999, "abc"):
            r = self.client.put(f"/api/cs/cases/{cid}/logs/{mine}",
                                json={"content": "x", "costs": [{"id": bad, "kind": "MEAL", "amount": 1}]}, headers=self.h())
            self.assertEqual((r.status_code, r.json()["detail"]), (400, cs_mod.COST_NOT_MINE), bad)
        self.db.expire_all()
        self.assertEqual(self.db.get(AsCaseLog, mine).content, "현장 방문함")   # 아무것도 안 바뀜
        self.assertEqual(self.db.get(AsCaseCost, office.id).amount, 8000)
        d = self.costs_of(cid)
        self.assertEqual(d["cost_total"], 9700 + 2900 + 8000)   # 합계는 건 전체(사무실 줄 포함)
        self.assertEqual({c["kind"]: c["mine"] for c in d["costs"]}, {"FUEL": True, "TOLL": False, "MEAL": False})

    def test_cost_validation(self):
        cid = self.case()
        g = self.db.query(CommonCodeGroup).filter_by(group_code="AS_COST_KIND").one()
        self.db.query(CommonCode).filter_by(group_id=g.id, code="RENT").one().use_yn = "N"
        self.db.commit()
        for costs, msg in (([{"kind": "FUEL", "amount": 0}], cs_mod.COST_AMOUNT_BAD),
                           ([{"kind": "FUEL", "amount": 10_000_001}], cs_mod.COST_AMOUNT_BAD),
                           ([{"kind": "FUEL", "amount": "9700"}], cs_mod.COST_AMOUNT_BAD),
                           ([{"kind": "FUEL", "amount": True}], cs_mod.COST_AMOUNT_BAD),
                           ([{"kind": "NOPE", "amount": 1}], cs_mod.COST_KIND_BAD),
                           ([{"kind": "RENT", "amount": 1}], cs_mod.COST_KIND_BAD),
                           ([{"kind": "FUEL", "amount": 1}, {"kind": "FUEL", "amount": 2}], cs_mod.COST_DUP),
                           ([{"kind": "FUEL", "amount": 1, "memo": "가" * 201}], cs_mod.COST_MEMO_BAD),
                           ("FUEL", "입력값 형식이 올바르지 않습니다"), (["x"], "입력값 형식이 올바르지 않습니다")):
            r = self.add_log(cid, costs=costs)
            self.assertEqual((r.status_code, r.json()["detail"]), (400, msg), costs)
        self.assertEqual(self.db.query(AsCaseLog).filter_by(case_id=cid).count(), 0)   # 기록도 안 생김
        self.assertEqual(self.add_log(cid, costs=[{"kind": "FUEL", "amount": 10_000_000}]).status_code, 201)

    def test_disabled_kind_kept_on_edit(self):
        cid = self.case()
        lid = self.add_log(cid, costs=[{"kind": "RENT", "amount": 50000}]).json()["id"]
        rid = self.costs_of(cid)["costs"][0]["id"]
        g = self.db.query(CommonCodeGroup).filter_by(group_code="AS_COST_KIND").one()
        self.db.query(CommonCode).filter_by(group_id=g.id, code="RENT").one().use_yn = "N"
        self.db.commit()
        r = self.client.put(f"/api/cs/cases/{cid}/logs/{lid}",
                            json={"content": "x", "costs": [{"id": rid, "kind": "RENT", "amount": 40000}]}, headers=self.h())
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.costs_of(cid)["costs"][0]["kind_name"], "렌트비")

    def test_costs_after_done_allowed(self):
        cid = self.case()
        self.assertEqual(self.client.post(f"/api/cs/cases/{cid}/done", headers=self.h()).status_code, 200)
        r = self.add_log(cid, content="영수증 정리", costs=[{"kind": "KTX", "amount": 59800}])
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self.costs_of(cid)["cost_total"], 59800)

    def test_cost_survives_office_log_delete(self):
        cid = self.case()
        lid = self.add_log(cid, costs=[{"kind": "FUEL", "amount": 9700}]).json()["id"]
        self.db.delete(self.db.get(AsCaseLog, lid))   # 사무실이 CRM 에서 기록을 지움
        self.db.commit()
        d = self.costs_of(cid)
        self.assertEqual([(c["kind"], c["mine"]) for c in d["costs"]], [("FUEL", False)])
        self.assertEqual(d["cost_total"], 9700)

    def test_oidc_login_sets_state_cookie(self):
        meta = {"authorization_endpoint": "https://sso.example/auth"}
        with mock.patch.object(cs_mod, "oidc_metadata", mock.AsyncMock(return_value=meta)):
            r = self.client.get("/api/cs/oidc/login", follow_redirects=False)
        self.assertEqual(r.status_code, 302)
        loc = urlsplit(r.headers["location"])
        self.assertEqual(f"{loc.scheme}://{loc.netloc}{loc.path}", "https://sso.example/auth")
        q = parse_qs(loc.query)
        self.assertEqual(q["response_type"], ["code"])
        self.assertTrue(q["state"][0])
        self.assertEqual(r.cookies.get(cs_mod.STATE_COOKIE), q["state"][0])
        cookie = r.headers["set-cookie"].lower()
        self.assertIn("httponly", cookie)
        self.assertNotIn("secure", cookie)   # http 시험 서버 · 돌아올 주소 없음
        with mock.patch.object(cs_mod, "oidc_metadata", mock.AsyncMock(return_value=meta)),                 mock.patch.object(cs_mod, "OIDC_REDIRECT_URI", "https://cs.example/api/cs/oidc/callback"):
            r = self.client.get("/api/cs/oidc/login", follow_redirects=False)
        self.assertIn("secure", r.headers["set-cookie"].lower())
        r = TestClient(self.client.app, base_url="https://testserver")
        with mock.patch.object(cs_mod, "oidc_metadata", mock.AsyncMock(return_value=meta)):
            r = r.get("/api/cs/oidc/login", follow_redirects=False)
        self.assertIn("secure", r.headers["set-cookie"].lower())

    def callback(self, state="s1", cookie="s1", claims=None, exc=None):
        ex = mock.AsyncMock(return_value=claims or {"preferred_username": "kim"}, side_effect=exc)
        self.client.cookies.clear()
        if cookie is not None:
            self.client.cookies.set(cs_mod.STATE_COOKIE, cookie)
        with mock.patch.object(cs_mod, "exchange_code", ex):
            r = self.client.get("/api/cs/oidc/callback", params={"code": "c1", "state": state}, follow_redirects=False)
        self.client.cookies.clear()
        return r, ex

    def fragment(self, r):
        self.assertEqual(r.status_code, 302)
        loc = r.headers["location"]
        self.assertTrue(loc.startswith("/#"), loc)
        return {k: unquote(v) for k, v in (p.split("=", 1) for p in loc[2:].split("&"))}

    def test_oidc_callback_ok(self):
        r, ex = self.callback()
        ex.assert_awaited_once_with("c1")
        tok = self.fragment(r)["token"]
        self.assertEqual(self.client.get("/api/cs/me", headers=self.h(tok)).json()["id"], self.kim.id)
        self.assertIn(cs_mod.STATE_COOKIE, r.headers.get("set-cookie", ""))   # 쿠키 지움

    def test_oidc_callback_rejects(self):
        self.user("park", "박직원", cs="N")
        self.db.commit()
        cases = [
            (dict(state="s1", cookie="s2"), "SSO 상태값이 유효하지 않습니다"),
            (dict(state="s1", cookie=None), "SSO 상태값이 유효하지 않습니다"),
            (dict(state="", cookie=""), "SSO 상태값이 유효하지 않습니다"),
            (dict(claims={"preferred_username": "park"}), CS_DENIED_MSG),
            (dict(claims={"preferred_username": "nobody"}), CS_DENIED_MSG),
            (dict(exc=HTTPException(401, "SSO 인증에 실패했습니다. 다시 로그인해 주세요")), "SSO 인증에 실패했습니다. 다시 로그인해 주세요"),
        ]
        for kw, msg in cases:
            r, ex = self.callback(**kw)
            f = self.fragment(r)
            self.assertEqual(f, {"error": msg}, kw)
            if "cookie" in kw:
                ex.assert_not_awaited()
        self.assertEqual(self.db.query(AppUser).count(), 3)   # 없는 아이디를 새로 만들지 않는다


if __name__ == "__main__":
    unittest.main()
