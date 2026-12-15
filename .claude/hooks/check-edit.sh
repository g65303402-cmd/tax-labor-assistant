#!/bin/bash
# PostToolUse 훅: Claude가 .py 파일을 수정할 때마다 ruff로 검사한다.
# 문제가 있으면 exit 2로 결과를 Claude에게 돌려줘서 바로 고치게 한다.
export PATH="$HOME/.local/bin:$PATH"
cd "${CLAUDE_PROJECT_DIR:-.}" || exit 0

file=$(python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("tool_input",{}).get("file_path",""))' 2>/dev/null)

case "$file" in
  *.py) ;;
  *) exit 0 ;;
esac
[ -f "$file" ] || exit 0

if ! out=$(uv run --quiet ruff check "$file" 2>&1); then
  echo "[ruff] $file 에 린트 오류가 있습니다. 수정하세요:" >&2
  echo "$out" >&2
  exit 2
fi
exit 0
