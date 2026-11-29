# bm: BinusMaya CLI

Read-only command line client for BinusMaya. It reuses the session from the Zen browser, so there is no separate login.

```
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
bm periods
bm login              # re-import the session from Zen and show token lifetimes
bm --json <cmd>       # raw API data
```

## How it works

- Session: reads `persist:lms` from Zen's local storage for `lms.binus.ac.id` (snappy-compressed, encrypted by redux-persist with the passphrase from the public LMS bundle). It caches the session in `~/.config/bm/session.json` (mode 600).
- The access token lasts about 24 h and the refresh token 7 days. The CLI uses whichever source (cache or Zen) has the newer token, and refreshes through `identity/AccessAndRefreshToken/Refresh` when needed.
- If both are expired, open lms.binus.ac.id in Zen, sign in, and run `bm login`.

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

`binusianId` is the person code (`BN...`) from the stored session. In exam rows, `examShift` is the end time.

Every call needs the role headers `rOId`, `academicCareer`, `institution`, `roleName`, `roleId`.

The ToDo `outdated` list means the class session has passed, not the deadline, so open assessments and forums can appear there. `bm tasks` merges both lists and splits them by due time.

## Install

```
uv tool install -e ~/tools/binusmaya-cli
```
