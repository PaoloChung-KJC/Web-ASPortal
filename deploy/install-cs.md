# CS 현장 사이트 — 서버 설치 안내 (Windows Server 2019 + IIS)

> ⚠ **이 안내는 실제 서버에서 한 번도 실행해 보지 못했다.** 프로그램은 개발 PC 에서 테스트·화면 확인까지 마쳤지만,
> SSO(NAS) 앱 등록 · IIS 설정 · 계정 권한 · NAS 방화벽 · 인증서는 이 서버에서 처음 해 보는 것이다.
> 특히 `python -m app.preflight --cs` 의 **PostgreSQL 권한 확인 부분은 실제 PostgreSQL 에서 한 번도 돌려 보지 못했다** — 이 서버에서 처음 도는 것이 첫 진짜 확인이다.
> 막히는 곳이 나오면 그 화면이나 오류 글을 그대로 알려 주면 안내를 고친다.
> 값(계정·비밀번호·주소·키)은 `<자리표시>` 로만 적었다. 실제 값은 이 문서에 적어 두지 않는다.
>
> **261208 실제 설치를 마쳤다(KJC-MES).** 그때 달라진 점을 각 절에 반영했다:
> 고객 사이트 서비스 계정을 같이 씀(4-1) · `pg_hba.conf` 는 손댈 것이 없었음(2절 6번) · `DATABASE_URL` 의 `@` 실수(5절) ·
> `UnicodeDecodeError` 진단(6절) · 앱 풀 ID 넣는 곳(8절) · DNS 직후 인증서 실패와 기다리기(9-2) · 80번은 넘김 전용 사이트로(9-2) .
> **설치 뒤 첫 시험에서 현장 기록 올리기가 IIS `404.8` 로 막혔다** — `web-cs.config` 의 숨김 조각 `logs` 가 기록 API 주소(`/api/cs/cases/{id}/logs`)와 겹친 것. `logs` 를 숨김에서 뺐다(이미 설치한 서버는 `web.config` 에서 그 한 줄을 지운다).
> `preflight --cs` 의 'DB 계정 권한' 확인은 이때 실제 PostgreSQL 에서 처음 돌아 `[확인]` 으로 통과했다.

## 0. 순서 (이 순서대로)

1. **CRM 묶음을 NAS 에 반영한다** (`배포-261207-12-cs-field`). 이것이 먼저다 — 새 칸(`외부 CS 접속` 등)이 DB 에 생겨야 아래 단계가 된다. 이 묶음만 먼저 올려도 안전하다(아무에게도 '외부 CS 접속'을 켜기 전에는 달라지는 것이 없다).
2. **CS 전용 DB 계정**을 만든다 (2절).
3. **시놀로지 SSO 서버에 CS 사이트용 앱을 등록**한다 (3절).
4. **서버에 설치**한다 (4~9절: 폴더 · `.env` · 점검 · NAS 방화벽 확인 · IIS · 인증서).
5. CRM > 시스템관리 > **사용자 권한**에서 외근 직원에게 **'외부 CS 접속' = Y** 를 준다 (10절). 이것을 줘야 그 직원이 들어올 수 있다.

## 1. 먼저 읽기

- CS 현장 사이트는 **고객 A/S 사이트(`install.md`)와 별개의 사이트**다. 같은 서버(KJC-MES) 같은 IIS 에 하나 더 얹는다.
  폴더 · `.env` · `.venv` · 앱 풀 · DB 계정 · 주소가 **모두 따로**다(고객 사이트 것을 건드리지 않는다).
- 이 안내가 하는 일: **새 폴더 1개 · 앱 풀 1개 · 사이트 1개 추가.** 서버 전체 설정은 새로 바꾸지 않는다
  (HttpPlatformHandler 설치와 handlers 잠금 풀기는 고객 사이트 설치 때 이미 했다. 안 했다면 `install.md` 6-1 · 6-2 를 먼저 한다).
- 로그인은 비밀번호가 아니라 **NAS 의 SSO(OIDC)** 로 한다. 잠금 · 2단계 인증은 NAS 가 맡는다.
  CRM 에서 '외부 CS 접속'이 Y 이고 사용 중인 직원만 들어온다. 이 서버에는 직원 비밀번호가 전혀 오지 않는다.
- 이 사이트는 **인터넷에 열린다**(폰이 사내 밖에서 들어온다). 그래서 고객 사이트와 같은 원칙을 지킨다:
  1. 프로그램은 **관리자가 아닌** 전용 Windows 계정으로 돈다. SQL Server 로그인·권한을 주지 않는다.
  2. 인터넷 쪽에서 이 서버로 열리는 포트는 **443 하나**다. SQL Server 포트(1433)가 밖에서 닫혀 있는지 확인한다.
  3. 이 사이트는 SQL Server 를 쓰지 않는다. NAS 의 PostgreSQL 만 쓴다.
- 직원은 한 번 로그인하면 **30일** 동안 폰에서 로그인이 유지된다. 대신 요청마다 계정 상태를 다시 보므로,
  CRM 에서 '외부 CS 접속'을 N 으로 바꾸면 **다음 요청부터** 바로 끊긴다.
- 현장 사진 · 영상은 고객 사이트와 **같은 NAS 사진 폴더**(`crm-rma\uploads\as`)에 들어간다(고객 화면에는 보이지 않는다).

설치 폴더는 `C:\Webproject\Web-ASPortal-CS` 로 적었다. 다른 곳에 두면 `web-cs.config` 의 경로를 같이 고친다(그 파일 맨 위 설명).

---

## 2. CS 전용 DB 계정 (NAS)

