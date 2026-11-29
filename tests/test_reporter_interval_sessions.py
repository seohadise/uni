"""Focused checks for report-account visibility and admin pacing.

Do not import the bot entrypoint: importing it launches a Telegram connection.
"""
import ast
import asyncio
from pathlib import Path
import unittest

from reporter_controls import get_report_delay_seconds, set_report_delay_seconds

ROOT = Path(__file__).resolve().parents[1]


def load_functions(*names, namespace=None):
    tree = ast.parse((ROOT / 'main-v6.py').read_text(encoding='utf-8'))
    wanted = set(names)
    nodes = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in wanted]
    assert {n.name for n in nodes} == wanted
    ns = {} if namespace is None else dict(namespace)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), '<extracted>', 'exec'), ns)
    return ns


class FakeSettings:
    def __init__(self):
        self.value = None

    def find_one(self, query):
        return {'key': query['key'], 'value': self.value} if self.value is not None else None

    def update_one(self, query, payload, upsert=False):
        assert upsert
        self.value = payload['$set']['value']


class ReportDelayTests(unittest.TestCase):
    def test_setting_is_persisted(self):
        col = FakeSettings()
        self.assertEqual(get_report_delay_seconds(col), 2)
        set_report_delay_seconds(col, 60)
        self.assertEqual(get_report_delay_seconds(col), 60)
        set_report_delay_seconds(col, 0)
        self.assertEqual(get_report_delay_seconds(col), 0)
        with self.assertRaises(ValueError):
            set_report_delay_seconds(col, 3601)

    def test_parallel_workers_wait_on_one_shared_gate(self):
        class Clock:
            t = 0.0
            def monotonic(self):
                return self.t

        clock = Clock()
        settings = FakeSettings()
        set_report_delay_seconds(settings, 2)
        starts = []

        async def stop_flag(uid):
            return False

        async def fast_sleep(uid, secs):
            clock.t += secs

        ns = load_functions('_wait_for_report_interval', namespace={
            'asyncio': asyncio,
            'SETTINGS_COL': settings,
            '_get_report_interval_seconds': lambda: get_report_delay_seconds(settings),
            '_time': clock,
            '_report_interval_locks': {},
            '_report_last_attempt_at': {},
            '_stoppable_sleep': fast_sleep,
            'is_stop_flagged': stop_flag,
            '_REPORT_INTERVAL_DEFAULT': 2,
            'logger': __import__('logging').getLogger('test'),
        })

        async def worker():
            self.assertTrue(await ns['_wait_for_report_interval'](1))
            starts.append(clock.t)

        asyncio.run(self._run_workers(worker))
        self.assertEqual(starts, [0.0, 2.0, 4.0])

    def test_change_from_60_to_2_is_respected_while_waiting(self):
        class Clock:
            t = 0.0
            def monotonic(self):
                return self.t

        clock = Clock()
        settings = FakeSettings()
        set_report_delay_seconds(settings, 60)
        slept = []

        async def stop_flag(uid):
            return False

        async def fast_sleep(uid, seconds):
            clock.t += seconds
            slept.append(seconds)
            if len(slept) == 1:
                set_report_delay_seconds(settings, 2)

        ns = load_functions('_wait_for_report_interval', namespace={
            'asyncio': asyncio,
            'SETTINGS_COL': settings,
            '_get_report_interval_seconds': lambda: get_report_delay_seconds(settings),
            '_time': clock,
            '_report_interval_locks': {},
            '_report_last_attempt_at': {},
            '_stoppable_sleep': fast_sleep,
            'is_stop_flagged': stop_flag,
            '_REPORT_INTERVAL_DEFAULT': 2,
            'logger': __import__('logging').getLogger('test'),
        })

        async def run():
            self.assertTrue(await ns['_wait_for_report_interval'](1))
            self.assertTrue(await ns['_wait_for_report_interval'](1))

        asyncio.run(run())
        self.assertEqual(clock.t, 2)
        self.assertEqual(slept, [1.0, 1.0])

    @staticmethod
    async def _run_workers(worker):
        await asyncio.gather(worker(), worker(), worker())


class SessionVisibilityTests(unittest.TestCase):
    def test_report_filter_only_excludes_plant(self):
        ns = load_functions('_account_not_plant_filter', '_account_owner_filter', namespace={
            'POOL_KIND_PLANT': 'plant',
        })
        self.assertEqual(ns['_account_not_plant_filter'](), {'pool_kind': {'$ne': 'plant'}})
        self.assertEqual(ns['_account_owner_filter'](123), {'admin_id': {'$in': [123, '123']}})

    def test_subscription_cap_does_not_hide_own_sessions(self):
        class Accounts:
            def find(self, query):
                if 'admin_id' in query:
                    assert query['admin_id']['$in'] == [123, '123']
                    return [{'_id': f'my-{i}'} for i in range(3)]
                return []

        class Subs:
            def find_one(self, query):
                return {'expires_at': 99999, 'max_accounts': 2}

        base = load_functions('_account_not_plant_filter', '_account_owner_filter', '_own_account_ids', '_all_session_files', namespace={
            'POOL_KIND_PLANT': 'plant',
            'ADMIN_IDS': set(),
            'db': {'accounts': Accounts()},
            'get_plus_subscription': lambda uid: None,
            'SUBS_COL': Subs(),
            '_user_id_filter': lambda uid: {'user_id': uid},
            '_as_expiry_ts': lambda value: value,
            '_days_left': lambda value: 999,
            '_sub_is_referral': lambda sub: False,
            '_collect_shared_admin_account_ids': lambda **kwargs: [],
            '_sub_account_cap': lambda uid: 2,
            'get_main_users': lambda uid: asyncio.sleep(0, result=[]),
            'SHARE_KIND_NORMAL': 'normal',
        })
        result = asyncio.run(base['_all_session_files'](123))
        self.assertEqual(result, ['my-0', 'my-1', 'my-2'])


if __name__ == '__main__':
    unittest.main()
