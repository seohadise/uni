"""Offline subscription and referral regressions. No production DB/network.

These tests execute functions directly from main-v6.py's AST.
"""
import ast
import datetime
import logging
from pathlib import Path
from types import SimpleNamespace
import unittest

SRC = Path(__file__).resolve().parents[1] / 'main-v6.py'
TREE = ast.parse(SRC.read_text(encoding='utf-8'))
FUNCS = {n.name:n for n in TREE.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}

def load(*names, **ns):
    nodes = []
    for name in names:
        n=FUNCS[name]
        n.decorator_list=[]
        nodes.append(n)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), '<production>', 'exec'), ns)
    return ns


def match(doc, query):
    for k,v in query.items():
        if k == '$or':
            if not any(match(doc,q) for q in v): return False
        elif k == '$and':
            if not all(match(doc,q) for q in v): return False
        elif isinstance(v,dict):
            for op,expected in v.items():
                dv=doc.get(k)
                if op=='$in' and dv not in expected:return False
                if op=='$ne' and dv==expected:return False
                if op=='$gt' and (dv is None or dv<=expected):return False
                if op=='$exists' and (k in doc)!=expected:return False
                if op=='$regex':
                    import re
                    if not re.search(expected,str(dv or '')):return False
        elif doc.get(k)!=v:return False
    return True

class Collection:
    def __init__(self,*rows):
        self.rows=[dict(row, _id=i) if '_id' not in row else dict(row) for i,row in enumerate(rows)]
    def find(self,query,projection=None):
        return [dict(d) for d in self.rows if match(d,query)]
    def find_one(self,query):
        return next(iter(self.find(query)),None)
    def count_documents(self,query):
        return len(self.find(query))
    def update_one(self,query,update,upsert=False):
        d=next((x for x in self.rows if match(x,query)),None)
        if d is None and not upsert:
            return SimpleNamespace(modified_count=0,matched_count=0)
        if d is None:
            d={'_id':len(self.rows)}
            d.update(update.get('$setOnInsert',{}))
            self.rows.append(d)
        d.update(update.get('$set',{}))
        if '$inc' in update:
            for k,v in update['$inc'].items():d[k]=d.get(k,0)+v
        return SimpleNamespace(modified_count=1,matched_count=1)
    def update_many(self,query,update):
        hit=0
        for d in self.rows:
            if match(d,query):
                d.update(update.get('$set',{}));hit+=1
        return SimpleNamespace(modified_count=hit)

