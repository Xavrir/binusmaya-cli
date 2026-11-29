# bm: BinusMaya CLI

Command line client for BinusMaya. Sign in once with `bm login` (Microsoft SSO device code — works in any browser, OS, or terminal), or import an existing Zen/Firefox session with `bm login --from-browser`.

```
bm login              # sign in with BINUS Microsoft SSO (device code)
bm login --status     # show current user and token lifetimes
bm login --from-browser [zen|firefox|librewolf|floorp]
bm login --paste      # import persist:lms pasted from browser DevTools
bm logout             # clear cached session and refs
bm                    # today's classes
bm tomorrow | bm day fri | bm day 2026-12-01
bm week [start] [--days N]
bm month [YYYY-MM]
bm next               # ongoing or next class
bm tasks              # open to-do items, sorted by due time
bm tasks --overdue    # past-due items
bm tasks --type assessment|forum|document|link [--course NAME] [--attendance] [--all]
bm courses [--period 2610]
bm grades [--period 2520]   # score breakdown per course, with weighted progress
bm exams [--upcoming]       # mid and final exam date, time, room, seat, attendance
bm attendance [--course NAME [--component LEC|LAB]]   # absences vs limit; --course lists each session
bm materials NAME [--session N | --list] [--component LEC|LAB]   # files, links, forum of the next session
bm materials NAME --session 3,5-7|all --download [--out DIR]     # save files to ~/Downloads/bm/<course>/S<NN> <topic>/
bm notifications [-n 20] [--unread] [--other]
bm announcements [ID]       # list, or read one (does not mark it as read)
bm assessments [--course NAME]        # open assessments, refs a1, a2...
bm assessment a1                      # instructions, your answer, attempts and feedback
bm forum COURSE [--session N]         # threads of the active forum session, refs t1, t2...
bm thread t1                          # thread text and comments, refs c1, c2...
bm periods
bm <cmd> --json       # raw API data (also works before the subcommand)
bm <cmd> --no-color   # disable ANSI colors (also respects NO_COLOR)
bm --version
```

## Write commands

They show exactly what they will do and ask `Proceed? [y/N]`. `--dry-run` sends nothing; `-y` skips the question (needed when stdin is not a terminal).

```
bm submit a1 --file report.pdf [--file more.zip] [--text "..." | --text-file answer.md]
bm draft a1 --text "..."              # save without submitting (--text-file - reads stdin)
bm unattach a1 report                 # remove an uploaded file from the current answer
bm comment t1 --text "..." [--file x] # comment in a thread
bm reply c3 --text "..."              # reply to a comment
bm edit c3 --text "..."               # edit your own comment
```

Submit refuses: objective quizzes, group work, timed assessments and exams (starting one starts the timer), assessments not open yet, closed deadlines without late submission, and no attempts left. A new attempt on an assessment you already submitted replaces the earlier one for scoring.

Refs (`a1`, `t1`, `c1`) live in `~/.cache/bm/refs.json` and change each time you list again, so check the course and title in the preview.

## How it works

- `bm login`: uses Microsoft Entra ID OAuth 2.0 device code flow (`https://microsoft.com/devicelogin`), exchanges the Azure AD token at `identity/AccessAndRefreshToken/AzureAD`, fetches your role via `profile/UserProfile`, and caches the session in `~/.config/bm/session.json` (mode `600`).
- `bm login --from-browser`: reads `persist:lms` from Zen/Firefox/LibreWolf/Floorp local storage for `lms.binus.ac.id` (snappy-compressed, encrypted by redux-persist with the passphrase from the public LMS bundle). `bm login --paste` accepts the same `persist:lms` value pasted from any browser's DevTools.
- `bm logout`: deletes `~/.config/bm/session.json` and `~/.cache/bm/refs.json`.
- The access token lasts about 24 h and the refresh token 7 days. The CLI refreshes automatically through `identity/AccessAndRefreshToken/Refresh` when needed. If both expire, run `bm login`.

## Endpoints used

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

Codes inferred from live data: session `isAttend` 1 = present, 2 = absent, 0 = not yet held; resource `progressStatus` 2 = done, 1 = opened, 0 = not opened. Material and attachment URLs are signed blob links and can expire.

| assessments | `GET assessment/Assessment/ClassId/{class}/ClassSessionContent/{csc}/Opening/Platform/Web` (detail); `GET .../ClassId/{class}/Assessment/{id}/Question/Answer/Review/{versionId}` (questions and your answer); `GET .../Feedback/Personalized/{personalizedId}` (attempts) |
| submit | `POST .../Assessment/{id}/Personalized/{pid}/StartAttempt/V20241023` `{}`, `POST .../Class/{class}/Assessment/{id}/StartAnswer` `{versionId, questionId}`, `POST .../Assessment/InitAnswerUpload` (gives a SAS URL), PUT 4 MiB blocks `&comp=block&blockid=` then `&comp=blocklist`, `POST .../Assessment/FinishAnswerUpload/V20221024` `status: publish`, `POST .../Answer/Save/Individual` `isDraft: true`, `POST .../Assessment/{id}/Answer/Submit` |
| forum | `POST forum/Thread/Class/{class}/Session/{session}/Paging/1` `{TotalDataPerPage}`; `GET forum/Forum/{class}/Thread/{thread}`; `POST forum/Comment` `{forumId: class, parentId: thread, continuousToken}`; `POST forum/Reply` `{forumId, parentId: comment}` |
| comment, reply, edit | `POST forum/Comment/Post` multipart `json={parentId, quoteId, quoteText, commentType: Comment\|Reply, commentText}` + optional `file`; `POST forum/Comment/Update` `{id, commentText}` |

Masked threads hide other students' posts until you post. The forum service sometimes throttles (Cosmos 429 inside a 400); `bm` retries up to 3 times.

`binusianId` is the person code (`BN...`) from the stored session. In exam rows, `examShift` is the end time.

Every call needs the role headers `rOId`, `academicCareer`, `institution`, `roleName`, `roleId`.

The ToDo `outdated` list means the class session has passed, not the deadline, so open assessments and forums can appear there. `bm tasks` merges both lists and splits them by due time.

## Install

```
uv tool install -e ~/tools/binusmaya-cli
```
