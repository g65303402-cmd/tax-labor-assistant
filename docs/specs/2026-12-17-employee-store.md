# 직원·급여 저장소와 API (2단계: 데이터 계층)

상위 명세: `docs/specs/2026-12-16-tax-tools-and-erp.md`의 "2단계: 데이터 계층"과 결정 D4·D9·D10. 이 문서는 그 상세판이다. 브랜치 `feat/employee-store`.

## 배경
소상공인 사장님은 직원 이름·임금·가족 수를 매번 채팅에 다시 말해야 하고, 한 달 급여를 계산해도 어디에도 남지 않는다. 1단계에서 급여·원천세·프리랜서 도구 5개를 만들었지만 모두 "그때그때 계산"이라, 직원 정보와 월별 급여대장을 저장하는 층이 없으면 3단계 ERP 화면을 만들 수 없다. 직원 정보는 개인정보라 저장 방식과 외부 전송 금지 범위를 이번에 함께 못 박는다.

## 목표
- 사장님이 직원·사업장 정보를 한 번 등록하면 API로 조회·수정·삭제할 수 있다 (화면은 3단계).
- 월을 지정하면 등록된 직원 전원의 급여(지급액·4대보험·원천세·실수령액)를 1단계 도구로 계산해 급여대장으로 저장하고, 확정하면 이후 요율·간이세액표가 바뀌어도 그 달 값이 변하지 않는다 (D9).
- 등록 직원 정보로 근로계약서를 만들어 계약서함에 저장한다 (3단계 계약서함의 입력 그대로).
- 공개 데모에서는 가상 직원이 세션마다 메모리에만 존재하고, 디스크에는 아무것도 쓰지 않는다.

## 사용자 결정 사항 (2026-12-17, 변경 금지)
| 항목 | 결정 |
|---|---|
| 저장 | 평문 SQLite `storage/business.db`(`.gitignore`의 `storage/`에 이미 포함), 파일 권한 600, 디스크 보호는 FileVault에 맡김. 파일 암호화·별도 DB 서버는 검토 후 쓰지 않음 |
| 민감 식별번호 | 주민등록번호·계좌번호는 필드 자체를 두지 않음 |
| 외부 전송 | 직원 정보는 클라우드 모드(Modal)·관측 기록(Langfuse)으로 보내지 않음 |
| 공개 데모 | 가상 직원 시드 + 세션별 메모리. 아무것도 저장하지 않음 (DB 파일이 생기면 안 됨) |

## 범위
- 포함
  - `app/store/` 패키지: 저장소 인터페이스, `SqliteStore`, `MemoryStore`, 스키마 버전 처리, 데모 시드
  - 급여 계산 서비스(1단계 도구 호출) + FastAPI 라우터(직원·사업장·급여·계약서)
  - 설정 항목 추가, `deploy/modal_app.py` 데모 환경변수, README 데이터 위치 안내
  - 테스트
- 제외 (이번에 하지 않음)
  - Streamlit 화면 전부 (3단계). AI 상담이 등록 직원 정보를 도구 인자 기본값으로 채우는 기능(3단계)
  - **입사월·퇴사월 일할 계산** (월 전액으로 계산하고 `notes`로 알린다)
  - 연장·야간·휴일근로수당, 상여, 결근 공제, 실제 근무시간 입력 (시급제도 소정근로시간 기준)
  - 4대보험 상세 예외 (월 60시간 미만 초단시간 근로자 자동 제외 등), 일용직, 연말정산, 퇴직금 연동
  - 확정 취소, 급여 명세서 PDF, CSV 내려받기 (3단계)
  - 프리랜서 용역계약서 (근로계약서만 지원)
  - 사용자 인증·다중 사업장·다중 사용자 (로컬 단일 사용자, 127.0.0.1 전용)
  - DB 파일 암호화, 클라우드 동기화, 백업 기능

## 설계

### 파일
| 파일 | 역할 |
|---|---|
| `app/store/__init__.py` | `BusinessStore` Protocol, 예외(`NotFoundError`·`ConflictError`·`LimitError`), `get_store()` 의존성 |
| `app/store/models.py` | pydantic 모델 (`EmployeeIn/Out`, `BusinessIn/Out`, 급여 행). 길이·범위 검증, `extra="forbid"` |
| `app/store/sqlite_store.py` | `SqliteStore` (로컬). 권한 600, 스키마 버전, 트랜잭션 |
| `app/store/memory_store.py` | `MemoryStore` (데모 1세션분) + `DemoSessions` (세션 id → MemoryStore, 개수·유휴 시간 상한) |
| `app/store/seed.py` | 가상 직원·사업장 시드 |
| `app/payroll_service.py` | 직원 → 1단계 도구 인자 변환·월 급여 계산·확정 일관성 검사 (저장소·HTTP를 모름) |
| `app/api_erp.py` | `APIRouter`. `app/main.py`에서 `include_router`로 붙임 |
| `app/config.py` (수정) | 아래 설정 추가 |
| `app/main.py` (수정) | 라우터 등록, 422 응답에서 입력값 제거 핸들러, 로컬 모드 `TrustedHostMiddleware` |
| `deploy/modal_app.py` (수정) | 데모 환경변수 `DEMO_MODE=true` 등 |
| `README.md` (수정) | "내 데이터 위치" 안내 (개인정보 절) |

`app/store/`, `app/payroll_service.py`, `app/api_erp.py`는 `app.agent`·`app.llm`·`openai`·`langfuse`를 import하지 않는다 (직원 정보가 LLM·Langfuse 경로에 못 들어가게 하는 구조적 장치). 1단계 도구는 `run_tool`이 아니라 함수(`net_pay`, `freelancer_withholding`, `check_minimum_wage`, `monthly_standard_hours`, `generate_employment_contract`)를 직접 부른다. (`@observe`는 `app/agent.py`에만 붙어 있음을 확인함.)

### 설정 추가 (`app/config.py`, 환경변수 대문자)
| 설정 | 기본값 | 설명 |
|---|---|---|
| `demo_mode: bool` | `False` | `DEMO_MODE=true`면 데모. **기존 `demo_daily_limit` 등은 "0 = 무제한"이라 데모 판별에 쓸 수 없어 별도 플래그를 추가한다** |
| `business_db_path: str` | `ROOT/storage/business.db` | 기존 `qdrant_path`와 같은 방식 |
| `demo_max_sessions: int` | 50 | 동시에 메모리에 두는 세션 수 상한 |
| `demo_session_ttl_s: int` | 3600 | 마지막 요청 뒤 이 시간이 지나면 세션 폐기 |
| `demo_max_employees: int` | 10 | 데모 세션당 직원 수 (시드 4명 포함) |
| `max_employees: int` | 500 | 로컬 직원 수 상한 (입력 폭주 방지) |

### 테이블 스키마 (SQLite)
공통: 금액은 정수 원(`INTEGER`), 날짜는 ISO `YYYY-MM-DD` `TEXT`, 시각은 ISO 8601 `TEXT`(KST, `2026-12-17T09:30:00+09:00`), 불리언은 `INTEGER` 0/1. 연결마다 `PRAGMA foreign_keys=ON`, `PRAGMA secure_delete=ON`, 저널은 기본(DELETE) 모드(WAL 쓰지 않음: 부가 파일 `-wal`·`-shm`이 생기지 않게).

