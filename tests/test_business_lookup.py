"""사업자번호 조회 (docs/specs/2026-12-22-business-number-lookup.md). 외부 API는 모두 가짜로 바꾼다."""
from __future__ import annotations

import logging
import socket
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from app import business_lookup as bl
from app.config import settings

FAKE_KEY = "test-key-should-never-leak"


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """실제 소켓 연결을 막는다 (실수로 국세청을 부르지 않게)."""
    def blocked(*_a, **_k):
        raise AssertionError("테스트에서 실제 네트워크 연결 금지")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "nts_service_key", SecretStr(FAKE_KEY))
    monkeypatch.setattr(settings, "nts_lookup_per_minute", 10)
    bl.reset_rate_limit()


def _item(state="01", tax="부가가치세 일반과세자", tax_cd="01", end=""):
    return {"b_no": "1234567890", "b_stt_cd": state, "tax_type": tax, "tax_type_cd": tax_cd, "end_dt": end}


@pytest.fixture
def fake_nts(monkeypatch):
    """httpx.post를 가짜로: state["response"]를 돌려주고 호출 인자를 남긴다."""
    state: dict = {"response": httpx.Response(200, json={"status_code": "OK", "data": [_item()]}), "calls": []}

    def post(url, **kwargs):
        state["calls"].append((url, kwargs))
        r = state["response"]
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(bl.httpx, "post", post)
    return state


# ---------- 번호 검증·마스킹 ----------
@pytest.mark.parametrize("raw", ["123-45-67890", "1234567890", " 123 45 67890 "])
def test_normalize_accepts_hyphens_and_spaces(raw):
    assert bl.normalize_business_number(raw) == "1234567890"


@pytest.mark.parametrize("raw", ["", "123456789", "12345678901", "12345abcde", "123-45-6789a"])
def test_normalize_rejects_bad_format(raw):
    with pytest.raises(ValueError):
        bl.normalize_business_number(raw)


def test_mask_keeps_first_three_digits():
    assert bl.mask_business_number("123-45-67890") == "123*******"


# ---------- 매핑 (D3·D4) ----------
def test_general_and_simplified_are_filled():
    assert bl._map_response(_item()).tax_type == "general"
    assert bl._map_response(_item(tax="부가가치세 간이과세자", tax_cd="02")).tax_type == "simplified"
    r = bl._map_response(_item(tax="부가가치세 간이과세자(세금계산서 발급사업자)", tax_cd="07"))
    assert r.tax_type == "simplified" and r.business_state == "active"


def test_tax_exempt_is_not_filled():
    r = bl._map_response(_item(tax="부가가치세 면세사업자", tax_cd="03"))
    assert r.result == "found" and r.tax_type is None
    assert "면세사업자" in r.messages[0] and "직접 선택" in r.messages[0]


def test_unknown_values_fall_back_safely():
    r = bl._map_response({"b_stt_cd": "99", "tax_type": "새로운 유형", "tax_type_cd": "99"})
    assert r.tax_type is None and r.business_state == "unknown"


def test_suspended_fills_with_warning():
    r = bl._map_response(_item(state="02"))
    assert r.tax_type == "general" and r.business_state == "suspended"
    assert any("휴업" in m for m in r.messages)


def test_closed_does_not_fill_and_shows_date():
    r = bl._map_response(_item(state="03", end="20260331"))
    assert r.tax_type is None and r.business_state == "closed" and r.closed_date == "2026-03-31"
    assert any("폐업(2026-03-31)" in m for m in r.messages)


def test_not_registered():
    r = bl._map_response({"b_no": "1234567890", "b_stt": "", "b_stt_cd": "", "tax_type_cd": "",
                          "tax_type": "국세청에 등록되지 않은 사업자등록번호입니다."})
    assert r.result == "not_registered" and r.to_dict() == {"result": "not_registered", "messages": r.messages}


# ---------- API ----------
def test_api_found_has_no_number_or_raw_fields(erp_client, fake_nts):
    r = erp_client.post("/business/lookup", json={"business_number": "123-45-67890"})
    assert r.status_code == 200
    body = r.json()
    assert body["result"] == "found" and body["tax_type"] == "general" and body["business_state"] == "active"
    assert "1234567890" not in r.text and "b_stt" not in r.text and FAKE_KEY not in r.text
    url, kwargs = fake_nts["calls"][0]
    assert url == bl.NTS_STATUS_URL and kwargs["json"] == {"b_no": ["1234567890"]}
    assert kwargs["follow_redirects"] is False