class Subscriptions(unittest.IsolatedAsyncioTestCase):
    def common(self, normal=None, plus=None):
        now=2_000_000_000
        subs=Collection(*(normal or []))
        pl=Collection(*(plus or []))
        db={'accounts': Collection()}
        ns=load('_user_id_filter','_as_expiry_ts','_days_left',
            '_preferred_sub_document','_get_active_normal_subscription',
            '_get_plus_subscription_raw','_has_active_paid_normal_sub','_sub_is_referral',
            '_is_referral_plus','get_plus_subscription','has_access','can_use_accounts',
            SUBS_COL=subs, PLUS_SUBS_COL=pl, db=db,
            _now_ts=lambda:now,_ts_now=lambda:now,
            ADMIN_IDS={100},is_access_revoked=lambda x:False,
            is_user_blocked=lambda x:False,
            maybe_auto_reset_report_limit=lambda x:None,
            get_main_users=lambda x:self.no_main(),
            get_referral_settings=lambda:{'reward_accounts':2},
            is_partner_sync=lambda x:False, IS_RESELLER=False,
            ACCOUNTS_MIN_SUB_DAYS=4,
            _PAID_PLUS_SOURCES=frozenset({'paid','admin','purchase','panel'}),
            datetime=datetime,dt=datetime,math=__import__('math'))
        return ns
    async def no_main(self):return []
    async def test_live_normal_wins_over_expired_string_duplicate(self):
        now=2_000_000_000
        ns=self.common(normal=[{'user_id':'555','expires_at':now-10,'note':'purchase:old'},
                               {'user_id':555,'expires_at':now+10*86400,'note':'purchase:new',
                                'grant_days':30, 'accounts_allowed':True}])
        self.assertTrue(await ns['has_access'](555))
        self.assertTrue(ns['can_use_accounts'](555))
        self.assertEqual(ns['_get_active_normal_subscription'](555)['note'],'purchase:new')
    async def test_live_paid_plus_wins_over_expired_duplicate(self):
        now=2_000_000_000
        ns=self.common(plus=[{'user_id':'555','expires_at':now-3,'source':'paid','max_accounts':2},
                             {'user_id':555,'expires_at':now+86400,'source':'paid','max_accounts':8}])
        self.assertEqual(ns['get_plus_subscription'](555)['max_accounts'],8)
        self.assertTrue(await ns['has_access'](555))
    async def test_paid_plan_priority_over_longer_referral_duplicate(self):
        now=2_000_000_000
        ns=self.common(normal=[{'user_id':555,'expires_at':now+20*86400,'note':'referral bonus'},
                               {'user_id':'555','expires_at':now+5*86400,'note':'purchase:real',
                                'grant_days':30, 'accounts_allowed':True}],
                       plus=[{'user_id':555,'expires_at':now+20*86400,'source':'referral'},
                             {'user_id':'555','expires_at':now+5*86400,'source':'paid'}])
        self.assertEqual(ns['_get_active_normal_subscription'](555)['note'],'purchase:real')
        self.assertEqual(ns['_get_plus_subscription_raw'](555)['source'],'paid')
        self.assertTrue(ns['can_use_accounts'](555) is False)  # paid plus uses main shared pool

    async def test_expired_subscription_still_expired(self):
        ns=self.common(normal=[{'user_id':'555','expires_at':10000}])
        self.assertFalse(await ns['has_access'](555))
    async def test_paid_normal_overrides_referral_plus_for_pool_choice(self):
        now=2_000_000_000
        ns=self.common(normal=[{'user_id':555,'expires_at':now+86400*20,'note':'purchase:123'}],
                       plus=[{'user_id':555,'expires_at':now+86400,'source':'referral','max_accounts':3}])
        self.assertTrue(ns['_has_active_paid_normal_sub'](555))
        self.assertIsNone(ns['get_plus_subscription'](555))
    async def test_startup_correction_only_touches_proven_referral_rewards(self):
        plus=Collection({'user_id':501,'source':'paid','added_by':0,'max_accounts':3},
                        {'user_id':502,'source':'paid','added_by':502,'max_accounts':3},
                        {'user_id':503,'source':'referral','added_by':0,'max_accounts':5})
        stats=Collection({'user_id':501,'rewards_claimed':1})
        for candidate in plus.find({'source':'paid','added_by':0}):
            if stats.find_one({'user_id':candidate['user_id'],'rewards_claimed':{'$gt':0}}):
                plus.update_one({'_id':candidate['_id'],'source':'paid','added_by':0},
                                {'$set':{'source':'referral'}})
        self.assertEqual([d['source'] for d in plus.rows],['referral','paid','referral'])
        source=SRC.read_text('utf-8')
        self.assertIn('{"source": "paid", "added_by": 0}',source)
        self.assertIn('"rewards_claimed": {"$gt": 0}',source)
        self.assertNotIn('{"source": "referral", "max_accounts": {"$gt": 0}}',source)

class Referrals(unittest.IsolatedAsyncioTestCase):
    async def test_mixed_string_numeric_referred_by_counted(self):
        users=Collection({'user_id':5,'referred_by':123},
                         {'user_id':'6','referred_by':'123'},
                         {'user_id':7,'referred_by':124})
        ns=load('get_referrer_invite_count',BOT_USERS_COL=users)
        self.assertEqual(ns['get_referrer_invite_count'](123),2)
    async def test_existing_user_id_string_can_be_referral(self):
        users=Collection({'user_id':'555','referred_by':None,'referral_locked':False})
        stats=Collection()
        sent=[]
        async def send(uid,msg):sent.append((uid,msg))
        async def credit(uid):pass
        ns=load('_user_id_filter','parse_referral_payload','get_referrer_invite_count',
                'process_start_referral',
                BOT_USERS_COL=users,REFERRER_STATS_COL=stats,
                get_referral_settings=lambda:{'enabled':True,'once_only':False},
                _is_existing_customer=lambda x:False,
                _ts_now=lambda:0,
                bot=SimpleNamespace(send_message=send),
                txt=lambda uid,key,**kw:key,
                credit_referrer_if_needed=credit,
                logger=logging.getLogger('referral-test'),datetime=datetime)
        await ns['process_start_referral'](555,'ref123')
        self.assertEqual(len(users.rows),1)
        self.assertEqual(users.rows[0]['referred_by'],123)
        self.assertEqual(stats.rows[0]['total_invites'],1)
        await ns['process_start_referral'](555,'ref999')
        self.assertEqual(users.rows[0]['referred_by'],123)
        self.assertEqual(len(sent),1)

if __name__=='__main__':unittest.main()
