"""채팅 화면에서 쓰는 순수 함수 모음 (Streamlit 없이 테스트할 수 있게 화면 코드와 분리한다).

- 계산 도구 결과(tool_calls)를 금액 카드용 숫자로 정리한다
- 답변의 근거 조문 목록을 모은다
- 데모 세션 질문 한도, 백엔드별 안내 문구를 정한다
"""
from __future__ import annotations

from dataclasses import dataclass, field

MAX_CARDS = 3  # 한 답변에 금액 카드를 너무 많이 쌓지 않는다
SOURCE_PREVIEW_CHARS = 280  # 근거 조문 원문 미리보기 길이


@dataclass
class ResultCard:
    """금액 카드 하나. metrics: (이름, 값) 목록, ok: False면 위반·대상 아님처럼 주의가 필요한 결과"""

    metrics: list[tuple[str, str]] = field(default_factory=list)
    caption: str = ""
    ok: bool = True


@dataclass
class LegalSource:
    """접어 두는 근거 조문 하나. title: '근로기준법 제55조' 같은 머리, text: 원문 일부(없으면 빈 문자열)"""

    title: str
    text: str = ""


def won(amount: object) -> str:
    """41280 → '41,280원'. 숫자가 아니면 빈 문자열."""
    if isinstance(amount, bool) or not isinstance(amount, int | float):
        return ""
    return f"{round(amount):,}원"


def won_floor(amount: object) -> str:
    """환산 시급처럼 반올림하면 위반이 가려지는 값은 원 단위로 내린다 (10,319.62 → '10,319원')."""
    if isinstance(amount, bool) or not isinstance(amount, int | float):
        return ""
    return f"{int(amount):,}원"


def _positive(amount: object) -> bool:
    return isinstance(amount, int | float) and not isinstance(amount, bool) and amount > 0


