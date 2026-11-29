<div align="center">

# `bm` — BinusMaya CLI

**Your whole BinusMaya, from the terminal.**
Schedule, tasks, grades, exams, attendance, materials, forums and assessments, without opening a browser.

<a href="#install">Install</a> · <a href="#quick-start">Quick start</a> · <a href="#commands">Commands</a> · <a href="#use-it-with-an-ai-agent">AI agent</a> · <a href="#how-it-works">How it works</a>

![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![Auth](https://img.shields.io/badge/login-Microsoft%20SSO-00A4EF)
![Safe](https://img.shields.io/badge/reads-safe%20%26%20read--only-brightgreen)
![Writes](https://img.shields.io/badge/writes-preview%20%2B%20confirm-orange)

</div>

---

## Why

BinusMaya is slow to click through when all you want is "what's my next class" or "what's due this week". `bm` answers those in one line, reads everything straight from the same APIs the website uses, and never changes anything unless you explicitly ask it to.

- **Fast.** One command per answer. Parallel fetches under the hood.
- **Safe by default.** Every read-only. The handful of write commands show a preview and ask before they touch anything.
- **Scriptable.** `--json` on any command gives the raw data for pipes, `jq`, or an AI agent.
- **Portable login.** Microsoft SSO device code works in any browser, OS or terminal, or import an existing Zen/Firefox session.

---

## Install

```bash
uv tool install -e ~/tools/binusmaya-cli
```

Needs Python 3.11+. Dependencies (`httpx`, `pycryptodome`, `cramjam`) are installed for you.

---

## Quick start

```bash
bm login              # sign in with your BINUS Microsoft account (device code)
bm                    # today's classes
bm next               # the class happening now, or the next one
bm tasks              # everything due, soonest first
bm grades             # score breakdown per course
```

That's the whole loop. Everything below is the same idea for the rest of BinusMaya.

---

## Commands

### Sign in

| Command | What it does |
|---|---|
| `bm login` | Sign in with BINUS Microsoft SSO (device code, any browser) |
| `bm login --status` | Show the current user and how long the tokens last |
| `bm login --from-browser [zen\|firefox\|librewolf\|floorp]` | Import an existing browser session |
| `bm login --paste` | Import a `persist:lms` value pasted from browser DevTools |
| `bm logout` | Clear the cached session and refs |

### Schedule

| Command | What it does |
|---|---|
| `bm` | Today's classes |
| `bm tomorrow` · `bm day fri` · `bm day 2026-12-01` | A specific day |
| `bm week [start] [--days N]` | A week, or any span of days |
| `bm month [YYYY-MM]` | A whole month |
| `bm next` | The ongoing or next class |

### Coursework

| Command | What it does |
|---|---|
| `bm tasks` | Open to-do items, soonest due first |
| `bm tasks --overdue` | Past-due items |
| `bm tasks --type assessment\|forum\|document\|link [--course NAME] [--attendance] [--all]` | Filter the to-do list |
| `bm courses [--period 2610]` | Your classes for a period |
| `bm grades [--period 2520]` | Score breakdown per course, with weighted progress |
| `bm exams [--upcoming]` | Mid and final exam date, time, room, seat, attendance |
| `bm attendance [--course NAME [--component LEC\|LAB]]` | Absences vs limit; `--course` lists each session |

### Materials

| Command | What it does |
|---|---|
| `bm materials NAME [--session N \| --list] [--component LEC\|LAB]` | Files, links and forum of a session |
| `bm materials NAME --session 3,5-7\|all --download [--out DIR]` | Save the files to `~/Downloads/bm/<course>/S<NN> <topic>/` |

`--session` takes a single number, a list or range like `3,5-7`, or `all`. Downloads fetch a fresh signed link per file and write a `links.txt` for any web links. Re-running skips files you already have, and nothing is marked as "opened".

### Forums and announcements

| Command | What it does |
|---|---|
| `bm notifications [-n 20] [--unread] [--other]` | LMS notifications, newest first |
| `bm announcements [ID]` | List, or read one (does not mark it read) |
| `bm assessments [--course NAME]` | Open assessments, refs `a1`, `a2`... |
| `bm assessment a1` | Instructions, your answer, attempts and feedback |
| `bm forum COURSE [--session N]` | Threads of the active forum session, refs `t1`, `t2`... |
| `bm thread t1` | A thread's text and comments, refs `c1`, `c2`... |
| `bm periods` | List academic periods |

### Everywhere

| Flag | What it does |
|---|---|
| `bm <cmd> --json` | Raw API data (works before or after the subcommand) |
| `bm <cmd> --no-color` | No ANSI colors (also respects `NO_COLOR`) |
| `bm --version` | Print the version |

---

## Write commands

These are the only commands that change anything. Each one prints exactly what it will do and asks `Proceed? [y/N]`. Use `--dry-run` to send nothing, or `-y` to skip the question (required when stdin is not a terminal).

```bash
bm submit a1 --file report.pdf [--file more.zip] [--text "..." | --text-file answer.md]
bm draft a1 --text "..."              # save without submitting (--text-file - reads stdin)
bm unattach a1 report                 # remove an uploaded file from the current answer
bm comment t1 --text "..." [--file x] # comment in a thread
bm reply c3 --text "..."              # reply to a comment
bm edit c3 --text "..."               # edit your own comment
```

`submit` refuses what it should not touch: objective quizzes, group work, timed assessments and exams (starting one starts the timer), assessments not open yet, closed deadlines without late submission, and no attempts left. A new attempt on an assessment you already submitted replaces the earlier one for scoring.

> **Refs** (`a1`, `t1`, `c1`) live in `~/.cache/bm/refs.json` and change every time you list again. Always check the course and title in the preview before you confirm.

---

## Use it with an AI agent

`bm` is built to be driven by an AI coding agent or assistant. Everything speaks `--json`, reads are safe to run freely, and writes stop for confirmation. Paste the prompt below into your agent (Claude Code, Codex, Cursor, a custom tool-calling loop, anything with shell access) so it knows the rules:

```text
You can use the `bm` CLI to read my BinusMaya (BINUS university LMS): schedule,
tasks, grades, exams, attendance, materials, forums and assessments.

Rules:
- Read commands are safe. Run them freely to answer my questions. Add `--json`
  to any command to get machine-readable output instead of the pretty table,
  e.g. `bm tasks --json`, `bm grades --json`, `bm week --days 7 --json`.
- To find something, start with `bm tasks`, `bm week`, `bm courses`, `bm grades`,
  `bm exams`, or `bm attendance`. Use `bm <cmd> --help` if unsure of a flag.
- Course names are fuzzy: `bm materials compilation` matches "Compilation
  Techniques". Add `--component LEC` or `--component LAB` to disambiguate.
- Lists create short refs (a1, t1, c1) that are reused by detail/write commands
  and change each time you list, so re-list right before you act on one.
- NEVER run a write command without showing me the exact command first and
  getting my explicit OK. Write commands are: submit, draft, unattach, comment,
  reply, edit. They change my real academic records. When I do approve one,
  prefer `--dry-run` first, then add `-y` only on the final confirmed run.
- To download lecture files: `bm materials "<course>" --session <N|range|all>
  --download`. Files land in ~/Downloads/bm/. This is read-only and safe.
- If a command says "not signed in" or "session expired", tell me to run
  `bm login` myself. Do not try to log in or handle my credentials.
- Never call BinusMaya endpoints directly or try to modify attendance; only use
  the `bm` commands above.

Example tasks you can do for me:
- "What's due this week?" -> `bm tasks --json`, filter by due date, summarize.
- "Download all Compilation Techniques slides." -> `bm materials compilation
  --session all --download`.
- "Am I close to the absence limit anywhere?" -> `bm attendance --json`.
```

Because reads are side-effect free and writes are gated, an agent can explore freely without risk, and you stay in control of anything that changes your records.

---

## How it works

- **`bm login`** uses the Microsoft Entra ID OAuth 2.0 device code flow (`https://microsoft.com/devicelogin`), exchanges the Azure AD token at `identity/AccessAndRefreshToken/AzureAD`, fetches your role via `profile/UserProfile`, and caches the session in `~/.config/bm/session.json` (mode `600`).
- **`bm login --from-browser`** reads `persist:lms` from Zen/Firefox/LibreWolf/Floorp local storage for `lms.binus.ac.id` (snappy-compressed, encrypted by redux-persist with the passphrase from the public LMS bundle). **`bm login --paste`** accepts the same `persist:lms` value pasted from any browser's DevTools.
- **`bm logout`** deletes `~/.config/bm/session.json` and `~/.cache/bm/refs.json`.
- The access token lasts about 24 h and the refresh token 7 days. The CLI refreshes automatically through `identity/AccessAndRefreshToken/Refresh` when needed. If both expire, run `bm login`.

<details>
<summary><b>Endpoints used</b></summary>

| Command | Endpoint |
|---|---|
| day | `POST func-bm7-schedule-prod/api/Schedule/Date-v1/Y-M-D` body `{"roleActivity": []}` |
| week, month | `POST .../Schedule/Month-v1/Y-M-1` |
| tasks | `GET apim-bm7-prod-web/func-bm7-course-prod/Widget/ToDo?type=upcoming\|outdated` |
| next | `GET .../ClassSession/OngoingUpcoming/StudentAndLecturer2` |
| periods | `GET .../AcademicPeriod/Student` |
| courses | `GET .../Course/Period/{p}/ClassComponentList/Student`, then `.../Component/{comp}/LastUpdatedDate/Student` (class ids), then `.../ClassSession/Class/{id}/Student` |
| grades | `POST .../Gradebook/GetGrade` body `{academicPeriod, crseId, binusianId}` (the path the LMS uses for RS1) |
| exams | `POST apim-bm7-assessment-prod/func-bm7-assessment-prod/ExamPass/GetExamScheduleScoring` body `{binusianID: [..], academicPeriod, academicCareer, classNumber, examType: MID\|FIN}` |
| attendance | `POST .../Attendance/Student/Class/FlexibleSsrComponents` body `{acadPeriod, ssrComponents}`; per session `GET .../SessionAttendance/Class/{id}/Student` |
| materials | sessions from `GET .../ClassSession/Class/{id}/Student`, then `GET .../ClassSession/Session/{sessionId}/Resource/Student?isWeb=true`, then `GET .../ClassSession/{sessionId}/Session/Resource/{id}` per file for a fresh signed link (does not mark it opened) |
| notifications | `POST apim-bm7-prod-web/func-bm7-notification-prod/Notification/Get/version/V20220222` body `{continuationToken, senderAppId: "id.ac.binus.maya", isOther}`; `GET .../Notification/UnreadCounter/id.ac.binus.maya` |
| announcements | `GET .../Announcements/PageSize/{n}/PageNumber/1`; detail `GET .../Announcements/NoRead/{id}` |
| assessments | `GET assessment/Assessment/ClassId/{class}/ClassSessionContent/{csc}/Opening/Platform/Web` (detail); `GET .../ClassId/{class}/Assessment/{id}/Question/Answer/Review/{versionId}` (questions and your answer); `GET .../Feedback/Personalized/{personalizedId}` (attempts) |
| submit | `POST .../Assessment/{id}/Personalized/{pid}/StartAttempt/V20241023` `{}`, `POST .../Class/{class}/Assessment/{id}/StartAnswer` `{versionId, questionId}`, `POST .../Assessment/InitAnswerUpload` (gives a SAS URL), PUT 4 MiB blocks `&comp=block&blockid=` then `&comp=blocklist`, `POST .../Assessment/FinishAnswerUpload/V20221024` `status: publish`, `POST .../Answer/Save/Individual` `isDraft: true`, `POST .../Assessment/{id}/Answer/Submit` |
| forum | `POST forum/Thread/Class/{class}/Session/{session}/Paging/1` `{TotalDataPerPage}`; `GET forum/Forum/{class}/Thread/{thread}`; `POST forum/Comment` `{forumId: class, parentId: thread, continuousToken}`; `POST forum/Reply` `{forumId, parentId: comment}` |
| comment, reply, edit | `POST forum/Comment/Post` multipart `json={parentId, quoteId, quoteText, commentType: Comment\|Reply, commentText}` + optional `file`; `POST forum/Comment/Update` `{id, commentText}` |

Notes:
- Codes inferred from live data: session `isAttend` 1 = present, 2 = absent, 0 = not yet held; resource `progressStatus` 2 = done, 1 = opened, 0 = not opened. Material and attachment URLs are signed blob links and can expire.
- Masked threads hide other students' posts until you post. The forum service sometimes throttles (Cosmos 429 inside a 400); `bm` retries up to 3 times.
- `binusianId` is the person code (`BN...`) from the stored session. In exam rows, `examShift` is the end time.
- Every call needs the role headers `rOId`, `academicCareer`, `institution`, `roleName`, `roleId`.
- The ToDo `outdated` list means the class session has passed, not the deadline, so open assessments and forums can appear there. `bm tasks` merges both lists and splits them by due time.

</details>
