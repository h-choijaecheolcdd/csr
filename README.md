# HUSTATION CSR

업무 유형별 접수, 사내 결재, 검수와 운영 반영을 하나의 원장으로 관리하는 사내 웹서비스입니다. 저장소는 SQLite이며 브라우저는 앱과 동일 출처의 REST API를 사용합니다.

| 코드 | 업무 유형 | 주요 입력 항목 | 처리 흐름 |
| --- | --- | --- | --- |
| NEW | 신규 개발 | 인수 기준 | 개발 |
| ENH | 기능 개선 | 현재·개선 후 동작, 영향 기능, 인수 기준 | 개발 |
| BUG | 결함 수정 | 발생 환경, 증상, 정상 동작, 발생 조건 | 개발 |
| DAT | 데이터 처리 | 대상 환경, 범위, 필드, 권한 근거, 검증 기준, 변경 시 복구 계획 | 데이터 |
| AI | AI 개발 | 대상 구성요소, 이름·버전, 목표 동작, 평가 방법과 통과 기준 | 개발 |
| INF | 인프라 | 대상 리소스, 환경, 변경 내용, 중단 영향, 복구 계획 | 개발 |
| SEC | 보안 | 분류, 영향 자산, 위험, 조치, 검증 기준 | 개발·제한 열람 |

CS 단순 문의도 신규 등록할 수 있습니다. 기존 DEV·DATA 요청은 원래 코드와 이력을 유지합니다. 등록 화면과 API는 같은 유형 스키마를 사용하며, 필수 항목 검증은 임시저장본을 제출할 때도 적용합니다.

## 로컬 실행

Python 3.12 이상, JSON 함수를 지원하는 SQLite 3.35 이상, Node.js 22 이상이 필요합니다. API와 브라우저 화면은 각각 별도 프로세스에서 실행합니다.

**터미널 1 · Uvicorn API (8001)**

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements-dev.lock
python3 -m backend migrate
python3 -m backend bootstrap-admin admin@example.test
python3 -m uvicorn backend.asgi:app --reload --reload-dir backend --host 127.0.0.1 --port 8001 --no-proxy-headers
```

관리자 계정을 이미 만들었다면 `bootstrap-admin`은 생략합니다. 비밀번호는 관리자 생성 시 터미널에서 설정합니다. 데이터 기본 경로는 `var/csr.sqlite3`입니다. Uvicorn은 시작할 때 SQLite 마이그레이션을 적용하고 `backend`의 Python 파일 변경 시 자동으로 재시작합니다.

**터미널 2 · Next.js 프런트엔드 (3001)**

```sh
cd frontend
npm ci
npm run dev
```

브라우저에서 [http://localhost:3001](http://localhost:3001)을 엽니다. 백엔드는 기본값으로 이 주소를 로그인 등 쓰기 요청의 출처로 허용합니다. Next.js 개발 서버는 `/api/`를 `http://127.0.0.1:8001`에 전달합니다. 프런트엔드 포트를 바꾸면 앱을 실행할 때 `APP_BASE_URL`을 실제 브라우저 주소로 지정하세요. 백엔드 포트를 바꾸면 프런트엔드 실행 환경의 `CSR_API_URL`에 실제 API 주소를 지정하세요.

계정 통보, 마감 알림과 Slack 발송을 처리하려면 저장소 루트의 다른 터미널에서 가상환경을 활성화하고 `APP_BASE_URL=http://localhost:3001 python3 -m backend worker`를 실행합니다.

### 초기 설정과 계정 등록

1. 관리자 화면에서 부서, 기관, 서비스를 등록합니다. 요청 제출에는 활성 서비스가 필요합니다.
2. 사용자 화면에서 개별 계정을 생성하거나 CSV 또는 XLSX를 미리보기한 뒤 확정합니다. 일괄 등록의 열은 `employee_no,email,name,department_code,roles`이며 여러 역할은 세미콜론으로 구분합니다.
3. 개별 활성화 링크를 사내 채널로 전달합니다. SMTP가 설정된 경우 사용자별 SMTP 발송을 요청할 수 있습니다. 비밀번호 재설정 요청은 SMTP 대기열 또는 계정 통보 상태 화면에서 처리합니다.
4. 사용자별 조회 가능 부서를 지정합니다. 요청을 배정하기 전에 담당 PM에게 해당 부서 조회권을 부여하고, 제한 요청은 작성자에게 접근 권한이 있습니다. 제한 요청의 초기 관리자는 작성자가 요청을 인계할 수 있도록 별도 접근 권한이 필요합니다. 아래 운영 설정을 참고하세요.

