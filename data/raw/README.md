# data/raw

RAG에 넣을 원본 문서(.md, .txt)를 두는 곳입니다. 이 README는 색인되지 않습니다.

- `seed_labor_guide.md`: 바로 실행해 볼 수 있는 요약본 (직접 작성, 원문 대조 필요)
- 법령 원문 (둘 중 하나)
  - **PDF (현재 방식)**: law.go.kr에서 법령을 검색 → 현행 본문 → 저장 → PDF. 파일 이름을 바꾸지 말고 여기에 두고
    `uv run python -m app.rag.pdf_to_md` 실행 → `<법령명>.md` 생성. 원본 PDF는 git에 올리지 않는다.
    현재: 근로기준법, 근로기준법 시행령, 최저임금법, 근로자퇴직급여 보장법 (별표는 PDF에 내용이 없어 빠짐)
  - **법제처 Open API**: `.env`에 `LAW_API_OC`를 넣고 `uv run python -m app.rag.law_fetch` 실행
    (IP 등록 후에도 "사용자 정보 검증 실패"가 나 아직 실제 응답으로 검증하지 못함)
- 추가하면 좋은 자료: 고용노동부 소상공인 노무관리 가이드, 표준근로계약서, 국세청 원천징수 안내

문서를 추가한 뒤에는 `uv run python -m app.rag.ingest`로 다시 색인합니다.
