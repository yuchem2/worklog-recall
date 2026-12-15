"""work-memory MCP: 프로젝트별 작업 기록(.md)을 한곳(WORK_MEMORY_DIR)에서 검색·기록한다.

원본은 항상 md 파일이다. SQLite 색인은 지워도 다시 만들어진다.
데이터 구조:
  <DIR>/projects/<프로젝트>/PROJECT.md         목표·현재 단계·핵심 결정 (고쳐 쓰는 문서)
  <DIR>/projects/<프로젝트>/sessions/*.md      세션별 기록 (새 파일만 추가, 덮어쓰지 않음)
  <DIR>/projects/<프로젝트>/**/*.md            기존 work-logs 같은 다른 문서도 색인
  <DIR>/memory/*.md                            프로젝트와 무관한 사실
"""
import os
import re
import secrets
import shutil
import sqlite3
import unicodedata
from datetime import datetime
from pathlib import Path

from mcp.server.mcpserver import MCPServer

DIR = Path(os.environ.get("WORK_MEMORY_DIR", "~/Dev/work-memory")).expanduser()
INDEX = DIR / ".index.db.v2"  # 표 구조를 바꾸면 이름도 바꾼다: 이미 떠 있는 옛 서버가 옛 구조로 쓰면 깨진다
# 로컬 임베딩 모델 multilingual-e5-small 경량판(외부 전송 없음). install.sh가 이 폴더에 받아 둔다.
# 다른 모델로 바꾸면 `server.py index --reset`으로 벡터를 다시 만든다.
MODEL_DIR = Path(os.environ.get("WORK_MEMORY_MODEL_DIR", "~/.cache/work-memory/multilingual-e5-small")).expanduser()
MIN_SIM = 0.87  # 이 모델에서 관련 기록과 "응 커밋해줘" 같은 말이 갈리는 유사도. 모델을 바꾸면 다시 잰다
CHUNK_CHARS = 500  # 이 모델은 긴 글의 뒷부분을 잘라 버리므로 문단 단위로 짧게 자른다

mcp = MCPServer(
    "work-memory",
    instructions=(
        "프로젝트별 작업 기록·목표를 찾고 남기는 로컬 기억 서버. "
        "과거 작업·결정이 언급되거나 새 작업을 시작할 때 먼저 search/get_project로 확인한다. "
        "계획이 확정되면 append_record로 그 작업의 기록 문서를 만들고 변경·리뷰·검증을 같은 문서에 이어 쓰며, "
        "작업이 끝나면 add_log로 한 건 남긴다. 어느 프로젝트에서든 같다. "
        "project 인자는 projects/ 아래 폴더 이름이다 (list_projects로 확인, 없으면 저장소 폴더 이름으로 새로 쓴다)."
    ),
)


def _project_dir(project: str) -> Path:
    # 경로 탈출 방지: 폴더 이름 한 단계만 허용
    if not re.fullmatch(r"[\w.\-]+", project) or project in (".", ".."):
        raise ValueError(f"잘못된 project 이름: {project!r}")
    return DIR / "projects" / project


def _db() -> sqlite3.Connection:
    DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(INDEX)
    db.execute("create table if not exists meta(path text primary key, mtime real)")
    # 검색은 모두 조각 단위다. vec가 null이면 아직 임베딩 전이다.
    # autoincrement: 번호를 다시 쓰지 않아야 _vectors가 바뀐 것을 안다
    db.execute("create table if not exists chunks(id integer primary key autoincrement, path text, text text, vec blob)")
    db.execute("create index if not exists chunks_path on chunks(path)")
    db.execute("create virtual table if not exists chunks_fts using fts5(grams, content='', contentless_delete=1)")
    return db


def _grams(text: str) -> list[str]:
    """단어 색인용 조각말. 한글은 두 글자씩 잘라 조사가 붙어도 맞고, 영문은 snake_case·camelCase를 나눈다."""
    out = []
    for w in re.findall(r"[가-힣]+|[A-Z]?[a-z]+|[A-Z]+|[0-9]+", unicodedata.normalize("NFC", text)):
        out += [w[i:i + 2] for i in range(max(len(w) - 1, 1))] if w[0] >= "가" else [w.lower()]
    return out


def _project_of(rel: str) -> str:
    parts = Path(rel).parts
    return parts[1] if parts[0] == "projects" and len(parts) > 2 else ""


