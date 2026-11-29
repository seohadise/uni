import asyncio
import fnmatch
import json
import logging
import os
import re
import time
import unittest

from test_option_walk import (
    ROOT,
    FakeErrors,
    FakeTypes,
    RPCError,
    ReportResultReported,
    build,
)


class SimpleRedis:
    def __init__(self):
        self.kv = {}
        self.lists = {}

    async def get(self, key):
        return self.kv.get(key)

    async def set(self, key, value, ex=None, nx=False):
        if nx and key in self.kv:
            return None
        self.kv[key] = value
        return True

    async def delete(self, *keys):
        for k in keys:
            self.kv.pop(k, None)

    async def scan_iter(self, match="*", count=None):
        for k in list(self.kv):
            if fnmatch.fnmatch(k, match):
                yield k

    async def rpop(self, key):
        items = self.lists.get(key) or []
        return items.pop() if items else None

    async def lpush(self, key, value):
        self.lists.setdefault(key, []).insert(0, value)


class StoryPartial(unittest.TestCase):
    def run_story(self, sids, failing=(), flood=()):
        calls = []

        class UpdateStatusRequest:
            def __init__(self, **k):
                self.kw = k

        class StoryReportRequest:
            def __init__(self, **k):
                self.kw = k

        class Cli:
            def is_connected(self):
                return True

            async def __call__(self, req):
                if isinstance(req, UpdateStatusRequest):
                    return True
                sid = req.kw["id"][0]
                calls.append(sid)
                if sid in failing:
                    raise RPCError("STORY_ID_INVALID")
                if sid in flood:
                    raise FakeErrors.FloodWaitError("flood")
                return ReportResultReported()

        async def noop(*a, **k):
            return None

        def rpc_fail(method, e, **k):
            if isinstance(e, FakeErrors.FloodWaitError):
                return "FLOODWAIT_5s"
            return "RPC_ERROR:STORY_ID_INVALID:400"

        functions = type(
            "F",
            (),
            {
                "account": type("A", (), {"UpdateStatusRequest": UpdateStatusRequest}),
                "stories": type("S", (), {"ReportRequest": StoryReportRequest}),
            },
        )
        ns = build(
            ["run_path_with_client", "_account_op_timeout", "_walked_reason_conflict", "_reason_code_from_path"],
            {
                "types": FakeTypes(),
                "errors": FakeErrors,
                "functions": functions,
                "logger": logging.getLogger("t"),
                "asyncio": asyncio,
                "os": os,
                "re": re,
                "json": json,
                "_time": time,
                "_is_valid_peer": lambda peer: True,
                "_report_rpc_fail": rpc_fail,
                "_report_ok_log": lambda *a, **k: None,
                "_report_log_bits": lambda *a, **k: "",
                "_report_step_pause": noop,
                "_global_report_gate": noop,
                "_pick_comment": noop,
                "_safe_disconnect": noop,
                "_choose_path_option": lambda *a, **k: None,
                "PREFLIGHT_JOIN_TIMEOUT": 18.0,
                "REPORT_MSG_IDS_PER_ACCOUNT": 1,
                "_run_scam_report": noop,
                "_run_fake_report": noop,
                "db": {},
                "drop_account": noop,
                "join_group": noop,
                "_resolve_story_peer": noop,
                "_is_frozen": lambda e: False,
                "_is_unauthorized_like": lambda e: False,
                "connect_session_client": noop,
                "_join_fail_reason": lambda peer: None,
                "_peer_cache_pop": noop,
                "_walk_messages_report": noop,
                "_report_target_posts": noop,
                "_walk_peer_report": noop,
                "_report_peer_legacy": noop,
                "_path_needs_channel_ban": lambda ctx: False,
                "_pick_msg_ids_for_session": lambda ctx, sess: [],
                "_resolve_peer_reason_cls": lambda code: (None, ""),
            },
        )
        ctx = {"mode": "story", "target": "@t", "selected_story_ids": set(sids), "path": []}
        res = asyncio.run(
            ns["run_path_with_client"](1, "sess", ctx, False, cli=Cli(), peer_cache={"sess": object()})
        )
        return res, calls

    def test_all_stories_reported_is_success(self):
        res, calls = self.run_story([1, 2, 3])
        self.assertEqual(res, ("sess", True, "REPORTED"))
        self.assertEqual(calls, [1, 2, 3])

    def test_partial_story_run_is_a_failure(self):
        res, calls = self.run_story([1, 2, 3], failing={2})
        self.assertFalse(res[1])
        self.assertTrue(res[2].startswith("REPORTED_PARTIAL:2/3"), res)
        self.assertEqual(calls, [1, 2, 3])

    def test_flood_stops_and_is_not_success(self):
        res, calls = self.run_story([1, 2, 3], flood={2})
        self.assertFalse(res[1])
        self.assertTrue(res[2].startswith("REPORTED_PARTIAL:1/3"), res)
        self.assertEqual(calls, [1, 2])

    def test_every_story_failing_reports_last_error(self):
        res, calls = self.run_story([1, 2], failing={1, 2})
        self.assertEqual(res, ("sess", False, "RPC_ERROR:STORY_ID_INVALID:400"))


class ReportPeerRequest:
    def __init__(self, **k):
        self.kw = k