```sql
CREATE TABLE business_profile (
  id             INTEGER PRIMARY KEY CHECK (id = 1),          -- 1행만
  name           TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 50),
  address        TEXT NOT NULL DEFAULT '' CHECK (length(address) <= 100),
  employee_count INTEGER NOT NULL CHECK (employee_count BETWEEN 0 AND 100000),  -- 상시 근로자 수
  tax_type       TEXT NOT NULL CHECK (tax_type IN ('general','simplified')),    -- vat_estimate의 taxpayer_type과 같은 값
  industry       TEXT,                                         -- 간이과세자 업종(vat_estimate의 industry 값). NULL 허용
  company_size   TEXT NOT NULL DEFAULT 'under_150'
                 CHECK (company_size IN ('under_150','150_plus_priority','150_to_999','1000_plus_or_public')),
  updated_at     TEXT NOT NULL
);

CREATE TABLE employees (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  name             TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 30),
  employment_type  TEXT NOT NULL CHECK (employment_type IN ('employee','part_time','freelancer')),
  hire_date        TEXT NOT NULL,                              -- 입사(계약 시작)일
  termination_date TEXT,                                       -- 퇴사일. NULL = 재직
  wage_type        TEXT NOT NULL CHECK (wage_type IN ('monthly','hourly')),
  wage_amount      INTEGER NOT NULL CHECK (wage_amount BETWEEN 1 AND 100000000),  -- 월급 또는 시급(원)
  weekly_hours     REAL CHECK (weekly_hours > 0 AND weekly_hours <= 80),          -- 주 소정근로시간. NULL이면 서버가 근무 요일·시간에서 계산
  work_days        TEXT NOT NULL DEFAULT '[]',                 -- JSON 배열 ["월","화",...] (계약서 work_days)
  start_time       TEXT,                                       -- 'HH:MM'
  end_time         TEXT,                                       -- 'HH:MM' (start_time보다 늦어야 함. 야간 걸침 근무는 범위 밖)
  break_minutes    INTEGER NOT NULL DEFAULT 0 CHECK (break_minutes BETWEEN 0 AND 1440),
  workplace        TEXT CHECK (length(workplace) <= 100),      -- NULL이면 계약서에서 사업장 주소 사용
  job_description  TEXT CHECK (length(job_description) <= 100),
  pay_day          INTEGER CHECK (pay_day BETWEEN 1 AND 31),
  contract_type    TEXT NOT NULL DEFAULT 'permanent' CHECK (contract_type IN ('permanent','fixed_term')),
  end_date         TEXT,                                       -- fixed_term일 때 계약 종료일
  weekly_holiday   TEXT CHECK (weekly_holiday IN ('월','화','수','목','금','토','일')),
  pay_method       TEXT NOT NULL DEFAULT '근로자 명의 예금통장에 입금' CHECK (length(pay_method) <= 100),
  social_insurance INTEGER NOT NULL DEFAULT 1 CHECK (social_insurance IN (0,1)),
  dependents       INTEGER NOT NULL DEFAULT 1 CHECK (dependents BETWEEN 1 AND 100),  -- 본인 포함 (D2)
  children         INTEGER NOT NULL DEFAULT 0 CHECK (children BETWEEN 0 AND 100),
  nontaxable       INTEGER NOT NULL DEFAULT 0 CHECK (nontaxable >= 0),               -- 월 비과세액(식대 등)
  created_at       TEXT NOT NULL,
  updated_at       TEXT NOT NULL,
  CHECK (children <= dependents - 1),
  CHECK (nontaxable <= wage_amount OR wage_type = 'hourly')
);
-- 주민등록번호·계좌번호·전화번호·주소(개인) 열은 만들지 않는다 (D10).

CREATE TABLE contracts (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  employee_id INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
  created_at  TEXT NOT NULL,
  input_json  TEXT NOT NULL,        -- generate_employment_contract에 넘긴 인자 (JSON, 이름 포함)
  summary_json TEXT NOT NULL,       -- 도구 결과 summary
  markdown    TEXT NOT NULL         -- contract_markdown 본문
);

CREATE TABLE payroll_runs (
  id                  INTEGER PRIMARY KEY AUTOINCREMENT,
  year_month          TEXT NOT NULL CHECK (year_month GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),
  employee_id         INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
  status              TEXT NOT NULL CHECK (status IN ('draft','finalized')),
  gross_pay           INTEGER NOT NULL,           -- 지급액(월급 또는 시급×월 환산시간)
  nontaxable          INTEGER NOT NULL,
  insurance_employee  INTEGER NOT NULL,           -- 근로자 부담 4대보험 합계 (프리랜서 0)
  income_tax          INTEGER NOT NULL,
  local_income_tax    INTEGER NOT NULL,
  total_deduction     INTEGER NOT NULL,
  net_pay             INTEGER NOT NULL,
  employer_insurance  INTEGER NOT NULL,           -- 사업주 부담 4대보험 합계
  tax_year            INTEGER NOT NULL,           -- D9: 계산에 쓴 기준
  table_effective_from TEXT NOT NULL,             -- D9: 간이세액표 effective_from (프리랜서는 net_pay 결과가 없으므로 CURRENT 값)
  basis_json          TEXT NOT NULL,              -- 계산 입력 스냅샷 (employment_type, wage_type, wage_amount, weekly_hours, dependents, children, nontaxable, company_size, social_insurance, pay_date). 이름은 넣지 않는다
  insurance_json      TEXT NOT NULL,              -- 근로자 부담 항목별 금액
  notes_json          TEXT NOT NULL,              -- 도구 notes + 서비스 notes(일할 계산 안 함 등)
  calculated_at       TEXT NOT NULL,
  finalized_at        TEXT,
  UNIQUE (year_month, employee_id),
  CHECK ((status = 'finalized') = (finalized_at IS NOT NULL))
);
```
- `PRAGMA user_version`이 스키마 버전. 이번 버전 = 1.
- 같은 달의 상태는 행 상태로 판단한다: 확정 행이 하나라도 있으면 그 달은 확정된 달이다 (확정은 달 단위 전체, 일부 확정 없음).

### 계약서 도구 입력(`generate_employment_contract`)과의 대응표
3단계 계약서함이 "저장된 값으로 계약서 생성"을 변환 없이 하도록 같은 이름·같은 값 집합을 쓴다.

