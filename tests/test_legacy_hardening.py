"""Offline security and consistency regressions for legacy Reporter issues.

All production functions are loaded from AST; no live Telegram, Redis, or Mongo
connections are used. Not a substitute for live integration/permission tests.
"""
import ast
import asyncio
import datetime
import logging
from pathlib import Path
from types import SimpleNamespace
import unittest

TREE = ast.parse((Path(__file__).parents[1] / "main-v6.py").read_text(encoding="utf-8"))


def load(name, ns):
    n = next(n for n in TREE.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
    n.decorator_list = []
    exec(compile(ast.Module(body=[n], type_ignores=[]), "<legacy-patch>", "exec"), ns)
    return ns[name]


class FakePurchaseCol:
    def __init__(self, status="pending"):
        self.doc = {"_id": "abc", "status": status}
        self.history = []

    def update_one(self, flt, mutation):
        if flt.get("_id") != self.doc["_id"]:
            return SimpleNamespace(modified_count=0)
        expected = flt.get("status")
        if isinstance(expected, dict):
            if self.doc["status"] not in expected.get("$in", ()):
                return SimpleNamespace(modified_count=0)
        elif expected is not None and expected != self.doc["status"]:
            return SimpleNamespace(modified_count=0)
        self.history.append((self.doc["status"], mutation["$set"].get("status")))
        self.doc.update(mutation["$set"])
        return SimpleNamespace(modified_count=1)


class Purchases(unittest.IsolatedAsyncioTestCase):
    def setup_test(self, provision):
        store = FakePurchaseCol()
        async def noop(*args, **kwargs):
            return None
        ns = {
            "PURCHASE_REQUESTS_COL": store,
            "ObjectId": lambda x: x,
            "datetime": datetime,
            "get_subscription_prices": lambda: {},
            "_claim_tx_used": lambda *a: True,
            "_apply_purchase_entitlement": provision,
            "apply_requested_section": lambda uid: None,
            "get_plan_name": lambda uid, p: p,
            "txt": lambda uid, key, **kwargs: key,
            "bot": SimpleNamespace(send_message=noop),
            "kb_main": noop,
            "logger": logging.getLogger("purchase-test"),
        }
        return store, load("approve_purchase_request", ns)

    async def test_entitlement_precedes_approval_and_repeats_are_rejected(self):
        reached = []
        async def provision(*args):
            reached.append(store.doc["status"])
        store, approve = self.setup_test(provision)
        req = {"_id": "abc", "plan": "normal", "days": 30, "user_id": 123}
        self.assertTrue(await approve(req))
        self.assertEqual(reached, ["fulfilling"])
        self.assertEqual(store.doc["status"], "approved")
        self.assertEqual(store.history, [("pending", "fulfilling"), ("fulfilling", "approved")])
        self.assertFalse(await approve(req))
        self.assertEqual(len(reached), 1)

    async def test_provision_failure_is_never_marked_approved(self):
        async def failing(*args):
            raise RuntimeError("test db failure")
        store, approve = self.setup_test(failing)
        with self.assertRaisesRegex(RuntimeError, "test db failure"):
            await approve({"_id": "abc", "plan": "normal", "days": 30, "user_id": 123})
        self.assertEqual(store.doc["status"], "fulfillment_failed")
        self.assertFalse(any(after == "approved" for _, after in store.history))


class Permissions(unittest.IsolatedAsyncioTestCase):
    def make(self, *, entitled=False, admin=False, permission=True):
        async def access(uid):
            return entitled
        ns = {
            "is_user_blocked": lambda uid: False,
            "ADMIN_IDS": {1} if admin else set(),
            "has_access": access,
            "has_panel_permission": lambda *a: permission,
        }
        return load("_miniapp_job_authorization", ns)

    async def test_expired_subscription_rejected_even_after_enqueue(self):
        guard = self.make(entitled=False)
        self.assertEqual(await guard(42, "start_report", {"kind": "msg"}), "no_access")
        self.assertEqual(await guard(42, "partner_request", {}), "no_access")

    async def test_cannot_gain_admin_or_other_users_stop_rights(self):
        guard = self.make(entitled=True)
        self.assertEqual(await guard(42, "admin_del_user", {"user_id": 10}), "admin_only")
        self.assertEqual(await guard(42, "stop_report", {"target_uid": 19}), "forbidden_target")
        self.assertEqual(await guard(42, "stop_report", {"target_uid": "bad"}), "invalid_target")
        self.assertIsNone(await guard(42, "stop_report", {"target_uid": 42}))

    async def test_panel_permissions_rechecked(self):
        guard = self.make(entitled=True, permission=False)
        self.assertEqual(await guard(42, "start_report", {"kind": "scam"}), "no_permission")
        self.assertEqual(await guard(42, "join_request", {}), "no_permission")

    async def test_all_pool_requires_admin(self):
        guard = self.make(entitled=True)
        self.assertEqual(await guard(42, "send_pv", {"pool": "all"}), "pool_all_admin_only")
        self.assertEqual(await guard(42, "ai_analyze", {"pool": "all"}), "pool_all_admin_only")


class Leases(unittest.IsolatedAsyncioTestCase):
    async def test_redis_failure_does_not_allow_second_bot_instance(self):
        class BrokenRedis:
            async def set(self, *a, **kw):
                raise ConnectionError("offline")
        ns = {
            "redis": BrokenRedis(), "logger": logging.getLogger("lease-test"),
            "INSTANCE_TOKEN": "ours", "INSTANCE_TTL": 30,
            "_instance_key": lambda: "bot_instance:test", "asyncio": asyncio,
        }
        acquire = load("acquire_instance_lock", ns)
        self.assertFalse(await acquire(rounds=1))

    async def test_release_uses_atomic_compare_delete(self):
        class SpyRedis:
            def __init__(self):
                self.calls = []
            async def eval(self, *a):
                self.calls.append(a)
                return 1
        r = SpyRedis()
        ns = {"redis": r, "_INSTANCE_RELEASE_SCRIPT": "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end return 0",
              "_instance_key": lambda: "bot_instance:test", "INSTANCE_TOKEN": "ours"}
        release = load("release_instance_lock", ns)
        self.assertTrue(await release())
        self.assertEqual((r.calls[0][1], r.calls[0][2], r.calls[0][3]), (1, "bot_instance:test", "ours"))


class AdminCache(unittest.TestCase):
    def test_admin_adds_and_removes_reflected_after_refresh(self):
        class Col:
            ids = [2, 3]
            def find(self, *args):
                return [{"user_id": i} for i in self.ids]
        col = Col()
        ids = {1, 9}
        ns = {"_CONFIG_ADMIN_IDS": {1}, "ADMIN_IDS": ids,
              "_time": SimpleNamespace(monotonic=lambda: 123),
              "db": {"admins": col}, "logger": logging.getLogger("admin-test"),
              "_ADMIN_SYNC_AT": 0}
        refresh = load("load_additional_admins", ns)
        self.assertTrue(refresh())
        self.assertEqual(ids, {1, 2, 3})
        col.ids = [2]
        self.assertTrue(refresh())
        self.assertEqual(ids, {1, 2})


if __name__ == "__main__":
    unittest.main()
