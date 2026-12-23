import html
import re
import sys
from pathlib import Path

from . import refs
from .cli import c, dt, match_classes, now_wib, strip_html

EMPTY_DATE = "0001-01-01"
CATEGORIES = {
    "Document": {"pdf", "doc", "docx", "ppt", "pptx", "xls", "xlsx", "txt", "csv", "odt", "ods", "odp", "rtf", "md"},
    "Image": {"png", "jpg", "jpeg", "gif", "bmp", "webp", "heic", "svg"},
    "Video": {"mp4", "mov", "mkv", "avi", "webm", "m4v", "wmv"},
    "Archive": {"zip", "rar", "7z", "tar", "gz", "tgz"},
    "Audio": {"mp3", "wav", "m4a", "ogg", "flac", "aac"},
    "ProgrammingCode": {"py", "ipynb", "js", "ts", "java", "c", "cpp", "h", "cs", "go", "rs", "kt", "swift", "php", "rb", "sql", "html", "css", "dart"},
}


class Refused(SystemExit):
    pass


def when(s: str | None, fmt="%a %d %b %Y %H:%M") -> str:
    if not s or s.startswith(EMPTY_DATE):
        return "-"
    return dt(s).strftime(fmt)


def text_to_html(text: str) -> str:
    out = html.escape(text.strip())
    out = re.sub(r"(https?://[^\s<]+)", r'<a href="\1">\1</a>', out)
    return out.replace("\r\n", "\n").replace("\n", "<br>")


def read_text(args) -> str | None:
    tf = getattr(args, "text_file", None)
    if tf == "-":
        return sys.stdin.read()
    if tf:
        p = Path(tf).expanduser()
        if not p.is_file():
            raise Refused(f"bm: text file not found: {p}")
        return p.read_text()
    return getattr(args, "text", None)


def confirm(args, lines: list[str]) -> bool:
    stream = sys.stderr if getattr(args, "json", False) else sys.stdout
    print(c("1;33", "About to do this on BinusMaya:"), file=stream)
    for line in lines:
        print(f"  - {line}", file=stream)
    if args.dry_run:
        print(c("2", "Dry run: nothing was sent."), file=stream)
        return False
    if args.yes:
        return True
    if getattr(args, "text_file", None) == "-":
        raise Refused("bm: stdin was used for --text-file -; pass --yes to confirm, or --dry-run to preview.")
    if not sys.stdin.isatty():
        raise Refused("bm: not a terminal; pass --yes to confirm, or --dry-run to preview.")
    print("Proceed? [y/N] ", end="", file=stream, flush=True)
    return input().strip().lower() in ("y", "yes")


def assessment_line(ref: str, o: dict, item: dict) -> str:
    now = now_wib()
    due = dt(o["dateEnd"]) if o.get("dateEnd") and not o["dateEnd"].startswith(EMPTY_DATE) else None
    left = ""
    if due:
        delta = due - now
        left = c("31", "closed") if delta.total_seconds() < 0 else c("33", f"{delta.days}d {delta.seconds // 3600}h left")
    attempts = f"{o.get('totalAttemp', 0)}/{'unlimited' if o.get('maxAttempt') == -1 else o.get('maxAttempt')}"
    status = o.get("status", "?")
    color = {"Not Started": "31", "Completed": "32"}.get(status, "33")
    return (f"{c('1;36', f'[{ref}]')} {c('1', o.get('courseTitleEn', ''))}  {c('2', 'S' + str(o.get('classSessionNumber', '')))}  "
            f"{o.get('title', item.get('name', ''))}  {c(color, status)}  due {when(o.get('dateEnd'), '%a %d %b %H:%M')}  {left}  "
            f"{c('2', 'attempts ' + attempts)}")


def cmd_assessments(api, args):
    if args.course:
        hits = match_classes(api, args)
        items = [a for lst in api._map(lambda cl: api.class_assessments(cl["classId"]), hits) for a in lst]
    else:
        items, seen = [], set()
        for kind in ("upcoming", "outdated"):
            for t in api.todo(kind):
                res = t.get("resource") or {}
                if (res.get("resourceType") or "").lower() != "assessment" or res.get("resourceId") in seen:
                    continue
                seen.add(res.get("resourceId"))
                items.append({"classId": res["classId"], "cscId": res["resourceId"], "sessionId": res.get("classSessionId"),
                              "sessionNumber": res.get("classSessionNumber"), "name": t.get("text")})
    opened = api._map(lambda a: api.open_assessment(a["classId"], a["cscId"]), items)
    pairs = sorted(zip(items, opened), key=lambda p: p[1].get("dateEnd") or "")
    names = refs.save("a", [{**a, "title": o.get("title"), "course": o.get("courseTitleEn")} for a, o in pairs])
    if args.json:
        return [o for _, o in pairs]
    if not pairs:
        print(c("2", "No open assessments. Use --course NAME to list all assessments of a course."))
        return
    for name, (a, o) in zip(names, pairs):
        print(assessment_line(name, o, a))


