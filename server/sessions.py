"""세션 대화 기록(~/.claude/projects/*/*.jsonl)을 세션당 문서 한 장으로 뽑는다.  실행: python server/server.py sessions

원본은 대부분 도구 출력이라 그대로 넣지 않는다. 세션마다 아래만 뽑는다 (모델을 부르지 않으므로 토큰이 들지 않는다).
  - 사용자가 보낸 말 (12건까지, 건당 400자. 더 길면 처음 8건과 마지막 4건)
  - Claude의 마지막 답변 (2,000자)
  - 그 세션이 쓰거나 고친 기록 문서와 파일 (그래프에서 세션과 문서를 잇는 선이 된다)
예약 작업이 연 세션은 뽑지 않는다(매번 같은 내용이라 중복만 쌓인다).
결과는 <DIR>/projects/<프로젝트>/sessions/<날짜>-s-<세션 id 앞 8자>.md. 내용이 같으면 다시 쓰지 않는다.
"""
import json
import os
import re
import time
from collections import Counter
from fnmatch import fnmatch
from pathlib import Path

import server as s

ROOT = Path(os.environ.get("CLAUDE_PROJECTS_DIR", "~/.claude/projects")).expanduser()
MAX_ASKS, ASK_CHARS, ANSWER_CHARS, MAX_FILES = 12, 400, 2000, 20

# 비밀값으로 보이는 것은 문서에 넣기 전에 가린다
REDACT = [
    (re.compile(r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|authorization|private[_-]?key)(\"?\s*[:=]\s*)\S+"), r"\1\2[가림]"),
    (re.compile(r"(?i)bearer\s+[\w.\-]{16,}"), "Bearer [가림]"),
    (re.compile(r"\b(glpat-[\w\-]{10,}|gh[pous]_\w{20,}|sk-[\w\-]{16,}|AKIA[0-9A-Z]{16}|xox[baprs]-[\w\-]{10,})"), "[가림]"),
    (re.compile(r"\b[A-Za-z0-9+=_\-]{40,}\b"), "[가림]"),  # 긴 무작위 문자열
]
NOISE = re.compile(
    r"<system-reminder>.*?</system-reminder>|<local-command-\w+>.*?</local-command-\w+>|<command-message>.*?</command-message>"
    r"|<command-args>.*?</command-args>|<task-notification>.*?</task-notification>|<bash-std\w+>.*?</bash-std\w+>",
    re.S,
)


