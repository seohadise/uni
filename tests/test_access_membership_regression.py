"""Offline regressions for entitlement isolation and honest membership handling.

Loads small functions from the production Python AST; no Telegram connection,
no real account actions, and no production database are required.
"""
import ast
import asyncio
import datetime
import pathlib
import types
import unittest

SOURCE = pathlib.Path(__file__).resolve().parents[1] / 'main-v6.py'
NODES = {
    f.name: f for f in ast.parse(SOURCE.read_text('utf-8')).body
    if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
}

def load(*names, **namespace):
    code = []
    for name in names:
        f = NODES[name]
        f.decorator_list = []
        code.append(f)
    ns = dict(namespace)
    exec(compile(ast.Module(body=code, type_ignores=[]), '<production>', 'exec'), ns)
    return ns

class FakeAccounts:
    def __init__(self, *rows):
        self.rows = list(rows)
        self.queries = []
    def find(self, query, *args):
        self.queries.append(query)
        def matches(row):
            for k,v in query.items():
                if k == '$and':
                    if not all(matches_alt(row, x) for x in v):
                        return False
                elif isinstance(v,dict):
                    if '$in' in v and row.get(k) not in v['$in']:
                        return False
                    if '$ne' in v and row.get(k) == v['$ne']:
                        return False
                elif row.get(k) != v:
                    return False
            return True
        def matches_alt(row,query):
            return all(row.get(k) == v for k,v in query.items())
        return [dict(x) for x in self.rows if matches(x)]

