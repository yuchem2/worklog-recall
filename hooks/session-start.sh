#!/bin/bash
# SessionStart 훅: 현재 폴더 경로에 이름이 들어맞는 프로젝트의 PROJECT.md를 컨텍스트에 넣는다.
# MCP가 아니라 파일을 직접 읽는다 (MCP가 늦거나 죽어도 세션 시작이 막히지 않게).
# 기록 폴더에 남은 큰 로그(10MB 초과, 하루 넘게 안 쓰인 .log)는 휴지통으로 옮긴다. 지난 세션은 뒤에서 문서로 뽑는다.
DIR="${WORK_MEMORY_DIR:-$HOME/Dev/work-memory}"
[ -d "$DIR/projects" ] || exit 0
if command -v trash >/dev/null; then  # macOS 기본 명령. 없으면 지우지 않고 넘어간다
  find "$DIR/projects" -type f -name '*.log' -size +10M -mmin +1440 -print0 2>/dev/null |
    while IFS= read -r -d '' f; do
      trash "$f" >/dev/null 2>&1 && echo "work-memory: 기록 폴더에 있던 큰 로그를 휴지통으로 옮김: ${f#"$DIR"/} (사용자에게 알릴 것)"
    done
fi
# 지난 세션 대화를 문서로 뽑고 색인한다. 끝날 때가 아니라 시작할 때 하므로 앱이 갑자기 꺼진 세션도 빠지지 않는다.
# 몇 초 걸려서 뒤에서 돌린다. 모델을 부르지 않아 토큰은 들지 않는다.
# shortcut: 최근 대화 30개만 본다, 한 번에 30개 넘게 밀리면 `server.py sessions`를 직접 돌린다
R="$(cd "$(dirname "$0")/.." && pwd)"
nohup sh -c '"$0" "$1" sessions 30 && "$0" "$1" index' "$R/.venv/bin/python" "$R/server/server.py" >/dev/null 2>&1 </dev/null &
cwd="${CLAUDE_PROJECT_DIR:-$PWD}"
for d in "$DIR"/projects/*/; do
  name=$(basename "$d")
  # 경로의 한 구간이 프로젝트 이름과 같을 때만 (대소문자 무시)
  if echo "/$cwd/" | grep -qi "/$name/" && [ -f "$d/PROJECT.md" ]; then
    echo "## work-memory: $name PROJECT.md"
    head -60 "$d/PROJECT.md"
    echo "(서버·빌드 로그는 기록 폴더에 두지 말고 스크래치패드나 /tmp에 쓴다)"
    exit 0
  fi
done
exit 0