def _attachments(lst) -> list[str]:
    out = []
    for a in lst or []:
        if isinstance(a, str):
            out.append(a)
            continue
        name = a.get("fileName") or a.get("name") or a.get("title") or "file"
        url = a.get("url") or a.get("fileUrl") or a.get("contentAddress") or ""
        out.append(f"{name}  {c('2', url)}" if url else name)
    return out


def cmd_assessment(api, args):
    ref = refs.get(args.ref, "a")
    o = api.open_assessment(ref["classId"], ref["cscId"])
    q = api.assessment_questions(ref["classId"], o["assessmentId"], o["versionId"])
    fb = api.assessment_feedback(ref["classId"], o["assessmentId"], o["assessmentPersonalizedId"])
    if args.json:
        return {"assessment": o, "questions": q, "feedback": fb}
    print(c("1", f"{o.get('title')}  ({o.get('assessmentActivity')})"))
    print(c("2", f"{o.get('courseTitleEn')}  {o.get('classCode')} {o.get('ssrComponent')}  session {o.get('classSessionNumber')}"))
    print(f"status   {o.get('status')}   type {o.get('assessmentType')}/{o.get('assessmentMode')}"
          + (c("31", "   EXAM") if o.get("isExam") else "") + (c("31", f"   time limit {o.get('timeLimitAttempt')}") if o.get("hasTimeLimit") else ""))
    print(f"open     {when(o.get('dateStart'))}  to  {c('1', when(o.get('dateEnd')))}   late {'allowed' if o.get('isLateAllowed') else 'not allowed'}")
    print(f"attempts {o.get('totalAttemp', 0)} of {'unlimited' if o.get('maxAttempt') == -1 else o.get('maxAttempt')}"
          f"   re-attempt before scoring {'yes' if o.get('isReattemptBeforeScoring') else 'no'}   scoring {o.get('scoringMethod')}")
    if o.get("score") is not None:
        print(f"score    {c('1;32', str(o.get('score')))}")
    ins = o.get("instructions") or {}
    if ins.get("instructionDescription"):
        print(c("1", "\nInstructions"))
        print(strip_html(ins["instructionDescription"]))
    for a in _attachments(ins.get("attachment")):
        print(c("33", "  attachment: ") + a)
    for qq in q.get("questions") or []:
        print(c("1", f"\nQuestion {qq.get('no')}") + c("2", f"  weight {qq.get('weight')}  files: {', '.join(qq.get('fileToBeSubmitted') or []) or 'none'}"))
        text = strip_html(qq.get("questionText", ""))
        if text != strip_html(ins.get("instructionDescription", "")):
            print(text)
        for a in _attachments(qq.get("attachments")):
            print(c("33", "  file: ") + a)
        ans = qq.get("answer")
        if ans:
            print(c("1", "  Your answer") + c("2", f"  last saved {when(ans.get('lastAnsweredDate'))}"))
            if ans.get("text"):
                print("    " + strip_html(ans["text"]).replace("\n", "\n    "))
            for a in _attachments(ans.get("attachment")):
                print(c("33", "    file: ") + a)
        else:
            print(c("2", "  No answer yet."))
    if fb:
        print(c("1", "\nAttempts and feedback"))
        for a in fb:
            score = a.get("score")
            print(f"  {a.get('title')}  {when(a.get('attemptDate'))}  {a.get('status')}"
                  + (f"  score {c('1;32', str(score))}" if score is not None else "")
                  + (c("2", "  (replaced)") if a.get("isReplaced") else ""))
            if a.get("feedBack"):
                print("    " + strip_html(a["feedBack"]).replace("\n", "\n    "))


