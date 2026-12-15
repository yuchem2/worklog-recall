"""실행: WORK_MEMORY_DIR은 임시 폴더로 자동 설정된다.  python server/test_server.py"""
import os
import sys
import tempfile
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["WORK_MEMORY_DIR"] = tmp
sys.path.insert(0, str(Path(__file__).parent))
import server as s  # noqa: E402

# 기존 work-logs 같은 md도 색인된다
doc = Path(tmp, "projects/demo/feature/abc/작업.md")
doc.parent.mkdir(parents=True)
doc.write_text("배송비 정산 쿼리를 수정했다\n", encoding="utf-8")

assert s.list_projects() == ["demo"]
assert s.search("정산 쿼리")[0]["path"].endswith("작업.md")      # 여러 단어
assert s.search("배송")[0]["path"].endswith("작업.md")            # 두 글자
assert s.search("정산", project="other") == []
assert s._keyword(s._db(), "저번에 배송비를 어디서 고쳤더라", "")      # 문장으로 물어도 단어 검색이 걸린다(조사 포함)
assert s._grams("getUserInfo 배송비를") == ["get", "user", "info", "배송", "송비", "비를"]

log = s.add_log("demo", "정산 수정", "본문")
assert s.search("본문")[0]["path"] == log                        # 새 기록이 바로 검색됨
assert s.add_log("demo", "정산 수정", "본문") != log             # 같은 제목도 덮어쓰지 않음

assert "PROJECT.md 없음" in s.get_project("demo")["project_md"]
s.update_project("demo", "v1")
s.update_project("demo", "v2")
assert s.get_project("demo")["project_md"] == "v2"
assert Path(tmp, "projects/demo/PROJECT.md.prev").read_text() == "v1"

has_model = (s.MODEL_DIR / "onnx" / "model_quantized.onnx.ok").exists()
if has_model:                                                     # 단어가 달라도 뜻으로 찾는다
    other = Path(tmp, "projects/demo/feature/abc/쿠폰.md")
    other.write_text("회원 등급별 쿠폰 발급 조건을 바꿨다\n", encoding="utf-8")
    hit = s.search("택배 요금 계산", project="demo")[0]
    assert hit["path"].endswith("작업.md"), hit
    assert s.search("배송비 정산")[0]["path"].endswith("작업.md")

    fresh = Path(tmp, "projects/demo/feature/abc/최근.md")       # 마지막에 색인된 문서를 같은 조각 수로 고쳐도 새 내용이 나온다
    keep = "그대로 두는 문단 " * 40
    for body in ("로그인 화면 색을 바꿨다", "고양이가 창가에서 낮잠을 잔다"):
        fresh.write_text(f"{keep}\n\n{body}\n", encoding="utf-8")
        os.utime(fresh, (len(body),) * 2)
        s.search("준비")
    assert any("고양이" in r[2] for r in s._vectors(s._db())[0]) and not any("로그인 화면" in r[2] for r in s._vectors(s._db())[0])
    embedded, real_embed = [], s._embed
    s._embed = lambda texts, kind: embedded.extend(texts if kind == "passage" else []) or real_embed(texts, kind)
    fresh.write_text(f"{keep}\n\n강아지가 마당에서 뛴다\n", encoding="utf-8")
    s.search("강아지")
    s._embed = real_embed
    assert len(embedded) == 1 and "강아지" in embedded[0], embedded   # 바뀐 조각만 임베딩한다
    fresh.unlink()

    import resource                                               # 긴 조각을 많이 임베딩해도 메모리가 몇 GB로 커지지 않는다 (맥은 바이트, 리눅스는 KB)

    s._embed([f"{i} " + "배송비 정산 쿼리를 고쳤다 " * 33 for i in range(64)], "passage")
    peak_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024**2 if sys.platform == "darwin" else 1024)
    assert peak_mb < 900, f"최대 메모리 {peak_mb:.0f}MB"

    os.environ["HOME"] = tmp                                      # 훅: 본문을 넣고, 같은 세션에서 같은 문서를 다시 넣지 않는다
    ask = {"prompt": "배송비 정산 쿼리를 수정한 기록", "session_id": "../../t1", "cwd": "/a/demo"}
    out = s.recall(ask)
    assert "작업.md\n배송비 정산 쿼리를 수정했다" in out, out
    assert "작업.md" not in s.recall(ask) and "작업.md" in s.recall({**ask, "session_id": "t2"})
    queries, real_find = [], s._find                              # 긴 지시문은 배경 뒤에 나오는 할 일까지 검색어로 쓴다
    s._find = lambda q, *a: queries.append(q) or real_find(q, *a)
    s.recall({**ask, "session_id": "t3", "prompt": "Background: " + "공통 배경 설명 " * 60 + "\n할 일: 배송비 정산 쿼리 수정"})
    s._find = real_find
    assert "배송비 정산" in queries[0]
    assert s.recall({**ask, "prompt": "응 좋아"}) == "" and Path(tmp, ".cache/work-memory/seen/t1").exists()
    doc.write_text("배송비 정산 쿼리를 수정했다. 관련: feature/abc/쿠폰.md\n", encoding="utf-8")
    import graph  # noqa: E402

    html = graph.build().read_text(encoding="utf-8")
    assert '"ref":[[' in html and "/*__DATA__*/" not in html      # 본문에 적힌 경로가 선이 된다
else:
    print("임베딩 모델이 없어 의미 검색 테스트는 건너뜀")

doc.unlink()                                                      # 지운 파일은 색인에서 빠진다
assert all(not r["path"].endswith("작업.md") for r in s.search("배송비 정산"))
assert s.search("배송비", project="other") == []