고객 사이트 계정과는 **다른 계정**이다. 직원 표는 필요한 칸만, A/S 건은 현장 보고 칸만 고칠 수 있다.

1. `db-account-cs.sql` 을 열어 `<CS_DB_USER>` 자리를 실제 계정 이름으로 바꾼 **사본**을 NAS 에 올린다(예: `/volume2/docker/crm-rma/db-account-cs-run.sql`). **비밀번호는 이 파일에 적지 않는다.**
2. DSM 작업 스케줄러(root)에서:

```bash
/usr/local/bin/docker exec -i kjc-postgres psql -U <DB 관리자 계정> -d crm_rma -v ON_ERROR_STOP=1 < /volume2/docker/crm-rma/db-account-cs-run.sql > /volume2/docker/crm-rma/db-account-cs.log 2>&1
```

3. 로그에 `CREATE ROLE` 과 `GRANT` 줄들이 있고 `ERROR` 가 없어야 한다.
   (`as_case` 에 `field_report_at` 같은 칸이 없다는 오류가 나면 1단계의 CRM 묶음이 아직 반영되지 않은 것이다. 그것부터 한다.)
4. **비밀번호는 psql 에서 직접 정한다** (명령 기록에 남기지 않기 위해). 입력을 받아야 하므로 작업 스케줄러로는 안 되고 **NAS 에 SSH 로 들어가서** 한다
   (PowerShell `ssh <DSM 관리자 계정>@<NAS 주소>` — DSM 관리자 그룹 계정, DSM > 터미널 및 SNMP 에서 SSH 가 켜져 있어야 한다):

```bash
sudo /usr/local/bin/docker exec -it kjc-postgres psql -U <DB 관리자 계정> -d crm_rma
```
   들어간 다음 먼저 `\du <CS_DB_USER>` 로 계정이 생겼는지 보고 → `\password <CS_DB_USER>` → 새 비밀번호를 두 번 입력 → `\q`. 이 비밀번호는 5절의 `.env` 에만 쓴다.
   **비밀번호는 영문 · 숫자만 쓴다.** `@ : / # % ?` 가 들어가면 5절의 접속 주소가 깨진다.
   비밀번호가 맞는지는 NAS 에서 이렇게 본다(비밀번호를 묻는다. 컨테이너 안의 127.0.0.1 은 비밀번호 없이 통과하므로 컨테이너 주소로 접속해 본다):
```bash
sudo /usr/local/bin/docker exec -it kjc-postgres sh -c 'psql -h "$(hostname -i | cut -d" " -f1)" -U <CS_DB_USER> -d crm_rma -c "select 1"'
```
5. **끝나면 값을 넣은 사본 파일을 NAS 에서 지운다.**
6. 이 서버에서 NAS PostgreSQL 포트(15432)가 닿는지는 고객 사이트 설치(`install.md` 1-1 · 1-2)에서 이미 했다.
   **`pg_hba.conf` 와 NAS 방화벽 규칙에 CS 계정도 추가해야 한다**: `install.md` 1-2 의 `pg_hba.conf` 줄과 같은 모양으로 `<CS_DB_USER>` 용 한 줄을 더한다
   (출발지는 이 서버 하나만). 방화벽 15432 규칙은 출발지가 같으므로 그대로 쓴다.
   **먼저 지금 내용을 본다** — 261208 설치 때는 이미 `host all all all scram-sha-256` 줄이 있어(모든 계정 · 비밀번호 필요) **더할 것이 없었다.** 출발지 제한은 NAS 방화벽(15432 = 이 서버만)이 맡는다.
```bash
sudo /usr/local/bin/docker exec kjc-postgres sh -c 'grep -v "^#" "$(psql -U <DB 관리자 계정> -d crm_rma -t -A -c "SHOW hba_file;")" | grep -v "^$"'
```

계정을 없애는 방법은 `db-account-cs.sql` 끝의 주석.

---

## 3. 시놀로지 SSO 서버에 앱 등록

CRM 이 쓰는 앱과 **따로**, CS 사이트용으로 새로 등록한다(돌아올 주소가 다르고, 키도 따로 쓰기 위해).
화면 이름은 DSM · SSO Server 버전마다 조금 다를 수 있다.

1. DSM > SSO Server > 애플리케이션(서비스) > 추가 > OIDC.
2. 이름: 예) `CS 현장 사이트`.
3. **돌아올 주소(Redirect URI)**: `https://<CS 주소>/api/cs/oidc/callback` — 글자 하나까지 정확히. `https` 여야 하고 끝에 `/` 를 붙이지 않는다.
4. 만들면 **클라이언트 ID** 와 **클라이언트 비밀**이 나온다. 5절의 `.env` 에만 옮긴다(채팅 · 문서 · 메일에 적지 않는다).
5. SSO 서버의 설정 문서 주소(`.well-known/openid-configuration` 으로 끝나는 주소)를 적어 둔다. 두 가지가 필요하다:
   - **바깥 주소** — 폰이 여는 주소 (`OIDC_DISCOVERY_URL`)
   - **안쪽 주소** — 이 서버가 SSO 서버와 직접 주고받는 주소 (`OIDC_INTERNAL_DISCOVERY_URL`). 바깥 주소로 이 서버에서 닿으면 같은 값을 써도 된다(비워 두면 바깥 주소를 쓴다).
6. **안쪽 주소는 `https` 를 쓴다.** `http` 로 두면 로그인 코드 · 토큰이 암호화되지 않은 채 사내망 안을 오간다. 사내망이라도 권하지 않는다.
   NAS 의 SSO 인증서가 사설(자체 발급)이어서 이 서버가 믿지 못하면 5절의 `OIDC_TLS_VERIFY` 에 그 인증서 묶음(CA) 파일 경로를 넣는다.

