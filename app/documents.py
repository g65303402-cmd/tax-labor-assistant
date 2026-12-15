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
# 공식 문서 모양 (PDF·워드 공통)
# ---------------------------------------------------------------------------
MARGIN_MM = 20  # A4 좌우·위 여백
FOOTER_MM = 15  # 아래쪽 쪽 번호 자리
SIGNATURE_HEADER = ["구분", "사업주", "근로자"]  # app/tools/contract.py가 만드는 서명 표의 머리행
SIGNATURE_PLACEHOLDER = "(서명 또는 인)"  # 서명 칸 안내 글자 (계약서 본문의 "(서명)"을 바꿔 찍는다)
_DATE_LINE = re.compile(r"^\d{4}년 \d{1,2}월 \d{1,2}일$")  # 계약 체결일 줄은 가운데 정렬한다


def is_signature_table(rows: list[list[str]]) -> bool:
    """사업주·근로자 서명란 표인지 (서명 칸을 크게, 안내 글자를 넣어 그린다)."""
    return bool(rows) and [_plain(c) for c in rows[0]] == SIGNATURE_HEADER


def is_date_line(text: str) -> bool:
    """'2027년 01월 04일'처럼 날짜만 있는 줄인지."""
    return bool(_DATE_LINE.match(_plain(text).strip()))


def _signature_cell(text: str) -> str:
    return SIGNATURE_PLACEHOLDER if _plain(text).strip() in ("(서명)", "") else _plain(text)


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------
def to_pdf(markdown: str, title: str = "근로계약서") -> bytes:
    """계약서 마크다운을 공식 문서 모양의 A4 PDF로 만든다 (제목 이중선, 테두리 표, 서명란, 쪽 번호)."""
    from fpdf import FPDF
    from fpdf.fonts import FontFace

    footer_title = pdf_text(title)

    class ContractPDF(FPDF):
        """모든 쪽 아래에 '근로계약서 · 1 / 2' 같은 쪽 번호를 찍는다."""

        def footer(self) -> None:
            self.set_y(-FOOTER_MM)
            self.set_draw_color(200, 204, 210)
            self.set_line_width(0.2)
            self.line(MARGIN_MM, self.get_y(), self.w - MARGIN_MM, self.get_y())
            self.set_y(-FOOTER_MM + 2)
            self.set_font("Nanum", "", 8)
            self.set_text_color(120, 120, 120)
            self.cell(0, 6, f"{footer_title}  ·  {self.page_no()} / {{nb}}", align="C")
            self.set_text_color(0, 0, 0)

    pdf = ContractPDF(format="A4")
    pdf.set_margins(MARGIN_MM, MARGIN_MM, MARGIN_MM)
    pdf.set_auto_page_break(auto=True, margin=MARGIN_MM + 2)
    pdf.add_font("Nanum", "", str(FONT_REGULAR))
    pdf.add_font("Nanum", "B", str(FONT_BOLD))
    pdf.set_title(title)
    pdf.add_page()
    width = pdf.epw  # 여백을 뺀 본문 너비

    fix = pdf_text

    def write_rich(text: str, indent: float, size: float, line_h: float) -> None:
        """굵은 글씨가 섞인 문단을 들여쓰기 위치에서 줄바꿈하며 쓴다."""
        pdf.set_left_margin(MARGIN_MM + indent)
        pdf.set_x(MARGIN_MM + indent)
        for chunk, bold in _runs(fix(text)):
            pdf.set_font("Nanum", "B" if bold else "", size)
            pdf.write(line_h, chunk)
        pdf.ln(line_h)
        pdf.set_left_margin(MARGIN_MM)

    def double_rule() -> None:
        """제목 아래 이중선 (공문서 머리 느낌)."""
        y = pdf.get_y()
        pdf.set_draw_color(25, 31, 40)
        pdf.set_line_width(0.6)
        pdf.line(MARGIN_MM, y, MARGIN_MM + width, y)
        pdf.set_line_width(0.2)
        pdf.line(MARGIN_MM, y + 1.2, MARGIN_MM + width, y + 1.2)

    for block in parse_markdown(markdown):
        if block.kind == "heading":
            pdf.set_font("Nanum", "B", 20)
            pdf.set_char_spacing(3)
            pdf.cell(width, 13, fix(_plain(block.text)), align="C", new_x="LMARGIN", new_y="NEXT")
            pdf.set_char_spacing(0)
            pdf.ln(1)
            double_rule()
            pdf.ln(6)
        elif block.kind == "paragraph" and is_date_line(block.text):
            pdf.ln(3)
            pdf.set_font("Nanum", "B", 11)
            pdf.cell(width, 8, fix(_plain(block.text)), align="C", new_x="LMARGIN", new_y="NEXT")
            pdf.ln(2)
        elif block.kind == "paragraph":
            write_rich(block.text, 0, 10.5, 6.5)
            pdf.ln(2)
        elif block.kind == "ordered":
            pdf.set_font("Nanum", "B", 10.5)
            pdf.set_x(MARGIN_MM)
            pdf.cell(8, 6.5, f"{block.number}.")
            write_rich(block.text, 8, 10.5, 6.5)
            pdf.ln(0.8)
        elif block.kind == "bullet":
            pdf.set_font("Nanum", "", 10)
            pdf.set_x(MARGIN_MM + 8)
            pdf.cell(5, 6, "·")
            write_rich(block.text, 13, 10, 6)
        elif block.kind == "table" and block.rows:
            pdf.ln(2)
            pdf.set_draw_color(120, 126, 134)
            pdf.set_line_width(0.25)
            pdf.set_font("Nanum", "", 10.5)
            signature = is_signature_table(block.rows)
            ncols = max(len(r) for r in block.rows)
            with pdf.table(
                width=width, align="CENTER", line_height=7, text_align="CENTER", v_align="MIDDLE",
                col_widths=(24, *([(width - 24) / (ncols - 1)] * (ncols - 1))) if ncols > 1 else None,
                headings_style=FontFace(emphasis="BOLD", fill_color=(238, 241, 244)),
            ) as table:
                for ri, row in enumerate(block.rows):
                    is_sign_row = signature and ri > 0 and _plain(row[0]).strip() == "서명"
                    r = table.row(min_height=20 if is_sign_row else 10)  # 서명할 공간을 넉넉하게
                    for ci, cell in enumerate(row):
                        if is_sign_row and ci > 0:
                            r.cell(fix(_signature_cell(cell)), align="RIGHT", v_align="BOTTOM",
                                   style=FontFace(size_pt=8.5, color=(140, 140, 140)))
                        elif ci == 0 and ri > 0:
                            r.cell(fix(_plain(cell)), style=FontFace(emphasis="BOLD", fill_color=(248, 249, 250)))
                        else:
                            r.cell(fix(_plain(cell)))
            pdf.ln(4)
        elif block.kind == "quote":
            pdf.set_font("Nanum", "", 9)
            pdf.set_text_color(110, 110, 110)
            pdf.multi_cell(width, 5.5, fix(_plain(block.text)), align="C", new_x="LMARGIN", new_y="NEXT")
            pdf.set_text_color(0, 0, 0)
    return bytes(pdf.output())