def _chunk(text: str) -> list[str]:
    """빈 줄 기준 문단을 CHUNK_CHARS 안팎으로 묶는다. 너무 긴 문단은 잘라 나눈다."""
    out, buf = [], ""
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        if buf and len(buf) + len(para) > CHUNK_CHARS:
            out.append(buf)
            buf = ""
        while len(para) > CHUNK_CHARS:
            out.append(para[:CHUNK_CHARS])
            para = para[CHUNK_CHARS:]
        buf = f"{buf}\n{para}" if buf else para
    if buf:
        out.append(buf)
    return out


def _sync(db: sqlite3.Connection) -> None:
    """바뀐 md 파일만 다시 색인하고, 사라진 파일은 색인에서 뺀다. 글자가 그대로인 조각은 벡터를 다시 쓴다."""
    seen = {}
    for p in DIR.rglob("*.md"):
        rel = p.relative_to(DIR)
        if any(part.startswith(".") or part == "node_modules" for part in rel.parts):
            continue
        seen[str(rel)] = p.stat().st_mtime
    known = dict(db.execute("select path, mtime from meta"))
    gone = known.keys() - seen.keys()
    changed = [rel for rel, mtime in seen.items() if known.get(rel) != mtime]
    if not gone and not changed:
        return
    db.execute("begin immediate")  # 여러 세션의 서버가 같은 색인을 쓴다
    for rel in [*gone, *changed]:
        vecs = dict(db.execute("select text, vec from chunks where path=?", (rel,)))
        db.execute("delete from chunks_fts where rowid in (select id from chunks where path=?)", (rel,))
        db.execute("delete from chunks where path=?", (rel,))
        db.execute("delete from meta where path=?", (rel,))
        if rel in gone:
            continue
        for c in _chunk((DIR / rel).read_text(encoding="utf-8", errors="replace")):
            row = db.execute("insert into chunks(path, text, vec) values (?,?,?)", (rel, c, vecs.get(c))).lastrowid
            db.execute("insert into chunks_fts(rowid, grams) values (?,?)", (row, " ".join(_grams(f"{Path(rel).stem} {c}"))))
        db.execute("insert into meta values (?,?)", (rel, seen[rel]))
    db.commit()


_model = None
_matrix = (None, None, None)  # (캐시 키, 조각 id·경로 목록, 벡터 행렬)


def _embed(texts: list[str], kind: str):
    """kind: e5 계열 모델이 요구하는 접두어 'query' 또는 'passage'."""
    global _model
    import numpy as np
    from fastembed import TextEmbedding

    if _model is None:
        from fastembed.common.model_description import ModelSource, PoolingType

        if not (MODEL_DIR / "onnx" / "model_quantized.onnx.ok").exists():  # install.sh가 다 받은 뒤 남기는 표시
            raise FileNotFoundError(f"임베딩 모델이 없습니다: {MODEL_DIR} (install.sh를 실행하세요)")
        name = "work-memory/multilingual-e5-small"  # fastembed 기본 목록에 없어 직접 등록, 파일은 로컬 폴더에서 읽는다
        TextEmbedding.add_custom_model(
            model=name, pooling=PoolingType.MEAN, normalization=True,
            sources=ModelSource(hf="Xenova/multilingual-e5-small"), dim=384, model_file="onnx/model_quantized.onnx",
        )
        _model = TextEmbedding(name, specific_model_path=str(MODEL_DIR))
    # 한 개씩 계산한다: 묶으면 빨라지지 않으면서 계산용 메모리만 몇 GB로 커지고, ONNX가 프로세스가 끝날 때까지 쥐고 있다
    v = np.array(list(_model.embed([f"{kind}: {t}" for t in texts], batch_size=1)), dtype="float32")
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def _embed_pending(db: sqlite3.Connection, limit: int | None = None, progress=None) -> int:
    """아직 벡터가 없는 조각을 임베딩한다. 남은 개수를 돌려준다.

    검색 중에는 limit을 작게 줘서 호출이 오래 걸리지 않게 하고, 전체 색인은 `server.py index`로 한다.
    """
    sql = "select id, path, text from chunks where vec is null" + (f" limit {int(limit)}" if limit else "")
    rows = db.execute(sql).fetchall()
    for i in range(0, len(rows), 64):
        batch = rows[i:i + 64]
        # 파일 이름(대개 작업명)을 앞에 붙여 조각만으로는 빠지는 맥락을 보탠다
        vecs = _embed([f"{Path(p).stem}\n{t}" for _, p, t in batch], "passage")
        db.executemany("update chunks set vec=? where id=?", [(v.tobytes(), r[0]) for v, r in zip(vecs, batch)])
        db.commit()
        if progress:
            progress(min(i + 64, len(rows)), len(rows))
    return db.execute("select count(*) from chunks where vec is null").fetchone()[0]


