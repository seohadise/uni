"""Offline regression tests for safe session import (no real Telegram/DB calls)."""
from __future__ import annotations

import ast
import asyncio
import io
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]


class FakeAuthKey:
    def __init__(self, data):
        self.key = data


class FakeStringSession:
    def __init__(self, data=None):
        self.dc_id = None
        self.auth_key = FakeAuthKey(b'X' * 256) if data else None

    def set_dc(self, dc, address, port):
        self.dc_id = dc

    def save(self):
        return 'test-session-for-offline-validation'


def load_functions(path, names, namespace, include_constants=()):
    tree = ast.parse(Path(path).read_text(encoding='utf-8'))
    keep = []
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names:
            keep.append(n)
        if isinstance(n, (ast.Assign, ast.AnnAssign)):
            targets = n.targets if isinstance(n, ast.Assign) else [n.target]
            if any(isinstance(t, ast.Name) and t.id in include_constants for t in targets):
                keep.append(n)
    exec(compile(ast.Module(body=keep, type_ignores=[]), '<test-extracted>', 'exec'), namespace)
    return namespace


def fixture_sqlite():
    fd, path = tempfile.mkstemp(suffix='.session')
    os.close(fd)
    try:
        con = sqlite3.connect(path)
        con.execute('create table sessions (dc_id integer primary key, api_id integer, test_mode integer, auth_key blob, date integer not null, user_id integer, is_bot integer)')
        con.execute('insert into sessions values (?,?,?,?,?,?,?)', (4, 12345, 0, b'X'*256, 0, 42, 0))
        con.commit()
        con.close()
        return Path(path).read_bytes()
    finally:
        os.remove(path)


