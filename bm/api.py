from concurrent.futures import ThreadPoolExecutor
from datetime import date

import httpx

from .session import AuthError, Session, refresh

SCHEDULE = "https://func-bm7-schedule-prod.azurewebsites.net/api"
COURSE = "https://apim-bm7-prod-web.azure-api.net/func-bm7-course-prod"
ASSESSMENT = "https://apim-bm7-assessment-prod.azure-api.net/func-bm7-assessment-prod"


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