---

## 4. 폴더 · 계정 · Python

### 4-1. 전용 Windows 계정

두 가지 방법이 있다.

**가. 고객 사이트 서비스 계정을 같이 쓴다 (261208 실제 설치에서 쓴 방법)**
고객 사이트가 이미 그 계정으로 NAS 사진 폴더에 저장하고 있으므로 **새 Windows 계정 · 새 NAS 사용자가 필요 없다.**
대신 한 사이트가 뚫리면 두 사이트의 `.env` 가 모두 그 계정에 보인다(그 점을 알고 고른다).

```powershell
# 고객 사이트 앱 풀(ASPortal)이 쓰는 계정 이름
& "$env:windir\system32\inetsrv\appcmd.exe" list apppool ASPortal /text:processModel.userName
# 그 계정의 비밀번호를 모를 때 (관리자만 볼 수 있다. 화면에 나오므로 캡처 · 채팅에 남기지 않는다. 바꾸지 않는다 — 바꾸면 고객 사이트 · NAS 사진 저장이 같이 멈춘다)
& "$env:windir\system32\inetsrv\appcmd.exe" list apppool ASPortal /text:processModel.password
```

이 계정 이름을 아래 `<CS 서비스 계정>` 자리에 모두 넣는다(4-2 폴더 권한 · 5절 `.env` 권한 · 6절 점검 명령 · 8절 앱 풀 ID). 아래 `New-LocalUser` 와 NAS 사용자 만들기는 건너뛴다.

**나. 따로 만든다** — 한쪽이 뚫려도 다른 쪽 `.env` 가 안 보인다. 대신 NAS 에 사용자를 하나 더 만든다.

- 이 서버가 도메인에 가입돼 있지 않으면: 로컬 계정 `<CS 서비스 계정>` 을 만들고 **NAS 에도 같은 ID · 같은 비밀번호의 사용자**를 만들어 사진 공유 폴더(`crm-rma\uploads\as`)에 읽기/쓰기 권한을 준다.
  (직원 ID 로는 안 된다: 사진은 사람이 아니라 IIS 에서 도는 이 계정 이름으로 NAS 에 저장되고, 도메인이 없으면 NAS 는 같은 이름 · 같은 비밀번호로만 이 계정을 알아본다.)
- **관리자가 아닌** 일반 계정이어야 한다. `Administrators` 에 넣지 않고, SQL Server 에 로그인을 만들지 않는다.

```powershell
# 관리자 PowerShell. 비밀번호는 물어보는 창에 넣는다
New-LocalUser -Name "<CS 서비스 계정>" -Password (Read-Host -AsSecureString "비밀번호") -PasswordNeverExpires -UserMayNotChangePassword
Add-LocalGroupMember -Group "IIS_IUSRS" -Member "<CS 서비스 계정>"
```

사진 공유 폴더가 이 서버에서 보여야 한다: `\\<NAS 주소>\<공유 이름>\crm-rma\uploads\as` (고객 사이트와 같은 폴더).

### 4-2. 프로그램 폴더

1. 배포 묶음 **`배포-261207-12-cs-field\Web-ASPortal\`** 의 안쪽 내용을 **`C:\Webproject\Web-ASPortal-CS`** 로 복사한다(고객 사이트 폴더와 별개의 사본). 그 폴더에는 `backend\app`(프로그램 전체) · `backend\requirements.txt` · `backend\.env.example` · `frontend-cs` · `deploy` 가 들어 있고, 복사한 뒤 `backend` · `frontend-cs` · `deploy` 가 보여야 한다. (`.venv` · `.env` 는 들어 있지 않다 — 아래에서 만든다. 이 폴더는 CS 서버용이며 NAS 에는 올리지 않는다.)
2. **`deploy\web-cs.config` 를 `C:\Webproject\Web-ASPortal-CS\web.config` 이름으로 복사한다.**
   (이 파일이 없으면 IIS 가 프로그램을 띄우지 않고 폴더의 파일을 그대로 내준다.)
3. 관리자 PowerShell:

```powershell
cd C:\Webproject\Web-ASPortal-CS\backend
C:\Python311\python.exe -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
New-Item -ItemType Directory -Force C:\Webproject\Web-ASPortal-CS\logs
New-Item -ItemType Directory -Force C:\Webproject\Web-ASPortal-CS\work
```

4. 폴더 권한 — 전용 계정은 프로그램 폴더를 읽기만 하고 `logs` · `work` 에만 쓴다:

```powershell
icacls C:\Webproject\Web-ASPortal-CS /grant "<CS 서비스 계정>:(OI)(CI)RX"
icacls C:\Webproject\Web-ASPortal-CS\logs /grant "<CS 서비스 계정>:(OI)(CI)M"
icacls C:\Webproject\Web-ASPortal-CS\work /grant "<CS 서비스 계정>:(OI)(CI)M"
```

---

## 5. `backend\.env` 만들기

`backend\.env.example` 을 `backend\.env` 로 복사해 값을 채운다(**CS 폴더의** `.env`).

| 이름 | 넣을 값 |
|---|---|
| `DATABASE_URL` | `postgresql+psycopg2://<CS_DB_USER>:<CS DB 비밀번호>@<NAS 주소>:15432/crm_rma` (**CS 전용 계정**) |
| `SECRET_KEY` | **새로 만든** 긴 무작위 값. 고객 사이트 · CRM 의 값과 **다른** 값 |
| `OIDC_DISCOVERY_URL` | 3절의 바깥 주소 (`https://<SSO 주소>/.well-known/openid-configuration` 모양) |
| `OIDC_INTERNAL_DISCOVERY_URL` | 3절의 안쪽 주소(https 권장). 바깥 주소와 같으면 비워도 된다 |
| `OIDC_CLIENT_ID` | 3절에서 나온 클라이언트 ID |
| `OIDC_CLIENT_SECRET` | 3절에서 나온 클라이언트 비밀 |
| `OIDC_REDIRECT_URI` | `https://<CS 주소>/api/cs/oidc/callback` (3절에서 등록한 것과 **똑같이**) |
| `OIDC_TLS_VERIFY` | 보통 **비워 둔다**(인증서를 확인한다). 사설 인증서면 인증서 묶음(CA) 파일 경로. `0` 은 시험용 — 쓰면 기록에 경고가 남는다 |
| `AS_UPLOAD_DIR` | `\\<NAS 주소>\<공유 이름>\crm-rma\uploads\as` (고객 사이트와 같은 폴더) |
| `FFMPEG_PATH` | `C:\ffmpeg\bin\ffmpeg.exe` (영상 자르기, 10절 아래 참고. 고객 사이트에 이미 설치했으면 같은 파일을 가리키면 된다) |
| `TRUSTED_PROXIES` | 그대로 둔다 |

