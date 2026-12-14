#!/bin/bash
# 사용: ./install.sh        (여러 번 실행해도 안전)
# 하는 일: venv 설치 -> 임베딩 모델 받기·색인 -> MCP 등록(Code + 데스크톱 앱) -> 스킬 심링크. settings.json은 건드리지 않는다.
set -euo pipefail
REPO="$(cd "$(dirname "$0")" && pwd)"
DATA="${WORK_MEMORY_DIR:-$HOME/Dev/work-memory}"
VENV="$REPO/.venv"

command -v uv >/dev/null || { echo "uv가 필요합니다 (brew install uv)"; exit 1; }
[ -d "$VENV" ] || uv venv -q "$VENV"
uv pip install -q --python "$VENV/bin/python" mcp fastembed numpy markdown-it-py
mkdir -p "$DATA/projects" "$DATA/memory"

# 의미 검색용 로컬 임베딩 모델(약 130MB). 파이썬 다운로더가 멈추는 일이 있어 curl로 받는다. 이어받기 가능.
MODEL="${WORK_MEMORY_MODEL_DIR:-$HOME/.cache/work-memory/multilingual-e5-small}"
HF="https://huggingface.co/Xenova/multilingual-e5-small/resolve/main"
mkdir -p "$MODEL/onnx"
for f in config.json tokenizer.json tokenizer_config.json special_tokens_map.json onnx/model_quantized.onnx; do
  [ -s "$MODEL/$f.ok" ] || { echo "모델 받는 중: $f"; curl -fL -C - --retry 5 --progress-bar -o "$MODEL/$f" "$HF/$f" && echo ok > "$MODEL/$f.ok"; }
done
"$VENV/bin/python" "$REPO/server/server.py" index   # 바뀐 문서만 임베딩한다 (처음에는 몇 분)
grep -qxF '.index.db*' "$DATA/.gitignore" 2>/dev/null || echo '.index.db*' >> "$DATA/.gitignore"

# MCP 등록: 이미 있으면 지우고 다시 (경로·데이터 위치를 바꿨을 때도 반영되게)
claude mcp remove work-memory -s user >/dev/null 2>&1 || true
claude mcp add work-memory -s user -e "WORK_MEMORY_DIR=$DATA" -- "$VENV/bin/python" "$REPO/server/server.py"

# 데스크톱 앱(채팅·Cowork 커넥터 화면)은 설정 파일이 따로다. 있을 때만 work-memory 항목 하나를 넣는다.
APPCFG="$HOME/Library/Application Support/Claude/claude_desktop_config.json"
if [ -f "$APPCFG" ]; then
  cp "$APPCFG" "$APPCFG.bak-work-memory"
  "$VENV/bin/python" - "$APPCFG" "$VENV/bin/python" "$REPO/server/server.py" "$DATA" <<'PY'
import json, os, sys
path, py, server, data = sys.argv[1:]
cfg = json.load(open(path))  # 깨진 JSON이면 여기서 멈추고 원본은 그대로 둔다
cfg.setdefault("mcpServers", {})["work-memory"] = {"command": py, "args": [server], "env": {"WORK_MEMORY_DIR": data}}
tmp = path + ".tmp"
with open(tmp, "w") as f:
    json.dump(cfg, f, indent=2, ensure_ascii=False)
os.chmod(tmp, 0o600)
os.replace(tmp, path)
PY
  echo "데스크톱 앱 설정에도 등록함 (앱을 재시작해야 보입니다)"
fi

# 스킬은 복사가 아니라 심링크: 레포에서 고치면 바로 반영된다
mkdir -p "$HOME/.claude/skills"
ln -sfn "$REPO/skills/work-memory" "$HOME/.claude/skills/work-memory"

cat <<EOF

설치 완료. 데이터 폴더: $DATA
그래프 보기: $VENV/bin/python $REPO/server/server.py serve  ->  http://127.0.0.1:18222/
SessionStart 훅(선택)은 settings.json을 직접 고치지 않으므로 아래를 hooks에 직접 추가하세요:
  "SessionStart": [{"hooks": [{"type": "command", "command": "$REPO/hooks/session-start.sh"}]}]
  "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "$REPO/hooks/prompt-recall.sh", "timeout": 8}]}]
EOF