def _card(tool: str, r: dict) -> ResultCard | None:
    """도구 하나의 결과를 카드로 바꾼다. 보여줄 숫자가 없으면 None."""
    if tool == "weekly_holiday_pay":
        if r.get("eligible"):
            if _positive(r.get("weekly_holiday_pay")):
                return ResultCard([("주휴수당 (1주)", won(r["weekly_holiday_pay"]))], r.get("explanation", ""))
            return ResultCard([("주휴수당", "지급 대상")], "금액은 시급을 알려주면 계산됩니다.")  # 시급 0 → '대상 아님'과 모순 방지 (QA)
        return ResultCard([("주휴수당", "대상 아님")], r.get("reason", ""), ok=False)
    if tool == "check_minimum_wage":
        # 환산 시급은 내림: 10,319.62원을 10,320원으로 반올림하면 위반이 가려진다 (QA)
        rate = f"환산 시급 {won_floor(r.get('effective_hourly'))} · 올해 최저 {won(r.get('minimum_hourly'))}"
        if _positive(r.get("minimum_monthly")) and r.get("monthly_hours"):  # '최저 월급 얼마?' 질문에 바로 답이 보이게
            rate += f" · 최저 월급 {won(r['minimum_monthly'])} (월 {r['monthly_hours']}시간)"
        if r.get("compliant"):
            return ResultCard([("최저임금", "지키고 있어요")], rate)
        return ResultCard([("최저임금 부족분 (월)", won(r.get("shortfall_monthly")))], rate, ok=False)
    if tool == "social_insurance":
        employee, employer = r.get("employee") or {}, r.get("employer") or {}
        if not isinstance(employee, dict) or not isinstance(employer, dict):
            return None
        return ResultCard(
            [("근로자 부담 (월)", won(employee.get("total"))), ("사업주 부담 (월)", won(employer.get("total")))],
            f"보험료 기준 소득 {won(r.get('taxable_base'))}",
        )
    if tool == "overtime_pay":
        if not _positive(r.get("total")):
            return None
        # 5인 미만은 가산이 없어 기본 시급분만 나온다: '수당'으로 읽히지 않게 라벨을 바꾼다 (QA)
        label = "연장·야간·휴일 수당 합계" if r.get("applies_premium", True) else "추가 근로 임금 (가산 없음)"
        return ResultCard([(label, won(r.get("total")))], r.get("explanation", ""))
    if tool == "severance_pay":
        if r.get("eligible") is None:  # 근속 기간을 몰라 일반 규칙만 안내한 경우
            return None
        if r.get("eligible"):
            if _positive(r.get("severance_pay")):
                return ResultCard([("퇴직금", won(r.get("severance_pay")))], r.get("explanation", ""))
            # 임금을 몰라 0원이 온 경우 '퇴직금 0원'으로 읽히지 않게 글자로 보여준다 (QA 심각)
            return ResultCard([("퇴직금", "지급 대상")], "금액은 최근 3개월 임금을 알려주면 계산됩니다.")
        return ResultCard([("퇴직금", "지급 대상 아님")], r.get("reason", ""), ok=False)
    if tool == "net_pay":
        return ResultCard(
            [("실수령액 (월)", won(r.get("net_pay"))), ("세금·보험 공제", won(r.get("total_deduction")))],
            f"{r.get('explanation', '')} · {r.get('basis_label', '')}",
        )
    if tool == "freelancer_withholding":
        if r.get("rate_status") == "changed_2027":
            return ResultCard([("원천징수", "2027년 세율 변경")], " ".join(r.get("warnings") or []), ok=False)
        risk = r.get("worker_risk") or {}
        high = isinstance(risk, dict) and risk.get("level") == "high"
        caption = risk.get("message", "") if high else r.get("explanation", "")
        return ResultCard([("원천징수 3.3%", won(r.get("total_withholding"))), ("실지급액", won(r.get("net_payment")))], caption, ok=not high)
    if tool == "vat_estimate":
        if r.get("exempt"):
            metrics = [("부가세", "납부 면제")]
        elif r.get("refund"):
            metrics = [("환급 예상", won(r.get("refund_amount")))]
        else:
            metrics = [("부가세 예상 납부", won(r.get("payable")))]
        due = r.get("filing_deadline")
        if isinstance(due, str) and len(due) == 10:
            metrics.append(("신고 기한", f"{int(due[5:7])}월 {int(due[8:10])}일"))
        return ResultCard(metrics, r.get("explanation", ""))
    if tool == "income_tax_estimate":
        total = r.get("calculated_tax"), r.get("local_income_tax")
        if not all(_positive(x) or x == 0 for x in total):
            return None
        refund = _positive(r.get("refund_expected"))
        second = ("환급 예상", won(r.get("refund_expected"))) if refund else ("추가 납부 예상", won(r.get("additional_payment")))
        return ResultCard([("종합소득세 (지방세 포함)", won(sum(total))), second], f"대략치 · {r.get('basis_label', '')}")
    if tool == "tax_calendar":
        events = [e for e in (r.get("events") or []) if isinstance(e, dict)]
        if not events:
            return None
        first = events[0]
        due = str(first.get("date", ""))
        when = f"{int(due[5:7])}월 {int(due[8:10])}일" if len(due) == 10 else due
        rest = f"이후 일정 {len(events) - 1}건" if len(events) > 1 else "다른 일정 없음"
        return ResultCard([("다음 세무 기한", when)], f"{first.get('title', '')} · {rest}")
    if tool == "annual_leave_days":
        if r.get("applies"):
            hours, days = r.get("hours"), r.get("days", 0)
            if _positive(hours) and hours != days * 8:  # 단시간 근로자: 시간 단위 비례 (시행령 [별표 2])
                return ResultCard([("연차휴가", f"{hours:g}시간 ({days}일분)")], r.get("reason", ""))
            return ResultCard([("연차휴가", f"{days}일")], r.get("reason", ""))
        return ResultCard([("연차휴가", "적용 안 됨")], r.get("reason", ""), ok=False)
    return None


def result_cards(tool_calls: list[dict] | None) -> list[ResultCard]:
    """계산 도구 결과에서 금액 카드를 만든다. 오류가 난 도구, 계약서·법령 검색 도구는 건너뛴다."""
    latest: dict[str, ResultCard] = {}  # 같은 도구를 다시 부르면 마지막 결과만 쓴다 (서로 다른 금액 두 장 방지, QA)
    for call in tool_calls or []:
        result = call.get("result")
        if not isinstance(result, dict) or "error" in result:
            continue
        tool = str(call.get("tool", ""))
        card = _card(tool, result)
        if card and all(value for _, value in card.metrics):
            latest.pop(tool, None)
            latest[tool] = card
    return list(latest.values())[-MAX_CARDS:]


