import glob
import logging
import os
import pathlib
import sqlite3
import tempfile
import unittest

from test_option_walk import ROOT, build

try:
    from telethon.crypto import AuthKey
    from telethon.sessions import StringSession
except ImportError:
    AuthKey = None
    StringSession = None


def make_namespace():
    return build(
        ["_string_session_from_sqlite", "_phone_from_name", "_SQLITE_MAGIC"],
        {
            "sqlite3": sqlite3,
            "tempfile": tempfile,
            "os": os,
            "re": __import__("re"),
            "logger": logging.getLogger("t"),
            "StringSession": StringSession,
            "AuthKey": AuthKey,
        },
    )


def sqlite_bytes(statements):
    fd, path = tempfile.mkstemp(suffix=".session")
    os.close(fd)
    try:
        con = sqlite3.connect(path)
        for sql, args in statements:
            con.execute(sql, args)
        con.commit()
        con.close()
        return pathlib.Path(path).read_bytes()
    finally:
        os.remove(path)


def pyrogram_session(dc_id=2, key=None, test_mode=0):
    key = key if key is not None else os.urandom(256)
    return key, sqlite_bytes(
        [
            (
                "create table sessions (dc_id integer primary key, api_id integer, test_mode integer, "
                "auth_key blob, date integer not null, user_id integer, is_bot integer)",
                (),
            ),
            ("create table peers (id integer primary key, access_hash integer, type text, username text, phone_number text, last_update_on integer)", ()),
            ("create table version (number integer primary key)", ()),
            ("insert into sessions values (?, ?, ?, ?, ?, ?, ?)", (dc_id, 12345, test_mode, key, 0, 777, 0)),
        ]
    )


def telethon_session(dc_id=4, ip="149.154.167.91", port=443, key=None):
    key = key if key is not None else os.urandom(256)
    return key, sqlite_bytes(
        [
            (
                "create table sessions (dc_id integer primary key, server_address text, port integer, "
                "auth_key blob, takeout_id integer)",
                (),
            ),
            ("insert into sessions values (?, ?, ?, ?, ?)", (dc_id, ip, port, key, None)),
        ]
    )


@unittest.skipIf(StringSession is None, "telethon is not installed")
class SessionConversion(unittest.TestCase):
    def setUp(self):
        self.ns = make_namespace()
        self.convert = self.ns["_string_session_from_sqlite"]

    def test_pyrogram_session_is_converted(self):
        key, raw = pyrogram_session(dc_id=2)
        decoded = StringSession(self.convert(raw))
        self.assertEqual(decoded.dc_id, 2)
        self.assertEqual(decoded.server_address, "149.154.167.51")
        self.assertEqual(decoded.port, 443)
        self.assertEqual(decoded.auth_key.key, key)

    def test_every_dc_is_supported(self):
        for dc in (1, 2, 3, 4, 5):
            key, raw = pyrogram_session(dc_id=dc)
            decoded = StringSession(self.convert(raw))
            self.assertEqual(decoded.dc_id, dc)
            self.assertEqual(decoded.auth_key.key, key)

    def test_telethon_session_still_works(self):
        key, raw = telethon_session()
        decoded = StringSession(self.convert(raw))
        self.assertEqual((decoded.dc_id, decoded.server_address), (4, "149.154.167.91"))
        self.assertEqual(decoded.auth_key.key, key)

    def test_broken_sessions_are_rejected(self):
        self.assertIsNone(self.convert(pyrogram_session(key=b"short")[1]))
        self.assertIsNone(self.convert(pyrogram_session(test_mode=1)[1]))
        self.assertIsNone(self.convert(pyrogram_session(dc_id=9)[1]))
        self.assertIsNone(self.convert(b"not a database"))
        self.assertIsNone(self.convert(b""))

    def test_phone_comes_from_the_file_name(self):
        self.assertEqual(self.ns["_phone_from_name"]("989123628574.session"), "+989123628574")
        self.assertEqual(self.ns["_phone_from_name"]("session.session"), "")

    def real_files(self):
        found = []
        for folder in ("Download", "accounts"):
            found += glob.glob(str(ROOT / folder / "*.session"))
        return sorted(found)

    def test_every_provided_session_file_converts(self):
        files = self.real_files()
        if not files:
            self.skipTest("no session files in the project folder")
        failed = []
        for path in files:
            raw = pathlib.Path(path).read_bytes()
            result = self.convert(raw)
            if not result:
                failed.append(os.path.basename(path))
                continue
            decoded = StringSession(result)
            if decoded.dc_id not in (1, 2, 3, 4, 5) or len(decoded.auth_key.key) != 256:
                failed.append(os.path.basename(path))
            if not self.ns["_phone_from_name"](os.path.basename(path)):
                failed.append(os.path.basename(path) + " (phone)")
        self.assertEqual(failed, [])


