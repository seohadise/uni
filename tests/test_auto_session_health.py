"""Offline regressions for background checks of Telegram sessions imported via bot.

All tested functions are extracted from production source; no Telegram connections.
"""
import ast
import asyncio
import logging
import os
from pathlib import Path
from types import SimpleNamespace
import unittest

SOURCE = Path(__file__).resolve().parents[1] / 'main-v6.py'
TREE = ast.parse(SOURCE.read_text(encoding='utf8'))
NAMES = {
    n.name: n for n in TREE.body
    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
}


def extract(names, ns):
    nodes = []
    for name in names:
        node = NAMES[name]
        node.decorator_list = []
        nodes.append(node)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), '<source>', 'exec'), ns)
    return ns


class FakeCursor:
    def __init__(self, items):
        self.items = list(items)
    def sort(self, key, order):
        self.items.sort(key=lambda x: x.get(key, ''), reverse=(order == -1))
        return self
    def limit(self, n):
        self.items = self.items[:n]
        return self
    def __iter__(self):
        return iter(self.items)


def match(doc, query):
    for key, condition in query.items():
        if key == '$or':
            if not any(match(doc, sub) for sub in condition):
                return False
            continue
        if key == '$and':
            if not all(match(doc, sub) for sub in condition):
                return False
            continue
        actual = doc.get(key)
        if isinstance(condition, dict):
            for op, expect in condition.items():
                if op == '$exists' and (key in doc) != expect: return False
                if op == '$in' and actual not in expect: return False
                if op == '$lte' and (actual is None or actual > expect): return False
        elif actual != condition:
            return False
    return True


class FakeAccounts:
    def __init__(self, rows):
        self.rows = {str(row['_id']): dict(row) for row in rows}
    def find(self, query, projection=None):
        return FakeCursor([dict(d) for d in self.rows.values() if match(d, query)])
    def find_one(self, query, projection=None):
        return next(iter(self.find(query)), None)
    def update_one(self, query, change):
        row = self.find_one(query)
        if row is None: return SimpleNamespace(modified_count=0)
        actual = self.rows[str(row['_id'])]
        actual.update(change.get('$set', {}))
        for key in change.get('$unset', {}): actual.pop(key, None)
        return SimpleNamespace(modified_count=1)
    def count_documents(self, query):
        return len(list(self.find(query)))


