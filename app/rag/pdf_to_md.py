"""국가법령정보센터(law.go.kr)에서 내려받은 법령 PDF를 조문 단위 Markdown으로 바꾼다.

법제처 Open API를 쓸 수 없을 때의 대안이다. law.go.kr에서 법령 본문을 'PDF로 저장'해 data/raw/에 두고 실행한다.
실행: uv run python -m app.rag.pdf_to_md   → data/raw/<법령명>.md 생성 (이후 python -m app.rag.ingest)

PDF 구조와 처리
- 앞부분 목차(조문 제목만 나열)       → 본문 첫 조문 전까지 버린다
- 쪽마다 "법제처 N 국가법령정보센터" + 법령명 머리글 → 지운다
- 장·절 제목("제2장 근로계약")        → 지운다 (조문 구분에 방해)
- 같은 조문이 두 번 나오면 두 번째는 시행 예정 개정본("[시행일: 2027. 6. 10.] 제60조")
                                     → 제목에 "[2027. 6. 10. 시행 예정]"을 붙여 현행과 구분한다
- 부칙(과거 개정의 경과 규정)          → 버린다
- 별표                                → PDF에는 제목만 있어 내용이 없다 (law.go.kr에서 별도 파일로 제공)
- PDF 줄바꿈은 글자 폭 기준이라 문장 중간에서 끊긴다 → 항(①)·호(1.) 시작이 아니면 앞 줄에 이어 붙인다
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from app.config import settings

# "근로기준법(법률)(제21784호)(20261210).pdf" → 법령명, 시행일
FILENAME_RE = re.compile(r"^(?P<name>.+?)\((?:법률|대통령령|총리령|부령)[^)]*\)\(제\d+호\)\((?P<date>\d{8})\)$")
# 조문 제목: "제60조(연차 유급휴가) ..." 또는 삭제된 조문 "제35조 삭제 <...>"
# 괄호를 필수로 둬야 "제53조제1항에 따른 ..."처럼 줄 첫머리에 온 조문 인용을 새 조문으로 착각하지 않는다
ARTICLE_HEAD_RE = re.compile(r"^(?P<head>제\d+조(?:의\d+)?(?:\([^)]*\)|(?=\s*삭제)))\s*(?P<rest>.*)$")
PAGE_HEADER_RE = re.compile(r"^법제처\s+\d+\s+국가법령정보센터$")
CHAPTER_RE = re.compile(r"^제\d+(?:장|절|관)(?:의\d+)?\s")
PENDING_RE = re.compile(r"^\[시행일:\s*(?P<date>[\d.\s]+?)\.?\]\s*(?P<arts>.*)$")
# 앞 줄에 이어 붙이지 않고 새 줄로 시작하는 것들: 항(①), 호(1.), 목(가.), 개정 이력([전문개정 ...])
# 호 번호는 1~2자리 + 뒤에 숫자가 오지 않을 때만 ("2012. 2. 1.>"처럼 날짜로 시작하는 줄은 이어 붙인다)
NEW_LINE_RE = re.compile(r"^(?:[①-⑳]|\d{1,2}\.\s(?!\d)|[가-하]\.\s|\[)")


def _join_wrapped(lines: list[str]) -> list[str]:
    out: list[str] = []
    for line in lines:
        if out and not NEW_LINE_RE.match(line):
            prev = out[-1]
            # 한글-한글 사이에서 끊긴 줄은 단어 중간인 경우가 많아 붙이고, 그 외(숫자·기호)는 띄운다
            glue = "" if re.search(r"[가-힣]$", prev) and re.match(r"[가-힣]", line) else " "
            out[-1] = prev + glue + line
        else:
            out.append(line)
    return out


def parse_law_text(text: str, law_name: str) -> list[dict]:
    """PDF에서 뽑은 텍스트 → [{"title": "제60조(연차 유급휴가) 근로기준법", "lines": [...], "pending": None}, ...]"""
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or PAGE_HEADER_RE.match(line) or line == law_name:
            continue
        if line.startswith("부칙 <") or line == "부칙":
            break  # 부칙부터 끝까지 버린다
        lines.append(line)

    articles: list[dict] = []
    in_body = False
    for line in lines:
        m = ARTICLE_HEAD_RE.match(line)
        # 목차의 조문 줄은 제목만 있고, 본문의 조문 줄은 제목 뒤에 내용이 이어진다
        if m and (m.group("rest") or in_body):
            in_body = True
            articles.append({"head": m.group("head"), "lines": [m.group("rest")] if m.group("rest") else [], "pending": None})
            continue
        if not in_body or CHAPTER_RE.match(line):
            continue
        p = PENDING_RE.match(line)
        if p and articles:
            articles[-1]["pending"] = re.sub(r"\s+", " ", p.group("date")).strip()
            continue
        articles[-1]["lines"].append(line)

    for a in articles:
        a["lines"] = _join_wrapped(a["lines"])
        suffix = f" [{a['pending']}. 시행 예정]" if a["pending"] else ""
        a["title"] = f"{a['head']} {law_name}{suffix}"
    return articles


def to_markdown(articles: list[dict], law_name: str, effective: date, source_file: str) -> str:
    parts = [
        f"# {law_name}\n",
        f"> 출처: 국가법령정보센터(law.go.kr) PDF `{source_file}`, {effective:%Y. %m. %d.} 시행본. 부칙·별표 내용 제외.\n",
    ]
    for a in articles:
        body = "\n\n".join(a["lines"])  # 항 사이를 빈 줄로 → 긴 조문은 ingest에서 항 단위로 다시 나뉜다
        parts.append(f"{a['title']}\n\n{body}\n")
    return "\n".join(parts)


def convert(pdf: Path) -> Path:
    from pypdf import PdfReader

    m = FILENAME_RE.match(pdf.stem)
    if not m:
        raise ValueError(f"law.go.kr에서 받은 파일 이름 형식이 아닙니다: {pdf.name}")
    law_name = m.group("name")
    effective = date(int(m.group("date")[:4]), int(m.group("date")[4:6]), int(m.group("date")[6:]))
    text = "\n".join(page.extract_text() or "" for page in PdfReader(pdf).pages)
    articles = parse_law_text(text, law_name)
    if not articles:
        raise ValueError(f"조문을 찾지 못했습니다: {pdf.name}")
    out = pdf.with_name(f"{law_name.replace(' ', '_')}.md")
    out.write_text(to_markdown(articles, law_name, effective, pdf.name), encoding="utf-8")
    pending = sum(1 for a in articles if a["pending"])
    print(f"{pdf.name} → {out.name}: 조문 {len(articles)}개 (시행 예정 {pending}개)")
    return out


def main() -> None:
    pdfs = sorted(Path(settings.raw_dir).glob("*.pdf"))
    if not pdfs:
        raise SystemExit(f"{settings.raw_dir}에 PDF가 없습니다. law.go.kr에서 법령 본문을 PDF로 저장해 넣으세요.")
    for pdf in pdfs:
        if re.search(r" \(\d+\)\.pdf$", pdf.name):  # 브라우저가 같은 파일을 두 번 받으면 붙이는 " (1)" 사본은 건너뛴다
            print(f"건너뜀 (중복 다운로드 사본): {pdf.name}")
            continue
        convert(pdf)


if __name__ == "__main__":
    main()