| 도구 인자 | 출처 | 비고 |
|---|---|---|
| `employer_name` | `business_profile.name` | 사업장 미등록이면 계약서 `missing_fields`에 "사업장(사업주) 이름" |
| `employee_name` | `employees.name` | |
| `start_date` | `employees.hire_date` | |
| `workplace` | `employees.workplace`, 없으면 `business_profile.address` | 둘 다 비면 missing |
| `job_description` | `employees.job_description` | 없으면 missing |
| `work_days` | `employees.work_days` (JSON → list) | 요일 값 집합 `월~일` 동일 |
| `start_time`, `end_time` | 같은 이름 | `HH:MM` |
| `break_minutes` | 같은 이름 | |
| `wage_type` | 같은 이름 | `hourly` / `monthly` 동일 값 |
| `wage_amount` | 같은 이름 | 도구 범위 1~1억과 동일한 CHECK |
| `pay_day` | 같은 이름 | 1~31 |
| `employees` | `business_profile.employee_count` | 0도 정상값 |
| `contract_type` | 같은 이름 | `permanent` / `fixed_term` 동일 값 |
| `end_date` | 같은 이름 | permanent이면 저장 시 거절(422) |
| `weekly_holiday` | 같은 이름 | NULL이면 도구가 자동 지정 |
| `pay_method` | 같은 이름 | |
| `social_insurance` | 같은 이름 (0/1 ↔ bool) | |

급여·세무 전용 열(`employment_type`, `termination_date`, `weekly_hours`, `dependents`, `children`, `nontaxable`)은 계약서 도구에 넘기지 않는다. 계약서 필수값(workplace·job_description·work_days·시간·pay_day)은 직원 등록 시 선택 항목이다. 비어 있으면 계약서 생성이 `ready=false`와 `missing_fields`를 돌려주고(도구 동작 그대로), 3단계의 "계약서 미작성 직원" 목록의 근거가 된다.

`weekly_hours`가 NULL이면 서버가 `len(work_days) × ((end_time − start_time) − break_minutes) / 60`으로 계산해 저장 시점에 채운다 (근무 요일·시간이 모두 있을 때만, 없으면 NULL 유지).

### 저장소 인터페이스 (`BusinessStore` Protocol)
`app/quota.py`의 `Store` Protocol + `MemoryStore` + 설정으로 고르는 `get_store()` 패턴을 따른다. 메서드는 모두 동기 함수이고, 입력은 검증을 마친 pydantic 모델이다.

| 메서드 | 설명 |
|---|---|
| `get_business() -> BusinessOut \| None` / `put_business(data) -> BusinessOut` | 1행 조회/전체 교체(upsert) |
| `list_employees() -> list[EmployeeOut]` (id 오름차순) / `get_employee(id)` | 없으면 `NotFoundError` |
| `add_employee(data) -> EmployeeOut` | 상한 초과 시 `LimitError` |
| `update_employee(id, data) -> EmployeeOut` | 전체 교체(PUT). 없으면 `NotFoundError` |
| `delete_employee(id, force=False)` | 확정 급여 행 또는 계약서가 있고 `force=False`면 `ConflictError`. 삭제는 직원·계약서·급여 행을 모두 지운다 |
| `month_status(ym) -> "none" \| "draft" \| "finalized"` | |
| `get_payroll(ym) -> list[PayrollRow]` | 저장된 값을 그대로 읽는다 (재계산 없음) |
| `replace_draft_payroll(ym, rows)` | 그 달 draft 행을 한 트랜잭션으로 교체. 확정된 달이면 `ConflictError` |
| `finalize_payroll(ym, now)` | 그 달 draft 전체를 `finalized`로 한 트랜잭션에서 바꿈. draft 없음 → `NotFoundError`, 이미 확정 → `ConflictError` |
| `add_contract(employee_id, input, summary, markdown) -> int` | 직원 없으면 `NotFoundError`, 상한 초과 `LimitError` |
| `list_contracts(employee_id=None)` / `get_contract(id)` / `delete_contract(id)` | |
| `schema_version() -> int` / `close()` | |

#### SqliteStore와 MemoryStore의 차이
| | SqliteStore | MemoryStore |
|---|---|---|
| 용도 | 로컬 실행 | 공개 데모 |
| 저장 위치 | `storage/business.db` | 프로세스 메모리 (딕셔너리) |
| 수명 | 영구 | 세션 하나. 마지막 요청 뒤 `demo_session_ttl_s` 지나면 폐기, 서버 재시작 시 소멸 |
| 인스턴스 | 프로세스당 1개 (`threading.Lock`으로 쓰기 직렬화, 쓰기는 `BEGIN IMMEDIATE`) | 세션당 1개. `DemoSessions`가 세션 id로 찾고 `demo_max_sessions` 초과 시 가장 오래 쓰지 않은 세션을 먼저 폐기 |
| 시드 | 없음 (빈 DB) | 세션 생성 시 `seed.py`의 가상 데이터로 시작 |
| 직원 상한 | `max_employees` | `demo_max_employees` |
| 제약 검사 | SQL CHECK·FK + pydantic | 같은 pydantic 검증 + 같은 규칙을 코드로 (동작 일치는 같은 테스트를 두 구현에 돌려 확인) |
| 삭제 | `DELETE` + `secure_delete=ON` + FK CASCADE | 딕셔너리에서 제거 |
| 파일 접근 | 있음 | **없음** (`sqlite3`를 import하지도 않는다. `SqliteStore`는 지연 import) |

#### DB 파일 생성 시 권한 600
1. 디렉터리: `os.makedirs(parent, mode=0o700, exist_ok=True)` 후 `os.chmod(parent, 0o700)`
2. 파일이 없으면 `sqlite3.connect()` **전에** `fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600); os.close(fd)`로 먼저 만든다 (connect가 기본 umask로 만들어 잠시 644가 되는 구간을 없앰)
3. 연결할 때마다 `os.stat(path).st_mode & 0o777 != 0o600`이면 `os.chmod(path, 0o600)`하고 경고 로그 1줄 (경로만, 이름 없음). 롤백 저널(`business.db-journal`)은 SQLite가 DB 파일 권한을 따라 만든다 (테스트로 확인)
4. 지원 OS는 macOS·Linux. 권한 600은 Windows에서 의미가 없다 (README 한계에 한 줄)

#### 스키마 버전(마이그레이션)
- `MIGRATIONS: list[str]` — 인덱스 n의 SQL이 버전 n → n+1. 빈 DB(`user_version=0`)는 v1 스키마 전체를 만들고 `PRAGMA user_version=1`
- 시작 시 `user_version`이 코드 버전보다 낮으면 순서대로 적용한다. 각 단계는 한 트랜잭션(`BEGIN IMMEDIATE`)이고 실패하면 롤백 후 시작을 중단(`RuntimeError`, 메시지에 버전 번호만)
- 적용 전에 `business.db.bak-v<이전버전>`을 권한 600으로 복사해 둔다 (이번 v1은 신규 생성이라 복사 없음. 규칙만 구현하고 테스트)
- DB 버전이 코드보다 높으면(예: 새 버전으로 만든 DB를 옛 코드가 엶) 쓰지 않고 `RuntimeError`