class ProfileScam(unittest.TestCase):
    def namespace(self, sent, scam_result=(True, "REPORTED")):
        scam_calls = []

        class Cli:
            async def __call__(self, req):
                sent.append(req.kw)
                return True

        async def scam_via_messages(cli, sess, peer, path, ctx, *a, **kwargs):
            scam_calls.append((path, dict(ctx)))
            return scam_result

        async def pick_comment(ctx, need_comment=True):
            return "comment"

        async def ensure_id(cli, peer):
            return None

        functions = type("F", (), {"account": type("A", (), {"ReportPeerRequest": ReportPeerRequest})})
        ns = build(
            ["_send_peer_report", "_report_peer_legacy", "dialog_probe"],
            {
                "types": FakeTypes(),
                "errors": FakeErrors,
                "functions": functions,
                "logger": logging.getLogger("t"),
                "re": re,
                "asyncio": asyncio,
                "json": json,
                "_report_rpc_fail": lambda *a, **k: "RPC_ERROR",
                "_report_ok_log": lambda *a, **k: None,
                "_scam_via_messages_report": scam_via_messages,
                "_pick_comment": pick_comment,
                "_ensure_reportable_msg_id": ensure_id,
                "_peer_report_options": lambda: ["options"],
                "drop_account": pick_comment,
                "_is_frozen": lambda e: False,
                "_is_unauthorized_like": lambda e: False,
            },
        )
        return ns, Cli(), scam_calls

    def test_peer_report_api_never_sends_scam(self):
        sent = []
        ns, cli, _ = self.namespace(sent)
        ok, info = asyncio.run(ns["_send_peer_report"](cli, object(), "scam", "x"))
        self.assertFalse(ok)
        self.assertEqual(sent, [])

    def test_profile_scam_goes_through_the_message_report(self):
        sent = []
        ns, cli, scam_calls = self.namespace(sent)
        path = [{"text": "Scam", "raw_text": "Scam", "option": b"pr:scam", "key": "pr:scam"}]
        res = asyncio.run(ns["_report_peer_legacy"](cli, object(), path, {"mode": "profile"}, sess_id="s"))
        self.assertEqual(res, (True, "REPORTED"))
        self.assertEqual(sent, [])
        self.assertEqual(scam_calls[0][0], [])
        self.assertEqual(scam_calls[0][1]["mode"], "scam")

    def test_profile_scam_without_a_message_fails_instead_of_sending_other(self):
        sent = []
        ns, cli, _ = self.namespace(sent, scam_result=(False, "MESSAGE_ID_REQUIRED_FOR_SCAM"))
        path = [{"text": "Scam", "raw_text": "Scam", "option": b"pr:scam", "key": "pr:scam"}]
        res = asyncio.run(ns["_report_peer_legacy"](cli, object(), path, {"mode": "profile"}, sess_id="s"))
        self.assertEqual(res, (False, "MESSAGE_ID_REQUIRED_FOR_SCAM"))
        self.assertEqual(sent, [])

    def test_other_profile_reasons_keep_their_own_peer_reason(self):
        sent = []
        ns, cli, scam_calls = self.namespace(sent)
        path = [{"text": "Child", "raw_text": "Child", "option": b"pr:child", "key": "pr:child"}]
        res = asyncio.run(ns["_report_peer_legacy"](cli, object(), path, {"mode": "profile"}, sess_id="s"))
        self.assertTrue(res[0], res)
        self.assertEqual(len(sent), 1)
        self.assertEqual(type(sent[0]["reason"]).__name__, "InputReportReasonChildAbuse")
        self.assertEqual(scam_calls, [])

    def test_probe_step_for_scam_uses_the_message_report(self):
        sent = []
        ns, cli, scam_calls = self.namespace(sent)
        res = asyncio.run(ns["dialog_probe"](cli, object(), b"pr:scam", "s", prefer_peer=True))
        self.assertEqual(res, ("done", None))
        self.assertEqual(sent, [])
        self.assertEqual(len(scam_calls), 1)

    def test_probe_step_for_scam_reports_the_failure(self):
        sent = []
        ns, cli, _ = self.namespace(sent, scam_result=(False, "MESSAGE_ID_REQUIRED_FOR_SCAM"))
        res = asyncio.run(ns["dialog_probe"](cli, object(), b"pr:scam", "s", prefer_peer=True))
        self.assertEqual(res, ("error", "MESSAGE_ID_REQUIRED_FOR_SCAM"))
        self.assertEqual(sent, [])



class ReferralCap(unittest.TestCase):
    def cap(self, configured, own):
        ns = build(
            ["_effective_referral_cap"],
            {"get_referral_settings": lambda: {"reward_accounts": configured}},
        )
        return ns["_effective_referral_cap"](own)

    def test_configured_limit_applies_to_unlimited_referral_users(self):
        self.assertEqual(self.cap(5, 0), 5)

    def test_lower_individual_limit_wins(self):
        self.assertEqual(self.cap(5, 3), 3)
        self.assertEqual(self.cap(5, 8), 5)

    def test_no_limit_anywhere_is_unlimited(self):
        self.assertEqual(self.cap(0, 0), 0)
        self.assertEqual(self.cap(0, 7), 7)


