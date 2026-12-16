"""ERP 화면에서 쓰는 순수 함수 모음 (Streamlit 없이 테스트한다).

- 422 `fields` → 화면 문구 (라벨 사전)
- 직원·사업장 폼 값 ↔ API 본문 변환 (PUT은 전체 교체라 화면에 안 보이는 필드도 그대로 왕복)
- 직원 목록 표 행, 라벨 사전, KST 오늘 날짜

직원 데이터는 HTTP API로만 다루므로 app.store 같은 저장소 모듈은 불러오지 않는다.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta, timezone

KST = timezone(timedelta(hours=9))  # 컨테이너 시간대가 UTC여도 날짜가 어긋나지 않게 고정 오프셋을 쓴다

DAYS: tuple[str, ...] = ("월", "화", "수", "목", "금", "토", "일")

# 직원 API 본문의 모든 필드 (app.store.EMPLOYEE_COLUMNS와 같아야 한다. 테스트로 고정)
EMPLOYEE_FIELDS: tuple[str, ...] = (
    "name", "employment_type", "hire_date", "termination_date", "wage_type", "wage_amount", "weekly_hours",
    "work_days", "start_time", "end_time", "break_minutes", "workplace", "job_description", "pay_day",
    "contract_type", "end_date", "weekly_holiday", "pay_method", "social_insurance", "dependents", "children", "nontaxable",
)
BUSINESS_FIELDS: tuple[str, ...] = ("name", "address", "employee_count", "tax_type", "industry", "company_size")

DEFAULT_PAY_METHOD = "근로자 명의 예금통장에 입금"

EMPLOYMENT_TYPE_LABELS: dict[str, str] = {"employee": "직원", "part_time": "알바", "freelancer": "프리랜서"}
WAGE_TYPE_LABELS: dict[str, str] = {"monthly": "월급", "hourly": "시급"}
CONTRACT_TYPE_LABELS: dict[str, str] = {"permanent": "기간 정함 없음(무기)", "fixed_term": "기간제"}
TAX_TYPE_LABELS: dict[str, str] = {"general": "일반과세자", "simplified": "간이과세자"}
# 4대보험 고용안정 요율 구분 (app.tools.rates.EMPLOYMENT_STABILITY_RATES 키와 같아야 한다. 테스트로 고정)
COMPANY_SIZE_LABELS: dict[str, str] = {
    "under_150": "150인 미만",
    "150_plus_priority": "150인 이상 우선지원대상기업",
    "150_to_999": "150인 이상 1,000인 미만",
    "1000_plus_or_public": "1,000인 이상·국가·지자체",
}
# 간이과세 업종 (app.tools.tax_rates value_added_ratios 키). 모르는 키는 키 문자열 그대로 보여 준다
INDUSTRY_LABELS: dict[str, str] = {
    "retail_food": "소매업·음식점업",
    "manufacturing": "제조업·농임어업·소화물 운송",
    "lodging": "숙박업",
    "construction_transport_it_service": "건설·운수·정보통신·그 밖의 서비스업",
    "finance_professional_realestate": "금융·전문서비스·임대·부동산",
}

# 422 fields → 화면 라벨 (점 표기는 첫 마디로 찾는다)
FIELD_LABELS: dict[str, str] = {
    "name": "이름", "employment_type": "고용 형태", "hire_date": "입사일", "termination_date": "퇴사일",
    "wage_type": "임금 형태", "wage_amount": "임금(월급 또는 시급)", "dependents": "공제대상가족 수(본인 포함)",
    "children": "자녀 수", "nontaxable": "월 비과세액", "work_days": "근무 요일", "start_time": "출근 시각",
    "end_time": "퇴근 시각", "break_minutes": "휴게 시간(분)", "weekly_hours": "주 소정근로시간",
    "workplace": "근무 장소", "job_description": "업무 내용", "pay_day": "급여 지급일", "contract_type": "계약 형태",
    "end_date": "계약 종료일", "weekly_holiday": "주휴일", "pay_method": "지급 방법", "social_insurance": "4대보험 가입",
}
BUSINESS_FIELD_LABELS: dict[str, str] = {
    "name": "사업장 이름", "address": "주소", "employee_count": "상시 근로자 수", "tax_type": "과세 유형",
    "industry": "업종", "company_size": "사업장 규모",
}
UNKNOWN_FIELD = "(알 수 없는 항목)"

RETENTION_WARNING = (
    "근로기준법 제42조·시행령 제22조에 따라 근로계약서·임금대장은 3년간 보존해야 합니다. "
    "삭제 전에 급여대장 CSV와 계약서를 내려받아 두세요."
)
PII_HELP = "주민등록번호·계좌번호는 저장하지 않습니다."


def kst_today(now: datetime | None = None) -> date:
    """한국 시간 기준 오늘 날짜. now를 주면 그 시각(시간대 포함)을 KST로 바꿔 날짜를 낸다."""
    now = now or datetime.now(KST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    return now.astimezone(KST).date()


# ---------- 422 오류 문구 ----------
def field_messages(fields: list[dict] | None, labels: dict[str, str] | None = None) -> list[str]:
    """API 422 `fields` → 화면 문구 목록. '입사일: YYYY-MM-DD 형식이어야 합니다.' 식.

    - 점 표기(`work_days.0`)는 첫 마디로 라벨을 찾는다.
    - '(알 수 없는 항목)'·'body'·사전에 없는 필드는 필드 이름을 노출하지 않고 문구만 쓴다.
    - 같은 문구가 여러 번 오면 한 번만 보여 준다.
    """
    labels = FIELD_LABELS if labels is None else labels
    out: list[str] = []
    for item in fields or []:
        if not isinstance(item, dict):
            continue
        message = str(item.get("message") or "").strip() or "입력값을 확인하세요."
        field = str(item.get("field") or "")
        label = None if field in ("", "body", UNKNOWN_FIELD) else labels.get(field.split(".")[0])
        line = f"{label}: {message}" if label else message
        if line not in out:
            out.append(line)
    return out


# ---------- 표시용 ----------
def won(amount: object) -> str:
    """2800000 → '2,800,000원'. 숫자가 아니면 '-'."""
    if isinstance(amount, bool) or not isinstance(amount, int | float):
        return "-"
    return f"{round(amount):,}원"


def wage_label(employee: dict) -> str:
    """'월급 2,800,000원' / '시급 11,000원'. 프리랜서는 '월 보수 …'."""
    amount = won(employee.get("wage_amount"))
    if employee.get("employment_type") == "freelancer":
        return f"월 보수 {amount}"
    return f"{WAGE_TYPE_LABELS.get(employee.get('wage_type', ''), '')} {amount}".strip()


def is_retired(employee: dict, today: date | None = None) -> bool:
    """퇴사일이 있고 그 날이 오늘 이전·당일이면 퇴사. 미래 퇴사일은 '퇴사 예정'으로 본다."""
    end = employee.get("termination_date")
    return bool(end) and end <= (today or kst_today()).isoformat()


def status_label(employee: dict, today: date | None = None) -> str:
    """재직 / 퇴사 / 퇴사 예정 (색만으로 구분하지 않도록 항상 글자로)."""
    if not employee.get("termination_date"):
        return "재직"
    return "퇴사" if is_retired(employee, today) else "퇴사 예정"


def employee_rows(employees: list[dict], today: date | None = None) -> list[dict]:
    """직원 목록 표의 행. 재직자 먼저, 같은 상태끼리는 등록 순서."""
    ordered = sorted(employees, key=lambda e: (is_retired(e, today), e.get("id", 0)))
    return [
        {
            "id": e.get("id"),
            "이름": e.get("name", ""),
            "유형": EMPLOYMENT_TYPE_LABELS.get(e.get("employment_type", ""), "-"),
            "임금": wage_label(e),
            "입사일": e.get("hire_date") or "-",
            "상태": status_label(e, today),
        }
        for e in ordered
    ]


def work_summary(employee: dict) -> str:
    """'월·화·수·목·금 09:00~18:00 (휴게 60분) · 주 40시간'. 정보가 없으면 '근무 시간 미입력'."""
    parts = []
    days = employee.get("work_days") or []
    if days:
        parts.append("·".join(days))
    if employee.get("start_time") and employee.get("end_time"):
        parts.append(f"{employee['start_time']}~{employee['end_time']} (휴게 {employee.get('break_minutes') or 0}분)")
    text = " ".join(parts) or "근무 시간 미입력"
    hours = employee.get("weekly_hours")
    if isinstance(hours, int | float) and not isinstance(hours, bool):
        text += f" · 주 {hours:g}시간"
    return text


def count_active(employees: list[dict], today: date | None = None) -> int:
    """재직 중인 직원 수 (퇴사일이 지난 직원 제외)."""
    return sum(1 for e in employees if not is_retired(e, today))


# ---------- 직원 폼 ↔ API ----------
def _parse_time(value: str | None) -> time | None:
    try:
        return datetime.strptime(value, "%H:%M").time() if value else None
    except ValueError:
        return None


def _parse_date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def default_employee(today: date | None = None) -> dict:
    """새 직원 폼의 기본 API 값 (서버 기본값과 같다)."""
    return {
        "name": "", "employment_type": "employee", "hire_date": (today or kst_today()).isoformat(),
        "termination_date": None, "wage_type": "monthly", "wage_amount": 2_500_000, "weekly_hours": None,
        "work_days": ["월", "화", "수", "목", "금"], "start_time": "09:00", "end_time": "18:00", "break_minutes": 60,
        "workplace": None, "job_description": None, "pay_day": None, "contract_type": "permanent", "end_date": None,
        "weekly_holiday": None, "pay_method": DEFAULT_PAY_METHOD, "social_insurance": True,
        "dependents": 1, "children": 0, "nontaxable": 0,
    }


def employee_to_form(employee: dict | None, today: date | None = None) -> dict:
    """API 직원 → 폼 값. 날짜·시각은 date·time 객체로, 숫자는 그대로.

    주 소정근로시간: 요일·시각이 모두 있으면 '자동'(서버가 다시 계산), 없으면 저장값을 '직접 입력'으로 연다.
    """
    base = default_employee(today)
    data = {**base, **{k: v for k, v in (employee or {}).items() if k in EMPLOYEE_FIELDS}}
    has_schedule = bool(data.get("work_days")) and bool(data.get("start_time")) and bool(data.get("end_time"))
    hours = data.get("weekly_hours")
    manual = employee is not None and not has_schedule and hours is not None
    return {
        "name": data.get("name") or "",
        "employment_type": data["employment_type"],
        "hire_date": _parse_date(data.get("hire_date")) or (today or kst_today()),
        "termination_date": _parse_date(data.get("termination_date")),
        "wage_type": data["wage_type"],
        "wage_amount": int(data.get("wage_amount") or 0),
        "weekly_hours_manual": manual,
        "weekly_hours": float(hours) if hours is not None else 40.0,
        "work_days": list(data.get("work_days") or []),
        "has_times": bool(data.get("start_time") and data.get("end_time")),
        "start_time": _parse_time(data.get("start_time")) or time(9, 0),
        "end_time": _parse_time(data.get("end_time")) or time(18, 0),
        "break_minutes": int(data.get("break_minutes") or 0),
        "workplace": data.get("workplace") or "",
        "job_description": data.get("job_description") or "",
        "pay_day": data.get("pay_day"),
        "contract_type": data.get("contract_type") or "permanent",
        "end_date": _parse_date(data.get("end_date")),
        "weekly_holiday": data.get("weekly_holiday"),
        "pay_method": data.get("pay_method") or DEFAULT_PAY_METHOD,
        "social_insurance": bool(data.get("social_insurance", True)),
        "dependents": int(data.get("dependents") or 1),
        "children": int(data.get("children") or 0),
        "nontaxable": int(data.get("nontaxable") or 0),
    }


def _text_or_none(value: object) -> str | None:
    text = str(value or "").strip()
    return text or None


def _iso(value: object) -> str | None:
    return value.isoformat() if isinstance(value, date) else (_text_or_none(value))


def _hhmm(value: object) -> str | None:
    return value.strftime("%H:%M") if isinstance(value, time) else _text_or_none(value)


def form_to_employee(form: dict, original: dict | None = None) -> dict:
    """폼 값 → 직원 API 본문 (POST·PUT 공용).

    - PUT은 전체 교체라 원래 값(original)의 모든 필드를 바탕에 깔고 폼 값을 덮는다 (화면에 안 보이는 필드 유지).
    - 빈 선택 항목은 null, 시각은 'HH:MM', 날짜는 'YYYY-MM-DD'.
    - 프리랜서: 임금 형태는 월급으로 고정, 근무·가족·계약서 칸은 화면에 없으므로 원래 값 유지.
    - 주 소정근로시간: '직접 입력'일 때만 값을 보내고, 아니면 null(서버가 요일·시간으로 계산).
    """
    base = default_employee()
    body = {**base, **{k: v for k, v in (original or {}).items() if k in EMPLOYEE_FIELDS}}
    freelancer = form.get("employment_type") == "freelancer"
    body.update({
        "name": str(form.get("name") or "").strip(),
        "employment_type": form.get("employment_type", body["employment_type"]),
        "hire_date": _iso(form.get("hire_date")),
        "termination_date": _iso(form.get("termination_date")),
        "wage_type": "monthly" if freelancer else form.get("wage_type", body["wage_type"]),
        "wage_amount": int(form.get("wage_amount") or 0),
    })
    if not freelancer:
        has_times = bool(form.get("has_times"))
        body.update({
            "work_days": [d for d in DAYS if d in (form.get("work_days") or [])],
            "start_time": _hhmm(form.get("start_time")) if has_times else None,
            "end_time": _hhmm(form.get("end_time")) if has_times else None,
            "break_minutes": int(form.get("break_minutes") or 0) if has_times else 0,
            "weekly_hours": float(form["weekly_hours"]) if form.get("weekly_hours_manual") and form.get("weekly_hours") else None,
            "dependents": int(form.get("dependents") or 1),
            "children": int(form.get("children") or 0),
            # 비과세는 월급제만 입력한다. 시급제로 바꾸면 0으로 둔다
            "nontaxable": int(form.get("nontaxable") or 0) if body["wage_type"] == "monthly" else 0,
            "workplace": _text_or_none(form.get("workplace")),
            "job_description": _text_or_none(form.get("job_description")),
            "pay_day": int(form["pay_day"]) if form.get("pay_day") else None,
            "contract_type": form.get("contract_type") or "permanent",
            "weekly_holiday": form.get("weekly_holiday") or None,
            "pay_method": _text_or_none(form.get("pay_method")) or DEFAULT_PAY_METHOD,
            "social_insurance": bool(form.get("social_insurance", True)),
        })
        body["end_date"] = _iso(form.get("end_date")) if body["contract_type"] == "fixed_term" else None
    else:
        body["weekly_hours"] = None if body.get("work_days") and body.get("start_time") else body.get("weekly_hours")
    return {k: body.get(k) for k in EMPLOYEE_FIELDS}


def precheck_employee(body: dict) -> list[str]:
    """서버에 보내기 전 화면에서만 하는 최소 확인 (검증 규칙은 서버가 한다): 이름 비어 있음·입사일 없음."""
    errors = []
    if not str(body.get("name") or "").strip():
        errors.append("이름: 이름을 입력하세요.")
    if not body.get("hire_date"):
        errors.append("입사일: 입사일을 고르세요.")
    if body.get("employment_type") == "freelancer" and body.get("wage_type") == "hourly":
        errors.append("임금 형태: 프리랜서는 월 보수액만 입력합니다.")
    return errors


def retire_body(employee: dict, termination: date | str) -> dict:
    """퇴사 처리용 PUT 본문: 저장된 모든 필드 + termination_date.

    요일·시각이 있는 직원은 weekly_hours를 null로 보내 서버가 다시 계산하게 한다 (옛 값 고정 방지).
    """
    body = {k: employee.get(k) for k in EMPLOYEE_FIELDS}
    body["termination_date"] = termination.isoformat() if isinstance(termination, date) else termination
    if body.get("work_days") and body.get("start_time") and body.get("end_time"):
        body["weekly_hours"] = None
    return body


# ---------- 사업장 폼 ↔ API ----------
def business_to_form(business: dict | None) -> dict:
    """GET /business 응답 → 폼 값. 미등록(configured:false)이면 빈 폼."""
    b = business if business and business.get("configured") else {}
    return {
        "name": b.get("name") or "",
        "address": b.get("address") or "",
        "employee_count": int(b.get("employee_count") or 0),
        "tax_type": b.get("tax_type") or "general",
        "industry": b.get("industry"),
        "company_size": b.get("company_size") or "under_150",
    }


def form_to_business(form: dict) -> dict:
    """사업장 폼 → PUT /business 본문 (전체 교체). 업종은 간이과세자만 보낸다."""
    simplified = form.get("tax_type") == "simplified"
    return {
        "name": str(form.get("name") or "").strip(),
        "address": str(form.get("address") or "").strip(),
        "employee_count": int(form.get("employee_count") or 0),
        "tax_type": form.get("tax_type") or "general",
        "industry": (form.get("industry") or None) if simplified else None,
        "company_size": form.get("company_size") or "under_150",
    }


def industry_label(key: str | None) -> str:
    """업종 키 → 한글 라벨. 모르는 키는 키 그대로."""
    return INDUSTRY_LABELS.get(key or "", key or "-")


# ---------- 직원 삭제 (2단 확인) ----------
PAYROLL_MONTHS: tuple[str, ...] = tuple(f"2026-{m:02d}" for m in range(3, 13))  # 급여 계산 범위 (D4)


def retention_message(server_message: str) -> str:
    """409 서버 문구에서 API 사용법 문장(?force=true 안내)만 빼고 그대로 쓴다."""
    sentences = [s.strip() for s in server_message.replace(". ", ".\n").splitlines() if s.strip()]
    return " ".join(s for s in sentences if "force" not in s)


def finalized_months(payrolls: list[dict], employee_id: int) -> list[str]:
    """GET /payroll/{ym} 응답들 → 이 직원의 확정 급여가 있는 달 목록."""
    months = []
    for p in payrolls:
        if not isinstance(p, dict):
            continue
        if any(r.get("employee_id") == employee_id and r.get("status") == "finalized" for r in p.get("rows") or []):
            months.append(p.get("year_month", ""))
    return months
