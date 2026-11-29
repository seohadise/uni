"""Isolated regression tests: avoid bot/network import side effects."""
import ast
import asyncio
import datetime
from pathlib import Path
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
MODULE = ast.parse((ROOT / 'main-v6.py').read_text(encoding='utf-8'))


def func(name, ns):
    node = next(n for n in MODULE.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
    node = ast.fix_missing_locations(ast.FunctionDef(name=node.name, args=node.args, body=node.body,
                                     decorator_list=[], returns=node.returns, type_comment=None) if isinstance(node, ast.FunctionDef)
                                     else ast.AsyncFunctionDef(name=node.name, args=node.args, body=node.body,
                                     decorator_list=[], returns=node.returns, type_comment=None))
    exec(compile(ast.Module(body=[node], type_ignores=[]), '<extracted>', 'exec'), ns)
    return ns[name]


class Collection:
    def __init__(self, row=None):
        self.row = row or {}
        self.changes = []
        self.deleted = 0
    def find_one(self, flt, *unused):
        if self.row and (not isinstance(flt, dict) or flt.get('_id', self.row.get('_id')) == self.row.get('_id')):
            return dict(self.row)
        return None
    def update_one(self, flt, update, upsert=False):
        self.changes.append((flt, update))
        if '$set' in update:
            self.row.update(update['$set'])
        return SimpleNamespace(modified_count=1, matched_count=1)
    def delete_one(self, *args): self.deleted += 1
    def delete_many(self, *args): self.deleted += 1


class SubscriptionTests(unittest.TestCase):
    def _env(self, plan, present):
        request_col = Collection({'_id': 'r123', 'user_id': 44, 'status': 'pending', 'plan': plan})
        normal = Collection({'user_id': 44, 'expires_at': 9999999999, 'max_accounts': 3, 'note':'purchase:old'} if present and plan == 'normal' else {})
        plus = Collection({'user_id': 44, 'expires_at': 9999999999, 'max_accounts': 4, 'source':'paid'} if present and plan == 'special' else {})
        called = []
        async def extend_normal(*args, **kw): called.append(('extend_normal', args, kw))
        async def new_normal(*args, **kw): called.append(('new_normal',args,kw))
        def extend_plus(*args,**kw): called.append(('extend_plus',args,kw))
        def new_plus(*args,**kw): called.append(('new_plus',args,kw))
        async def dummy(*args, **kw): return None
        ns = {
            'PURCHASE_REQUESTS_COL': request_col, 'SUBS_COL': normal, 'PLUS_SUBS_COL': plus,
            'ObjectId': lambda x: x, 'datetime': datetime, '_user_id_filter': lambda u: {'user_id':u},
            '_days_left': lambda exp: 1, '_as_expiry_ts':lambda exp:exp,
            '_sub_is_referral':lambda sub:False,'_is_referral_plus':lambda sub:False,
            'get_plus_subscription':lambda u: dict(plus.row) if plus.row else None,
            'get_packages':lambda plan:[{'days':30,'max_accounts':5}],
            'get_subscription_prices':lambda:{}, 'MAIN_ADMIN_ID':1,
            'extend_plus_subscription':extend_plus,'add_plus_subscription':new_plus,
            'extend_user_days':extend_normal,'add_subscription':new_normal,
            '_claim_tx_used':lambda *args: True,'apply_requested_section':lambda u: None,
            'get_plan_name':lambda u, p:p, 'txt': lambda *args, **kw: 'ok',
            'bot':SimpleNamespace(send_message=dummy), 'kb_main': dummy,
            '_ask_unlimited_after_purchase':dummy,'_ask_section_after_purchase':dummy,
            'logger':SimpleNamespace(warning=lambda *a,**k:None, exception=lambda *a,**k:None),
        }
        func('_apply_purchase_entitlement', ns)
        return func('approve_purchase_request', ns), called, request_col, normal, plus

    def test_normal_renew_extends_not_resets(self):
        fn, called, requests, normal, plus = self._env('normal', True)
        ok=asyncio.run(fn({'_id':'r123','user_id':44,'plan':'normal','days':30,'max_accounts':5},approved_by=4))
        self.assertTrue(ok)
        self.assertEqual(called[0][0],'extend_normal')
        self.assertNotIn('new_normal',[x[0] for x in called])
        self.assertEqual(normal.row['max_accounts'],5)

    def test_special_renew_extends_not_resets(self):
        fn, called, *_ = self._env('special', True)
        ok=asyncio.run(fn({'_id':'r123','user_id':44,'plan':'special','days':30,'max_accounts':6},approved_by=4))
        self.assertTrue(ok)
        self.assertEqual(called[0][0],'extend_plus')
        self.assertNotIn('new_plus',[x[0] for x in called])

    def test_new_normal_creates(self):
        fn, called, *_ = self._env('normal',False)
        ok=asyncio.run(fn({'_id':'r123','user_id':44,'plan':'normal','days':30,'max_accounts':5},approved_by=4))
        self.assertTrue(ok)
        self.assertIn('new_normal',[x[0] for x in called])


class InvoiceTests(unittest.TestCase):
    def test_stars_requires_matching_user_and_amount(self):
        col = Collection({'_id':'abc','user_id':44,'payment_method':'stars','stars_amount':60,'status':'pending_stars'})
        ns={'ObjectId':lambda x:x,'PURCHASE_REQUESTS_COL':col}
        fn=func('_stars_request',ns)
        self.assertEqual(fn(b'rpt_stars:abc',44,60)['user_id'],44)
        self.assertIsNone(fn(b'rpt_stars:abc',45,60))
        self.assertIsNone(fn(b'rpt_stars:abc',44,80))
        self.assertIsNone(fn(b'other:abc',44,60))

    def test_renewal_commands(self):
        fn=func('_is_renewal_text',{})
        self.assertTrue(fn(SimpleNamespace(out=False,is_private=True,raw_text='تمدید استارز')))
        self.assertTrue(fn(SimpleNamespace(out=False,is_private=True,raw_text='تمدید')))
        self.assertFalse(fn(SimpleNamespace(out=False,is_private=False,raw_text='تمدید')))

    def test_auto_drop_quarantines_account(self):
        col=Collection({'_id':'a','phone':'123','admin_id':1})
        db={'accounts':col}
        ns={'db':db,'ObjectId':lambda x:x,'_classify_connect_failure':lambda x:'proxy',
            '_ts_now':lambda:123456,'logger':SimpleNamespace(warning=lambda *a,**k:None)}
        fn=func('drop_account', ns)
        asyncio.run(fn('a',reason='PROXY TIMEOUT'))
        self.assertEqual(col.deleted,0)
        self.assertEqual(col.row['health_status'],'error')
        self.assertEqual(col.row['health_detail'],'PROXY TIMEOUT')

    def test_purchase_context_extended_for_bank_transfer(self):
        store=[]
        class R:
            async def set(self,*args,**kw): store.append((args,kw))
        ns={'redis':R(), 'CTX_TTL':900,'_ctx_dumpable':lambda x:x, 'json':__import__('json')}
        fn=func('ctx_set',ns)
        asyncio.run(fn(1,{'mode':'purchase'}))
        self.assertEqual(store[-1][1]['ex'],86400)
        asyncio.run(fn(1,{'mode':'misc'}))
        self.assertEqual(store[-1][1]['ex'],900)


if __name__=='__main__': unittest.main()