class ReportManageAccess(unittest.TestCase):
    def test_only_the_configured_id_can_open_report_management(self):
        ns = build(["can_use_report_manage"], {"ADMIN_IDS": [1, 2], "REPORT_MANAGE_IDS": {101727853}})
        f = ns["can_use_report_manage"]
        self.assertTrue(f(101727853))
        self.assertTrue(f("101727853"))
        self.assertFalse(f(1))
        self.assertFalse(f(2))
        self.assertFalse(f(3))
        self.assertFalse(f("x"))

    def test_default_manage_id_comes_from_the_source(self):
        ns = build(["REPORT_MANAGE_IDS"], {"os": os})
        self.assertEqual(ns["REPORT_MANAGE_IDS"], {101727853})

    def test_zero_and_expired_entries_are_removed_from_the_list(self):
        stopped = []
        cleared = []

        async def has_access(uid):
            return uid != 30

        async def set_stop_flag(uid):
            stopped.append(uid)

        async def clear_report_runtime(uid, **k):
            cleared.append(uid)

        ns = build(
            ["prune_running_reports"],
            {
                "ADMIN_IDS": [1],
                "has_access": has_access,
                "set_stop_flag": set_stop_flag,
                "clear_report_runtime": clear_report_runtime,
                "_LIVE_REPORTS": {40: {}},
                "logger": logging.getLogger("t"),
            },
        )
        items = [
            {"uid": 10, "active": 5},
            {"uid": 20, "active": 0},
            {"uid": 30, "active": 4},
            {"uid": 40, "active": 0},
            {"uid": 1, "active": 2},
        ]
        kept = asyncio.run(ns["prune_running_reports"](items))
        self.assertEqual([i["uid"] for i in kept], [10, 1])
        self.assertEqual(sorted(stopped), [20, 30, 40])
        self.assertEqual(sorted(cleared), [20, 30])


class FlagCollection:
    def __init__(self):
        self.docs = {}

    def find_one(self, q):
        return self.docs.get(q["user_id"])

    def update_one(self, q, update, upsert=False):
        doc = self.docs.setdefault(q["user_id"], {"user_id": q["user_id"]})
        doc.update(update.get("$set", {}))
        for k in update.get("$unset", {}):
            doc.pop(k, None)


class UnlimitedPermission(unittest.TestCase):
    def setUp(self):
        self.col = FlagCollection()
        self.ns = build(
            ["can_use_unlimited_report", "set_user_unlimited_flag", "get_user_unlimited_flag"],
            {"USER_SETTINGS_COL": self.col, "ADMIN_IDS": [1]},
        )

    def test_legacy_users_without_a_decision_keep_unlimited(self):
        self.assertTrue(self.ns["can_use_unlimited_report"](50))

    def test_admins_always_have_it(self):
        self.ns["set_user_unlimited_flag"](1, False)
        self.assertTrue(self.ns["can_use_unlimited_report"](1))

    def test_no_disables_and_yes_enables(self):
        self.ns["set_user_unlimited_flag"](50, False)
        self.assertFalse(self.ns["can_use_unlimited_report"](50))
        self.ns["set_user_unlimited_flag"](50, True)
        self.assertTrue(self.ns["can_use_unlimited_report"](50))


class PurchaseQuestion(unittest.TestCase):
    def run_ask(self, approved_by, existing=None):
        col = FlagCollection()
        if existing is not None:
            col.docs[50] = {"user_id": 50, "unlimited_report": existing}
        sent = []

        class Bot:
            async def send_message(self, uid, text, buttons=None):
                sent.append((uid, text, buttons))

        class Btn:
            @staticmethod
            def inline(text, data=None):
                return (text, data)

        ns = build(
            ["_ask_unlimited_after_purchase", "get_user_unlimited_flag", "set_user_unlimited_flag"],
            {
                "USER_SETTINGS_COL": col,
                "ADMIN_IDS": [1, 2],
                "MAIN_ADMIN_ID": 2,
                "bot": Bot(),
                "Button": Btn,
                "txt": lambda uid, key, **kw: key,
            },
        )
        asyncio.run(ns["_ask_unlimited_after_purchase"](50, approved_by))
        return sent, col

    def test_approving_admin_gets_a_yes_no_question(self):
        sent, col = self.run_ask(1)
        self.assertEqual(len(sent), 1)
        uid, text, buttons = sent[0]
        self.assertEqual(uid, 1)
        self.assertEqual(text, "unl_ask_admin")
        self.assertEqual(buttons[0][0][1], b"unl_set:y:50")
        self.assertEqual(buttons[0][1][1], b"unl_set:n:50")

    def test_unanswered_question_leaves_unlimited_off(self):
        sent, col = self.run_ask(1)
        self.assertIs(col.docs[50]["unlimited_report"], False)

    def test_auto_approval_asks_the_main_admin(self):
        sent, col = self.run_ask(0)
        self.assertEqual([m[0] for m in sent], [2])

    def test_existing_decision_is_kept(self):
        sent, col = self.run_ask(1, existing=True)
        self.assertIs(col.docs[50]["unlimited_report"], True)


class FakeButton:
    @staticmethod
    def text(label, **k):
        return label

    @staticmethod
    def inline(label, data=None):
        return (label, data)


