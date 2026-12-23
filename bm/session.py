import base64
import configparser
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields
from pathlib import Path

import cramjam
import httpx
from Crypto.Cipher import AES

from . import refs

# redux-persist-transform-encrypt passphrase, public in the LMS bundle (main.*.chunk.js).
PERSIST_KEY = b"%v$4T!9CRqE_[G-="
IDENTITY = "https://apim-bm7-prod-web.azure-api.net/func-bm7-identity-prod"
PROFILE = "https://apim-bm7-prod-web.azure-api.net/func-bm7-profile-prod"
# subscriptionKeyLMSBM7, public in the LMS bundle.
SUBSCRIPTION_KEY = "4fbaae42f0a1443b8d80d68cc4c24c08"
# Public Azure AD (Microsoft Entra ID) SPA/public client used by lms.binus.ac.id.
AZURE_TENANT_ID = "3485b963-82ba-4a6f-810f-b5cc226ff898"
AZURE_CLIENT_ID = "ad768ba0-0059-46cf-ac71-c4e627361377"
AZURE_AUTHORITY = f"https://login.microsoftonline.com/{AZURE_TENANT_ID}/oauth2/v2.0"

CLAIM_ID = "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier"
CLAIM_NAME = "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name"
CLAIM_EMAIL = "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress"

LMS_ORIGIN = "https+++lms.binus.ac.id"

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "bm"
SESSION_FILE = CONFIG_DIR / "session.json"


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
    email: str = ""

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


def jwt_claims(token: str) -> dict:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload))
    except Exception:
        return {}


def jwt_exp(token: str) -> float:
    try:
        return float(jwt_claims(token)["exp"])
    except Exception:
        return 0.0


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
    pad = pt[-1]
    if not 1 <= pad <= 16:
        raise AuthError("invalid persist padding")
    return json.loads(pt[:-pad])


def _session_from_auth_dict(auth: dict) -> Session:
    role = auth.get("activeRole")
    if not auth.get("token") or not auth.get("refreshToken") or not role:
        raise AuthError("session data is missing token or active role.")
    claims = jwt_claims(auth["token"])
    return Session(
        token=auth["token"],
        refresh_token=auth["refreshToken"],
        role_org_id=auth.get("activeRoleOrganizationId") or role["roleOrganizationId"],
        academic_career=role["academicCareer"],
        institution=role["institution"],
        role_name=role["name"],
        role_id=role["roleId"],
        name=auth.get("name") or claims.get(CLAIM_NAME, ""),
        person_code=auth.get("personCode", ""),
        user_id=auth.get("id") or claims.get(CLAIM_ID, ""),
        email=auth.get("email") or auth.get("originalLoginEmail") or claims.get(CLAIM_EMAIL, ""),
    )


def _browser_roots(browser: str | None = None) -> list[Path]:
    home = Path.home()
    appdata = Path(os.environ["APPDATA"]) if os.environ.get("APPDATA") else None
    env_zen = os.environ.get("BM_ZEN_DIR")

    by_browser: dict[str, list[Path]] = {
        "zen": [
            *([] if not env_zen else [Path(env_zen)]),
            home / ".zen",
            home / ".var/app/app.zen_browser.zen/.zen",
            home / "snap/zen-browser/common/.zen",
            home / "Library/Application Support/zen",
            *([] if not appdata else [appdata / "zen"]),
        ],
        "firefox": [
            home / ".mozilla/firefox",
            home / ".var/app/org.mozilla.firefox/.mozilla/firefox",
            home / "snap/firefox/common/.mozilla/firefox",
            home / "Library/Application Support/Firefox",
            *([] if not appdata else [appdata / "Mozilla/Firefox"]),
        ],
        "librewolf": [
            home / ".librewolf",
            home / "Library/Application Support/LibreWolf",
            *([] if not appdata else [appdata / "librewolf"]),
        ],
        "floorp": [
            home / ".floorp",
            home / "Library/Application Support/Floorp",
            *([] if not appdata else [appdata / "Floorp"]),
        ],
    }
    if browser:
        key = browser.lower()
        if key not in by_browser:
            raise AuthError(f"unsupported browser '{browser}'. Supported: {', '.join(by_browser)}.")
        roots = by_browser[key]
    else:
        roots = [p for paths in by_browser.values() for p in paths]
    seen, out = set(), []
    for p in roots:
        if p not in seen and p.is_dir():
            seen.add(p)
            out.append(p)
    return out


