import asyncio
import json
import logging
import pathlib
import re
import unittest

from test_option_walk import build, ROOT, REPORT_OPT, FakeTypes

TRANSLATIONS = json.loads((ROOT / "translations.json").read_text(encoding="utf-8"))
SRC_FILE = str(ROOT / "main-v6.py")


class ReferralMarkers(unittest.TestCase):
    def setUp(self):
        self.ns = build(["_sub_is_referral"], {})

    def test_cases(self):
        f = self.ns["_sub_is_referral"]
        self.assertFalse(f(None))
        self.assertFalse(f({"note": "purchase:abc"}))
        self.assertFalse(f({"note": "purchase:abc", "last_referral_note": "x", "referral_days": 3}))
        self.assertTrue(f({"note": "referral reward"}))
        self.assertTrue(f({"note": "", "last_referral_note": "old"}))
        self.assertTrue(f({"note": "", "referral_days": 2}))
        self.assertFalse(f({"note": "", "referral_days": 0}))
        self.assertFalse(f({"note": "admin gift"}))


class FakeAccounts:
    def __init__(self, docs):
        self.docs = docs

    def find(self, query=None, projection=None):
        query = query or {}
        out = []
        for d in self.docs:
            if "share_kind" in query and d.get("share_kind") != query["share_kind"]:
                continue
            if "admin_id" in query and d.get("admin_id") not in query["admin_id"]["$in"]:
                continue
            if d.get("pool_kind") == "plant":
                continue
            out.append(d)
        return out


class FakeDb(dict):
    def __init__(self, docs):
        super().__init__()
        self.accounts = FakeAccounts(docs)

    def __getitem__(self, name):
        return self.accounts


class SharedPools(unittest.TestCase):
    def pool(self, docs, kind, exclude=None):
        ns = build(
            ["_collect_shared_admin_account_ids"],
            {
                "db": FakeDb(docs),
                "ADMIN_IDS": [1],
                "types": FakeTypes(),
                "logger": logging.getLogger("t"),
            },
        )
        return ns["_collect_shared_admin_account_ids"](exclude=exclude or set(), share_kind=ns[kind])

    def docs(self):
        return [
            {"_id": "a", "admin_id": 1, "share_kind": "referral"},
            {"_id": "b", "admin_id": 99, "share_kind": "referral"},
            {"_id": "c", "admin_id": 1},
            {"_id": "d", "admin_id": 1, "share_kind": "normal"},
            {"_id": "e", "admin_id": 99},
            {"_id": "f", "admin_id": 1, "share_kind": "plus"},
            {"_id": "g", "admin_id": 99, "share_kind": "referral", "pool_kind": "plant"},
        ]

    def test_referral_pool_contains_every_tagged_account(self):
        self.assertEqual(sorted(self.pool(self.docs(), "SHARE_KIND_REFERRAL")), ["a", "b"])

    def test_referral_pool_respects_exclude(self):
        self.assertEqual(self.pool(self.docs(), "SHARE_KIND_REFERRAL", {"a"}), ["b"])

    def test_normal_pool_never_includes_referral_tagged(self):
        got = self.pool(self.docs(), "SHARE_KIND_NORMAL")
        self.assertEqual(sorted(got), ["c", "d"])

    def test_plus_pool(self):
        got = self.pool(self.docs(), "SHARE_KIND_PLUS")
        self.assertEqual(sorted(got), ["c", "f"])


class FakeSubs:
    def __init__(self):
        self.ops = []

    def delete_many(self, q):
        self.ops.append(("delete", q))

    def update_one(self, q, update, upsert=False):
        self.ops.append(("update", q, update))


class AddSubscription(unittest.TestCase):
    def run_add(self, note):
        subs = FakeSubs()

        async def noop(*a, **k):
            return None

        ns = build(
            ["add_subscription", "_accounts_allowed_for_days"],
            {
                "SUBS_COL": subs,
                "ACCOUNTS_MIN_SUB_DAYS": 3,
                "_ts_now": lambda: 1000,
                "restore_access": lambda uid: None,
                "reset_user_report_usage": lambda uid: None,
            },
        )
        asyncio.run(ns["add_subscription"](5, 30, 1, note=note, max_accounts=10))
        return [op for op in subs.ops if op[0] == "update"][0][2]

    def test_purchase_clears_old_referral_markers(self):
        update = self.run_add("purchase:123")
        self.assertEqual(update["$unset"], {"last_referral_note": "", "referral_days": ""})
        self.assertEqual(update["$set"]["max_accounts"], 10)
        self.assertTrue(update["$set"]["accounts_allowed"])

    def test_referral_note_keeps_markers_and_blocks_accounts(self):
        update = self.run_add("referral reward")
        self.assertNotIn("$unset", update)
        self.assertFalse(update["$set"]["accounts_allowed"])
        self.assertEqual(update["$set"]["max_accounts"], 0)


class EmojiCodes(unittest.TestCase):
    def setUp(self):
        self.ns = build(
            ["collect_premium_emoji_codes", "format_premium_emoji_codes", "_EMOJI_CODE_RE"],
            {
                "TRANSLATIONS": TRANSLATIONS,
                "TEXT_OVERRIDES": {"hello": {"fa": "x✅[1234567890123]"}},
                "REPORT_OPT_TRANSLATIONS": REPORT_OPT,
                "logger": logging.getLogger("t"),
                "re": re,
                "__file__": SRC_FILE,
            },
        )

    def test_collects_from_every_source(self):
        rows = self.ns["collect_premium_emoji_codes"]()
        sources = {r[0] for r in rows}
        self.assertEqual(sources, {"translations", "override", "source"})
        codes = {r[4] for r in rows}
        self.assertIn("5210952531676504517", codes)
        self.assertIn("1234567890123", codes)
        self.assertGreaterEqual(len(codes), 48)

    def test_report_lists_each_code_once_with_usage(self):
        rows = self.ns["collect_premium_emoji_codes"]()
        body = self.ns["format_premium_emoji_codes"](rows)
        lines = body.split(chr(10))
        self.assertTrue(lines[0].startswith("unique codes: "))
        unique = int(lines[0].split(": ")[1])
        self.assertEqual(unique, len({r[4] for r in rows}))
        table = [l for l in lines[4:4 + unique]]
        self.assertEqual(len(table), unique)
        self.assertEqual(len({l.split(" | ")[1] for l in table}), unique)


if __name__ == "__main__":
    unittest.main()