class SectionMenus(unittest.TestCase):
    def make(self, allowed):
        return build(
            ["build_section_keyboard", "_section_actions_allowed", "REPORT_SECTION_ACTIONS", "_SECTION_BUTTON_KEYS"],
            {
                "has_panel_permission": lambda uid, action: action in allowed,
                "txt": lambda uid, key, **kw: key,
                "Button": FakeButton,
            },
        )

    def labels(self, rows):
        return [b for row in rows for b in row]

    def test_filtering_and_scam_sections_never_share_buttons(self):
        ns = self.make({"report_msg", "report_story", "report_bot", "report_profile", "report_scam", "report_fake"})
        filtering = self.labels(ns["build_section_keyboard"](5, "filtering"))
        scam = self.labels(ns["build_section_keyboard"](5, "scam"))
        self.assertNotIn("menu_report_scam", filtering)
        self.assertNotIn("menu_report_fake", filtering)
        for label in ("menu_report_msg", "menu_report_story", "menu_report_bot", "menu_report_profile"):
            self.assertIn(label, filtering)
            self.assertNotIn(label, scam)
        self.assertIn("menu_report_scam", scam)
        self.assertIn("menu_report_fake", scam)
        self.assertIn("pick_chat_group_btn", filtering)
        self.assertNotIn("pick_chat_group_btn", scam)

    def test_plan_permissions_hide_buttons(self):
        ns = self.make({"report_scam"})
        self.assertEqual(ns["_section_actions_allowed"](5, "filtering"), [])
        self.assertEqual(ns["_section_actions_allowed"](5, "scam"), ["report_scam"])
        scam = self.labels(ns["build_section_keyboard"](5, "scam"))
        self.assertNotIn("menu_report_fake", scam)
        self.assertIn("back_btn", scam)


class FilteringReasonMenu(unittest.TestCase):
    def test_scam_root_option_is_not_offered_in_filtering_menu(self):
        class O:
            def __init__(self, key):
                self.option = key.encode()
                self.text = key

        ns = build(
            ["build_option_keyboard", "_option_key"],
            {
                "Button": FakeButton,
                "types": FakeTypes(),
                "txt": lambda uid, key, **kw: key,
                "_report_opt_text": lambda uid, o: o.text,
                "_encode_opt_callback": lambda prefix, option: prefix.encode() + option,
            },
        )
        rows = ns["build_option_keyboard"](1, [O("2"), O("7"), O("9"), O("a")])
        texts = [b[0] for row in rows for b in row]
        self.assertNotIn("7", texts)
        for key in ("2", "9", "a"):
            self.assertIn(key, texts)
        rows = ns["build_option_keyboard"](1, [O("72"), O("73")])
        self.assertEqual([b[0] for row in rows for b in row][:2], ["72", "73"])


class UsageCollection:
    def __init__(self):
        self.docs = {}

    def find_one(self, q):
        return self.docs.get(q.get("user_id"))

    def update_one(self, q, update, upsert=False):
        uid = q["user_id"]
        doc = self.docs.get(uid)
        if doc is None:
            if not upsert:
                return
            doc = {"user_id": uid}
            doc.update(update.get("$setOnInsert", {}))
            self.docs[uid] = doc
        doc.update(update.get("$set", {}))
        for k, v in update.get("$inc", {}).items():
            doc[k] = doc.get(k, 0) + v
        for k in update.get("$unset", {}):
            doc.pop(k, None)


class SettingsCollection:
    def __init__(self, value):
        self.value = value

    def find_one(self, q):
        return {"key": q["key"], "value": self.value}


class ReferralReportLimit(unittest.TestCase):
    def make(self, cfg):
        usage = UsageCollection()
        ns = build(
            ["get_effective_report_limit", "is_report_limit_exhausted", "bump_report_usage"],
            {
                "REPORT_USAGE_COL": usage,
                "SETTINGS_COL": SettingsCollection(cfg),
                "ADMIN_IDS": [1],
                "_ts_now": lambda: 1000,
                "restore_access": lambda uid: None,
                "logger": logging.getLogger("t"),
            },
        )
        return ns, usage

    def test_global_limit_applies_to_a_referral_user(self):
        ns, usage = self.make({"enabled": True, "limit": 5})
        referral_user = 77
        self.assertEqual(ns["get_effective_report_limit"](referral_user), 5)
        self.assertFalse(ns["is_report_limit_exhausted"](referral_user))
        hits = [ns["bump_report_usage"](referral_user)["hit"] for _ in range(5)]
        self.assertEqual(hits, [False, False, False, False, True])
        self.assertTrue(ns["is_report_limit_exhausted"](referral_user))

    def test_admins_are_not_limited_and_disabled_limit_means_none(self):
        ns, _ = self.make({"enabled": True, "limit": 5})
        self.assertIsNone(ns["get_effective_report_limit"](1))
        ns, _ = self.make({"enabled": False, "limit": 5})
        self.assertIsNone(ns["get_effective_report_limit"](77))

    def test_referral_reward_code_never_resets_report_usage(self):
        import ast

        tree = ast.parse((ROOT / "main-v6.py").read_text(encoding="utf-8"))
        funcs = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}

        def calls(name, seen):
            if name in seen or name not in funcs:
                return set()
            seen.add(name)
            out = set()
            for node in ast.walk(funcs[name]):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    out.add(node.func.id)
                    out |= calls(node.func.id, seen)
            return out

        for root in ("credit_referrer_if_needed", "grant_special_days", "process_start_referral"):
            reached = calls(root, set())
            self.assertNotIn("reset_user_report_usage", reached, root)
            self.assertNotIn("set_user_report_exclude_global", reached, root)


ALL_PANEL_ACTIONS = [
    "accounts",
    "report_msg",
    "report_story",
    "report_bot",
    "report_scam",
    "report_fake",
    "report_profile",
    "join_request",
    "partners",
]