### 결재 흐름

1. PM 또는 기술 책임자가 담당자를 배정하고 기술 또는 권한 검토로 이동합니다. 개발·배포 CTO와 현업 검수 BO를 요청별로 지정할 수 있습니다. 데이터 처리 요청에는 지정 승인자와 별도 검증자를 배정할 수 있습니다. 단순 문의는 담당자를 배정하면 문의 처리 결재를 요청할 수 있습니다.
2. 검토 증빙이 저장되면 결재 대상자의 승인함에 표시되고 결재 요청 알림이 생성됩니다. 최초 개발·데이터 결재를 승인하면 업무 상태가 승인으로 바뀝니다. 승인자가 반려하면 요청은 반려 종료됩니다.
3. 개발 요청은 현업 검수 승인 후 배포 승인으로 이어집니다. 두 승인 후에 운영 반영 결과를 입력할 수 있습니다. 데이터 처리 요청은 범위 변경 시 권한 검토 및 재승인을 거칩니다.
4. 결재 결정과 사유는 요청의 결재 이력에서 확인합니다. 승인함의 처리한 결재 탭에서는 자신의 과거 결정을 확인할 수 있습니다.

요청 상세 상단의 **사내 결재 현황**에서 요청, 승인, 처리, 최종확인 순으로 담당자·일시·상태를 확인할 수 있습니다. 일시는 한국시간으로 표시합니다. 승인 칸에는 최초 결재 결과를 표시하고 반려로 종료되면 반려한 승인자와 시각을 표시합니다. 현업 검수와 배포 승인 기록은 상세 결재 이력에서 확인합니다.

상세 팝업의 **닫기** 옆에는 로그인한 사용자가 현재 단계에서 사용할 수 있는 버튼이 표시됩니다. 요청자는 최초 결정 전까지 **수정**으로 요청 본문을 변경할 수 있습니다. 승인자는 **승인** 또는 **반려**를 눌러 사유를 기록합니다. 지정 처리자가 유형별 증빙과 검증 요건을 충족한 뒤 **처리완료**를 누르면 최종확인 대기로 전환됩니다. 요청자가 **최종확인**을 누르면 CSR을 종료하고 종료 일시를 기록합니다. 이전에 종료된 건의 기존 종료 일시는 보존합니다.

### 참고 CSR과 기관별 접수 기록

신규 요청을 등록할 때 **참고 CSR**에서 요청번호 또는 제목을 검색하고 필요한 요청을 연결할 수 있습니다. 연결된 CSR은 상세 화면에서 링크로 열립니다. 기관별 이력은 목록에서 기관을 선택하고 **기관 이력 CSV**로 내보낼 수 있습니다. CSV에는 기관 ID·코드·명칭과 접수·종료 시각이 포함됩니다.

### 데이터 자료 전달서

데이터 처리 요청의 상세 화면에서 **자료 전달서**를 열면 기관, 제공 대상, 자료 범위, 결재·처리 및 전달 기록을 한 장표에서 확인할 수 있습니다. **인쇄**를 누르면 브라우저의 A4 인쇄 화면에서 출력하거나 PDF로 저장할 수 있습니다. 전달 기록을 입력하기 전에는 작성본으로 표시됩니다.

### Slack 알림 연결

1. Slack 앱에서 Incoming Webhooks를 활성화하고 CSR 결재 알림을 받을 채널에 연결합니다. [Slack Incoming Webhooks 설정](https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks/)
2. 운영 `.env`에 `SLACK_WEBHOOK_URL`을 설정하고 `APP_BASE_URL`을 직원이 접근할 수 있는 CSR HTTPS 주소로 설정합니다. 로컬 실행에서는 API와 워커 프로세스 환경에 같은 값을 설정합니다.
3. 운영 배포는 `./run.sh start`로 적용합니다. 사내 테스트 요청에서 결재 요청, 승인 또는 반려 메시지와 CSR 링크를 확인합니다. 관리자 → Slack 발송 화면에서 상태를 확인하고, 설정을 수정한 후 실패 건을 재시도할 수 있습니다.