def _check_files(paths: list[Path], allowed: list[str]) -> list[str]:
    notes = []
    for p in paths:
        if not p.is_file():
            raise Refused(f"bm: file not found: {p}")
        ext = p.suffix.lstrip(".").lower()
        cat = next((k for k, v in CATEGORIES.items() if ext in v), None)
        if allowed and cat and cat not in allowed:
            raise Refused(f"bm: {p.name} is {cat}, but this question accepts only {', '.join(allowed)}.")
        if not cat:
            notes.append(f"unknown file type .{ext}; BinusMaya may reject it")
    return notes


def _guard_answerable(o: dict) -> None:
    now = now_wib()
    if o.get("assessmentType") != "authentic" or (o.get("assessmentMode") or "").lower() != "individual":
        raise Refused(f"bm: only individual written/file assessments are supported (this one is {o.get('assessmentType')}/{o.get('assessmentMode')}). Use the website.")
    if o.get("hasTimeLimit") or o.get("isExam"):
        raise Refused("bm: timed assessments and exams are not supported, because starting one starts the timer. Use the website.")
    if o.get("dateStart") and dt(o["dateStart"]) > now:
        raise Refused(f"bm: this assessment opens on {when(o['dateStart'])}.")
    if o.get("dateEnd") and not o["dateEnd"].startswith(EMPTY_DATE) and dt(o["dateEnd"]) < now and not o.get("isLateAllowed"):
        raise Refused(f"bm: the deadline ({when(o['dateEnd'])}) has passed and late submission is not allowed.")
    if o.get("maxAttempt") not in (None, -1) and (o.get("totalAttemp") or 0) >= o["maxAttempt"] and o.get("status") != "In Progress":
        raise Refused(f"bm: no attempts left ({o.get('totalAttemp')} of {o.get('maxAttempt')} used).")


def cmd_submit(api, args):
    draft = args.cmd == "draft"
    ref = refs.get(args.ref, "a")
    o = api.open_assessment(ref["classId"], ref["cscId"])
    _guard_answerable(o)
    text = read_text(args)
    has_text = bool(text and text.strip())
    files = [Path(f).expanduser() for f in args.file or []]
    if not has_text and not files:
        verb = "save" if draft else "submit"
        raise Refused(f"bm: nothing to {verb}. Pass --text, --text-file or --file.")
    q = api.assessment_questions(ref["classId"], o["assessmentId"], o["versionId"])
    questions = q.get("questions") or []
    if len(questions) != 1 and not args.question:
        raise Refused(f"bm: this assessment has {len(questions)} questions; pass --question N.")
    qn = int(args.question or 1)
    question = next((x for x in questions if int(x.get("no", 0)) == qn), None)
    if not question:
        raise Refused(f"bm: no question {qn}.")
    notes = _check_files(files, question.get("fileToBeSubmitted") or [])

    lines = [f"{o.get('courseTitleEn')} / {o.get('title')} (question {qn}), due {when(o.get('dateEnd'))}"]
    if o.get("status") == "In Progress":
        lines.append("continue the attempt that is in progress")
    else:
        lines.append(f"start attempt {(o.get('totalAttemp') or 0) + 1} (attempts so far: {o.get('totalAttemp') or 0}, status '{o.get('status')}')")
        if o.get("totalAttemp"):
            lines.append(c("33", f"a new attempt replaces your earlier one for scoring ({o.get('scoringMethod')})"))
    for f in files:
        lines.append(f"upload {f.name} ({f.stat().st_size / 1e6:.1f} MB)")
    if has_text:
        preview = text.strip().replace("\n", " ")
        lines.append(f"save answer text: \"{preview[:120]}{'...' if len(preview) > 120 else ''}\"")
    if not draft and len(questions) > 1:
        unanswered = [x.get("no") for x in questions if int(x.get("no", 0)) != qn and not x.get("answer")]
        if unanswered:
            lines.append(c("1;31", f"warning: question(s) {', '.join(str(n) for n in unanswered)} have no saved answer yet; SUBMIT finalizes the whole assessment"))
    lines.append(c("1;31", "SUBMIT the attempt") if not draft else "save as draft only (not submitted)")
    lines += [c("33", n) for n in notes]
    is_json = bool(getattr(args, "json", False))
    if not confirm(args, lines):
        if is_json:
            return {"action": args.cmd, "dryRun": bool(args.dry_run), "executed": False, "assessmentId": o.get("assessmentId"), "question": qn}
        return

    api.start_attempt(o["assessmentId"], o["assessmentPersonalizedId"])
    o2 = api.open_assessment(ref["classId"], ref["cscId"])
    version = o2["versionId"]
    q2 = api.assessment_questions(ref["classId"], o2["assessmentId"], version)
    question = next(x for x in q2.get("questions") or [] if int(x.get("no", 0)) == qn)
    if not question.get("answer"):
        api.start_answer(ref["classId"], o2["assessmentId"], version, question["id"])
        q2 = api.assessment_questions(ref["classId"], o2["assessmentId"], version)
        question = next(x for x in q2.get("questions") or [] if int(x.get("no", 0)) == qn)
    answer_id = (question.get("answer") or {}).get("id") or ""
    progress_stream = sys.stderr if is_json else sys.stdout
    for f in files:
        def progress(done, total, name=f.name):
            print(f"\r  uploading {name}: {done * 100 // max(total, 1)}%", end="", file=progress_stream, flush=True)
        api.upload_answer_file(f, class_id=ref["classId"], assessment_id=o2["assessmentId"], question_id=question["id"],
                               version_id=version, answer_id=answer_id, progress=progress)
        print(file=progress_stream)
    if has_text:
        api.save_answer(class_id=ref["classId"], question_id=question["id"], version_id=version, text_html=text_to_html(text))
    if not draft:
        api.submit_answer(class_id=ref["classId"], assessment_id=o2["assessmentId"], personalized_id=o2["assessmentPersonalizedId"])
    o3 = api.open_assessment(ref["classId"], ref["cscId"])
    if is_json:
        return {"action": args.cmd, "executed": True, "assessment": o3}
    print(c("1;32", "Done.") + f" Status now: {o3.get('status')}, attempts {o3.get('totalAttemp')}. Check with `bm assessment {args.ref}`.")


