"""No-network regressions for Pyrogram SQLite -> Telethon, runtime pair repair
and exact Telegram auth-error reporting. Does not expose user session credentials.
"""
import ast
import asyncio
import base64
import hashlib
import io
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import struct
import tempfile
from types import SimpleNamespace
import unittest
import zipfile

SOURCE = Path(__file__).resolve().parents[1] / 'main-v6.py'
TREE = ast.parse(SOURCE.read_text('utf-8'))
FUNC = {x.name:x for x in TREE.body if isinstance(x,(ast.FunctionDef,ast.AsyncFunctionDef))}
CONST = {x:None for x in ['_SQLITE_MAGIC','_ZIP_MAX_MEMBERS','_ZIP_MAX_MEMBER_BYTES','_ZIP_MAX_TOTAL_BYTES','_TELEGRAM_DC_IPV4']}


def extract(names, namespace, const=()):
    nodes=[]
    for n in TREE.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names:
            nodes.append(n)
        if isinstance(n, (ast.Assign, ast.AnnAssign)):
            targets = n.targets if isinstance(n, ast.Assign) else [n.target]
            if any(isinstance(t,ast.Name) and t.id in const for t in targets):
                nodes.append(n)
    exec(compile(ast.Module(body=nodes,type_ignores=[]),'<source>', 'exec'),namespace)
    return namespace

class AuthKey:
    def __init__(self, data): self.key = data

class StringSession:
    """Reference implementation of Telethon v1 string layout for test only."""
    def __init__(self,s=None):
        self.dc_id = None
        self.ip = None
        self.port = None
        self.auth_key = None
        if s:
            assert s[0] == '1'
            buf=base64.urlsafe_b64decode(s[1:] + '=' * (-len(s[1:])%4))
            dc, ip, port, key=struct.unpack('>B4sH256s',buf)
            self.set_dc(dc,str(ipaddress.IPv4Address(ip)),port)
            self.auth_key=AuthKey(key)
    def set_dc(self,dc,ip,port): self.dc_id,self.ip,self.port=dc,ip,port
    def save(self):
        buf=struct.pack('>B4sH256s',self.dc_id,ipaddress.IPv4Address(self.ip).packed,self.port,self.auth_key.key)
        return '1'+base64.urlsafe_b64encode(buf).decode('ascii')

