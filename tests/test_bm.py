import base64
import io
import json
import os
import stat
import tempfile
import time
import unittest
from argparse import Namespace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from bm import cli, learn, refs, session


def _make_jwt(exp: float, sub: str = "u-1", name: str = "Alice", email: str = "alice@binus.ac.id") -> str:
    header = base64.urlsafe_b64encode(b'{"alg":"none"}').decode().rstrip("=")
    payload = base64.urlsafe_b64encode(
        json.dumps(
            {
                "exp": exp,
                session.CLAIM_ID: sub,
                session.CLAIM_NAME: name,
                session.CLAIM_EMAIL: email,
            }
        ).encode()
    ).decode().rstrip("=")
    return f"{header}.{payload}.sig"


class TestRefs(unittest.TestCase):
    def test_save_get_prefix_isolation_and_clear(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(refs, "CACHE", Path(tmp) / "refs.json"):
                self.assertEqual(refs.save("a", [{"id": 1}, {"id": 2}]), ["a1", "a2"])
                self.assertEqual(refs.save("t", [{"id": 9}]), ["t1"])
                self.assertEqual(refs.get("A1", "a"), {"id": 1})
                self.assertEqual(refs.get("t1", "t"), {"id": 9})

                # Saving new 'a' refs replaces only 'a' prefix, keeping 't1'.
                self.assertEqual(refs.save("a", [{"id": 3}]), ["a1"])
                self.assertEqual(refs.get("a1", "a"), {"id": 3})
                self.assertEqual(refs.get("t1", "t"), {"id": 9})
                with self.assertRaises(SystemExit):
                    refs.get("a2", "a")

                refs.clear()
                self.assertFalse(refs.CACHE.exists())
                # Clearing twice is idempotent.
                refs.clear()


class TestSession(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg_dir = Path(self.tmp.name) / "cfg" / "bm"
        self.session_file = self.cfg_dir / "session.json"
        self.cache_file = Path(self.tmp.name) / "cache" / "refs.json"
        self.patches = [
            mock.patch.object(session, "CONFIG_DIR", self.cfg_dir),
            mock.patch.object(session, "SESSION_FILE", self.session_file),
            mock.patch.object(refs, "CACHE", self.cache_file),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def test_get_session_when_logged_out(self):
        with self.assertRaises(session.AuthError) as ctx:
            session.get_session()
        self.assertIn("bm login", str(ctx.exception))

    def test_paste_import_and_logout(self):
        now = time.time()
        raw_auth = {
            "token": _make_jwt(now + 7200),
            "refreshToken": _make_jwt(now + 86400 * 5),
            "activeRoleOrganizationId": "ro-1",
            "personCode": "BN100",
            "id": "u-1",
            "name": "Alice",
            "email": "alice@binus.ac.id",
            "activeRole": {
                "roleOrganizationId": "ro-1",
                "academicCareer": "RS1",
                "institution": "BNS01",
                "name": "Student",
                "roleId": "role-1",
            },
        }
        # Double-encoded JSON string, matching DevTools copy output.
        s = session.import_from_paste(json.dumps(json.dumps(raw_auth)))
        self.assertEqual(s.name, "Alice")
        self.assertEqual(s.email, "alice@binus.ac.id")
        self.assertEqual(stat.S_IMODE(self.session_file.stat().st_mode), 0o600)

        refs.save("a", [{"id": 1}])
        self.assertTrue(self.cache_file.exists())

        self.assertTrue(session.logout())
        self.assertFalse(self.session_file.exists())
        self.assertFalse(self.cache_file.exists())
        self.assertFalse(session.logout())

    def test_device_code_login_and_role_selection(self):
        now = time.time()
        bm_tok = _make_jwt(now + 86400, sub="u-2", name="Bob", email="bob@binus.ac.id")
        bm_ref = _make_jwt(now + 86400 * 7, sub="u-2")

        class FakeResp:
            def __init__(self, status_code, payload):
                self.status_code = status_code
                self._payload = payload
                self.text = json.dumps(payload)

            def json(self):
                return self._payload

        polls = 0

        class FakeClient:
            def __init__(self, *a, **kw):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                pass

            def post(self, url, **kw):
                nonlocal polls
                if url.endswith("/devicecode"):
                    return FakeResp(
                        200,
                        {
                            "device_code": "dc-1",
                            "user_code": "CODE-1234",
                            "verification_uri": "https://microsoft.com/devicelogin",
                            "interval": 2,
                            "expires_in": 600,
                        },
                    )
                if url.endswith("/token"):
                    polls += 1
                    if polls == 1:
                        return FakeResp(400, {"error": "authorization_pending"})
                    return FakeResp(200, {"access_token": "az-tok"})
                if "AccessAndRefreshToken/AzureAD" in url:
                    return FakeResp(200, {"accessToken": bm_tok, "refreshToken": bm_ref})
                raise AssertionError(url)

            def get(self, url, **kw):
                if url.endswith("/UserProfile"):
                    return FakeResp(
                        200,
                        {
                            "userId": "u-2",
                            "fullName": "Bob",
                            "personCode": "BN200",
                            "email": "bob@binus.ac.id",
                            "roleCategories": [
                                {
                                    "name": "Student",
                                    "roles": [
                                        {
                                            "name": "Student",
                                            "roleId": "r-s1",
                                            "roleOrganizationId": "ro-s1",
                                            "academicCareer": "RS1",
                                            "institution": "BNS01",
                                            "isPrimary": True,
                                        },
                                        {
                                            "name": "Assistant",
                                            "roleId": "r-as",
                                            "roleOrganizationId": "ro-as",
                                            "academicCareer": "RS1",
                                            "institution": "BNS01",
                                            "isPrimary": False,
                                        },
                                    ],
                                }
                            ],
                        },
                    )
                raise AssertionError(url)

        seen = []
        with mock.patch.object(session.httpx, "Client", FakeClient), mock.patch.object(session.time, "sleep"):
            s = session.login_device_code(on_code=lambda u, c, e: seen.append((u, c, e)))
        self.assertEqual(seen, [("https://microsoft.com/devicelogin", "CODE-1234", 600)])
        self.assertEqual(s.role_name, "Student")
        self.assertEqual(s.email, "bob@binus.ac.id")

        # Filtering by role selects the matching role.
        polls = 0
        with mock.patch.object(session.httpx, "Client", FakeClient), mock.patch.object(session.time, "sleep"):
            s2 = session.login_device_code(on_code=lambda *a: None, role_filter="assistant")
        self.assertEqual(s2.role_name, "Assistant")
        self.assertEqual(s2.role_org_id, "ro-as")


class TestCliHelpers(unittest.TestCase):
    def test_dt_and_utc_to_local_are_aware(self):
        d = cli.dt("2026-11-30T09:20:00")
        self.assertEqual(d.tzinfo, cli.WIB)
        self.assertEqual((d.hour, d.minute), (9, 20))

        dz = cli.dt("2026-11-30T02:20:00.1234567Z")
        self.assertEqual(dz.tzinfo, cli.WIB)
        self.assertEqual((dz.hour, dz.minute), (9, 20))

        loc = cli.utc_to_local("2026-11-30T02:20:00")
        self.assertIsNotNone(loc.tzinfo)
        self.assertEqual(loc, dz)

    def test_parse_day(self):
        fixed = datetime(2026, 11, 30, 10, 0, tzinfo=cli.WIB)  # Monday
        with mock.patch.object(cli, "now_wib", return_value=fixed):
            self.assertEqual(cli.parse_day("today"), date(2026, 11, 30))
            self.assertEqual(cli.parse_day("tomorrow"), date(2026, 12, 1))
            self.assertEqual(cli.parse_day("yesterday"), date(2026, 11, 29))
            self.assertEqual(cli.parse_day("fri"), date(2026, 12, 4))
            self.assertEqual(cli.parse_day("2026-12-15"), date(2026, 12, 15))

    def test_strip_html(self):
        raw = "<p>Hello &amp; welcome<br>Line 2</p><div>Line 3</div>"
        self.assertEqual(cli.strip_html(raw), "Hello & welcome\nLine 2\nLine 3")

    def test_json_and_no_color_flags_before_and_after_subcommand(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "bm"
            with (
                mock.patch.object(session, "CONFIG_DIR", cfg),
                mock.patch.object(session, "SESSION_FILE", cfg / "session.json"),
                mock.patch.object(refs, "CACHE", Path(tmp) / "refs.json"),
            ):
                for argv in (["--json", "logout"], ["logout", "--json"], ["logout", "--json", "--no-color"]):
                    buf = io.StringIO()
                    with mock.patch("sys.stdout", buf):
                        rc = cli.main(argv)
                    self.assertEqual(rc, 0)
                    self.assertEqual(json.loads(buf.getvalue()), {"loggedOut": True, "hadSession": False})

    def test_no_color_env_disables_ansi(self):
        fake_tty = mock.MagicMock()
        fake_tty.isatty.return_value = True
        with mock.patch("sys.stdout", fake_tty), mock.patch.object(cli, "_NO_COLOR", False):
            with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
                self.assertEqual(cli.c("31", "err"), "err")
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("NO_COLOR", None)
                self.assertEqual(cli.c("31", "err"), "\033[31merr\033[0m")


class TestLearnGuards(unittest.TestCase):
    def _base_assessment(self) -> dict:
        now = cli.now_wib()
        return {
            "assessmentType": "authentic",
            "assessmentMode": "Individual",
            "hasTimeLimit": False,
            "isExam": False,
            "dateStart": (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S"),
            "dateEnd": (now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S"),
            "isLateAllowed": False,
            "maxAttempt": 2,
            "totalAttemp": 0,
            "status": "Not Started",
        }

    def test_guard_answerable_allows_valid_and_blocks_invalid(self):
        o = self._base_assessment()
        learn._guard_answerable(o)

        for patch in (
            {"assessmentType": "objective"},
            {"assessmentMode": "Group"},
            {"hasTimeLimit": True},
            {"isExam": True},
            {"dateStart": (cli.now_wib() + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%S")},
            {"dateEnd": (cli.now_wib() - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S")},
            {"maxAttempt": 1, "totalAttemp": 1, "status": "Completed"},
        ):
            bad = {**o, **patch}
            with self.assertRaises(learn.Refused):
                learn._guard_answerable(bad)

        # In Progress with maxAttempt == totalAttemp is still allowed to continue.
        in_prog = {**o, "maxAttempt": 1, "totalAttemp": 1, "status": "In Progress"}
        learn._guard_answerable(in_prog)

    def test_read_text_from_stdin_and_confirm_guard(self):
        with mock.patch("sys.stdin", io.StringIO("hello from pipe\n")):
            args = Namespace(text=None, text_file="-", dry_run=False, yes=False)
            self.assertEqual(learn.read_text(args), "hello from pipe\n")
            with self.assertRaises(learn.Refused) as ctx:
                learn.confirm(args, ["test action"])
            self.assertIn("--yes", str(ctx.exception))

    def test_text_to_html_escapes_and_linkifies(self):
        out = learn.text_to_html("Check <tag> at https://example.com/a\nNext line")
        self.assertEqual(out, 'Check &lt;tag&gt; at <a href="https://example.com/a">https://example.com/a</a><br>Next line')

class _Resp:
    def __init__(self, status: int, text: str = "{}"):
        self.status_code = status
        self.text = text
        self.content = text.encode()

    def json(self):
        return json.loads(self.text)


def _api(token: str = "tok-old"):
    from bm import api as api_mod

    s = session.Session(
        token=token, refresh_token="r", role_org_id="o", academic_career="RS1",
        institution="BNS01", role_name="Student", role_id="1",
    )
    return api_mod, api_mod.Api(s)


class TestApiCall(unittest.TestCase):
    def test_success_body_mentioning_throttle_is_not_resent(self):
        api_mod, api = _api()
        body = json.dumps({"commentText": "TooManyRequests from Cosmos"})
        with mock.patch.object(api.http, "request", return_value=_Resp(200, body)) as req:
            self.assertEqual(api._call("POST", "https://x/Comment"), json.loads(body))
        self.assertEqual(req.call_count, 1)

    def test_throttled_400_is_retried(self):
        api_mod, api = _api()
        replies = [_Resp(400, '{"code":"TooManyRequests"}'), _Resp(200, '{"ok":true}')]
        with mock.patch.object(api.http, "request", side_effect=replies), mock.patch.object(api_mod.time, "sleep"):
            self.assertEqual(api._call("GET", "https://x"), {"ok": True})

    def test_parallel_401s_refresh_once(self):
        import threading

        api_mod, api = _api()
        barrier = threading.Barrier(6)

        def request(method, url, headers=None, **kw):
            if headers["Authorization"] == "Bearer tok-old":
                barrier.wait(timeout=5)
                return _Resp(401)
            return _Resp(200, '{"ok":true}')

        def fake_refresh(s):
            s.token = "tok-new"
            return s

        with mock.patch.object(api.http, "request", side_effect=request), \
                mock.patch.object(api_mod, "refresh", side_effect=fake_refresh) as ref:
            out = api._map(lambda i: api._call("GET", f"https://x/{i}"), range(6))
        self.assertEqual(out, [{"ok": True}] * 6)
        self.assertEqual(ref.call_count, 1)


class TestPasteErrors(unittest.TestCase):
    def test_malformed_paste_raises_auth_error(self):
        bad = [
            "U2FsdGVkX1abc",
            "U2FsdGVkX1" + base64.b64encode(b"x" * 21).decode(),
            json.dumps({"auth": json.dumps({"token": "t", "refreshToken": "r", "activeRole": {"name": "x"}})}),
        ]
        for raw in bad:
            with self.subTest(raw=raw[:30]), self.assertRaises(session.AuthError):
                session.import_from_paste(raw)


class TestWeekRange(unittest.TestCase):
    def test_week_fetches_every_month_in_range(self):
        fetched = []

        class FakeApi:
            def month(self, d):
                fetched.append(d)
                return []

        args = Namespace(start="2026-11-25", days=45, json=True)
        cli.cmd_week(FakeApi(), args)
        self.assertEqual(fetched, [date(2026, 11, 1), date(2026, 12, 1), date(2027, 1, 1)])


class TestRoleMenuStream(unittest.TestCase):
    def test_role_menu_goes_to_stderr(self):
        roles = [{"name": "Student"}, {"name": "Lecturer"}]
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli.sys, "stdin") as stdin, mock.patch("builtins.input", return_value="2"), \
                mock.patch.object(cli.sys, "stdout", out), mock.patch.object(cli.sys, "stderr", err):
            stdin.isatty.return_value = True
            self.assertEqual(cli._choose_role_interactive(roles), roles[1])
        self.assertEqual(out.getvalue(), "")
        self.assertIn("Multiple BinusMaya roles", err.getvalue())


class TestPastedLineOnTty(unittest.TestCase):
    def test_reads_line_longer_than_tty_limit(self):
        import pty
        import threading

        master, slave = pty.openpty()
        payload = b"A" * 300_000
        try:
            with open(slave, "rb", buffering=0, closefd=False) as tty_in, \
                    mock.patch.object(cli.sys, "stdin", tty_in), mock.patch.object(cli.sys, "stderr", io.StringIO()):
                result = {}
                t = threading.Thread(target=lambda: result.setdefault("v", cli._read_pasted_line("> ")))
                t.start()
                time.sleep(0.2)
                for i in range(0, len(payload), 4096):
                    os.write(master, payload[i:i + 4096])
                os.write(master, b"\r")
                t.join(timeout=10)
            self.assertEqual(len(result["v"]), len(payload))
        finally:
            os.close(master)
            os.close(slave)


class TestMaterials(unittest.TestCase):
    SESSIONS = [{"id": f"s{n}", "classSessionNumber": n, "dateEnd": None} for n in range(1, 9)]

    def test_pick_sessions_spec(self):
        nums = lambda spec: [s["classSessionNumber"] for s in cli._pick_sessions(self.SESSIONS, spec)]
        self.assertEqual(nums("3"), [3])
        self.assertEqual(nums("2,5-7"), [2, 5, 6, 7])
        self.assertEqual(nums("all"), list(range(1, 9)))
        with self.assertRaises(SystemExit):
            cli._pick_sessions(self.SESSIONS, "x")

    def test_file_name_adds_extension_and_strips_path_chars(self):
        self.assertEqual(cli._file_name({"name": "LR: Parsing / SLR", "type": "pptx"}), "LR_ Parsing _ SLR.pptx")
        self.assertEqual(cli._file_name({"name": "notes.PDF", "type": "pdf"}), "notes.PDF")

    def test_download_uses_fresh_url_and_skips_existing(self):
        blob = "https://st.blob.core.windows.net/r/a.pptx?sig=old"
        detail = {
            "courseTitleEn": "Compilers", "ssrComponent": "LEC", "classCode": "LF01",
            "sessionNumber": 18, "topic": "SDD",
            "resources": [
                {"id": "r1", "classSessionId": "cs", "name": "Slides", "type": "pptx", "url": blob, "contentLength": 3},
                {"id": "r2", "classSessionId": "cs", "name": "Ref", "url": "https://example.com/ref.pdf"},
                {"id": "r3", "classSessionId": "cs", "name": "Forum", "url": None},
            ],
        }
        api = mock.Mock()
        api._map.side_effect = lambda fn, items: [fn(i) for i in items]
        api.class_detail.return_value = {"sessions": [{"id": "cs", "classSessionNumber": 18}]}
        api.session_resources.side_effect = lambda sid: json.loads(json.dumps(detail))
        api.resource_detail.return_value = {"url": "https://st.blob.core.windows.net/r/a.pptx?sig=new"}

        def fake_download(url, dest):
            self.assertTrue(url.endswith("sig=new"))
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"abc")
            return 3

        api.download.side_effect = fake_download
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(cli, "match_classes", return_value=[{"classId": "c1"}]), \
                mock.patch("builtins.print"):
            args = Namespace(course="comp", session="18", list=False, download=True, out=tmp, json=False)
            cli.cmd_materials(api, args)
            folder = Path(tmp) / "Compilers LEC LF01" / "S18 SDD"
            self.assertEqual((folder / "Slides.pptx").read_bytes(), b"abc")
            self.assertEqual((folder / "links.txt").read_text(), "Ref\thttps://example.com/ref.pdf\n")
            cli.cmd_materials(api, args)
        self.assertEqual(api.download.call_count, 1)
        api.resource_detail.assert_called_with("cs", "r1")


if __name__ == "__main__":
    unittest.main()
