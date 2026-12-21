"""사업자등록번호로 과세 유형·휴폐업 상태 조회 (국세청 사업자등록 상태조회 API, 공공데이터포털).

- 외부 호출은 서버에서만, 이 모듈의 `_call_nts`에서만 한다. 서비스키는 UI·응답·로그로 나가지 않는다.
- 사업자번호는 저장하지 않고 로그에도 남기지 않는다 (필요하면 `mask_business_number`로 앞 3자리만).
- 공개 데모(`demo_mode`)에서는 외부 호출 없이 가상 샘플 번호만 가짜 응답으로 동작한다.
- 외부 API 형식(URL·필드 이름·값)은 `_call_nts`·`_map_response`와 아래 상수에만 둔다.
  명세(docs/specs/2026-12-22-business-number-lookup.md) C1~C9는 실제 응답으로 확인해 갱신한다.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Literal

import httpx

from app.config import settings

log = logging.getLogger(__name__)
# httpx는 INFO에서 요청 URL(쿼리의 serviceKey 포함)을 찍는다. 로그 설정이 바뀌어도 키가 남지 않게 고정한다
logging.getLogger("httpx").setLevel(logging.WARNING)
TAX_LABEL_MAX = 30  # 국세청 과세유형 문구를 화면에 보일 때 최대 길이 (이상한 응답 방어)

# ---------- 외부 API 형식 (명세 C1~C5·C9: 실제 응답으로 확인 후 갱신) ----------
NTS_STATUS_URL = "https://api.odcloud.kr/api/nts-businessman/v1/status"
# 실제 응답으로 확인한 값: b_stt_cd 01(계속), tax_type_cd 01(일반). 나머지 코드는 미확인 가정 (명세 C5·C9)
STATE_BY_CODE = {"01": "active", "02": "suspended", "03": "closed"}  # b_stt_cd: 계속·휴업·폐업
TAX_TYPE_BY_CODE = {"01": "general", "02": "simplified", "07": "simplified"}  # 07: 간이(세금계산서 발급)
NOT_REGISTERED_MARK = "등록되지 않은"  # 미등록 번호면 tax_type 문구에 들어 있다

# ---------- 공개 데모 가상 샘플 (실제 사업자와 겹치지 않는 명백한 가짜 번호) ----------
DEMO_SAMPLES: dict[str, dict] = {
    "0000000001": {"b_stt_cd": "01", "tax_type": "부가가치세 일반과세자", "tax_type_cd": "01", "end_dt": ""},
    "0000000002": {"b_stt_cd": "01", "tax_type": "부가가치세 간이과세자", "tax_type_cd": "02", "end_dt": ""},
    "0000000003": {"b_stt_cd": "03", "tax_type": "부가가치세 일반과세자", "tax_type_cd": "01", "end_dt": "20260331"},
}
DEMO_SAMPLE_LABELS = "000-00-00001(일반과세), 000-00-00002(간이과세), 000-00-00003(폐업)"

State = Literal["active", "suspended", "closed", "unknown"]
TaxType = Literal["general", "simplified"]


class LookupUnavailable(Exception):
    """조회를 못 한 경우 (503). reason: no_key·network·timeout·rate_limited·upstream_error."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class LookupResult:
    """화면에 돌려줄 조회 결과. 사업자번호와 외부 API 원본 필드는 넣지 않는다."""

    result: Literal["found", "not_registered", "demo_sample_only"]
    tax_type: TaxType | None = None
    tax_type_raw: str = ""
    business_state: State = "unknown"
    closed_date: str | None = None
    messages: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        if self.result != "found":
            return {"result": self.result, "messages": self.messages}
        return {"result": self.result, "tax_type": self.tax_type, "tax_type_raw": self.tax_type_raw,
                "business_state": self.business_state, "closed_date": self.closed_date, "messages": self.messages}


def ro(word: str) -> str:
    """word 뒤에 붙일 '로/으로' (받침이 없거나 ㄹ이면 '로'). 한글이 아니면 '(으)로'."""
    last = word[-1:] if word else ""
    if "가" <= last <= "힣":
        return "로" if (ord(last) - 0xAC00) % 28 in (0, 8) else "으로"
    return "(으)로"


# ---------- 번호 정규화·마스킹 ----------
def normalize_business_number(value: str) -> str:
    """하이픈·공백을 지우고 숫자 10자리인지 확인한다. 아니면 ValueError (메시지에 입력값을 넣지 않는다)."""
    digits = re.sub(r"[\s-]", "", value or "")
    if not re.fullmatch(r"\d{10}", digits):
        raise ValueError("사업자번호는 숫자 10자리여야 합니다.")
    return digits


def mask_business_number(value: str) -> str:
    """로그용: 앞 3자리만 남긴다 (123-45-67890 → 123*******)."""
    digits = re.sub(r"\D", "", value or "")
    return digits[:3] + "*" * max(len(digits) - 3, 0)


# ---------- 자체 분당 한도 (프로세스 안 슬라이딩 윈도) ----------
_calls: deque[float] = deque()
_calls_lock = threading.Lock()


def _take_slot(now: float | None = None) -> bool:
    """분당 한도 안이면 자리를 하나 쓰고 True. 넘으면 False."""
    now = time.monotonic() if now is None else now
    limit = settings.nts_lookup_per_minute
    with _calls_lock:
        while _calls and now - _calls[0] >= 60:
            _calls.popleft()
        if limit > 0 and len(_calls) >= limit:
            return False
        _calls.append(now)
        return True