class Entitlement(unittest.IsolatedAsyncioTestCase):
    def setup_ns(self, normal=None, plus=None):
        accounts = FakeAccounts(
            {'_id':'admin_a','admin_id':100},
            {'_id':'admin_b','admin_id':'100','share_kind':'plus'},
            {'_id':'admin_c','admin_id':200},
            {'_id':'referral_tagged','admin_id':900,'share_kind':'referral'},
            {'_id':'stranger','admin_id':900},
            {'_id':'plant','admin_id':100,'pool_kind':'plant'},
            {'_id':'own','admin_id':55},
        )
        import datetime as dt
        ns = load('_all_session_files','_active_report_pool_is_entitled','has_access','_own_account_ids',
                  '_account_owner_filter','_account_not_plant_filter',
                  '_account_share_kind','_share_kind_allows',
                  '_collect_shared_admin_account_ids',
                  ADMIN_IDS={100,200}, db={'accounts':accounts},
                  is_access_revoked=lambda uid:False,
                  is_user_blocked=lambda uid:False,
                  _get_active_normal_subscription=lambda uid:normal,
                  get_plus_subscription=lambda uid:plus,
                  _is_referral_plus=lambda row:row.get('source')=='referral',
                  _effective_referral_cap=lambda cap:min(cap,2),
                  is_account_locked=lambda sid:asyncio.sleep(0,result=False),
                  SHARE_KIND_REFERRAL='referral',SHARE_KIND_NORMAL='normal',SHARE_KIND_PLUS='plus',
                  POOL_KIND_PLANT='plant',
                  maybe_auto_reset_report_limit=lambda uid:None)
        return ns, accounts

    async def test_no_subscription_blocks_even_owned_and_partner_sessions(self):
        ns,db = self.setup_ns()
        self.assertFalse(await ns['has_access'](55))
        self.assertEqual(await ns['_all_session_files'](55),[])
        self.assertEqual(db.queries,[])

    async def test_normal_can_only_access_own_accounts(self):
        ns, _ = self.setup_ns(normal={'expires_at':2_100_000_000})
        self.assertTrue(await ns['has_access'](55))
        self.assertEqual(await ns['_all_session_files'](55),['own'])

    async def test_paid_plus_cap_is_total_and_excludes_other_users(self):
        ns,_=self.setup_ns(plus={'source':'paid','max_accounts':2,'admin_id':100})
        self.assertEqual(len(await ns['_all_session_files'](55)),2)
        self.assertEqual(await ns['_all_session_files'](55),['own','admin_a'])
        self.assertNotIn('stranger',await ns['_all_session_files'](55))

    async def test_admin_accounts_have_no_subscriber_cap(self):
        ns,_=self.setup_ns()
        self.assertTrue(await ns['has_access'](100))
        self.assertEqual(len(await ns['_all_session_files'](100)),6)

    async def test_zero_or_invalid_plus_cap_denies_all_sessions(self):
        for cap in (0,None,'wrong'):
            ns,_=self.setup_ns(plus={'source':'paid','max_accounts':cap})
            self.assertEqual(await ns['_all_session_files'](55),[])

    async def test_referral_bonus_cannot_borrow_paid_pool(self):
        ns,_=self.setup_ns(plus={'source':'referral','max_accounts':3})
        self.assertEqual(await ns['_all_session_files'](55),['referral_tagged'])

    async def test_revoked_subscription_denies_sessions(self):
        ns,_=self.setup_ns(plus={'source':'paid','max_accounts':4})
        ns['is_access_revoked']=lambda uid:True
        self.assertFalse(await ns['has_access'](55))
        self.assertEqual(await ns['_all_session_files'](55),[])

    async def test_active_pool_remains_authorized_when_locks_change_pool_order(self):
        plus={'source':'paid','max_accounts':2,'admin_id':100}
        ns, _ = self.setup_ns(plus=plus)
        original=await ns['_all_session_files'](55)
        self.assertEqual(original,['own','admin_a'])
        ns['is_account_locked']=lambda sid:asyncio.sleep(0,result=sid=='admin_a')
        different_selection=await ns['_all_session_files'](55)
        self.assertEqual(different_selection,['own','admin_b'])
        self.assertTrue(await ns['_active_report_pool_is_entitled'](55,original))

    async def test_active_pool_stops_when_admin_reduces_approved_cap(self):
        plus={'source':'paid','max_accounts':2,'admin_id':100}
        ns, _ = self.setup_ns(plus=plus)
        original=await ns['_all_session_files'](55)
        self.assertTrue(await ns['_active_report_pool_is_entitled'](55,original))
        plus['max_accounts']=1
        self.assertFalse(await ns['_active_report_pool_is_entitled'](55,original))

    async def test_active_pool_disallows_expired_or_removed_subscription(self):
        plus={'source':'paid','max_accounts':2,'admin_id':100}
        ns,_=self.setup_ns(plus=plus)
        original=await ns['_all_session_files'](55)
        ns['get_plus_subscription']=lambda uid:None
        self.assertFalse(await ns['_active_report_pool_is_entitled'](55,original))

    async def test_active_pool_disallows_non_admin_session_or_changed_share_kind(self):
        plus={'source':'paid','max_accounts':4,'admin_id':100}
        ns,accounts=self.setup_ns(plus=plus)
        self.assertFalse(await ns['_active_report_pool_is_entitled'](55,['stranger']))
        self.assertTrue(await ns['_active_report_pool_is_entitled'](55,['admin_a']))
        for row in accounts.rows:
            if row['_id']=='admin_a':
                row['share_kind']='referral'
        self.assertFalse(await ns['_active_report_pool_is_entitled'](55,['admin_a']))

    async def test_normal_subscription_can_keep_running_with_owned_accounts_only(self):
        ns,_=self.setup_ns(normal={'expires_at':2_100_000_000})
        self.assertTrue(await ns['_active_report_pool_is_entitled'](55,['own']))
        self.assertFalse(await ns['_active_report_pool_is_entitled'](55,['admin_a']))

    async def test_referral_pool_stays_isolated_during_revalidation(self):
        ns,_=self.setup_ns(plus={'source':'referral','max_accounts':2})
        self.assertTrue(await ns['_active_report_pool_is_entitled'](55,['referral_tagged']))
        self.assertFalse(await ns['_active_report_pool_is_entitled'](55,['admin_a']))

