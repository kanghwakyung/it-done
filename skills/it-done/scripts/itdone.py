#!/usr/bin/env python3
"""잇던(it-done): 프로젝트 폴더의 STATUS.md를 읽고 쓰는 스크립트.

Claude Code와 Codex의 it-done 스킬이 모두 이 스크립트를 부르므로,
두 도구에서 같은 카드와 같은 파일 갱신 결과가 나온다.

사용법:
  itdone.py show [--task 작업]           작업 카드 보기
  itdone.py memo 내용 [--task 작업] [--tool 도구]   빠른 메모 (작업 없으면 메모함, 시각·도구 함께 기록)
  itdone.py memos [--new]                 메모함 목록 (--new: 아직 묻지 않은 메모만)
  itdone.py move 메모 작업                메모함 항목을 작업으로 옮기기
  itdone.py keep 메모 [메모 ...]          메모를 그대로 두기로 표시 (다시 묻지 않음)
  itdone.py done 항목 [--task 작업] [--output 경로] [--tool 도구]   완료 표시 + 작업 기록 한 줄
  itdone.py reopen 항목 [--task 작업]     완료 취소
  itdone.py task 이름 [--due YYYY-MM-DD]  새 작업 추가
  itdone.py log 내용 [--tool 도구] [--task 작업]      작업 기록 한 줄
  itdone.py init [--title 제목]           현재 폴더에 STATUS.md 만들기
  itdone.py statusline                    Claude Code 상태 줄용 한 줄 (stdin JSON)
  itdone.py dashboard [--open]            .itdone/dashboard.html 만들기 (--open: 브라우저로 열기)
  itdone.py widget                        .itdone/widget.html을 Edge 앱 창(380x580)으로 화면 오른쪽 아래에 띄우기
STATUS.md를 고치는 명령(memo, move, keep, done, reopen, task, log, init)과 show는 대시보드와 위젯도 다시 만든다.
공통 옵션: --file 경로 (STATUS.md 직접 지정)
"""
import argparse
import datetime
import html
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

STATUS_NAME = "STATUS.md"
MEMO_SECTION = "메모함"
LOG_SECTION = "작업 기록"
RESERVED = {MEMO_SECTION, LOG_SECTION}
MAX_NEXT = 4
# 카드 한 줄의 최대 화면 폭(칸). 한글은 2칸. 이보다 길면 줄을 바꿔 터미널에서 잘리지 않게 한다.
MAX_WIDTH = 64

H1_RE = re.compile(r"^# (.+?)\s*$")
H2_RE = re.compile(r"^## (.+?)\s*$")
ITEM_RE = re.compile(r"^- \[( |x|X)\] (.*)$")
DONE_RE = re.compile(r"\s*\(완료 (\d{2}-\d{2})\)\s*$")
KEEP_RE = re.compile(r"\s*\(그대로 (\d{2}-\d{2})\)\s*$")  # 메모함: 이미 물어봤고 그대로 두기로 한 메모
# 메모함: 메모를 넣은 시각과 도구. 예) "(추가 12-07 11:45 claude-code)". 예전 메모에는 없을 수 있다.
ADDED_RE = re.compile(r"\s*\(추가 (\d{2}-\d{2} \d{2}:\d{2})(?: ([\w.-]+))?\)\s*$")
OUT_RE = re.compile(r"\s*→\s*(.+)$")
DUE_RE = re.compile(r"^기한:\s*(\S+)")
LOG_RE = re.compile(r"^- (\d{2}-\d{2} \d{2}:\d{2}) \[(.+?)\] (.+?): (.*)$")


class ItDoneError(Exception):
    pass


# ---------------------------------------------------------------- 파싱

class Item:
    def __init__(self, line, checked, raw):
        self.line = line  # 0부터 시작하는 줄 번호
        self.checked = checked
        rest = raw
        m = DONE_RE.search(rest)
        self.done_date = m.group(1) if m else None
        if m:
            rest = rest[: m.start()]
        m = KEEP_RE.search(rest)
        self.kept = m.group(1) if m else None
        if m:
            rest = rest[: m.start()]
        m = ADDED_RE.search(rest)
        self.added = m.group(1) if m else None
        self.added_tool = m.group(2) if m else None
        if m:
            rest = rest[: m.start()]
        m = OUT_RE.search(rest)
        self.output = m.group(1).strip() if m else None
        if m:
            rest = rest[: m.start()]
        self.text = rest.strip()


class Section:
    def __init__(self, name, line):
        self.name = name
        self.line = line
        self.end = None
        self.due = None
        self.items = []
        self.logs = []  # 작업 기록 섹션에서만 사용: (줄 번호, 원문)

    @property
    def done(self):
        return [i for i in self.items if i.checked]

    @property
    def todo(self):
        return [i for i in self.items if not i.checked]


class Status:
    def __init__(self, lines):
        self.lines = lines
        self.title = None
        self.sections = []
        in_comment = False
        cur = None
        for idx, line in enumerate(lines):
            s = line.strip()
            if in_comment:
                if "-->" in s:
                    in_comment = False
                continue
            if s.startswith("<!--"):
                if "-->" not in s:
                    in_comment = True
                continue
            m = H1_RE.match(line)
            if m and self.title is None and cur is None:
                self.title = m.group(1)
                continue
            m = H2_RE.match(line)
            if m:
                if cur:
                    cur.end = idx
                cur = Section(m.group(1), idx)
                self.sections.append(cur)
                continue
            if cur is None:
                continue
            m = DUE_RE.match(s)
            if m and cur.due is None:
                cur.due = m.group(1)
                continue
            m = ITEM_RE.match(line)
            if m and cur.name != LOG_SECTION:
                cur.items.append(Item(idx, m.group(1) != " ", m.group(2)))
                continue
            if cur.name == LOG_SECTION and s.startswith("- "):
                cur.logs.append((idx, s))
        if cur:
            cur.end = len(lines)

    @property
    def tasks(self):
        return [s for s in self.sections if s.name not in RESERVED]

    def section(self, name):
        for s in self.sections:
            if s.name == name:
                return s
        return None

    def find_task(self, name):
        tasks = self.tasks
        for t in tasks:
            if t.name == name:
                return t
        hits = [t for t in tasks if name in t.name]
        if len(hits) == 1:
            return hits[0]
        if not hits:
            names = ", ".join(t.name for t in tasks) or "(없음)"
            raise ItDoneError(f"작업 '{name}'을(를) 찾지 못했습니다. 있는 작업: {names}")
        raise ItDoneError(
            f"작업 '{name}'에 맞는 작업이 여러 개입니다: " + ", ".join(t.name for t in hits)
        )

    def find_item(self, text, task=None, checked=False):
        pool = []
        for t in [task] if task else self.tasks:
            pool += [(t, i) for i in t.items if i.checked == checked]
        exact = [p for p in pool if p[1].text == text]
        if len(exact) == 1:
            return exact[0]
        hits = exact or [p for p in pool if text in p[1].text]
        if len(hits) == 1:
            return hits[0]
        state = "완료된" if checked else "미완료"
        if not hits:
            raise ItDoneError(f"{state} 항목 중 '{text}'을(를) 찾지 못했습니다.")
        listing = "\n".join(f"  - [{t.name}] {i.text}" for t, i in hits)
        raise ItDoneError(f"'{text}'에 맞는 {state} 항목이 여러 개입니다. 더 정확히 적어 주세요:\n{listing}")

    def last_logged_task(self):
        log = self.section(LOG_SECTION)
        if not log:
            return None
        names = {t.name for t in self.tasks}
        for _, s in reversed(log.logs):
            m = LOG_RE.match(s)
            if m and m.group(3) in names:
                return m.group(3)
        return None