def _gecko_profiles(root: Path) -> list[Path]:
    ini = root / "profiles.ini"
    profiles = []
    if ini.exists():
        cp = configparser.ConfigParser()
        cp.read(ini)
        for sec in cp.sections():
            path = cp[sec].get("Path")
            if path:
                p = root / path if cp[sec].get("IsRelative", "1") == "1" else Path(path)
                profiles.append(p)
    profiles += [p for p in root.glob("*") if p.is_dir() and p not in profiles]
    return profiles


def _read_local_storage(db_path: Path, key: str) -> str | None:
    # Copy first: the browser holds the database open while it runs.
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


def _extract_auth_from_persist(raw: str) -> dict:
    text = raw.strip()
    if not text:
        raise AuthError("empty session input.")
    if text.startswith("U2FsdGVkX1"):
        dec = _cryptojs_decrypt(text)
        return dec.get("res", dec) if isinstance(dec, dict) else {}
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as e:
        raise AuthError(f"could not parse pasted session JSON: {e}") from e
    if isinstance(parsed, str):
        return _extract_auth_from_persist(parsed)
    if not isinstance(parsed, dict):
        raise AuthError("unexpected session format.")
    if "token" in parsed and "activeRole" in parsed:
        return parsed
    if "res" in parsed and isinstance(parsed["res"], dict):
        return parsed["res"]
    auth_field = parsed.get("auth")
    if not auth_field:
        raise AuthError("pasted data has no 'auth' field. Copy `localStorage.getItem('persist:lms')` on lms.binus.ac.id.")
    if isinstance(auth_field, str):
        try:
            inner = json.loads(auth_field)
        except json.JSONDecodeError:
            inner = auth_field
        if isinstance(inner, str):
            dec = _cryptojs_decrypt(inner)
            return dec.get("res", dec) if isinstance(dec, dict) else {}
        if isinstance(inner, dict):
            return inner.get("res", inner)
    if isinstance(auth_field, dict):
        return auth_field.get("res", auth_field)
    raise AuthError("could not extract auth payload from persist:lms.")


def import_from_browser(browser: str | None = None) -> Session:
    candidates = []
    for root in _browser_roots(browser):
        for prof in _gecko_profiles(root):
            db = prof / "storage" / "default" / LMS_ORIGIN / "ls" / "data.sqlite"
            if db.exists():
                candidates.append(db)
    target = browser or "Zen/Firefox"
    if not candidates:
        raise AuthError(
            f"no BinusMaya LMS data found in {target}. "
            "Sign in at lms.binus.ac.id first, or run `bm login` to sign in directly."
        )
    best = None
    for db in candidates:
        try:
            raw = _read_local_storage(db, "persist:lms")
            if not raw:
                continue
            auth = _extract_auth_from_persist(raw)
            if not auth or not auth.get("token"):
                continue
            if best is None or jwt_exp(auth["refreshToken"]) > jwt_exp(best["refreshToken"]):
                best = auth
        except Exception:
            continue
    if best is None:
        raise AuthError(
            f"no signed-in BinusMaya session found in {target}. "
            "Sign in at lms.binus.ac.id first, or run `bm login` to sign in directly."
        )
    return _finalize_session(_session_from_auth_dict(best))


def import_from_zen() -> Session:
    return import_from_browser("zen")


def import_from_paste(raw: str) -> Session:
    try:
        session = _session_from_auth_dict(_extract_auth_from_persist(raw))
    except AuthError:
        raise
    except (ValueError, KeyError, TypeError) as e:
        raise AuthError(
            "could not read the pasted session. Copy the whole "
            "`localStorage.getItem('persist:lms')` value and pipe it in: "
            "`wl-paste | bm login --paste`."
        ) from e
    return _finalize_session(session)


