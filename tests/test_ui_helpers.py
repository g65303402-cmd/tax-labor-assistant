"""채팅 화면 보조 함수(ui/view_helpers.py) 테스트. Streamlit 없이 돈다."""
from ui.view_helpers import (
    error_text,
    legal_sources,
    limit_notice,
    limit_reached,
    result_cards,
    session_limit,
    spinner_text,
    won,
)

HOLIDAY = {
    "tool": "weekly_holiday_pay",
    "arguments": "{}",
    "result": {
        "eligible": True, "reason": "", "holiday_hours": 4.0, "weekly_holiday_pay": 41280,
        "explanation": "주휴시간 4시간", "legal_basis": "근로기준법 제55조",
    },
}


def test_won_formats_numbers_only():
    assert won(41280) == "41,280원" and won(10320.4) == "10,320원"
    assert won(None) == "" and won(True) == "" and won("41280") == ""


def test_holiday_pay_becomes_amount_card():
    [card] = result_cards([HOLIDAY])
    assert card.metrics == [("주휴수당 (1주)", "41,280원")] and card.ok
    assert card.caption == "주휴시간 4시간"


def test_cards_for_other_tools():
    calls = [
        {"tool": "check_minimum_wage", "result": {"compliant": False, "shortfall_monthly": 85060,
                                                  "effective_hourly": 10000, "minimum_hourly": 10320}},
        {"tool": "social_insurance", "result": {"taxable_base": 2_000_000, "employee": {"total": 190000},
                                                "employer": {"total": 210000}}},
        {"tool": "annual_leave_days", "result": {"applies": True, "days": 15, "reason": "1년 이상"}},
    ]
    wage, ins, leave = result_cards(calls)
    assert not wage.ok and wage.metrics == [("최저임금 부족분 (월)", "85,060원")]
    assert ins.metrics == [("근로자 부담 (월)", "190,000원"), ("사업주 부담 (월)", "210,000원")]
    assert leave.metrics == [("연차휴가", "15일")]


def test_cards_skip_errors_unknown_tools_and_missing_numbers():
    calls = [
        {"tool": "weekly_holiday_pay", "result": {"error": "도구 인자 오류"}},
        {"tool": "search_law", "result": {"results": []}},
        {"tool": "generate_employment_contract", "result": {"ok": True}},
        {"tool": "overtime_pay", "result": {"total": None}},
        {"tool": "severance_pay", "result": {"eligible": None}},
        {"tool": "x", "result": "문자열 결과"},
    ]
    assert result_cards(calls) == [] and result_cards(None) == []


def test_legal_sources_dedupe_and_trim():
    search = {"tool": "search_law", "result": {"results": [
        {"source": "근로기준법", "article": "제55조", "text": "가 " * 400, "score": 0.9},
        {"source": "근로기준법", "article": "제55조", "text": "중복", "score": 0.8},
    ]}}
    sources = legal_sources([HOLIDAY, HOLIDAY, search])
    assert [s.title for s in sources] == ["근로기준법 제55조"]  # 계산 근거와 검색 결과 머리가 같으면 하나만
    sources = legal_sources([search])
    assert sources[0].text.endswith("…") and len(sources[0].text) <= 281


def test_session_limit_parsing():
    assert session_limit(None) == 0 and session_limit("") == 0 and session_limit("abc") == 0
    assert session_limit("-3") == 0 and session_limit(" 5 ") == 5
    assert not limit_reached(10, 0)  # 0은 무제한
    assert not limit_reached(2, 3) and limit_reached(3, 3)
    assert "세션당 3개" in limit_notice(3) and "README" in limit_notice(3)


def test_backend_specific_texts():
    assert "깨우는" in spinner_text("vllm") and "깨우는" not in spinner_text("ollama")
    for kind in ("connect", "timeout", "unavailable"):
        assert "Ollama" not in error_text(kind, "vllm")
    assert "Ollama" in error_text("unavailable", "ollama")
    assert "데모 서버" in error_text("unavailable", "vllm")


