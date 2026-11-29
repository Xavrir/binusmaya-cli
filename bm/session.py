import base64
import configparser
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import time
from dataclasses import dataclass, asdict
from pathlib import Path

import cramjam
import httpx
from Crypto.Cipher import AES

# redux-persist-transform-encrypt passphrase, public in the LMS bundle (main.*.chunk.js).
PERSIST_KEY = b"%v$4T!9CRqE_[G-="
IDENTITY = "https://apim-bm7-prod-web.azure-api.net/func-bm7-identity-prod"
# subscriptionKeyLMSBM7, public in the LMS bundle.
SUBSCRIPTION_KEY = "4fbaae42f0a1443b8d80d68cc4c24c08"
LMS_ORIGIN = "https+++lms.binus.ac.id"

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "bm"
SESSION_FILE = CONFIG_DIR / "session.json"
ZEN_DIR = Path(os.environ.get("BM_ZEN_DIR", Path.home() / ".zen"))


class AuthError(RuntimeError):
    pass


@dataclass
class Session:
    token: str
    refresh_token: str
    role_org_id: str
    academic_career: str
    institution: str
    role_name: str
    role_id: str
    name: str = ""
    person_code: str = ""
    user_id: str = ""

    def headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "rOId": self.role_org_id,
            "academicCareer": self.academic_career,
            "institution": self.institution,
            "roleName": self.role_name,
            "roleId": self.role_id,
        }


def jwt_exp(token: str) -> float:
    try:
        payload = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=="))["exp"]
    except Exception:
        return 0


def _cryptojs_decrypt(blob: str):
    raw = base64.b64decode(blob)
    if raw[:8] != b"Salted__":
        raise AuthError("unexpected persist format")
    salt, ct = raw[8:16], raw[16:]
    key_iv, prev = b"", b""
    while len(key_iv) < 48:
        prev = hashlib.md5(prev + PERSIST_KEY + salt).digest()
        key_iv += prev
    pt = AES.new(key_iv[:32], AES.MODE_CBC, key_iv[32:48]).decrypt(ct)
    return json.loads(pt[: -pt[-1]])


def _zen_profiles() -> list[Path]:
    ini = ZEN_DIR / "profiles.ini"
    profiles = []
    if ini.exists():
        cp = configparser.ConfigParser()
        cp.read(ini)
        for sec in cp.sections():
            path = cp[sec].get("Path")
            if path:
                p = ZEN_DIR / path if cp[sec].get("IsRelative", "1") == "1" else Path(path)
                profiles.append(p)
    profiles += [p for p in ZEN_DIR.glob("*") if p.is_dir() and p not in profiles]
    return profiles


def _read_local_storage(db_path: Path, key: str) -> str | None:
    # Copy first: Zen holds the database open while it runs.
    with tempfile.TemporaryDirectory() as tmp:
        for f in db_path.parent.glob(db_path.name + "*"):
            shutil.copy2(f, tmp)
        con = sqlite3.connect(Path(tmp) / db_path.name)
        try:
            row = con.execute(
                "select value, compression_type from data where key=?", (key,)
            ).fetchone()
        finally:
            con.close()
    if not row:
        return None
    value, compression = row
    if compression == 1:
        value = bytes(cramjam.snappy.decompress_raw(value))
    return value.decode() if isinstance(value, bytes) else value


def import_from_zen() -> Session:
    candidates = []
    for prof in _zen_profiles():
        db = prof / "storage" / "default" / LMS_ORIGIN / "ls" / "data.sqlite"
        if db.exists():
            candidates.append(db)
    if not candidates:
        raise AuthError("no BinusMaya LMS data in any Zen profile. Open lms.binus.ac.id in Zen and sign in.")
    best = None
    for db in candidates:
        try:
            raw = _read_local_storage(db, "persist:lms")
            if not raw:
                continue
            auth = _cryptojs_decrypt(json.loads(json.loads(raw)["auth"]))["res"]
            if not auth or not auth.get("token"):
                continue
            if best is None or jwt_exp(auth["refreshToken"]) > jwt_exp(best["refreshToken"]):
                best = auth
        except Exception:
            continue
    if best is None:
        raise AuthError("no signed-in BinusMaya session in Zen. Open lms.binus.ac.id in Zen and sign in.")
    role = best["activeRole"]
    return Session(
        token=best["token"],
        refresh_token=best["refreshToken"],
        role_org_id=best["activeRoleOrganizationId"],
        academic_career=role["academicCareer"],
        institution=role["institution"],
        role_name=role["name"],
        role_id=role["roleId"],
        name=best.get("name", ""),
        person_code=best.get("personCode", ""),
        user_id=best.get("id", ""),
    )


def _save(s: Session) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SESSION_FILE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(asdict(s), f)
    tmp.replace(SESSION_FILE)


def _load() -> Session | None:
    try:
        return Session(**json.loads(SESSION_FILE.read_text()))
    except Exception:
        return None


def refresh(s: Session) -> Session:
    r = httpx.post(
        f"{IDENTITY}/AccessAndRefreshToken/Refresh",
        params={"subscription-key": SUBSCRIPTION_KEY},
        json={"accessToken": s.token, "refreshToken": s.refresh_token},
        timeout=30,
    )
    if r.status_code != 200:
        raise AuthError(f"token refresh failed ({r.status_code})")
    data = r.json()
    s.token, s.refresh_token = data["accessToken"], data["refreshToken"]
    _save(s)
    return s


def get_session(force_import: bool = False) -> Session:
    now = time.time()
    cached = None if force_import else _load()
    try:
        zen = import_from_zen()
    except AuthError:
        zen = None
    # Prefer whichever source holds the newer access token.
    pool = [x for x in (cached, zen) if x]
    if not pool:
        raise AuthError("no session. Sign in to lms.binus.ac.id in Zen, then run `bm login`.")
    s = max(pool, key=lambda x: jwt_exp(x.token))
    if (not s.person_code or not s.user_id) and zen:
        s.person_code, s.user_id = zen.person_code, zen.user_id
        cached = None
    if jwt_exp(s.token) - now > 300:
        if s is not cached:
            _save(s)
        return s
    if jwt_exp(s.refresh_token) - now > 60:
        return refresh(s)
    raise AuthError("session expired. Open lms.binus.ac.id in Zen and sign in again.")