class UploadParsing(unittest.TestCase):
    def parser(self):
        ns = {
            'asyncio': asyncio, 'os': os, 'io': io, 'zipfile': zipfile,
            'sqlite3': sqlite3, 'tempfile': tempfile, 're': re, 'json': json, 'hashlib': hashlib,
            'logger': logging.getLogger('offline'), 'StringSession': FakeStringSession,
            'AuthKey': FakeAuthKey, 'api_id_admin': 12345, 'api_hash_admin': 'test-hash',
        }
        return load_functions(ROOT / 'main-v6.py', {
            '_read_sqlite_session_row', '_string_session_from_sqlite',
            '_phone_from_name', '_session_meta_from_json', '_matched_import_api_pair', '_build_session_data',
            '_parse_session_upload', '_sessions_from_zip', '_looks_like_zip',
            '_extract_session_uploads',
        }, ns, {
            '_SQLITE_MAGIC', '_ZIP_MAX_MEMBERS', '_ZIP_MAX_MEMBER_BYTES',
            '_ZIP_MAX_TOTAL_BYTES', '_TELEGRAM_DC_IPV4',
        })

    def test_bot_uploads_hundred_pyrogram_sessions(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as z:
            for i in range(100):
                z.writestr(f'folder/98912345{i:04d}.session', fixture_sqlite())
        results, skipped = self.parser()['_extract_session_uploads']('files.zip', buf.getvalue())
        self.assertEqual((len(results), skipped), (100, 0))
        self.assertEqual(len({row['phone'] for _, row in results}), 100)

    def test_pyrogram_api_id_is_preserved_in_bot_upload(self):
        parsed, skipped = self.parser()['_extract_session_uploads']('account.session', fixture_sqlite())
        self.assertEqual(skipped, 0)
        self.assertEqual(len(parsed), 1)
        row = parsed[0][1]
        self.assertEqual(row['api_id'], 12345)
        self.assertEqual(row['source_api_id'], 12345)
        self.assertEqual(row['source_user_id'], 42)
        self.assertEqual(len(row['session_key_hash']), 64)

    def test_api_rejects_decompression_bomb(self):
        ns = {
            'io': io, 'os': os, 'zipfile': zipfile, 'json': json,
            'sqlite3': sqlite3, 'tempfile': tempfile, 're': re,
            'StringSession': FakeStringSession, 'AuthKey': FakeAuthKey,
        }
        load_functions(ROOT / 'api/services/accounts.py', {
            '_string_session_from_sqlite', '_parse_json_session',
            '_phone_from_name', 'extract_sessions',
        }, ns, {
            '_SQLITE_MAGIC', '_TELEGRAM_DC_IPV4', '_SESSION_ZIP_MAX_FILES',
            '_SESSION_ZIP_MAX_ENTRY_BYTES', '_SESSION_ZIP_MAX_TOTAL_BYTES',
        })
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr('big.session', b'A' * (6 * 1024 * 1024))
        with self.assertRaisesRegex(ValueError, 'too_large'):
            ns['extract_sessions']('big.zip', buf.getvalue())

    def test_api_uploads_hundred_pyrogram_sessions(self):
        ns = {
            'io': io, 'os': os, 'zipfile': zipfile, 'json': json,
            'sqlite3': sqlite3, 'tempfile': tempfile, 're': re,
            'StringSession': FakeStringSession, 'AuthKey': FakeAuthKey,
        }
        load_functions(ROOT / 'api/services/accounts.py', {
            '_string_session_from_sqlite', '_parse_json_session',
            '_phone_from_name', 'extract_sessions',
        }, ns, {
            '_SQLITE_MAGIC', '_TELEGRAM_DC_IPV4', '_SESSION_ZIP_MAX_FILES',
            '_SESSION_ZIP_MAX_ENTRY_BYTES', '_SESSION_ZIP_MAX_TOTAL_BYTES',
        })
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            for i in range(100):
                z.writestr(f'folder/98912345{i:04d}.session', fixture_sqlite())
        self.assertEqual(len(ns['extract_sessions']('100.zip', buf.getvalue())), 100)


class AccountVerification(unittest.IsolatedAsyncioTestCase):
    def build(self, proxy_plan, direct_plan):
        states = []
        class FakeClient:
            def __init__(self, *args, **kwargs):
                self.via_proxy = bool(kwargs.get('proxy'))
                self.result = proxy_plan if self.via_proxy else direct_plan
                states.append(self)
            async def connect(self):
                if isinstance(self.result, Exception):
                    raise self.result
            async def get_me(self):
                if isinstance(self.result, Exception):
                    raise self.result
                return self.result
            async def disconnect(self):
                pass
        ns = {
            'asyncio': asyncio, 'StringSession': FakeStringSession,
            'api_id_admin': 12345, 'api_hash_admin': 'test-hash',
            '_pick_device_profile': lambda: {'model': 'test'},
            '_assign_proxy_to_user_data': lambda data: data.update(proxy_id='proxy1'),
            'proxy_by_id': lambda id: {'id': 'proxy1'},
            'proxy_client_kwargs': lambda proxy: {'proxy': 'stub'},
            '_client_device_kwargs': lambda p: {},
            'TelegramClient': FakeClient,
            '_normalize_account_phone': lambda p: '+' + str(p).lstrip('+'),
            '_find_account_by_phone': lambda p: False,
            'POOL_KIND_REPORT': 'report',
            '_classify_session_error': lambda e: 'session_file_timeout' if isinstance(e, (TimeoutError, asyncio.TimeoutError)) else 'session_file_invalid',
            'logger': logging.getLogger('offline'),
        }
        load_functions(ROOT / 'main-v6.py', {'add_account_by_session'}, ns)
        return ns['add_account_by_session'], states

    async def test_proxy_failure_retries_direct_without_false_logout(self):
        user = type('Me', (), {'phone': '989123456789', 'id': 77})()
        verify, states = self.build(None, user)
        data, error = await verify(None, {'StringSession': 'fake', 'phone': '989123456789'})
        self.assertIsNone(error)
        self.assertEqual(data['health_status'], 'pending')
        self.assertNotIn('proxy_id', data)
        self.assertEqual(len(states), 2)

    async def test_both_unauthorized_are_reported_unauthorized(self):
        verify, states = self.build(None, None)
        data, error = await verify(None, {'StringSession': 'fake'})
        self.assertIsNone(data)
        self.assertEqual(error, 'session_file_unauthorized')
        self.assertEqual(len(states), 2)

    async def test_network_timeout_is_not_reported_as_logout(self):
        verify, states = self.build(asyncio.TimeoutError(), asyncio.TimeoutError())
        data, error = await verify(None, {'StringSession': 'fake'})
        self.assertIsNone(data)
        self.assertEqual(error, 'session_file_timeout')
        self.assertEqual(len(states), 2)


if __name__ == '__main__':
    unittest.main()
