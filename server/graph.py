"""기록을 그래프로 보는 graph.html을 만든다.  실행: python server/server.py graph

점 = 문서 하나. 선은 두 종류다.
  ref: 문서 본문에 다른 문서의 경로나 [[이름]]이 적혀 있다 (실제로 이어진 작업)
  sim: 내용이 비슷하다 (임베딩 유사도 상위 5개까지, 화면에서 개수를 조절)

분류 라벨(대분류, 소분류)은 아래 순서로 정한다. 앞에서 정해지면 뒤는 보지 않는다.
  1. 문서 맨 위 5줄 안의 `분류: 결제/쿠폰` 줄
  2. projects/<프로젝트>/categories.json 의 패턴 (브랜치 이름 또는 프로젝트 폴더 기준 경로)
  3. feature 밖의 문서는 폴더 이름
  4. 내용이 가장 비슷한 문서들의 라벨 (추정 표시)
  5. 미분류
분류 규칙(categories.json)이 없는 프로젝트는 위 3~4단계 대신 내용이 비슷한 문서끼리 자동으로 묶고(임베딩),
묶음마다 이름을 붙인다(그 묶음에서만 자주 나오는 낱말 두 개). 기록은 컴퓨터 밖으로 나가지 않는다.
"""
import json
import re
import time
from collections import Counter
from fnmatch import fnmatch
from pathlib import Path

import server as s

MAX_NEIGHBORS = 5
TEMPLATE = Path(__file__).with_name("graph_template.html")
UNLABELED = ["미분류", ""]


def _title(path: str, text: str) -> str:
    m = re.search(r"^#\s+(.+)$", text, re.M)
    return (m.group(1).strip() if m else Path(path).stem)[:80]


def _tail(path: str) -> str:
    """프로젝트 폴더 기준 경로. 프로젝트 밖 문서는 그대로."""
    parts = Path(path).parts
    return "/".join(parts[2:]) if parts[0] == "projects" and len(parts) > 2 else path


def _ref_edges(docs: list[tuple[str, str]]) -> set[tuple[int, int]]:
    index = {p: i for i, (p, _) in enumerate(docs)}
    by_tail, by_stem = {}, {}
    for p in index:
        by_tail[(s._project_of(p), _tail(p))] = p
        by_stem.setdefault(Path(p).stem, []).append(p)
    edges = set()
    for src, text in docs:
        proj, here = s._project_of(src), str(Path(src).parent)
        found = set()
        for m in re.findall(r"[\w가-힣.\-/~]+\.md", text):
            m = re.sub(r"^.*?(?:work-logs|projects/[\w.\-]+)/", "", m)  # 옛 표기·절대 경로의 앞부분 제거
            # 폴더 없이 이름만 적힌 것(README.md 등)은 다른 저장소의 파일일 수 있어 같은 폴더의 문서일 때만 잇는다
            found.add((by_tail.get((proj, m)) if "/" in m else None) or (f"{here}/{m}" if f"{here}/{m}" in index else None))
        for m in re.findall(r"\[\[([^\]|#]+)", text):
            hits = by_stem.get(m.strip(), [])
            found.add(hits[0] if len(hits) == 1 else None)
        for dst in found - {None, src}:
            edges.add(tuple(sorted((index[src], index[dst]))))
    return edges


def _doc_sim(db, paths: list[str]):
    """문서끼리의 유사도 행렬(자기 자신은 -1)과, 벡터가 있는 문서 표시. 임베딩이 없으면 (None, None)."""
    import numpy as np

    rows, mat = s._vectors(db)
    if mat is None:
        return None, None
    index = {p: i for i, p in enumerate(paths)}
    doc = np.zeros((len(paths), mat.shape[1]), dtype="float32")
    for (_, path, _), vec in zip(rows, mat):
        if path in index:
            doc[index[path]] += vec
    norm = np.linalg.norm(doc, axis=1)
    doc = doc / np.where(norm == 0, 1, norm)[:, None]
    sim = doc @ doc.T
    np.fill_diagonal(sim, -1)
    return sim, norm > 0