> ⚠ `OIDC_TLS_VERIFY` 에 **파일 경로를 넣었는데 그 파일이 없으면** 로그인할 때 500 오류가 난다. 넣기 전에 `Test-Path "<CA 파일 경로>"` 가 `True` 인지 본다.

`SECRET_KEY` 만들기:

```powershell
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
```

`.env` 는 전용 계정과 관리자만 읽게 한다:

```powershell
icacls C:\Webproject\Web-ASPortal-CS\backend\.env /inheritance:r /grant "Administrators:F" "<CS 서비스 계정>:R"
```

비밀번호에 `@ : / # %` 같은 글자가 있으면 접속 주소 안에서 깨진다 — 그런 글자가 없는 비밀번호를 쓰거나 URL 인코딩한다.

> ⚠ **261208 설치 때 실제로 난 실수:** 표의 `<계정>:<비밀번호>@` 모양을 채우다 `cs_field:@<비밀번호>@<NAS 주소>` 처럼 `@` 가 두 번 들어갔다.
> 그러면 비밀번호가 빈칸으로, `<비밀번호>@<NAS 주소>` 가 서버 이름으로 읽혀 6절에서 `UnicodeDecodeError` 가 난다.
> 저장 뒤 `DATABASE_URL` 줄에 **`@` 가 딱 한 개**인지, 기호는 `: / + .` 뿐인지 눈으로 본다.
> 다른 값(`AS_UPLOAD_DIR` · `FFMPEG_PATH` · NAS 주소)은 고객 사이트 `C:\Webproject\Web-ASPortal\backend\.env` 에서 그대로 옮겨 오면 된다(그 파일은 보기만 한다). 고객 사이트 `.env` 에는 `OIDC_...` 줄이 없는 것이 정상이다.
> `OIDC_DISCOVERY_URL` 에는 호스트 이름만이 아니라 `https://…/webman/sso/.well-known/openid-configuration` **전체 주소**를 넣는다.

---

## 6. 점검 (전용 계정으로, **`--cs`**)

**전용 계정(앱 풀 계정)으로 돌린다.** 관리자 창에서 그냥 돌리면 NAS 가 그 계정을 몰라 '사진 폴더'가 `[문제]`(들어갈 수 없습니다)로 나온다 — 사이트 고장이 아니다.

계정 이름 · 비밀번호(비밀번호는 화면에 나오므로 캡처 · 채팅에 남기지 않는다):
```powershell
& "$env:windir\system32\inetsrv\appcmd.exe" list apppool ASPortalCS /text:processModel.userName
& "$env:windir\system32\inetsrv\appcmd.exe" list apppool ASPortalCS /text:processModel.password
```

관리자 PowerShell 에서 (261208 KJC-MES 에서 되는 것을 확인한 방법 — `<CS 서비스 계정>` 자리에 위 이름, 예: `svc_asportal`):
```powershell
$pw = Read-Host -AsSecureString "서비스 계정 비밀번호"
Start-Process powershell -Credential (New-Object System.Management.Automation.PSCredential("$env:COMPUTERNAME\<CS 서비스 계정>", $pw)) -WorkingDirectory C:\Webproject\Web-ASPortal-CS\backend -ArgumentList '-NoExit','-Command','.\.venv\Scripts\python.exe -m app.preflight --cs'
```
새 창이 그 계정으로 뜨며 점검이 저절로 돌고 결과가 남는다.

> 261208 에 안 됐던 방법: `runas /user:...` 는 그 창에서 "사용자 암호를 가져올 수 없습니다"(비밀번호를 받지 못함). `Get-Credential` 창은 `.\계정` 모양 이름에서 [확인]이 눌리지 않음. 다른 계정으로 띄운 빈 PowerShell 창은 키보드가 안 먹힘 — 그래서 명령을 `-ArgumentList` 로 붙여 띄운다.

다섯 줄(SECRET_KEY · DB 접속 · 표·칸 · DB 계정 권한 · 사진 폴더)이 모두 `[확인]` 이어야 한다. 끝의 `--cs` 를 빼면 고객 사이트 계정 기준으로 본다 — **꼭 붙인다.**

