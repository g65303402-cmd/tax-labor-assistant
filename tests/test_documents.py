"""근로계약서 PDF·워드 변환 테스트."""
import io

import pytest
from docx.oxml.ns import qn

from app.documents import parse_markdown, to_docx, to_pdf
from app.tools.contract import generate_employment_contract


@pytest.fixture(scope="module")
def contract_md() -> str:
    r = generate_employment_contract(
        employer_name="행복카페", employee_name="이민수", start_date="2027-01-04", workplace="서울 마포구",
        job_description="홀 서빙", work_days=["토", "일"], start_time="10:00", end_time="18:00",
        break_minutes=60, wage_type="hourly", wage_amount=10500, pay_day=10, employees=3,
    )
    return r.contract_markdown


def test_parse_contract_structure(contract_md):
    kinds = [b.kind for b in parse_markdown(contract_md)]
    assert kinds[0] == "heading"
    assert kinds.count("ordered") == 11
    assert kinds.count("bullet") == 4
    assert kinds.count("table") == 1 and kinds[-1] == "quote"
    table = next(b for b in parse_markdown(contract_md) if b.kind == "table")
    assert table.rows[0] == ["구분", "사업주", "근로자"]  # 구분선(|---|)은 빠진다
    assert len(table.rows) == 3


def test_pdf_has_korean_text_and_fallback_glyph(contract_md):
    from pypdf import PdfReader

    data = to_pdf(contract_md)
    assert data.startswith(b"%PDF")
    reader = PdfReader(io.BytesIO(data))
    assert len(reader.pages) == 1
    text = reader.pages[0].extract_text()
    assert "단시간 근로계약서" in text and "이민수" in text and "10,500원" in text
    assert "**" not in text  # 굵게 표시 기호가 글자로 찍히지 않음
    assert "■ 고용보험" in text  # 나눔고딕에 없는 ☑는 ■로 바꿔 찍는다


def test_pdf_without_pymupdf_still_valid(contract_md):
    data = to_pdf(contract_md)
    assert data.startswith(b"%PDF") and len(data) > 10_000  # 폰트가 들어가 있어야 한글이 보인다


def test_docx_contents(contract_md):
    from docx import Document

    doc = Document(io.BytesIO(to_docx(contract_md)))
    texts = [p.text for p in doc.paragraphs]
    assert texts[0] == "단시간 근로계약서"
    assert any(t.startswith("1.\t근로계약기간: 2027년 01월 04일") for t in texts)
    assert not any("**" in t for t in texts)
    assert any("☑ 고용보험" in t for t in texts)  # 워드는 사용자 폰트를 쓰므로 그대로 둔다
    assert [c.text for c in doc.tables[0].rows[1].cells] == ["이름", "행복카페", "이민수"]
    bold = [r.text for r in doc.paragraphs[2].runs if r.bold]
    assert "근로계약기간" in bold


def test_empty_markdown_does_not_crash():
    assert to_pdf("").startswith(b"%PDF")
    assert to_docx("")[:2] == b"PK"


def test_filename_includes_employee_name(contract_md):
    from app.documents import contract_filename

    assert contract_filename(contract_md) == "근로계약서_이민수"
    assert contract_filename("내용 없음") == "근로계약서"
    assert contract_filename('**../../etc** (이하 "근로자")') == "근로계약서_etc"  # 경로 문자(/)와 앞 점은 빠진다


def test_unsupported_glyphs_become_question_mark():
    # QA 지적: 폰트에 없는 한자·이모지가 PDF에서 빈칸으로 사라지지 않게 '?'로 바꾸고, 화면에 안내할 목록을 준다
    from pypdf import PdfReader

    from app.documents import pdf_unsupported_chars

    md = '**카페☕️ 森林** (이하 "사업주")와 **김민수** (이하 "근로자")\n\n9. **사회보험**: ☑ 고용보험'
    assert pdf_unsupported_chars(md) == ["☕", "森", "林"]  # ☑는 ■로 대체되므로 목록에 없다
    text = PdfReader(io.BytesIO(to_pdf(md))).pages[0].extract_text()
    assert "카페? ??" in text and "■ 고용보험" in text


def test_docx_strips_control_characters():
    # 보안 감사 지적: 제어문자가 있으면 워드 변환이 실패했다
    from docx import Document

    doc = Document(io.BytesIO(to_docx("**김\x00민\x01수** (이하 \"근로자\")")))
    assert doc.paragraphs[0].text.startswith("김민수")


def test_pdf_formal_layout(contract_md):
    # 공식 문서 모양: 서명란 안내 글자, 가운데 체결일, 쪽 번호
    from pypdf import PdfReader

    text = PdfReader(io.BytesIO(to_pdf(contract_md))).pages[0].extract_text()
    assert text.count("(서명 또는 인)") == 2  # 사업주·근로자 서명 칸
    assert "(서명)" not in text
    assert "근로계약서 · 1 / 1" in " ".join(text.split())  # 바닥글 쪽 번호


def test_pdf_page_numbers_on_every_page():
    from pypdf import PdfReader

    long_md = "# 근로계약서\n\n" + "\n".join(f"{i}. **항목**: {'긴 내용 ' * 30}" for i in range(1, 40))
    reader = PdfReader(io.BytesIO(to_pdf(long_md)))
    assert len(reader.pages) >= 2
    last = len(reader.pages)
    for n, page in enumerate(reader.pages, start=1):
        assert f"{n} / {last}" in page.extract_text()


def test_docx_formal_layout(contract_md):
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    doc = Document(io.BytesIO(to_docx(contract_md)))
    title = doc.paragraphs[0]
    assert title.alignment == WD_ALIGN_PARAGRAPH.CENTER
    assert title._p.pPr.find(qn("w:pBdr")) is not None  # 제목 아래 이중선
    date_para = next(p for p in doc.paragraphs if p.text.endswith("일") and p.text[:4].isdigit())
    assert date_para.alignment == WD_ALIGN_PARAGRAPH.CENTER
    table = doc.tables[0]
    assert table.style.name == "Table Grid"  # 모든 칸 테두리
    assert [c.text for c in table.rows[2].cells] == ["서명", "(서명 또는 인)", "(서명 또는 인)"]
    assert table.rows[2].height > table.rows[1].height  # 서명 칸은 크게
    footer_xml = doc.sections[0].footer._element.xml
    assert "PAGE" in footer_xml and "NUMPAGES" in footer_xml  # 쪽 번호 필드


def test_signature_table_detection():
    from app.documents import is_date_line, is_signature_table

    assert is_signature_table([["구분", "사업주", "근로자"], ["이름", "a", "b"]])
    assert not is_signature_table([["항목", "값"]])
    assert is_date_line("2027년 01월 04일") and not is_date_line("2027년 01월 04일부터 기간의 정함 없이")
