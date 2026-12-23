<div align="center">

# `bm`

**BinusMaya from your terminal.**

Fast, scriptable access to your schedule, tasks, grades, exams, attendance, materials, assessments, and forums — without opening a browser.

[Installation](#installation) · [Quick start](#quick-start) · [Commands](#commands) · [Write safety](#write-commands) · [AI agents](#ai-agent-integration) · [Development](#development)

<p>
  <img src="https://img.shields.io/badge/version-0.1.0-111827?style=flat-square" alt="Version 0.1.0">
  <img src="https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/auth-Microsoft%20SSO-00A4EF?style=flat-square" alt="Microsoft SSO">
  <img src="https://img.shields.io/badge/writes-preview%20%2B%20confirm-D97706?style=flat-square" alt="Preview and confirm writes">
</p>

</div>

---

## Overview

Clicking through BinusMaya for routine checks — your next class, upcoming deadlines, or lecture slides — takes too long. `bm` turns each check into a single terminal command backed by the same web APIs the LMS uses.

- **Fast.** Parallel requests under the hood, one command per answer.
- **Safe by default.** Read commands never modify your account, mark materials as opened, or mark announcements as read. Write commands preview every change and require confirmation.
- **Scriptable.** Pass `--json` to any command for raw, machine-readable output suitable for pipes, `jq`, or AI agents.
- **Portable auth.** Sign in via Microsoft SSO device code from any browser or OS, or import an existing browser session.

---

## Installation

Requires **Python 3.11+**. Runtime dependencies (`httpx`, `pycryptodome`, `cramjam`) are installed automatically.

Using [`uv`](https://docs.astral.sh/uv/) (recommended):

```bash
uv tool install git+https://github.com/Xavrir/binusmaya-cli.git
```

Using [`pipx`](https://pipx.pypa.io/):

```bash
pipx install git+https://github.com/Xavrir/binusmaya-cli.git
```

From a local clone:

```bash
git clone https://github.com/Xavrir/binusmaya-cli.git
cd binusmaya-cli
uv tool install -e .
```

---

## Quick start

```bash
bm login              # sign in with your BINUS Microsoft account
bm                    # show today's classes
bm next               # show the ongoing or next class
bm tasks              # list open to-do items, soonest due first
bm grades             # show score breakdown per course
```

---

## Commands

### Authentication

| Command | Description |
| --- | --- |
| `bm login` | Sign in with BINUS Microsoft SSO (device code flow) |
| `bm login --status` | Show the signed-in account and remaining token lifetime |
| `bm login --from-browser [zen\|firefox\|librewolf\|floorp]` | Import an active `lms.binus.ac.id` browser session |
| `bm login --paste` | Import a `persist:lms` value pasted from browser DevTools |
| `bm logout` | Delete the cached local session and refs |

### Schedule

| Command | Description |
| --- | --- |
| `bm` | Today's classes |
| `bm tomorrow` | Tomorrow's classes |
| `bm day <YYYY-MM-DD\|mon..sun\|tomorrow>` | Classes for a specific day |
| `bm week [start] [--days N]` | Next 7 days, or a custom range |
| `bm month [YYYY-MM]` | Full month schedule |
| `bm next` | Ongoing or next upcoming class |

### Coursework

| Command | Description |
| --- | --- |
| `bm tasks` | Open to-do items, soonest due first |
| `bm tasks --overdue` | Past-due items |
| `bm tasks --type assessment\|forum\|document\|link [--course NAME] [--attendance] [--all]` | Filter to-do items |
| `bm courses [--period 2610]` | Classes for the current or given period |
| `bm grades [--period 2520]` | Score breakdown per course with weighted progress |
| `bm exams [--upcoming]` | Mid and final exam dates, times, rooms, seats, and attendance |
| `bm attendance [--course NAME [--component LEC\|LAB]]` | Absences against limits (`--course` lists each session) |
| `bm periods` | List academic periods |

### Materials

| Command | Description |
| --- | --- |
| `bm materials NAME [--session N \| --list] [--component LEC\|LAB]` | List session files, links, and forum info |
| `bm materials NAME --session 3,5-7\|all --download [--out DIR]` | Download session files to `~/Downloads/bm/<course>/S<NN> <topic>/` |

`--session` accepts a single number, a list or range such as `3,5-7`, or `all`. Downloads fetch a fresh signed URL for each file, write web links to `links.txt`, avoid overwriting colliding filenames, verify expected file sizes, and skip files already on disk. Nothing is marked as opened.

### Assessments, forums, and updates

| Command | Description |
| --- | --- |
| `bm notifications [-n 20] [--unread] [--other]` | LMS notifications, newest first |
| `bm announcements [ID]` | List announcements, or read one without marking it read |
| `bm assessments [--course NAME]` | List open assessments (creates refs `a1`, `a2`, ...) |
| `bm assessment <ref>` | Show instructions, current answer, attempts, and feedback |
| `bm forum COURSE [--session N]` | List threads for the active forum session (creates refs `t1`, `t2`, ...) |
| `bm thread <ref>` | Read a thread, comments, and replies (creates refs `c1`, `c2`, ...) |

### Global flags

| Flag | Description |
| --- | --- |
| `--json` | Emit raw JSON (works before or after the subcommand) |
| `--no-color` | Disable ANSI colors (also respects `NO_COLOR`) |
| `-V`, `--version` | Print the installed version |

---

## Write commands

Only six commands change remote data. Each prints a preview of the planned action and prompts `Proceed? [y/N]` before sending anything. Pass `--dry-run` to preview without sending, or `-y` / `--yes` to skip the prompt (required in non-interactive shells). `--text` and `--text-file` are mutually exclusive.

```bash
bm submit a1 --file report.pdf [--file more.zip] [--text "..." | --text-file answer.md]
bm draft a1 --text "..."              # save without submitting (--text-file - reads stdin)
bm unattach a1 report                 # remove an uploaded file from the current answer
bm comment t1 --text "..." [--file x] # post a comment in a thread
bm reply c3 --text "..."              # reply to a comment
bm edit c3 --text "..."               # edit your own comment
```

`bm submit` refuses actions that should not run unattended: objective quizzes, group work, timed assessments and exams (opening one starts the timer), assessments not yet open, closed deadlines without late submission, and attempts with none remaining. On multi-question assessments, submitting warns if other questions have no saved answer yet because submission finalizes the whole assessment.

> **Note on refs:** Short refs (`a1`, `t1`, `c1`) are stored in `~/.cache/bm/refs.json` and refreshed whenever you run a listing command (including with `--json`). Always verify the course and title in the confirmation preview before proceeding.

---

## AI agent integration

Because every command supports `--json`, reads have no side effects, and writes are gated behind previews and confirmation, `bm` works cleanly with coding agents and tool-calling assistants.

<details>
<summary><b>Copyable agent instructions</b></summary>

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

</details>

---

## Authentication and security

- **Device code login (`bm login`)** uses Microsoft Entra ID OAuth 2.0 device authorization, exchanges the token for a BinusMaya session, resolves your active role, and writes credentials atomically to `~/.config/bm/session.json` with restrictive permissions (`0600`).
- **Browser import (`--from-browser` / `--paste`)** reads the existing `persist:lms` storage entry for `lms.binus.ac.id` from Zen, Firefox, LibreWolf, or Floorp (or from stdin/paste for any other browser).
- **Token lifetime:** Access tokens last roughly 24 hours and refresh tokens last 7 days. `bm` refreshes expired access tokens automatically. Run `bm login` again once both expire.
- **Logout (`bm logout`)** deletes your local session file and cached refs. It does not sign you out of Microsoft or BinusMaya in your browser.
- **No password handling:** `bm` never prompts for or stores your password.

---

## Development

```bash
git clone https://github.com/Xavrir/binusmaya-cli.git
cd binusmaya-cli
uv tool install -e .
python -m unittest discover -v
```

### Project layout

```text
bm/
  cli.py      # CLI parser, schedule/course/materials/notifications commands
  learn.py    # Assessments, forums, and confirmed write commands
  api.py      # HTTP client, retries, uploads, and downloads
  session.py  # Microsoft SSO device code login, browser import, token refresh
  refs.py     # Short ref cache (a1, t1, c1)
tests/
  test_bm.py  # Unit and regression tests
```

---

## Disclaimer

`bm` is an unofficial command-line client created for personal productivity. It is not affiliated with, endorsed by, or supported by BINUS University. Use it responsibly and keep your local session file private.