알림은 결재가 필요한 시점과 승인·반려 결과에 생성됩니다. 제목, 본문, 개인정보와 결재 사유는 Slack에 포함하지 않습니다. 제한·고위험 요청은 요청번호와 상세 링크도 생략하고 승인함 또는 내부 알림으로 연결합니다. 워커는 네트워크 오류, 429, 서버 오류를 재시도하며 429의 `Retry-After`를 반영합니다. 발송 전에 결재 대기가 종료된 경우 해당 대기 알림을 취소합니다. 전송 성공 응답이 유실되는 상황에서는 Slack 메시지가 중복될 수 있습니다.

## EC2 단일 인스턴스 배포

Docker Engine과 Docker Compose가 설치된 EC2에 저장소를 배치합니다. 서비스용 DNS를 EC2로 연결하고 관리자가 준비한 인증서와 개인키를 `TLS_DIR`에 `fullchain.pem`, `privkey.pem` 이름으로 배치합니다. 사내 접속 방식에 맞게 보안 그룹에서 443을 허용하고 HTTP 리디렉션을 사용할 경우 80도 허용합니다. SSH는 관리망으로 제한합니다.

```sh
cp .env.example .env
chmod 600 .env
# APP_BASE_URL, CSR_HOST, TLS_DIR를 실제 값으로 수정
./run.sh start
docker compose exec app python -m backend bootstrap-admin admin@example.test
```

`APP_BASE_URL`은 `https://CSR_HOST` 형식으로 입력합니다. Nginx만 호스트 포트에 바인딩됩니다. Nginx는 `/api/`를 Python에 전달하고 화면 경로를 Next.js에 전달합니다. `migrate`가 성공하면 앱과 워커가 시작됩니다. 앱과 워커는 Docker의 `data` 볼륨 내 SQLite 파일을 공유합니다. 운영 Docker 데이터 디렉터리는 암호화된 로컬 EBS에 두고 데이터 볼륨을 유지합니다. 인증서 갱신 후 `docker compose exec nginx nginx -s reload`로 적용합니다.

이후 실행과 종료는 아래 명령을 사용합니다. `./run.sh`만 입력하면 `start`로 실행됩니다.

```sh
./run.sh start
./run.sh stop
```

`start`는 Compose 설정을 먼저 확인한 뒤 기존 CSR 컨테이너를 종료합니다. 이어 새 이미지를 빌드하고 마이그레이션, API, 프런트엔드, 워커, Nginx를 실행합니다. 다른 Compose 프로젝트와 호스트 프로세스는 별개입니다. `stop`은 CSR 컨테이너를 종료하며 SQLite와 백업 볼륨은 보존합니다. 운영 업그레이드에서는 백업한 뒤 `./run.sh start`를 실행하세요. 시작 중에는 서비스가 잠시 중단됩니다.

내부 API 점검 경로는 `/api/v1/health/live`와 `/api/v1/health/ready`입니다. SMTP는 STARTTLS 또는 포트 465의 암시적 TLS를 사용합니다. 첨부를 활성화할 경우 ClamAV와 최신 서명 DB를 앱 컨테이너에 제공한 뒤 `CLAMSCAN_PATH` 및 `FILE_UPLOAD_ENABLED=1`을 설정합니다. 기본 이미지는 업로드를 꺼 둡니다.

### 초기 접근 범위

보안 분류가 적용된 요청의 기본 가시성은 요청자, 지정된 담당자·승인자·검증자, 개별 ACL에 한정됩니다. 접수 담당자가 고위험 요청을 처음 배정할 수 있게 할 때는 `CSR_INTAKE_USER_ID` 값으로 활성 PM 또는 기술 책임자의 ID를 지정합니다. 계정 ID는 관리자 사용자 API 응답에서 확인할 수 있습니다. 이 설정은 이후에 등록 또는 제출되는 제한 요청의 초기 접수 권한으로 쓰입니다.

