"""Bot uploader regression tests. No Telegram network, MongoDB or secret uploads."""
import ast
import hashlib
import logging
import re
import unittest
from pathlib import Path
from test_session_import_patch import FakeStringSession, load_functions

SOURCE = Path(__file__).resolve().parents[1] / 'main-v6.py'


class BotZipOfflineImport(unittest.TestCase):
    def setUp(self):
        self.ns = dict(
            StringSession=FakeStringSession,
            api_id_admin=99,
            api_hash_admin='fake-hash',
            hashlib=hashlib,
            re=re,
            logger=logging.getLogger('offline-upload'),
            _normalize_account_phone=lambda p: '+' + str(p).lstrip('+') if p else '',
            _pick_device_profile=lambda: {'device_model': 'test'},
            _assign_proxy_to_user_data=lambda row: row,
            POOL_KIND_REPORT='report',
        )
        load_functions(SOURCE, {'prepare_bot_session_import'}, self.ns)

    def test_valid_session_is_saved_without_live_auth(self):
        row, err = self.ns['prepare_bot_session_import']({
            'StringSession': 'fake-valid-string',
            'phone': '+989123456789',
            'api_id': 27227391,
            'api_hash': 'placeholder-hash',
            'source_user_id': 1234,
        })
        self.assertIsNone(err)
        self.assertEqual(row['api_id'], 27227391)
        self.assertEqual(row['phone'], '+989123456789')
        self.assertEqual(row['source_user_id'], 1234)
        self.assertEqual(row['health_status'], 'pending')
        self.assertEqual(row['import_verification'], 'pending')
        self.assertNotIn('health_checked_at', row)

    def test_no_filename_phone_uses_stable_fingerprint_placeholder(self):
        row, err = self.ns['prepare_bot_session_import']({'StringSession': 'fake-session'})
        self.assertIsNone(err)
        self.assertTrue(row['phone'].startswith('session_'))
        self.assertEqual(len(row['session_key_hash']), 64)

    def test_invalid_string_is_rejected(self):
        row, err = self.ns['prepare_bot_session_import']({'StringSession': ''})
        self.assertIsNone(row)
        self.assertEqual(err, 'session_file_invalid')

    def test_bot_upload_no_longer_blocks_on_get_me(self):
        src = SOURCE.read_text('utf8')
        branch = src.split('elif key == "add_via_session":', 1)[1].split('elif key == "delete_accounts":', 1)[0]
        self.assertIn('prepare_bot_session_import(data)', branch)
        self.assertNotIn('await add_account_by_session(event, data)', branch)
        self.assertIn('"import_verification": "pending"', src)


if __name__ == '__main__':
    unittest.main()
