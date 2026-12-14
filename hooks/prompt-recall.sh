#!/bin/bash
# UserPromptSubmit 훅: 프롬프트로 과거 기록을 찾아 컨텍스트에 넣는다. 읽기 전용, 실패해도 조용히 끝난다.
R="$(cd "$(dirname "$0")/.." && pwd)"
exec "$R/.venv/bin/python" "$R/server/server.py" recall 2>/dev/null
