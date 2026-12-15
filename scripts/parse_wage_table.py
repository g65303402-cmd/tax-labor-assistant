"""근로소득 간이세액표(소득세법 시행령 [별표 2]) PDF → data/tax CSV 변환·검증.

사용법 (원본 PDF는 law.go.kr에서 받는다)
  uv run python scripts/parse_wage_table.py <PDF>

받는 PDF 두 종류
- 별표 2만 담긴 PDF (별표·서식 → [별표 2]): SHA-256이 app/tools/tax_rates.py 값과 같아야 한다.
- 시행령 전체 PDF (본문 → 저장 → PDF, 뒤에 별표가 붙어 있음): 파일 해시는 시행령이 바뀔 때마다 달라지므로,
  "[별표 2] <개정 2026. 2. 27.>" 머리말이 있는 쪽부터 "[별표 3]" 직전 쪽까지만 읽는다. 개정일이 다르면 중단한다.
- 어느 쪽이든 행 수·구간 연속·세액 순서를 검사한다. 개정판이면 tax_rates.py와 README를 함께 갱신한다.
- 출력 열: min_k,max_k,fam1..fam11 (월급여 천원, 세액 원, "-"는 0). 구간은 [min_k, max_k).
  마지막 줄 min_k=max_k=10000은 월급여가 정확히 1,000만원인 행(1,000만원 초과 산식의 기준 세액).
"""
from __future__ import annotations

import csv
import hashlib
import itertools
import re
import sys
from pathlib import Path

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.tools.tax_rates import CURRENT, TAX_DATA_DIR

ROW = re.compile(r"^([\d,]+) ([\d,]+) (.+)$")
TOP_ROW = re.compile(r"^10,000천원 (.+)$")
AMENDED = "2026. 2. 27."  # 지금 쓰는 별표 2의 개정일 (tax_rates.py의 effective_from 2026-03-01과 짝)
TABLE_HEADER = re.compile(r"\[별표 2\]\s*<개정 ([\d. ]+?)>\s*근로소득 간이세액표")


def _won(token: str) -> int:
    return 0 if token == "-" else int(token.replace(",", ""))


def parse(text: str) -> list[list[int]]:
    """PDF 본문 글자에서 표 행을 뽑는다. 숫자가 11개(가족 1~11명)인 줄만 쓴다."""
    rows: list[list[int]] = []
    top: list[int] | None = None
    for line in text.splitlines():
        line = line.strip()
        if m := TOP_ROW.match(line):
            values = m.group(1).split()
            if len(values) == 11:
                top = [10000, 10000, *map(_won, values)]
            continue
        m = ROW.match(line)
        if not m or len(values := m.group(3).split()) != 11:
            continue
        rows.append([_won(m.group(1)), _won(m.group(2)), *map(_won, values)])
    if top is None:
        raise SystemExit("월급여 10,000천원 행을 찾지 못했습니다.")
    return [*rows, top]


def validate(rows: list[list[int]]) -> None:
    """행 수, 구간 연속성, 가족 수가 늘수록 세액이 줄거나 같은지 확인한다."""
    brackets = rows[:-1]
    if len(brackets) != CURRENT.wage_table_rows:
        raise SystemExit(f"구간 수가 {len(brackets)}개입니다 (예상 {CURRENT.wage_table_rows}개).")
    if brackets[0][0] != 770 or brackets[-1][1] != 10000:
        raise SystemExit("표 범위가 770천원~10,000천원이 아닙니다.")
    for a, b in itertools.pairwise(brackets):
        if a[1] != b[0]:
            raise SystemExit(f"구간이 끊겼습니다: {a[:2]} → {b[:2]}")
    for row in rows:
        taxes = row[2:]
        if taxes != sorted(taxes, reverse=True):
            raise SystemExit(f"가족 수가 늘었는데 세액이 커진 행: {row[:2]}")


def table_text(pdf: Path) -> tuple[str, str]:
    """PDF에서 별표 2 글자만 꺼낸다. (본문 글자, 확인 방법 설명)을 돌려준다."""
    pages = [page.extract_text() or "" for page in PdfReader(pdf).pages]
    digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
    if digest == CURRENT.wage_table_sha256:
        return "\n".join(pages), "별표 2 PDF, SHA-256 일치"

    starts = [i for i, t in enumerate(pages) if TABLE_HEADER.search(t[:400])]
    if not starts:
        raise SystemExit(
            f"별표 2 PDF 해시가 다르고, 시행령 전체 PDF에서도 별표 2 머리말을 찾지 못했습니다.\n  받은 파일: {digest}\n"
            f"  기준 값:   {CURRENT.wage_table_sha256}"
        )
    start = starts[0]
    amended = re.sub(r"\s+", " ", TABLE_HEADER.search(pages[start][:400]).group(1)).strip()
    if amended != AMENDED:
        raise SystemExit(f"별표 2 개정일이 {amended}입니다 (기준 {AMENDED}). 개정판이면 tax_rates.py와 README를 갱신하세요.")
    end = next((i for i in range(start + 1, len(pages)) if "[별표 3]" in pages[i][:400]), len(pages))
    return "\n".join(pages[start:end]), f"시행령 전체 PDF {start + 1}~{end}쪽, 별표 2 <개정 {amended}>"


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    pdf = Path(sys.argv[1])
    text, source = table_text(pdf)
    rows = parse(text)
    validate(rows)
    out = TAX_DATA_DIR / CURRENT.wage_table_file
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["min_k", "max_k", *[f"fam{i}" for i in range(1, 12)]])
        writer.writerows(rows)
    print(f"{pdf.name} → {out.relative_to(ROOT)}: 구간 {len(rows) - 1}개 + 1,000만원 행 ({source})")


if __name__ == "__main__":
    main()