def _vectors(db: sqlite3.Connection):
    """([(조각 번호, 경로, 본문)], 정규화된 벡터 행렬). 색인이 바뀔 때만 다시 읽는다."""
    global _matrix
    import numpy as np

    key = db.execute("select count(*), coalesce(max(id), 0) from chunks where vec is not null").fetchone()
    if _matrix[0] != key:
        rows = db.execute("select id, path, text, vec from chunks where vec is not null").fetchall()
        mat = np.frombuffer(b"".join(r[3] for r in rows), dtype="float32").reshape(len(rows), -1) if rows else None
        _matrix = (key, [r[:3] for r in rows], mat)
    return _matrix[1], _matrix[2]


def _keyword(db: sqlite3.Connection, query: str, prefix: str) -> dict[str, str]:
    """단어가 맞는 순서의 {경로: 가장 맞는 조각}. 하나라도 맞으면 찾고 순위는 bm25가 정한다."""
    match = " OR ".join(f'"{w}"' for w in dict.fromkeys(_grams(query)))
    if not match:
        return {}
    out = {}
    for path, text in db.execute(
        "select c.path, c.text from chunks_fts join chunks c on c.id = chunks_fts.rowid "
        "where chunks_fts match ? and substr(c.path, 1, ?) = ? order by chunks_fts.rank limit 1000",
        (match, len(prefix), prefix),
    ):
        out.setdefault(path, text)
    return out


def _semantic(db: sqlite3.Connection, query: str, prefix: str) -> dict[str, tuple[str, float]]:
    """뜻이 가까운 순서의 {경로: (가장 가까운 조각, 유사도)}."""
    rows, mat = _vectors(db)
    if mat is None:
        return {}
    scores = mat @ _embed([query], "query")[0]
    out = {}
    for i in scores.argsort()[::-1]:
        _, path, text = rows[i]
        if path.startswith(prefix):
            out.setdefault(path, (text, float(scores[i])))
    return out


def _find(query: str, project: str = "", limit: int = 10) -> list[dict]:
    db = _db()
    _sync(db)
    prefix = f"projects/{project}/" if project else ""
    keyword = _keyword(db, query, prefix)
    try:
        _embed_pending(db, limit=64)
        semantic = _semantic(db, query, prefix)
    except Exception:  # 임베딩 패키지·모델이 없어도 단어 검색은 계속 된다
        semantic = {}
    # 두 순위를 합친다(RRF): 양쪽에서 모두 위에 있는 문서가 먼저 온다. 본문은 더 위에 오른 쪽의 조각을 쓴다
    score, best = {}, {}
    for ranked in (keyword, {p: t for p, (t, _) in semantic.items()}):
        for rank, (path, text) in enumerate(list(ranked.items())[:max(limit * 3, 60)]):
            score[path] = score.get(path, 0) + 1 / (60 + rank)
            if path not in best or rank < best[path][0]:
                best[path] = (rank, text)
    return [
        {"path": p, "project": _project_of(p), "text": best[p][1], "sim": round(semantic[p][1], 3) if p in semantic else None}
        for p in sorted(score, key=score.get, reverse=True)[:limit]
    ]


@mcp.tool()
def search(query: str, project: str = "", limit: int = 10) -> list[dict]:
    """기록 전체를 검색한다(단어 + 의미). project를 주면 그 프로젝트만.

    text는 가장 맞는 대목이고, 앞뒤가 더 필요하면 path를 get_file로 읽는다. sim은 의미 유사도로 0.87 아래면 관련이 적을 수 있다.
    """
    return _find(query, project, limit) if query.strip() else []