def cmd_unattach(api, args):
    if not args.name.strip():
        raise Refused("bm: pass a non-empty file name to remove.")
    ref = refs.get(args.ref, "a")
    o = api.open_assessment(ref["classId"], ref["cscId"])
    _guard_answerable(o)
    if o.get("status") == "Completed":
        raise Refused("bm: cannot remove attachments from a completed assessment.")
    q = api.assessment_questions(ref["classId"], o["assessmentId"], o["versionId"])
    matches = []
    for qq in q.get("questions") or []:
        for a in (qq.get("answer") or {}).get("attachment") or []:
            if not isinstance(a, dict):
                continue
            name = a.get("fileName") or a.get("name") or ""
            if args.name.lower() in name.lower():
                matches.append((qq, a, name))
    if len(matches) != 1:
        raise Refused(f"bm: {len(matches)} attached files match '{args.name}'. Check `bm assessment {args.ref}`.")
    qq, a, name = matches[0]
    if not a.get("contentAddress"):
        raise Refused(f"bm: '{name}' has no removable attachment address.")
    is_json = bool(getattr(args, "json", False))
    if not confirm(args, [f"{o.get('courseTitleEn')} / {o.get('title')}: remove {name} from the current answer (status '{o.get('status')}')"]):
        if is_json:
            return {"action": "unattach", "dryRun": bool(args.dry_run), "executed": False, "file": name}
        return
    api.delete_answer_file(class_id=ref["classId"], assessment_id=o["assessmentId"], personalized_id=o["assessmentPersonalizedId"],
                           version_id=o["versionId"], question_id=qq["id"], content_address=a["contentAddress"])
    if is_json:
        return {"action": "unattach", "executed": True, "file": name}
    print(c("1;32", "Removed."))


def _pick_forum_sessions(api, cl: dict, session_no: str | None) -> list[dict]:
    sessions = [s for s in api.class_detail(cl["classId"]).get("sessions") or [] if s.get("hasForumContent")]
    sessions.sort(key=lambda s: int(s.get("classSessionNumber") or 0))
    if session_no:
        return [s for s in sessions if str(s.get("classSessionNumber")) == str(session_no)]
    infos = api._map(lambda s: api.forum_session_info(s["id"]), sessions)
    active = [s for s, i in zip(sessions, infos) if i.get("isActive")]
    started = [s for s, i in zip(sessions, infos) if i.get("isStarted")]
    return active or started[-1:]


