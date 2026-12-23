import argparse
import html
import json
import os
import re
import sys
import time
import webbrowser
from datetime import date, datetime, timedelta, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import httpx

from .api import Api, ApiError
from .session import (
    AuthError,
    SESSION_FILE,
    Session,
    get_session,
    import_from_browser,
    import_from_paste,
    jwt_exp,
    login_device_code,
    logout,
)

UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-")
WIB = timezone(timedelta(hours=7))
_NO_COLOR = False

try:
    __version__ = version("binusmaya-cli")
except PackageNotFoundError:
    __version__ = "0.1.0"


def _color_enabled() -> bool:
    return not _NO_COLOR and not os.environ.get("NO_COLOR") and sys.stdout.isatty()


def c(code: str, s: str) -> str:
    return f"\033[{code}m{s}\033[0m" if _color_enabled() else s


def now_wib() -> datetime:
    return datetime.now(WIB)


def dt(s: str) -> datetime:
    parsed = datetime.fromisoformat(re.sub(r"\.\d+", "", s))
    if parsed.tzinfo is not None:
        return parsed.astimezone(WIB)
    return parsed.replace(tzinfo=WIB)


def parse_day(s: str) -> date:
    s = s.lower()
    today = now_wib().date()
    if s in ("today", "now"):
        return today
    if s == "tomorrow":
        return today + timedelta(days=1)
    if s == "yesterday":
        return today - timedelta(days=1)
    days = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    if s[:3] in days:
        delta = (days.index(s[:3]) - today.weekday()) % 7
        return today + timedelta(days=delta)
    return date.fromisoformat(s)


def print_schedule(items: list[dict], start: date, end: date) -> None:
    items = [i for i in items if start <= dt(i["dateStart"]).date() <= end]
    items.sort(key=lambda i: i["dateStart"])
    if not items:
        print(c("2", "No classes."))
        return
    current = None
    for i in items:
        d0, d1 = dt(i["dateStart"]), dt(i["dateEnd"])
        if d0.date() != current:
            current = d0.date()
            print(c("1;36", current.strftime("%A %d %b %Y")))
        title = i.get("content") or i.get("title")
        meta = i.get("title") or ""
        where = i.get("location") or i.get("deliveryModeDesc") or ""
        mode = i.get("deliveryModeDesc") or i.get("scheduleType") or ""
        session = (i.get("customParam") or {}).get("sessionNumber")
        line = f"  {d0:%H:%M}-{d1:%H:%M}  {c('1', title)}  {c('2', meta)}"
        if session:
            line += c("2", f"  S{session}")
        print(line)
        detail = "  ".join(x for x in (where, mode) if x)
        if i.get("isCancelled"):
            detail = c("31", "CANCELLED ") + detail
        if detail:
            print(f"               {c('33', detail)}")


def task_subject(t: dict) -> str:
    subjects = [(r.get("contentSubject") or "").strip() for r in t.get("resourcesDate") or []]
    subjects = [s for s in subjects if s and not UUID.match(s)]
    return ", ".join(dict.fromkeys(subjects))


def task_end(t: dict) -> datetime | None:
    return dt(t["endDate"]) if t.get("endDate") else None


def task_kind(t: dict) -> str:
    return (t.get("resource") or {}).get("resourceType") or t.get("type") or ""


def print_tasks(items: list[dict]) -> None:
    if not items:
        print(c("2", "Nothing here."))
        return
    items.sort(key=lambda t: t.get("endDate") or "")
    now = now_wib()
    for t in items:
        res = t.get("resource") or {}
        course = res.get("courseTitleEn") or res.get("courseTitleId") or "?"
        end = task_end(t)
        kind = task_kind(t)
        due = end.strftime("%a %d %b %H:%M") if end else "-"
        tag = ""
        if end:
            left = end - now
            if left.total_seconds() < 0:
                tag = c("31", f"{(-left).days}d late" if -left >= timedelta(days=1) else "late")
            elif left < timedelta(days=1):
                tag = c("31", f"{int(left.total_seconds() // 3600)}h left")
            else:
                tag = c("33", f"{left.days}d left")
        sess = res.get("classSessionNumber")
        print(f"{c('1', course)}  {c('2', 'S' + sess) if sess else ''}  {c('35', kind)}")
        print(f"  {t.get('text', '')}" + (f": {task_subject(t)}" if task_subject(t) else ""))
        print(f"  {c('2', 'due')} {due}  {tag}")


