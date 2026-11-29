"""Offline regression for total-entitled count and lock-safe session queue.
No Telegram/API/Mongo connections, no real reporting operations.
"""
import ast
import asyncio
import copy
import pathlib
import random
import types
import unittest

SOURCE = pathlib.Path(__file__).resolve().parents[1] / 'main-v6.py'
TREE = ast.parse(SOURCE.read_text('utf8'))
NODES = {node.name: node for node in TREE.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


def load(*names, **deps):
    functions = []
    for name in names:
        node = copy.deepcopy(NODES[name]); node.decorator_list = []
        functions.append(node)
    ns = dict(deps)
    exec(compile(ast.Module(body=functions, type_ignores=[]), '<production>', 'exec'), ns)
    return ns


class FakeRedis:
    def __init__(self): self.data = {}
    async def get(self, key): return self.data.get(key)
    async def set(self, key, val, *, ex=None, nx=False):
        if nx and key in self.data: return False
        self.data[key] = str(val)
        return True
    async def delete(self, key): self.data.pop(key, None)
    async def expire(self, key, ttl): return key in self.data


class CountAndLocks(unittest.IsolatedAsyncioTestCase):
    async def test_busy_does_not_reduce_entitlement_or_approved_cap(self):
        full = [f's{i}' for i in range(155)]
        busy = set(full[:35])
        async def entitled(uid, *, include_locked=False):
            if include_locked: return full
            return [s for s in full if s not in busy]
        async def free(items, uid):
            return [s for s in items if s not in busy]
        ns = load('report_entitled_pool_with_busy', 'choose_report_accounts',
                  list_session_files=entitled, _filter_unlocked_sessions=free,
                  _blocked_account_ids=lambda: set(), random=random.Random(17))
        pool, busy_count = await ns['report_entitled_pool_with_busy'](50)
        self.assertEqual((len(pool),busy_count),(155,35))
        selected = await ns['choose_report_accounts'](50,pool,155)
        self.assertEqual(len(selected),155)
        self.assertEqual(set(selected),set(full))
        self.assertTrue(all(s not in busy for s in selected[:120]))
        only_free = await ns['choose_report_accounts'](50,pool,100)
        self.assertEqual(len(only_free),100)
        self.assertTrue(all(s not in busy for s in only_free))

    async def test_blocked_not_counted_but_busy_still_counted(self):
        async def entitled(uid, *, include_locked=False): return ['a','a','b','c']
        async def free(items, uid): return ['a']
        ns = load('report_entitled_pool_with_busy', list_session_files=entitled,
                  _blocked_account_ids=lambda:{'c'}, _filter_unlocked_sessions=free)
        pool, busy = await ns['report_entitled_pool_with_busy'](1)
        self.assertEqual(pool, ['a','b'])
        self.assertEqual(busy, 1)

    async def test_atomic_claim_never_overwrites_other_running_job(self):
        redis = FakeRedis(); redis.data['lock:a'] = '900'
        async def owner(sess):
            value = await redis.get(f'lock:{sess}')
            return int(value) if value else None
        async def locked(sess): return bool(await owner(sess))
        ns = load('claim_report_session', _lock_owner=owner,
                  is_account_locked=locked, redis=redis, LOCK_TTL=720)
        self.assertFalse(await ns['claim_report_session']('a', 55))
        self.assertEqual(await redis.get('lock:a'), '900')
        await redis.delete('lock:a')
        self.assertTrue(await ns['claim_report_session']('a', 55))
        self.assertEqual(await redis.get('lock:a'),'55')
        self.assertTrue(await ns['claim_report_session']('a', 55))
        self.assertFalse(await ns['claim_report_session']('a', 66))
        self.assertEqual(await redis.get('lock:a'),'55')

    async def test_prompt_shows_total_instead_of_free(self):
        sent = []
        class Conv:
            async def __aenter__(self): return self
            async def __aexit__(self, *a): pass
            async def send_message(self, text, **kwargs): sent.append(text)
        async def next_resp(conv): return types.SimpleNamespace(raw_text='155')
        ns = load('ask_num_accounts', txt=lambda uid,key,**kw: (f'چند اکانت استفاده بشه؟ (حداکثر {kw["max"]})'
                                                                    if key=='how_many_accounts' else f'OK:{key}'),
                  standard_conversation=lambda uid, timeout:Conv(),
                  conv_cancel_buttons=lambda uid:[], menu_safe_response=next_resp,
                  MenuInterrupt=type('MenuInterrupt',(Exception,),{}), asyncio=asyncio)
        number = await ns['ask_num_accounts'](types.SimpleNamespace(), 50,
                                               [f's{i}' for i in range(155)], busy=35)
        self.assertEqual(number, 155)
        self.assertIn('تعداد کل اکانت‌های مجاز: 155',sent[0])
        self.assertIn('35 اکانت',sent[0])

    def test_worker_and_cleanup_respect_other_owners(self):
        code = SOURCE.read_text('utf8')
        worker = ast.get_source_segment(code, NODES['start_continuous_report'])
        cleanup = ast.get_source_segment(code, NODES['clear_report_runtime'])
        self.assertIn('if not await claim_report_session(sess, uid):',worker)
        self.assertIn('await queue.put(sess)',worker)
        self.assertIn('if await _lock_owner(sess) == uid:',worker)
        self.assertIn('if await _lock_owner(sess) == int(uid):',cleanup)
        self.assertNotIn('await lock_account(_sess, uid)',worker)
        self.assertIn('preflight_ready = await _filter_unlocked_sessions(pool, uid)',worker)
        self.assertIn('joined + retryable + waiting_for_unlock',worker)
        self.assertIn('await _active_report_pool_is_entitled(uid, requested_pool)',worker)
        self.assertNotIn('entitled_now = set(await list_session_files(uid, include_locked=True))',worker)


if __name__ == '__main__': unittest.main()
