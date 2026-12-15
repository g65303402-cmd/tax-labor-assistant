"""출력 검증(가드레일): 답변을 내보내기 전에 '알려진 오답'을 찾아 고친다.

배경: 모델이 "직원 3명이면 주휴수당 의무가 없다"(틀림)고 답하는 일이 평가 3회 중 2회 나왔고,
시스템 프롬프트에 규정 목록을 넣어도 막히지 않았다 (docs/evaluation.md). 모델의 사전 지식이 프롬프트보다 강해서,
답변을 검사해 고치는 단계를 따로 둔다.

동작
1. 답변을 문장으로 나눠 규칙별 패턴(주제어 + 틀린 주장)을 찾는다. 반박 문장("…라는 건 오해입니다")과
   정당한 조건 설명("주 15시간 미만이면 주휴수당이 없다")은 잡지 않는다.
2. 걸리면 LLM에게 올바른 사실(조문 포함)을 주고 답변을 한 번 다시 쓰게 한다.
3. 다시 써도 걸리면 답변 맨 앞에 정정 문구를 붙인다. 틀린 답을 그대로 내보내지 않는다.

규칙은 평가에서 실제로 관찰된 오답만 넣는다. 새 오답이 관찰되면 규칙과 테스트를 함께 추가한다.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_SPACE = re.compile(r"\s+")
_MARKUP = re.compile(r"[*_`#>~]")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
# 같은 문장에 있으면 틀린 주장을 반박하는 문장으로 본다
_REBUTTAL = (
    "오해", "잘못알", "잘못된", "사실이아니", "사실과다르", "사실과다릅", "틀린", "틀렸", "그렇지않", "알려져", "알고계시",
    "생각하시", "아시는분",
)
# 조건문·이중 부정은 "의무 없음" 주장이 아니다: "지급하지 않으면 임금체불", "안 줘도 되는 것은 아닙니다" (QA 지적)
_NOT_A_CLAIM = ("않으면", "않을경우", "않는경우", "것은아니", "것은아닙", "건아니", "건아닙")
# "5인 미만 사업장에 해당하지 않습니다"처럼 규모 표현 뒤에 부정이 오면 소규모 사업장이 아니다 (QA 지적)
_SIZE_NEGATED = ("해당하지않", "해당되지않", "아니", "아닙")

# "직원 3명", "4명 이하", "5인 미만", "소규모" 같은 사업장 규모 표현
_SMALL_SIZE = r"(?:5인미만|5명미만|4인이하|4명이하|소규모|(?<!\d)[1-4]명(?!이상)|5인이상(?:사업장)?(?:에만|에서만)|5명이상(?:사업장)?(?:에만|에서만))"
# 의무가 없다는 결론 표현
_DENY = r"(?:의무가없|의무는없|않아도|안줘도|안주셔도|주지않|지급하지않|대상이아니|대상이아닙|대상은아니|대상은아닙|적용되지않|포함되지않|해당하지않|필요없|필요가없)"


# 한 문장 검사 길이 상한. 줄바꿈 없는 긴 출력에서 정규식이 CPU를 오래 잡지 않게 한다 (보안 감사 지적)
_MAX_SENTENCE = 2000


def _normalize(text: str) -> str:
    """전각 문자(５인)는 NFKC로 풀고, 보이지 않는 문자(제로폭 공백 등 Cf 범주)·공백·마크다운 기호·쉼표를 지운다."""
    text = "".join(ch for ch in unicodedata.normalize("NFKC", text) if unicodedata.category(ch) != "Cf")
    return _SPACE.sub("", _MARKUP.sub("", text)).replace(",", "")


def _sentences(text: str) -> list[str]:
    return [n[:_MAX_SENTENCE] for part in _SENTENCE_SPLIT.split(text) if (n := _normalize(part))]


_SIZE_RE = re.compile(_SMALL_SIZE)
_DENY_RE = re.compile(_DENY)
# "가산임금은 적용되지 않지만 주휴수당은 적용됩니다"처럼 대조로 이어진 절은 나눠 본다 (실제 답변에서 오탐이 났던 형태)
_CONTRAST = re.compile(r"지만|으나")


@dataclass(frozen=True)
class Rule:
    """틀린 주장 하나. 탐지: (주제어 + 의무 없음 표현이 같은 절, 문장에 소규모 표현) 또는 scope 패턴."""

    id: str
    subject: str | None  # 이 주제어와 의무 없음 표현이 같은 절에 있어야 한다 (None이면 scope만 본다)
    fact: str  # 다시 쓰게 할 때 LLM에 주는 올바른 사실
    correction: str  # 다시 써도 고쳐지지 않을 때 답변 앞에 붙이는 정정 문구
    scope: re.Pattern | None = None  # 의무 없음 표현 없이도 틀린 주장 (예: "주휴수당은 5인 이상 사업장에만")
    unless: tuple[str, ...] = ()  # 이 말이 같은 문장에 있으면 정당한 조건 설명으로 본다
    skip_if_answer: re.Pattern | None = None  # 답변에 이 패턴이 (부정 없이) 있으면 규칙 자체를 건너뛴다

    def matches(self, sentence: str) -> bool:
        if self.scope is not None and self.scope.search(sentence):
            return True
        if self.subject is None or not _SIZE_RE.search(sentence):
            return False
        return any(self.subject in c and _DENY_RE.search(c) for c in _CONTRAST.split(sentence))


RULES: tuple[Rule, ...] = (
    Rule(
        id="under5_weekly_holiday",
        subject="주휴수당",  # "주휴일 근로에 가산수당이 적용되지 않는다"(맞는 설명)를 잡지 않게 "주휴"가 아니라 "주휴수당"

        scope=re.compile(r"주휴(?:수당)?[은는이가]?(?:상시)?5[인명]이상(?:사업장|사업체)?(?:에만|에서만)"),
        fact=(
            "주휴일·주휴수당(근로기준법 제55조 제1항)은 상시 4명 이하 사업장에도 적용된다 (근로기준법 제11조 제2항, 시행령 [별표 1]). "
            "(별표 1 원문은 이 저장소의 법령 PDF에 없어 시드 가이드 요약에 근거한다.) "
            "사업장 규모와 관계없이 1주 소정근로시간 15시간 이상이고 개근하면 주휴수당을 줘야 하며, "
            "주 15시간 미만 근로자만 제외된다 (제18조 제3항)."
        ),
        correction="정정: 주휴수당은 상시 4명 이하 사업장에도 적용됩니다. 주 15시간 미만 근로자만 제외됩니다 (근로기준법 제55조 제1항, 제18조 제3항).",
        unless=("15시간미만", "15시간이되지", "15시간이안되", "15시간에미치지", "15시간을넘지", "개근하지", "결근", *_NOT_A_CLAIM),
    ),
    Rule(
        id="under5_severance",
        subject="퇴직금",
        scope=re.compile(r"퇴직금[은는이가]?(?:상시)?5[인명]이상(?:사업장|사업체)?(?:에만|에서만)"),
        fact=(
            "퇴직금은 근로자를 사용하는 모든 사업에 적용되며 5인 미만 사업장도 예외가 아니다 (근로자퇴직급여 보장법 제3조). "
            "계속근로 1년 미만이거나 4주 평균 주 15시간 미만인 근로자만 제외된다 (같은 법 제4조 제1항)."
        ),
        correction="정정: 퇴직금은 5인 미만 사업장에도 적용됩니다. 계속근로 1년 미만이거나 주 15시간 미만인 근로자만 제외됩니다 (근로자퇴직급여 보장법 제3조·제4조).",
        unless=("1년미만", "1년이안되", "1년이되지", "15시간미만", "15시간이되지", "15시간이안되", "15시간을넘지", "퇴직연금", *_NOT_A_CLAIM),
    ),
    Rule(
        id="minimum_wage_by_size",
        subject="최저임금",
        scope=re.compile(r"^(?=.*최저임금).*근로자수에따라(?:최저임금)?(?:적용법이)?(?:달라(?!지지않)|다릅|다르(?!지않))"),
        fact="최저임금은 사업장 규모와 관계없이 근로자를 사용하는 모든 사업에 똑같이 적용된다 (최저임금법 제3조).",
        correction="정정: 최저임금은 사업장 규모(근로자 수)와 관계없이 모든 사업장에 똑같이 적용됩니다 (최저임금법 제3조).",
    ),
    Rule(
        id="overtime_limit",
        subject=None,
        # 한도 주장일 때만 잡는다: 사용자가 말한 "연장근로 13시간"을 되풀이한 계산 문장은 잡지 않는다 (QA 지적)
        scope=re.compile(r"^(?=.*(?:한도|최대|최장|까지가능|가능시간|까지허용|가능합니다))(?:.*(?<!\d)13시간|.*(?<!\d)53시간)"),
        fact=(
            "상시 5명 이상 사업장에서 연장근로는 당사자 합의로 1주 12시간까지이며, 법정 근로시간 40시간과 합쳐 1주 최대 52시간이다 "
            "(근로기준법 제50조·제53조 제1항, 특별한 사정이 있으면 고용노동부 장관 인가로 연장할 수 있다: 제53조 제4항). "
            "상시 4명 이하 사업장에는 이 근로시간 제한이 적용되지 않는다."
        ),
        correction=(
            "정정: 상시 5명 이상 사업장의 연장근로 한도는 1주 12시간이고, 법정 근로시간과 합쳐 1주 최대 52시간입니다 "
            "(근로기준법 제53조 제1항, 특별연장 인가 예외는 제53조 제4항)."
        ),
        unless=("위반", "위법", "넘어", "넘으", "넘기", "초과하", "안됩니다"),
        # 4명 이하 사업장 답변에는 연장 한도 정정을 붙이지 않는다 (제53조 미적용)
        skip_if_answer=_SIZE_RE,
    ),
)


def _affirmed(pattern: re.Pattern, text: str) -> bool:
    """패턴이 부정 없이 쓰였는지: "5인 미만 사업장입니다"는 True, "5인 미만 사업장에 해당하지 않습니다"는 False."""
    return any(not any(n in text[m.end() : m.end() + 12] for n in _SIZE_NEGATED) for m in pattern.finditer(text))


def find_violations(answer: str) -> list[Rule]:
    """답변에서 알려진 틀린 주장을 찾는다 (규칙당 한 번)."""
    found: list[Rule] = []
    sentences = _sentences(answer)
    whole = "".join(sentences)
    for rule in RULES:
        if rule.skip_if_answer is not None and _affirmed(rule.skip_if_answer, whole):
            continue
        for s in sentences:
            if any(r in s for r in _REBUTTAL) or any(u in s for u in rule.unless):
                continue
            if rule.matches(s):
                found.append(rule)
                break
    return found


def rewrite_request(violations: list[Rule]) -> str:
    """LLM에게 답변을 다시 쓰게 할 때 보내는 메시지."""
    facts = "\n".join(f"- {r.fact}" for r in violations)
    return (
        "방금 답변에 사실과 다른 내용이 있다. 아래 올바른 사실에 맞게 답변 전체를 다시 써라. "
        "틀린 문장을 그대로 남기거나 '정정합니다' 같은 말을 붙이지 말고, 처음부터 맞게 답한 것처럼 쓴다.\n" + facts
    )


def prepend_corrections(answer: str, violations: list[Rule]) -> str:
    """다시 써도 고쳐지지 않았을 때: 답변 앞에 정정 문구를 붙여 틀린 안내가 그대로 나가지 않게 한다."""
    notes = "\n".join(f"> ⚠️ {r.correction}" for r in violations)
    return f"{notes}\n\n{answer}"


# ---------------------------------------------------------------------------
# 계약서 생성 확인: 도구가 계약서를 만들지 않았는데 "계약서를 작성했다/요약"이라고 답하는 경우
# (QA 3단계 확인: 새 직원 계약서 요청 3번 중 1번, 도구를 부르지 않고 '계약서 요약'을 지어냄)
# 이 검사는 답변 문장만이 아니라 '이번 턴에 실제로 문서가 만들어졌는지'를 함께 봐야 해서 에이전트가 호출한다.
# ---------------------------------------------------------------------------
_CONTRACT_REQUEST = re.compile(r"계약서")
# 계약서를 '만들어 달라'는 요청일 때만 검사한다. 법령 질문("작성해야 하나요?"), 검토·후속 질문("만든 계약서 요약해줘")은
# 답에 "작성된 근로계약서"가 자연스럽게 나오므로 제외한다 (QA 지적: 오탐).
_CONTRACT_MAKE_REQUEST = re.compile(r"(?:만들어|작성해|생성해|다시써|써)(?:줘|주세요|주실|줄래|달라|드려)")
_CONTRACT_CLAIM = re.compile(
    r"계약서요약"
    r"|(?:작성|생성|완성)(?:된|한)(?:근로)?계약서"
    r"|계약서(?:가|를|이|는)?(?:작성|생성|완성)(?:되었|됐|했|하였|완료|이완료)"
    r"|계약서(?:가|를)?만들(?:었|어졌|어드렸)"
)
# "아직 만들어지지 않았다", "작성되면" 같은 부정·조건 문장은 주장이 아니다
_CONTRACT_NOT_CLAIM = ("않았", "않습", "못했", "아직", "되면", "하면", "드리겠", "할게", "할수있", "전에")

CONTRACT_NUDGE = (
    "방금 답변은 계약서가 만들어진 것처럼 썼지만, 이번 대화에서 generate_employment_contract 결과로 계약서 문서가 "
    "만들어지지 않았다. 지금까지 사용자가 말한 값으로 generate_employment_contract를 호출하고, "
    "결과에 missing_fields가 있으면 그 항목만 물어본다. 계약서 내용을 직접 지어내지 않는다."
)
CONTRACT_NOT_MADE = (
    "> ⚠️ 근로계약서는 아직 만들어지지 않았습니다. 계약서가 완성되면 화면에 계약서 본문과 내려받기 버튼이 따로 표시됩니다. "
    "아래 내용은 참고용이며, 빠진 정보를 알려주시면 계약서를 만들어 드립니다."
)


def claims_contract(question: str, answer: str) -> bool:
    """계약서 요청에 대해 '계약서를 만들었다/요약' 식으로 답했는지. 문서가 실제로 만들어졌는지는 호출하는 쪽이 본다."""
    q = _normalize(question or "")
    if not (_CONTRACT_REQUEST.search(q) and _CONTRACT_MAKE_REQUEST.search(q)):
        return False
    for s in _sentences(answer or ""):
        if _CONTRACT_CLAIM.search(s) and not any(w in s for w in _CONTRACT_NOT_CLAIM):
            return True
    return False