# --- QA 반려 후속: 0원 카드, 반올림, 단시간 연차, 5인 미만 가산, 중복 카드, 방문자 IP ---
def test_qa_followups() -> None:
    from app.tools.registry import run_tool
    from ui.view_helpers import client_from_headers, result_cards

    def cards(tool: str, args: dict) -> list:
        return [c.metrics for c in result_cards([{"tool": tool, "result": run_tool(tool, args)}])]

    assert cards("severance_pay", {"weekly_hours": 20, "service_months": 18}) == [[("퇴직금", "지급 대상")]]
    assert cards("annual_leave_days", {"employees": 6, "service_months": 24, "weekly_hours": 20}) == [[("연차휴가", "60시간 (15일분)")]]
    assert cards("overtime_pay", {"hourly_wage": 10320, "overtime_hours": 5, "employees": 3})[0][0][0] == "추가 근로 임금 (가산 없음)"
    mw = result_cards([{"tool": "check_minimum_wage", "result": run_tool("check_minimum_wage", {"monthly_wage": 2156800, "weekly_hours": 40})}])
    assert "환산 시급 10,319원" in mw[0].caption and not mw[0].ok

    twice = [
        {"tool": "weekly_holiday_pay", "result": run_tool("weekly_holiday_pay", {"weekly_hours": 20, "hourly_wage": 10000})},
        {"tool": "weekly_holiday_pay", "result": run_tool("weekly_holiday_pay", {"weekly_hours": 20, "hourly_wage": 10320})},
    ]
    assert [c.metrics for c in result_cards(twice)] == [[("주휴수당 (1주)", "41,280원")]]

    assert client_from_headers({"X-Forwarded-For": "6.6.6.6, 203.0.113.7"}) == "203.0.113.7"
    assert client_from_headers({}) is None


# --- 세무 도구 카드 (명세 '금액 카드' 표) ---
def test_tax_cards() -> None:
    from app.tools.registry import run_tool
    from ui.view_helpers import result_cards

    def card(tool: str, args: dict):
        cards = result_cards([{"tool": tool, "result": run_tool(tool, args)}])
        return (cards[0].metrics, cards[0].ok) if cards else None

    assert card("net_pay", {"monthly_wage": 3_010_000}) == ([("실수령액 (월)", "2,635,750원"), ("세금·보험 공제", "374,250원")], True)
    assert card("net_pay", {"monthly_wage": 3_000_000, "dependents": 0}) is None  # 오류 결과는 카드를 만들지 않는다
    assert card("freelancer_withholding", {"payment": 1_000_000, "pay_date": "2026-12-20"}) == ([("원천징수 3.3%", "33,000원"), ("실지급액", "967,000원")], True)
    high = card("freelancer_withholding", {"payment": 1_000_000, "pay_date": "2026-12-20", "fixed_schedule": True, "directed_work": True, "fixed_pay": True})
    assert high is not None and high[1] is False
    assert card("freelancer_withholding", {"payment": 1_000_000, "pay_date": "2027-01-05"}) == ([("원천징수", "2027년 세율 변경")], False)
    assert card("vat_estimate", {"taxpayer_type": "simplified", "sales": 30_000_000, "industry": "retail_food", "period": "2026"})[0][0] == ("부가세", "납부 면제")
    refund = card("vat_estimate", {"taxpayer_type": "general", "sales": 1_000_000, "purchases_with_invoice": 30_000_000, "period": "2026-2"})
    assert refund[0][0][0] == "환급 예상" and refund[0][1] == ("신고 기한", "1월 25일")
    assert card("vat_estimate", {"taxpayer_type": "general", "sales": 50_000_000, "purchases_with_invoice": 30_000_000, "purchases_include_vat": False, "period": "2026-2"})[0][0] == ("부가세 예상 납부", "2,000,000원")
    assert card("income_tax_estimate", {"revenue": 60_000_000, "expenses": 25_000_000, "prepaid_tax": 1_800_000})[0] == [("종합소득세 (지방세 포함)", "4,141,500원"), ("추가 납부 예상", "1,965,000원")]
    assert card("income_tax_estimate", {"revenue": 20_000_000, "expenses": 0, "prepaid_tax": 5_000_000})[0][1][0] == "환급 예상"
    assert card("tax_calendar", {"months_ahead": 12})[0][0][0] == "다음 세무 기한"
    assert result_cards([{"tool": "tax_calendar", "result": {"events": []}}]) == []
