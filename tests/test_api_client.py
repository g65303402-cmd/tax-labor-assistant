"""ERP 공용 API 클라이언트(ui/api_client.py) 테스트. httpx.MockTransport로 서버 없이 돈다."""
import logging

import httpx

from ui import api_client
from ui.api_client import build_headers, call, send


def make_client(handler) -> httpx.Client:
    return httpx.Client(base_url="http://api.test", transport=httpx.MockTransport(handler))


def respond(status: int, body=None, headers=None):
    def handler(_request: httpx.Request) -> httpx.Response:
        if body is None:
            return httpx.Response(status, headers=headers)
        if isinstance(body, str):
            return httpx.Response(status, text=body, headers=headers)
        return httpx.Response(status, json=body, headers=headers)
    return handler


def test_headers_only_in_demo():
    assert build_headers(False, "a" * 32, "1.2.3.4") == {}
    assert build_headers(None, "a" * 32, "1.2.3.4") == {}  # 데모 여부를 모르면 붙이지 않는다
    assert build_headers(True, "a" * 32, "1.2.3.4") == {"X-Demo-Session": "a" * 32, "X-Demo-Client": "1.2.3.4"}
    assert build_headers(True, "a" * 32, None) == {"X-Demo-Session": "a" * 32}


def test_sent_headers_demo_vs_local():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(dict(request.headers))
        return httpx.Response(200, json={"employees": []})

    client = make_client(handler)
    call(client, "GET", "/employees", demo=False, session_id=lambda: "s" * 32, visitor="9.9.9.9")
    call(client, "GET", "/employees", demo=True, session_id=lambda: "s" * 32, visitor="9.9.9.9")
    assert "x-demo-session" not in seen[0] and "x-demo-client" not in seen[0]
    assert seen[1]["x-demo-session"] == "s" * 32 and seen[1]["x-demo-client"] == "9.9.9.9"
    assert "origin" not in seen[1]  # 서버에서 부르므로 Origin이 없다 (로컬 CSRF 방어와 충돌 없음)


def test_success_and_new_session_flag():
    r = send(make_client(respond(200, {"count": 0}, {"X-Demo-Session-New": "1"})), "GET", "/employees")
    assert r.ok and r.data == {"count": 0} and r.new_session
    r = send(make_client(respond(204)), "DELETE", "/employees/1")
    assert r.ok and r.status == 204 and not r.new_session


def test_error_classification():
    cases = {
        400: ({"error": "직원은 최대 10명까지 등록할 수 있습니다."}, "직원은 최대 10명까지 등록할 수 있습니다."),
        404: ({"error": "직원을 찾을 수 없습니다."}, api_client.NOT_FOUND_MESSAGE),
        409: ({"error": "확정된 급여대장이 있습니다."}, "확정된 급여대장이 있습니다."),
        422: ({"error": "입력값이 올바르지 않습니다.", "fields": [{"field": "name", "message": "x"}, "bad"]},
              api_client.VALIDATION_MESSAGE),
        429: ({"error": "짧은 시간에 데모 세션을 너무 많이 만들었습니다. 잠시 뒤 다시 시도해 주세요."}, None),
        503: ({"error": "데모가 붐비고 있습니다. 잠시 뒤 다시 시도해 주세요."}, None),
        500: ({"error": "내부 오류 상세"}, "서버 오류가 났습니다 (HTTP 500). 다시 시도해 주세요."),
    }
    for status, (body, expected) in cases.items():
        r = send(make_client(respond(status, body)), "GET", "/x")
        assert not r.ok and r.status == status and r.kind == "http"
        if expected:
            assert r.error == expected, status
    r = send(make_client(respond(422, cases[422][0])), "POST", "/employees")
    assert r.fields == [{"field": "name", "message": "x"}]
    r = send(make_client(respond(503, cases[503][0])), "GET", "/x")
    assert r.soft and r.error == cases[503][0]["error"]  # 서버 문구에 이미 '잠시 뒤'가 있으면 덧붙이지 않음
    r = send(make_client(respond(429, cases[429][0])), "GET", "/x")
    assert r.soft and "너무 많이" in r.error and r.error.count("잠시 뒤") == 1
    r = send(make_client(respond(503, {"error": "요청이 많습니다."})), "GET", "/x")
    assert r.error.endswith(api_client.BUSY_SUFFIX)


def test_non_json_and_html_errors_hide_body():
    r = send(make_client(respond(502, "<html>Bad gateway secret</html>")), "GET", "/x")
    assert r.error == "서버 오류가 났습니다 (HTTP 502). 다시 시도해 주세요." and "secret" not in r.error
    r = send(make_client(respond(200, "not json")), "GET", "/x")
    assert not r.ok and "HTTP 200" in r.error
    r = send(make_client(respond(503, "upstream down")), "GET", "/x")
    assert r.error.startswith("서버 오류가 났습니다")


def test_connect_failure_and_timeout():
    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    def slow(request):
        raise httpx.ReadTimeout("slow", request=request)

    r = send(make_client(refuse), "GET", "/x")
    assert not r.ok and r.kind == "connect" and r.error == api_client.CONNECT_MESSAGE and r.status == 0
    r = send(make_client(refuse), "GET", "/x", demo=True)
    assert r.error == api_client.CONNECT_MESSAGE_DEMO
    r = send(make_client(slow), "POST", "/employees", json={})
    assert r.kind == "timeout" and r.error == api_client.TIMEOUT_MESSAGE


def test_session_error_retries_once_with_new_id():
    sessions = []

    def handler(request: httpx.Request) -> httpx.Response:
        sessions.append(request.headers.get("x-demo-session"))
        return httpx.Response(400, json={"error": "세션 정보가 없습니다. 페이지를 새로고침해 주세요."})

    renewed = iter(["n" * 32, "m" * 32])
    r = call(make_client(handler), "GET", "/employees", demo=True, session_id=lambda: "o" * 32,
             renew_session=lambda: next(renewed))
    assert sessions == ["o" * 32, "n" * 32]  # 한 번만 다시 시도
    assert r.status == 400

    sessions.clear()
    call(make_client(handler), "GET", "/employees", demo=False, session_id=lambda: "o" * 32,
         renew_session=lambda: "n" * 32)
    assert sessions == [None]  # 로컬은 재시도하지 않는다

    sessions.clear()
    call(make_client(respond(400, {"error": "직원은 최대 10명까지 등록할 수 있습니다."})), "POST", "/employees",
         demo=True, session_id=lambda: "o" * 32, renew_session=lambda: sessions.append("renew") or "n" * 32)
    assert sessions == []  # 다른 400은 재시도하지 않는다


def test_logs_have_no_names_or_amounts(caplog):
    body = {"name": "로그금지이름", "wage_amount": 2_800_000}
    with caplog.at_level(logging.INFO, logger="ui.api_client"):
        send(make_client(respond(422, {"error": "입력값이 올바르지 않습니다.", "fields": []})), "POST", "/employees",
             json=body)
        send(make_client(respond(500, {"error": "x"})), "PUT", "/employees/1", json=body)
    text = caplog.text
    assert "로그금지이름" not in text and "2800000" not in text and "2,800,000" not in text
    assert "/employees" in text