class SectionAccess(unittest.TestCase):
    def bot_ns(self, section=None):
        col = FlagCollection()
        if section is not None:
            col.docs[50] = {"user_id": 50, "report_section": section}
        return build(
            ["has_panel_permission", "get_user_report_section", "_section_of_action"],
            {
                "USER_SETTINGS_COL": col,
                "ADMIN_IDS": [1],
                "get_user_plan": lambda uid: "normal",
                "get_panel_permissions": lambda: {"normal": list(ALL_PANEL_ACTIONS), "special": list(ALL_PANEL_ACTIONS)},
            },
        )

    def allowed(self, ns, uid=50):
        return [a for a in ALL_PANEL_ACTIONS if ns["has_panel_permission"](uid, a)]

    def test_default_user_keeps_every_section(self):
        self.assertEqual(self.allowed(self.bot_ns()), ALL_PANEL_ACTIONS)

    def test_scam_only_customer(self):
        got = self.allowed(self.bot_ns("scam"))
        self.assertEqual(sorted(a for a in got if a.startswith("report_")), ["report_fake", "report_scam"])
        self.assertIn("accounts", got)

    def test_filtering_only_customer(self):
        got = self.allowed(self.bot_ns("filtering"))
        self.assertEqual(
            sorted(a for a in got if a.startswith("report_")),
            ["report_bot", "report_msg", "report_profile", "report_story"],
        )

    def test_admin_ignores_sections(self):
        ns = self.bot_ns("scam")
        ns["USER_SETTINGS_COL"].docs[1] = {"user_id": 1, "report_section": "scam"}
        self.assertEqual(self.allowed(ns, uid=1), ALL_PANEL_ACTIONS)

    def test_invalid_value_falls_back_to_both(self):
        self.assertEqual(self.allowed(self.bot_ns("weird")), ALL_PANEL_ACTIONS)

    def test_miniapp_api_follows_the_same_rule(self):
        import ast
        import hashlib

        tree = ast.parse((ROOT / "api" / "services" / "access.py").read_text(encoding="utf-8"))
        wanted = {"REPORT_SECTION_ACTIONS", "get_user_report_section", "has_panel_permission", "PANEL_PERMISSION_ACTIONS"}
        col = FlagCollection()
        col.docs[50] = {"user_id": 50, "report_section": "scam"}
        ns = {
            "USER_SETTINGS_COL": col,
            "is_admin": lambda uid: uid == 1,
            "get_user_plan": lambda uid: "normal",
            "get_panel_permissions": lambda: {"normal": list(ALL_PANEL_ACTIONS)},
        }
        for node in tree.body:
            names = []
            if isinstance(node, ast.Assign):
                names = [t.id for t in node.targets if isinstance(t, ast.Name)]
            else:
                names = [getattr(node, "name", None)]
            if wanted & set(names):
                exec(compile(ast.Module([node], []), "access", "exec"), ns)
        f = ns["has_panel_permission"]
        self.assertTrue(f(50, "report_scam"))
        self.assertFalse(f(50, "report_msg"))
        self.assertTrue(f(50, "accounts"))
        self.assertTrue(f(1, "report_msg"))


class PurchaseSectionQuestion(unittest.TestCase):
    def run_ask(self, approved_by):
        sent = []

        class Bot:
            async def send_message(self, uid, text, buttons=None):
                sent.append((uid, text, buttons))

        class Btn:
            @staticmethod
            def inline(text, data=None):
                return (text, data)

        ns = build(
            ["_ask_section_after_purchase", "_purchase_question_admins"],
            {
                "ADMIN_IDS": [1, 2],
                "MAIN_ADMIN_ID": 2,
                "bot": Bot(),
                "Button": Btn,
                "txt": lambda uid, key, **kw: key,
            },
        )
        asyncio.run(ns["_ask_section_after_purchase"](50, approved_by))
        return sent

    def test_three_choices_are_offered_to_the_approving_admin(self):
        sent = self.run_ask(1)
        self.assertEqual(len(sent), 1)
        uid, text, rows = sent[0]
        self.assertEqual((uid, text), (1, "sec_ask_admin"))
        data = [b[1] for row in rows for b in row]
        self.assertEqual(data, [b"sec_set:f:50", b"sec_set:s:50", b"sec_set:b:50"])

    def test_auto_approval_asks_the_main_admin(self):
        self.assertEqual([m[0] for m in self.run_ask(0)], [2])


class SubsCollection:
    def __init__(self, docs):
        self.docs = list(docs)

    def find(self, q=None, projection=None):
        return list(self.docs)

    def delete_many(self, q):
        ids = set(q["_id"]["$in"])
        before = len(self.docs)
        self.docs = [d for d in self.docs if d["_id"] not in ids]
        return type("R", (), {"deleted_count": before - len(self.docs)})()