# ---------------------------------------------------------------------------
# 워드 (.docx)
# ---------------------------------------------------------------------------
def _strip_control(text: str) -> str:
    """워드(XML)는 \\x00 같은 제어문자를 담지 못해 변환이 실패하므로 지운다 (보안 감사 지적)."""
    return "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch) != "Cc")


def _add_page_number_footer(section, title: str) -> None:
    """워드 바닥글에 '근로계약서 · 1 / 2' 쪽 번호를 넣는다 (PAGE·NUMPAGES 필드라 워드가 직접 센다)."""
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    p = section.footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER

    def text(t: str) -> None:
        run = p.add_run(t)
        run.font.size = Pt(8)
        run.font.color.rgb = RGBColor(0x78, 0x78, 0x78)

    def field(code: str) -> None:
        # w:fldSimple은 문단(w:p)의 자식이어야 한다. run 안에 넣으면 OOXML 스키마 위반이라 Word가 복구 안내를 띄운다 (QA)
        fld = OxmlElement("w:fldSimple")
        fld.set(qn("w:instr"), code)
        inner = p.add_run("1")  # 필드를 갱신하기 전에 보이는 값
        inner.font.size = Pt(8)
        inner.font.color.rgb = RGBColor(0x78, 0x78, 0x78)
        fld.append(inner._r)  # add_run이 문단 끝에 붙인 run을 필드 안으로 옮긴다
        p._p.append(fld)

    text(f"{title}  ·  ")
    field("PAGE")
    text(" / ")
    field("NUMPAGES")


