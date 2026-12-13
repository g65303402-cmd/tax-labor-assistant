from app.rag.pdf_to_md import FILENAME_RE, parse_law_text

# law.go.kr PDF에서 뽑은 텍스트 모양을 줄인 것: 목차 → 본문(쪽 머리글·장 제목·줄바꿈·시행 예정본) → 부칙
SAMPLE = """법제처 1 국가법령정보센터
근로기준법
[시행 2026. 12. 10.] [법률 제21784호, 2026. 6. 9., 일부개정]
제1장 총칙
제1조(목적)
제60조(연차 유급휴가)
제1장 총칙
제1조(목적) 이 법은 근로조건의 기준을 정함으로써 근로자의 기본적 생활을 보장, 향상시키며 균형 있는 국민경제의 발
전을 꾀하는 것을 목적으로 한다.
제35조 삭제 <2019. 1. 15.>
제4장 근로시간과 휴식
제60조(연차 유급휴가) ① 사용자는 1년간 80퍼센트 이상 출근한 근로자에게 15일의 유급휴가를 주어야 한다. <개정
2012. 2. 1.>
법제처 19 국가법령정보센터
근로기준법
② 다음 각 호의 기간은 출근한 것으로 본다.
1. 업무상의 부상 또는 질병으로 휴업한 기간
제60조(연차 유급휴가) ① 사용자는 1년간 80퍼센트 이상 출근한 근로자에게 15일의 유급휴가를 주어야 한다.
⑤ 사용자는 근로자가 휴가를 분할하여 청구하면
제53조제1항에 따른 범위에서 부여하여야 한다.<신설 2026. 6. 9.>
[시행일: 2027. 6. 10.] 제60조
부칙 <제8372호,2007. 4. 11.>
제1조(시행일) 이 법은 공포한 날부터 시행한다.
"""


def parse():
    return {a["title"]: a for a in parse_law_text(SAMPLE, "근로기준법")}


def test_skips_table_of_contents_and_addenda():
    titles = list(parse())
    assert titles == [
        "제1조(목적) 근로기준법",
        "제35조 근로기준법",
        "제60조(연차 유급휴가) 근로기준법",
        "제60조(연차 유급휴가) 근로기준법 [2027. 6. 10. 시행 예정]",
    ]  # 목차의 제목만 있는 줄, 부칙의 "제1조(시행일)"은 들어오지 않는다


def test_joins_wrapped_lines_and_drops_page_headers():
    art60 = parse()["제60조(연차 유급휴가) 근로기준법"]["lines"]
    assert art60[0].endswith("<개정 2012. 2. 1.>")  # 날짜로 시작하는 줄은 호 번호가 아니라 이어 붙인다
    assert art60[1].startswith("②") and art60[2].startswith("1. ")
    assert not any("법제처" in line for line in art60)
    assert parse()["제1조(목적) 근로기준법"]["lines"][0].endswith("국민경제의 발전을 꾀하는 것을 목적으로 한다.")


def test_article_reference_at_line_start_is_not_a_new_article():
    pending = parse()["제60조(연차 유급휴가) 근로기준법 [2027. 6. 10. 시행 예정]"]
    assert pending["pending"] == "2027. 6. 10"
    # "제53조제1항에 따른 ..."으로 시작하는 줄이 새 조문으로 갈라지지 않고 ⑤항에 이어 붙는다
    assert any(line.startswith("⑤") and "제53조제1항에 따른 범위" in line for line in pending["lines"])


def test_filename_pattern():
    m = FILENAME_RE.match("근로기준법 시행령(대통령령)(제36906호)(20261208)")
    assert m and m.group("name") == "근로기준법 시행령" and m.group("date") == "20261208"