def _sim_edges(sim, has_vec) -> list[tuple[int, int, int]]:
    """(문서 a, 문서 b, 순위). 순위 1이 가장 비슷한 이웃."""
    best = {}
    for a in range(len(sim)):
        if not has_vec[a]:
            continue
        for rank, b in enumerate(sim[a].argsort()[::-1][:MAX_NEIGHBORS], 1):
            key = tuple(sorted((a, int(b))))
            best[key] = min(best.get(key, 9), rank)
    return [(a, b, r) for (a, b), r in best.items()]


def _rules(project: str) -> list[tuple[str, list[str]]]:
    """categories.json -> [(패턴, [대분류, 소분류])]. 파일이 없거나 깨졌으면 빈 목록."""
    try:
        data = json.loads((s.DIR / "projects" / project / "categories.json").read_text(encoding="utf-8"))
        return [(pat, [major, minor]) for major, minors in data.items() for minor, pats in minors.items() for pat in pats]
    except (OSError, ValueError, AttributeError):
        return []


STOP = set("why how apply never always note the and for with that this when from not use with 관련 때만 이후 이전 확인 사용 같은 있는 없는 하면 한다 했다 된다 위해 대한 통해 경우 기록 세션 사용자 sessions none notes working their there which will would could have has was are been into than then them they you your our out all any can may more also only just like".split())
AUTO_MIN = 8  # 문서가 이보다 적은 프로젝트는 묶어도 의미가 없다


def _word_list(text: str) -> list[str]:
    words = re.findall(r"[가-힣]{2,}|[A-Za-z][A-Za-z0-9_]{2,}", text.lower())
    return [re.sub(r"(으로|에서|에게|하고|하는|했다|이다|은|는|이|가|을|를|의|에|도|로|과|와)$", "", w) if re.match("[가-힣]", w) and len(w) > 2 else w for w in words]


def _auto_topics(idx: list[int], docs, sim) -> dict[int, list[str]]:
    """한 프로젝트의 문서(idx)를 k개로 묶고(가장 먼 문서를 씨앗으로 한 k-medoids) 이름을 붙인다."""
    import math

    import numpy as np

    n = len(idx)
    k = max(3, min(8, round(math.sqrt(n / 2))))
    d = np.array([[sim[a][b] if a != b else 1.0 for b in idx] for a in idx])
    # e5 유사도는 모두 높게 몰려 있어 그대로는 한 덩어리가 된다: 평균을 빼고(중심화) 큰 성분 몇 개로 좌표를 만든 뒤 k-means
    c = d - d.mean(axis=0) - d.mean(axis=1)[:, None] + d.mean()
    vals, vecs = np.linalg.eigh(c)
    x = vecs[:, -k:] * np.sqrt(np.maximum(vals[-k:], 0))
    x = x / np.maximum(np.linalg.norm(x, axis=1, keepdims=True), 1e-9)
    seeds = [int(np.linalg.norm(x, axis=1).argmax())]
    while len(seeds) < k:  # 이미 뽑은 씨앗에서 가장 먼 문서를 다음 씨앗으로
        seeds.append(int(np.linalg.norm(x[:, None] - x[seeds][None], axis=2).min(axis=1).argmax()))
    cent = x[seeds]
    for _ in range(20):
        label = np.linalg.norm(x[:, None] - cent[None], axis=2).argmin(axis=1)
        cent = np.array([x[label == j].mean(axis=0) if (label == j).any() else cent[j] for j in range(k)])
    # 이름: 제목 낱말은 3배로 세고, 프로젝트 전체에서 흔한 낱말은 깎는다
    def words(i):
        text = docs[idx[i]][1]
        title = re.search(r"^#\s+(.+)$", text, re.M)
        return Counter(_word_list(text)) + Counter({w: 2 for w in _word_list(title.group(1))} if title else {})
    bag = [words(i) for i in range(n)]
    df = Counter(w for b in bag for w in b)
    out = {}
    for c in range(k):
        members = [i for i in range(n) if label[i] == c]
        if not members:
            continue
        have = Counter(w for i in members for w in bag[i])
        score = {w: (v / len(members)) * math.log(n / df[w]) for w, v in have.items() if w not in STOP and df[w] < n * 0.4 and (v > 1 or len(members) == 1)}
        name = "·".join(w for w, _ in sorted(score.items(), key=lambda kv: -kv[1])[:2]) or "기타"
        for i in members:
            path = docs[idx[i]][0]
            kind = "세션" if "/sessions/" in path else "메모" if "/notes/" in path else "기록"
            out[idx[i]] = [kind, name]  # 대분류는 문서 종류, 소분류가 자동 묶음 이름(왼쪽 목록에서 접힌 묶음으로 보인다)
    return out


