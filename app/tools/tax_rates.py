"""세무 계산 기준값 (2026년 기준). 근거와 출처는 docs/specs/2026-12-16-tax-tools-and-erp.md '근거 수치' 표.

값을 바꿀 때는 출처 주석도 함께 고친다. 연도가 바뀌면 TAX_RATES_2027을 새로 만들고 CURRENT만 바꾼다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

BASIS_LABEL = "2026년 기준"
ESTIMATE_NOTE = "예상치이며 실제 신고·정산 세액과 다를 수 있습니다."

TAX_DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "tax"

# 간이세액표 별표 2의 자녀 차감 대상 나이 (별표 문구 "8세 이상 20세 이하").
# 주의: 소득세법 제59조의2는 법률 제21548호(2026.4.21.)로 2026년 귀속 9세 이상·2027년 귀속 10세 이상이 됐지만
# 별표 2는 아직 개정되지 않았다. 원천징수는 별표 문구를 따르고 차이는 연말정산에서 정산된다. 별표가 바뀌면 이 값만 고친다.
CHILD_AGE_RANGE = (8, 20)

# 2026-12-02 국회 통과 보도: 2027-01-01 이후 지급분부터 인적용역 사업소득 원천징수 3% → 2%. 공포 확인 전이라 계산하지 않는다.
FREELANCER_RATE_VALID_UNTIL = date(2026, 12, 31)


@dataclass(frozen=True)
class TaxRates:
    year: int
    # 간이세액표 (소득세법 시행령 [별표 2] <개정 2026. 2. 27.>, 2026-03-01 이후 지급분)
    wage_table_file: str
    wage_table_effective_from: str
    wage_table_rows: int
    wage_table_sha256: str  # 원본 PDF 해시 (data/tax/README.md)
    # 자녀 차감액 (2026-03-01 이후): 1명, 2명, 3명 이상일 때 2명 초과 1명당 추가
    child_deduction_1: int
    child_deduction_2: int
    child_deduction_extra: int
    # 월급여 1,000만원 초과 산식: (상한, 고정 가산액, 초과 기준, 반영 비율, 세율). 상한 None = 끝까지
    high_wage_brackets: tuple[tuple[int | None, int, int, Decimal, Decimal], ...]
    local_tax_rate: Decimal  # 지방소득세(특별징수) = 소득세 × 10% (지방세법 제103조의13)
    freelancer_rate: Decimal  # 사업소득 원천징수 3% (소득세법 제129조 ① 3호)
    vat_rate: Decimal  # 10% (부가가치세법 제30조)
    simplified_threshold: int  # 간이과세 기준 직전 연도 공급대가 (시행령 제109조 ①)
    simplified_exempt_below: int  # 간이과세자 납부의무 면제 (제69조 ①)
    simplified_input_credit_rate: Decimal  # 간이 매입 공제 0.5% (제63조 ③)
    value_added_ratios: dict[str, Decimal] = field(default_factory=dict)  # 간이 업종별 부가가치율 (시행령 제111조 ②)
    basic_deduction: int = 1_500_000  # 기본공제 1명당 (소득세법 제50조 ①)
    # 종합소득세 기본세율 (과세표준 상한, 세율, 누진공제) (소득세법 제55조 ①)
    income_tax_brackets: tuple[tuple[int | None, Decimal, int], ...] = ()


TAX_RATES_2026 = TaxRates(
    year=2026,
    wage_table_file="wage_withholding_2026-03-01.csv",
    wage_table_effective_from="2026-03-01",
    wage_table_rows=646,
    wage_table_sha256="ab78f130dd263b271ea5cf9c33dd9bf169641724f942f07ff2e261085444a48e",
    child_deduction_1=20_830,
    child_deduction_2=45_830,
    child_deduction_extra=33_330,
    high_wage_brackets=(
        (14_000_000, 25_000, 10_000_000, Decimal("0.98"), Decimal("0.35")),
        (28_000_000, 1_397_000, 14_000_000, Decimal("0.98"), Decimal("0.38")),
        (30_000_000, 6_610_600, 28_000_000, Decimal("0.98"), Decimal("0.40")),
        (45_000_000, 7_394_600, 30_000_000, Decimal(1), Decimal("0.40")),
        (87_000_000, 13_394_600, 45_000_000, Decimal(1), Decimal("0.42")),
        (None, 31_034_600, 87_000_000, Decimal(1), Decimal("0.45")),
    ),
    local_tax_rate=Decimal("0.1"),
    freelancer_rate=Decimal("0.03"),
    vat_rate=Decimal("0.1"),
    simplified_threshold=104_000_000,
    simplified_exempt_below=48_000_000,
    simplified_input_credit_rate=Decimal("0.005"),
    value_added_ratios={
        "retail_food": Decimal("0.15"),  # 소매업, 재생용 재료수집·판매업, 음식점업
        "manufacturing": Decimal("0.20"),  # 제조업, 농업·임업·어업, 소화물 전문 운송업
        "lodging": Decimal("0.25"),  # 숙박업
        "construction_transport_it_service": Decimal("0.30"),  # 건설업, 운수·창고업, 정보통신업, 그 밖의 서비스업
        "finance_professional_realestate": Decimal("0.40"),  # 금융·보험 관련, 전문·과학·기술, 사업시설관리·지원·임대, 부동산
    },
    income_tax_brackets=(
        (14_000_000, Decimal("0.06"), 0),
        (50_000_000, Decimal("0.15"), 1_260_000),
        (88_000_000, Decimal("0.24"), 5_760_000),
        (150_000_000, Decimal("0.35"), 15_440_000),
        (300_000_000, Decimal("0.38"), 19_940_000),
        (500_000_000, Decimal("0.40"), 25_940_000),
        (1_000_000_000, Decimal("0.42"), 35_940_000),
        (None, Decimal("0.45"), 65_940_000),
    ),
)

CURRENT = TAX_RATES_2026

INDUSTRY_LABELS = {
    "retail_food": "소매·음식점업",
    "manufacturing": "제조·농림어업·소화물 운송업",
    "lodging": "숙박업",
    "construction_transport_it_service": "건설·운수·정보통신·그 밖의 서비스업",
    "finance_professional_realestate": "금융·전문서비스·부동산업",
}


def floor10(amount: Decimal | int) -> int:
    """10원 미만 버림 (국고금 끝수 처리 원칙)."""
    return int(Decimal(amount) // 10 * 10)


def floor_won(amount: Decimal | int) -> int:
    """원 미만 버림."""
    return int(Decimal(amount) // 1)


MAX_AMOUNT = 10**12  # 1조원. 소상공인 계산에 이보다 큰 값은 입력 실수로 보고 거절한다
MAX_PEOPLE = 100  # 공제 인원·자녀 수 상한 (보안 감사: 상한이 없으면 터무니없는 값도 계산함)


def check_amount(name: str, value: object) -> int:
    """금액 인자 검사: 0 이상 1조원 이하의 정수만 받는다 (bool 제외). 잘못되면 ValueError."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name}은(는) 원 단위 정수여야 합니다.")  # noqa: TRY004 (run_tool이 ValueError를 인자 오류로 안내)
    if value < 0:
        raise ValueError(f"{name}은(는) 0 이상이어야 합니다.")
    if value > MAX_AMOUNT:
        raise ValueError(f"{name}이(가) 너무 큽니다 (1조원 이하로 입력).")
    return value