# ---------------------------------------------------------------- 파일 입출력

def find_status(start):
    """start에서 위로 올라가며 STATUS.md를 찾는다. git 저장소 루트에서 멈춘다."""
    p = Path(start).resolve()
    for d in [p, *p.parents]:
        f = d / STATUS_NAME
        if f.is_file():
            return f
        if (d / ".git").exists():
            return None
    return None


def resolve_file(args):
    if args.file:
        f = Path(args.file)
        if not f.is_file():
            raise ItDoneError(f"{f} 파일이 없습니다.")
        return f
    f = find_status(os.getcwd())
    if not f:
        raise ItDoneError(
            "이 폴더(또는 상위 폴더)에 STATUS.md가 없습니다. 'itdone.py init'으로 만들 수 있습니다."
        )
    return f


def read_lines(path):
    raw = Path(path).read_bytes().decode("utf-8-sig")
    nl = "\r\n" if "\r\n" in raw else "\n"
    return raw.splitlines(), nl


def write_lines(path, lines, nl):
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes((nl.join(lines) + nl).encode("utf-8"))
    for attempt in range(50):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # Windows: 다른 프로그램이 잠시 파일을 연 경우
            time.sleep(0.1)
    raise ItDoneError(f"{path}에 쓰지 못했습니다. 다른 프로그램이 파일을 열고 있는지 확인하세요.")