class ExpiredSubscriptionPurge(unittest.TestCase):
    NOW = 10_000_000

    def make(self, normal, plus, days_setting=0):
        settings = SettingsCollection({"days": days_setting})
        ns = build(
            ["purge_expired_subscriptions", "get_expired_purge_days", "set_expired_purge_days", "_as_expiry_ts"],
            {
                "SUBS_COL": SubsCollection(normal),
                "PLUS_SUBS_COL": SubsCollection(plus),
                "SETTINGS_COL": settings,
                "_now_ts": lambda: self.NOW,
                "dt": __import__("datetime"),
            },
        )
        return ns

    def docs(self, *ages_in_days):
        return [
            {"_id": f"d{i}", "expires_at": self.NOW - int(age * 86400)}
            for i, age in enumerate(ages_in_days)
        ]

    def test_off_by_default(self):
        ns = self.make(self.docs(100), self.docs(100))
        self.assertEqual(ns["purge_expired_subscriptions"](), 0)
        self.assertEqual(len(ns["SUBS_COL"].docs), 1)

    def test_only_subscriptions_expired_longer_than_the_number_are_deleted(self):
        ns = self.make(self.docs(40, 10, -5), self.docs(31, 2), days_setting=30)
        removed = ns["purge_expired_subscriptions"]()
        self.assertEqual(removed, 2)
        self.assertEqual([d["_id"] for d in ns["SUBS_COL"].docs], ["d1", "d2"])
        self.assertEqual([d["_id"] for d in ns["PLUS_SUBS_COL"].docs], ["d1"])

    def test_explicit_number_overrides_the_setting(self):
        ns = self.make(self.docs(5, 1), [], days_setting=0)
        self.assertEqual(ns["purge_expired_subscriptions"](3), 1)

    def test_setting_roundtrip(self):
        ns = self.make([], [])
        self.assertEqual(ns["get_expired_purge_days"](), 0)
        ns["SETTINGS_COL"].value = {"days": 7}
        self.assertEqual(ns["get_expired_purge_days"](), 7)


class BuyerChoosesSection(unittest.TestCase):
    def make(self):
        col = FlagCollection()
        ns = build(
            [
                "apply_requested_section",
                "get_user_requested_section",
                "set_user_requested_section",
                "set_user_report_section",
                "get_user_report_section",
            ],
            {"USER_SETTINGS_COL": col},
        )
        return ns, col

    def test_buyers_choice_is_applied_on_approval_and_cleared(self):
        ns, col = self.make()
        ns["set_user_requested_section"](50, "scam")
        self.assertEqual(ns["get_user_requested_section"](50), "scam")
        self.assertEqual(ns["apply_requested_section"](50), "scam")
        self.assertEqual(ns["get_user_report_section"](50), "scam")
        self.assertIsNone(ns["get_user_requested_section"](50))

    def test_no_choice_leaves_the_current_section_alone(self):
        ns, col = self.make()
        ns["set_user_report_section"](50, "filtering")
        self.assertIsNone(ns["apply_requested_section"](50))
        self.assertEqual(ns["get_user_report_section"](50), "filtering")

    def test_invalid_choice_is_ignored(self):
        ns, col = self.make()
        col.docs[50] = {"user_id": 50, "requested_report_section": "weird"}
        self.assertIsNone(ns["get_user_requested_section"](50))

    def test_admin_question_mentions_the_buyers_choice(self):
        sent = []

        class Bot:
            async def send_message(self, uid, text, buttons=None):
                sent.append((uid, text, buttons))

        class Btn:
            @staticmethod
            def inline(text, data=None):
                return (text, data)

        ns = build(
            ["_ask_section_after_purchase", "_purchase_question_admins"],
            {
                "ADMIN_IDS": [1],
                "MAIN_ADMIN_ID": 1,
                "bot": Bot(),
                "Button": Btn,
                "txt": lambda uid, key, **kw: (key, kw),
            },
        )
        asyncio.run(ns["_ask_section_after_purchase"](50, 1, "scam"))
        asyncio.run(ns["_ask_section_after_purchase"](50, 1, None))
        self.assertEqual(sent[0][1][0], "sec_ask_admin_requested")
        self.assertEqual(sent[0][1][1]["section"], ("sec_label_scam", {}))
        self.assertEqual(sent[1][1][0], "sec_ask_admin")


class SessionFailureReasons(unittest.TestCase):
    def setUp(self):
        class FloodWaitError(Exception):
            pass

        class UnauthorizedError(Exception):
            pass

        class AuthKeyError(Exception):
            pass

        errs = type("E", (), {"FloodWaitError": FloodWaitError, "UnauthorizedError": UnauthorizedError, "AuthKeyError": AuthKeyError})
        self.errs = errs
        self.ns = build(
            ["_classify_session_error"],
            {
                "errors": errs,
                "asyncio": asyncio,
                "_is_unauthorized_like": lambda e: isinstance(e, (UnauthorizedError, AuthKeyError)),
            },
        )

    def test_reasons_are_told_apart(self):
        f = self.ns["_classify_session_error"]
        self.assertEqual(f(self.errs.FloodWaitError()), "session_file_flood")
        self.assertEqual(f(self.errs.UnauthorizedError()), "session_file_unauthorized")
        self.assertEqual(f(self.errs.AuthKeyError()), "session_file_unauthorized")
        AuthKeyUnregisteredError = type("AuthKeyUnregisteredError", (Exception,), {})
        self.assertEqual(f(AuthKeyUnregisteredError("x")), "session_file_unauthorized")
        SessionRevokedError = type("SessionRevokedError", (Exception,), {})
        self.assertEqual(f(SessionRevokedError("x")), "session_file_unauthorized")
        self.assertEqual(f(ConnectionError("x")), "session_file_timeout")
        self.assertEqual(f(asyncio.TimeoutError()), "session_file_timeout")
        self.assertEqual(f(OSError("x")), "session_file_timeout")
        self.assertEqual(f(ValueError("x")), "session_file_invalid")


class FakeConv:
    def __init__(self, answers):
        self.answers = list(answers)
        self.sent = []

    async def send_message(self, text, **k):
        self.sent.append(text)


