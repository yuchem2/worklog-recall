한국어 | [English](README.en.md)

# worklog-recall

**Claude Code가 지난 작업을 기억하게 해 주는 로컬 RAG입니다.**

작업하면서 정한 것과 확인한 것을 md 파일로 남겨 두면 다음에 비슷한 질문을 할 때 관련 기록을 찾아 Claude에게 보여 줍니다.

```
나      배송비 계산 버그 다시 났어
훅      "배송비 계산 수정" 기록을 찾아 프롬프트에 추가
Claude  지난번에는 반올림 순서가 원인이었습니다. 같은 곳부터 확인하겠습니다.
```

- **기록은 md 파일**입니다. 직접 열어 읽고 고칠 수 있습니다.
- **검색은 내 컴퓨터에서** 합니다. API 키나 벡터 DB가 필요 없습니다.
- **단어와 뜻을 함께** 찾습니다. "배송비"로 남긴 기록이 "택배 요금"으로도 나옵니다.

## 설치

[uv](https://docs.astral.sh/uv/), `curl`, `claude` CLI가 필요합니다.

```bash
git clone https://github.com/yuchem2/worklog-recall.git
cd worklog-recall
./install.sh
```

임베딩 모델(약 130MB)을 받고 MCP 서버와 스킬을 `work-memory`라는 이름으로 등록합니다. Claude 데스크톱 앱 설정 파일이 있으면 백업한 뒤 거기에도 등록합니다.

## 사용법

Claude에게 말하면 됩니다.

| 하고 싶은 일 | 이렇게 말하세요 |
|---|---|
| 지난 작업 찾기 | "전에 배송비 어떻게 고쳤지?" |
| 기록 남기기 | "이 계획을 기록해 줘", "오늘 작업 기록해 줘" |
| 기록 지도 보기 | "기록 지도 보여줘" |

기록은 `~/Dev/work-memory/projects/<프로젝트>/`에 쌓입니다. 기록 지도는 문서들이 어떻게 이어지는지 브라우저에서 보여 주는 화면입니다.

![기록 지도: 왼쪽은 분류, 가운데는 기록을 이은 지도, 오른쪽은 많이 참조된 기록과 최근 문서](docs/record-map.png)

<sub>예시 기록으로 찍은 화면입니다.</sub>

## 자동으로 쓰기 (선택)

훅을 켜면 말하지 않아도 기록을 찾고 남깁니다. 설치가 끝날 때 나오는 설정을 `~/.claude/settings.json`에 넣으세요.

| 훅 | 하는 일 |
|---|---|
| `prompt-recall.sh` | 질문할 때마다 관련 기록을 3건까지 프롬프트에 넣습니다. |
| `session-start.sh` | 세션을 시작할 때 프로젝트 목표(`PROJECT.md`)를 넣고 지난 세션 대화를 md로 저장합니다. |

`session-start.sh`는 기록 폴더에 있는 큰 로그도 휴지통으로 옮깁니다. 10MB가 넘고 하루 넘게 쓰이지 않은 `.log` 파일만 해당합니다.

## 알아 두세요

- 찾은 기록은 프롬프트에 들어가므로 **Claude로 전송됩니다.**
- 세션 대화를 저장할 때 토큰이나 비밀번호처럼 보이는 값은 가리지만 빠지는 것이 있을 수 있습니다. 기록 폴더를 공유하기 전에 확인하세요.
- 도구 설명과 화면은 한국어입니다.

## 설정

환경변수로 바꿉니다. 훅을 쓴다면 훅이 실행되는 환경에도 같은 값이 있어야 합니다.

| 환경변수 | 기본값 |
|---|---|
| `WORK_MEMORY_DIR` | `~/Dev/work-memory` |
| `WORK_MEMORY_MODEL_DIR` | `~/.cache/work-memory/multilingual-e5-small` |
| `WORK_MEMORY_MAP_PORT` | `18222` |

## 개발

```bash
.venv/bin/python server/test_server.py      # 테스트
.venv/bin/python server/server.py index     # 바뀐 기록 색인
.venv/bin/python server/server.py sessions  # 지난 세션 대화를 md로 저장
.venv/bin/python server/server.py serve     # 기록 지도 켜기
```

검색은 SQLite FTS5와 로컬 모델 `multilingual-e5-small`의 결과를 합칩니다. 색인은 지워도 md에서 다시 만들어집니다.

## 라이선스

[MIT](LICENSE)
