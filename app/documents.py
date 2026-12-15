"""근로계약서 마크다운을 PDF·워드(.docx) 파일로 바꾼다.

계약서 본문은 app/tools/contract.py가 정해진 형식으로 만든 마크다운이다.
그래서 범용 마크다운 변환기 대신, 그 형식(제목·문단·번호 목록·하위 목록·표·인용)만 읽는 작은 파서를 쓴다.
PDF는 한글이 깨지지 않도록 저장소에 포함한 나눔고딕(OFL 라이선스, assets/fonts/)을 넣는다.
"""
from __future__ import annotations

import io
import re
import unicodedata
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
FONT_REGULAR = FONT_DIR / "NanumGothic-Regular.ttf"
FONT_BOLD = FONT_DIR / "NanumGothic-Bold.ttf"
DOCX_FONT = "맑은 고딕"  # 워드는 폰트를 넣지 않고 사용자 컴퓨터의 한글 기본 폰트를 쓴다

# 나눔고딕에 없는 글자는 PDF에서 같은 뜻의 글자로 바꾼다 (없는 글자는 빈칸으로 찍힌다)
_PDF_GLYPH_FALLBACK = {"☑": "■", "☐": "□"}

_EMPLOYEE = re.compile(r'\*\*([^*\n]+)\*\*\s*\(이하 "근로자"\)')  # 앞의 사업주 이름까지 잡지 않게 * 없는 범위만
_FILENAME_UNSAFE = re.compile(r"[^0-9A-Za-z가-힣._-]+")

_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ORDERED = re.compile(r"^(\d+)\.\s+(.*)$")
_BULLET = re.compile(r"^(\s*)[-*]\s+(.*)$")


@dataclass
class Block:
    """마크다운 한 덩어리. kind: heading, paragraph, ordered, bullet, table, quote"""

    kind: str
    text: str = ""
    number: str = ""
    rows: list[list[str]] = field(default_factory=list)


def parse_markdown(markdown: str) -> list[Block]:
    """계약서 마크다운을 블록 목록으로 나눈다."""
    blocks: list[Block] = []
    lines = (markdown or "").splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped.startswith("|"):
            rows: list[list[str]] = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{3,}:?", c) for c in cells):  # 구분선(|---|) 제외
                    rows.append(cells)
                i += 1
            blocks.append(Block("table", rows=rows))
            continue
        if stripped.startswith("#"):
            blocks.append(Block("heading", text=stripped.lstrip("#").strip()))
        elif stripped.startswith(">"):
            blocks.append(Block("quote", text=stripped.lstrip(">").strip()))
        elif m := _ORDERED.match(stripped):
            blocks.append(Block("ordered", text=m.group(2), number=m.group(1)))
        elif m := _BULLET.match(line):
            blocks.append(Block("bullet", text=m.group(2)))
        else:
            blocks.append(Block("paragraph", text=stripped))
        i += 1
    return blocks


def _runs(text: str) -> list[tuple[str, bool]]:
    """'**굵게** 보통' → [('굵게', True), (' 보통', False)]"""
    runs: list[tuple[str, bool]] = []
    pos = 0
    for m in _BOLD.finditer(text):
        if m.start() > pos:
            runs.append((text[pos:m.start()], False))
        runs.append((m.group(1), True))
        pos = m.end()
    if pos < len(text):
        runs.append((text[pos:], False))
    return runs


def _plain(text: str) -> str:
    return _BOLD.sub(r"\1", text)


def contract_filename(markdown: str, title: str = "근로계약서") -> str:
    """내려받을 파일 이름(확장자 제외). 직원이 여럿이어도 구분되도록 근로자 이름을 붙인다: 근로계약서_이민수"""
    m = _EMPLOYEE.search(markdown or "")
    name = _FILENAME_UNSAFE.sub("", m.group(1)).lstrip(".")[:20] if m else ""  # 숨김 파일처럼 보이지 않게 앞 점 제거
    base = _FILENAME_UNSAFE.sub("", title)[:20] or "근로계약서"
    return f"{base}_{name}" if name else base


@cache
def _font_codepoints() -> frozenset[int]:
    """나눔고딕이 그릴 수 있는 글자 목록."""
    from fontTools.ttLib import TTFont

    with TTFont(str(FONT_REGULAR), lazy=True) as font:
        return frozenset(font.getBestCmap())


def _pdf_char(ch: str) -> str:
    """PDF에 찍을 글자. 폰트에 없는 글자는 빈칸으로 사라지지 않게 '?'로 바꾼다 (QA 지적: 한자·이모지)."""
    ch = _PDF_GLYPH_FALLBACK.get(ch, ch)
    if ch in "\n\t" or ord(ch) in _font_codepoints():
        return ch
    if unicodedata.category(ch) in ("Mn", "Cf"):  # 이모지 변형 선택자·결합 문자는 지운다
        return ""
    return "?"


def pdf_text(text: str) -> str:
    """PDF 폰트로 그릴 수 있게 바꾼 글자열."""
    return "".join(_pdf_char(ch) for ch in text)


