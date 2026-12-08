-- CS 현장 사이트 전용 DB 계정 (NAS PostgreSQL, DB crm_rma)
--
-- 이 계정은 CS 현장 사이트가 쓰는 표에만, 필요한 칸·동작만 할 수 있다. 고객 계정(db-account.sql)과는 다른 계정이다.
-- 영업·품질·MES 표, 고객 계정 표(as_portal_account), 수정 번호(record_revision), 채번 규칙(auto_number_rule)에는 권한이 없다.
-- 실행 전에 <CS_DB_USER> 자리를 실제 값으로 바꾼다 (이 파일에 값을 저장해 두지 않는다).
-- 비밀번호는 이 파일에 적지 않는다 — 계정을 만든 뒤 psql 에서 \password <CS_DB_USER> 로 직접 정한다.
-- 실행은 NAS 에서 DB 관리자 계정으로 (설치 안내 1절).
--
-- 시퀀스 이름은 PostgreSQL 기본 규칙(<표>_id_seq)으로 적었다. 다르면 psql 에서 \ds 로 확인해 고친다.
-- 이 파일과 app/preflight.py 의 CS_* 묶음은 같아야 한다 (tests/test_deploy.py 가 대조한다).

CREATE ROLE <CS_DB_USER> LOGIN;

GRANT CONNECT ON DATABASE crm_rma TO <CS_DB_USER>;
GRANT USAGE ON SCHEMA public TO <CS_DB_USER>;

-- 직원 표: 외근 직원 확인용 여섯 칸만 읽는다 (비밀번호 해시 등 다른 칸은 읽지 못한다)
GRANT SELECT (id, username, display_name, use_yn, deleted_yn, cs_field_yn) ON app_user TO <CS_DB_USER>;

-- 읽기만. 거래처 표는 id · name 두 칸만
GRANT SELECT (id, name) ON company TO <CS_DB_USER>;
GRANT SELECT ON common_code TO <CS_DB_USER>;
GRANT SELECT ON common_code_group TO <CS_DB_USER>;

-- 접수 건: 읽기 + 현장 보고 세 칸만 고친다 (그 밖의 칸 · 수정 일시는 고치지 못한다. 만들지도 지우지도 않는다)
GRANT SELECT ON as_case TO <CS_DB_USER>;
GRANT UPDATE (field_report_at, field_done_at, field_done_by_name) ON as_case TO <CS_DB_USER>;

-- 현장 기록: 읽기 · 더하기 · 고치기(다섯 칸만)
GRANT SELECT, INSERT ON as_case_log TO <CS_DB_USER>;
GRANT UPDATE (log_date, kind, content, updated_at, updated_by_name) ON as_case_log TO <CS_DB_USER>;

-- 사진: 올리기 · 지우기
GRANT SELECT, INSERT, DELETE ON as_case_photo TO <CS_DB_USER>;

-- 현장 비용(2026-12-08): 읽기 · 더하기 · 고치기 · 지우기 (자기 기록의 줄만 — 프로그램이 가린다)
GRANT SELECT, INSERT, UPDATE, DELETE ON as_case_cost TO <CS_DB_USER>;

-- 새 줄 번호(시퀀스)
GRANT USAGE, SELECT ON SEQUENCE as_case_log_id_seq TO <CS_DB_USER>;
GRANT USAGE, SELECT ON SEQUENCE as_case_photo_id_seq TO <CS_DB_USER>;
GRANT USAGE, SELECT ON SEQUENCE as_case_cost_id_seq TO <CS_DB_USER>;

-- ───────────── 되돌리기 (계정 없애기) ─────────────
-- REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM <CS_DB_USER>;
-- REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM <CS_DB_USER>;
-- REVOKE USAGE ON SCHEMA public FROM <CS_DB_USER>;
-- REVOKE CONNECT ON DATABASE crm_rma FROM <CS_DB_USER>;
-- DROP ROLE <CS_DB_USER>;