class AutoHealth(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.now = 10000
        self.collection = FakeAccounts([
            {'_id': f'{i:024x}', 'health_status': 'pending'} for i in range(8)
        ])
        self.calls = []
        async def check(session_id):
            self.calls.append(session_id)
            return {'sess': session_id, 'status': 'ok', 'detail': 'verified_online'}
        async def unlocked(session_id):
            return False
        self.check = check
        self.unlocked = unlocked
        self.ns = {
            'asyncio': asyncio,
            'os': os,
            'ObjectId': lambda s: s,
            'db': {'accounts': self.collection},
            'logger': logging.getLogger('auto-health-tests'),
            '_ts_now': lambda: self.now,
            'HEALTH_AUTO_BATCH': 6,
            'HEALTH_AUTO_INTERVAL': 45,
            'HEALTH_AUTO_RETRY': 900,
            '_unchecked_health_sem': asyncio.Semaphore(2),
            '_unchecked_health_tasks': {},
            '_auto_health_wakeup': asyncio.Event(),
            '_probe_account_health': self.check,
            'is_account_locked': self.unlocked,
        }
        extract([
            '_unchecked_health_filter', '_reschedule_health_check',
            '_finish_auto_health_check', '_queue_unchecked_health_checks',
            '_queue_has_due_health_accounts', 'auto_health_verification_worker',
            '_primary_admin_account_totals',
        ], self.ns)

    async def asyncTearDown(self):
        for t in self.ns['_unchecked_health_tasks'].values(): t.cancel()
        await asyncio.gather(*self.ns['_unchecked_health_tasks'].values(), return_exceptions=True)

    async def test_background_drains_all_old_pending_after_restart(self):
        task = asyncio.create_task(self.ns['auto_health_verification_worker']())
        try:
            for i in range(440):
                if len(self.calls) == 8: break
                await asyncio.sleep(.01)
            self.assertEqual(len(self.calls), 8)
            self.assertEqual(self.collection.count_documents({'health_status':'ok'}), 8)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_wakeup_processes_new_import_without_user_click(self):
        self.collection.rows.clear()
        task = asyncio.create_task(self.ns['auto_health_verification_worker']())
        try:
            await asyncio.sleep(.02)
            self.collection.rows['z'] = {'_id':'z', 'health_status':'pending'}
            self.ns['_auto_health_wakeup'].set()
            for i in range(50):
                if 'z' in self.calls: break
                await asyncio.sleep(.01)
            self.assertIn('z', self.calls)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_non_auth_error_gets_delayed_retry_without_fake_logout(self):
        self.collection.rows.clear()
        self.collection.rows['a'] = {'_id':'a', 'health_status':'pending'}
        async def failing(session_id):
            return {'status':'error','detail':'ProxyTimeoutError'}
        self.ns['_probe_account_health'] = failing
        await asyncio.gather(*self.ns['_queue_unchecked_health_checks']())
        row = self.collection.rows['a']
        self.assertEqual(row['health_status'], 'error')
        self.assertEqual(row['health_next_check_at'], self.now + 900)
        self.assertEqual(row['import_verification'], 'retrying')
        self.assertEqual(self.ns['_queue_unchecked_health_checks'](), [])
        self.now += 900
        await asyncio.gather(*self.ns['_queue_unchecked_health_checks']())
        self.assertEqual(self.collection.rows['a']['health_next_check_at'], self.now + 1800)

    async def test_locked_session_is_skipped_and_not_marked_dead(self):
        self.collection.rows.clear()
        self.collection.rows['a'] = {'_id':'a', 'health_status':'pending'}
        async def locked(sid): return True
        self.ns['is_account_locked'] = locked
        await asyncio.gather(*self.ns['_queue_unchecked_health_checks']())
        row = self.collection.rows['a']
        self.assertEqual(row['health_status'], 'pending')
        self.assertEqual(row['health_next_check_at'], self.now+60)
        self.assertEqual(self.calls, [])

    async def test_verified_health_resets_retry_and_excludes_transient(self):
        self.collection.rows['a'] = {'_id':'a','health_status':'error','health_retry_count':5, 'health_next_check_at':self.now-1}
        self.ns['_finish_auto_health_check']('a', {'status':'ok','detail':'proxy'})
        row = self.collection.rows['a']
        self.assertEqual(row['import_verification'], 'verified')
        self.assertEqual(row['health_retry_count'], 0)
        self.assertNotIn('health_next_check_at', row)
        total, healthy, checked = self.ns['_primary_admin_account_totals']()
        self.assertEqual((total, healthy, checked), (9, 1, 1))

    def test_bounded_query_has_due_filter_and_excludes_terminal(self):
        flt = self.ns['_unchecked_health_filter']()
        self.assertTrue(match({'health_status':'pending'}, flt))
        self.assertTrue(match({'health_status':'error'}, flt))
        self.assertFalse(match({'health_status':'error','health_next_check_at':self.now+100}, flt))
        self.assertFalse(match({'health_status':'dead'}, flt))
        self.assertFalse(match({'health_status':'ok'}, flt))

    def test_bot_integration_hooks_exist(self):
        src = SOURCE.read_text('utf-8')
        self.assertIn('loop.create_task(auto_health_verification_worker())', src)
        branch=src.split('elif key == "add_via_session":', 1)[1].split('elif key == "delete_accounts":',1)[0]
        self.assertIn('_auto_health_wakeup.set()', branch)
        self.assertIn('بررسی آنلاین به‌صورت خودکار', branch)

if __name__ == '__main__':
    unittest.main()
