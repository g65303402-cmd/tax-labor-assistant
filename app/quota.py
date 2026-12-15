"""공개 데모 질문 수 한도 (보안 감사 지적: 컨테이너 메모리 카운터는 재시작·컨테이너 추가로 우회된다).

- 하루 전체 한도(demo_daily_limit)와 방문자(IP)별 하루 한도(demo_ip_daily_limit)를 함께 센다.
- 저장소: settings.demo_quota_dict가 있으면 Modal Dict(컨테이너 사이 공유, 재시작 뒤에도 유지),
  없으면 프로세스 메모리(로컬 실행용). 두 한도가 모두 0이면 아무것도 세지 않는다.
- IP는 원문 대신 해시 앞 16자리만 저장한다 (방문자 개인정보 최소화).
- 저장소 오류가 나면 비용 보호를 위해 질문을 막는다 (fail closed).
"""
import hashlib
import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Protocol

from app.config import settings

log = logging.getLogger(__name__)
KST = timezone(timedelta(hours=9))  # 컨테이너는 UTC라 직접 고정한다 (tzdata 불필요)

DAILY_LIMIT_MESSAGE = "오늘 데모 질문 한도에 도달했습니다. 내일 다시 오시거나 GitHub README의 로컬 실행 방법을 참고해 주세요."
CLIENT_LIMIT_MESSAGE = "이 기기에서 오늘 쓸 수 있는 데모 질문을 모두 사용했습니다. 내일 다시 오시거나 GitHub README의 로컬 실행 방법을 참고해 주세요."
STORE_ERROR_MESSAGE = "데모 서버 상태를 확인하지 못했습니다. 잠시 뒤 다시 시도해 주세요."


class Store(Protocol):
    """get/put만 쓰는 키-값 저장소."""

    def get(self, key: str, default: int = 0) -> int: ...
    def put(self, key: str, value: int) -> None: ...


class MemoryStore:
    """프로세스 메모리 저장소 (로컬·테스트용)."""

    def __init__(self) -> None:
        self.data: dict[str, int] = {}

    def get(self, key: str, default: int = 0) -> int:
        return self.data.get(key, default)

    def put(self, key: str, value: int) -> None:
        self.data[key] = value


_lock = threading.Lock()
_store: Store | None = None


def get_store() -> Store:
    """설정에 따라 저장소를 한 번만 만든다. modal 패키지는 클라우드에서만 필요하다."""
    global _store
    if _store is None:
        if settings.demo_quota_dict:
            import modal  # 로컬 실행에는 필요 없으므로 여기서만 불러온다

            _store = modal.Dict.from_name(settings.demo_quota_dict, create_if_missing=True)
        else:
            _store = MemoryStore()
    return _store


def _client_key(client: str) -> str:
    return hashlib.sha256(client.encode()).hexdigest()[:16]


def take(client: str | None) -> str | None:
    """질문 1개를 쓸 수 있으면 세고 None, 한도를 넘었으면 안내 문구를 돌려준다.

    여러 컨테이너가 동시에 get→put 하면 몇 개 더 통과할 수 있다 (대략적인 상한이면 충분하다).
    """
    daily, per_client = settings.demo_daily_limit, settings.demo_ip_daily_limit
    if daily <= 0 and per_client <= 0:
        return None
    day = datetime.now(KST).strftime("%Y-%m-%d")  # 한국 시간 자정에 초기화
    total_key = f"{day}:all"
    client_key = f"{day}:c:{_client_key(client or 'unknown')}"
    try:
        with _lock:
            store = get_store()
            total = store.get(total_key, 0)
            used = store.get(client_key, 0)
            if daily > 0 and total >= daily:
                return DAILY_LIMIT_MESSAGE
            if per_client > 0 and used >= per_client:
                return CLIENT_LIMIT_MESSAGE
            store.put(total_key, total + 1)
            store.put(client_key, used + 1)
    except Exception:  # 저장소 장애 시 비용 보호를 위해 막는다
        log.exception("질문 한도 저장소 오류")
        return STORE_ERROR_MESSAGE
    return None
