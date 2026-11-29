from datetime import date

import httpx

from .session import AuthError, Session, refresh

SCHEDULE = "https://func-bm7-schedule-prod.azurewebsites.net/api"
COURSE = "https://apim-bm7-prod-web.azure-api.net/func-bm7-course-prod"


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