def test_api_bad_format_422_without_echo(erp_client, fake_nts):
    r = erp_client.post("/business/lookup", json={"business_number": "12345"})
    assert r.status_code == 422 and "12345" not in r.text
    assert r.json()["fields"][0]["field"] == "business_number"
    assert not fake_nts["calls"]


def test_api_rejects_extra_fields(erp_client, fake_nts):
    r = erp_client.post("/business/lookup", json={"business_number": "1234567890", "name": "x"})
    assert r.status_code == 422 and not fake_nts["calls"]


def test_api_no_key_503(erp_client, fake_nts, monkeypatch):
    monkeypatch.setattr(settings, "nts_service_key", None)
    r = erp_client.post("/business/lookup", json={"business_number": "1234567890"})
    assert r.status_code == 503 and r.json()["reason"] == "no_key" and not fake_nts["calls"]


@pytest.mark.parametrize("error, reason", [
    (httpx.ConnectTimeout("t"), "timeout"),
    (httpx.ConnectError("c"), "network"),
    (httpx.Response(429), "rate_limited"),
    (httpx.Response(401, text="등록되지 않은 인증키"), "upstream_error"),
    (httpx.Response(500), "upstream_error"),
    (httpx.Response(200, text="not json"), "upstream_error"),
    (httpx.Response(200, json={"status_code": "OK", "data": []}), "upstream_error"),
    (httpx.Response(200, json=["not", "a", "dict"]), "upstream_error"),
    (httpx.Response(200, json={"data": {"b_no": "x"}}), "upstream_error"),
    (httpx.Response(200, json={"data": "text"}), "upstream_error"),
    (httpx.Response(200, json={"data": ["text"]}), "upstream_error"),
])
def test_api_failures_are_503_with_reason(erp_client, fake_nts, error, reason):
    fake_nts["response"] = error
    r = erp_client.post("/business/lookup", json={"business_number": "1234567890"})
    assert r.status_code == 503 and r.json()["reason"] == reason
    assert FAKE_KEY not in r.text and "등록되지 않은 인증키" not in r.text


def test_failure_logs_have_no_key_or_number(erp_client, fake_nts, caplog):
    fake_nts["response"] = httpx.ConnectError(f"failed https://x/?serviceKey={FAKE_KEY}")
    with caplog.at_level(logging.DEBUG):
        erp_client.post("/business/lookup", json={"business_number": "1234567890"})
        fake_nts["response"] = httpx.Response(200, json={"data": [_item()]})
        erp_client.post("/business/lookup", json={"business_number": "1234567890"})
    assert FAKE_KEY not in caplog.text and "1234567890" not in caplog.text


def test_rate_limit_per_minute(erp_client, fake_nts, monkeypatch):
    monkeypatch.setattr(settings, "nts_lookup_per_minute", 2)
    codes = [erp_client.post("/business/lookup", json={"business_number": "1234567890"}).status_code
             for _ in range(3)]
    assert codes == [200, 200, 503] and len(fake_nts["calls"]) == 2


def test_lookup_does_not_store_anything(erp_client, fake_nts):
    before = erp_client.get("/business").json()
    erp_client.post("/business/lookup", json={"business_number": "1234567890"})
    assert erp_client.get("/business").json() == before


