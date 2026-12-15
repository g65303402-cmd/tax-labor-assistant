#!/bin/bash
# Stop 훅: Claude가 작업을 마치려 할 때, 바뀐 .py 파일이 있으면 ruff와 pytest를 강제로 통과시킨다.
# 실패하면 exit 2로 마무리를 막고 결과를 Claude에게 돌려준다.
export PATH="$HOME/.local/bin:$PATH"
cd "${CLAUDE_PROJECT_DIR:-.}" || exit 0

input=$(cat)
# 이미 훅 때문에 계속 진행 중인 상태면 무한 반복을 막기 위해 통과시킨다
active=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("stop_hook_active", False))' "$input" 2>/dev/null)
[ "$active" = "True" ] && exit 0

git rev-parse --is-inside-work-tree >/dev/null 2>&1 || exit 0

# 커밋되지 않은 .py 변경(수정·추가·새 파일) 목록
changed=$(git status --porcelain --untracked-files=all | awk '{print $NF}' | grep -E '\.py$' | while read -r f; do [ -f "$f" ] && echo "$f"; done)
[ -z "$changed" ] && exit 0

# 같은 변경 상태로 이미 통과했다면 다시 돌리지 않는다 (질문만 하는 대화에서 매번 테스트가 돌지 않게)
stamp_file=".claude/.last_check"
stamp=$( (git diff HEAD -- $changed 2>/dev/null; cat $changed) | shasum | awk '{print $1}')
[ -f "$stamp_file" ] && [ "$(cat "$stamp_file")" = "$stamp" ] && exit 0

fail=0
if ! lint=$(uv run --quiet ruff check $changed 2>&1); then
  echo "[ruff] 바뀐 파일에 린트 오류가 있습니다:" >&2
  echo "$lint" >&2
  fail=1
fi
if [ -d tests ]; then
  if ! test_out=$(uv run --quiet pytest -q -x 2>&1); then
    echo "[pytest] 테스트가 실패했습니다:" >&2
    echo "$test_out" | tail -40 >&2
    fail=1
  fi
fi

if [ $fail -eq 1 ]; then
  echo "위 문제를 고친 뒤 마무리하세요. 기존부터 있던 실패라면 그렇다고 사용자에게 보고하세요." >&2
  exit 2
fi

echo "$stamp" > "$stamp_file"
exit 0
