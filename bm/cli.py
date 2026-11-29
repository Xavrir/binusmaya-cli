import argparse
import json
import re
import sys
import time
from datetime import date, datetime, timedelta

import httpx

from .api import Api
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


def cmd_periods(api, args):
    items = api.periods()
    if args.json:
        return items
    for p in items:
        mark = c("32", " (running)") if p.get("isRunningPeriod") else ""
        print(f"{p['academicPeriod']}  {p['academicPeriodDescription']}  {p['termBeginDate'][:10]} to {p['termEndDate'][:10]}{mark}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="bm", description="Read-only BinusMaya CLI. Uses your Zen browser session.")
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
    sub.add_parser("periods", help="academic periods")

    args = ap.parse_args(argv)
    handlers = {
        "login": cmd_login, "today": cmd_day, "tomorrow": cmd_day, "day": cmd_day,
        "week": cmd_week, "month": cmd_month, "tasks": cmd_tasks, "next": cmd_next, "periods": cmd_periods,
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
    except httpx.HTTPError as e:
        print(f"bm: request failed: {e}", file=sys.stderr)
        return 1
    if args.json and out is not None:
        json.dump(out, sys.stdout, indent=2, ensure_ascii=False)
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