class Membership(unittest.IsolatedAsyncioTestCase):
    async def status(self, initial, kind='username', pending=False):
        peer=object()
        responses=iter(initial)
        async def membership(client, actual):
            return next(responses)
        async def join(*args,**kwargs):
            return 'pending' if pending else peer
        ns=load('join_group_with_status',
            _parse_target=lambda s:(kind,s), join_group=join,
            check_membership=membership,
            _is_valid_peer=lambda p:p is peer,
            asyncio=types.SimpleNamespace(sleep=lambda seconds:asyncio.sleep(0)))
        return await ns['join_group_with_status'](object(),'some_link')

    async def test_joined_means_verified(self):
        self.assertEqual((await self.status(['joined']))['status'],'joined')
    async def test_public_peer_is_not_membership_proof(self):
        result=await self.status(['not_member','not_member'])
        self.assertEqual(result['status'],'failed')
        self.assertEqual(result['reason'],'not_member')
    async def test_unverifiable_membership_is_not_joined(self):
        result=await self.status(['failed'])
        self.assertEqual(result['status'],'failed')
        self.assertEqual(result['reason'],'membership_unverified')
    async def test_invite_approval_stays_pending(self):
        result=await self.status([],kind='invite',pending=True)
        self.assertEqual(result['status'],'pending')

class LoginAndProfile(unittest.IsolatedAsyncioTestCase):
    def test_password_flood_is_explained_not_automatically_retried(self):
        ns=load('_phone_login_error_message',
                _rpc_err_info=lambda e:str(e),
                txt=lambda uid,key,**params:f'{key} {params}',)
        self.assertIn('تلگرام',ns['_phone_login_error_message'](55,Exception('PHONE_PASSWORD_FLOOD:406')))
        self.assertIn('error_occurred',ns['_phone_login_error_message'](55,Exception('OTHER_ERROR')))

    async def test_numeric_profile_id_not_modified_into_channel_id(self):
        attempted=[]
        class Client:
            async def get_entity(self,tid):
                attempted.append(tid)
                raise LookupError('not in cache')
        async def fallback(*args,**kwargs):
            return None
        ns=load('_resolve_profile_peer',
                normalize_chat_target=lambda s:s,
                _parse_target=lambda s:('id',s),
                _is_frozen=lambda e:False,
                _is_valid_peer=lambda p:False,
                _entity_to_peer=lambda x:x,
                join_group=fallback,
                logger=types.SimpleNamespace(warning=lambda *a,**kw:None))
        self.assertIsNone(await ns['_resolve_profile_peer'](Client(),'123456'))
        self.assertEqual(attempted,[123456])

if __name__=='__main__':unittest.main()

class StaticWiring(unittest.TestCase):
    def test_execution_revalidates_stale_session_pool(self):
        body=ast.get_source_segment(SOURCE.read_text('utf-8'),NODES['start_continuous_report'])
        # Revalidate paid access against the full ownership/share-kind pool,
        # not an unstable lock-prioritized slice of max_accounts.
        self.assertIn('await _active_report_pool_is_entitled(uid, requested_pool)',body)
        self.assertIn('existing = set(await list_session_files(uid, include_locked=True))',body)
    def test_miniapp_uses_entitlement_pool_instead_of_raw_own_accounts(self):
        body=ast.get_source_segment(SOURCE.read_text('utf-8'),NODES['_handle_miniapp_job'])
        self.assertNotIn('own = _own_account_ids(uid)',body)
        self.assertIn('pool, _busy = await report_pool_with_busy(uid)',body)
    def test_zero_limit_label_never_says_unlimited(self):
        ns=load('_fmt_account_cap')
        self.assertEqual(ns['_fmt_account_cap'](0),'0')
        self.assertEqual(ns['_fmt_account_cap'](3),'3')

class ActiveJobRevalidation(unittest.TestCase):
    def test_running_job_checks_entitlement_without_reselecting_locked_accounts(self):
        body=ast.get_source_segment(SOURCE.read_text('utf-8'),NODES['start_continuous_report'])
        self.assertIn('still_allowed = await _active_report_pool_is_entitled(uid, pool)',body)
        self.assertNotIn('all(sess in allowed_ids for sess in pool)',body)