def _clean(text: str) -> str:
    text = NOISE.sub("", text)
    text = re.sub(r"<command-name>(.*?)</command-name>", r"\1", text, flags=re.S)
    text = re.sub(r'<scheduled-task name="([^"]+)"[^>]*>.*', r"예약 작업 실행: \1", text, flags=re.S)
    text = re.sub(r"<bash-input>(.*?)</bash-input>", r"(터미널) \1", text, flags=re.S)
    text = re.sub(r"\[Image[^\]]*\]", "(이미지)", text)
    for pattern, to in REDACT:
        text = pattern.sub(to, text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _project(cwd: str, known: list[str]) -> str:
    parts = Path(cwd).parts
    for name in known:
        if name in parts:
            return name
    if "Dev" in parts:
        rest = parts[parts.index("Dev") + 1:]
        name = rest[1] if len(rest) > 1 else rest[0] if rest else "Dev"
    else:
        name = "scratch" if "scratch-workspaces" in parts else (parts[-1] if parts else "기타")
    return re.sub(r"[^\w.\-]", "-", name) or "기타"


def _tail(path: str) -> str | None:
    """기록 문서의 경로를 프로젝트 폴더 기준으로 바꾼다 (옛 work-logs 경로 포함). 기록이 아니면 None."""
    m = re.search(r"(?:/work-logs/|/work-memory/projects/[\w.\-]+/)(.+\.md)$", path)
    return m.group(1) if m else None


def _read(file: Path) -> dict | None:
    title, asks, answer, records, files = "", [], "", [], []
    cwds, branches, first, last = Counter(), Counter(), "", ""
    with file.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"type":"user"' not in line and '"type":"assistant"' not in line and '"customTitle"' not in line:
                continue
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if o.get("customTitle"):
                title = o["customTitle"]
            if o.get("type") not in ("user", "assistant") or o.get("isSidechain") or o.get("isMeta"):
                continue
            ts = o.get("timestamp", "")
            first, last = first or ts, ts or last
            if o.get("cwd"):
                cwds[o["cwd"]] += 1
            if o.get("gitBranch") and o["gitBranch"] != "HEAD":
                branches[o["gitBranch"]] += 1
            content = (o.get("message") or {}).get("content")
            blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
            for b in blocks:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "text" and b.get("text"):
                    text = _clean(b["text"])
                    if not text or text.startswith("[Request interrupted"):
                        continue
                    if o["type"] == "user":
                        asks.append(text)
                    else:
                        answer = text
                elif b.get("type") == "tool_use" and (b.get("name") or "").endswith("__append_record"):
                    tail = (b.get("input") or {}).get("path")
                    if tail and tail not in records:
                        records.append(tail)
                elif b.get("type") == "tool_use" and b.get("name") in ("Write", "Edit", "NotebookEdit"):
                    path = (b.get("input") or {}).get("file_path") or ""
                    tail = _tail(path)
                    if tail and tail not in records:
                        records.append(tail)
                    elif path and not tail and path not in files:
                        files.append(path)
    if not asks:
        return None
    return {"title": title, "asks": asks, "answer": answer, "records": records, "files": files, "first": first, "last": last,
            "cwd": cwds.most_common(1)[0][0] if cwds else "", "branch": branches.most_common(1)[0][0] if branches else ""}


def _label(project: str, branch: str, records: list[str]) -> str:
    """브랜치 이름이나 고친 기록의 폴더가 분류 규칙에 맞으면 '대분류/소분류'. 안 맞으면 빈 문자열(그래프가 내용으로 추정한다)."""
    import graph

    names = [branch.removeprefix("feature/")] if branch else []
    names += [r.split("/")[1] for r in records if r.startswith("feature/") and r.count("/") >= 2]
    for name in names:
        for pattern, (major, minor) in graph._rules(project):
            if fnmatch(name, pattern):
                return f"{major}/{minor}" if minor else major
    return ""


def _local(ts: str) -> tuple[str, float]:
    """ISO 시각(UTC) -> ('YYYY-MM-DD HH:MM' 이 컴퓨터 시각, epoch). 못 읽으면 지금."""
    try:
        import calendar

        epoch = calendar.timegm(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        epoch = time.time()
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(epoch)), epoch


def _document(sid: str, file: Path, d: dict, project: str) -> str:
    start, _ = _local(d["first"])
    end, _ = _local(d["last"])
    first_line = d["asks"][0].splitlines()[0]
    title = (d["title"] or first_line)[:70]
    label = _label(project, d["branch"], d["records"])
    cut = lambda t, n: t if len(t) <= n else t[:n].rstrip() + "…"  # noqa: E731
    out = [f"# {title}"]
    if label:
        out.append(f"분류: {label}")
    out += ["", f"- 세션: {sid}", f"- 기간: {start} ~ {end}", f"- 폴더: {d['cwd'] or '(알 수 없음)'}"]
    if d["branch"]:
        out.append(f"- 브랜치: {d['branch']}")
    out += ["", "## 요청", ""]
    asks, total = list(enumerate(d["asks"], 1)), len(d["asks"])
    if total > MAX_ASKS:  # 긴 세션은 처음 8건과 마지막 4건: 시작한 이유와 마지막에 가던 방향이 둘 다 남는다
        asks = asks[:MAX_ASKS - 4] + [(0, f"(가운데 {total - MAX_ASKS}건 생략)")] + asks[-4:]
    out += [(f"{i}. " if i else "\n") + cut(a, ASK_CHARS).replace("\n", "\n   ") + ("" if i else "\n") for i, a in asks]
    if d["answer"]:
        out += ["", "## 마지막 답변", "", cut(d["answer"], ANSWER_CHARS)]
    if d["records"]:
        out += ["", "## 이 세션이 고친 기록", ""] + [f"- {r}" for r in d["records"][:MAX_FILES]]
    if d["files"]:
        out += ["", "## 이 세션이 고친 파일", ""] + [f"- `{p}`" for p in d["files"][:MAX_FILES]]
        if len(d["files"]) > MAX_FILES:
            out.append(f"- 그 밖에 {len(d['files']) - MAX_FILES}개")
    out += ["", f"세션 기록에서 자동으로 뽑은 문서다. 원본: `{file}`", ""]
    return "\n".join(out)


def build(limit: int = 0, progress=None) -> dict:
    known = s.list_projects()
    files = sorted(ROOT.glob("*/*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    if limit:
        files = files[:limit]
    stats = Counter()
    for n, file in enumerate(files, 1):
        if progress:
            progress(n, len(files))
        d = _read(file)
        if not d:
            stats["요청이 없어 건너뜀"] += 1
            continue
        if d["asks"][0].startswith("예약 작업 실행:"):  # 매번 같은 일을 하는 세션이라 지도에 같은 문서만 쌓인다
            stats["예약 작업 세션이라 건너뜀"] += 1
            continue
        project = _project(d["cwd"], known)
        day, _ = _local(d["first"])
        _, end = _local(d["last"])
        out = s._project_dir(project) / "sessions" / f"{day[:10]}-s-{file.stem[:8]}.md"
        for other in s.DIR.glob(f"projects/*/sessions/*-s-{file.stem[:8]}.md"):  # 작업 폴더가 바뀌어 다른 프로젝트에 남은 옛 문서
            if other != out:
                other.unlink()
                stats["옮겨져서 지움"] += 1
        text = _document(file.stem, file, d, project)
        if out.exists() and out.read_text(encoding="utf-8") == text:
            stats["그대로"] += 1
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        os.utime(out, (end, end))  # 문서의 수정 시각을 세션이 끝난 때로 맞춘다
        stats["씀"] += 1
        stats[f"프로젝트:{project}"] += 1
    return dict(stats)