class DeleteSubscriptionById(unittest.TestCase):
    def run_flow(self, admin, answers, normal=False, plus=False):
        conv = FakeConv(answers)
        deleted = []

        class Ctx:
            async def __aenter__(self_inner):
                return conv

            async def __aexit__(self_inner, *a):
                return False

        class Event:
            data = b"delsub_by_id"
            sender_id = admin

            async def answer(self_inner, *a, **k):
                pass

        async def menu_safe_response(c):
            return type("R", (), {"raw_text": c.answers.pop(0)})()

        async def del_user(uid):
            deleted.append(uid)

        async def noop(*a, **k):
            return None

        class Events:
            @staticmethod
            def CallbackQuery(**k):
                return None

        class Bot:
            @staticmethod
            def on(x):
                return lambda f: f

        class Col:
            def __init__(self, present):
                self.present = present

            def find_one(self, q):
                return {"user_id": 1} if self.present else None

        ns = build(
            ["on_delete_subscription_by_id"],
            {
                "UID": lambda e: e.sender_id,
                "ADMIN_IDS": [1],
                "standard_conversation": lambda uid, timeout=0: Ctx(),
                "menu_safe_response": menu_safe_response,
                "conv_cancel_buttons": lambda *a, **k: None,
                "SUBS_COL": Col(normal),
                "PLUS_SUBS_COL": Col(plus),
                "_user_id_filter": lambda uid: {"user_id": uid},
                "del_user": del_user,
                "txt": lambda uid, key, **kw: key if key != "yes" else "yes",
                "MenuInterrupt": type("MenuInterrupt", (Exception,), {}),
                "ctx_pop": noop,
                "bot": Bot(),
                "events": Events(),
                "asyncio": asyncio,
            },
        )
        asyncio.run(ns["on_delete_subscription_by_id"](Event()))
        return conv.sent, deleted

    def test_admin_gives_an_id_confirms_and_the_subscription_is_deleted(self):
        sent, deleted = self.run_flow(1, ["12345", "yes"], normal=True)
        self.assertEqual(deleted, [12345])
        self.assertIn("delsub_done", sent)

    def test_answering_no_keeps_the_subscription(self):
        sent, deleted = self.run_flow(1, ["12345", "no"], plus=True)
        self.assertEqual(deleted, [])
        self.assertIn("transfer_cancelled", sent)

    def test_unknown_user_and_bad_input_delete_nothing(self):
        sent, deleted = self.run_flow(1, ["12345"])
        self.assertEqual((deleted, sent[-1]), ([], "delsub_none"))
        sent, deleted = self.run_flow(1, ["abc"])
        self.assertEqual((deleted, sent[-1]), ([], "invalid_number"))

    def test_non_admins_cannot_use_it(self):
        sent, deleted = self.run_flow(99, ["12345", "yes"], normal=True)
        self.assertEqual((sent, deleted), ([], []))


class NoStartForTargetBots(unittest.TestCase):
    def test_bot_target_is_never_started_to_find_an_id(self):
        sent = []

        class Ent:
            bot = True

        class Cli:
            async def get_entity(self, peer):
                return Ent()

            async def get_input_entity(self, ent):
                return ent

            async def send_message(self, *a, **k):
                sent.append(("send", a))

            async def __call__(self, req):
                sent.append(("rpc", req))

        async def none_(*a, **k):
            return None

        ns = build(
            ["_ensure_reportable_msg_id"],
            {
                "_is_valid_peer": lambda peer: True,
                "_pick_reportable_msg_id": none_,
                "asyncio": asyncio,
            },
        )
        self.assertIsNone(asyncio.run(ns["_ensure_reportable_msg_id"](Cli(), object())))
        self.assertEqual(sent, [])


class Recovery(unittest.TestCase):
    def test_restart_recovery(self):
        redis = SimpleRedis()
        redis.kv["report_active:7"] = "1"
        redis.kv["report_stats:7"] = json.dumps({"ok": 3, "failed": 2})
        jobs = {
            "A": {"id": "A", "type": "start_report", "status": "running", "attempts": 1},
            "B": {"id": "B", "type": "join_request", "status": "queued", "attempts": 0},
            "C": {"id": "C", "type": "start_report", "status": "running", "attempts": 0},
            "D": {"id": "D", "type": "join_request", "status": "running", "attempts": 0},
        }
        for jid, job in jobs.items():
            redis.kv[f"miniapp:job:{jid}"] = json.dumps(job)
        redis.lists["miniapp:processing"] = [json.dumps(jobs["A"]), json.dumps(jobs["B"])]
        messages = []
        cleared = []

        class Bot:
            async def send_message(self, uid, text, **k):
                messages.append((uid, text))

        async def clear_report_runtime(uid, **k):
            cleared.append(uid)
            redis.kv.pop(f"report_active:{uid}", None)

        async def noop(*a, **k):
            return None

        ns = build(
            ["recover_stale_reports"],
            {
                "redis": redis,
                "bot": Bot(),
                "clear_report_runtime": clear_report_runtime,
                "_start_next_queued_report": noop,
                "_LIVE_REPORTS": {},
                "txt": lambda uid, key, **kw: (key, kw),
                "logger": logging.getLogger("t"),
                "json": json,
                "os": os,
                "_time": time,
            },
        )
        asyncio.run(ns["recover_stale_reports"]())
        self.assertEqual(cleared, [7])
        self.assertNotIn("report_stats:7", redis.kv)
        self.assertEqual(messages, [(7, ("report_interrupted_restart", {"ok": 3, "failed": 2}))])

        def status(jid):
            return json.loads(redis.kv[f"miniapp:job:{jid}"])

        self.assertEqual(status("A")["status"], "failed")
        self.assertEqual(status("A")["result"]["error"], "interrupted_by_restart")
        self.assertEqual(status("C")["status"], "failed")
        self.assertEqual(status("C")["result"]["error"], "interrupted_by_restart")
        self.assertEqual(status("B")["status"], "queued")
        self.assertEqual(status("D")["status"], "queued")
        requeued = {json.loads(x)["id"] for x in redis.lists["miniapp:queue"]}
        self.assertEqual(requeued, {"B", "D"})