### API
공통
- 기본 경로는 로컬 127.0.0.1 전용. 데모에서는 헤더 `X-Demo-Session` 필수 (아래 "데모 모드")
- 오류 본문은 기존 `/chat` 오류와 같은 `{"error": "..."}`. 422만 `{"error": "입력값이 올바르지 않습니다.", "fields": [{"field": "hire_date", "message": "YYYY-MM-DD 형식이어야 합니다."}]}`. **FastAPI 기본 422는 `input`에 요청 값(이름 등)을 되돌려 주므로 `RequestValidationError` 핸들러로 `loc`·`msg`만 남긴다**
- 상태 코드: 잘못된 입력 형식·범위 **422**, 업무 규칙 위반(범위 밖 달, 프리랜서 계약서, 한도 초과 등) **400**, 없는 id **404**, 확정과 충돌 **409** (상위 명세의 422/400/404에 더해 이번에 추가하는 코드이며 "사용자 결정 3" 아래 확인 항목에 적음)
- 모든 금액은 정수 원, 날짜 `YYYY-MM-DD`, 월 `YYYY-MM`

#### GET /business, PUT /business
```
GET /business → 200
{"configured": false}                                  # 아직 등록 전
PUT /business
{"name": "다온분식", "address": "대전 서구 둔산로 1", "employee_count": 3,
 "tax_type": "simplified", "industry": "restaurant", "company_size": "under_150"}
→ 200 {"configured": true, "name": "다온분식", ..., "updated_at": "2026-12-17T09:30:00+09:00"}
```
PUT은 전체 교체. `employee_count` -1 → 422, `tax_type` "x" → 422. (`industry` 값 집합은 `tax_rates.value_added_ratios` 키를 그대로 쓴다. 구현 시 키 이름 확인)

#### POST /employees
```
POST /employees
{"name": "김하늘", "employment_type": "employee", "hire_date": "2026-03-02",
 "wage_type": "monthly", "wage_amount": 2800000,
 "work_days": ["월","화","수","목","금"], "start_time": "09:00", "end_time": "18:00", "break_minutes": 60,
 "job_description": "주방 보조", "pay_day": 10, "dependents": 3, "children": 1, "nontaxable": 200000}
→ 201
{"id": 1, "name": "김하늘", "employment_type": "employee", "hire_date": "2026-03-02", "termination_date": null,
 "wage_type": "monthly", "wage_amount": 2800000, "weekly_hours": 40.0, ..., "created_at": "...", "updated_at": "..."}
```
- 필수: `name`, `employment_type`, `hire_date`, `wage_type`, `wage_amount`. 나머지는 선택(기본값은 스키마의 DEFAULT)
- 422: 알 수 없는 필드(예: `resident_number`, `account_number` → "저장하지 않는 항목입니다"), 이름·텍스트 필드에 주민등록번호·계좌번호 패턴, 이름 공백만/31자 이상, `employment_type` 값 오류, 날짜 형식 오류, `termination_date < hire_date`, `wage_amount` 0 또는 100,000,001, `children > dependents - 1`, `nontaxable > wage_amount`(월급), `work_days` 중복·요일 값 오류, `end_time <= start_time`, `contract_type=permanent`인데 `end_date` 있음, `fixed_term`인데 `end_date` 없음
- 422: `employment_type=freelancer`인데 `wage_type=hourly` (프리랜서는 월 보수액만 지원), `wage_type=hourly`인데 `weekly_hours`도 근무 요일·시간도 없음
- 400: 직원 수 상한 초과 (`{"error": "직원은 최대 500명까지 등록할 수 있습니다."}`)

#### GET /employees, GET /employees/{id}, PUT /employees/{id}, DELETE /employees/{id}
```
GET /employees → 200 {"employees": [ {...}, {...} ], "count": 2}
GET /employees/1 → 200 {...}            GET /employees/999 → 404 {"error": "직원을 찾을 수 없습니다."}
PUT /employees/1  (POST와 같은 본문 전체) → 200 {...}   # 전체 교체. 없는 id 404, 검증 오류 422
DELETE /employees/1 → 204
DELETE /employees/1 → 404
DELETE /employees/2          # 확정된 급여가 있는 직원
→ 409 {"error": "확정된 급여대장이 있습니다. 그래도 삭제하려면 ?force=true를 붙이세요. 삭제하면 계약서·급여 기록도 함께 지워집니다."}
DELETE /employees/2?force=true → 204
```
확정된 급여가 있는 직원을 수정(PUT)해도 이미 확정된 행은 바뀌지 않는다.

#### POST /payroll/{yyyy-mm}/calculate
```
POST /payroll/2026-03/calculate        # 본문 없음
→ 200
{"year_month": "2026-03", "status": "draft", "tax_year": 2026, "basis_label": "2026년 기준",
 "table_effective_from": "2026-03-01",
 "rows": [
  {"employee_id": 1, "employee_name": "김하늘", "employment_type": "employee",
   "gross_pay": 2800000, "nontaxable": 200000, "insurance_employee": 0, "income_tax": 0, "local_income_tax": 0,
   "total_deduction": 0, "net_pay": 0, "employer_insurance": 0,
   "insurance_detail": {"국민연금": 0, "건강보험": 0, "장기요양": 0, "고용보험": 0},
   "notes": ["입사월입니다. 일할 계산을 하지 않고 월 전액으로 계산했습니다."], "status": "draft"}
 ],
 "totals": {"gross_pay": 0, "insurance_employee": 0, "income_tax": 0, "local_income_tax": 0, "net_pay": 0,
            "employer_insurance": 0, "labor_cost": 0},
 "skipped": []}
```
(위 0 값은 자리표시다. 실제 값은 같은 인자로 `net_pay`를 부른 결과와 같아야 한다. `labor_cost = gross_pay 합 + employer_insurance 합`. `insurance_detail` 키는 `net_pay` 결과의 `insurance_employee` dict 키를 그대로 쓴다.)
- 대상: 그 달에 재직 중인 직원. `hire_date <= 그 달 말일` 이고 (`termination_date`가 없거나 `>= 그 달 1일`). 제외된 직원은 `skipped`에 `{"employee_id", "reason": "입사 전"|"퇴사 후"}`로 알린다 (이름은 넣지 않는다)
- 다시 호출하면 그 달의 draft 행을 모두 새로 계산해 교체한다 (확정 전까지 몇 번이든 가능)
- 직원 한 명의 입력이 도구 검증에 걸리면(예: 월급 < 비과세) 그 직원은 `skipped`에 `reason: "계산 오류"`로 두고 나머지는 계산한다 (오류 메시지에 이름·금액 미포함)
- 400: 달이 `2026-03`~`2026-12` 밖 (2026년 3월 이전은 간이세액표 적용 전, 2027년 이후는 D4로 미지원: "2026년 3월~12월 급여만 계산합니다"), 등록된 직원이 한 명도 없음, 형식이 `YYYY-MM` 아님(예: `2026-13`, `2026-3`) → 422가 아닌 400 (경로 값이므로 업무 규칙 오류로 통일)
- 409: 그 달이 이미 확정됨 (`{"error": "2026-03은 이미 확정되어 다시 계산하지 않습니다. 저장된 값은 GET /payroll/2026-03에서 확인하세요."}`) (D9)