def _labels(docs: list[tuple[str, str]], sim, has_vec) -> list[tuple[list[str], bool]]:
    """문서마다 ([대분류, 소분류], 추정 여부)."""
    rules, out = {}, []
    for path, text in docs:
        parts = Path(path).parts
        proj, tail = s._project_of(path), _tail(path)
        branch = parts[3] if proj and len(parts) > 4 and parts[2] == "feature" else ""
        label = None
        # 문서 맨 위 5줄 안의 짧은 줄만 라벨로 본다 (본문 속 "분류: ..." 문장과 구분)
        m = re.search(r"^분류:\s*([^=\n]{1,30})$", "\n".join(text.splitlines()[:5]), re.M)
        if m:
            major, _, minor = m.group(1).partition("/")
            label = [major.strip(), minor.strip()]
        if not label and proj:
            for pat, lab in rules.setdefault(proj, _rules(proj)):
                if (branch and fnmatch(branch, pat)) or fnmatch(tail, pat):
                    label = lab
                    break
        if not label and not branch:
            folder = parts[2] if proj and len(parts) > 3 else parts[0] if not proj and len(parts) > 1 else ""
            if folder not in ("sessions", "notes"):  # 세션 문서와 옮겨 온 메모는 폴더 이름 대신 내용이 비슷한 문서의 분류를 따라간다(4단계)
                label = [folder or "기타", ""]
        out.append((label, False))
    if sim is not None:  # 4단계: 라벨이 정해진 가장 비슷한 문서 5개의 다수결
        known = [i for i, (lab, _) in enumerate(out) if lab]
        for i, (lab, _) in enumerate(out):
            if lab or not has_vec[i] or not known:
                continue
            proj = s._project_of(docs[i][0])  # 다른 프로젝트의 분류를 빌려 오지 않는다
            near = sorted((j for j in known if s._project_of(docs[j][0]) == proj), key=lambda j: -sim[i][j])[:5]
            if near:
                out[i] = (list(Counter(tuple(out[j][0]) for j in near).most_common(1)[0][0]), True)
            elif "/sessions/" in docs[i][0] or "/notes/" in docs[i][0]:
                out[i] = (["세션" if "/sessions/" in docs[i][0] else "메모", ""], False)  # 분류 규칙이 없는 프로젝트
    if sim is not None:  # 규칙이 없는 프로젝트는 내용으로 자동 묶기
        by_proj = {}
        for i, (path, _) in enumerate(docs):
            proj = s._project_of(path)
            if proj and has_vec[i] and not rules.get(proj) and not re.search(r"^분류:", "\n".join(docs[i][1].splitlines()[:5]), re.M):
                by_proj.setdefault(proj, []).append(i)
        for idx in by_proj.values():
            if len(idx) >= AUTO_MIN:
                for i, lab in _auto_topics(idx, docs, sim).items():
                    out[i] = (lab, True)
    return [(lab or UNLABELED, guess) for lab, guess in out]


def _version(db) -> str:
    """기록이나 분류 규칙이 바뀌면 달라지는 값. 화면이 이 값으로 새로 받을지 정한다."""
    s._sync(db)
    count, newest = db.execute("select count(*), coalesce(max(mtime), 0) from meta").fetchone()
    rules = sum(p.stat().st_mtime for p in s.DIR.glob("projects/*/categories.json"))
    return f"{count}-{newest}-{rules}"


def data(db=None) -> dict:
    db = db or s._db()
    ver = _version(db)
    paths = [p for p, in db.execute("select path from meta order by path")]
    docs = [(p, (s.DIR / p).read_text(encoding="utf-8", errors="replace")) for p in paths]
    sim, has_vec = _doc_sim(db, paths)
    labels = _labels(docs, sim, has_vec)
    nodes = []
    for (path, text), (label, guess) in zip(docs, labels):
        parts = Path(path).parts
        in_project = parts[0] == "projects" and len(parts) > 2
        nodes.append({
            "p": path,
            "t": _title(path, text),
            "proj": s._project_of(path),
            "area": (parts[2] if len(parts) > 3 else "(루트)") if in_project else parts[0],
            "sub": parts[3] if in_project and len(parts) > 4 else "",
            "c": label,
            "cg": int(guess),
            "d": time.strftime("%Y-%m-%d", time.localtime((s.DIR / path).stat().st_mtime)),
            "n": len(text),
            "x": re.sub(r"\s+", " ", re.sub(r"^#.*$", "", text, count=1, flags=re.M)).strip()[:220],
        })
    refs = _ref_edges(docs)
    return {
        "ver": ver,
        "made": time.strftime("%Y-%m-%d %H:%M"),
        "root": str(s.DIR),
        "nodes": nodes,
        "ref": sorted(refs),
        "sim": [e for e in (_sim_edges(sim, has_vec) if sim is not None else []) if (e[0], e[1]) not in refs],
    }