def cmd_forum(api, args):
    hits = match_classes(api, args)
    rows = []
    for cl in hits:
        for s in _pick_forum_sessions(api, cl, args.session):
            info = api.forum_session_info(s["id"])
            data = api.forum_threads(cl["classId"], s["id"])
            for t in data.get("datas") or []:
                rows.append((cl, s, info, t))
    names = refs.save("t", [{"classId": cl["classId"], "sessionId": s["id"], "threadId": t["threadId"], "title": t.get("threadTitle"),
                             "course": cl.get("courseTitleEn"), "sessionNumber": s.get("classSessionNumber")} for cl, s, _, t in rows])
    if args.json:
        return [t for *_, t in rows]
    if not rows:
        print(c("2", "No forum threads in the chosen session. Try --session N."))
        return
    last = None
    for name, (cl, s, info, t) in zip(names, rows):
        key = (cl["classId"], s["id"])
        if key != last:
            last = key
            print(c("1", f"{cl.get('courseTitleEn')}  {cl.get('ssrComponent')} {cl.get('classCode')}  session {s.get('classSessionNumber')}: {info.get('topicName', '').strip()}"))
            print(c("2", f"  open until {when(info.get('sessionEndDatetime'))}, posting {'allowed' if info.get('isPostAble') else 'closed'}"))
        unread = c("1;34", "*") if not t.get("isRead") else " "
        print(f"  {unread} {c('1;36', f'[{name}]')} {t.get('threadTitle')}  {c('2', 'by ' + (t.get('authorFullName') or '') + ', ' + str(t.get('totalPost', 0)) + ' posts')}"
              + (c("31", "  locked") if t.get("isLocked") else ""))


def _author(x: dict) -> str:
    return x.get("authorFullName") or x.get("authorfullName") or x.get("userName") or x.get("fullName") or x.get("authorName") or "?"


def cmd_thread(api, args):
    ref = refs.get(args.ref, "t")
    t = api.forum_thread(ref["classId"], ref["threadId"])
    comments = api.forum_comments(ref["classId"], ref["threadId"])
    replies = api._map(lambda x: api.forum_replies(ref["classId"], x["id"]) if (x.get("totalReply") or 0) > 0 else [], comments)
    items = []
    for x, rs in zip(comments, replies):
        items.append(("Comment", x, None))
        items += [("Reply", r, x) for r in rs]
    names = refs.save("c", [{"classId": ref["classId"], "sessionId": ref["sessionId"], "threadId": ref["threadId"], "commentId": x["id"],
                             "authorId": x.get("authorId") or x.get("userId"), "editable": bool(x.get("editable")),
                             "type": kind, "text": (x.get("commentText") or "")[:200],
                             "parentCommentId": (p or {}).get("id")} for kind, x, p in items])
    if args.json:
        return {"thread": t, "comments": [{**x, "replies": r} for x, r in zip(comments, replies)]}
    print(c("1", t.get("threadTitle", "")))
    print(c("2", f"{ref.get('course')}  session {ref.get('sessionNumber')}  by {t.get('authorFullName')} ({t.get('authorRole')})  {when(t.get('threadPostDate'))}"))
    print()
    print(strip_html(t.get("threadContentText", "")))
    for a in _attachments(t.get("attachments")):
        print(c("33", "attachment: ") + a)
    if t.get("isMasked") and not comments:
        print(c("2", "\nStudent posts are hidden until you post in this thread."))
    print(c("1", f"\n{len(comments)} comments"))
    for name, (kind, x, p) in zip(names, items):
        indent = "      " if kind == "Reply" else "  "
        mine = c("32", " (you)") if (x.get("authorId") or x.get("userId")) == api.s.user_id else ""
        posted = x.get("postDate")
        if not posted and x.get("postDateUtc"):
            u = x["postDateUtc"]
            posted = u if u.endswith("Z") or "+" in u[10:] else u + "Z"
        print(f"{indent}{c('1;36', f'[{name}]')} {c('1', _author(x))}{mine}  {c('2', when(posted))}")
        body = strip_html(x.get("commentText", ""))
        print(indent + "  " + body.replace("\n", "\n" + indent + "  "))


