"""ERP 화면에서 쓰는 순수 함수 모음 (Streamlit 없이 테스트한다).

- 422 `fields` → 화면 문구 (라벨 사전)
- 직원·사업장 폼 값 ↔ API 본문 변환 (PUT은 전체 교체라 화면에 안 보이는 필드도 그대로 왕복)
- 직원 목록 표 행, 라벨 사전, KST 오늘 날짜
- 급여대장 표·합계·CSV(수식 주입 방어), 확정 확인 월 검증, 계약서 이력 표

직원 데이터는 HTTP API로만 다루므로 app.store 같은 저장소 모듈은 불러오지 않는다.
"""
from __future__ import annotations

import csv
import io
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


# ---------- 급여대장 ----------
PAYROLL_STATUS_LABELS: dict[str, str] = {"none": "계산 전", "draft": "미확정", "finalized": "확정"}
# 서버 문구 (app.payroll_service와 같아야 한다. 테스트로 고정). 409 두 종류를 구분하는 데 쓴다
STALE_MESSAGE = "계산 뒤에 직원 정보가 바뀌었습니다. 다시 계산하세요."
ALREADY_FINALIZED_HINT = "이미 확정"
INSURANCE_LABELS: dict[str, str] = {
    "pension": "국민연금", "health": "건강보험", "long_term_care": "장기요양", "employment": "고용보험",
}
CSV_FORMULA_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")
PAYROLL_CSV_COLUMNS: tuple[str, ...] = (
    "연월", "이름", "고용 형태", "지급액", "비과세", "국민연금", "건강보험", "장기요양", "고용보험", "소득세", "지방소득세",
    "공제합계", "실수령액", "사업주 4대보험", "상태", "기준연도", "간이세액표 적용일",
)


def is_payroll_month(year_month: object) -> bool:
    """급여 계산 범위(2026-03~2026-12)의 'YYYY-MM'인지."""
    return isinstance(year_month, str) and year_month in PAYROLL_MONTHS


def default_payroll_month(today: date | None = None) -> str:
    """이번 달을 계산 범위에 맞춘 값. 3월 전이면 2026-03, 2027년 이후면 2026-12."""
    ym = (today or kst_today()).strftime("%Y-%m")
    return min(max(ym, PAYROLL_MONTHS[0]), PAYROLL_MONTHS[-1])


def month_label(year_month: str) -> str:
    """'2026-03' → '2026년 3월'. 형식이 다르면 그대로."""
    try:
        year, month = year_month.split("-")
        return f"{int(year)}년 {int(month)}월"
    except (AttributeError, ValueError):
        return str(year_month)


def confirm_month_ok(typed: object, year_month: str) -> bool:
    """확정 대화상자: 사용자가 입력한 달이 확정할 달과 정확히 같은지 (공백·다른 표기 허용 안 함)."""
    return isinstance(typed, str) and is_payroll_month(year_month) and typed == year_month


def finalize_conflict_kind(message: str) -> str:
    """확정 409 문구 → 'stale'(계산 뒤 직원 정보 바뀜) / 'finalized'(이미 확정) / 'other'."""
    if message == STALE_MESSAGE or "바뀌었습니다" in message:
        return "stale"
    if ALREADY_FINALIZED_HINT in message:
        return "finalized"
    return "other"


def _amount(row: dict, key: str) -> int:
    value = row.get(key)
    return int(value) if isinstance(value, int | float) and not isinstance(value, bool) else 0


def payroll_totals(payroll: dict | None) -> dict[str, int] | None:
    """화면 숫자 카드: 실수령·공제·사업주 4대보험·인건비 합계. 서버 totals를 그대로 쓰고 공제 합계만 행 합으로 낸다.

    인건비(labor_cost) = 지급액 합계 + 사업주 4대보험 합계 (서버 값). 행이 없으면 None.
    """
    totals = (payroll or {}).get("totals")
    rows = (payroll or {}).get("rows") or []
    if not totals or not rows:
        return None
    return {
        "net_pay": _amount(totals, "net_pay"),
        "deduction": sum(_amount(r, "total_deduction") for r in rows),
        "employer_insurance": _amount(totals, "employer_insurance"),
        "labor_cost": _amount(totals, "labor_cost"),
        "gross_pay": _amount(totals, "gross_pay"),
        "count": len(rows),
    }