> ⚠ **'DB 계정 권한' 줄은 이번이 첫 진짜 확인이다.** 이 확인 코드는 개발 PC(SQLite)에서는 건너뛰어서, 실제 PostgreSQL 에서는 한 번도 돌아 보지 못했다.
> `[문제] DB 계정 권한` 이 나오면 두 경우다:
> - 적힌 표 · 칸 · 시퀀스에 권한이 **정말 빠진 것** → 2절의 `db-account-cs.sql` 을 다시 실행한다(시퀀스 이름이 다르면 NAS psql 에서 `\ds` 로 확인).
> - 권한은 있는데 이 확인 자체가 잘못 보고하는 것(점검 프로그램의 오류) → 그 줄 전체를 그대로 알려 준다. 안내와 점검 프로그램을 같이 고친다. **그때는 6절을 넘어가지 말고 알려 준다**(권한을 더 넓게 주어서 맞추지 않는다).

| `[문제]` | 조치 |
|---|---|
| SECRET_KEY | `backend\.env` 에 `SECRET_KEY` 를 넣는다 |
| DB 접속 | `DATABASE_URL` 의 주소 · 계정 · 비밀번호 → 2절 6번의 `pg_hba.conf` · 방화벽. 괄호 안이 `UnicodeDecodeError` 면 아래 설명 |
| 표·칸 | 적힌 표·칸 이름을 본다. **CRM 묶음(0절 1번)을 먼저 올린다** |
| DB 계정 권한 | 위 설명 |
| 사진 폴더 | '들어갈 수 없습니다' 면 먼저 **전용 계정으로 돌렸는지**(위 방법) 본다. 그래도 나오면 전용 계정으로 `dir \\<NAS 주소>\<공유 이름>\crm-rma\uploads\as` 가 되는지, NAS 쪽 사용자 · 권한(4-1절) |

**`DB 접속 — 접속하지 못했습니다 (UnicodeDecodeError)` 일 때:** 한글 Windows 에서 접속 실패 오류 글이 읽히지 않아 진짜 원인이 가려진 것이다.
포트(`Test-NetConnection <NAS 주소> -Port 15432` 가 `True`)와 비밀번호(2절 4번의 확인)가 맞으면, 거의 언제나 `DATABASE_URL` 모양이 깨진 것이다(5절의 `@` 실수).
같은 창에서 아래로 프로그램이 읽은 값을 본다 — 주소 · 포트 · 계정 · DB 이름과 비밀번호 **글자 수**만 찍고, 접속 오류 글을 한글로 풀어 보여 준다(비밀번호 자체는 찍지 않는다. 다만 주소가 깨져 있으면 비밀번호가 주소 자리에 찍히므로 캡처 · 채팅에 남기지 않는다):

```powershell
.\.venv\Scripts\python.exe -c "import os,psycopg2;from dotenv import load_dotenv;load_dotenv('.env');from sqlalchemy.engine import make_url;u=make_url(os.environ['DATABASE_URL']);print(u.host,u.port,u.username,u.database,'pwlen',len(u.password or ''));exec('try:\n psycopg2.connect(host=u.host,port=u.port,user=u.username,password=u.password,dbname=u.database);print(\'OK\')\nexcept UnicodeDecodeError as e:\n print(e.object.decode(\'cp949\',\'replace\'))')"
```

`pwlen 0` 이거나 주소 자리에 `@` 가 섞여 있으면 5절대로 그 줄을 다시 쓴다.

---

## 7. NAS 방화벽 — **먼저 보기만 한다**

이 서버가 SSO 서버(NAS)에 닿아야 로그인이 된다(안쪽 주소). 먼저 **아무것도 바꾸지 말고** 닿는지만 본다.
(NAS 방화벽이 출발지 · 포트별로 막고 있을 수 있다.) 전용 계정 또는 관리자 PowerShell 에서:

```powershell
# <SSO 안쪽 주소의 호스트> · <SSO 포트> 는 3절 5번의 안쪽 주소에서 읽는다 (https 면 보통 DSM 의 https 포트)
Test-NetConnection <SSO 안쪽 주소의 호스트> -Port <SSO 포트>
Invoke-WebRequest "<OIDC_INTERNAL_DISCOVERY_URL 값>" -UseBasicParsing | Select-Object -Expand StatusCode
```

- `TcpTestSucceeded : True` 이고 `200` 이 나오면 **아무것도 하지 않는다.** 8절로.
- `False` 이거나 시간이 지나도 답이 없으면 방화벽이 막은 것이다. 그때 **NAS 에서만**: DSM > 제어판 > 보안 > 방화벽에서 그 포트를
  **출발지 = 이 서버(KJC-MES) 하나만** 허용하는 규칙을 더한다(그 밖의 출발지는 막은 채로 둔다). 더한 뒤 위 두 줄을 다시 본다.
- 인증서 오류가 나면(주소는 닿는데 `Invoke-WebRequest` 가 신뢰 오류) 3절 6번의 사설 인증서 경우다: CA 파일을 만들어 `OIDC_TLS_VERIFY` 에 경로를 넣는다. `0` 으로 끄는 것은 시험용으로만.

---

## 8. IIS (고객 사이트와 별도의 앱 풀과 사이트)

```powershell
$appcmd = "$env:windir\system32\inetsrv\appcmd.exe"
& $appcmd add apppool /name:ASPortalCS /managedRuntimeVersion:"" /startMode:AlwaysRunning
& $appcmd set apppool ASPortalCS /processModel.idleTimeout:00:00:00 /processModel.maxProcesses:1 /recycling.periodicRestart.time:00:00:00
& $appcmd add site /name:ASPortalCS /bindings:"http/*:80:<CS 주소>" /physicalPath:"C:\Webproject\Web-ASPortal-CS" /applicationDefaults.applicationPool:ASPortalCS
& $appcmd set app "ASPortalCS/" /applicationPool:ASPortalCS
```