def recall(hook: dict) -> str:
    """UserPromptSubmit 훅: 프롬프트와 뜻이 가까운 과거 기록의 본문을 돌려준다. 같은 세션에서 한 번 넣은 문서는 다시 넣지 않는다."""
    prompt = (hook.get("prompt") or "").strip()[:1500]  # 다른 세션이 넘긴 지시문은 공통 배경이 앞에 길게 오고 할 일이 뒤에 나온다
    if len(prompt) < 8 or prompt.startswith("/"):
        return ""
    cwd = f"/{hook.get('cwd', '')}/".lower()
    pos, project = max(((cwd.rfind(f"/{x.name.lower()}/"), x.name) for x in (DIR / "projects").iterdir()), default=(-1, ""))  # 가장 깊은 폴더 이름
    project = project if pos >= 0 else ""
    seen = Path.home() / ".cache/work-memory/seen" / Path(hook.get("session_id") or "x").name
    done = set(seen.read_text(encoding="utf-8").splitlines()) if seen.exists() else set()
    if project:
        done.add(f"projects/{project}/PROJECT.md")  # SessionStart 훅이 이미 넣었다
    own = f"-s-{seen.name[:8]}.md"  # 지금 이 세션을 뽑은 문서
    hits = [r for r in _find(prompt, project, 30) if (r["sim"] or 0) >= MIN_SIM and r["path"] not in done and not r["path"].endswith(own)]
    hits.sort(key=lambda r: bool(re.search(r"/sessions/[\d-]{10}-s-", r["path"])))  # 결정이 적힌 기록을 자동으로 뽑은 세션보다 먼저
    if not hits:
        return ""
    seen.parent.mkdir(parents=True, exist_ok=True)
    with seen.open("a", encoding="utf-8") as f:
        f.writelines(r["path"] + "\n" for r in hits[:3])
    return "## work-memory: 이 프롬프트와 관련된 과거 기록 (관련 없으면 무시. 앞뒤가 필요하면 get_file로 읽기)\n" + "\n".join(
        f"\n### {r['path']}\n{r['text']}" for r in hits[:3])


@mcp.tool()
def list_projects() -> list[str]:
    """등록된 프로젝트(projects/ 아래 폴더) 이름 목록."""
    root = DIR / "projects"
    return sorted(d.name for d in root.iterdir() if d.is_dir()) if root.exists() else []


@mcp.tool()
def get_project(project: str) -> dict:
    """PROJECT.md(목표·현재 단계)와 최근 기록 5건의 경로를 돌려준다."""
    d = _project_dir(project)
    pm = d / "PROJECT.md"
    recent = sorted(d.rglob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True) if d.exists() else []
    return {
        "project_md": pm.read_text(encoding="utf-8") if pm.exists() else "(PROJECT.md 없음 — update_project로 만든다)",
        "recent": [str(p.relative_to(DIR)) for p in recent if p.name != "PROJECT.md"][:5],
    }


@mcp.tool()
def recent(project: str = "", limit: int = 10) -> list[str]:
    """최근 바뀐 기록 경로 (project 비우면 전체)."""
    base = _project_dir(project) if project else DIR
    files = [p for p in base.rglob("*.md") if not any(x.startswith(".") for x in p.relative_to(DIR).parts)]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return [str(p.relative_to(DIR)) for p in files[:limit]]


@mcp.tool()
def get_file(path: str) -> str:
    """search/recent 결과의 path(DIR 기준 상대 경로)로 파일 내용을 읽는다."""
    p = (DIR / path).resolve()
    if DIR.resolve() not in p.parents or p.suffix != ".md":
        raise ValueError("DIR 아래의 .md 파일만 읽을 수 있다")
    return p.read_text(encoding="utf-8", errors="replace")


def _index_later() -> None:
    """기록을 쓴 직후 뒤에서 색인과 임베딩을 해 둔다. 그래야 다음 검색이 계산을 기다리지 않는다. 실패해도 검색 때 다시 처리된다."""
    import threading

    def work():
        try:
            db = _db()
            _sync(db)
            _embed_pending(db)
        except Exception:
            pass

    threading.Thread(target=work, daemon=True).start()


@mcp.tool()
def add_log(project: str, title: str, body: str) -> str:
    """세션 기록을 새 파일로 남긴다 (덮어쓰지 않으므로 병렬 세션이 충돌하지 않는다)."""
    d = _project_dir(project) / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^\w가-힣]+", "-", title).strip("-")[:40] or "log"
    f = d / f"{datetime.now():%Y-%m-%d}-{slug}-{secrets.token_hex(2)}.md"
    f.write_text(f"# {title}\n\n{body}\n", encoding="utf-8")
    _index_later()
    return str(f.relative_to(DIR))