def payroll_table_rows(rows: list[dict]) -> list[dict]:
    """급여 표 행 (금액은 '1,234원' 문자열 — 천 단위 쉼표·원 단위를 항상 붙인다). 핵심 4열이 앞에 온다."""
    out = []
    for r in rows:
        freelancer = r.get("employment_type") == "freelancer"
        out.append({
            "이름": r.get("employee_name") or f"(삭제된 직원 #{r.get('employee_id')})",
            "지급액": won(r.get("gross_pay")),
            "공제 합계": won(r.get("total_deduction")),
            "실수령액": won(r.get("net_pay")),
            "4대보험": "해당 없음" if freelancer else won(r.get("insurance_employee")),
            "소득세": won(r.get("income_tax")),
            "지방소득세": won(r.get("local_income_tax")),
            "사업주 4대보험": "해당 없음" if freelancer else won(r.get("employer_insurance")),
            "유형": EMPLOYMENT_TYPE_LABELS.get(r.get("employment_type") or "", "-"),
        })
    return out


def payroll_detail_lines(row: dict) -> list[str]:
    """직원별 계산 근거(expander) 줄: 4대보험 항목·소득세·지방소득세·사업주 부담."""
    if row.get("employment_type") == "freelancer":
        return [
            "4대보험 해당 없음, 원천징수 3.3%",
            f"소득세(3%) {won(row.get('income_tax'))} · 지방소득세(0.3%) {won(row.get('local_income_tax'))}",
        ]
    detail = row.get("insurance_detail") or {}
    parts = [f"{label} {won(detail.get(key, 0))}" for key, label in INSURANCE_LABELS.items()]
    lines = [
        f"근로자 4대보험 {won(row.get('insurance_employee'))} ({' · '.join(parts)})",
        f"소득세 {won(row.get('income_tax'))} · 지방소득세 {won(row.get('local_income_tax'))}",
        f"사업주 4대보험 부담 {won(row.get('employer_insurance'))}",
    ]
    if _amount(row, "nontaxable"):
        lines.insert(0, f"비과세 {won(row.get('nontaxable'))} 포함")
    return lines


def skipped_rows(skipped: list[dict] | None, employees: list[dict]) -> list[dict]:
    """서버 skipped(employee_id·사유) → 이름을 붙인 목록. 서버가 이름을 넣지 않으므로 직원 목록에서 찾는다."""
    names = {e.get("id"): e.get("name") for e in employees}
    return [
        {"employee_id": s.get("employee_id"), "name": names.get(s.get("employee_id")) or "(삭제된 직원)",
         "reason": str(s.get("reason") or "")}
        for s in skipped or [] if isinstance(s, dict)
    ]


def csv_safe(value: object) -> object:
    """CSV 수식 주입 방어: 문자열이 = + - @ 탭 CR로 시작하면 앞에 '를 붙인다. 숫자는 그대로."""
    if isinstance(value, str) and value.startswith(CSV_FORMULA_PREFIXES):
        return "'" + value
    return value