def _json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def build() -> Path:
    """오프라인으로 열 수 있는 스냅샷 한 파일."""
    payload = _json(data()).replace("</", "<\\/")
    out = s.DIR / "graph.html"
    out.write_text(TEMPLATE.read_text(encoding="utf-8").replace("/*__DATA__*/null", payload), encoding="utf-8")
    return out


def render(path: str) -> str:
    """문서 한 건을 화면에 넣을 HTML로 바꾼다. 문서 안의 HTML 태그는 글자로만 보여 준다(실행되지 않는다)."""
    from markdown_it import MarkdownIt

    text = s.get_file(path)  # DIR 아래의 .md인지 여기서 검사한다
    front = ""
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)  # 맨 위 머리말(front matter)은 본문과 따로 보여 준다
    if m:
        front, text = m.group(1), text[m.end():]
    md = MarkdownIt("commonmark", {"html": False}).enable("table").enable("strikethrough")
    html = md.render(text)
    html = re.sub(r"<li>\s*(<p>)?\[( |x|X)\]\s", lambda k: f'<li class="task">{k.group(1) or ""}<input type="checkbox" disabled{" checked" if k.group(2).strip() else ""}> ', html)
    html = html.replace("<table>", '<div class="tablewrap"><table>').replace("</table>", "</table></div>")
    if front:
        html = '<pre class="front">' + front.replace("&", "&amp;").replace("<", "&lt;") + "</pre>" + html
    return html


def serve(port: int = 18222, idle_minutes: float = 10) -> None:
    """기록이 바뀌면 화면이 따라 바뀌는 보기 서버. 이 컴퓨터(127.0.0.1)에서만 열린다.

    화면은 보이는 동안 3초마다 물어본다. 그 물음이 idle_minutes 동안 없으면(창을 닫았거나 가려 뒀으면) 스스로 꺼진다.
    """
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    seen = [time.time()]

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            route = self.path.split("?")[0]
            seen[0] = time.time()
            if route == "/quit":  # 끄기 (open_map/close_map 도구가 부른다)
                self.send_response(200)
                self.end_headers()
                self.wfile.write("꺼집니다".encode())
                threading.Thread(target=httpd.shutdown, daemon=True).start()
                return
            try:
                if route in ("/", "/graph.html"):
                    body, kind = TEMPLATE.read_bytes(), "text/html; charset=utf-8"
                elif route == "/version":
                    body, kind = _version(s._db()).encode(), "text/plain"
                elif route == "/doc":
                    from urllib.parse import parse_qs, urlparse

                    path = parse_qs(urlparse(self.path).query).get("path", [""])[0]
                    body, kind = render(path).encode(), "text/html; charset=utf-8"
                elif route == "/data.json":
                    db = s._db()
                    s._sync(db)
                    try:
                        s._embed_pending(db)  # 바뀐 문서의 조각만 새로 계산한다
                    except Exception:
                        pass  # 모델이 없으면 비슷한 문서 선만 빠진다
                    body, kind = _json(data(db)).encode(), "application/json"
                else:
                    self.send_error(404)
                    return
            except Exception as e:  # 화면에 원인을 보여 준다
                self.send_error(500, str(e))
                return
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", port), Handler)

    def watch():
        while time.time() - seen[0] < idle_minutes * 60:
            time.sleep(5)
        httpd.shutdown()

    threading.Thread(target=watch, daemon=True).start()
    print(f"기록 지도: http://127.0.0.1:{port}/  ({idle_minutes:g}분 동안 아무도 안 보면 꺼집니다. Ctrl+C로도 종료)", flush=True)
    httpd.serve_forever()
