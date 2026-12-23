import base64
import json
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import httpx

from .session import AuthError, Session, refresh

FORUM = "https://apim-bm7-prod-web.azure-api.net/func-bm7-forum-prod"
BLOCK_SIZE = 4 * 1024 * 1024  # same block size as the web uploader


class ApiError(RuntimeError):
    pass

SCHEDULE = "https://func-bm7-schedule-prod.azurewebsites.net/api"
COURSE = "https://apim-bm7-prod-web.azure-api.net/func-bm7-course-prod"
ASSESSMENT = "https://apim-bm7-assessment-prod.azure-api.net/func-bm7-assessment-prod"
NOTIFICATION = "https://apim-bm7-prod-web.azure-api.net/func-bm7-notification-prod"
LMS_APP_ID = "id.ac.binus.maya"


class Api:
    def __init__(self, session: Session):
        self.s = session
        self.http = httpx.Client(timeout=30)
        self._refresh_lock = threading.Lock()

    def _refresh(self, stale_token: str) -> None:
        # _map runs calls in parallel; only the first 401 may spend the rotating refresh token.
        with self._refresh_lock:
            if self.s.token == stale_token:
                self.s = refresh(self.s)

    def _call(self, method: str, url: str, headers: dict | None = None, **kw):
        refreshed = False
        throttles = 0
        while True:
            with self._refresh_lock:
                h = self.s.headers()
                sent_token = self.s.token
            if "files" in kw:
                h.pop("Content-Type", None)
            h.update(headers or {})
            r = self.http.request(method, url, headers=h, **kw)
            if r.status_code == 401 and not refreshed:
                self._refresh(sent_token)
                refreshed = True
                continue
            if r.status_code == 401:
                raise AuthError("BinusMaya rejected the session. Run `bm login` to sign in again.")
            # The forum's Cosmos DB throttles with a 400 that wraps a 429 and says no changes were made.
            throttled = r.status_code == 429 or (r.status_code == 400 and "TooManyRequests" in r.text[:300])
            if throttled and throttles < 3:
                throttles += 1
                time.sleep(2 * throttles)
                continue
            if not 200 <= r.status_code < 300:
                raise ApiError(f"{r.status_code} {r.text[:300].strip()}")
            if not r.content:
                return None
            try:
                return r.json()
            except ValueError:
                return r.text

    @staticmethod
    def _d(d: date) -> str:
        # The app sends unpadded month and day.
        return f"{d.year}-{d.month}-{d.day}"

    def day(self, d: date) -> list[dict]:
        data = self._call("POST", f"{SCHEDULE}/Schedule/Date-v1/{self._d(d)}", json={"roleActivity": []})
        return (data or {}).get("Schedule") or []

    def month(self, d: date) -> list[dict]:
        data = self._call("POST", f"{SCHEDULE}/Schedule/Month-v1/{self._d(d.replace(day=1))}", json={"roleActivity": []})
        items = []
        for day in data or []:
            items += day.get("Schedule") or []
        return items

    def todo(self, kind: str) -> list[dict]:
        return (self._call("GET", f"{COURSE}/Widget/ToDo", params={"type": kind}) or {}).get("data") or []

    def next_class(self) -> list[dict]:
        return (self._call("GET", f"{COURSE}/ClassSession/OngoingUpcoming/StudentAndLecturer2") or {}).get("data") or []

    def periods(self) -> list[dict]:
        return self._call("GET", f"{COURSE}/AcademicPeriod/Student") or []

    def running_period(self) -> str:
        for p in self.periods():
            if p.get("isRunningPeriod"):
                return p["academicPeriod"]
        raise AuthError("no running academic period found")

    def _map(self, fn, items):
        with ThreadPoolExecutor(max_workers=6) as pool:
            return list(pool.map(fn, items))

    def classes(self, period: str) -> list[dict]:
        comps = self._call("GET", f"{COURSE}/Course/Period/{period}/ClassComponentList/Student") or []
        ids = []
        for rows in self._map(
            lambda comp: self._call("GET", f"{COURSE}/Course/Period/{period}/Component/{comp}/LastUpdatedDate/Student") or [],
            comps,
        ):
            ids += [r["classId"] for r in rows if r["classId"] not in ids]
        details = self._map(lambda cid: self._call("GET", f"{COURSE}/ClassSession/Class/{cid}/Student"), ids)
        out = []
        for cid, d in zip(ids, details):
            d = {k: v for k, v in (d or {}).items() if k not in ("sessions", "lecturers")}
            d["classId"] = cid
            out.append(d)
        return sorted(out, key=lambda c: (c.get("courseTitleEn") or "", c.get("ssrComponent") or ""))

    def grade(self, period: str, crse_id: str) -> dict:
        body = {"academicPeriod": period, "crseId": crse_id, "binusianId": self.s.person_code}
        return self._call("POST", f"{COURSE}/Gradebook/GetGrade", json=body) or {}

    def exams(self, cls: dict, exam_type: str) -> dict:
        body = {
            "binusianID": [self.s.person_code],
            "academicPeriod": cls["academicPeriod"],
            "academicCareer": cls["academicCareer"],
            "classNumber": cls["classNumber"],
            "examType": exam_type,
        }
        rows = self._call("POST", f"{ASSESSMENT}/ExamPass/GetExamScheduleScoring", json=body) or []
        return rows[0] if rows else {}

    def attendance_summary(self, period: str) -> list[dict]:
        comps = self._call("GET", f"{COURSE}/Course/Period/{period}/ClassComponentList/Student") or []
        body = {"acadPeriod": period, "ssrComponents": comps}
        return self._call("POST", f"{COURSE}/Attendance/Student/Class/FlexibleSsrComponents", json=body) or []

    def session_attendance(self, class_id: str) -> dict:
        return self._call("GET", f"{COURSE}/SessionAttendance/Class/{class_id}/Student") or {}

    def class_detail(self, class_id: str) -> dict:
        return self._call("GET", f"{COURSE}/ClassSession/Class/{class_id}/Student") or {}

    def session_resources(self, session_id: str) -> dict:
        return self._call("GET", f"{COURSE}/ClassSession/Session/{session_id}/Resource/Student", params={"isWeb": "true"}) or {}

    def resource_detail(self, session_id: str, resource_id: str) -> dict:
        # The session listing carries stale signed blob URLs; this detail call signs a fresh one
        # and, unlike the web viewer's follow-up POST, does not mark the resource as opened.
        return self._call("GET", f"{COURSE}/ClassSession/{session_id}/Session/Resource/{resource_id}") or {}

    def download(self, url: str, dest: Path, expect: int = 0) -> int:
        dest.parent.mkdir(parents=True, exist_ok=True)
        size = 0
        part: Path | None = None
        try:
            with self.http.stream("GET", url, timeout=120) as r:
                if not 200 <= r.status_code < 300:
                    raise ApiError(f"download failed ({r.status_code}) for {dest.name}")
                with tempfile.NamedTemporaryFile(
                    dir=dest.parent, prefix=f".{dest.name}.", suffix=".part", delete=False
                ) as f:
                    part = Path(f.name)
                    for chunk in r.iter_bytes(BLOCK_SIZE):
                        f.write(chunk)
                        size += len(chunk)
            if expect and size != expect:
                raise ApiError(f"download size mismatch for {dest.name} (got {size} bytes, expected {expect})")
            part.replace(dest)
            part = None
        finally:
            if part is not None:
                part.unlink(missing_ok=True)
        return size

    def notifications(self, limit: int, other: bool = False) -> list[dict]:
        out, token = [], None
        while len(out) < limit:
            body = {"continuationToken": token, "senderAppId": LMS_APP_ID, "isOther": other}
            data = self._call("POST", f"{NOTIFICATION}/Notification/Get/version/V20220222", json=body) or {}
            out += data.get("notifications") or []
            token = data.get("continuationToken")
            if not token or not data.get("notifications"):
                break
        return out[:limit]

    def unread_counter(self) -> dict:
        return self._call("GET", f"{NOTIFICATION}/Notification/UnreadCounter/{LMS_APP_ID}") or {}

    def announcements(self, size: int = 50) -> list[dict]:
        return (self._call("GET", f"{NOTIFICATION}/Announcements/PageSize/{size}/PageNumber/1") or {}).get("announcements") or []

    def announcement(self, ann_id: str) -> dict:
        # NoRead returns the detail without marking it as read.
        return self._call("GET", f"{NOTIFICATION}/Announcements/NoRead/{ann_id}") or {}

    # Assessments (read)

    def open_assessment(self, class_id: str, csc_id: str) -> dict:
        return self._call("GET", f"{ASSESSMENT}/Assessment/ClassId/{class_id}/ClassSessionContent/{csc_id}/Opening/Platform/Web") or {}

    def assessment_questions(self, class_id: str, assessment_id: str, version_id: str) -> dict:
        return self._call("GET", f"{ASSESSMENT}/ClassId/{class_id}/Assessment/{assessment_id}/Question/Answer/Review/{version_id}") or {}

    def assessment_feedback(self, class_id: str, assessment_id: str, personalized_id: str) -> list[dict]:
        return self._call("GET", f"{ASSESSMENT}/ClassId/{class_id}/Assessment/{assessment_id}/Feedback/Personalized/{personalized_id}") or []

    def class_assessments(self, class_id: str) -> list[dict]:
        sessions = self.class_detail(class_id).get("sessions") or []
        res = self._map(lambda s: (s, self.session_resources(s["id"])), sessions)
        out = []
        for s, r in res:
            for x in r.get("resources") or []:
                if x.get("isAssessment") or (x.get("resourceType") or "").lower() == "assessment":
                    out.append({"classId": class_id, "cscId": x["id"], "name": x.get("name"),
                                "sessionNumber": s.get("classSessionNumber"), "sessionId": s["id"]})
        return out

    # Assessments (write)

    def start_attempt(self, assessment_id: str, personalized_id: str):
        return self._call("POST", f"{ASSESSMENT}/Assessment/{assessment_id}/Personalized/{personalized_id}/StartAttempt/V20241023", json={})

    def start_answer(self, class_id: str, assessment_id: str, version_id: str, question_id: str):
        return self._call("POST", f"{ASSESSMENT}/Class/{class_id}/Assessment/{assessment_id}/StartAnswer",
                          json={"versionId": version_id, "questionId": question_id})

    def upload_answer_file(self, path: Path, *, class_id, assessment_id, question_id, version_id, answer_id, progress=None) -> dict:
        ext = path.suffix.lstrip(".")
        init = self._call("POST", f"{ASSESSMENT}/Assessment/InitAnswerUpload", json={
            "assessmentId": assessment_id, "questionId": question_id, "fileName": path.name, "type": ext,
            "size": path.stat().st_size / 1e3, "assessmentPersonalizedVersionId": version_id, "classId": class_id,
        })
        finish = {"resourceId": init["resourceId"], "contentAddress": init["contentAddress"], "versionId": version_id,
                  "answerId": answer_id, "classId": class_id, "assessmentId": assessment_id}
        try:
            self._put_blob(init["uploadUrl"], path, progress)
        except Exception:
            self._call("POST", f"{ASSESSMENT}/Assessment/FinishAnswerUpload/V20221024", json={**finish, "status": "failed"})
            raise
        self._call("POST", f"{ASSESSMENT}/Assessment/FinishAnswerUpload/V20221024", json={**finish, "status": "publish"})
        return init

    def _put_blob(self, sas_url: str, path: Path, progress=None) -> None:
        size = path.stat().st_size
        stamp = str(int(time.time() * 1000))[6:]
        ids = []
        with path.open("rb") as f, httpx.Client(timeout=120) as blob:
            i = 0
            while True:
                chunk = f.read(BLOCK_SIZE)
                if not chunk and i > 0:
                    break
                block_id = base64.b64encode(f"{stamp}{i:05d}".encode()).decode()
                r = blob.put(f"{sas_url}&comp=block&blockid={block_id}", content=chunk,
                             headers={"x-ms-blob-type": "BlockBlob", "content-type": "application/octet-stream"})
                if not 200 <= r.status_code < 300:
                    raise ApiError(f"upload failed ({r.status_code}) for {path.name}")
                ids.append(block_id)
                i += 1
                if progress:
                    progress(min(i * BLOCK_SIZE, size), size)
                if not chunk:
                    break
            body = '<?xml version="1.0" encoding="utf-8"?><BlockList>' + "".join(f"<Latest>{b}</Latest>" for b in ids) + "</BlockList>"
            r = blob.put(f"{sas_url}&comp=blocklist", content=body,
                         headers={"content-type": "text/plain", "x-ms-blob-content-type": "application/octet-stream"})
            if not 200 <= r.status_code < 300:
                raise ApiError(f"upload failed ({r.status_code}) for {path.name}")

    def save_answer(self, *, class_id, question_id, version_id, text_html: str):
        return self._call("POST", f"{ASSESSMENT}/Answer/Save/Individual", json={
            "questionId": question_id, "text": text_html, "isDraft": True,
            "versionId": version_id, "classId": class_id, "platform": "web",
        })

    def delete_answer_file(self, *, class_id, assessment_id, personalized_id, version_id, question_id, content_address):
        return self._call("POST", f"{ASSESSMENT}/AssessmentAnswer/Delete/AttachmentDraft/V20221107", json={
            "assessmentPersonalizedId": personalized_id, "contentAddress": content_address, "versionId": version_id,
            "questionId": question_id, "classId": class_id, "assessmentId": assessment_id,
        })

    def submit_answer(self, *, class_id, assessment_id, personalized_id):
        return self._call("POST", f"{ASSESSMENT}/Assessment/{assessment_id}/Answer/Submit", json={
            "assessmentPersonalizedId": personalized_id, "sessionId": "", "classId": class_id,
            "platform": "web", "isAutoSubmit": False,
        })

    # Forum

    @staticmethod
    def _forum_headers(class_id: str, session_id: str) -> dict:
        # The web client copies classId and sessionId into headers; without them /Comment says "Thread is null".
        return {"classId": class_id, "sessionId": session_id}

    def forum_session_info(self, session_id: str) -> dict:
        return self._call("GET", f"{COURSE}/Forum/Session/{session_id}/Info") or {}

    def forum_threads(self, class_id: str, session_id: str, page: int = 1, size: int = 20) -> dict:
        return self._call("POST", f"{FORUM}/Thread/Class/{class_id}/Session/{session_id}/Paging/{page}",
                          json={"TotalDataPerPage": size}) or {}

    def forum_thread(self, class_id: str, thread_id: str) -> dict:
        return self._call("GET", f"{FORUM}/Forum/{class_id}/Thread/{thread_id}", params={"originMultiClassId": "null"}) or {}

    def forum_comments(self, class_id: str, thread_id: str, limit: int = 200) -> list[dict]:
        # Without forumId (= classId) the service answers "Thread is null".
        return self._paged(f"{FORUM}/Comment", {"forumId": class_id, "parentId": thread_id, "sortBy": "Oldest"}, "comments", limit)

    def forum_replies(self, class_id: str, comment_id: str, limit: int = 200) -> list[dict]:
        return self._paged(f"{FORUM}/Reply", {"forumId": class_id, "parentId": comment_id}, "replies", limit)

    def _paged(self, url: str, body: dict, key: str, limit: int) -> list[dict]:
        out, token = [], ""
        while len(out) < limit:
            data = self._call("POST", url, json={**body, "continuousToken": token}) or {}
            items = data.get(key) or []
            out += items
            token = data.get("continuousToken")
            if not token or not items:
                break
        return out

    def forum_post(self, *, class_id, session_id, parent_id, text_html, comment_type="Comment", file: Path | None = None):
        payload = {"parentId": parent_id, "quoteId": "", "quoteText": "", "commentType": comment_type, "commentText": text_html}
        files = {"json": (None, json.dumps(payload))}
        if file:
            files["file"] = (file.name, file.read_bytes())
        return self._call("POST", f"{FORUM}/Comment/Post", headers=self._forum_headers(class_id, session_id), files=files)

    def forum_update(self, *, class_id, session_id, comment_id, text_html):
        return self._call("POST", f"{FORUM}/Comment/Update", headers=self._forum_headers(class_id, session_id),
                          json={"id": comment_id, "commentText": text_html})