def _pick_role(
    roles: list[dict],
    *,
    role_filter: str | None = None,
    career_filter: str | None = None,
    choose: Callable[[list[dict]], dict] | None = None,
) -> dict:
    if not roles:
        raise AuthError("your BinusMaya profile has no roles assigned.")
    filtered = roles
    if role_filter:
        q = role_filter.lower()
        filtered = [r for r in filtered if q in (r.get("name") or "").lower()]
    if career_filter:
        q = career_filter.lower()
        filtered = [r for r in filtered if q == (r.get("academicCareer") or "").lower()]
    if not filtered:
        avail = ", ".join(f"{r.get('name')} ({r.get('academicCareer')} {r.get('institution')})" for r in roles)
        raise AuthError(f"no role matched filters. Available roles: {avail}")
    if len(filtered) == 1:
        return filtered[0]
    if choose is not None:
        return choose(filtered)
    # Default: prefer primary Student role, then any primary role, then any Student role, then first.
    for pred in (
        lambda r: r.get("isPrimary") and (r.get("name") or "").lower() == "student",
        lambda r: bool(r.get("isPrimary")),
        lambda r: (r.get("name") or "").lower() == "student",
    ):
        for r in filtered:
            if pred(r):
                return r
    return filtered[0]


def _json(res: httpx.Response, what: str):
    try:
        return res.json()
    except ValueError as e:
        raise AuthError(f"{what} returned an unexpected response: {res.text[:200]}") from e


def login_device_code(
    *,
    on_code: Callable[[str, str, int], None],
    role_filter: str | None = None,
    career_filter: str | None = None,
    choose_role: Callable[[list[dict]], dict] | None = None,
) -> Session:
    with httpx.Client(timeout=30) as http:
        dc_res = http.post(
            f"{AZURE_AUTHORITY}/devicecode",
            data={"client_id": AZURE_CLIENT_ID, "scope": "User.Read openid profile"},
        )
        if dc_res.status_code != 200:
            raise AuthError(f"Microsoft sign-in could not start ({dc_res.status_code}): {dc_res.text[:200]}")
        dc = _json(dc_res, "Microsoft sign-in")
        user_code = dc["user_code"]
        verify_uri = dc.get("verification_uri") or "https://microsoft.com/devicelogin"
        interval = max(int(dc.get("interval") or 5), 2)
        expires_in = int(dc.get("expires_in") or 900)
        deadline = time.monotonic() + expires_in

        on_code(verify_uri, user_code, expires_in)

        azure_token = None
        while time.monotonic() < deadline:
            time.sleep(interval)
            try:
                tok_res = http.post(
                    f"{AZURE_AUTHORITY}/token",
                    data={
                        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                        "client_id": AZURE_CLIENT_ID,
                        "device_code": dc["device_code"],
                    },
                )
                data = tok_res.json()
            except (httpx.TransportError, ValueError):
                continue
            if tok_res.status_code == 200 and data.get("access_token"):
                azure_token = data["access_token"]
                break
            err = data.get("error")
            if err == "authorization_pending":
                continue
            if err == "slow_down":
                interval += 5
                continue
            if err == "authorization_declined":
                raise AuthError("sign-in was declined.")
            if err == "expired_token":
                raise AuthError("login code expired. Run `bm login` to try again.")
            desc = data.get("error_description") or err or tok_res.text[:200]
            raise AuthError(f"Microsoft sign-in failed: {desc}")

        if not azure_token:
            raise AuthError("login timed out. Run `bm login` to try again.")

        bm_res = http.post(
            f"{IDENTITY}/AccessAndRefreshToken/AzureAD",
            params={"subscription-key": SUBSCRIPTION_KEY},
            json={"accessToken": azure_token, "refreshToken": ""},
        )
        if bm_res.status_code != 200:
            raise AuthError(f"BinusMaya rejected the Microsoft login ({bm_res.status_code}): {bm_res.text[:200]}")
        bm_data = _json(bm_res, "BinusMaya login")
        bm_token = bm_data.get("accessToken")
        bm_refresh = bm_data.get("refreshToken")
        if not bm_token or not bm_refresh:
            raise AuthError("BinusMaya login returned no tokens.")

        prof_res = http.get(
            f"{PROFILE}/UserProfile",
            headers={"Authorization": f"Bearer {bm_token}"},
        )
        if prof_res.status_code != 200:
            raise AuthError(f"could not load BinusMaya profile ({prof_res.status_code}): {prof_res.text[:200]}")
        profile = _json(prof_res, "BinusMaya profile")

    roles = [role for cat in (profile.get("roleCategories") or []) for role in (cat.get("roles") or [])]
    active = _pick_role(roles, role_filter=role_filter, career_filter=career_filter, choose=choose_role)
    claims = jwt_claims(bm_token)
    session = Session(
        token=bm_token,
        refresh_token=bm_refresh,
        role_org_id=active["roleOrganizationId"],
        academic_career=active["academicCareer"],
        institution=active["institution"],
        role_name=active["name"],
        role_id=active["roleId"],
        name=profile.get("fullName") or claims.get(CLAIM_NAME, ""),
        person_code=profile.get("personCode", ""),
        user_id=profile.get("userId") or claims.get(CLAIM_ID, ""),
        email=profile.get("email") or bm_data.get("originalLoginEmail") or claims.get(CLAIM_EMAIL, ""),
    )
    return _finalize_session(session)