앱 풀 계정은 IIS 관리자에서 넣는다(비밀번호를 명령 기록에 남기지 않기 위해):
IIS 관리자 > **응용 프로그램 풀**(사이트가 아니다 — 사이트의 고급 설정에는 계정 칸이 없다) > ASPortalCS > 고급 설정 > 프로세스 모델 > ID 줄의 `...` > 사용자 지정 계정 > 설정 > `<CS 서비스 계정>` 과 비밀번호.

- 이 서버에는 DefaultAppPool 이 없으므로 **새 앱 풀이 꼭 필요하다**(위에서 만든다). 고객 사이트의 `ASPortal` 앱 풀과 섞지 않는다.
- 바인딩의 호스트 이름(`<CS 주소>`)이 있어서 기존 사이트들의 80 · 443 과 겹치지 않는다. 기존 사이트의 바인딩 · 인증서 · 앱 풀은 건드리지 않는다.
- `maxProcesses:1` — 프로세스는 반드시 1개.
- 프로그램이 쓸 포트는 IIS 가 알아서 정해 준다(`%HTTP_PLATFORM_PORT%`). 고객 사이트와 겹치지 않으니 따로 정하지 않는다.

### 8-1. 떴는지 보기

프로그램은 **첫 요청이 올 때** 뜬다. 그래서 먼저 한 번 부른 뒤 기록을 본다(주소가 아직 이 서버를 가리키지 않아도 호스트 이름을 머리말로 넣어 부른다).
CS 사이트에는 고객 사이트의 `health` 주소가 없다. 로그인하지 않은 `me` 가 **401** 로 답하면 프로그램이 떠서 돌고 있는 것이다:

```powershell
& $appcmd start site ASPortalCS
try { Invoke-WebRequest http://127.0.0.1/api/cs/me -Headers @{ Host = "<CS 주소>" } -UseBasicParsing } catch { $_.Exception.Response.StatusCode.value__ }
Get-Content C:\Webproject\Web-ASPortal-CS\logs\cs-portal*.log -Tail 20 -Encoding UTF8
```
(`-Encoding UTF8` 을 빼면 기록의 한글이 깨져 보인다. 파일은 정상이다.)

`401` 이 나오고, 기록에 `Uvicorn running on http://127.0.0.1:<포트>` 가 보여야 한다. 기록에 `SECRET_KEY 가 설정되지 않아 CS 현장 사이트를 막았습니다` 가 보이면 5절의 `SECRET_KEY` 를 넣는다.
아무 기록도 없으면 Windows 이벤트 뷰어 > 응용 프로그램에서 `HttpPlatformHandler` 오류를 본다(대부분 `web.config` 의 경로가 틀렸거나 전용 계정이 폴더를 못 읽는 경우다).
`/docs` 같은 문서 주소는 열리지 않아야 한다(404).

---

## 9. 주소 · 인증서 · 443

### 9-1. DNS

`<CS 주소>` 가 이 서버로 오게 한다: DNS 에 이 주소의 레코드를 만들고, 공유기/방화벽의 **443 전달**을 이 서버로 맞춘다(고객 사이트가 이미 443 을 이 서버로 받고 있으면 호스트 이름이 다르기만 하면 된다).
DSM 리버스 프록시에 이 주소의 규칙이 있으면 없앤다.

레코드는 **그 도메인을 실제로 관리하는 곳**(담당 DNS 서버의 회사)에 넣는다. 사내 DNS 에만 넣으면 이 서버에서는 보여도 밖(인증서 발급처 · 폰)에서는 안 보인다.
넣은 뒤 **공개 DNS 와 담당 DNS 서버 모두에서** 보이는지 본다:

```powershell
Resolve-DnsName <도메인> -Type NS -Server dns.google -DnsOnly        # 담당 DNS 서버 이름(NameHost)
Resolve-DnsName <CS 주소> -Server <담당 DNS 서버 이름> -DnsOnly     # 담당 서버가 둘이면 둘 다
Resolve-DnsName <CS 주소> -Server dns.google -DnsOnly
```

모두 이 서버의 공인 주소가 나와야 9-2 로 간다.

### 9-2. 인증서 (Let's Encrypt · win-acme 예)

SSO 로 돌아올 때 쓰는 보안 쿠키 때문에 **https 가 되어야 로그인이 된다.** `OIDC_REDIRECT_URI` 가 `https` 로 시작하면 로그인 확인용 쿠키를 보안 쿠키로만 보내기 때문에, `http` 로는 로그인이 끝나지 않는다. 그래서 인증서를 먼저 붙인다.

- 이 서버에 이미 인증서를 받는 방법이 있으면(고객 사이트 인증서를 받은 방법) **같은 방법**으로 `<CS 주소>` 인증서를 받는다.
  **KJC-MES 는 win-acme 를 쓴다**(261208 확인). 위치는 자동 갱신 작업에서 찾는다:
  ```powershell
  (Get-ScheduledTask -TaskName "win-acme renew*").Actions | Select-Object Execute
  ```
  그 `wacs.exe` 를 관리자로 실행 → `N`(기본 설정으로 새 인증서) → 사이트 목록에서 `ASPortalCS` 번호 → 바인딩은 Enter(전부) → `y`.
  `Authorization result: valid` → `Adding new https binding *:443:<CS 주소>` → `Next renewal due after …` 가 나오면 끝(자동 갱신에도 등록된다). `Q` 로 나온다.