#### POST /payroll/{yyyy-mm}/finalize
```
POST /payroll/2026-03/finalize
{"confirm": true}
→ 200 {"year_month": "2026-03", "status": "finalized", "finalized_at": "2026-12-17T10:05:00+09:00", "row_count": 4}
```
- `confirm`이 없거나 false → 422
- draft가 없음(계산 전) → 400 ("먼저 계산하세요")
- 이미 확정 → 409
- **계산 뒤에 직원 정보가 바뀌었으면 확정하지 않는다 (409)**: 각 draft 행의 `basis_json`과 현재 직원 값에서 다시 만든 기준을 비교하고, 다르거나 그 달 대상 직원이 늘고 줄었으면 `{"error": "계산 뒤에 직원 정보가 바뀌었습니다. 다시 계산하세요."}`. 확정은 새로 계산하지 않고 저장된 draft를 확정 상태로 바꾸기만 한다
- 확정 시 행의 `tax_year`, `table_effective_from`은 계산 시점 값 그대로 보존 (D9)

#### GET /payroll/{yyyy-mm}
```
GET /payroll/2026-03 → 200 {"year_month": "2026-03", "status": "finalized", "tax_year": 2026, "rows": [...], "totals": {...}}
GET /payroll/2026-04 → 200 {"year_month": "2026-04", "status": "none", "rows": [], "totals": null}
GET /payroll/2025-12 → 400 (범위 밖 달)
```
읽기 전용이고 DB 값을 그대로 돌려준다. 어떤 경우에도 1단계 도구를 부르지 않는다. 직원이 삭제돼 행이 사라진 경우 `employee_name`은 항상 현재 직원 테이블을 조인해 채운다.

#### 계약서: POST /employees/{id}/contracts, GET /contracts, GET /contracts/{id}, DELETE /contracts/{id}
```
POST /employees/1/contracts        # 본문 없음. 직원 + 사업장 값으로 도구를 부른다
→ 201 {"saved": true, "contract_id": 7, "employee_id": 1, "created_at": "...",
       "summary": {...도구 summary...}, "contract_markdown": "...", "legal_basis": "근로기준법 제17조, ..."}
→ 200 {"saved": false, "missing_fields": ["근무 장소", "업무 내용"]}      # 필수값 부족: 저장하지 않음
→ 400 {"error": "프리랜서는 근로계약서 대상이 아닙니다."}                   # employment_type=freelancer
→ 404 직원 없음 / 422 도구 인자 오류(도구의 ValueError 메시지에 값이 들어가지 않도록 필드 이름만 전달)

GET /contracts?employee_id=1 → 200 {"contracts": [{"id": 7, "employee_id": 1, "employee_name": "김하늘", "created_at": "...", "contract_type": "permanent"}], "count": 1}
GET /contracts/7 → 200 {"id": 7, ..., "input": {...}, "summary": {...}, "contract_markdown": "..."}
DELETE /contracts/7 → 204 (없으면 404)
```
- 저장 시점: `POST /employees/{id}/contracts`가 `ready=true`일 때만 `input_json`·`summary_json`·`markdown`을 저장한다. 같은 직원에게 여러 번 만들 수 있다 (계약 갱신 이력)
- 이 단계에서 PDF·docx는 만들지 않는다. 기존 `app/documents.py`로 3단계에서 `GET /contracts/{id}`의 markdown을 변환한다

### 급여 계산 규칙 (`app/payroll_service.py`)
공통: 달 `YYYY-MM`은 2026-03~2026-12만. `pay_date` = 그 달의 `pay_day`(없으면 말일, 달 말일보다 크면 말일). `nontaxable`은 월급제에만 쓰고 시급제는 0.

| 직원 유형 | 지급액(`gross_pay`) | 호출하는 도구 | 결과 매핑 |
|---|---|---|---|
| `employee`/`part_time` + `monthly` | `wage_amount` | `net_pay(monthly_wage=wage_amount, nontaxable=nontaxable, dependents=dependents, children=children, company_size=business.company_size)` | `insurance_employee=insurance_employee["total"]`, `income_tax`, `local_income_tax`, `total_deduction`, `net_pay`, `employer_insurance=employer_insurance_total`, `table_effective_from` |
| `employee`/`part_time` + `hourly` | `wage_amount × monthly_standard_hours(weekly_hours)` (주휴시간 포함 월 환산시간, 주 40시간이면 209시간. 15시간 미만이면 주휴 없이 환산) | 위와 같음, `monthly_wage=gross_pay`, `nontaxable=0` | 위와 같음 |
| `freelancer` (`monthly`만) | `wage_amount` | `freelancer_withholding(payment=wage_amount, pay_date=pay_date)` (근로자성 5개 신호 인자는 넘기지 않음) | `income_tax`, `local_income_tax=local_income_tax`, `insurance_employee=0`, `employer_insurance=0`, `total_deduction=total_withholding`, `net_pay=net_payment`, `table_effective_from`은 `CURRENT.wage_table_effective_from` |

- `social_insurance=0`인 `employee`/`part_time`: `net_pay`를 부르되 보험료를 0으로 본다. 간이세액표는 과세 월급여만 쓰고 보험료와 무관하므로 소득세·지방소득세는 도구 결과 그대로 두고, `insurance_employee=0`, `employer_insurance=0`, `total_deduction=income_tax+local_income_tax`, `net_pay=gross_pay−total_deduction`으로 서비스가 다시 합산하며 notes에 "4대보험 미가입으로 보험료를 계산하지 않았습니다"를 넣는다
- 도구의 `notes`는 행 `notes`에 그대로 넣고 서비스 notes를 덧붙인다. 직원이 `employee`/`part_time`이고 `weekly_hours`가 있으면 `check_minimum_wage`로 최저임금을 확인해 미달이면 notes에 경고만 넣는다 (계산을 막지 않음). 실제 호출 인자는 구현 시 `check_minimum_wage` docstring(최저임금 산입 임금만)에 맞춰 정한다
- **입사월·퇴사월 일할 계산은 하지 않는다 (범위 제외)**. 재직 판정에 걸리면 월 전액으로 계산하고, 입사월·퇴사월 행에는 notes "입사월(퇴사월)입니다. 일할 계산을 하지 않고 월 전액으로 계산했습니다. 실제 지급액에 맞게 직접 확인하세요"를 넣는다
- 프리랜서 `rate_status`가 `changed_2027`이면(2026년 달만 허용하므로 정상적으로는 오지 않음) 그 직원은 `skipped: "계산 오류"`로 처리
- **확정(D9)**: 확정된 달은 `calculate`가 409로 거절하고 `GET`은 저장값만 읽는다. 요율·간이세액표가 바뀌어도(테스트에서 도구의 `CURRENT`/`load_wage_table` 결과를 바꿔서) 확정 행의 값과 `table_effective_from`·`tax_year`가 그대로여야 한다
- **확정 취소는 이번 단계에서 허용하지 않는다.** 취소 API도 없다 (D9의 "다시 계산하지 않음"을 단순하게 지킨다). 잘못 확정했을 때의 대처는 "사용자 결정 2"
- 계산은 단일 함수 `calculate_month(store, ym)`이 만들어 `replace_draft_payroll`에 넘긴다 (도구 호출은 저장소 트랜잭션 밖에서 하고, 교체만 한 트랜잭션)