def _session_summary(s: Session) -> dict:
    now = time.time()
    access_exp = jwt_exp(s.token)
    refresh_exp = jwt_exp(s.refresh_token)
    return {
        "name": s.name,
        "email": s.email,
        "personCode": s.person_code,
        "userId": s.user_id,
        "role": s.role_name,
        "academicCareer": s.academic_career,
        "institution": s.institution,
        "accessTokenHoursLeft": round(max(0.0, (access_exp - now) / 3600), 2),
        "refreshTokenDaysLeft": round(max(0.0, (refresh_exp - now) / 86400), 2),
    }


def _print_session(s: Session) -> None:
    hours = (jwt_exp(s.token) - time.time()) / 3600
    days = (jwt_exp(s.refresh_token) - time.time()) / 86400
    who = f"{s.name} <{s.email}>" if s.email else s.name
    print(f"Signed in as {c('1', who)} ({s.role_name}, {s.academic_career} {s.institution})")
    print(f"Access token valid {hours:.1f} h, refresh token valid {days:.1f} days")


def _ask(prompt: str) -> str:
    print(prompt, end="", file=sys.stderr, flush=True)
    return input()


def _choose_role_interactive(roles: list[dict]) -> dict:
    if not sys.stdin.isatty():
        return roles[0]
    print(c("1", "Multiple BinusMaya roles found:"), file=sys.stderr)
    for i, r in enumerate(roles, 1):
        desc = " - ".join(x for x in (r.get("academicCareerDesc"), r.get("institutionDesc")) if x)
        primary = c("32", " (primary)") if r.get("isPrimary") else ""
        print(f"  {i}. {r.get('name')} ({r.get('academicCareer')} {r.get('institution')})  {c('2', desc)}{primary}", file=sys.stderr)
    while True:
        choice = _ask(f"Choose role [1-{len(roles)}] (default 1): ").strip()
        if not choice:
            return roles[0]
        if choice.isdigit() and 1 <= int(choice) <= len(roles):
            return roles[int(choice) - 1]
        print("Enter a valid number.", file=sys.stderr)


def _read_pasted_line(prompt: str) -> str:
    # The persist:lms value is ~700 KB on one line, and a canonical-mode tty cuts a line at 4095 bytes.
    try:
        import termios
    except ImportError:
        return _ask(prompt)
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    new = termios.tcgetattr(fd)
    new[3] &= ~(termios.ICANON | termios.ECHO)
    new[6][termios.VMIN], new[6][termios.VTIME] = 1, 0
    print(prompt, end="", file=sys.stderr, flush=True)
    buf = bytearray()
    try:
        termios.tcsetattr(fd, termios.TCSANOW, new)
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            end = min((i for i in (chunk.find(b"\n"), chunk.find(b"\r"), chunk.find(b"\x04")) if i >= 0), default=-1)
            if end >= 0:
                buf += chunk[:end]
                break
            buf += chunk
    finally:
        termios.tcsetattr(fd, termios.TCSAFLUSH, old)
        print(file=sys.stderr)
    return buf.decode(errors="replace")


def cmd_login(args):
    if args.status:
        s = get_session()
    elif args.from_browser is not None:
        browser = None if args.from_browser == "auto" else args.from_browser
        s = import_from_browser(browser)
    elif args.paste:
        if sys.stdin.isatty():
            print("In your browser on lms.binus.ac.id, open DevTools Console and run:", file=sys.stderr)
            print("  copy(localStorage.getItem('persist:lms'))", file=sys.stderr)
            raw = _read_pasted_line("Paste persist:lms value here, then press Enter: ")
        else:
            raw = sys.stdin.read()
        s = import_from_paste(raw)
    else:
        def on_code(url: str, code: str, expires_in: int):
            print(f"Sign in with your BINUS Microsoft account ({expires_in // 60} min timeout):", file=sys.stderr)
            print(f"  1. Open:       {c('1;36', url)}", file=sys.stderr)
            print(f"  2. Enter code: {c('1;33', code)}", file=sys.stderr)
            if args.open:
                webbrowser.open(url)
            print(c("2", "Waiting for sign-in... (Ctrl+C to cancel)"), file=sys.stderr)

        s = login_device_code(
            on_code=on_code,
            role_filter=args.role,
            career_filter=args.career,
            choose_role=_choose_role_interactive if sys.stdin.isatty() else None,
        )
    if args.json:
        return _session_summary(s)
    _print_session(s)


