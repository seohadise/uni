"""Offline regression tests for session ZIP parity and delegated phone add rights.
No network, no Telegram logins, no Mongo server needed.
"""
import ast
import asyncio
import datetime
import io
import json
import logging
from pathlib import Path
from types import SimpleNamespace
import unittest
import zipfile

SRC = Path(__file__).resolve().parents[1] / "main-v6.py"
TREE = ast.parse(SRC.read_text("utf-8"))
NAMES = {n.name: n for n in TREE.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))}

def load(*names, **values):
    nodes=[]
    for name in names:
        node=ast.fix_missing_locations(ast.FunctionDef(name=NAMES[name].name, args=NAMES[name].args, body=NAMES[name].body, decorator_list=[], returns=NAMES[name].returns, type_comment=None) if isinstance(NAMES[name], ast.FunctionDef) else ast.AsyncFunctionDef(name=NAMES[name].name,args=NAMES[name].args,body=NAMES[name].body,decorator_list=[],returns=NAMES[name].returns,type_comment=None))
        nodes.append(node)
    ns=dict(values)
    exec(compile(ast.Module(body=nodes,type_ignores=[]), "<production>", "exec"),ns)
    return ns

class ZipImport(unittest.TestCase):
    def setUp(self):
        self.ns=load(
            "_sessions_from_zip", "_extract_session_uploads", "_looks_like_zip",
            "_build_session_data",
            zipfile=zipfile, io=io, os=__import__("os"), json=json,
            logging=logging, logger=logging.getLogger("zip-test"),
            _ZIP_MAX_MEMBERS=1000, _ZIP_MAX_MEMBER_BYTES=5_000_000,
            _ZIP_MAX_TOTAL_BYTES=200_000_000,
            _SQLITE_MAGIC=b"SQLite format 3\0",
            _session_meta_from_json=lambda data: json.loads(data) if data else {},
            _string_session_from_sqlite=lambda data, name, metadata=None: (
                metadata.update(source_api_id=777777) or "MOCK_STRING_SESSION"
                if data.startswith(b"SQLite format 3\0") else None
            ),
            _parse_session_upload=lambda text, raw: (
                {"api_id": 12,"api_hash": "normalhash","phone":"", "StringSession": (raw or text).decode() if isinstance(raw,bytes) else text}
                if raw or text else None
            ),
            _phone_from_name=lambda name: "",
            api_id_admin=12345, api_hash_admin="matching-configured-hash",
        )

    @staticmethod
    def archive(items):
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,"w") as zf:
            for k,v in items.items(): zf.writestr(k,v)
        return buf.getvalue()

    def test_txt_inside_zip_imports_like_single_upload(self):
        payload=b"valid-original-string"
        individual,_=self.ns["_extract_session_uploads"]("user.txt",payload)
        zipped,skipped=self.ns["_extract_session_uploads"]("users.zip",self.archive({"folder/user.txt":payload}))
        self.assertEqual(skipped,0)
        self.assertEqual(len(zipped),1)
        self.assertEqual(zipped[0][1]["StringSession"],individual[0][1]["StringSession"])

    def test_zip_sqlite_uses_matching_configured_api_id_and_hash(self):
        raw=b"SQLite format 3\0"+b"mock-pyrogram-file"
        res,_=self.ns["_extract_session_uploads"]("arch.zip",self.archive({"a/a.session":raw}))
        self.assertEqual(res[0][1]["api_id"],12345)
        self.assertEqual(res[0][1]["api_hash"],"matching-configured-hash")
        self.assertEqual(res[0][1]["source_api_id"],777777)

    def test_zip_paired_metadata_overrides_both_api_credentials(self):
        raw=b"SQLite format 3\0"+b"mock-pyrogram-file"
        meta={"api_id":777777, "api_hash":"correct-original-hash", "phone":"+989123456789"}
        res,_=self.ns["_sessions_from_zip"](self.archive({"path/phone.session":raw,"path/phone.json":json.dumps(meta)}))
        self.assertEqual(res[0][1]["api_id"],777777)
        self.assertEqual(res[0][1]["api_hash"],"correct-original-hash")
        self.assertEqual(res[0][1]["phone"],"+989123456789")

    def test_zip_stray_api_id_does_not_mix_with_configured_hash(self):
        raw=b"SQLite format 3\0"+b"mock-pyrogram-file"
        res,_=self.ns["_sessions_from_zip"](self.archive({"a.session":raw,"a.json":json.dumps({"api_id":777777})}))
        self.assertEqual(res[0][1]["api_id"],12345)
        self.assertEqual(res[0][1]["api_hash"],"matching-configured-hash")


class FakeDelegates:
    def __init__(self): self.rows={}
    def find_one(self,query):
        doc=self.rows.get(query["user_id"])
        if not doc or any(doc.get(k)!=v for k,v in query.items()): return None
        return dict(doc)
    def find_one_and_update(self,query,upd,return_document=False):
        doc=self.find_one(query)
        if not doc: return None
        self.rows[query["user_id"]].update(upd["$set"])
        return dict(self.rows[query["user_id"]]) if return_document else doc

class Delegation(unittest.IsolatedAsyncioTestCase):
    async def test_first_configured_admin_receives_report_and_revocation(self):
        rows=FakeDelegates()
        rows.rows[900123]={"user_id":900123,"active":True,"added_count":4}
        sent=[]
        async def send(uid,msg): sent.append((uid,msg))
        async def get_sender(): return SimpleNamespace(first_name="علی",last_name="تست",username="test_user")
        buttons=SimpleNamespace(text=lambda text,resize=False: text)
        ns=load(
            "delegated_adder_grant", "delegated_adder_keyboard",
            "delegated_adder_primary_owner", "complete_delegated_adder",
            DELEGATED_ADDERS_COL=rows, DELEGATED_ADD_BUTTON="➕ افزودن اکانت",
            DELEGATED_DONE_BUTTON="✅ اتمام نهایی", Button=buttons,
            ADMIN_IDS={111,222}, ADMINS=[111,222], MAIN_ADMIN_ID=222,
            bot=SimpleNamespace(send_message=send), _ts_now=lambda:123,
            logger=logging.getLogger("delegated-test"),
        )
        self.assertEqual(ns["delegated_adder_primary_owner"](),111)
        self.assertEqual(len(ns["delegated_adder_keyboard"](900123)[0]),2)
        self.assertEqual(ns["delegated_adder_keyboard"](999999),[])
        self.assertEqual(ns["delegated_adder_keyboard"](111),[])
        ok=await ns["complete_delegated_adder"](900123, SimpleNamespace(get_sender=get_sender))
        self.assertTrue(ok)
        self.assertFalse(rows.rows[900123]["active"])
        self.assertEqual(sent[0][0],111)
        self.assertIn("4",sent[0][1])
        self.assertIn("900123",sent[0][1])
        self.assertFalse(await ns["complete_delegated_adder"](900123))
        self.assertEqual(len(sent),1)
        self.assertEqual(ns["delegated_adder_keyboard"](900123),[])

if __name__ == '__main__': unittest.main()
