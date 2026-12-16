"""개인정보 패턴 (관측 기록 가리기와 직원 정보 저장 검사가 함께 쓴다).

이 모듈은 langfuse·LLM 코드를 불러오지 않는다. 직원 저장소(app/store)가 관측 모듈을 거치지 않고 쓸 수 있게 따로 둔다.
모든 반복에 상한을 둔다 (상한 없는 패턴은 긴 입력 하나로 서버를 멈출 수 있다).
"""
import re
import unicodedata

RESIDENT_NUMBER = re.compile(r"(?<!\d)\d{6}[ -]?[1-8]\d{6}(?!\d)")  # 주민등록번호 (하이픈·공백 유무)
MOBILE_PHONE = re.compile(r"(?<!\d)(?:\+82[ -]?|0)1[016789][ .-]?\d{3,4}[ .-]?\d{4}(?!\d)")  # 휴대전화 (+82 포함)
LANDLINE_PHONE = re.compile(r"(?<!\d)0\d{1,2}[ )-]\d{3,4}[ .-]\d{4}(?!\d)")  # 일반 전화 02-123-4567, 02)123-4567
# 계좌번호: 3묶음(마지막 4자리 이상이라 날짜 2026-03-02는 제외) 또는 4묶음(예: 123-456789-01-234)
ACCOUNT_NUMBER = re.compile(r"(?<!\d)(?:\d{3,6}-\d{2,6}-\d{4,8}|\d{3,6}-\d{2,6}-\d{2,6}-\d{2,6})(?!\d)")

PII_PATTERNS = (RESIDENT_NUMBER, MOBILE_PHONE, LANDLINE_PHONE, ACCOUNT_NUMBER)
SENSITIVE_ID_MESSAGE = "주민등록번호·계좌번호는 저장하지 않습니다."


_INVISIBLE = re.compile(r"[\u200b-\u200f\u2060\ufeff\u00ad]")  # 제로폭·방향 표시 문자
_DIGIT_SEPARATOR = re.compile(r"(?<=\d)[\s._\-\u2010-\u2015\u00b7\u2212]{1,5}(?=\d)")  # 숫자 사이 구분자 (en-dash 등 포함)
_LONG_DIGITS = re.compile(r"\d{10,20}")
_PHONE_DIGITS = re.compile(r"^(?:01[016789]\d{7,8}|0[2-6]\d{7,9})$")  # 구분자를 뺀 전화번호


def contains_sensitive_id(text: str) -> bool:
    """주민등록번호·계좌번호 형태가 있는지 (직원·사업장 텍스트 칸 저장 전 검사).

    전각 숫자·제로폭 문자·여러 구분자(., _, 공백, en-dash)로 바꿔 쓴 것도 잡는다: 정규화 → 숫자 사이 구분자 제거 →
    10자리 이상 연속 숫자이면 거절. 전화번호 형태는 거르지 않는다 (업무 내용 등에서 오탐을 줄이기 위해).
    """
    normalized = _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))
    if RESIDENT_NUMBER.search(normalized) or any(
        not (MOBILE_PHONE.fullmatch(m.group()) or LANDLINE_PHONE.fullmatch(m.group()))
        for m in ACCOUNT_NUMBER.finditer(normalized)
    ):
        return True
    joined = _DIGIT_SEPARATOR.sub("", normalized)
    return any(not _PHONE_DIGITS.match(m.group()) for m in _LONG_DIGITS.finditer(joined))