### 데모 모드
- 판별: `settings.demo_mode`(`DEMO_MODE=true`). `deploy/modal_app.py`의 `.env({...})`에 `"DEMO_MODE": "true"`를 추가한다 (기존 `DEMO_*` 한도 변수는 그대로)
- 세션 id 전달: 요청 헤더 `X-Demo-Session` (UI가 `st.session_state`에 만든 `uuid4` 문자열. 기존 `X-Demo-Client`와 같은 방식). 형식 `^[A-Za-z0-9_-]{16,64}$`
  - 없거나 형식이 틀리면 400 `{"error": "세션 정보가 없습니다. 페이지를 새로고침해 주세요."}`
  - 모르는 id가 오면 새 세션을 만들고 시드를 채운다 (상한이면 가장 오래 쓰지 않은 세션을 폐기)
  - 로컬 모드(`demo_mode=false`)에서는 이 헤더를 무시한다
- 분리: 세션마다 독립된 `MemoryStore`. 세션 A에서 만든·수정한·삭제한 직원은 세션 B에 영향이 없다. 시드는 세션 생성 시 복사본을 만든다 (공유 객체 참조 금지)
- 시드 (모두 가상, 실제 인물 아님. `seed.py`에 상수로)

| id | 이름 | 유형 | 임금 | 비고 |
|---|---|---|---|---|
| 1 | 샘플 김하늘 | employee | 월급 2,800,000 | 가족 3명·자녀 1명, 비과세 200,000, 월~금 09:00~18:00 |
| 2 | 샘플 이보람 | part_time | 시급 11,000 | 주 20시간(수·목·금·토), 가족 1명 |
| 3 | 샘플 박서준 | freelancer | 월 1,500,000 | 월 보수액 |
| 4 | 샘플 최다은 | employee | 월급 2,300,000 | 2026-10-31 퇴사 (퇴사 후 달 제외 동작을 보여 줌) |

  사업장 시드: `샘플 다온분식`, 주소 `서울특별시 샘플구 예시로 1`(가상), 상시 근로자 3명, 간이과세, `under_150`. 시드 시급 11,000원은 2026년 최저임금 이상이어야 한다 (구현 시 `rates`의 값으로 확인, 미달이면 시드를 올린다)
- 상한: 세션 수 `demo_max_sessions`(50), 세션당 직원 `demo_max_employees`(10), 세션당 계약서 20개, 급여 행은 직원 수×10개월로 자연 제한. 세션당 요청 본문 크기는 pydantic 길이 제한으로 묶는다. 대략 세션 하나 수십 KB로 최대 수 MB (측정해서 PR에 적는다)
- **DB 파일 미생성**: 데모에서는 `get_store()`가 `SqliteStore`를 만들지도 import하지도 않는다. `storage/business.db`가 없는 상태에서 모든 엔드포인트를 호출한 뒤에도 파일이 없어야 한다
- 한계: Modal에서 컨테이너가 둘 이상이면 세션이 컨테이너 사이에서 공유되지 않아 데이터가 사라져 보일 수 있다. 데모 앱의 최대 컨테이너 수를 확인한다 (확인 필요)

### 개인정보
- **로그·오류 문구**: 이름·임금·가족 수를 로그에 쓰지 않는다. 로그에는 요청 종류, 직원 `id`, 개수, 예외 클래스 이름만 남긴다 (`log.exception`은 스택에 값이 실릴 수 있는 곳에서 쓰지 않고 `log.error("...%s", type(e).__name__)`). 오류 응답은 고정 문구와 필드 이름만 담는다. 422는 위의 핸들러로 입력값을 뺀다. 500은 기존처럼 고정 문구
- **Langfuse·클라우드 미전송**: 라우터·서비스·저장소가 `app.agent`·`app.llm`·`openai`·`langfuse`를 import하지 않고, `/chat` 경로에서 직원 정보를 읽지 않는다 (3단계에서 AI 상담에 연결할 때는 `llm_backend=="vllm"`(Modal)이면 직원 정보를 프롬프트에 넣지 않는다. 이 제약은 3단계 명세로 넘긴다). 기존 `mask_pii`(`employee_name` 등 키 가리기)는 그대로 둔다
- **실제 삭제**: `DELETE`는 행을 지운다 (soft delete·`deleted_at` 열 없음). `PRAGMA secure_delete=ON`으로 삭제된 내용이 DB 빈 페이지에 남지 않게 한다. 직원 삭제는 계약서(`contracts.markdown`에 이름 포함)와 급여 행도 CASCADE로 지운다. 테스트는 삭제 뒤 SQLite를 직접 열어 세 테이블에 그 직원 행이 0개이고, DB 파일 바이트에 삭제한 이름 문자열이 없음을 확인한다
- **식별번호 거부**: 알 수 없는 필드는 422(`extra="forbid"`)이고, 이름·텍스트 필드에 주민등록번호·계좌번호 형태가 들어오면 422 ("주민등록번호·계좌번호는 저장하지 않습니다."). `app/observability.py`의 `_PII_PATTERNS` 중 주민등록번호·계좌번호 패턴을 공용 함수 `contains_sensitive_id(text)`로 빼서 쓴다 (전화번호 패턴은 쓰지 않는다: 오탐 방지)
- **README 안내** ("내 데이터" 절): 직원·급여 데이터는 `storage/business.db` 한 파일(권한 600)에 평문으로 저장되며 FileVault(디스크 암호화)가 켜져 있어야 한다는 것, Time Machine 등 백업에 포함될 수 있다는 것, git에는 올라가지 않는다는 것, 직원 삭제 시 계약서·급여 기록도 함께 지워진다는 것, 삭제하려면 앱에서 삭제하거나 파일을 지우면 된다는 것, 공개 데모는 가상 직원만 쓰며 아무것도 저장하지 않는다는 것, 직원 정보는 Langfuse·Modal로 보내지 않는다는 것
- **로컬 접근 보호**: 직원 API는 인증이 없다 (127.0.0.1 전용). 다른 웹페이지가 DNS 리바인딩으로 이 API를 부르는 것을 막기 위해 로컬 모드에서 `TrustedHostMiddleware(allowed_hosts=["127.0.0.1", "localhost"])`를 적용한다 (그 외 Host는 400). `CORSMiddleware`는 쓰지 않는다. 데모 모드는 이 제한을 적용하지 않는다 (Modal 도메인 때문). 기존 `/chat`·`/tools` 동작이 바뀌지 않는지 회귀 테스트로 확인

## 완료 조건 (qa 검수 기준)