class FakeStats:
    def __init__(self, doc):
        self.doc = doc

    def find_one(self, q):
        return self.doc if self.doc is not None and self.doc.get("user_id") == q.get("user_id") else None

    def update_one(self, flt, update, upsert=False):
        doc = self.doc
        ok = doc is not None and doc.get("user_id") == flt.get("user_id")
        cond = flt.get("rewards_claimed", "__absent__")
        if ok and cond != "__absent__":
            have = doc.get("rewards_claimed")
            if isinstance(cond, dict):
                ok = have in cond["$in"]
            else:
                ok = have == cond
        if not ok:
            if upsert and doc is None:
                self.doc = {"user_id": flt["user_id"], **update.get("$setOnInsert", {})}
                self.doc.update(update.get("$set", {}))
            return type("R", (), {"matched_count": 0, "modified_count": 0})()
        doc.update(update.get("$set", {}))
        return type("R", (), {"matched_count": 1, "modified_count": 1})()


class ReferralReward(unittest.TestCase):
    def run_credit(self, doc, invites):
        stats = FakeStats(doc)
        granted = []
        sent = []

        class Bot:
            async def send_message(self, uid, text, **k):
                sent.append(uid)

        def grant(referrer, days, accounts, source=""):
            granted.append((referrer, days, source))
            return 123456

        ns = build(
            ["credit_referrer_if_needed", "get_referrer_stats", "get_referrer_invite_count"],
            {
                "REFERRER_STATS_COL": stats,
                "BOT_USERS_COL": type("B", (), {"count_documents": staticmethod(lambda q: invites)}),
                "get_referral_settings": lambda: {"enabled": True, "required_invites": 10, "reward_days": 2, "reward_accounts": 0},
                "ADMIN_IDS": [1],
                "is_access_revoked": lambda uid: False,
                "is_user_blocked": lambda uid: False,
                "_ts_now": lambda: 1,
                "grant_special_days": grant,
                "bot": Bot(),
                "txt": lambda uid, key, **kw: key,
                "logger": logging.getLogger("t"),
            },
        )
        asyncio.run(ns["credit_referrer_if_needed"](50))
        return stats.doc, granted

    def test_reward_granted_when_stats_doc_has_no_counter(self):
        doc, granted = self.run_credit({"user_id": 50, "total_invites": 0}, 10)
        self.assertEqual(granted, [(50, 2, "referral")])
        self.assertEqual(doc["rewards_claimed"], 1)

    def test_reward_granted_for_fresh_referrer(self):
        doc, granted = self.run_credit(None, 20)
        self.assertEqual(granted, [(50, 4, "referral")])
        self.assertEqual(doc["rewards_claimed"], 2)

    def test_no_double_reward(self):
        doc, granted = self.run_credit({"user_id": 50, "total_invites": 10, "rewards_claimed": 1}, 10)
        self.assertEqual(granted, [])
        self.assertEqual(doc["rewards_claimed"], 1)


class ApiDedupe(unittest.TestCase):
    def setUp(self):
        import ast
        import hashlib
        import pathlib

        tree = ast.parse((ROOT / "api" / "main.py").read_text(encoding="utf-8"))
        node = next(n for n in tree.body if getattr(n, "name", "") == "report_dedupe_key")
        ns = {"hashlib": hashlib}
        exec(compile(ast.Module([node], []), "api", "exec"), ns)
        self.key = ns["report_dedupe_key"]

    def base(self, **over):
        p = {
            "target": "@Chan",
            "dest_kind": "pub_channel",
            "invite": "",
            "reason": "scam",
            "comment": "text",
            "pool": "mine",
            "run_mode": "loop",
            "fixed_count": 0,
            "message_ids": [3, 1, 2],
            "story_ids": [],
        }
        p.update(over)
        return p

    def test_same_request_same_key(self):
        a = self.key("msg", self.base())
        b = self.key("msg", self.base(message_ids=[1, 2, 3, 3], target="@chan"))
        self.assertEqual(a, b)

    def test_every_field_changes_the_key(self):
        a = self.key("msg", self.base())
        changes = {
            "reason": "child_abuse",
            "comment": "other text",
            "dest_kind": "prv_channel",
            "invite": "https://t.me/+abc",
            "pool": "all",
            "run_mode": "fixed",
            "fixed_count": 5,
            "target": "@other",
            "story_ids": [9],
        }
        for field, value in changes.items():
            self.assertNotEqual(a, self.key("msg", self.base(**{field: value})), field)
        self.assertNotEqual(a, self.key("scam", self.base()))

    def test_ids_beyond_the_first_thirty_matter(self):
        ids = list(range(1, 60))
        a = self.key("msg", self.base(message_ids=ids))
        b = self.key("msg", self.base(message_ids=ids[:-1] + [999]))
        self.assertNotEqual(a, b)


if __name__ == "__main__":
    unittest.main()