def cmd_comment(api, args):
    kind = {"comment": "t", "reply": "c", "edit": "c"}[args.cmd]
    ref = refs.get(args.ref, kind)
    text = read_text(args)
    if not text or not text.strip():
        raise Refused("bm: pass --text or --text-file.")
    file = Path(args.file).expanduser() if getattr(args, "file", None) else None
    if file and not file.is_file():
        raise Refused(f"bm: file not found: {file}")
    preview = text.strip().replace("\n", " ")
    preview = f"\"{preview[:160]}{'...' if len(preview) > 160 else ''}\""
    if args.cmd == "comment":
        lines = [f"post a comment in '{ref.get('title')}' ({ref.get('course')}, session {ref.get('sessionNumber')}): {preview}"]
    elif args.cmd == "reply":
        lines = [f"reply to comment \"{' '.join(strip_html(ref.get('text', '')).split())[:80]}\": {preview}"]
    else:
        if ref.get("authorId") != api.s.user_id:
            raise Refused("bm: you can only edit your own comments.")
        if not ref.get("editable"):
            raise Refused("bm: BinusMaya marks this comment as not editable (the session may be closed).")
        lines = [f"replace your comment \"{' '.join(strip_html(ref.get('text', '')).split())[:80]}\" with: {preview}"]
    if file:
        lines.append(f"attach {file.name} ({file.stat().st_size / 1e6:.1f} MB)")
    lines.append(c("33", "lecturers and classmates can see this"))
    is_json = bool(getattr(args, "json", False))
    if not confirm(args, lines):
        if is_json:
            return {"action": args.cmd, "dryRun": bool(args.dry_run), "executed": False, "ref": args.ref}
        return
    if args.cmd == "edit":
        res = api.forum_update(class_id=ref["classId"], session_id=ref["sessionId"], comment_id=ref["commentId"], text_html=text_to_html(text))
    else:
        parent = ref["threadId"] if args.cmd == "comment" else (ref.get("parentCommentId") or ref["commentId"])
        res = api.forum_post(class_id=ref["classId"], session_id=ref["sessionId"], parent_id=parent, text_html=text_to_html(text),
                             comment_type="Comment" if args.cmd == "comment" else "Reply", file=file)
    if is_json:
        return {"action": args.cmd, "executed": True, "ref": args.ref, "response": res}
    print(c("1;32", "Done.") + " Check with `bm thread`.")


def add_parsers(sub, parents=()):
    def write_flags(p):
        p.add_argument("--dry-run", action="store_true", help="show what would happen, send nothing")
        p.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")

    p = sub.add_parser("assessments", parents=parents, help="open assessments (refs a1, a2...); --course for all of a course")
    p.add_argument("--course", help="course name or code")
    p.add_argument("--component", help="LEC or LAB")
    p.add_argument("--period", help="academic period code")
    p = sub.add_parser("assessment", parents=parents, help="assessment detail: instructions, your answer, feedback")
    p.add_argument("ref", help="ref from `bm assessments`, e.g. a1")
    for name, help_ in (("submit", "answer and SUBMIT an assessment"), ("draft", "save an answer without submitting")):
        p = sub.add_parser(name, parents=parents, help=help_)
        p.add_argument("ref")
        tg = p.add_mutually_exclusive_group()
        tg.add_argument("--text", help="answer text (URLs become links)")
        tg.add_argument("--text-file", help="read the answer text from a file (or - for stdin)")
        p.add_argument("--file", action="append", help="file to upload; repeat for more files")
        p.add_argument("--question", help="question number when there is more than one")
        write_flags(p)
    p = sub.add_parser("unattach", parents=parents, help="remove an uploaded file from the current answer")
    p.add_argument("ref")
    p.add_argument("name", help="part of the file name")
    write_flags(p)
    p = sub.add_parser("forum", parents=parents, help="forum threads of the active session (refs t1, t2...)")
    p.add_argument("course", help="course name or code")
    p.add_argument("--session", help="session number")
    p.add_argument("--component", help="LEC or LAB")
    p.add_argument("--period", help="academic period code")
    p = sub.add_parser("thread", parents=parents, help="read a thread and its comments (refs c1, c2...)")
    p.add_argument("ref", help="ref from `bm forum`, e.g. t1")
    for name, help_ in (("comment", "post a comment in a thread (ref t1)"), ("reply", "reply to a comment (ref c1)"), ("edit", "edit your own comment (ref c1)")):
        p = sub.add_parser(name, parents=parents, help=help_)
        p.add_argument("ref")
        tg = p.add_mutually_exclusive_group()
        tg.add_argument("--text")
        tg.add_argument("--text-file", help="read text from a file (or - for stdin)")
        if name != "edit":
            p.add_argument("--file", help="attach one file")
        write_flags(p)


HANDLERS = {
    "assessments": cmd_assessments, "assessment": cmd_assessment, "submit": cmd_submit, "draft": cmd_submit,
    "unattach": cmd_unattach, "forum": cmd_forum, "thread": cmd_thread,
    "comment": cmd_comment, "reply": cmd_comment, "edit": cmd_comment,
}