# ---------- 데모 (D2) ----------
def test_demo_never_calls_out_even_with_key(erp_client, fake_nts, monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", True)
    r = erp_client.post("/business/lookup", json={"business_number": "000-00-00002"})
    assert r.status_code == 200 and r.json()["tax_type"] == "simplified"
    closed = erp_client.post("/business/lookup", json={"business_number": "0000000003"}).json()
    assert closed["business_state"] == "closed" and closed["tax_type"] is None
    other = erp_client.post("/business/lookup", json={"business_number": "1234567890"}).json()
    assert other["result"] == "demo_sample_only" and "000-00-00001" in other["messages"][0]
    assert not fake_nts["calls"]


# ---------- 서버 전용·키 위치 ----------
def test_ui_and_deploy_do_not_hold_key_or_external_host():
    root = Path(__file__).resolve().parent.parent
    for path in [*root.joinpath("ui").rglob("*.py"), root / "deploy" / "modal_app.py"]:
        text = path.read_text(encoding="utf-8")
        assert "nts_service_key" not in text and "odcloud" not in text, path
        if path.name != "modal_app.py":
            assert "NTS_SERVICE_KEY" not in text, path
    # 데모 배포는 이 키를 UI 프로세스에 넘기지 않는 목록에만 둔다
    import ast
    tree = ast.parse((root / "deploy" / "modal_app.py").read_text(encoding="utf-8"))
    keys = next(ast.literal_eval(n.value) for n in tree.body
                if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "_SECRET_KEYS")
    assert "NTS_SERVICE_KEY" in keys


def test_lookup_module_does_not_import_llm_or_store():
    text = Path(bl.__file__).read_text(encoding="utf-8")
    for name in ("app.agent", "app.llm", "openai", "langfuse", "app.store"):
        assert f"import {name}" not in text and f"from {name}" not in text


def test_particle_matches_final_consonant():
    assert bl.ro("일반과세자") == "로" and bl.ro("면세사업자") == "로"
    assert bl.ro("법인") == "으로" and bl.ro("서울") == "로" and bl.ro("ABC") == "(으)로"
    assert "'일반과세자'로 확인되어" in bl._map_response(_item()).messages[0]


# 2026-12-22 실제 응답 원문 (번호 필드 제거). 형식이 바뀌면 이 테스트부터 고친다
REAL_FOUND = {"request_cnt": 1, "match_cnt": 1, "status_code": "OK", "data": [{
    "b_stt": "계속사업자", "b_stt_cd": "01", "tax_type": "부가가치세 일반과세자", "tax_type_cd": "01", "end_dt": "",
    "utcc_yn": "N", "tax_type_change_dt": "", "invoice_apply_dt": "", "rbf_tax_type": "해당없음", "rbf_tax_type_cd": "99"}]}
REAL_NOT_REGISTERED = {"request_cnt": 1, "status_code": "OK", "data": [{
    "b_stt": "", "b_stt_cd": "", "tax_type": "국세청에 등록되지 않은 사업자등록번호입니다.", "tax_type_cd": "",
    "end_dt": "", "utcc_yn": "", "tax_type_change_dt": "", "invoice_apply_dt": "", "rbf_tax_type": "",
    "rbf_tax_type_cd": ""}]}


@pytest.mark.parametrize("body, expected", [(REAL_FOUND, ("found", "general")), (REAL_NOT_REGISTERED, ("not_registered", None))])
def test_real_response_shapes(erp_client, fake_nts, body, expected):
    fake_nts["response"] = httpx.Response(200, json=body)
    data = erp_client.post("/business/lookup", json={"business_number": "1234567890"}).json()
    assert (data["result"], data.get("tax_type")) == expected


def test_real_invalid_key_is_upstream_error(erp_client, fake_nts):
    fake_nts["response"] = httpx.Response(401, json={"code": -4, "msg": "등록되지 않은 인증키 입니다."})
    r = erp_client.post("/business/lookup", json={"business_number": "1234567890"})
    assert r.status_code == 503 and r.json()["reason"] == "upstream_error" and "인증키" not in r.text


def test_httpx_logger_is_quiet():
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING


def test_odd_tax_label_is_trimmed_and_unformatted():
    r = bl._map_response(_item(tax="**" + "가" * 100 + "**", tax_cd="99"))
    assert r.tax_type is None and "*" not in r.tax_type_raw and len(r.tax_type_raw) <= bl.TAX_LABEL_MAX


def test_number_parts_never_in_response_or_log(erp_client, fake_nts, caplog):
    with caplog.at_level(logging.DEBUG):
        r = erp_client.post("/business/lookup", json={"business_number": "123-45-67890"})
    assert "67890" not in r.text and "67890" not in caplog.text


def test_settings_repr_hides_key():
    assert FAKE_KEY not in repr(settings) and FAKE_KEY not in str(settings.nts_service_key)


def test_no_key_does_not_use_rate_slot(erp_client, fake_nts, monkeypatch):
    monkeypatch.setattr(settings, "nts_lookup_per_minute", 1)
    monkeypatch.setattr(settings, "nts_service_key", None)
    assert erp_client.post("/business/lookup", json={"business_number": "1234567890"}).json()["reason"] == "no_key"
    monkeypatch.setattr(settings, "nts_service_key", SecretStr(FAKE_KEY))
    assert erp_client.post("/business/lookup", json={"business_number": "1234567890"}).status_code == 200


def test_demo_bad_format_and_no_session_header(erp_client, fake_nts, monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", True)
    assert erp_client.post("/business/lookup", json={"business_number": "12"}).status_code == 422
    r = erp_client.post("/business/lookup", json={"business_number": "000-00-00001"})  # 세션 헤더 없이도 동작
    assert r.status_code == 200 and r.json()["tax_type"] == "general" and not fake_nts["calls"]


def test_lookup_rejects_foreign_host(erp_client, fake_nts):
    r = erp_client.post("/business/lookup", json={"business_number": "1234567890"}, headers={"Host": "evil.example"})
    assert r.status_code == 400 and not fake_nts["calls"]
