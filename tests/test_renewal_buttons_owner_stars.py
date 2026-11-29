"""Regression tests for renewed subscription UI and owner Stars balance.

The production file has bot/database import side effects, so only AST function
bodies are loaded with fakes; no Telegram connection or real payment occurs.
"""
import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace
import unittest

SOURCE = (Path(__file__).resolve().parents[1] / 'main-v6.py').read_text(encoding='utf-8')
TREE = ast.parse(SOURCE)


def load_function(name, ns):
    node = next(n for n in TREE.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
    node.decorator_list = []
    code = compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])), '<extracted>', 'exec')
    exec(code, ns)
    return ns[name]


class FakeButton:
    @staticmethod
    def inline(label, data):
        return (label, data)
    @staticmethod
    def text(label, resize=False):
        return (label, resize)


class FakeEvent:
    def __init__(self, text='', data=b'', uid=42):
        self.raw_text = text
        self.data = data
        self.sender_id = uid
        self.is_private = True
        self.out = False
        self.messages = []
        self.answered = []
    async def respond(self, text, buttons=None):
        self.messages.append((text, buttons))
    async def edit(self, text, buttons=None):
        self.messages.append((text, buttons))
    async def answer(self, text=None, alert=False):
        self.answered.append((text, alert))


class TestRenewalFlow(unittest.TestCase):
    def test_one_button_in_active_menu(self):
        part = SOURCE[SOURCE.index('async def kb_main('):SOURCE.index('_REPORT_KIND_FA =')]
        self.assertIn('Button.text("🔄 تمدید اشتراک", resize=True)', part)
        self.assertNotIn('Button.text("تمدید استارز", resize=True)', part)
        self.assertNotIn('Button.text("تمدید", resize=True)', part)

    def test_renewal_button_and_legacy_commands(self):
        ns = {'_RENEWAL_TEXT_COMMANDS': ('تمدید', 'تمدید اشتراک', '🔄 تمدید اشتراک', 'تمدید استارز', '/renew', '/renew_stars')}
        predicate = load_function('_is_renewal_text', ns)
        for text in ('🔄 تمدید اشتراک', 'تمدید اشتراک', 'تمدید', 'تمدید استارز', '/renew'):
            self.assertTrue(predicate(FakeEvent(text)))
        e = FakeEvent('🔄 تمدید اشتراک'); e.is_private = False
        self.assertFalse(predicate(e))

    def test_first_select_method_then_plan(self):
        ns = {'Button': FakeButton}
        methods = load_function('_renewal_method_buttons', ns)
        plans = load_function('_renewal_plan_buttons', ns)
        self.assertEqual([row[0][1] for row in methods()[:2]], [b'renew:method:card', b'renew:method:stars'])
        self.assertEqual([row[0][1] for row in plans('card')[:2]], [b'renew:plan:card:normal', b'renew:plan:card:special'])
        self.assertEqual([row[0][1] for row in plans('stars')[:2]], [b'renew:plan:stars:normal', b'renew:plan:stars:special'])
        with self.assertRaises(ValueError):
            plans('crypto')

    def test_tapping_button_shows_payment_methods(self):
        class StopPropagation(Exception): pass
        events = SimpleNamespace(StopPropagation=StopPropagation)
        saved=[]
        async def ctx_pop(uid): saved.append(uid)
        ns={'UID':lambda e:e.sender_id, 'ctx_pop':ctx_pop,
            '_renewal_method_buttons': lambda:[[("card", b'renew:method:card')],[("stars", b'renew:method:stars')]],
            '_renewal_plan_buttons':lambda method:[[(method, method.encode())]], 'events':events}
        fn = load_function('renewal_text_handler', ns)
        ev=FakeEvent('🔄 تمدید اشتراک')
        with self.assertRaises(StopPropagation):
            asyncio.run(fn(ev))
        self.assertEqual(saved, [42])
        self.assertEqual(ev.messages[0][1][0][0][1],b'renew:method:card')

    def test_plan_callback_forces_chosen_payment_method(self):
        class StopPropagation(Exception): pass
        events = SimpleNamespace(StopPropagation=StopPropagation)
        calls=[]
        async def start_purchase(event, plan, **kwargs):
            calls.append((plan, kwargs))
        ns={'events':events, 'start_purchase': start_purchase}
        fn = load_function('renewal_plan_callback', ns)
        for method,plan in [('card','normal'),('stars','special')]:
            ev=FakeEvent(data=f'renew:plan:{method}:{plan}'.encode())
            with self.assertRaises(StopPropagation):
                asyncio.run(fn(ev))
        self.assertEqual(calls, [('normal',{'renewal':True,'forced_method':'card'}), ('special',{'renewal':True,'forced_method':'stars'})])

    def test_stars_packages_show_stars_not_toman(self):
        responses=[]
        stored=[]
        class Ev:
            sender_id=42
            async def reply(self, text, buttons=None): responses.append((text,buttons))
            async def respond(self, text, buttons=None): responses.append((text,buttons))
        class Collection:
            def find_one(self, *args,**kwargs): return None
        async def set_context(uid,ctx): stored.append(ctx)
        ns={'UID':lambda event:event.sender_id, 'PURCHASE_REQUESTS_COL':Collection(),
            'get_packages':lambda plan:[{'days':30,'price':200000,'stars':75,'max_accounts':4},
                                        {'days':60,'price':300000,'stars':0,'max_accounts':8}],
            'txt':lambda uid,key,**kw: 'تومان' if key=='currency' else 'روز',
            'ctx_set':set_context, 'Button':FakeButton}
        fn=load_function('start_purchase',ns)
        asyncio.run(fn(Ev(),'normal',renewal=True,forced_method='stars'))
        labels=[row[0][0] for row in responses[0][1]]
        self.assertIn('⭐ 75 استارز',labels[0])
        self.assertNotIn('تومان',labels[0])
        self.assertFalse(any('60' in item for item in labels))
        self.assertEqual(stored[0]['forced_method'],'stars')

    def test_stars_without_prices_not_offered(self):
        responses=[]
        class Ev:
            sender_id=42
            async def reply(self, text, buttons=None): responses.append((text,buttons))
            async def respond(self, text, buttons=None): responses.append((text,buttons))
        class Collection:
            def find_one(self,*args,**kw): return None
        ns={'UID':lambda event:event.sender_id,'PURCHASE_REQUESTS_COL':Collection(),
            'get_packages':lambda plan:[{'days':30,'price':200000,'stars':0}],
            'txt':lambda uid,key,**kwargs:key, 'Button':FakeButton}
        fn=load_function('start_purchase',ns)
        asyncio.run(fn(Ev(),'normal',renewal=True,forced_method='stars'))
        self.assertIn('تنظیم نشده',responses[0][0])

    def test_stars_revenue_notification_includes_charge_and_owner_is_not_personal_wallet(self):
        self.assertIn('استارز دریافتی ربات', SOURCE)
        self.assertIn('شناسه تراکنش', SOURCE)
        self.assertIn('getMyStarBalance', SOURCE)
        self.assertIn('امکان انتقال مستقیم استارز به کیف پول شخصی ادمین', SOURCE)

    def test_owner_balance_endpoint_parsing(self):
        class Resp:
            def raise_for_status(self): pass
            def json(self): return {'ok':True,'result':{'amount':50,'nanostar_amount':25}}
        class Client:
            def __init__(self, **kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self,*args): pass
            async def post(self, url):
                assert 'getMyStarBalance' in url
                return Resp()
        ns={'httpx':SimpleNamespace(AsyncClient=Client), 'bot_token':'dummy'}
        fn = load_function('_get_bot_stars_balance', ns)
        self.assertEqual(asyncio.run(fn()), (50,25))


if __name__ == '__main__': unittest.main()