def payroll_csv(payroll: dict) -> bytes:
    """급여대장 CSV (UTF-8 BOM, 엑셀 한글 호환). 금액은 쉼표 없는 정수, 행 수 = 표시된 직원 수."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(PAYROLL_CSV_COLUMNS)
    ym = str(payroll.get("year_month") or "")
    for r in payroll.get("rows") or []:
        detail = r.get("insurance_detail") or {}
        writer.writerow([csv_safe(v) for v in (
            ym,
            r.get("employee_name") or f"(삭제된 직원 #{r.get('employee_id')})",
            EMPLOYMENT_TYPE_LABELS.get(r.get("employment_type") or "", "-"),
            _amount(r, "gross_pay"), _amount(r, "nontaxable"),
            *(_amount(detail, key) for key in INSURANCE_LABELS),
            _amount(r, "income_tax"), _amount(r, "local_income_tax"), _amount(r, "total_deduction"),
            _amount(r, "net_pay"), _amount(r, "employer_insurance"),
            PAYROLL_STATUS_LABELS.get(str(r.get("status")), str(r.get("status") or "")),
            r.get("tax_year") or "", r.get("table_effective_from") or "",
        )])
    return ("﻿" + buffer.getvalue()).encode("utf-8")


def payroll_filename(year_month: str, status: str) -> str:
    """확정이면 '급여대장_2026-03.csv', 아니면 '급여대장_2026-03_미확정.csv'."""
    return f"급여대장_{year_month}.csv" if status == "finalized" else f"급여대장_{year_month}_미확정.csv"


# ---------- 계약서함 ----------
FREELANCER_CONTRACT_NOTICE = "프리랜서는 근로계약서 대상이 아닙니다 (근로자성 위험은 AI 상담에서 확인하세요)."
CONTRACT_RETENTION_NOTE = "근로계약서는 3년간 보존해야 합니다 (근로기준법 제42조·시행령 제22조). 삭제하면 되돌릴 수 없습니다."
# 계약서 도구 missing_fields 중 사업장 정보에서 채우는 항목 (app.tools.contract.REQUIRED 라벨)
BUSINESS_MISSING_FIELDS: tuple[str, ...] = ("사업장(사업주) 이름", "상시 근로자 수(이번에 뽑는 직원 포함, 사장님 제외)")


def contract_candidates(employees: list[dict], today: date | None = None) -> list[dict]:
    """계약서 직원 선택지 순서: 재직 중 근로자·알바 → 퇴사자 → 프리랜서(선택은 되지만 만들 수 없음)."""
    def rank(e: dict) -> tuple[int, int]:
        if e.get("employment_type") == "freelancer":
            return (2, e.get("id", 0))
        return (1 if is_retired(e, today) else 0, e.get("id", 0))
    return sorted(employees, key=rank)


def candidate_label(employee: dict, today: date | None = None) -> str:
    """'김하늘 · 직원 · 재직'."""
    kind = EMPLOYMENT_TYPE_LABELS.get(employee.get("employment_type", ""), "-")
    return f"{employee.get('name', '')} · {kind} · {status_label(employee, today)}"


def created_label(created_at: object) -> str:
    """'2026-12-16T14:03:22+09:00' → '2026-12-16 14:03'. 형식이 다르면 그대로."""
    text = str(created_at or "")
    try:
        return datetime.fromisoformat(text).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return text or "-"


def contract_rows(contracts: list[dict]) -> list[dict]:
    """계약서 이력 표 행. 최신순(id 큰 것 먼저)."""
    ordered = sorted((c for c in contracts if isinstance(c, dict)), key=lambda c: c.get("id", 0), reverse=True)
    return [
        {
            "id": c.get("id"),
            "작성 시각": created_label(c.get("created_at")),
            "직원": c.get("employee_name") or "(삭제된 직원)",
            "계약 형태": CONTRACT_TYPE_LABELS.get(c.get("contract_type") or "", "-"),
        }
        for c in ordered
    ]


def missing_needs_business(missing_fields: list[str] | None) -> bool:
    """부족한 항목 중 사업장 정보에서 채울 것이 있는지 (사업주 이름·상시 근로자 수)."""
    return any(m in BUSINESS_MISSING_FIELDS for m in missing_fields or [])


def infer_skipped(employees: list[dict], rows: list[dict], year_month: str) -> list[dict]:
    """GET /payroll 응답에는 skipped가 없으므로, 새로고침 뒤에도 '계산하지 않은 직원'을 보이려고 사유를 다시 찾는다.

    입사일·퇴사일로 알 수 있는 사유만 쓰고, 그 밖(계산 뒤 등록 등)은 '다시 계산하면 반영'으로 안내한다.
    """
    first, last = f"{year_month}-01", f"{year_month}-31"  # 문자열 비교라 31일이 없는 달도 맞다
    done = {r.get("employee_id") for r in rows}
    out = []
    for e in employees:
        if e.get("id") in done:
            continue
        if (e.get("hire_date") or "") > last:
            reason = "입사 전"
        elif e.get("termination_date") and e["termination_date"] < first:
            reason = "퇴사 후"
        else:
            reason = "계산에 들어가지 않음 (다시 계산하면 반영)"
        out.append({"employee_id": e.get("id"), "name": e.get("name") or "", "reason": reason})
    return out


# ---------- 세무 일정·대시보드 (3-3) ----------
TAX_CALENDAR_RANGES: tuple[int, ...] = (1, 3, 6, 12)  # 세무 일정 조회 범위(개월)
HOLIDAY_GAP_HINT = "공휴일 목록"  # 도구 notes 중 '공휴일 목록 범위 밖' 안내를 알아보는 말 (app.tools.tax_calendar.HOLIDAY_GAP_NOTE)


def d_day(target: object, today: date | None = None) -> int | None:
    """기한까지 남은 날 수 (KST 오늘 기준). 0이면 오늘, 음수면 지난 날. 날짜가 아니면 None."""
    try:
        day = target if isinstance(target, date) else date.fromisoformat(str(target))
    except ValueError:
        return None
    return (day - (today or kst_today())).days


def d_day_label(days: int | None) -> str:
    """0 → '오늘', 3 → 'D-3', -2 → '2일 지남'. 알 수 없으면 '-'."""
    if days is None:
        return "-"
    if days == 0:
        return "오늘"
    return f"D-{days}" if days > 0 else f"{-days}일 지남"


def date_label(value: object) -> str:
    """'2026-12-10' → '12월 10일 (목)'. 형식이 다르면 그대로."""
    try:
        day = date.fromisoformat(str(value))
    except ValueError:
        return str(value or "-")
    return f"{day.month}월 {day.day}일 ({DAYS[day.weekday()]})"


def _active(employees: list[dict] | None, today: date | None) -> list[dict]:
    return [e for e in employees or [] if isinstance(e, dict) and not is_retired(e, today)]


def tax_calendar_args(business: dict | None, employees: list[dict] | None, months_ahead: int = 3,
                      today: date | None = None, **overrides: object) -> dict:
    """POST /tools/tax_calendar 인자. 사업장 과세 유형·재직 직원 유형으로 채우고, 화면에서 고친 값(overrides)이 우선한다.

    - taxpayer_type: 사업장 정보의 general/simplified. 모르면 넣지 않는다 (도구가 일반·간이를 모두 보여 준다).
    - has_employees: 재직 중인 근로자·알바가 있는지. has_freelancers: 재직 중인 프리랜서가 있는지.
    - overrides 값이 None이면 무시한다. taxpayer_type="unknown"은 '모름'(인자 생략)으로 본다.
    """
    active = _active(employees, today)
    tax_type = (business or {}).get("tax_type") if (business or {}).get("configured", True) else None
    args: dict = {
        "months_ahead": months_ahead,
        "has_employees": any(e.get("employment_type") != "freelancer" for e in active),
        "has_freelancers": any(e.get("employment_type") == "freelancer" for e in active),
    }
    if tax_type in TAX_TYPE_LABELS:
        args["taxpayer_type"] = tax_type
    for key, value in overrides.items():
        if value is None:
            continue
        if key == "taxpayer_type":
            args.pop("taxpayer_type", None)
            if value in TAX_TYPE_LABELS:
                args["taxpayer_type"] = value
        else:
            args[key] = value
    return args


def upcoming_events(events: list[dict] | None, today: date | None = None, limit: int | None = None) -> list[dict]:
    """오늘(KST) 이후 기한만 날짜순으로. 각 항목에 days(D-day 숫자)를 붙인다."""
    today = today or kst_today()
    out = []
    for e in events or []:
        if not isinstance(e, dict):
            continue
        days = d_day(e.get("date"), today)
        if days is not None and days >= 0:
            out.append({**e, "days": days})
    out.sort(key=lambda e: (e["date"], e.get("title", "")))
    return out[:limit] if limit else out


def group_events_by_month(events: list[dict]) -> list[tuple[str, list[dict]]]:
    """[('2026년 12월', [...]), ('2027년 1월', [...])] — 날짜순 목록을 달별로 묶는다 (순서 유지)."""
    groups: list[tuple[str, list[dict]]] = []
    for e in events:
        label = month_label(str(e.get("date", ""))[:7])
        if groups and groups[-1][0] == label:
            groups[-1][1].append(e)
        else:
            groups.append((label, [e]))
    return groups


def shifted_note(event: dict) -> str | None:
    """기한이 토·일·공휴일이라 미뤄졌으면 '원래 기한 1월 10일 (토) → 주말·공휴일이라 다음 영업일로 이월'."""
    if not event.get("shifted"):
        return None
    return f"원래 기한 {date_label(event.get('original_date'))} → 주말·공휴일이라 다음 영업일로 이월"


def split_notes(notes: list[str] | None) -> tuple[list[str], list[str]]:
    """도구 안내를 (공휴일 목록 범위 밖 안내, 나머지)로 나눈다. 범위 밖 안내는 목록 위에 먼저 보인다."""
    gap, other = [], []
    for n in notes or []:
        text = str(n)
        (gap if HOLIDAY_GAP_HINT in text and "범위 밖" in text else other).append(text)
    return gap, other


def employees_without_contract(employees: list[dict] | None, contracts: list[dict] | None,
                               today: date | None = None) -> list[dict]:
    """계약서 미작성: 재직 중인 근로자·알바 중 저장된 계약서가 한 건도 없는 직원 (프리랜서·퇴사자 제외)."""
    written = {c.get("employee_id") for c in contracts or [] if isinstance(c, dict)}
    return [e for e in _active(employees, today)
            if e.get("employment_type") != "freelancer" and e.get("id") not in written]


def payroll_months_until(today: date | None = None) -> list[str]:
    """대시보드에서 확인할 급여 달: 2026-03부터 이번 달까지 (2027년 이후면 2026-12까지)."""
    last = default_payroll_month(today)
    return [ym for ym in PAYROLL_MONTHS if ym <= last]


def unfinalized_months(payrolls: list[dict] | None) -> list[str]:
    """계산했지만 아직 확정하지 않은(draft) 달 목록 (오래된 달부터)."""
    return sorted(p["year_month"] for p in payrolls or []
                  if isinstance(p, dict) and p.get("status") == "draft" and is_payroll_month(p.get("year_month")))


# ---------- AI 상담: 등록 정보 사용 배지 ----------
# app.employee_context가 채우는 도구 인자 이름 → 화면 라벨 (테스트로 사전 범위를 고정)
EMPLOYEE_ARG_LABELS: dict[str, str] = {
    "monthly_wage": "월급", "nontaxable": "비과세액", "dependents": "가족 수", "children": "자녀 수",
    "company_size": "사업장 규모", "weekly_hours": "주 근로시간", "hourly_wage": "시급", "employees": "근로자 수",
    "service_months": "근속 기간", "start_date": "입사일", "last_work_date": "마지막 근무일", "payment": "지급액",
}


def context_badge(used: object) -> str | None:
    """/chat 응답 employee_context_used → '등록 정보 사용: 월급·가족 수·자녀 수'. 쓴 필드가 없으면 None.

    모르는 인자 이름은 화면에 노출하지 않는다 (내부 이름 대신 라벨만).
    """
    if not isinstance(used, dict):
        return None
    labels: list[str] = []
    for name in used.get("fields") or []:
        label = EMPLOYEE_ARG_LABELS.get(str(name))
        if label and label not in labels:
            labels.append(label)
    return f"등록 정보 사용: {'·'.join(labels)}" if labels else None


def context_note(used: object) -> str | None:
    """/chat 응답 employee_context_used의 note (예: 같은 이름이 여러 명). 없으면 None."""
    note = used.get("note") if isinstance(used, dict) else None
    return note if isinstance(note, str) and note.strip() else None


def stat_size(value: str) -> str:
    """숫자 카드 값 길이 단계 (style.css가 카드 폭에 맞춰 글자를 줄인다). '' / 'long' / 'xlong' / 'xxlong'.

    '4,583,800원'(10자)처럼 긴 금액이 4칸 카드에서 '4,583,80…'로 잘리지 않게 한다.
    """
    n = len(value)
    if n <= 8:
        return ""
    if n <= 10:
        return "long"
    return "xlong" if n <= 12 else "xxlong"