### 상위 명세 개요의 완료 조건 4개
- [ ] 등록 직원의 급여 계산 결과가 같은 입력으로 `net_pay`(프리랜서는 `freelancer_withholding`)를 직접 부른 값과 같다. 월급 직원, 시급 직원(`monthly_wage = 시급 × monthly_standard_hours(주 소정근로시간)`), 프리랜서 각각 `income_tax`·`local_income_tax`·`net_pay`·4대보험 합계가 정확히 일치한다
- [ ] 데모 세션 A에서 만든 직원이 세션 B의 `GET /employees`에 나오지 않고, A에서 삭제·수정한 시드 직원이 B에서는 그대로다
- [ ] 데모 모드에서 모든 엔드포인트를 호출해도 `storage/business.db`(및 `-journal`)가 생기지 않는다 (`sqlite3.connect`를 호출하면 실패하도록 만든 테스트에서 통과)
- [ ] 확정한 달은 요율·간이세액표 값을 바꾼 뒤에도 `GET /payroll/{ym}` 값이 그대로이고, 같은 달 `calculate`는 409다

### 스키마·저장소
- [ ] 새 DB 생성 직후 `stat` 권한이 `0o600`이고 상위 폴더가 `0o700`이다. 권한이 644인 기존 DB를 열면 600으로 고쳐진다. 트랜잭션 뒤 생긴 `business.db-journal`도 그룹·기타 권한이 없다
- [ ] `PRAGMA user_version == 1`. user_version이 코드보다 낮은 가짜 DB를 열면 마이그레이션이 순서대로 적용되고 이전 버전 `.bak-v` 파일이 권한 600으로 생긴다. 한 단계가 실패하면 롤백되어 버전이 그대로다. 코드보다 높은 버전은 `RuntimeError`
- [ ] 스키마에 `resident`·`ssn`·`account`·`bank` 등 식별번호 성격의 열 이름이 없다 (`PRAGMA table_info`로 전 테이블 검사)
- [ ] 같은 저장소 테스트 묶음을 `SqliteStore`와 `MemoryStore`에 모두 돌려 직원 CRUD·계약서·급여 교체·확정·삭제 CASCADE 결과가 같다
- [ ] 같은 (달, 직원)에 급여 행이 중복되지 않는다 (재계산 후에도 행 수 동일). `PRAGMA foreign_keys`가 켜져 있다
- [ ] 금액·날짜 열은 정수·ISO 문자열로 저장된다 (소수 원 값·`2026/03/02` 형식이 거절된다)

### 입력 검증 (경계값·오류)
- [ ] `wage_amount` 1·100,000,000은 201, 0·100,000,001·-1·"abc"·1.5는 422
- [ ] `name` 1자·30자는 201, 빈 문자열·공백만·31자는 422. 이름에 `900101-1234567`·`110-123-456789` 형태가 있으면 422
- [ ] 본문에 `resident_number`·`account_number`·임의 필드가 있으면 422이고, 응답 본문에 입력한 값이 없다
- [ ] `dependents` 1·100은 통과, 0·101은 422. `children`이 `dependents−1`이면 통과, 그보다 크면 422. `nontaxable`이 월급과 같으면 통과, 1원 크면 422
- [ ] `hire_date="2026-02-30"`·`"26-03-02"` 422, `termination_date`가 `hire_date`보다 하루 이르면 422, 같은 날이면 201
- [ ] `start_time="9:00"`·`"25:00"` 422, `end_time <= start_time` 422, `work_days`에 "월","월" 중복·"월요일" 422, 8개 이상 422
- [ ] 프리랜서 + `hourly` 422, 시급제 + (`weekly_hours`·근무 요일/시간 모두 없음) 422, `weekly_hours` 80 통과·80.1 422·0 422
- [ ] 없는 직원·계약서 id의 GET/PUT/DELETE는 404, 정수가 아닌 id는 422
- [ ] 직원 수 상한(로컬 500, 데모 10)에서 한 명 더 등록하면 400이고 기존 데이터는 그대로다
- [ ] 필수 필드 누락 422의 `fields`에 필드 이름이 있고 입력 값은 없다

### 급여
- [ ] 월 경계: `2026-03` 통과, `2026-02`·`2027-01`·`2026-13`·`2026-3`·`abc`는 400. `2026-12` 통과
- [ ] 재직 판정 경계: `hire_date=2026-03-31`인 직원은 `2026-03`에 포함되고, `hire_date=2026-04-01`인 직원은 `2026-03` 계산에서 `skipped("입사 전")`, `termination_date=2026-03-01`인 직원은 `2026-03`에 포함되고 `2026-04`에서 `skipped("퇴사 후")`. 입사월·퇴사월 행 notes에 "일할 계산을 하지 않고" 문장이 있고 `gross_pay`는 월 전액이다
- [ ] 시급제: 주 40시간·시급 10,000 → `gross_pay = 10,000 × 209`, 주 14시간 → 주휴 없이 환산한 `monthly_standard_hours(14)` 값 사용
- [ ] `social_insurance=0` 직원은 `insurance_employee=0`, `employer_insurance=0`, `net_pay = gross_pay − income_tax − local_income_tax`, 소득세는 보험 가입 시와 동일
- [ ] 직원 0명에서 `calculate` 400. 한 직원만 계산 오류가 나도 나머지는 계산되고 `skipped`에 `계산 오류`가 있다
- [ ] 재계산: draft 상태에서 직원 임금을 바꾸고 다시 `calculate`하면 새 값으로 교체되고 행 수가 늘지 않는다
- [ ] `finalize`: `confirm` 없음 422, 계산 전 400, 계산 뒤 직원 수정 후 409(stale), 정상 200 후 다시 `finalize` 409. 확정된 달의 행은 직원 임금·가족 수를 PUT으로 바꾼 뒤에도 그대로이고 `tax_year`=2026, `table_effective_from`이 저장돼 있다
- [ ] 확정 달이 있어도 다른 달 `calculate`는 정상이다
- [ ] `GET /payroll/{ym}`은 어떤 경우에도 1단계 도구를 호출하지 않는다 (도구 함수를 예외 발생으로 바꿔 둔 테스트에서 통과)
- [ ] 확정된 급여 또는 저장된 계약서가 있는 직원 `DELETE`는 409("3년" 보존 안내 포함), `?force=true`는 204이고 그 직원의 `payroll_runs`·`contracts` 행이 0개다. draft 급여만 있는 직원은 바로 204

### 계약서
- [ ] 필수값을 다 채운 직원의 `POST /employees/{id}/contracts`는 201이고 `contract_markdown`에 직원 이름·사업장 이름이 들어 있다. 같은 입력으로 `generate_employment_contract`를 직접 부른 `contract_markdown`과 글자 단위로 같다
- [ ] 근무 장소·업무 내용이 비면 200 `saved:false` + `missing_fields`이고 `contracts` 행이 늘지 않는다. 사업장 미등록이면 `missing_fields`에 사업장 이름이 있다
- [ ] 프리랜서는 400. `GET /contracts?employee_id=`는 해당 직원 것만, 본문(`markdown`)은 목록에 없고 `GET /contracts/{id}`에만 있다. 계약서 삭제 후 404
- [ ] `workplace`가 NULL인 직원은 사업장 주소가 계약서 근무 장소로 쓰인다