@unittest.skipIf(StringSession is None, "telethon is not installed")
class SessionUpload(unittest.TestCase):
    def setUp(self):
        import io
        import json
        import zipfile

        self.ns = build(
            ["_extract_session_uploads"],
            {
                "sqlite3": sqlite3,
                "tempfile": tempfile,
                "os": os,
                "re": __import__("re"),
                "io": io,
                "json": json,
                "zipfile": zipfile,
                "logger": logging.getLogger("t"),
                "StringSession": StringSession,
                "AuthKey": AuthKey,
                "api_id_admin": 1111,
                "api_hash_admin": "hash",
            },
        )

    def zipped(self, files):
        import io
        import zipfile

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for name, data in files.items():
                zf.writestr(name, data)
        return buf.getvalue()

    def test_single_pyrogram_file_is_added(self):
        key, raw = pyrogram_session()
        out, skipped = self.ns["_extract_session_uploads"]("989123628574.session", raw)
        self.assertEqual(skipped, 0)
        self.assertEqual(len(out), 1)
        name, data = out[0]
        self.assertEqual(data["phone"], "+989123628574")
        self.assertEqual(StringSession(data["StringSession"]).auth_key.key, key)
        self.assertEqual((data["api_id"], data["api_hash"]), (1111, "hash"))

    def test_zip_with_several_sessions_and_journal_files(self):
        files = {}
        for number in ("989111111111", "989222222222", "201333333333"):
            files[f"Download/{number}.session"] = pyrogram_session()[1]
        files["Download/989111111111.session-journal"] = b"junk"
        out, skipped = self.ns["_extract_session_uploads"]("accounts.zip", self.zipped(files))
        self.assertEqual(skipped, 0)
        self.assertEqual(sorted(d["phone"] for _, d in out), ["+201333333333", "+989111111111", "+989222222222"])

    def test_mixed_telethon_and_pyrogram_in_one_zip(self):
        files = {
            "a/989111111111.session": pyrogram_session()[1],
            "b/989222222222.session": telethon_session()[1],
        }
        out, skipped = self.ns["_extract_session_uploads"]("mix.zip", self.zipped(files))
        self.assertEqual((len(out), skipped), (2, 0))

    def test_bad_file_is_counted_as_skipped(self):
        files = {"989111111111.session": b"SQLite format 3" + chr(0).encode() + b"" + b"x" * 200}
        out, skipped = self.ns["_extract_session_uploads"]("bad.zip", self.zipped(files))
        self.assertEqual((out, skipped), ([], 1))

    def test_the_provided_folders_zip_upload_adds_every_account(self):
        paths = sorted(glob.glob(str(ROOT / "Download" / "*.session")) + glob.glob(str(ROOT / "accounts" / "*.session")))
        if not paths:
            self.skipTest("no session files in the project folder")
        files = {os.path.basename(p): pathlib.Path(p).read_bytes() for p in paths}
        out, skipped = self.ns["_extract_session_uploads"]("all.zip", self.zipped(files))
        self.assertEqual(skipped, 0)
        self.assertEqual(len(out), len(files))
        self.assertTrue(all(d["phone"].startswith("+") for _, d in out))


if __name__ == "__main__":
    unittest.main()