def _save(s: Session) -> None:
    prev = _load()
    if prev and (prev.user_id != s.user_id or prev.role_org_id != s.role_org_id):
        refs.clear()
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=CONFIG_DIR, prefix=".session.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(asdict(s), f)
        tmp.replace(SESSION_FILE)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _load() -> Session | None:
    try:
        raw = json.loads(SESSION_FILE.read_text())
        allowed = {f.name for f in fields(Session)}
        s = Session(**{k: v for k, v in raw.items() if k in allowed})
        if not s.email:
            s.email = jwt_claims(s.token).get(CLAIM_EMAIL, "")
        return s
    except Exception:
        return None


def _finalize_session(s: Session) -> Session:
    now = time.time()
    if jwt_exp(s.token) - now > 300:
        _save(s)
        return s
    if jwt_exp(s.refresh_token) - now > 60:
        return refresh(s)
    raise AuthError("imported session is already expired. Sign in again with `bm login`.")


def logout() -> bool:
    had_session = SESSION_FILE.exists()
    try:
        SESSION_FILE.unlink()
    except FileNotFoundError:
        pass
    refs.clear()
    return had_session


def refresh(s: Session) -> Session:
    r = httpx.post(
        f"{IDENTITY}/AccessAndRefreshToken/Refresh",
        params={"subscription-key": SUBSCRIPTION_KEY},
        json={"accessToken": s.token, "refreshToken": s.refresh_token},
        timeout=30,
    )
    if r.status_code != 200:
        raise AuthError(f"token refresh failed ({r.status_code}). Run `bm login` to sign in again.")
    data = _json(r, "token refresh")
    access_token = data.get("accessToken") if isinstance(data, dict) else None
    refresh_token = data.get("refreshToken") if isinstance(data, dict) else None
    if not isinstance(access_token, str) or not access_token or not isinstance(refresh_token, str) or not refresh_token:
        raise AuthError("token refresh returned invalid tokens. Run `bm login` to sign in again.")
    s.token, s.refresh_token = access_token, refresh_token
    _save(s)
    return s


def get_session() -> Session:
    now = time.time()
    s = _load()
    if not s:
        raise AuthError(
            "not signed in. Run `bm login` to sign in "
            "(or `bm login --from-browser` to import from Zen/Firefox)."
        )
    if jwt_exp(s.token) - now > 300:
        return s
    if jwt_exp(s.refresh_token) - now > 60:
        return refresh(s)
    raise AuthError("session expired. Run `bm login` to sign in again.")