### 데모·개인정보
- [ ] `DEMO_MODE=true`에서 `X-Demo-Session` 없음·`"short"`·65자는 400, 정상 형식 id는 시드 직원 4명과 사업장을 돌려준다. 로컬 모드에서는 헤더 없이 동작한다
- [ ] 세션 수 상한(테스트에서 `demo_max_sessions=3`)에서 4번째 세션을 만들면 가장 오래 안 쓴 세션이 폐기되고 전체 세션 수는 3이다. TTL(시각을 앞당긴 테스트)이 지난 세션은 새 시드로 다시 시작한다
- [ ] 세션 안 직원이 `demo_max_employees`에서 11번째 등록은 400. 한 세션의 시드를 수정해도 다음 새 세션의 시드는 원본이다 (복사본 검증)
- [ ] 데모에서 `SqliteStore`가 import되지 않는다 (`sys.modules`에 `app.store.sqlite_store` 없음)
- [ ] 로그 검사: 이름 `테스트홍길동`으로 생성·수정·422 오류·삭제·계약서 생성·급여 계산을 한 뒤 `caplog.text`에 이름이 없고, 모든 오류 응답 본문에도 없다
- [ ] 구조 검사: `app/store/*.py`, `app/payroll_service.py`, `app/api_erp.py`의 import에 `app.agent`·`app.llm`·`openai`·`langfuse`가 없다 (ast로 검사)
- [ ] DELETE 뒤 SQLite를 직접 열어 해당 직원 행이 모든 테이블에 0개이고, DB 파일 바이트에 삭제한 이름(UTF-8)이 없다 (`secure_delete`)
- [ ] 로컬 모드에서 `Host: evil.example` 요청은 400, `Host: 127.0.0.1:8000`·`localhost`는 정상. 기존 `/health`·`/chat`·`/tools/{name}` 테스트는 그대로 통과한다
- [ ] README에 데이터 위치·권한·FileVault·백업·삭제·데모 무저장 안내가 있다 (문구 존재 확인)

### 추가·수정할 테스트 파일
`tests/test_store_sqlite.py`(권한·버전·마이그레이션·CASCADE·secure_delete), `tests/test_store_contract.py`(두 구현 공통 테스트), `tests/test_employees_api.py`(CRUD·검증·경계값), `tests/test_payroll_api.py`(계산 일치·재직 판정·확정·D9·stale), `tests/test_contracts_api.py`, `tests/test_demo_isolation.py`(세션·상한·DB 미생성·시드 복사), `tests/test_privacy.py`(로그·422 본문·import 검사·삭제), `tests/test_config.py`는 없으면 만들지 않고 위 파일에서 설정 기본값을 확인한다. 테스트는 `tmp_path`의 DB와 `monkeypatch`된 설정만 쓰고 실제 `storage/`를 건드리지 않는다.

## 일정 (1.5일)
1. 반나절: `models.py`·스키마·`SqliteStore`(권한·버전·마이그레이션)·저장소 공통 테스트
2. 반나절: `payroll_service.py`(도구 호출·재직 판정·확정 일관성)·급여 테스트, 계약서 변환
3. 반나절: `api_erp.py`·`main.py` 연결·422 핸들러·Host 제한, `MemoryStore`·`DemoSessions`·시드·데모 테스트, 설정·`modal_app.py`·README, 개인정보 테스트
4. 이후 qa 검수 → 인증·API·DB 변경이므로 security 감사 (화면이 없어 design 검토는 없음)

## 리스크
| 리스크 | 대응 |
|---|---|
| FastAPI 기본 422가 요청 값(이름 등)을 응답·로그에 되돌림 | `RequestValidationError` 핸들러에서 `input` 제거, 테스트로 고정 |
| 평문 DB라 노트북 분실·백업 유출 시 노출 | 사용자 결정(FileVault, 권한 600). README에 백업 포함 가능성을 명시. 식별번호는 아예 저장하지 않음 |
| 확정 급여가 있는 직원 삭제가 임금대장 보존 의무와 충돌할 수 있음 (근로기준법상 임금대장 3년 보존, **확인 필요**: 제42조·시행령 조문 원문 대조) | 확정 행이 있으면 기본 409, `force=true`일 때만 삭제. README에 삭제 전 3단계 CSV 내려받기 안내 |
| 시급제를 소정근로시간 기준 월 환산(209시간 방식)으로 계산해 실제 근무와 다를 수 있음 | notes에 명시, 실근무 입력은 범위 제외 (사용자 결정 3) |
| 초단시간(월 60시간 미만)·일용직의 4대보험·소득세가 다름 | `social_insurance` 플래그로 보험료만 끌 수 있고, 일용직은 범위 제외. **확인 필요**: 초단시간 근로자 기준 수치 |
| 일할 계산을 안 하므로 입사월·퇴사월 급여가 실제와 다름 | 범위 제외로 명시, 행 notes로 경고 |
| `industry`·`taxpayer_type` 허용값이 도구와 어긋날 위험 | 도구의 값 집합을 import해 CHECK·검증에 사용하고 테스트로 대조 |
| Modal 다중 컨테이너에서 데모 세션이 사라져 보임 | 데모 앱 최대 컨테이너 수 확인, 화면에 "데모 데이터는 잠시 뒤 초기화됩니다" 문구 (3단계) |
| 로컬 API가 인증 없음 + DNS 리바인딩 | `TrustedHostMiddleware`, CORS 미설정. 4단계 보안 검수에서 재확인 |
| 마이그레이션 실수로 데이터 손실 | 적용 전 백업 복사, 트랜잭션, 테스트 |
| SQLite 동시 쓰기 | 쓰기 락 + `BEGIN IMMEDIATE`, 로컬 단일 사용자 전제 |

### 확인 필요
- [ ] `check_minimum_wage` 호출 인자(월급에 산입되는 임금 범위)와 `tax_rates.value_added_ratios` 키 이름·2026년 최저임금 값 (구현 시 코드로 확인)
- [x] 근로기준법 제42조(3년 보존)·시행령 제22조(근로계약서·임금대장 포함) 원문 확인 (2026-12-17)
- [ ] 월 60시간 미만 초단시간 근로자의 4대보험 제외 기준
- [ ] Modal 데모 앱의 최대 컨테이너 수
- [ ] 상위 명세의 "422/400/404" 외에 이 명세가 409를 추가하는 점 (확정·삭제 충돌)

## 사용자가 결정할 사항 (2026-12-17 결정됨)
1. **확정 급여·계약서가 있는 직원 삭제 → 확인 후 삭제(권장안)**. 근로기준법 제42조·시행령 제22조(근로계약서·임금대장 3년 보존)를 원문으로 확인했다.
   확정 급여 행 **또는 저장된 계약서**가 있으면 `DELETE`는 409와 "3년 보존 의무" 안내를 돌려주고, `?force=true`일 때만 계약서·급여 기록까지 실제로 지운다.
   기록이 없는 직원은 바로 지운다. 화면(3단계)은 기본 동작으로 퇴사 처리(`termination_date`)를 권한다.
2. **확정 취소 → 이번 단계는 허용하지 않음(권장안)**. 3단계 화면에서 확정 전에 한 번 더 확인을 받는다.
3. **시급제 → 소정근로시간 기준 월 환산(권장안)**. 실근무시간 입력은 범위 제외.