def cmd_logout(args):
    had = logout()
    if args.json:
        return {"loggedOut": True, "hadSession": had}
    if had:
        print(f"Logged out. Removed {SESSION_FILE}.")
    else:
        print("Already logged out.")


def cmd_day(api, args):
    d = parse_day(args.day)
    items = api.day(d)
    if args.json:
        return items
    print_schedule(items, d, d)


def cmd_week(api, args):
    start = parse_day(args.start) if args.start else now_wib().date()
    end = start + timedelta(days=args.days - 1)
    items = []
    m = start.replace(day=1)
    while m <= end:
        items += api.month(m)
        m = (m + timedelta(days=32)).replace(day=1)
    if args.json:
        return [i for i in items if start <= dt(i["dateStart"]).date() <= end]
    print_schedule(items, start, end)


def cmd_month(api, args):
    d = date.fromisoformat(args.month + "-01") if args.month else now_wib().date().replace(day=1)
    items = api.month(d)
    if args.json:
        return items
    last = (d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    print_schedule(items, d, last)


def cmd_tasks(api, args):
    # "outdated" means the class session has passed, not the deadline, so open
    # assessments and forums can sit there. Merge both and split by due time.
    seen, items = set(), []
    for k in ("upcoming", "outdated"):
        for t in api.todo(k):
            key = ((t.get("resource") or {}).get("resourceId"), t.get("endDate"))
            if key not in seen:
                seen.add(key)
                items.append(t)
    now = now_wib()
    if not args.all:
        late = lambda t: task_end(t) is not None and task_end(t) < now
        items = [t for t in items if late(t) == args.overdue]
    if args.type:
        items = [t for t in items if args.type.lower() in task_kind(t).lower()]
    elif not args.attendance:
        items = [t for t in items if task_kind(t) != "wifi attendance"]
    if args.course:
        items = [t for t in items if args.course.lower() in ((t.get("resource") or {}).get("courseTitleEn") or "").lower()]
    if args.json:
        return items
    print_tasks(items)


def cmd_next(api, args):
    items = api.next_class()
    if args.json:
        return items
    if not items:
        print(c("2", "No ongoing or upcoming class."))
    for i in items:
        d0, d1 = dt(i["dateStart"]), dt(i["dateEnd"])
        status = i.get("ongoingUpcomingStatus", "")
        print(f"{c('1;32' if status == 'Ongoing' else '1;36', status)}  {d0:%a %d %b %H:%M}-{d1:%H:%M}")
        print(f"  {c('1', i.get('courseName', ''))}  {c('2', i.get('classCode', '') + ' ' + i.get('ssrComponent', ''))}  S{i.get('sessionNumber', '')}")
        where = " - ".join(x for x in (i.get("location"), i.get("room")) if x)
        print(f"  {c('33', where + '  ' + i.get('classDeliveryMode', ''))}")


def cmd_courses(api, args):
    items = api.classes(args.period or api.running_period())
    if args.json:
        return items
    for cl in items:
        sks = int(float(cl.get("nSkst") or 0)) + int(float(cl.get("nSksp") or 0))
        print(f"{c('1', cl.get('courseTitleEn', ''))}  {c('2', cl.get('courseCode', ''))}  {cl.get('classCode', '')} {cl.get('ssrComponent', '')}  {sks} SKS")


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def cmd_grades(api, args):
    period = args.period or api.running_period()
    by_course = {}
    for cl in api.classes(period):
        by_course.setdefault(cl["crseId"], cl)
    grades = api._map(lambda crse: api.grade(period, crse), list(by_course))
    if args.json:
        return grades
    for g in grades:
        print(f"{c('1', g.get('courseDesc', ''))}  {c('2', g.get('courseCode', ''))}  "
              f"final {c('1;32', str(g.get('score')))} ({g.get('grade')})")
        earned = weight_done = 0.0
        for d in sorted(g.get("scoreDetail") or [], key=lambda d: d.get("lamTypeDesc", "")):
            score = _num(d.get("score"))
            date_ = d.get("scoreDate", "")[:10]
            when = c("2", f"  {date_}") if date_ and not date_.startswith("0001") else ""
            shown = c("1", str(d.get("score"))) if score is not None else c("2", str(d.get("score")))
            print(f"  {d.get('lamTypeDesc', d.get('lamType', '')):<32} {d.get('weight', 0):>3}%  {shown}{when}")
            if score is not None:
                earned += score * d.get("weight", 0) / 100
                weight_done += d.get("weight", 0)
        if weight_done:
            print(c("2", f"  so far: {earned:.1f} of {weight_done:.0f} weighted points ({earned / weight_done * 100:.0f}% on scored parts)"))


def cmd_exams(api, args):
    classes = api.classes(args.period or api.running_period())
    jobs = [(cl, t) for cl in classes for t in ("MID", "FIN")]
    results = api._map(lambda j: (j[0], api.exams(*j)), jobs)
    today = now_wib().date()
    if args.json:
        if args.upcoming:
            return [
                {**r, "listExam": [e for e in r.get("listExam") or [] if e.get("startDate") and dt(e["startDate"]).date() >= today]}
                if isinstance(r, dict) and r.get("listExam") else r
                for _, r in results
            ]
        return [r for _, r in results]
    rows, seen, warnings = [], set(), []
    for cl, r in results:
        if r.get("eligibleStatus") not in (None, 1):
            warnings.append(f"{cl.get('courseTitleEn')}: not eligible ({'; '.join(r.get('eligibleDescs') or [])})")
        for e in r.get("listExam") or []:
            key = (e.get("courseCode"), e.get("examType"), e.get("class"), e.get("startDate"))
            if key not in seen:
                seen.add(key)
                rows.append(e)
    rows.sort(key=lambda e: (e.get("startDate", ""), e.get("startTime", "")))
    if args.upcoming:
        rows = [e for e in rows if dt(e["startDate"]).date() >= today]
    if not rows:
        print(c("2", "No exams scheduled yet."))
    for e in rows:
        d = dt(e["startDate"]).date()
        past = d < today
        head = f"{d:%a %d %b %Y}  {e.get('startTime', '')}"
        if e.get("examShift"):
            # examShift holds the end time, e.g. startTime 10:00, examShift 11:40.
            head += f"-{e['examShift']}"
        place = "  ".join(x for x in (
            "onsite" if e.get("isOnsite") else "online",
            f"{(e.get('location') or '').title()} {e.get('room') or ''}".strip(),
            f"seat {e['chairNumber']}" if e.get("chairNumber") else "",
        ) if x)
        status = c("32", "attended") if e.get("isAttend") else (c("31", "absent") if past else "")
        print(c("2" if past else "1;36", head) + f"  {c('35', e.get('examType', ''))}  {status}")
        print(f"  {c('1', e.get('courseTitle', ''))}  {c('2', e.get('class', ''))}  {c('33', place)}")
    for w in warnings:
        print(c("31", w))


ATTEND = {1: ("present", "32"), 2: ("absent", "31")}
PROGRESS = {2: ("done", "32"), 1: ("opened", "33"), 0: ("not opened", "2")}


def utc_to_local(s: str) -> datetime:
    return datetime.fromisoformat(s[:19]).replace(tzinfo=timezone.utc).astimezone()


def match_classes(api, args) -> list[dict]:
    classes = api.classes(getattr(args, "period", None) or api.running_period())
    q = args.course.lower()
    hits = [cl for cl in classes if q in (cl.get("courseTitleEn") or "").lower() or q in (cl.get("courseCode") or "").lower()]
    if getattr(args, "component", None):
        hits = [cl for cl in hits if cl.get("ssrComponent", "").lower() == args.component.lower()]
    if not hits:
        names = sorted({cl.get("courseTitleEn", "") for cl in classes})
        raise SystemExit(f"bm: no course matches '{args.course}'. Courses: {', '.join(names)}")
    return hits


def cmd_attendance(api, args):
    if args.course:
        hits = match_classes(api, args)
        data = api._map(lambda cl: api.session_attendance(cl["classId"]), hits)
        if args.json:
            return data
        now = now_wib()
        for cl, d in zip(hits, data):
            print(c("1", f"{cl.get('courseTitleEn')}  {cl.get('ssrComponent')} {cl.get('classCode')}") +
                  f"  present {d.get('totalPresent')}/{d.get('totalSessionDone')}, max absent {d.get('totalMaxAbsent')}")
            for s in d.get("sessions") or []:
                start = dt(s["startDate"])
                if start > now:
                    label, color = "upcoming", "2"
                else:
                    label, color = ATTEND.get(s.get("isAttend"), (f"status {s.get('isAttend')}", "33"))
                if s.get("dispensation"):
                    label += ", dispensation"
                rules = ", ".join(f"{r['indicatorName']} {'ok' if r.get('isMet') else 'missing'}" for r in s.get("rulesIndicators") or [])
                print(f"  S{s.get('classSessionNumber'):<3} {start:%a %d %b %H:%M}  {c(color, f'{label:<20}')}  {c('2', rules)}")
        return
    items = api.attendance_summary(args.period or api.running_period())
    if args.json:
        return items
    for a in sorted(items, key=lambda a: (a.get("courseTitleEn") or "", a.get("ssrComponent") or "")):
        absent, mx = a.get("totalAbsent", 0), a.get("maxAbsence", 0)
        if a.get("noMaxAbsence"):
            left = c("2", "no absence limit")
        else:
            n = mx - absent
            color = "31" if n <= 0 else ("33" if n == 1 else "32")
            left = c(color, f"{n} absence{'s' if n != 1 else ''} left" if n > 0 else "limit reached")
        progress = f"session {a.get('totalSessionDone')} of {a.get('totalSession')}"
        print(f"{c('1', a.get('courseTitleEn', ''))}  {c('2', a.get('ssrComponent', '') + ' ' + a.get('classCode', ''))}  "
              f"present {a.get('totalPresent')}/{a.get('totalSessionDone')}  absent {absent}/{mx}  {left}  "
              f"{c('2', progress)}")


BLOB_HOST = ".blob.core.windows.net"


def _is_file(res: dict) -> bool:
    return BLOB_HOST in (res.get("url") or "")


def _safe_name(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", name).strip(" .") or "untitled"


def _file_name(res: dict) -> str:
    name = (res.get("name") or "").strip()
    ext = (res.get("type") or "").strip(" .")
    if ext and not name.lower().endswith("." + ext.lower()):
        name = f"{name}.{ext}"
    return _safe_name(name)


def _size(n: int) -> str:
    for unit in ("B", "KB", "MB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def _pick_sessions(sessions: list[dict], spec: str | None) -> list[dict]:
    if not spec:
        now = now_wib()
        return [s for s in sessions if s.get("dateEnd") and utc_to_local(s["dateEnd"]) >= now][:1] or sessions[-1:]
    if spec.strip().lower() == "all":
        return sessions
    want = set()
    try:
        for part in spec.split(","):
            lo, _, hi = part.strip().partition("-")
            want.update(range(int(lo), int(hi or lo) + 1))
    except ValueError:
        raise SystemExit(f"bm: bad --session '{spec}'. Use a number, a list or range like 3,5-7, or 'all'.")
    return [s for s in sessions if int(s.get("classSessionNumber") or 0) in want]


def _refresh_file_urls(api, details: list[dict]) -> None:
    files = [res for r in details for res in r.get("resources") or [] if _is_file(res)]
    fresh = api._map(lambda res: api.resource_detail(res["classSessionId"], res["id"]), files)
    for res, d in zip(files, fresh):
        if d.get("url"):
            res["url"] = d["url"]


def _unique_name(name: str, used: set[str]) -> str:
    if name.lower() not in used:
        used.add(name.lower())
        return name
    stem, suffix = Path(name).stem, Path(name).suffix
    i = 2
    while True:
        cand = f"{stem} ({i}){suffix}"
        if cand.lower() not in used:
            used.add(cand.lower())
            return cand
        i += 1


def _download_session(api, r: dict, root: Path, log) -> tuple[int, int, int]:
    course = _safe_name(f"{r.get('courseTitleEn')} {r.get('ssrComponent')} {r.get('classCode')}")
    folder = root / course / _safe_name(f"S{int(r.get('sessionNumber') or 0):02d} {r.get('topic') or ''}")
    saved = skipped = total = 0
    resources = r.get("resources") or []
    links = [
        f"{(res.get('name') or '').strip()}\t{res['url']}"
        for res in resources
        if not _is_file(res) and res.get("url")
    ]
    used: set[str] = {"links.txt"} if links else set()
    for res in resources:
        if _is_file(res):
            dest = folder / _unique_name(_file_name(res), used)
            expect = int(res.get("contentLength") or 0)
            if dest.exists() and expect and dest.stat().st_size == expect:
                skipped += 1
                log(f"    {c('2', 'have')}  {dest}")
                continue
            n = api.download(res["url"], dest, expect=expect)
            saved, total = saved + 1, total + n
            log(f"    {c('32', 'saved')} {dest}  {c('2', _size(n))}")
    if links:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "links.txt").write_text("\n".join(links) + "\n")
        log(f"    {c('32', 'saved')} {folder / 'links.txt'}  {c('2', f'{len(links)} link(s)')}")
    return saved, skipped, total


def cmd_materials(api, args):
    hits = match_classes(api, args)
    out = []
    listed = []
    for cl in hits:
        sessions = api.class_detail(cl["classId"]).get("sessions") or []
        sessions.sort(key=lambda s: int(s.get("classSessionNumber") or 0))
        if args.list:
            if args.json:
                listed.append({
                    "courseTitleEn": cl.get("courseTitleEn"),
                    "courseCode": cl.get("courseCode"),
                    "classCode": cl.get("classCode"),
                    "ssrComponent": cl.get("ssrComponent"),
                    "classId": cl.get("classId"),
                    "sessions": sessions,
                })
                continue
            print(c("1", f"{cl.get('courseTitleEn')}  {cl.get('ssrComponent')} {cl.get('classCode')}"))
            for s in sessions:
                end = utc_to_local(s["dateEnd"]) if s.get("dateEnd") else None
                print(f"  S{s.get('classSessionNumber'):<3} {end:%a %d %b}" if end else f"  S{s.get('classSessionNumber')}")
            continue
        details = api._map(lambda s: api.session_resources(s["id"]), _pick_sessions(sessions, args.session))
        _refresh_file_urls(api, details)
        out += details
    if args.list:
        return listed if args.json else None
    if args.download:
        root = Path(args.out).expanduser()
        log = (lambda m: print(m, file=sys.stderr)) if args.json else print
        saved = skipped = total = 0
        for r in out:
            log(c("1;36", f"{r.get('courseTitleEn')}  {r.get('ssrComponent')} {r.get('classCode')}  Session {r.get('sessionNumber')}: {r.get('topic')}"))
            a, b, n = _download_session(api, r, root, log)
            saved, skipped, total = saved + a, skipped + b, total + n
        log(f"{saved} file(s) saved ({_size(total)}), {skipped} already up to date, in {root}")
    if args.json:
        return out
    if args.download:
        return None
    for r in out:
        start = dt(r["dateStart"]) if r.get("dateStart") else None
        end = dt(r["dateEnd"]) if r.get("dateEnd") else None
        print(c("1;36", f"{r.get('courseTitleEn')}  {r.get('ssrComponent')} {r.get('classCode')}  Session {r.get('sessionNumber')}: {r.get('topic')}"))
        when = f"{start:%a %d %b %H:%M}-{end:%H:%M}" if start and end else ""
        print(f"  {when}  {r.get('deliveryModeDesc') or ''}  {r.get('roomDescription') or ''}".rstrip())
        if r.get("joinUrl") and not r["joinUrl"].rstrip("/").endswith("zoom.us/join"):
            print(f"  {c('33', 'join')} {r['joinUrl']}")
        subs = [x for x in r.get("courseSubTopic") or [] if x]
        if subs:
            print(c("2", "  subtopics: " + "; ".join(str(x) for x in subs)))
        tabs = {}
        for res in r.get("resources") or []:
            tabs.setdefault(res.get("tabName") or "Other", []).append(res)
        for tab, items in tabs.items():
            print(f"  {c('1', tab)}")
            for res in items:
                label, color = PROGRESS.get(res.get("progressStatus"), (str(res.get("progressStatus")), "2"))
                due = res.get("dueDate") or ""
                due = f"  due {dt(due):%a %d %b %H:%M}" if due and not due.startswith("0001") else ""
                size = f"  {c('2', (res.get('type') or 'file') + ', ' + _size(int(res['contentLength'])))}" if _is_file(res) and res.get("contentLength") else ""
                print(f"    {c('35', res.get('resourceType') or '')}  {res.get('name', '').strip()}  {c(color, label)}{due}{size}")
                if res.get("url"):
                    print(f"      {c('2', res['url'])}")
    if any(_is_file(res) for r in out for res in r.get("resources") or []):
        print(c("2", "File links expire after a few hours. Add --download to save the files."))


def strip_html(s: str) -> str:
    s = re.sub(r"(<br\s*/?>|</p>|</li>|</div>)[ \t]*\r?\n?", "\n", s or "")
    s = re.sub(r"<[^>]+>", "", s)
    return html.unescape(re.sub(r"\n{3,}", "\n\n", s)).strip()


def cmd_notifications(api, args):
    items = api.notifications(args.limit, other=args.other)
    if args.unread:
        items = [n for n in items if not n.get("isRead")]
    if args.json:
        return {"unread": api.unread_counter(), "notifications": items}
    counter = api.unread_counter()
    print(c("2", f"{counter.get('appCounter', '?')} unread in LMS, {counter.get('otherCounter', '?')} from other apps"))
    for n in items:
        when = utc_to_local(n["createdDateUtc"]) if n.get("createdDateUtc") else None
        dot = c("1;34", "*") if not n.get("isRead") else " "
        text = (n.get("title") or n.get("message") or "").replace("*", "").strip()
        app = n.get("senderAppName") or ""
        print(f"{dot} {c('2', f'{when:%d %b %H:%M}' if when else '')}  {c('2', app) + '  ' if args.other else ''}{text}")


def cmd_announcements(api, args):
    if args.id:
        a = api.announcement(args.id)
        if args.json:
            return a
        print(c("1", a.get("title", "")))
        print(c("2", f"{(a.get('startDate') or '')[:10]} to {(a.get('endDate') or '')[:10]}"))
        print()
        print(strip_html(a.get("content", "")))
        for link in a.get("attachmentLinks") or []:
            print(c("33", "attachment: ") + link)
        return
    items = api.announcements()
    if args.json:
        return items
    if not items:
        print(c("2", "No announcements."))
    for a in items:
        dot = c("1;34", "*") if not a.get("isRead") else " "
        print(f"{dot} {c('2', (a.get('startDate') or '')[:10])}  {a.get('title', '')}")
        print(f"    {c('2', 'id ' + a.get('id', '') + '  until ' + (a.get('endDate') or '')[:10])}")


def cmd_periods(api, args):
    items = api.periods()
    if args.json:
        return items
    for p in items:
        mark = c("32", " (running)") if p.get("isRunningPeriod") else ""
        print(f"{p['academicPeriod']}  {p['academicPeriodDescription']}  {p['termBeginDate'][:10]} to {p['termEndDate'][:10]}{mark}")


def main(argv=None):
    global _NO_COLOR
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="print raw JSON")
    common.add_argument("--no-color", action="store_true", default=argparse.SUPPRESS, help="disable colored output")

    ap = argparse.ArgumentParser(prog="bm", description="BinusMaya CLI. Sign in with `bm login`. Write commands (submit, draft, unattach, comment, reply, edit) always ask first; add --dry-run to preview.")
    ap.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")
    ap.add_argument("--json", action="store_true", default=False, help="print raw JSON")
    ap.add_argument("--no-color", action="store_true", default=False, help="disable colored output")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("login", parents=[common], help="sign in with BINUS Microsoft SSO (or --from-browser / --paste / --status)")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true", help="show current signed-in user and token status")
    mode.add_argument(
        "--from-browser",
        nargs="?",
        const="auto",
        metavar="BROWSER",
        help="import an existing session from Zen, Firefox, LibreWolf, or Floorp",
    )
    mode.add_argument("--paste", action="store_true", help="import a persist:lms value pasted from browser DevTools (or stdin)")
    p.add_argument("--open", action="store_true", help="open the Microsoft sign-in page in your browser")
    p.add_argument("--role", help="preferred BinusMaya role name when your account has multiple roles")
    p.add_argument("--career", help="preferred academic career code, e.g. RS1")
    sub.add_parser("logout", parents=[common], help="remove your cached BinusMaya session and refs")
    p = sub.add_parser("today", parents=[common], help="today's classes")
    p.set_defaults(day="today")
    p = sub.add_parser("tomorrow", parents=[common], help="tomorrow's classes")
    p.set_defaults(day="tomorrow")
    p = sub.add_parser("day", parents=[common], help="classes on one day (YYYY-MM-DD, mon..sun, tomorrow)")
    p.add_argument("day")
    p = sub.add_parser("week", parents=[common], help="classes for the next 7 days")
    p.add_argument("start", nargs="?")
    p.add_argument("--days", type=int, default=7)
    p = sub.add_parser("month", parents=[common], help="classes in a month (YYYY-MM)")
    p.add_argument("month", nargs="?")
    p = sub.add_parser("tasks", parents=[common], help="to-do items (materials, forums, assessments)")
    p.add_argument("--overdue", action="store_true", help="show past-due items")
    p.add_argument("--all", action="store_true", help="upcoming and past-due")
    p.add_argument("--attendance", action="store_true", help="include wifi attendance items")
    p.add_argument("--type", help="filter by type: assessment, forum, document, link, wifi")
    p.add_argument("--course", help="filter by course name")
    sub.add_parser("next", parents=[common], help="ongoing or next class")
    p = sub.add_parser("courses", parents=[common], help="your classes this period")
    p.add_argument("--period", help="academic period code, e.g. 2610 (default: running)")
    p = sub.add_parser("grades", parents=[common], help="score breakdown per course")
    p.add_argument("--period", help="academic period code, e.g. 2520 (default: running)")
    p = sub.add_parser("exams", parents=[common], help="mid and final exam schedule")
    p.add_argument("--period", help="academic period code (default: running)")
    p.add_argument("--upcoming", action="store_true", help="hide past exams")
    p = sub.add_parser("attendance", parents=[common], help="attendance per class; --course for each session")
    p.add_argument("--course", help="course name or code (shows each session)")
    p.add_argument("--component", help="LEC or LAB")
    p.add_argument("--period", help="academic period code (default: running)")
    p = sub.add_parser("materials", parents=[common], help="materials of the current or a chosen session")
    p.add_argument("course", help="course name or code")
    p.add_argument("--session", help="session number, list or range like 3,5-7, or 'all' (default: the next one)")
    p.add_argument("--component", help="LEC or LAB")
    p.add_argument("--list", action="store_true", help="list sessions with dates")
    p.add_argument("--download", action="store_true", help="save the session files, and a links.txt of web links")
    p.add_argument("--out", default="~/Downloads/bm", help="download folder (default: ~/Downloads/bm)")
    p.add_argument("--period", help="academic period code (default: running)")
    p = sub.add_parser("notifications", parents=[common], help="LMS notifications, newest first")
    p.add_argument("-n", "--limit", type=int, default=20)
    p.add_argument("--unread", action="store_true", help="only unread")
    p.add_argument("--other", action="store_true", help="notifications from other BINUS apps")
    p = sub.add_parser("announcements", parents=[common], help="campus announcements; pass an id to read one")
    p.add_argument("id", nargs="?")
    sub.add_parser("periods", parents=[common], help="academic periods")
    from . import learn
    learn.add_parsers(sub, parents=[common])

    args = ap.parse_args(argv)
    _NO_COLOR = bool(args.no_color)
    handlers = {
        "today": cmd_day, "tomorrow": cmd_day, "day": cmd_day,
        "week": cmd_week, "month": cmd_month, "tasks": cmd_tasks, "next": cmd_next, "periods": cmd_periods,
        "courses": cmd_courses, "grades": cmd_grades, "exams": cmd_exams,
        "attendance": cmd_attendance, "materials": cmd_materials,
        "notifications": cmd_notifications, "announcements": cmd_announcements,
        **learn.HANDLERS,
    }
    cmd = args.cmd or "today"
    if cmd == "today" and not hasattr(args, "day"):
        args.day = "today"
    try:
        if cmd == "login":
            out = cmd_login(args)
        elif cmd == "logout":
            out = cmd_logout(args)
        else:
            api = Api(get_session())
            out = handlers[cmd](api, args)
    except AuthError as e:
        print(f"bm: {e}", file=sys.stderr)
        return 2
    except (httpx.HTTPError, ApiError) as e:
        print(f"bm: request failed: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nbm: cancelled", file=sys.stderr)
        return 130
    if args.json and out is not None:
        try:
            json.dump(out, sys.stdout, indent=2, ensure_ascii=False)
            print()
        except BrokenPipeError:
            return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