class FileLock:
    """여러 세션이 동시에 STATUS.md를 고치지 않도록 잠금 파일을 쓴다."""

    def __init__(self, path, timeout=10):
        self.lock = str(path) + ".lock"
        self.fd = None
        self.timeout = timeout

    def __enter__(self):
        deadline = time.time() + self.timeout
        while True:
            try:
                self.fd = os.open(self.lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                return self
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(self.lock) > 30:
                        os.remove(self.lock)  # 비정상 종료로 남은 잠금
                        continue
                except OSError:
                    pass
                if time.time() > deadline:
                    raise ItDoneError("STATUS.md를 다른 세션이 고치는 중입니다. 잠시 후 다시 시도하세요.")
                time.sleep(0.1)

    def __exit__(self, *exc):
        os.close(self.fd)
        try:
            os.remove(self.lock)
        except OSError:
            pass


def mutate(args, fn):
    """잠금을 잡고 파일을 읽어 fn(status)로 고친 뒤 저장한다. fn은 출력할 메시지를 돌려준다.
    저장한 뒤 대시보드 HTML도 다시 만든다(실패해도 STATUS.md 변경은 그대로 유지)."""
    path = resolve_file(args)
    with FileLock(path):
        lines, nl = read_lines(path)
        st = Status(lines)
        msg = fn(st)
        write_lines(path, st.lines, nl)
        refresh_dashboard(path)
    return msg


# ---------------------------------------------------------------- 편집 도우미

def insert_item(st, sec, text):
    lines = st.lines
    if sec.items:
        pos = sec.items[-1].line + 1
    else:
        pos = sec.end
        while pos - 1 > sec.line and lines[pos - 1].strip() == "":
            pos -= 1
        if lines[pos - 1].strip() != "":
            lines.insert(pos, "")
            pos += 1
    lines.insert(pos, f"- [ ] {text}")
    if pos + 1 < len(lines) and lines[pos + 1].startswith("## "):
        lines.insert(pos + 1, "")


def ensure_section(st, name):
    sec = st.section(name)
    if sec:
        return sec
    lines = st.lines
    if name == MEMO_SECTION and st.section(LOG_SECTION):
        pos = st.section(LOG_SECTION).line
        lines[pos:pos] = [f"## {name}", ""]
    else:
        while lines and lines[-1].strip() == "":
            lines.pop()
        lines += ["", f"## {name}"]
    st.__init__(lines)
    return st.section(name)


def today_md():
    return datetime.date.today().strftime("%m-%d")


def fmt_due(due):
    m = re.match(r"\d{4}-(\d{2})-(\d{2})$", due or "")
    return f"{int(m.group(1))}/{int(m.group(2))}" if m else due


def last_done(task):
    done = task.done
    if not done:
        return None
    # 완료 날짜가 가장 늦은 항목, 같으면 파일에서 뒤쪽
    return max(enumerate(done), key=lambda p: (p[1].done_date or "", p[0]))[1]


def progress(task):
    return f"{len(task.done)}/{len(task.items)}"


# 출력에는 ■ — · → 같은 폭이 애매한 기호를 쓰지 않는다. 한국어 환경의 터미널은 이런 기호를
# 2칸으로 그리는데 화면을 그리는 프로그램은 1칸으로 세어, 줄이 어긋나거나 잘려 보인다.
# STATUS.md 안의 "→"(산출물 표시)는 그대로 두고, 화면에 보여 줄 때만 바꾼다.
SAFE = str.maketrans({"→": "->", "—": "-", "–": "-", "·": "|", "■": "#", "…": "..."})


def safe(s):
    return s.translate(SAFE)


def width(s):
    return sum(2 if unicodedata.east_asian_width(c) in "WFA" else 1 for c in s)


def wrap(line, limit=MAX_WIDTH):
    """화면 폭 기준으로 줄을 나눈다. 이어지는 줄은 원래 들여쓰기 + 2칸."""
    line = safe(line)
    if width(line) <= limit:
        return [line]
    lead = " " * (len(line) - len(line.lstrip()))
    indent = lead + "  "
    out, cur = [], lead
    for word in line.split():
        cand = cur + word if cur.strip() == "" else f"{cur} {word}"
        if cur.strip() and width(cand) > limit:
            out.append(cur)
            cur = indent + word
        else:
            cur = cand
    out.append(cur)
    return out


# ---------------------------------------------------------------- 명령

def cmd_show(args):
    path = resolve_file(args)
    lines, _ = read_lines(path)
    st = Status(lines)
    tasks = [st.find_task(args.task)] if args.task else st.tasks
    title = re.sub(r"^잇던 STATUS\s*[—-]\s*", "", st.title or path.parent.name)
    try:
        shown = os.path.relpath(path)
        if shown.startswith(".."):
            shown = str(path)
    except ValueError:  # Windows: 다른 드라이브
        shown = str(path)
    # 카드는 짧게: 출력이 터미널 높이를 넘으면 Claude Code 화면에서 중간 줄이 빠져 보일 수 있다.
    # 작업 하나 = 제목 1줄 + 마지막 완료 1줄 + 다음 할 일(최대 4줄). 원본 위치는 머리글의 파일 이름으로 대신한다.
    out = [f"잇던 | {title} ({shown})", ""]
    if not tasks:
        out.append("작업이 없습니다. 'itdone.py task 이름'으로 추가하세요.")
    for t in tasks:
        head = f"[{t.name}] {progress(t)} 완료"
        if t.due:
            head += f", 기한 {fmt_due(t.due)}"
        out.append(head)
        ld = last_done(t)
        if ld:
            s = f"  마지막 완료: {ld.text}"
            if ld.output:
                s += f" -> {ld.output}"
            if ld.done_date and width(safe(s + f" ({ld.done_date})")) <= MAX_WIDTH:
                s += f" ({ld.done_date})"
            out.append(s)
        if t.todo:
            shown_todo = t.todo[:MAX_NEXT]
            for n, i in enumerate(shown_todo, 1):
                out.append(("  다음: " if n == 1 else "        ") + f"{n}. {i.text}")
            if len(t.todo) > MAX_NEXT:
                out.append(f"        ... 외 {len(t.todo) - MAX_NEXT}개")
        elif t.items:
            out.append("  모두 완료")
        out.append("")
    if not args.task:
        memo = st.section(MEMO_SECTION)
        if memo and memo.todo:
            new = [i for i in memo.todo if not i.kept]
            s = f"메모함 {len(memo.todo)}개"
            if new:
                s += f" (새 메모 {len(new)}개)"
            out.append(s)
        log = st.section(LOG_SECTION)
        if log and log.logs:
            m = LOG_RE.match(log.logs[-1][1])
            s = f"최근 기록: {m.group(1)} [{m.group(2)}] {m.group(4)}" if m else f"최근 기록: {log.logs[-1][1][2:]}"
            out.append(clip(safe(s)))
    lines = []
    for line in out:
        lines += wrap(line)
    print("\n".join(lines).rstrip())
    # STATUS.md를 손으로 고친 경우에도 대시보드에 반영되도록 카드를 볼 때마다 다시 만든다.
    # 다른 세션이 STATUS.md를 고치는 중이면 그 세션이 저장 후 다시 만들므로 건너뛴다.
    try:
        with FileLock(path, timeout=1):
            refresh_dashboard(path)
    except ItDoneError:
        pass


def cmd_memos(args):
    """메모함 목록. 번호는 move/keep에 쓰는 번호와 같다."""
    path = resolve_file(args)
    st = Status(read_lines(path)[0])
    memo = st.section(MEMO_SECTION)
    items = list(enumerate(memo.todo, 1)) if memo else []
    if args.new:
        items = [(n, i) for n, i in items if not i.kept]
    if not items:
        print("새 메모가 없습니다." if args.new else "메모함이 비어 있습니다.")
        return
    out = []
    for n, i in items:
        out.append(f"{n}. {i.text}" + (f" (그대로 {i.kept})" if i.kept else ""))
    lines = []
    for line in out:
        lines += wrap(line)
    print("\n".join(lines))


def cmd_keep(args):
    """메모를 '그대로 두기'로 표시한다. 다음 /it-done부터 다시 묻지 않는다."""
    def fn(st):
        memo = st.section(MEMO_SECTION)
        if not memo or not memo.todo:
            raise ItDoneError("메모함이 비어 있습니다.")
        picked = [pick_memo(memo, key) for key in args.memo]
        done = []
        for item in picked:
            if not item.kept:
                st.lines[item.line] = st.lines[item.line].rstrip() + f" (그대로 {today_md()})"
            done.append(item.text)
        return "그대로 두었습니다: " + ", ".join(f"'{t}'" for t in done)

    print(mutate(args, fn))


def pick_memo(memo, key):
    if key.isdigit():
        n = int(key)
        if not 1 <= n <= len(memo.todo):
            raise ItDoneError(f"메모 번호는 1~{len(memo.todo)} 사이여야 합니다.")
        return memo.todo[n - 1]
    hits = [i for i in memo.todo if key in i.text]
    if len(hits) != 1:
        raise ItDoneError(f"메모함에서 '{key}'에 맞는 항목이 {len(hits)}개입니다. 번호로 지정하세요.")
    return hits[0]


def clip(s, limit=MAX_WIDTH):
    """한 줄로 보여 줄 문장을 화면 폭에 맞춰 자른다(끝에 ...)."""
    if width(s) <= limit:
        return s
    while width(s) > limit - 3:
        s = s[:-1]
    return s.rstrip() + "..."


def cmd_memo(args):
    text = args.text.strip()
    if not text:
        raise ItDoneError("메모 내용이 비어 있습니다.")

    def fn(st):
        if args.task:
            t = st.find_task(args.task)
            insert_item(st, t, text)
            return f"'{t.name}'에 추가했습니다: {text}"
        sec = ensure_section(st, MEMO_SECTION)
        stamp = datetime.datetime.now().strftime("%m-%d %H:%M")
        insert_item(st, sec, f"{text} (추가 {stamp} {detect_tool(args.tool)})")
        st.__init__(st.lines)
        return f"메모함에 추가했습니다: {text} (메모함 {len(st.section(MEMO_SECTION).todo)}개)"

    print(mutate(args, fn))


def cmd_move(args):
    def fn(st):
        memo = st.section(MEMO_SECTION)
        if not memo or not memo.todo:
            raise ItDoneError("메모함이 비어 있습니다.")
        item = pick_memo(memo, args.memo)
        target = st.find_task(args.task).name
        del st.lines[item.line]
        st.__init__(st.lines)
        insert_item(st, st.find_task(target), item.text)
        return f"메모 '{item.text}'을(를) '{target}'(으)로 옮겼습니다."

    print(mutate(args, fn))


def detect_tool(explicit=None):
    """작업 기록에 붙일 도구 이름. 스킬이 --tool로 넘긴 값을 우선하고, 없으면 환경 변수로 추측한다."""
    if explicit:
        return explicit
    if os.environ.get("CLAUDECODE"):  # Claude Code가 명령 실행 때 넣어 줌 (확인됨)
        return "claude-code"
    if os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_TOOL_CALL_ID"):  # Codex (추정)
        return "codex"
    return "unknown"


def append_log(st, tool, task, text):
    """작업 기록 섹션 끝에 한 줄을 붙이고 그 줄을 돌려준다."""
    sec = ensure_section(st, LOG_SECTION)
    stamp = datetime.datetime.now().strftime("%m-%d %H:%M")
    line = f"- {stamp} [{tool}] {task}: {text}"
    pos = sec.logs[-1][0] + 1 if sec.logs else sec.end
    if not sec.logs:
        while pos - 1 > sec.line and st.lines[pos - 1].strip() == "":
            pos -= 1
        st.lines.insert(pos, "")
        pos += 1
    st.lines.insert(pos, line)
    st.__init__(st.lines)
    return line[2:]


def cmd_done(args):
    def fn(st):
        task = st.find_task(args.task) if args.task else None
        t, item = st.find_item(args.item, task, checked=False)
        new = f"- [x] {item.text}"
        if args.output:
            new += f" → {args.output}"
        new += f" (완료 {today_md()})"
        st.lines[item.line] = new
        st.__init__(st.lines)
        # 완료할 때마다 작업 기록에도 한 줄 (두 도구가 같은 형식으로 남기도록 스크립트에서 처리)
        text = f"{item.text} 완료" + (f" ({args.output})" if args.output else "")
        logged = append_log(st, detect_tool(args.tool), t.name, text)
        t = st.find_task(t.name)
        msg = f"완료로 표시했습니다: [{t.name}] {item.text}\n{t.name} {progress(t)}"
        msg += f" | 다음: {t.todo[0].text}" if t.todo else " | 모두 완료"
        msg += f"\n기록: {logged}"
        return safe(msg)

    print(mutate(args, fn))


def cmd_reopen(args):
    def fn(st):
        task = st.find_task(args.task) if args.task else None
        t, item = st.find_item(args.item, task, checked=True)
        new = f"- [ ] {item.text}"
        if item.output:
            new += f" → {item.output}"
        st.lines[item.line] = new
        st.__init__(st.lines)
        t = st.find_task(t.name)
        return f"완료를 취소했습니다: [{t.name}] {item.text}\n{t.name} {progress(t)}"

    print(mutate(args, fn))


def cmd_task(args):
    name = args.name.strip()
    if not name or name in RESERVED:
        raise ItDoneError(f"작업 이름으로 '{name}'은(는) 쓸 수 없습니다.")

    def fn(st):
        if st.section(name):
            raise ItDoneError(f"'{name}' 작업이 이미 있습니다.")
        block = [f"## {name}"]
        if args.due:
            block.append(f"기한: {args.due}")
        block.append("")
        anchor = st.section(MEMO_SECTION) or st.section(LOG_SECTION)
        if anchor:
            st.lines[anchor.line:anchor.line] = block
        else:
            while st.lines and st.lines[-1].strip() == "":
                st.lines.pop()
            st.lines += [""] + block[:-1]
        return f"작업을 추가했습니다: {name}"

    print(mutate(args, fn))


def cmd_log(args):
    text = args.text.strip()
    if not text:
        raise ItDoneError("기록 내용이 비어 있습니다.")

    def fn(st):
        task = st.find_task(args.task).name if args.task else (st.last_logged_task() or "전체")
        return f"기록했습니다: {append_log(st, detect_tool(args.tool), task, text)}"

    print(mutate(args, fn))


def cmd_init(args):
    path = Path(args.file) if args.file else Path.cwd() / STATUS_NAME
    if path.exists():
        raise ItDoneError(f"{path}이(가) 이미 있습니다.")
    title = args.title or path.parent.resolve().name
    lines = [
        f"# 잇던 STATUS — {title}",
        "",
        "<!-- 이 파일은 잇던(it-done)이 읽고 씁니다. 손으로 고쳐도 됩니다.",
        "     작업 = \"## \" 제목 하나. 체크리스트 = \"- [ ]\" / \"- [x]\".",
        "     완료 항목 뒤 \"(완료 MM-DD)\"는 완료한 날짜, \"→ 경로\"는 그 항목의 산출물. -->",
        "",
        f"## {MEMO_SECTION}",
        "",
        f"## {LOG_SECTION}",
    ]
    write_lines(path, lines, "\n")
    refresh_dashboard(path)
    print(f"만들었습니다: {path}")


def cmd_statusline(args):
    """Claude Code 상태 줄. 어떤 오류가 나도 상태 줄을 깨지 않도록 조용히 끝낸다."""
    try:
        start = os.getcwd()
        data = sys.stdin.buffer.read().decode("utf-8", "replace") if not sys.stdin.isatty() else ""
        if data.strip():
            info = json.loads(data)
            start = (info.get("workspace") or {}).get("current_dir") or info.get("cwd") or start
        # 상태 줄은 현재 폴더의 STATUS.md만 본다(상위 폴더로 올라가지 않음). 없으면 아무것도 출력하지 않는다.
        path = Path(args.file) if args.file else Path(start) / STATUS_NAME
        if not path.is_file():
            return
        st = Status(read_lines(path)[0])
        tasks = st.tasks
        if not tasks:
            return
        focus = None
        name = st.last_logged_task()
        if name:
            focus = next((t for t in tasks if t.name == name and t.todo), None)
        focus = focus or next((t for t in tasks if t.todo), tasks[0])
        s = f"잇던 | {focus.name} {progress(focus)}"
        s += f" | 다음: {focus.todo[0].text}" if focus.todo else " | 모두 완료"
        memo = st.section(MEMO_SECTION)
        if memo and memo.todo:
            s += f" | 메모 {len(memo.todo)}"
        print(safe(s))
    except Exception:
        return


# ---------------------------------------------------------------- HTML 대시보드

DASH_DIR = ".itdone"
DASH_NAME = "dashboard.html"
REFRESH_SEC = 3
RECENT_LOGS = 3


def dashboard_path(status_path):
    return Path(status_path).parent / DASH_DIR / DASH_NAME


def due_badge(due):
    """기한까지 남은 날: D-3, D-day, 2일 지남. 날짜 형식이 아니면 빈 문자열."""
    try:
        d = datetime.date.fromisoformat(due)
    except (TypeError, ValueError):
        return "", ""
    left = (d - datetime.date.today()).days
    if left > 0:
        return f"D-{left}", "soon" if left <= 3 else ""
    if left == 0:
        return "D-day", "soon"
    return f"{-left}일 지남", "late"


def due_html(due):
    """기한 배지 HTML: D-day 배지 + 날짜. 3일 이내 주황, 지나면 빨강."""
    if not due:
        return ""
    e = html.escape
    badge, cls = due_badge(due)
    if not badge:
        return f'<span class="badge">기한 {e(fmt_due(due))}</span>'
    return (f'<span class="badge {cls}">{e(badge)}</span>'
            f'<span class="date">{e(fmt_due(due))}</span>')


def tool_class(tool):
    return "cc" if tool == "claude-code" else "cx" if tool == "codex" else "other"


def tool_tag(tool):
    return f'<span class="tag {tool_class(tool)}">{html.escape(tool)}</span>'


def stamp_time(stamp):
    """'MM-DD HH:MM'을 datetime으로. 올해 기준이고, 지금보다 뒤의 달이면 작년으로 본다."""
    m = re.match(r"(\d{2})-\d{2} \d{2}:\d{2}$", stamp or "")
    if not m:
        return None
    now = datetime.datetime.now()
    year = now.year - 1 if int(m.group(1)) > now.month else now.year
    try:
        return datetime.datetime.strptime(f"{year}-{stamp}", "%Y-%m-%d %H:%M")
    except ValueError:
        return None


def focus_task(tasks):
    """'지금 할 일'로 보여 줄 작업: 미완료 항목이 있는 작업 중 기한이 가장 가까운 것.
    기한이 없거나 날짜 형식이 아니면 뒤로, 같으면 파일 순서."""
    cand = []
    for n, t in enumerate(tasks):
        if not t.todo:
            continue
        try:
            d = datetime.date.fromisoformat(t.due)
            cand.append(((0, d.toordinal(), n), t))
        except (TypeError, ValueError):
            cand.append(((1, 0, n), t))
    return min(cand, key=lambda p: p[0])[1] if cand else None


def ring_html(done, total, sig):
    r, c = 20, 125.66  # 둘레 2*pi*20
    val = c * done / total if total else 0
    return (f'<div class="ring" data-sig="{html.escape(sig)}" role="img" aria-label="{done}/{total} 완료">'
            f'<svg viewBox="0 0 48 48" aria-hidden="true">'
            f'<circle class="track" cx="24" cy="24" r="{r}"/>'
            f'<circle class="val" cx="24" cy="24" r="{r}" stroke-dasharray="{val:.2f} {c}" transform="rotate(-90 24 24)"/>'
            f'</svg><span>{done}<small>/{total}</small></span></div>')


# 대시보드와 위젯이 함께 쓰는 스타일 (네오 브루탈리즘)
DASH_CSS = """\
  /* 네오 브루탈리즘: 형광 노랑 배경, 흰 카드, 굵은 검정 테두리, 흐림 없는 그림자 */
  :root {
    color-scheme: light;
    --bg: #F9DF00; --card: #ffffff; --ink: #000000; --text: #000000; --sub: #2b2b2b; --muted: #4d4d4d;
    --on-bg: #000000; --mint: #52D6C8; --pink: #FF2BD6; --track: #ffffff;
    --soon: #FF9A3C; --late: #FF4D4D; --neutral: #ffffff;
    --cc: #FF9A3C; --cx: #7FA8FF; --other: #d9d9d9; --code: #f1f1f1;
    --line: 3px; --radius: 12px; --shadow: 5px 5px 0 var(--ink); --shadow-sm: 3px 3px 0 var(--ink);
  }
  @media (prefers-color-scheme: dark) {
    :root {
      color-scheme: dark;
      --bg: #000000; --card: #262626; --ink: #ffffff; --text: #ffffff; --sub: #e6e6e6; --muted: #bdbdbd;
      --on-bg: #ffffff; --track: #3a3a3a; --neutral: #3a3a3a; --other: #8c8c8c; --code: #383838;
    }
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; background: var(--bg); color: var(--text);
    font-family: "Pretendard", "Pretendard Variable", "Malgun Gothic", "맑은 고딕", "Apple SD Gothic Neo", system-ui, sans-serif;
    font-size: 15px; line-height: 1.65; letter-spacing: -0.01em;
    word-break: keep-all; overflow-wrap: break-word;
  }
  main { max-width: 920px; margin: 0 auto; padding: 32px 28px 56px; }
  p { margin: 0; }

  /* 머리글 (노랑 배경 위: 검정 글씨) */
  .top { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px 16px; margin-bottom: 26px; }
  h1 { font-size: 26px; font-weight: 800; margin: 0; color: var(--on-bg); letter-spacing: -0.03em; }
  h1 span { font-size: 18px; font-weight: 700; margin-left: 10px; }
  .stamp { font-size: 12.5px; font-weight: 700; color: var(--text); background: var(--card); border: 2.5px solid var(--ink);
           border-radius: var(--radius); padding: 3px 10px; box-shadow: var(--shadow-sm); font-variant-numeric: tabular-nums; }
  .sec { font-size: 19px; font-weight: 800; color: var(--on-bg); margin: 40px 0 16px; display: flex; flex-wrap: wrap;
         align-items: center; gap: 10px; letter-spacing: -0.02em; }
  .sec small { font-size: 13px; font-weight: 700; color: var(--text); background: var(--card); border: 2.5px solid var(--ink);
               border-radius: var(--radius); padding: 2px 10px; box-shadow: var(--shadow-sm); letter-spacing: 0; }

  /* 지금 할 일: 민트 */
  .now { background: var(--mint); color: #000; border: var(--line) solid var(--ink); border-radius: var(--radius);
         padding: 24px 28px; box-shadow: var(--shadow); }
  .now.calm { background: var(--card); color: var(--text); }
  .eyebrow { display: inline-block; font-size: 13px; font-weight: 800; background: #000; color: #fff;
             border-radius: 8px; padding: 3px 10px; margin-bottom: 12px; }
  .now-text { font-size: 32px; font-weight: 800; line-height: 1.3; letter-spacing: -0.03em; }
  .now-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 10px; margin-top: 14px; font-weight: 700; }
  .now-task { font-weight: 800; }
  .now .date { color: #000; }
  .now.calm .date { color: var(--sub); }

  /* 배지 */
  .badge { display: inline-block; font-size: 12.5px; font-weight: 800; line-height: 1; padding: 5px 10px;
           border: 2.5px solid var(--ink); border-radius: var(--radius); background: var(--neutral); color: var(--text);
           box-shadow: var(--shadow-sm); font-variant-numeric: tabular-nums; }
  .badge.soon { background: var(--soon); color: #000; }
  .badge.late { background: var(--late); color: #000; }
  .now .badge { border-color: #000; box-shadow: 3px 3px 0 #000; }
  .now .badge:not(.soon):not(.late) { background: #fff; color: #000; }
  .date { font-size: 13px; font-weight: 700; color: var(--sub); font-variant-numeric: tabular-nums; }

  /* 작업 카드 */
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(320px, 100%), 1fr)); gap: 22px; }
  .card { min-width: 0; background: var(--card); border: var(--line) solid var(--ink); border-radius: var(--radius);
          padding: 20px 22px 22px; box-shadow: var(--shadow); }
  .card.complete { opacity: .6; box-shadow: none; transform: translate(3px, 3px); }
  .card-head { display: flex; align-items: center; gap: 16px; margin-bottom: 16px; }
  .card-title { min-width: 0; }
  h3 { font-size: 19px; font-weight: 800; margin: 0 0 8px; line-height: 1.35; letter-spacing: -0.02em; }
  .meta { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; }

  /* 진행률 링: 바깥·안쪽 검정 테두리 + 민트 */
  .ring { position: relative; width: 70px; height: 70px; flex: none; border: var(--line) solid var(--ink);
          border-radius: 50%; background: var(--track); box-shadow: var(--shadow-sm); }
  .ring svg { width: 100%; height: 100%; display: block; }
  .ring circle { fill: none; stroke-width: 8; }
  .ring .track { stroke: var(--track); }
  .ring .val { stroke: var(--mint); stroke-linecap: butt; }
  .ring span { position: absolute; inset: 11px; display: flex; align-items: center; justify-content: center;
               border: var(--line) solid var(--ink); border-radius: 50%; background: var(--card);
               font-size: 14px; font-weight: 800; font-variant-numeric: tabular-nums; letter-spacing: 0; }
  .ring small { font-size: 11px; font-weight: 700; color: var(--sub); }

  .label { font-size: 12.5px; font-weight: 800; color: var(--sub); margin-bottom: 4px; }
  .last { padding: 12px 0 14px; border-top: 2.5px solid var(--ink); }
  .last code { display: inline-block; margin-top: 8px; }
  .next { padding-top: 12px; border-top: 2.5px solid var(--ink); }
  code { font-family: Consolas, "D2Coding", ui-monospace, monospace; font-size: 12.5px; font-weight: 700; background: var(--code);
         color: var(--text); border: 2px solid var(--ink); padding: 1px 7px; border-radius: 8px;
         overflow-wrap: anywhere; word-break: break-all; }
  ol { margin: 0; padding-left: 24px; }
  .next li { padding: 3px 6px; margin-left: -6px; border-radius: 8px; font-weight: 500; }
  .next li::marker { font-weight: 800; font-variant-numeric: tabular-nums; }
  .muted { color: var(--muted); }
  .more { margin: 4px 0 0 24px; font-size: 13px; font-weight: 700; }
  .alldone { display: inline-block; margin-top: 14px; font-weight: 800; background: var(--mint); color: #000;
             border: 2.5px solid var(--ink); border-radius: var(--radius); padding: 3px 12px; box-shadow: var(--shadow-sm); }

  /* 타임라인: 흰 패널 위 굵은 세로선 */
  .timeline { list-style: none; margin: 0; padding: 22px 22px 10px; position: relative; background: var(--card);
              border: var(--line) solid var(--ink); border-radius: var(--radius); box-shadow: var(--shadow); }
  .timeline::before { content: ""; position: absolute; left: 33px; top: 34px; bottom: 34px; width: 3px; background: var(--ink); }
  .ev { position: relative; padding: 4px 10px 14px 38px; margin: 0 -8px 4px; border-radius: 10px; }
  .ev::before { content: ""; position: absolute; left: 11px; top: 9px; width: 14px; height: 14px; border-radius: 50%;
                background: var(--other); border: var(--line) solid var(--ink); }
  .ev.cc::before { background: var(--cc); }
  .ev.cx::before { background: var(--cx); }
  .ev-head { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  .time { font-size: 13px; font-weight: 700; color: var(--sub); font-variant-numeric: tabular-nums; }
  .tag { font-size: 12px; font-weight: 800; line-height: 1; padding: 4px 10px; border: 2.5px solid var(--ink);
         border-radius: 999px; color: #000; box-shadow: 2px 2px 0 var(--ink); }
  .tag.cc { background: var(--cc); }
  .tag.cx { background: var(--cx); }
  .tag.other { background: var(--other); }
  .ev-body { margin-top: 5px; }
  .kind { font-size: 12.5px; font-weight: 800; color: var(--sub); margin-right: 8px; }
  .ev-task { font-weight: 800; margin-right: 2px; }
  .ev-task::after { content: ":"; }
  .new { display: inline-block; font-size: 11.5px; font-weight: 800; line-height: 1; padding: 4px 8px; margin-right: 8px;
         border: 2.5px solid var(--ink); border-radius: var(--radius); color: #000; background: var(--pink);
         box-shadow: 2px 2px 0 var(--ink); vertical-align: 1px; }

  /* 새로 고침 뒤 달라진 항목: 핑크로 3초 */
  .changed { animation: flash 3s ease-out; }
  @keyframes flash {
    0%, 40% { background-color: rgba(255, 43, 214, .28); outline: 3px solid var(--pink); outline-offset: 2px; }
    100% { background-color: rgba(255, 43, 214, 0); outline: 3px solid rgba(255, 43, 214, 0); outline-offset: 2px; }
  }
  .now.changed, .ring.changed { animation-name: flash-line; }
  @keyframes flash-line {
    0%, 40% { outline: 4px solid var(--pink); outline-offset: 4px; }
    100% { outline: 4px solid rgba(255, 43, 214, 0); outline-offset: 4px; }
  }
  @media (prefers-reduced-motion: reduce) { .changed { animation-timing-function: steps(1, end); } }

  @media (max-width: 560px) {
    main { padding: 22px 16px 40px; }
    .now { padding: 20px; }
    .now-text { font-size: 26px; }
  }
"""


# 직전에 본 상태(data-sig 목록)를 localStorage에 두고, 새로 생긴 항목만 잠깐 강조한다.
# localStorage를 쓸 수 없으면 아무것도 하지 않는다(강조만 생략).
HIGHLIGHT_JS = """\
/* 직전에 본 상태(data-sig 목록)를 localStorage에 두고, 새로 생긴 항목만 잠깐 강조한다.
   localStorage를 쓸 수 없으면 아무것도 하지 않는다(강조만 생략). */
(function () {
  try {
    var key = "itdone:" + location.pathname;
    var els = document.querySelectorAll("[data-sig]");
    var cur = [];
    for (var i = 0; i < els.length; i++) cur.push(els[i].getAttribute("data-sig"));
    var prev = localStorage.getItem(key);
    if (prev !== null) {
      var seen = {};
      JSON.parse(prev).forEach(function (s) { seen[s] = 1; });
      for (var j = 0; j < els.length; j++) {
        if (!seen[els[j].getAttribute("data-sig")]) els[j].classList.add("changed");
      }
    }
    localStorage.setItem(key, JSON.stringify(cur));
  } catch (err) {}
})();
"""


def now_section(st):
    """'지금 할 일' 영역: 기한이 가장 가까운 미완료 작업의 다음 할 일 하나."""
    e = html.escape
    ft = focus_task(st.tasks)
    if ft:
        nxt = ft.todo[0]
        return f"""
  <section class="now" data-sig="{e('now:' + ft.name + ':' + nxt.text)}">
    <p class="eyebrow">지금 할 일</p>
    <p class="now-text">{e(nxt.text)}</p>
    <p class="now-meta"><span class="now-task">{e(ft.name)}</span>{due_html(ft.due)}<span class="date">{len(ft.done)}/{len(ft.items)} 완료</span></p>
  </section>"""
    msg = "모든 작업을 마쳤습니다" if st.tasks else "작업이 없습니다"
    return f'\n  <section class="now calm"><p class="eyebrow">지금 할 일</p><p class="now-text">{msg}</p></section>'


def log_event(s):
    """작업 기록 한 줄 -> (시각, 도구, 본문 HTML)."""
    e = html.escape
    m = LOG_RE.match(s)
    if not m:
        return None, None, e(s[2:])
    when, tool, task, text = m.groups()
    return when, tool, f'<span class="kind">기록</span><span class="ev-task">{e(task)}</span> {e(text)}'


def event_li(when, tool, body, sig):
    """타임라인 한 줄. 도구별 색 점과 태그."""
    e = html.escape
    cls = tool_class(tool) if tool else "other"
    head = f'<span class="time">{e(when) if when else "시각 없음"}</span>'
    if tool:
        head += tool_tag(tool)
    return (f'<li class="ev {cls}" data-sig="{e(sig)}"><div class="ev-head">{head}</div>'
            f'<p class="ev-body">{body}</p></li>')


def render_dashboard(status_path):
    """STATUS.md를 읽어 대시보드 HTML 문자열을 만든다.
    data-sig: 새로 고침 뒤 직전과 달라진 부분을 찾아 잠깐 강조하는 데 쓰는 표식(페이지 안 스크립트가 localStorage와 비교)."""
    path = Path(status_path)
    st = Status(read_lines(path)[0])
    e = html.escape
    title = re.sub(r"^잇던 STATUS\s*[—-]\s*", "", st.title or path.parent.name)
    now = datetime.datetime.now().strftime("%m-%d %H:%M:%S")

    now_html = now_section(st)

    # ---- 작업 카드
    cards = []
    for t in st.tasks:
        total, done = len(t.items), len(t.done)
        complete = bool(total) and done == total
        ld = last_done(t)
        last = ""
        if ld:
            when = f'<span class="muted"> {e(ld.done_date)}</span>' if ld.done_date else ""
            out = f'<code>{e(ld.output)}</code>' if ld.output else ""
            last = (f'<div class="last" data-sig="{e("last:" + t.name + ":" + ld.text)}">'
                    f'<p class="label">마지막 완료</p><p>{e(ld.text)}{when}</p>{out}</div>')
        if t.todo:
            lis = "".join(f'<li data-sig="{e("todo:" + t.name + ":" + i.text)}">{e(i.text)}</li>'
                          for i in t.todo[:MAX_NEXT])
            more = f'<p class="muted more">외 {len(t.todo) - MAX_NEXT}개</p>' if len(t.todo) > MAX_NEXT else ""
            nxt_html = f'<div class="next"><p class="label">다음 할 일</p><ol>{lis}</ol>{more}</div>'
        elif total:
            nxt_html = '<p class="alldone">모두 완료</p>'
        else:
            nxt_html = '<p class="muted">항목 없음</p>'
        cards.append(f"""
    <article class="card{' complete' if complete else ''}">
      <div class="card-head">
        {ring_html(done, total, f'prog:{t.name}:{done}/{total}')}
        <div class="card-title"><h3>{e(t.name)}</h3><div class="meta">{due_html(t.due)}</div></div>
      </div>
      {last}
      {nxt_html}
    </article>""")
    if not cards:
        cards.append('<p class="muted">작업이 없습니다.</p>')

    # ---- 타임라인: 최근 기록 + 메모함 메모, 최신이 위. 시각이 없는 예전 메모는 맨 아래.
    events = []  # (정렬 키, html)
    log = st.section(LOG_SECTION)
    for order, (_, s) in enumerate(log.logs[-RECENT_LOGS:] if log else []):
        when, tool, body = log_event(s)
        events.append((stamp_time(when), 0, order, when, tool, body, "log:" + s))
    memo = st.section(MEMO_SECTION)
    memos = memo.todo if memo else []
    for n, i in enumerate(memos, 1):  # 번호는 memos/move/keep의 메모 번호와 같다
        badge = '<span class="new">새</span>' if not i.kept else ""
        body = f'<span class="kind">메모 {n}</span>{badge}{e(i.text)}'
        events.append((stamp_time(i.added), 1, n, i.added, i.added_tool, body,
                       f"memo:{i.text}:{i.added}:{i.kept}"))
    timed = sorted((ev for ev in events if ev[0]), key=lambda ev: (ev[0], ev[1], ev[2]), reverse=True)
    untimed = [ev for ev in events if not ev[0]]
    rows = []
    for _, _, _, when, tool, body, sig in timed + untimed:
        rows.append(event_li(when, tool, body, sig))
    new = sum(1 for i in memos if not i.kept)
    summary = f"메모함 {len(memos)}개" + (f" · 새 메모 {new}개" if new else "") if memos else "메모함 비어 있음"
    timeline = f'<ol class="timeline">{"".join(rows)}</ol>' if rows else '<p class="muted">기록이 없습니다.</p>'

    return f"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="{REFRESH_SEC}">
<title>잇던 대시보드 - {e(title)}</title>
<style>
{DASH_CSS}</style>
</head>
<body>
<main>
  <header class="top">
    <h1>잇던<span>{e(title)}</span></h1>
    <span class="stamp">{REFRESH_SEC}초마다 새로 고침 · {now}</span>
  </header>
{now_html}
  <h2 class="sec">작업</h2>
  <section class="grid">{''.join(cards)}
  </section>
  <h2 class="sec">타임라인 <small>{e(summary)}</small></h2>
  {timeline}
</main>
<script>
{HIGHLIGHT_JS}</script>
</body>
</html>
"""


# 위젯(380x580 작은 창)용 덧붙임 스타일. 대시보드 스타일 위에 크기만 줄인다.
WIDGET_CSS = """\
  body { font-size: 14px; line-height: 1.5; }
  main.widget { max-width: none; padding: 12px 14px 14px; }
  .widget .top { margin-bottom: 10px; flex-wrap: nowrap; gap: 8px; }
  .widget h1 { font-size: 18px; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .widget h1 span { font-size: 13px; margin-left: 6px; }
  .widget .stamp { flex: none; font-size: 11px; padding: 1px 7px; border-width: 2px; box-shadow: 2px 2px 0 var(--ink); }
  .widget .now { padding: 12px 14px 13px; box-shadow: 4px 4px 0 var(--ink); }
  .widget .eyebrow { font-size: 11.5px; margin-bottom: 6px; padding: 1px 8px; border-radius: 6px; }
  .widget .now-text { font-size: 20px; line-height: 1.3; }
  .widget .now-meta { margin-top: 8px; gap: 6px 8px; font-size: 12.5px; }
  .widget .now-meta .badge { padding: 3px 8px; font-size: 11.5px; box-shadow: 2px 2px 0 #000; }
  .widget .sec { font-size: 13px; margin: 12px 0 6px; }
  .minis { display: grid; grid-template-columns: repeat(auto-fill, minmax(100px, 1fr)); gap: 10px 8px; }
  .mini { display: flex; flex-direction: column; align-items: center; gap: 4px; text-align: center; min-width: 0; }
  .mini.complete { opacity: .6; }
  .mini .ring { width: 52px; height: 52px; box-shadow: 2px 2px 0 var(--ink); }
  .mini .ring span { inset: 8px; font-size: 11.5px; border-width: 2.5px; }
  .mini .ring small { font-size: 9.5px; }
  .mini-name { font-size: 12px; font-weight: 800; line-height: 1.3; max-width: 100%;
               white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .widget .timeline { padding: 10px 12px 2px; box-shadow: 4px 4px 0 var(--ink); }
  .widget .timeline::before { left: 22px; top: 18px; bottom: 18px; }
  .widget .ev { padding: 0 4px 8px 28px; margin: 0 -4px 2px; }
  .widget .ev::before { left: 4px; top: 5px; width: 12px; height: 12px; border-width: 2.5px; }
  .widget .ev-head { gap: 6px; }
  .widget .time { font-size: 12px; }
  .widget .tag { font-size: 11px; padding: 2px 8px; border-width: 2px; box-shadow: 1.5px 1.5px 0 var(--ink); }
  .widget .ev-body { margin-top: 2px; font-size: 13px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .widget .kind { display: none; }
  .memo-count { display: flex; align-items: center; gap: 6px; margin-top: 12px; font-weight: 800; color: var(--on-bg); }
  .memo-count .new { margin-right: 0; }
"""
WIDGET_NAME = "widget.html"
WIDGET_LOGS = 2
WIDGET_SIZE = (380, 580)


def render_widget(status_path):
    """대시보드 축소판: 지금 할 일, 작업별 진행률 링, 최근 기록 2줄, 새 메모 개수."""
    path = Path(status_path)
    st = Status(read_lines(path)[0])
    e = html.escape
    title = re.sub(r"^잇던 STATUS\s*[—-]\s*", "", st.title or path.parent.name)
    now = datetime.datetime.now().strftime("%H:%M:%S")

    minis = []
    for t in st.tasks:
        total, done = len(t.items), len(t.done)
        complete = bool(total) and done == total
        minis.append(f'<div class="mini{" complete" if complete else ""}" title="{e(t.name)}">'
                     f'{ring_html(done, total, f"prog:{t.name}:{done}/{total}")}'
                     f'<p class="mini-name">{e(t.name)}</p></div>')
    minis_html = (f'<section class="minis">{"".join(minis)}</section>' if minis
                  else '<p class="muted">작업이 없습니다.</p>')

    log = st.section(LOG_SECTION)
    rows = []
    for _, s in (log.logs[-WIDGET_LOGS:] if log else [])[::-1]:
        when, tool, body = log_event(s)
        rows.append(event_li(when, tool, body, "log:" + s))
    logs_html = f'<ol class="timeline">{"".join(rows)}</ol>' if rows else '<p class="muted">기록이 없습니다.</p>'

    memo = st.section(MEMO_SECTION)
    new = sum(1 for i in memo.todo if not i.kept) if memo else 0
    memo_html = (f'<p class="memo-count" data-sig="newmemo:{new}"><span class="new">새</span>메모 {new}개</p>' if new
                 else '<p class="memo-count"><span class="none">새 메모 없음</span></p>')

    return f"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="{REFRESH_SEC}">
<title>잇던 위젯 - {e(title)}</title>
<style>
{DASH_CSS}{WIDGET_CSS}</style>
</head>
<body>
<main class="widget">
  <header class="top"><h1>잇던<span>{e(title)}</span></h1><span class="stamp" title="{REFRESH_SEC}초마다 새로 고침">{now}</span></header>
{now_section(st)}
  <h2 class="sec">진행률</h2>
  {minis_html}
  <h2 class="sec">최근 기록</h2>
  {logs_html}
  {memo_html}
</main>
<script>
{HIGHLIGHT_JS}</script>
</body>
</html>
"""


def write_html(out, text):
    """임시 파일에 쓴 뒤 바꿔 넣는다(브라우저가 반쯤 쓴 파일을 읽지 않게)."""
    tmp = out.with_name(f"{out.name}.{os.getpid()}.tmp")
    tmp.write_bytes(text.encode("utf-8"))
    for _ in range(50):  # 브라우저가 새로 고침 중에 파일을 잡고 있을 수 있다
        try:
            os.replace(tmp, out)
            return
        except PermissionError:
            time.sleep(0.05)
    tmp.unlink(missing_ok=True)
    raise OSError(f"{out.name}을(를) 바꾸지 못했습니다")


def refresh_dashboard(status_path):
    """대시보드와 위젯 HTML을 다시 만든다. 실패해도 예외를 올리지 않고 경고만 남긴다."""
    try:
        out = dashboard_path(status_path)
        out.parent.mkdir(exist_ok=True)
        write_html(out, render_dashboard(status_path))
        write_html(out.with_name(WIDGET_NAME), render_widget(status_path))
        return out
    except Exception as ex:
        print(f"잇던: 대시보드를 다시 만들지 못했습니다 ({ex})", file=sys.stderr)
        return None


def cmd_dashboard(args):
    path = resolve_file(args)
    out = refresh_dashboard(path)
    if not out:
        raise ItDoneError("대시보드를 만들지 못했습니다.")
    print(f"대시보드: {out}")
    if args.open:
        try:
            if hasattr(os, "startfile"):
                os.startfile(str(out))  # Windows 기본 브라우저
            else:
                import webbrowser
                webbrowser.open(out.as_uri())
            print("기본 브라우저로 열었습니다.")
        except Exception as ex:
            raise ItDoneError(f"브라우저를 열지 못했습니다 ({ex}). 위 파일을 직접 여세요.")


def find_edge():
    """Microsoft Edge 실행 파일. 없으면 None."""
    import shutil
    cands = []
    for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            cands.append(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe")
    for c in cands:
        if c.is_file():
            return str(c)
    return shutil.which("msedge") or shutil.which("microsoft-edge")


def work_area():
    """작업 표시줄을 뺀 화면 영역 (left, top, right, bottom). 알 수 없으면 None.
    DPI 인식을 켜지 않으므로 Edge의 창 위치 단위(배율 적용된 좌표)와 같은 단위로 받는다."""
    try:
        import ctypes
        from ctypes import wintypes
        rect = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
            return rect.left, rect.top, rect.right, rect.bottom
    except Exception:
        pass
    return None


def cmd_widget(args):
    """위젯 창 띄우기: Edge 앱 모드로 380x580 창을 화면 오른쪽 아래에. Edge가 없으면 기본 브라우저."""
    import subprocess
    path = resolve_file(args)
    if not refresh_dashboard(path):
        raise ItDoneError("위젯을 만들지 못했습니다.")
    out = dashboard_path(path).with_name(WIDGET_NAME)
    print(f"위젯: {out}")
    edge = find_edge()
    if edge:
        w, h = WIDGET_SIZE
        cmd = [edge, f"--app={out.as_uri()}", f"--window-size={w},{h}",
               # 위젯 전용 프로필: 이미 열린 Edge 창과 섞이지 않고, 창 크기·위치 옵션이 그대로 적용된다
               "--user-data-dir=" + str(Path(os.environ.get("LOCALAPPDATA", Path.home())) / "itdone" / "edge-widget"),
               "--no-first-run", "--no-default-browser-check"]
        area = work_area()
        if area:
            margin = 16
            cmd.append(f"--window-position={area[2] - w - margin},{area[3] - h - margin}")
        try:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
            print("Edge 앱 창으로 띄웠습니다 (380x580, 화면 오른쪽 아래).")
            return
        except OSError as ex:
            print(f"잇던: Edge를 실행하지 못했습니다 ({ex}). 기본 브라우저로 엽니다.", file=sys.stderr)
    try:
        if hasattr(os, "startfile"):
            os.startfile(str(out))
        else:
            import webbrowser
            webbrowser.open(out.as_uri())
        print("Edge가 없어 기본 브라우저로 열었습니다.")
    except Exception as ex:
        raise ItDoneError(f"브라우저를 열지 못했습니다 ({ex}). 위 파일을 직접 여세요.")


# ---------------------------------------------------------------- 진입점

def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--file", help="STATUS.md 경로를 직접 지정")

    p = argparse.ArgumentParser(prog="itdone", description="잇던: STATUS.md 진행 상황 도구")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("show", parents=[common], help="작업 카드 보기")
    s.add_argument("--task")
    s.set_defaults(fn=cmd_show)

    s = sub.add_parser("memo", parents=[common], help="빠른 메모")
    s.add_argument("text")
    s.add_argument("--task")
    s.add_argument("--tool", help="메모함 메모에 붙일 도구 이름 (claude-code / codex). 없으면 환경으로 추측")
    s.set_defaults(fn=cmd_memo)

    s = sub.add_parser("move", parents=[common], help="메모함 항목을 작업으로 옮기기")
    s.add_argument("memo", help="메모 번호(1부터) 또는 메모 내용 일부")
    s.add_argument("task")
    s.set_defaults(fn=cmd_move)

    s = sub.add_parser("memos", parents=[common], help="메모함 목록")
    s.add_argument("--new", action="store_true", help="아직 묻지 않은 새 메모만")
    s.set_defaults(fn=cmd_memos)

    s = sub.add_parser("keep", parents=[common], help="메모를 그대로 두기로 표시")
    s.add_argument("memo", nargs="+", help="메모 번호(1부터) 또는 메모 내용 일부, 여러 개 가능")
    s.set_defaults(fn=cmd_keep)

    s = sub.add_parser("done", parents=[common], help="항목 완료 표시")
    s.add_argument("item")
    s.add_argument("--task")
    s.add_argument("--output", help="이 항목의 산출물 경로")
    s.add_argument("--tool", help="작업 기록에 붙일 도구 이름 (claude-code / codex). 없으면 환경으로 추측")
    s.set_defaults(fn=cmd_done)

    s = sub.add_parser("reopen", parents=[common], help="완료 취소")
    s.add_argument("item")
    s.add_argument("--task")
    s.set_defaults(fn=cmd_reopen)

    s = sub.add_parser("task", parents=[common], help="새 작업 추가")
    s.add_argument("name")
    s.add_argument("--due", help="YYYY-MM-DD")
    s.set_defaults(fn=cmd_task)

    s = sub.add_parser("log", parents=[common], help="작업 기록 한 줄")
    s.add_argument("text")
    s.add_argument("--tool", help="도구 이름 (claude-code / codex). 없으면 환경으로 추측")
    s.add_argument("--task")
    s.set_defaults(fn=cmd_log)

    s = sub.add_parser("init", parents=[common], help="STATUS.md 만들기")
    s.add_argument("--title")
    s.set_defaults(fn=cmd_init)

    s = sub.add_parser("dashboard", parents=[common], help="HTML 대시보드 만들기")
    s.add_argument("--open", action="store_true", help="기본 브라우저로 열기")
    s.set_defaults(fn=cmd_dashboard)

    s = sub.add_parser("widget", parents=[common], help="위젯 창 띄우기 (Edge 앱 모드)")
    s.set_defaults(fn=cmd_widget)

    s = sub.add_parser("statusline", parents=[common], help="Claude Code 상태 줄")
    s.set_defaults(fn=cmd_statusline)

    args = p.parse_args(argv)
    try:
        args.fn(args)
    except ItDoneError as e:
        print(f"잇던: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