def pdf_unsupported_chars(markdown: str) -> list[str]:
    """PDF에서 '?'로 바뀌는 글자 목록 (화면에서 안내하는 데 쓴다). 체크 표시처럼 대체 글자가 있는 것은 빼고 센다."""
    seen: dict[str, None] = {}
    for ch in markdown or "":
        if _pdf_char(ch) == "?" and ch != "?":
            seen[ch] = None
    return list(seen)


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------
def to_pdf(markdown: str, title: str = "근로계약서") -> bytes:
    """계약서 마크다운을 A4 PDF로 만든다."""
    from fpdf import FPDF
    from fpdf.fonts import FontFace

    pdf = FPDF(format="A4")
    pdf.set_margins(20, 20, 20)
    pdf.set_auto_page_break(auto=True, margin=20)
    pdf.add_font("Nanum", "", str(FONT_REGULAR))
    pdf.add_font("Nanum", "B", str(FONT_BOLD))
    pdf.set_title(title)
    pdf.add_page()
    width = pdf.epw  # 여백을 뺀 본문 너비

    fix = pdf_text

    def write_rich(text: str, indent: float, size: float, line_h: float) -> None:
        """굵은 글씨가 섞인 문단을 들여쓰기 위치에서 줄바꿈하며 쓴다."""
        pdf.set_left_margin(20 + indent)
        pdf.set_x(20 + indent)
        for chunk, bold in _runs(fix(text)):
            pdf.set_font("Nanum", "B" if bold else "", size)
            pdf.write(line_h, chunk)
        pdf.ln(line_h)
        pdf.set_left_margin(20)

    for block in parse_markdown(markdown):
        if block.kind == "heading":
            pdf.set_font("Nanum", "B", 18)
            pdf.cell(width, 12, fix(_plain(block.text)), align="C", new_x="LMARGIN", new_y="NEXT")
            pdf.ln(4)
        elif block.kind == "paragraph":
            write_rich(block.text, 0, 10.5, 6.5)
            pdf.ln(2)
        elif block.kind == "ordered":
            pdf.set_font("Nanum", "B", 10.5)
            pdf.set_x(20)
            pdf.cell(8, 6.5, f"{block.number}.")
            write_rich(block.text, 8, 10.5, 6.5)
            pdf.ln(1)
        elif block.kind == "bullet":
            pdf.set_font("Nanum", "", 10)
            pdf.set_x(28)
            pdf.cell(5, 6, "·")
            write_rich(block.text, 13, 10, 6)
        elif block.kind == "table" and block.rows:
            pdf.ln(3)
            pdf.set_font("Nanum", "", 10.5)
            with pdf.table(
                width=min(width, 120), align="LEFT", line_height=10,  # 서명할 공간이 있도록 넉넉하게
                headings_style=FontFace(emphasis="BOLD", fill_color=(235, 238, 243)),
            ) as table:
                for row in block.rows:
                    r = table.row()
                    for cell in row:
                        r.cell(fix(_plain(cell)))
            pdf.ln(3)
        elif block.kind == "quote":
            pdf.set_font("Nanum", "", 9)
            pdf.set_text_color(110, 110, 110)
            pdf.multi_cell(width, 5.5, fix(_plain(block.text)), new_x="LMARGIN", new_y="NEXT")
            pdf.set_text_color(0, 0, 0)
    return bytes(pdf.output())


# ---------------------------------------------------------------------------
# 워드 (.docx)
# ---------------------------------------------------------------------------
def _strip_control(text: str) -> str:
    """워드(XML)는 \\x00 같은 제어문자를 담지 못해 변환이 실패하므로 지운다 (보안 감사 지적)."""
    return "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch) != "Cc")


def to_docx(markdown: str, title: str = "근로계약서") -> bytes:
    """계약서 마크다운을 수정 가능한 워드 문서로 만든다."""
    markdown = _strip_control(markdown or "")
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt, RGBColor

    doc = Document()
    doc.core_properties.title = title
    for section in doc.sections:
        section.page_width, section.page_height = Mm(210), Mm(297)
        section.left_margin = section.right_margin = Mm(20)
        section.top_margin = section.bottom_margin = Mm(20)
    normal = doc.styles["Normal"]
    normal.font.name = DOCX_FONT
    normal.font.size = Pt(10.5)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), DOCX_FONT)  # 한글 글꼴은 eastAsia 속성으로 지정해야 적용된다

    def add_rich(paragraph, text: str, size: float | None = None) -> None:
        for chunk, bold in _runs(text):
            run = paragraph.add_run(chunk)
            run.bold = bold
            if size:
                run.font.size = Pt(size)

    for block in parse_markdown(markdown):
        if block.kind == "heading":
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = p.add_run(_plain(block.text))
            run.bold = True
            run.font.size = Pt(18)
        elif block.kind == "paragraph":
            add_rich(doc.add_paragraph(), block.text)
        elif block.kind == "ordered":
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Mm(7)
            p.paragraph_format.first_line_indent = Mm(-7)  # 번호만 왼쪽으로 내어쓰기
            p.add_run(f"{block.number}.\t").bold = True
            add_rich(p, block.text)
        elif block.kind == "bullet":
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Mm(13)
            p.paragraph_format.first_line_indent = Mm(-4)
            p.paragraph_format.space_after = Pt(2)
            p.add_run("·  ")
            add_rich(p, block.text, size=10)
        elif block.kind == "table" and block.rows:
            ncols = max(len(r) for r in block.rows)
            table = doc.add_table(rows=len(block.rows), cols=ncols)
            table.style = "Table Grid"
            for ri, row in enumerate(block.rows):
                for ci, cell in enumerate(row):
                    c = table.cell(ri, ci)
                    c.text = _plain(cell)
                    if ri == 0:
                        for run in c.paragraphs[0].runs:
                            run.bold = True
            doc.add_paragraph()
        elif block.kind == "quote":
            p = doc.add_paragraph()
            run = p.add_run(_plain(block.text))
            run.font.size = Pt(9)
            run.font.color.rgb = RGBColor(0x6E, 0x6E, 0x6E)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
