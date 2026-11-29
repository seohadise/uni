"""Regression tests for read-only account counters, with no Telegram/Mongo I/O."""
import ast
import asyncio
import pathlib
import types
import unittest

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "main-v6.py"
NODES = {n.name: n for n in ast.parse(SOURCE.read_text('utf-8')).body
         if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}

def load(*names, **context):
    import copy
    funcs = []
    for name in names:
        func = copy.deepcopy(NODES[name])
        func.decorator_list = []
        funcs.append(func)
    namespace = dict(context)
    exec(compile(ast.Module(body=funcs, type_ignores=[]), '<production>', 'exec'), namespace)
    return namespace

class FakeAccounts:
    def __init__(self, rows, total):
        self.rows = rows
        self.total = total
    def count_documents(self, query):
        return self.total
    def find(self, query, projection):
        ids = set(query['_id']['$in'])
        return [r for r in self.rows if r['_id'] in ids]

class Diagnostics(unittest.IsolatedAsyncioTestCase):
    async def test_free_vs_entitled_and_missing_payload(self):
        # Example: 270 stored; 4 entitled, 2 free, 1 blocked, 1 locked.
        async def list_sess(uid, include_locked=False):
            return ['a','b','c','d']
        async def filter_sess(items, uid):
            return ['a','b']
        db = {'accounts': FakeAccounts([
            {'_id':'a','StringSession':'ok','health_status':'ok'},
            {'_id':'b','StringSession':'ok','health_status':'ok'},
            {'_id':'c','StringSession':'ok','health_status':'frozen'},
            {'_id':'d','StringSession':''}
        ], 270)}
        ns = load('account_pool_diagnostics','format_account_pool_diagnostics',
            ADMIN_IDS={100}, db=db, ObjectId=str,
            list_session_files=list_sess, _filter_unlocked_sessions=filter_sess,
            _blocked_account_ids=lambda: {'d'},
            _account_not_plant_filter=lambda: {'pool_kind':{'$ne':'plant'}},
            get_plus_subscription=lambda uid: {'max_accounts':155},
            _get_active_normal_subscription=lambda uid:None,
            _sub_account_cap=lambda uid:155)
        result = await ns['account_pool_diagnostics'](200)
        self.assertEqual(result['entitled'],4)
        self.assertEqual(result['free'],2)
        self.assertEqual(result['busy'],1)
        self.assertEqual(result['blocked'],1)
        self.assertEqual(result['missing_payload'],1)
        self.assertEqual(result['last_unhealthy'],1)
        self.assertIsNone(result['stored_report'])
        text = ns['format_account_pool_diagnostics'](result)
        self.assertIn('155',text)
        self.assertNotIn('270',text)  # hide global account inventory from normal users

    async def test_admin_can_see_stored_distinct_from_available(self):
        async def list_sess(uid, include_locked=False):
            return ['a','b']
        async def filter_sess(items, uid):
            return ['a']
        ns=load('account_pool_diagnostics','format_account_pool_diagnostics',
            ADMIN_IDS={100}, db={'accounts':FakeAccounts([
                {'_id':'a','StringSession':'ok'},
                {'_id':'b','StringSession':'ok'},
            ], 250)}, ObjectId=str,
            list_session_files=list_sess, _filter_unlocked_sessions=filter_sess,
            _blocked_account_ids=lambda: set(),
            _account_not_plant_filter=lambda: {},
            get_plus_subscription=lambda uid: None,
            _get_active_normal_subscription=lambda uid:None,
            _sub_account_cap=lambda uid:0)
        result = await ns['account_pool_diagnostics'](100)
        self.assertEqual(result['stored_report'],250)
        self.assertEqual(result['entitled'],2)
        self.assertEqual(result['free'],1)
        self.assertIsNone(result['plus_cap'])
        self.assertIn('250',ns['format_account_pool_diagnostics'](result))
        self.assertIn('1',ns['format_account_pool_diagnostics'](result))

    def test_context_error_does_not_claim_missing_telegram_session(self):
        body=ast.get_source_segment(SOURCE.read_text('utf-8'),NODES['on_dialog_choose'])
        self.assertIn('منوی قبلی',body)
        self.assertIn('ctx_get(uid)',body)
        self.assertIn('connect_session_client(sess0)',body)

if __name__=='__main__': unittest.main()
