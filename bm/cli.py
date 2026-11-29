import argparse
import html
import json
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone

import httpx

from .api import Api, ApiError
from .session import AuthError, get_session, jwt_exp

UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-")
TTY = sys.stdout.isatty()


def c(code: str, s: str) -> str:
    return f"\033[{code}m{s}\033[0m" if TTY else s


def dt(s: str) -> datetime:
    return datetime.fromisoformat(s[:19])


def parse_day(s: str) -> date:
    s = s.lower()
    today = date.today()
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
    now = datetime.now()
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


def cmd_login(api, args):
    s = api.s
    hours = (jwt_exp(s.token) - time.time()) / 3600
    days = (jwt_exp(s.refresh_token) - time.time()) / 86400
    print(f"Signed in as {s.name} ({s.role_name}, {s.academic_career} {s.institution})")
    print(f"Access token valid {hours:.1f} h, refresh token valid {days:.1f} days")


def cmd_day(api, args):
    d = parse_day(args.day)
    items = api.day(d)
    if args.json:
        return items
    print_schedule(items, d, d)


def cmd_week(api, args):
    start = parse_day(args.start) if args.start else date.today()
    end = start + timedelta(days=args.days - 1)
    items = api.month(start)
    if end.month != start.month:
        items += api.month(end)
    if args.json:
        return [i for i in items if start <= dt(i["dateStart"]).date() <= end]
    print_schedule(items, start, end)


def cmd_month(api, args):
    d = date.fromisoformat(args.month + "-01") if args.month else date.today().replace(day=1)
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
    now = datetime.now()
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
    if args.json:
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
    today = date.today()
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
    return datetime.fromisoformat(s[:19]).replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)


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
        now = datetime.now()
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
                print(f"  S{s.get('classSessionNumber'):<3} {start:%a %d %b %H:%M}  {c(color, label):<20}  {c('2', rules)}")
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
        print(f"{c('1', a.get('courseTitleEn', ''))}  {c('2', a.get('ssrComponent', '') + ' ' + a.get('classCode', ''))}  "
              f"present {a.get('totalPresent')}/{a.get('totalSessionDone')}  absent {absent}/{mx}  {left}  "
              f"{c('2', f'session {a.get('totalSessionDone')} of {a.get('totalSession')}')}")


def cmd_materials(api, args):
    hits = match_classes(api, args)
    out = []
    for cl in hits:
        sessions = api.class_detail(cl["classId"]).get("sessions") or []
        sessions.sort(key=lambda s: int(s.get("classSessionNumber") or 0))
        if args.list:
            print(c("1", f"{cl.get('courseTitleEn')}  {cl.get('ssrComponent')} {cl.get('classCode')}"))
            for s in sessions:
                end = utc_to_local(s["dateEnd"]) if s.get("dateEnd") else None
                print(f"  S{s.get('classSessionNumber'):<3} {end:%a %d %b}" if end else f"  S{s.get('classSessionNumber')}")
            continue
        if args.session:
            pick = [s for s in sessions if str(s.get("classSessionNumber")) == str(args.session)]
        else:
            now = datetime.now()
            pick = [s for s in sessions if s.get("dateEnd") and utc_to_local(s["dateEnd"]) >= now][:1] or sessions[-1:]
        for s in pick:
            r = api.session_resources(s["id"])
            out.append(r)
            if args.json:
                continue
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
                    print(f"    {c('35', res.get('resourceType') or '')}  {res.get('name', '').strip()}  {c(color, label)}{due}")
                    if res.get("url"):
                        print(f"      {c('2', res['url'])}")
    if args.json:
        return out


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
    ap = argparse.ArgumentParser(prog="bm", description="BinusMaya CLI. Uses your Zen browser session. Write commands (submit, draft, unattach, comment, reply, edit) always ask first; add --dry-run to preview.")
    ap.add_argument("--json", action="store_true", help="print raw JSON")
    sub = ap.add_subparsers(dest="cmd")

    sub.add_parser("login", help="import the session from Zen and show its status")
    p = sub.add_parser("today", help="today's classes")
    p.set_defaults(day="today")
    p = sub.add_parser("tomorrow", help="tomorrow's classes")
    p.set_defaults(day="tomorrow")
    p = sub.add_parser("day", help="classes on one day (YYYY-MM-DD, mon..sun, tomorrow)")
    p.add_argument("day")
    p = sub.add_parser("week", help="classes for the next 7 days")
    p.add_argument("start", nargs="?")
    p.add_argument("--days", type=int, default=7)
    p = sub.add_parser("month", help="classes in a month (YYYY-MM)")
    p.add_argument("month", nargs="?")
    p = sub.add_parser("tasks", help="to-do items (materials, forums, assessments)")
    p.add_argument("--overdue", action="store_true", help="show past-due items")
    p.add_argument("--all", action="store_true", help="upcoming and past-due")
    p.add_argument("--attendance", action="store_true", help="include wifi attendance items")
    p.add_argument("--type", help="filter by type: assessment, forum, document, link, wifi")
    p.add_argument("--course", help="filter by course name")
    sub.add_parser("next", help="ongoing or next class")
    p = sub.add_parser("courses", help="your classes this period")
    p.add_argument("--period", help="academic period code, e.g. 2610 (default: running)")
    p = sub.add_parser("grades", help="score breakdown per course")
    p.add_argument("--period", help="academic period code, e.g. 2520 (default: running)")
    p = sub.add_parser("exams", help="mid and final exam schedule")
    p.add_argument("--period", help="academic period code (default: running)")
    p.add_argument("--upcoming", action="store_true", help="hide past exams")
    p = sub.add_parser("attendance", help="attendance per class; --course for each session")
    p.add_argument("--course", help="course name or code (shows each session)")
    p.add_argument("--component", help="LEC or LAB")
    p.add_argument("--period", help="academic period code (default: running)")
    p = sub.add_parser("materials", help="materials of the current or a chosen session")
    p.add_argument("course", help="course name or code")
    p.add_argument("--session", help="session number (default: the next one)")
    p.add_argument("--component", help="LEC or LAB")
    p.add_argument("--list", action="store_true", help="list sessions with dates")
    p.add_argument("--period", help="academic period code (default: running)")
    p = sub.add_parser("notifications", help="LMS notifications, newest first")
    p.add_argument("-n", "--limit", type=int, default=20)
    p.add_argument("--unread", action="store_true", help="only unread")
    p.add_argument("--other", action="store_true", help="notifications from other BINUS apps")
    p = sub.add_parser("announcements", help="campus announcements; pass an id to read one")
    p.add_argument("id", nargs="?")
    sub.add_parser("periods", help="academic periods")
    from . import learn
    learn.add_parsers(sub)

    args = ap.parse_args(argv)
    handlers = {
        "login": cmd_login, "today": cmd_day, "tomorrow": cmd_day, "day": cmd_day,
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
        api = Api(get_session(force_import=cmd == "login"))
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
        json.dump(out, sys.stdout, indent=2, ensure_ascii=False)
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