def _set_bottom_border(paragraph, style: str = "double", size: int = 6) -> None:
    """문단 아래 테두리(제목 이중선)."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    ppr = paragraph._p.get_or_add_pPr()
    borders = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    for k, v in {"w:val": style, "w:sz": str(size), "w:space": "4", "w:color": "191F28"}.items():
        bottom.set(qn(k), v)
    borders.append(bottom)
    ppr.append(borders)


def _shade(cell, hex_color: str) -> None:
    """표 칸 배경색."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_color)
    cell._tc.get_or_add_tcPr().append(shd)


def to_docx(markdown: str, title: str = "근로계약서") -> bytes:
    """계약서 마크다운을 수정 가능한 워드 문서로 만든다 (제목 이중선, 테두리 표, 서명란, 쪽 번호)."""
    markdown = _strip_control(markdown or "")
    title = _strip_control(title)
    from docx import Document
    from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_ROW_HEIGHT_RULE, WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt, RGBColor

    doc = Document()
    doc.core_properties.title = title
    for section in doc.sections:
        section.page_width, section.page_height = Mm(210), Mm(297)
        section.left_margin = section.right_margin = Mm(MARGIN_MM)
        section.top_margin = section.bottom_margin = Mm(MARGIN_MM)
        section.footer_distance = Mm(8)
        _add_page_number_footer(section, title)
    normal = doc.styles["Normal"]
    normal.font.name = DOCX_FONT
    normal.font.size = Pt(10.5)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), DOCX_FONT)  # 한글 글꼴은 eastAsia 속성으로 지정해야 적용된다
    normal.paragraph_format.space_after = Pt(4)
    normal.paragraph_format.line_spacing = 1.2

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
            p.paragraph_format.space_after = Pt(14)
            run = p.add_run(_plain(block.text))
            run.bold = True
            run.font.size = Pt(20)
            rpr = run._r.get_or_add_rPr()
            rpr.append(rpr.makeelement(qn("w:spacing"), {qn("w:val"): "60"}))  # 자간을 3pt 넓혀 제목답게
            _set_bottom_border(p)
        elif block.kind == "paragraph" and is_date_line(block.text):
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_before = Pt(10)
            p.paragraph_format.space_after = Pt(8)
            run = p.add_run(_plain(block.text))
            run.bold = True
            run.font.size = Pt(11)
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
            signature = is_signature_table(block.rows)
            table = doc.add_table(rows=len(block.rows), cols=ncols)
            table.style = "Table Grid"
            table.alignment = WD_TABLE_ALIGNMENT.CENTER
            for ri, row in enumerate(block.rows):
                is_sign_row = signature and ri > 0 and _plain(row[0]).strip() == "서명"
                table.rows[ri].height = Mm(20 if is_sign_row else 9)  # 서명할 공간을 넉넉하게
                table.rows[ri].height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
                for ci in range(ncols):
                    c = table.cell(ri, ci)
                    cell = row[ci] if ci < len(row) else ""
                    c.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
                    para = c.paragraphs[0]
                    para.paragraph_format.space_after = Pt(0)
                    para.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    if is_sign_row and ci > 0:
                        c.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.BOTTOM
                        para.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                        run = para.add_run(_signature_cell(cell))
                        run.font.size = Pt(8.5)
                        run.font.color.rgb = RGBColor(0x8C, 0x8C, 0x8C)
                        continue
                    run = para.add_run(_plain(cell))
                    if ri == 0 or ci == 0:
                        run.bold = True
                        _shade(c, "EEF1F4" if ri == 0 else "F8F9FA")
            if ncols > 1:  # 첫 칸(구분)은 좁게, 나머지는 같은 너비로
                rest = (Mm(210 - 2 * MARGIN_MM) - Mm(24)) // (ncols - 1)
                for row in table.rows:
                    row.cells[0].width = Mm(24)
                    for c in row.cells[1:]:
                        c.width = rest
            doc.add_paragraph()
        elif block.kind == "quote":
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = p.add_run(_plain(block.text))
            run.font.size = Pt(9)
            run.font.color.rgb = RGBColor(0x6E, 0x6E, 0x6E)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