### 백업과 복원

```sh
docker compose exec app python -m backend backup /backup/csr-YYYYMMDD.sqlite3
docker compose cp app:/backup/csr-YYYYMMDD.sqlite3 ./csr-YYYYMMDD.sqlite3
```

백업 명령은 SQLite 온라인 백업 API로 일관된 복사본을 만들고 무결성을 검사합니다. 첨부 파일도 백업에 포함됩니다. 복사본은 계약에 맞는 접근 권한과 만료일을 설정해 암호화된 별도 위치에 보관합니다. 운영 복원 전 별도 볼륨에서 무결성과 로그인·요청 목록을 확인합니다. 운영 볼륨 복원 시 다음 순서를 사용합니다.

```sh
./run.sh stop
docker compose run --rm --user 0 --no-deps app sh -eu -c '
  test -s /backup/csr-YYYYMMDD.sqlite3
  install -o csr -g csr -m 600 /backup/csr-YYYYMMDD.sqlite3 /var/lib/csr/restore.sqlite3
  rm -f /var/lib/csr/csr.sqlite3-wal /var/lib/csr/csr.sqlite3-shm
  mv /var/lib/csr/restore.sqlite3 /var/lib/csr/csr.sqlite3
'
./run.sh start
```

### 이전 CSR 원장 이관

같은 애플리케이션의 SQLite를 업그레이드할 때는 백업 후 `python3 -m backend migrate`를 실행합니다. Docker 배포에서는 시작 시 실행됩니다.

별도 원장은 원본 시스템에서 추출해 아래 UTF-8 JSON 형태로 매핑합니다. 이관 파일은 20MB, 1,000행까지 처리합니다. 관리자 이메일, 요청자 이메일, 서비스 및 기관 코드는 대상 시스템의 활성 계정과 기준정보를 사용합니다.

```json
{
  "source": "previous-csr",
  "records": [
    {
      "reference": "OLD-001",
      "source_status": "완료",
      "requester_email": "employee@example.test",
      "type": "BUG",
      "title": "이전 원장 요청",
      "description": "가상 이관 예시",
      "service_code": "APP",
      "created_at": "2026-01-05T10:00:00+09:00",
      "closed_at": "2026-01-05T17:00:00+09:00",
      "history": [
        {"at": "2026-01-05T17:00:00+09:00", "summary": "원본 시스템에서 처리 완료"}
      ]
    }
  ]
}
```

```sh
python3 -m backend import-ledger legacy.json --admin admin@example.test
python3 -m backend import-ledger legacy.json --admin admin@example.test --commit
```

선택 항목은 `organization_code`, `contact_channel`, 유형별 `details`, 원본 이력 `history`입니다. 종료일이 있는 요청은 제한 열람 종료 건으로 보관합니다. 진행 중이던 요청은 제한 열람 임시저장본으로 등록하며 요청자가 항목을 보완해 제출합니다. 이전 상태와 이력은 상세 화면에 표시합니다. 같은 출처·원본 번호·내용의 재실행은 건너뛰며, 이미 이관된 원본 번호에 다른 값이 들어오거나 행 검증이 실패하면 전체 작업을 취소합니다.

## 검증

```sh
python3 -m unittest discover -s tests -v
npm --prefix frontend ci
npm --prefix frontend run build
CSR_TEST_PYTHON=.venv/bin/python node tests/browser-smoke.mjs
docker compose --env-file .env.example config --no-env-resolution --quiet
```

브라우저 테스트는 Node.js 22 이상과 Chrome을 사용합니다. macOS 기본 Chrome 설치 경로가 다르거나 Linux에서 실행하는 경우 `CHROME_BINARY`를 지정하세요. 필요한 경우 `CSR_TEST_PORT`로 프런트엔드 테스트 포트 8173, `CSR_TEST_API_PORT`로 API 테스트 포트 8174를 변경할 수 있습니다. API 통합 테스트는 임시 SQLite와 Slack 전송 대역을 사용합니다.

구현 선택, 검증 범위와 운영 전 확인 항목은 [결정 기록](docs/DECISIONS.md)을 참고하세요.