class NoSessionLeak(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ns = {
            'json': json,'os':os,'sqlite3':sqlite3,'tempfile':tempfile,
            'logging':logging,'logger':logging.getLogger('verify'),
            'hashlib':hashlib,'re':re,'io':io,'zipfile':zipfile,
            'StringSession':StringSession,'AuthKey':AuthKey,
            'api_id_admin':999001,'api_hash_admin':'the-matched-bot-hash',
        }
        extract({
            '_matched_import_api_pair','_account_api_credentials',
            '_read_sqlite_session_row','_string_session_from_sqlite',
            '_phone_from_name','_session_meta_from_json','_build_session_data',
            '_parse_session_upload','_sessions_from_zip', '_looks_like_zip',
            '_extract_session_uploads',
        },cls.ns, CONST)

    def make_pyro(self,src_id=123456,dc=4,marker=7):
        fd,filename=tempfile.mkstemp(suffix='.session');os.close(fd)
        con=sqlite3.connect(filename)
        con.execute('create table sessions (dc_id integer primary key, api_id integer, test_mode integer, auth_key blob, date integer not null, user_id integer, is_bot integer)')
        key=bytes((i+marker)%256 for i in range(256))
        con.execute('insert into sessions values (?,?,?,?,?,?,?)',(dc,src_id,0,key,0,123456789,0))
        con.commit();con.close()
        result=Path(filename).read_bytes();os.remove(filename)
        return result,key

    def test_pyrogram_key_dc_round_trip_exact(self):
        for dc in (1,2,3,4,5):
            blob,key=self.make_pyro(dc=dc)
            meta={}
            encoded=self.ns['_string_session_from_sqlite'](blob, 'test.session',meta)
            parsed=StringSession(encoded)
            self.assertEqual(parsed.auth_key.key,key)
            self.assertEqual(parsed.dc_id,dc)
            self.assertEqual(parsed.port,443)
            self.assertEqual(meta['source_api_id'],123456)
            self.assertEqual(meta['session_key_hash'],hashlib.sha256(key).hexdigest())

    def test_fallback_never_mixes_unrelated_app_id_hash(self):
        blob,_=self.make_pyro(src_id=44444)
        parsed=self.ns['_build_session_data']('test.session',blob)
        self.assertEqual(parsed['source_api_id'],44444)
        self.assertEqual(parsed['api_id'],999001)
        self.assertEqual(parsed['api_hash'],'the-matched-bot-hash')
        self.assertEqual(parsed['api_credentials_source'],'bot_default')

    def test_source_pair_from_sidecar(self):
        blob,_=self.make_pyro(src_id=44444)
        parsed=self.ns['_build_session_data']('test.session',blob,meta={'api_hash':'correct-source-hash'})
        self.assertEqual(parsed['api_id'],44444)
        self.assertEqual(parsed['api_hash'],'correct-source-hash')
        self.assertEqual(parsed['api_credentials_source'],'sidecar')
        self.assertTrue(parsed['source_api_hash_supplied'])

    def test_source_api_id_alone_is_not_a_credential_pair(self):
        blob,_=self.make_pyro(src_id=44444)
        parsed=self.ns['_build_session_data']('test.session',blob,meta={'api_id':55555})
        self.assertEqual(parsed['source_api_id'],55555)
        self.assertEqual(parsed['api_id'],999001)

    def test_old_database_bot_zip_records_repaired_at_runtime(self):
        prior={'session_import_method':'bot_zip','source_api_id':44444,'api_id':44444,'api_hash':'the-matched-bot-hash'}
        self.assertEqual(self.ns['_account_api_credentials'](prior),(999001,'the-matched-bot-hash'))
        custom={'session_import_method':'bot_zip','source_api_id':44444,'api_id':44444,'api_hash':'real-source-hash','source_api_hash_supplied':True}
        self.assertEqual(self.ns['_account_api_credentials'](custom),(44444,'real-source-hash'))
        normal={'api_id':44444,'api_hash':'known-other-hash'}
        self.assertEqual(self.ns['_account_api_credentials'](normal),(44444,'known-other-hash'))

    def test_optional_environment_map_paired(self):
        old=os.environ.get('PYROGRAM_API_CREDENTIALS_JSON')
        try:
            os.environ['PYROGRAM_API_CREDENTIALS_JSON']=json.dumps({'44444':'real-paired-hash'})
            blob,_=self.make_pyro(src_id=44444)
            parsed=self.ns['_build_session_data']('test.session',blob)
            self.assertEqual((parsed['api_id'],parsed['api_hash'],parsed['api_credentials_source']), (44444,'real-paired-hash','mapped'))
        finally:
            if old is None: os.environ.pop('PYROGRAM_API_CREDENTIALS_JSON',None)
            else: os.environ['PYROGRAM_API_CREDENTIALS_JSON']=old

    def test_zip_hundred_distinct_files_keys_and_dc(self):
        out=io.BytesIO()
        with zipfile.ZipFile(out,'w') as z:
            for i in range(100):
                blob,key=self.make_pyro(src_id=10000+i%5,dc=4,marker=i)
                z.writestr(f'account{i:03d}.session',blob)
        entries,skipped=self.ns['_sessions_from_zip'](out.getvalue(),'batch.zip')
        self.assertEqual((len(entries),skipped),(100,0))
        self.assertEqual(len({x['session_key_hash'] for _,x in entries}),100)
        self.assertTrue(all(x['api_id']==999001 for _,x in entries))

class FakeUnauthorized(Exception): pass
class FakeAuthKeyError(Exception): pass
class FakeRPCError(Exception):
    def __init__(self,message):
        self.message=message
        super().__init__(message)

class ErrorAndRPC(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.ns={'asyncio':asyncio,'re':re,'_is_frozen':lambda x: False,
                 'errors':SimpleNamespace(UnauthorizedError=FakeUnauthorized,AuthKeyError=FakeAuthKeyError),
                 'functions': SimpleNamespace(users=SimpleNamespace(GetUsersRequest=lambda x:x)),
                 'types': SimpleNamespace(InputUserSelf=lambda: object(), UserEmpty=type('UserEmpty',(),{})),
                }
        extract({'_session_auth_error_status','_telegram_direct_auth_probe'},self.ns)

    async def test_explicit_revoke_is_unauthorized(self):
        exc=FakeRPCError('SESSION_REVOKED')
        self.assertEqual(self.ns['_session_auth_error_status'](exc)[0],'unauthorized')
        self.assertEqual(self.ns['_session_auth_error_status'](FakeRPCError('AUTH_KEY_UNREGISTERED'))[0],'unauthorized')

    async def test_invalid_api_pair_is_error_not_logout(self):
        self.assertEqual(self.ns['_session_auth_error_status'](FakeRPCError('API_ID_INVALID'))[0],'error')

    async def test_unknown_rpc_not_unconditionally_unauthorized(self):
        self.assertEqual(self.ns['_session_auth_error_status'](FakeRPCError('RPC_INTERNAL_SERVER_ERROR'))[0],'error')

    async def test_positive_direct_auth_without_getstate_false_negative(self):
        class FakeClient:
            def __init__(self):self.calls=0
            async def __call__(self,arg):
                self.calls+=1
                return [SimpleNamespace(id=11,phone='989123456789')]
        client=FakeClient()
        me,status,detail=await self.ns['_telegram_direct_auth_probe'](client)
        self.assertEqual((me.id,status,detail),(11,'ok','SELF_USER_VERIFIED'))
        self.assertEqual(client.calls,1)

    async def test_direct_auth_reports_original_rpc_error(self):
        class Client:
            async def __call__(self,arg): raise FakeRPCError('AUTH_KEY_UNREGISTERED')
        me,status,detail=await self.ns['_telegram_direct_auth_probe'](Client())
        self.assertIsNone(me)
        self.assertEqual((status,detail),('unauthorized','AUTH_KEY_UNREGISTERED'))

    async def test_connection_timeouts_are_not_logout(self):
        class Client:
            async def __call__(self,arg): raise TimeoutError('failed')
        _,status,detail=await self.ns['_telegram_direct_auth_probe'](Client())
        self.assertEqual(status,'error')

class RequeueTests(unittest.TestCase):
    def test_old_false_unauthorized_requeued_only_once(self):
        data=[
            dict(session_import_method='bot_zip',source_api_id=123,health_status='unauthorized',health_detail='NOT_AUTHORIZED'),
            dict(session_import_method='bot_zip',source_api_id=123,health_status='unauthorized',health_detail='SESSION_REVOKED'),
            dict(session_import_method='bot_zip',source_api_id=123,health_status='ok',health_detail='verified'),
        ]
        class FakeColl:
            def update_many(self,query,patch):
                n=0
                for row in data:
                    if row.get('session_import_method') != query['session_import_method']:continue
                    if 'source_api_id' not in row:continue
                    if row.get('health_status') != query['health_status']: continue
                    if row.get('health_detail') not in query['health_detail']['$in']:continue
                    if row.get('health_probe_version') == 2:continue
                    row.update(patch['$set'])
                    for key in patch['$unset']:row.pop(key,None)
                    n+=1
                return SimpleNamespace(modified_count=n)
        ns={'db':{'accounts':FakeColl()},'logger':logging.getLogger('test')}
        extract({'_requeue_legacy_import_auth_checks'},ns)
        self.assertEqual(ns['_requeue_legacy_import_auth_checks'](),1)
        self.assertEqual(data[0]['health_status'],'pending')
        self.assertEqual(data[1]['health_status'],'unauthorized')
        self.assertEqual(data[2]['health_status'],'ok')
        self.assertEqual(ns['_requeue_legacy_import_auth_checks'](),0)

if __name__=='__main__': unittest.main()