rec = s.append_record("newproj", "feature/b1/작업.md", "# 작업\n\n## 확정 사항 (2026-12-03)\n계획")   # 없던 프로젝트·문서도 만든다
s.append_record("newproj", "feature/b1/작업.md", "## 검증\n통과")
body = s.get_file(rec)
assert body.index("확정 사항") < body.index("## 검증") and body.count("# 작업") == 1, body   # 지우지 않고 이어 쓴다
for bad in ("../x.md", "/etc/x.md", "a.txt", ".hidden/a.md"):
    try:
        s.append_record("newproj", bad, "x")
        raise SystemExit(f"막혀야 함: {bad}")
    except ValueError:
        pass

for bad in ("../x", "a/b", ".."):                                 # 경로 탈출 차단
    try:
        s.add_log(bad, "t", "b")
        raise SystemExit(f"막혀야 함: {bad}")
    except ValueError:
        pass
try:
    s.get_file("../../etc/passwd")
    raise SystemExit("막혀야 함")
except ValueError:
    pass
import json  # noqa: E402
import shutil  # noqa: E402

# 세션 기록을 문서로 뽑기: 도구 출력과 시스템 문구는 빠지고, 비밀값은 가려지고, 고친 기록은 경로로 남는다
os.environ["CLAUDE_PROJECTS_DIR"] = str(Path(tmp, "claude"))
import sessions  # noqa: E402

Path(tmp, "claude/-x").mkdir(parents=True)
base = {"timestamp": "2026-12-01T00:00:00.000Z", "cwd": "/Users/a/Dev/acme/demo", "gitBranch": "feature/goods-x"}
Path(tmp, "claude/-x/abcd1234-0000.jsonl").write_text("\n".join(json.dumps(o, ensure_ascii=False, separators=(",", ":")) for o in [   # 실제 기록처럼 빈칸 없이
    {"type": "custom-title", "customTitle": "정산 버그"},
    {"type": "user", **base, "message": {"content": "정산 고쳐줘 token=abc123secret <system-reminder>숨길 문구</system-reminder>"}},
    {"type": "user", **base, "message": {"content": [{"type": "tool_result", "content": "도구 출력"}]}},
    {"type": "assistant", **base, "message": {"content": [
        {"type": "text", "text": "고쳤어요"},
        {"type": "tool_use", "name": "Write", "input": {"file_path": "/Users/a/Dev/acme/demo/work-logs/feature/abc/쿠폰.md"}},
        {"type": "tool_use", "name": "mcp__work-memory__append_record", "input": {"project": "demo", "path": "feature/abc/정산.md", "text": "x"}},
    ]}},
]), encoding="utf-8")
assert sessions.build().get("씀") == 1
made = next(Path(tmp, "projects/demo/sessions").glob("*-s-abcd1234.md")).read_text(encoding="utf-8")
assert made.startswith("# 정산 버그") and "고쳤어요" in made and "- feature/abc/쿠폰.md" in made and "- feature/abc/정산.md" in made, made
assert "[가림]" in made and "abc123secret" not in made and "숨길 문구" not in made and "도구 출력" not in made, made
assert sessions.build().get("그대로") == 1                         # 다시 돌려도 같은 문서는 다시 쓰지 않는다

# 세션 시작 훅: 크고 하루 넘게 안 쓰인 로그만 치운다 (진짜 휴지통 대신 가짜 trash로 확인)
import subprocess  # noqa: E402
import time  # noqa: E402

logs, trashed = Path(tmp, "projects/demo/feature/abc/큰 로그"), Path(tmp, "trashed")
logs.mkdir()
trashed.mkdir()
Path(tmp, "bin").mkdir()
Path(tmp, "bin/trash").write_text(f'#!/bin/sh\nmv "$1" "{trashed}"\n')
Path(tmp, "bin/trash").chmod(0o755)
for name, mb, days in (("old-big.log", 11, 2), ("new-big.log", 11, 0), ("old-small.log", 1, 2), ("old-big.json", 11, 2)):
    (logs / name).write_bytes(b"x" * mb * 1024 * 1024)
    os.utime(logs / name, (time.time() - days * 86400,) * 2)
auto = next(Path(tmp, "projects/demo/sessions").glob("*-s-abcd1234.md"))
if has_model:                                                     # 지금 세션을 뽑은 문서는 그 세션에 넣지 않는다
    assert auto.name in s.recall({"prompt": "정산 고쳐줘 정산 버그", "session_id": "other", "cwd": "/a/demo"})
    assert auto.name not in s.recall({"prompt": "정산 고쳐줘 정산 버그", "session_id": "abcd1234-0000", "cwd": "/a/demo"})
auto.unlink()
s._sync(s._db())
hook = subprocess.run([str(Path(__file__).parent.parent / "hooks/session-start.sh")], capture_output=True, text=True,
                      env={**os.environ, "PATH": f"{tmp}/bin:{os.environ['PATH']}", "CLAUDE_PROJECT_DIR": "/a/demo",
                           "WORK_MEMORY_MODEL_DIR": str(s.MODEL_DIR)})
assert [f.name for f in trashed.iterdir()] == ["old-big.log"], list(trashed.iterdir())
assert hook.returncode == 0 and "큰 로그/old-big.log" in hook.stdout and "PROJECT.md" in hook.stdout, hook.stdout
for _ in range(60):                                               # 뒤에서 지난 세션을 뽑고 색인까지 마친다
    if s._db().execute("select 1 from chunks where path like ? and (vec is not null or ?)", (f"%{auto.name}", not has_model)).fetchone():
        break
    time.sleep(0.5)
else:
    raise SystemExit("세션 시작 훅이 세션 문서를 만들지 않음")
time.sleep(1)

shutil.rmtree(tmp)
print("OK")