- ⚠ **DNS 를 넣자마자 시도하면 `NXDOMAIN` 으로 실패한다.** 9-1 의 세 명령이 모두 주소를 돌려주어도, 인증서 발급처가 처음 실패 때 받은 "없음" 답을 **최대 한 시간쯤** 기억한다.
  그때는 `retry` 에 `n` → `Q` 로 나와 **한 시간쯤 기다렸다가** 다시 한다. Let's Encrypt 는 같은 주소로 **한 시간에 5번 실패하면 막으므로** 곧바로 여러 번 다시 하지 않는다.
- 없으면 win-acme(Let's Encrypt 클라이언트)를 쓸 수 있다. 개요: win-acme 를 받아 관리자로 실행 → 새 인증서 → IIS 사이트 `ASPortalCS` 선택 → 호스트 이름 `<CS 주소>` → 확인(검증)은 80 번 포트로 한다.
  그래서 **8절의 http(80) 바인딩과 DNS 가 먼저 되어 있어야 한다.** 받으면 win-acme 가 https(443) 바인딩을 만들고 자동 갱신 작업도 등록한다.
  (이 서버에서 win-acme 를 처음 쓰는 것이면, 실행 중 나오는 질문과 화면을 그대로 알려 주면 안내를 고친다.)
- 직접 하려면: 인증서를 서버에 넣고(IIS 관리자 > 서버 인증서) 사이트 ASPortalCS > 바인딩 > 추가: 종류 `https`, 포트 `443`, 호스트 이름 `<CS 주소>`, **"서버 이름 표시 필요(SNI)" 체크**, 인증서 선택.
  SNI 를 쓰므로 기존 사이트의 443 인증서와 함께 쓸 수 있다.
- https 가 되면 **80 번은 https 로 넘기는 작은 사이트가 받게 한다** — 고객 사이트(`ASPortal-http` · `C:\Webproject\Web-ASPortal-http\index.html`)와 같은 방식이다.
  `http://` 로 들어와 로그인하면 확인용 쿠키(보안 쿠키)가 저장되지 않아 **"SSO 상태값이 유효하지 않습니다"** 로 로그인이 끝나지 않기 때문이다.
  win-acme 자동 갱신(SelfHosting)은 IIS 의 80 번 바인딩이 아니라 스스로 80 번을 잠깐 열어 확인하므로, CS 사이트에서 80 을 빼도 갱신된다(고객 사이트도 이 구조로 갱신된다).

```powershell
New-Item -ItemType Directory -Force C:\Webproject\Web-ASPortal-CS-http
Set-Content -Encoding UTF8 C:\Webproject\Web-ASPortal-CS-http\index.html '<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta http-equiv="refresh" content="0; url=https://<CS 주소>/"><title>KJC CS</title></head><body><p><a href="https://<CS 주소>/">https://<CS 주소>/</a></p><script>location.replace("https://<CS 주소>/")</script></body></html>'
$appcmd = "$env:windir\system32\inetsrv\appcmd.exe"
& $appcmd set site ASPortalCS "/-bindings.[protocol='http',bindingInformation='*:80:<CS 주소>']"
& $appcmd add site /name:ASPortalCS-http /bindings:"http/*:80:<CS 주소>" /physicalPath:"C:\Webproject\Web-ASPortal-CS-http" /applicationDefaults.applicationPool:ASPortal-http
& $appcmd start site ASPortalCS-http
& $appcmd list site | Select-String "ASPortalCS"
```

  `ASPortalCS` 는 `https/*:443:<CS 주소>` 만, `ASPortalCS-http` 는 `http/*:80:<CS 주소>` 만 있어야 한다(80 빼기 명령을 두 번 하면 두 번째는 `찾을 수 없습니다` — 이미 빠진 것이라 괜찮다).
  확인은 **시크릿 창**에서 `http://<CS 주소>` → `https://` 로 바뀌는지. 설치 중 http 로 열어 본 브라우저는 옛 화면이 남아 있어 안 넘어가 보일 수 있다(Ctrl+F5).

### 9-3. 밖에서 열려 있는 포트 확인

사내가 아닌 곳(휴대폰 데이터 등)에서:
- `https://<CS 주소>/` 가 열린다.
- 이 서버의 공인 주소로 1433(SQL Server) · 15432 · 3389 가 **닫혀 있다** (외부 PC 의 `Test-NetConnection <공인 주소> -Port 1433` → `False`).

---

## 10. 사용자 권한과 시험

1. CRM > 시스템관리 > **사용자 권한**에서 시험할 직원 한 명에게 **'외부 CS 접속' = Y** 를 주고 저장한다. 나머지 직원은 N 그대로 둔다.
2. 그 직원의 폰(또는 PC 브라우저)에서 `https://<CS 주소>/` → 로그인 → SSO(NAS) 화면에서 로그인 → 돌아와서 A/S 목록이 보이는지.
3. 시험용 A/S 건(CRM 에서 구분 = CS 로 만든 진행 중 건)이 목록에 보이는지, 완료 · 자체클로징 · AS(입고 수리) 건은 **안 보이는지**.
4. 그 건에서 현장 기록 한 줄 · 사진 1장을 올리고, **CRM > C/S, A/S 관리**에서 그 건에 '현장 보고' 표시가 보이는지, 올린 기록 · 사진이 보이는지.
5. CRM 에서 [현장 보고 확인]을 누르면 표시가 꺼지는지. 현장에서 '작업 완료 보고'를 하면 CRM 에 '완료 보고' 표시가 나는지, CRM 에서 [되돌리기] 가 되는지.
6. CRM 에서 그 직원의 '외부 CS 접속'을 N 으로 바꾸고 저장 → 폰 화면에서 아무거나 눌렀을 때 로그인 화면으로 돌아가는지(30일 토큰이어도 다음 요청부터 끊긴다).
7. 고객 사이트(`<고객 사이트 주소>`) 화면에 **현장 기록 · 현장 사진이 보이지 않는지.**
8. **1분이 넘는 영상**을 한 건 올려 본다 — 영상을 고르면 **'잘라 올리기' 창**이 뜨는지, 구간을 골라 올리면 **잘린 부분만** 올라가고 CRM 상세에서 재생되는지.
9. 시험으로 만든 건 · 기록은 CRM 에서 정리한다. 시험이 끝나면 '외부 CS 접속'을 실제 외근 직원에게만 Y 로 준다.

### 영상 1분 자르기 (ffmpeg)
현장에서 올리는 영상도 고객 사이트와 같은 방식으로 1분까지 다룬다(1분이 넘으면 화면에서 구간을 골라 서버가 ffmpeg 로 잘라 저장, ffmpeg 가 없으면 원본 전체 저장).
ffmpeg 설치는 `install.md` 13절의 1번(이미 설치했으면 건너뜀), 작업 폴더는 이 안내 4-2절의 `work` 로 이미 만들었고, 5절의 `FFMPEG_PATH` 로 가리킨다.
앱 풀 재생 후 `logs\cs-portal*.log` 에 `영상 자르기 프로그램: <경로>` 가 찍히면 된다.

---

## 11. 되돌리기

| 언제 | 방법 |
|---|---|
| 직원 한 명만 끊기 | CRM 사용자 권한에서 그 직원의 '외부 CS 접속'을 N 으로 → 다음 요청부터 끊긴다 |
| 사이트 전체 끊기 | IIS 에서 ASPortalCS 사이트 중지. 고객 사이트 · CRM 에는 아무 영향이 없다 |
| 완전히 지우기 | 사이트 · 앱 풀 `ASPortalCS` 와 넘김 사이트 `ASPortalCS-http` 삭제(앱 풀 `ASPortal-http` 는 고객 넘김 사이트가 쓰므로 남긴다) → `C:\Webproject\Web-ASPortal-CS` · `-CS-http` 삭제 → win-acme 에서 이 사이트 갱신 삭제(`A: Manage renewals`) → CS 전용 계정(Windows)을 따로 만들었으면 삭제(고객 사이트 계정을 같이 썼으면 **지우지 않는다** — 두 폴더에 준 권한만 폴더와 함께 사라진다) → `db-account-cs.sql` 끝의 되돌리기(DB 계정 삭제) → SSO 서버에서 CS 앱 삭제 → DNS · 443 · `pg_hba.conf` 줄 정리 |

CS 사이트로 올린 현장 기록 · 사진은 NAS(DB · 사진 폴더)에 있으므로 사이트를 지워도 남는다.
CRM 쪽 변경(새 칸)은 더하기뿐이라 되돌릴 필요가 없다(되돌리고 싶으면 CRM 묶음의 `-되돌리기` 폴더, 새 칸은 남아도 무해).

---

## 12. 평소 관리

- 기록: `C:\Webproject\Web-ASPortal-CS\logs\cs-portal*.log` (오래된 것은 가끔 지운다)
- 다시 시작: IIS 관리자 > 응용 프로그램 풀 > ASPortalCS > 재생
- 새 버전 올리기:
  0. **올리는 순서 주의** — 이 버전부터 Web-ASPortal(고객 · CS 사이트)은 CRM 묶음 261207-12 를 NAS 에 반영한 뒤에만 올린다 — 올리기 전 `python -m app.preflight` 로 칸이 다 있는지 확인.
     **261208-01(현장 화면 이력 한 줄기)부터는 CRM 묶음 `배포-261208-01-cs-timeline` 의 crm-rma 를 먼저 NAS 에 반영**한다(사진 표에 `log_id` 칸이 더해진다 — 없으면 preflight 가 `[없음]` 으로 알려 준다).
     **261208-02(현장 비용)는 순서가 셋이다: CRM 묶음을 NAS 에 반영(비용 표 `as_case_cost` 가 생긴다) → 묶음의 `db-grant-cs-cost-run.sql` 로 CS 계정에 그 표 권한 → CS 서버 올리기.** 권한이 빠지면 preflight 가 `as_case_cost` 권한 없음으로 알려 준다.
  1. 묶음의 CS 서버용 폴더(261208-01 부터는 서버 폴더와 같은 이름 `Web-ASPortal-CS\`, 그 전 묶음은 `Web-ASPortal\`) 의 `backend\app` · `frontend-cs` · `deploy` · `backend\requirements.txt` 를 덮어쓴다 (`backend\.env` · `.venv` · `logs` · `work` · `web.config` 는 그대로. `deploy\web-cs.config` 가 바뀌었으면 `web.config` 로 다시 복사)
  2. `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`
  3. **앱 풀을 재생하기 전에** `.\.venv\Scripts\python.exe -m app.preflight --cs` (6절) → 모두 `[확인]` (CRM 묶음이 NAS 에 반영돼 있어야 통과한다)
  4. 앱 풀 재생
  5. 화면을 열어 확인
- NAS 가 다시 켜지면 프로그램은 다음 요청에서 DB 에 스스로 다시 붙는다.
- 직원이 퇴사하거나 옮기면 CRM 에서 '외부 CS 접속'을 N 으로 바꾸면 된다(계정 삭제는 CRM 쪽 규칙을 따른다).
- SSO 클라이언트 비밀을 바꿨다면 `.env` 의 `OIDC_CLIENT_SECRET` 도 바꾸고 앱 풀 재생.
