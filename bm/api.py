from concurrent.futures import ThreadPoolExecutor
from datetime import date

import httpx

from .session import AuthError, Session, refresh

SCHEDULE = "https://func-bm7-schedule-prod.azurewebsites.net/api"
COURSE = "https://apim-bm7-prod-web.azure-api.net/func-bm7-course-prod"
ASSESSMENT = "https://apim-bm7-assessment-prod.azure-api.net/func-bm7-assessment-prod"
NOTIFICATION = "https://apim-bm7-prod-web.azure-api.net/func-bm7-notification-prod"
LMS_APP_ID = "id.ac.binus.maya"


class Api:
    def __init__(self, session: Session):
        self.s = session
        self.http = httpx.Client(timeout=30)

    def _call(self, method: str, url: str, **kw):
        for attempt in range(2):
            r = self.http.request(method, url, headers=self.s.headers(), **kw)
            if r.status_code == 401 and attempt == 0:
                self.s = refresh(self.s)
                continue
            if r.status_code == 401:
                raise AuthError("BinusMaya rejected the session. Sign in again in Zen.")
            r.raise_for_status()
            return r.json()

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