@mcp.tool()
def append_record(project: str, path: str, text: str) -> str:
    """작업 기록 문서에 이어 쓴다. 없으면 만든다. path는 프로젝트 폴더 기준(예: feature/<브랜치>/<작업명>.md).

    한 작업의 계획·변경·리뷰·검증을 한 문서에 차례로 쌓을 때 쓴다. 기존 내용은 고치지 않고 끝에 덧붙인다.
    """
    root = _project_dir(project).resolve()
    f = (root / path).resolve()
    if root not in f.parents or f.suffix != ".md" or any(part.startswith(".") for part in f.relative_to(root).parts):
        raise ValueError("프로젝트 폴더 아래의 .md 파일만 쓸 수 있다")
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a", encoding="utf-8") as out:  # 덧붙이기만 한다: 병렬 세션이 서로의 내용을 지우지 않는다
        out.write(("" if f.stat().st_size == 0 else "\n") + text.rstrip() + "\n")
    _index_later()
    return str(Path("projects") / project / f.relative_to(root))


MAP_PORT = int(os.environ.get("WORK_MEMORY_MAP_PORT", "18222"))


def _map_running() -> bool:
    import socket

    with socket.socket() as sock:
        sock.settimeout(0.3)
        return sock.connect_ex(("127.0.0.1", MAP_PORT)) == 0


@mcp.tool()
def open_map(project: str = "") -> str:
    """기록 지도(그래프 화면)를 켜고 주소를 돌려준다. 사용자가 "기록 정보/기록 지도 보여줘"라고 하면 부르고, 받은 주소를 브라우저로 연다.

    project를 주면 그 프로젝트의 지도로 열린다. 10분 동안 아무도 안 보면 서버는 스스로 꺼진다.
    """
    import subprocess
    import sys
    import time as _time

    if project:
        _project_dir(project)  # 이름 검사
    if not _map_running():
        subprocess.Popen(  # 이 세션이 끝나도 지도는 떠 있도록 따로 띄운다
            [sys.executable, str(Path(__file__).resolve()), "serve", str(MAP_PORT)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )
        for _ in range(50):
            if _map_running():
                break
            _time.sleep(0.2)
        else:
            raise RuntimeError(f"기록 지도 서버가 뜨지 않았다 (포트 {MAP_PORT})")
    from urllib.parse import quote

    return f"http://127.0.0.1:{MAP_PORT}/" + (f"#{quote(project)}" if project else "")


@mcp.tool()
def close_map() -> str:
    """기록 지도 서버를 끈다."""
    import urllib.request

    if not _map_running():
        return "이미 꺼져 있다"
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{MAP_PORT}/quit", timeout=3).read()
    except OSError:
        pass
    return "껐다"


@mcp.tool()
def update_project(project: str, content: str) -> str:
    """PROJECT.md 전체를 새 내용으로 바꾼다. 이전 내용은 PROJECT.md.prev에 남는다."""
    d = _project_dir(project)
    d.mkdir(parents=True, exist_ok=True)
    pm = d / "PROJECT.md"
    if pm.exists():
        shutil.copy2(pm, d / "PROJECT.md.prev")
    pm.write_text(content, encoding="utf-8")
    _index_later()
    return str(pm.relative_to(DIR))


if __name__ == "__main__":
    import sys

    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "index":  # 전체 임베딩 색인 (처음 한 번, 또는 모델을 바꿨을 때 --reset)
        db = _db()
        if "--reset" in sys.argv:
            for table in ("meta", "chunks_fts", "chunks"):
                db.execute(f"delete from {table}")
            db.commit()
        _sync(db)
        _embed_pending(db, progress=lambda done, total: print(f"\r임베딩 {done}/{total}", end="", flush=True))
        print("\n색인 완료:", db.execute("select count(distinct path), count(*) from chunks").fetchone(), "(문서, 조각)")
    elif cmd == "graph":  # 그래프 보기 파일 생성
        import graph

        print("그래프 파일:", graph.build())
    elif cmd == "sessions":  # 세션 대화 기록을 세션당 문서 한 장으로 뽑는다 (숫자를 주면 최근 그만큼만)
        import sessions

        limit = int(sys.argv[2]) if len(sys.argv) > 2 else 0
        print("\n세션 문서:", sessions.build(limit, lambda done, total: print(f"\r세션 {done}/{total}", end="", flush=True)))
    elif cmd == "recall":  # 훅이 부른다. 실패해도 조용히 끝나 프롬프트를 막지 않는다
        import json

        try:
            print(recall(json.load(sys.stdin)), end="")
        except Exception:
            pass
    elif cmd == "serve":  # 기록이 바뀌면 따라 바뀌는 그래프 화면
        import graph

        graph.serve(int(sys.argv[2]) if len(sys.argv) > 2 else MAP_PORT)
    else:
        mcp.run()