def legal_sources(tool_calls: list[dict] | None) -> list[LegalSource]:
    """계산 도구의 법적 근거와 법령 검색 결과를 중복 없이 모은다 (화면에서는 접어서 보여준다)."""
    seen: dict[str, LegalSource] = {}
    for call in tool_calls or []:
        result = call.get("result")
        if not isinstance(result, dict):
            continue
        basis = result.get("legal_basis")
        if isinstance(basis, str) and basis.strip():
            seen.setdefault(basis.strip(), LegalSource(basis.strip()))
        docs = (result.get("results") or []) if call.get("tool") == "search_law" else []
        for doc in docs:
            if not isinstance(doc, dict):
                continue
            title = " ".join(str(doc.get(k) or "").strip() for k in ("source", "article")).strip()
            if not title:
                continue
            text = " ".join(str(doc.get("text") or "").split())
            if len(text) > SOURCE_PREVIEW_CHARS:
                text = text[:SOURCE_PREVIEW_CHARS].rstrip() + "…"
            seen.setdefault(title, LegalSource(title, text))
    return list(seen.values())


def client_from_headers(headers: object) -> str | None:
    """프록시가 붙인 X-Forwarded-For에서 방문자 IP를 꺼낸다 (서버 쪽 방문자별 질문 한도용).

    방문자가 직접 넣은 값은 앞쪽에 오고 가장 가까운 프록시(Modal)가 붙인 값은 맨 뒤에 오므로,
    위조를 피하려고 맨 뒤 값을 쓴다. 헤더가 없으면(로컬 실행) None.
    """
    getter = getattr(headers, "get", None)
    raw = getter("X-Forwarded-For") if callable(getter) else None
    if not isinstance(raw, str) or not raw.strip():
        return None
    return raw.split(",")[-1].strip()[:100] or None


def session_limit(raw: str | None) -> int:
    """DEMO_SESSION_LIMIT 환경변수 값 → 세션당 질문 한도. 비었거나 잘못된 값, 0 이하는 0(무제한)."""
    try:
        return max(int((raw or "").strip()), 0)
    except ValueError:
        return 0


def limit_reached(asked: int, limit: int) -> bool:
    """한도(limit>0)만큼 이미 물어봤으면 True."""
    return limit > 0 and asked >= limit


def limit_notice(limit: int) -> str:
    """질문 한도에 닿았을 때 보여줄 안내."""
    return f"데모는 세션당 {limit}개 질문까지 가능합니다. 로컬 실행 방법은 GitHub README를 참고하세요."


def spinner_text(backend: str) -> str:
    """답을 기다리는 동안의 안내. 클라우드 데모는 GPU가 잠들어 있으면 첫 질문이 오래 걸린다."""
    if backend == "vllm":
        return "AI 모델을 깨우는 중일 수 있어요 (첫 질문은 최대 1분)…"
    return "계산하고 법령을 찾는 중..."


def error_text(kind: str, backend: str) -> str:
    """연결 실패·시간 초과·모델 서버 장애(503) 안내. Ollama 이야기는 로컬 모드에서만 한다.

    kind: "connect"(API 서버 연결 실패), "timeout"(응답 시간 초과), "unavailable"(HTTP 503)
    """
    cloud = backend == "vllm"
    if kind == "timeout":
        if cloud:
            return "데모 서버가 깨어나는 중이라 응답이 늦어지고 있습니다. 1분쯤 뒤 다시 시도해 주세요."
        return "응답이 너무 오래 걸려 중단했습니다. 다시 시도해 주세요."
    if kind == "unavailable":
        if cloud:
            return "데모 서버가 바쁘거나 깨어나는 중입니다. 잠시 뒤 다시 시도해 주세요."
        return "AI 모델 서버에 연결하지 못했습니다. Ollama가 켜져 있는지 확인한 뒤 다시 시도해 주세요."
    if cloud:
        return "데모 서버에 연결하지 못했습니다. 잠시 뒤 다시 시도해 주세요."
    return "API 서버에 연결하지 못했습니다. 서버가 켜져 있는지 확인해 주세요."