def reset_rate_limit() -> None:
    """테스트용: 한도 기록을 비운다."""
    with _calls_lock:
        _calls.clear()


# ---------- 외부 호출 (형식은 명세 C1~C3·C7) ----------
def _call_nts(business_number: str) -> dict:
    """국세청 상태조회 API를 불러 번호 하나의 원본 항목(dict)을 돌려준다.

    서비스키가 쿼리스트링에 실리므로 예외 문자열·스택은 로그에 쓰지 않고 클래스 이름만 남긴다.
    """
    key = settings.nts_service_key.get_secret_value() if settings.nts_service_key else ""
    if not key:
        raise LookupUnavailable("no_key")
    try:
        resp = httpx.post(NTS_STATUS_URL, params={"serviceKey": key, "returnType": "JSON"},
                          json={"b_no": [business_number]}, timeout=settings.nts_timeout_s,
                          follow_redirects=False)
    except httpx.TimeoutException as e:
        log.warning("사업자번호 조회 시간 초과 (%s)", type(e).__name__)
        raise LookupUnavailable("timeout") from None
    except httpx.HTTPError as e:
        log.warning("사업자번호 조회 연결 실패 (%s)", type(e).__name__)
        raise LookupUnavailable("network") from None
    if resp.status_code == 429:
        raise LookupUnavailable("rate_limited")
    if resp.status_code != 200:
        log.warning("사업자번호 조회 오류 응답 (HTTP %s)", resp.status_code)
        raise LookupUnavailable("upstream_error")
    try:
        body = resp.json()
    except ValueError:
        raise LookupUnavailable("upstream_error") from None
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        raise LookupUnavailable("upstream_error")
    return data[0]


# ---------- 응답 → 결과 (형식은 명세 C4·C5·C9) ----------
def _format_date(raw: str) -> str | None:
    raw = (raw or "").strip()
    return f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}" if re.fullmatch(r"\d{8}", raw) else None


def _map_response(raw: dict) -> LookupResult:
    """원본 항목을 화면용 결과로 바꾼다. 모르는 값은 tax_type=None·unknown으로 안전하게 떨어진다."""
    tax_raw = str(raw.get("tax_type") or "").strip()
    state_code = str(raw.get("b_stt_cd") or "").strip()
    if NOT_REGISTERED_MARK in tax_raw and not state_code:
        return LookupResult("not_registered", messages=["국세청에 등록되지 않은 번호입니다. 번호를 다시 확인해 주세요."])

    state: State = STATE_BY_CODE.get(state_code, "unknown")  # type: ignore[assignment]
    tax_label = tax_raw.removeprefix("부가가치세").strip()[:TAX_LABEL_MAX] or "알 수 없음"
    tax_label = re.sub(r"[*_`#<>\[\]|\\$~]", "", tax_label) or "알 수 없음"  # 화면 마크다운이 깨지지 않게
    tax_type: TaxType | None = TAX_TYPE_BY_CODE.get(str(raw.get("tax_type_cd") or "").strip())  # type: ignore[assignment]
    closed = _format_date(str(raw.get("end_dt") or ""))
    messages: list[str] = []
    if state == "closed":  # 폐업: 과세 유형은 낡았을 수 있어 채우지 않는다 (D3)
        tax_type = None
        messages.append(f"폐업({closed or '날짜 미상'})으로 조회됩니다. 과세 유형은 입력하지 않았습니다.")
    else:
        if state == "suspended":
            messages.append("휴업 상태로 조회됩니다.")
        if tax_type is None:  # 면세 등 앱의 일반/간이로 바꿀 수 없는 유형 (D4)
            messages.append(f"과세 유형이 '{tax_label}'{ro(tax_label)} 조회되어 자동 입력하지 못했습니다. 직접 선택해 주세요.")
        else:
            messages.append(f"국세청 조회 결과 '{tax_label}'{ro(tax_label)} 확인되어 과세 유형을 입력했습니다. "
                            "내용을 확인하고 저장하세요.")
    return LookupResult("found", tax_type=tax_type, tax_type_raw=tax_label, business_state=state,
                        closed_date=closed, messages=messages)


def lookup(business_number: str) -> LookupResult:
    """번호 하나를 조회한다. 형식 오류는 ValueError, 조회 불가는 LookupUnavailable."""
    digits = normalize_business_number(business_number)
    if settings.demo_mode:  # 데모: 키가 있어도 외부 호출하지 않는다 (D2)
        sample = DEMO_SAMPLES.get(digits)
        if sample is None:
            return LookupResult("demo_sample_only",
                                messages=[f"데모에서는 샘플 번호만 조회됩니다. (샘플: {DEMO_SAMPLE_LABELS})"])
        return _map_response(sample)
    if not settings.nts_service_key or not settings.nts_service_key.get_secret_value():
        raise LookupUnavailable("no_key")  # 키가 없으면 한도 자리를 쓰지 않는다
    if not _take_slot():
        raise LookupUnavailable("rate_limited")
    started = time.monotonic()
    result = _map_response(_call_nts(digits))
    log.info("사업자번호 조회 %s (%.1fs)", result.result, time.monotonic() - started)
    return result
