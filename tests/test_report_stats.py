import ast
import asyncio
import collections
import datetime as dt
import json
import logging
import os
import pathlib
import random
import re
import time as time_mod
import unittest

SRC = pathlib.Path(os.environ.get("BOT_SRC") or pathlib.Path(__file__).parent.parent / "main-v6.py").read_text(encoding="utf-8")
TREE = ast.parse(SRC)

REAL = (
    "start_continuous_report",
    "_save_report_stats",
    "_stoppable_sleep",
    "_flood_seconds_from_info",
    "_is_conn_fail_info",
    "_safe_disconnect",
    "_is_hard_target_error",
    "_is_resolve_fail_info",
    "_is_dead_session_info",
    "_DEAD_SESSION_MARKERS",
    "_now_ts",
    "_format_runtime",
    "_report_elapsed_seconds",
    "set_stop_flag",
    "clear_stop_flag",
    "is_stop_flagged",
    "touch_report_heartbeat",
    "clear_report_runtime",
    "_heartbeat_age",
    "is_report_really_running",
    "is_session_released",
    "_LIVE_REPORTS",
    "_REPORT_WORKER_TASKS",
    "_report_last_attempt_at",
    "_report_interval_locks",
    "REPORT_HB_TTL",
    "LOCK_TTL",
    "COMMENT_SOURCES",
)


class FakeRedis:
    def __init__(self):
        self.kv = {}
        self.sets = {}

    async def set(self, key, value, ex=None, nx=False):
        if nx and key in self.kv:
            return None
        self.kv[key] = value
        return True

    async def get(self, key):
        return self.kv.get(key)

    async def delete(self, *keys):
        n = 0
        for k in keys:
            n += 1 if self.kv.pop(k, None) is not None else 0
        return n

    async def exists(self, *keys):
        return sum(1 for k in keys if k in self.kv)

    async def smembers(self, key):
        return set(self.sets.get(key, ()))

    async def sismember(self, key, member):
        return member in self.sets.get(key, ())

    async def expire(self, key, ttl):
        return True


class FakeCli:
    def is_connected(self):
        return True

    async def disconnect(self):
        pass


class FakeMsg:
    def __init__(self, event):
        self.event = event

    async def edit(self, *a, **k):
        pass

    async def reply(self, text, **k):
        self.event.replies.append(text)
        return self


class FakeEvent:
    def __init__(self):
        self.replies = []

    async def reply(self, text, **k):
        self.replies.append(text)
        return FakeMsg(self)

    respond = reply


class FakeCollection:
    def __init__(self, missing):
        self.missing = missing

    def find_one(self, query, projection=None):
        return None if str(query.get("_id")) in self.missing else {"_id": query.get("_id")}


class FakeDB(dict):
    def __init__(self, missing=()):
        super().__init__()
        self.col = FakeCollection(set(missing))

    def __getitem__(self, name):
        return self.col


async def _aw_inner(v):
    return v


def _aw(v):
    return _aw_inner(v)


class Harness:
    def __init__(self, plan, dead_connect=(), connect_flaky=None, op_timeout=0.4, delay=0.01, missing_in_db=()):
        self.plan = plan
        self.dead_connect = set(dead_connect)
        self.connect_flaky = dict(connect_flaky or {})
        self.op_timeout = op_timeout
        self.delay = delay
        self.calls = collections.Counter()
        self.connects = collections.Counter()
        self.active = collections.Counter()
        self.max_active = collections.Counter()
        self.stop_in_preflight = False
        self.returned = []
        self.txt_calls = []
        self.dropped = []
        self.locked = {}
        self.unlimited = True
        self.stop_notices = []
        self.limit = None
        self.used = 0
        self.entitled = True
        self.admins = [1]
        self.access_check_every = 30
        self.bot_messages = []
        self.redis = FakeRedis()
        self.event = FakeEvent()
        self.db = FakeDB(missing_in_db)
        self.ns = self.build()

    def build(self):
        ns = {
            "asyncio": asyncio,
            "json": json,
            "random": random,
            "os": os,
            "re": re,
            "dt": dt,
            "_time": time_mod,
            "redis": self.redis,
            "db": self.db,
            "ObjectId": lambda x: x,
            "logger": logging.getLogger("test"),
            "Button": type("Button", (), {"inline": staticmethod(lambda *a, **k: ("btn", a))}),
            "REPORT_CONCURRENCY": 16,
            "REPORT_CONCURRENCY_TEXT": 12,
            "REPORT_CONN_ROUNDS": 40,
        }
        for node in TREE.body:
            if isinstance(node, ast.Assign):
                names = [t.id for t in node.targets if isinstance(t, ast.Name)]
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                names = [node.target.id]
            else:
                names = [getattr(node, "name", None)]
            if any(n in REAL for n in names):
                exec(compile(ast.Module([node], []), "main-v6", "exec"), ns)

        async def noop(*a, **k):
            return None

        async def true_(*a, **k):
            return True

        def txt(uid, key, **kw):
            self.txt_calls.append((key, kw))
            return key

        async def connect_session_client(sess):
            self.connects[sess] += 1
            if sess in self.dead_connect:
                return None, "BAD_SESSION"
            if self.connect_flaky.get(sess, 0) > 0:
                self.connect_flaky[sess] -= 1
                return None, "CONNECT_FAILED"
            return FakeCli(), None

        async def run_path_with_client(uid, sess, ctx, need_comment, cli=None, peer_cache=None):
            i = self.calls[sess]
            self.calls[sess] += 1
            self.active[sess] += 1
            self.max_active[sess] = max(self.max_active[sess], self.active[sess])
            try:
                steps = self.plan[sess]
                step = steps[min(i, len(steps) - 1)]
                await asyncio.sleep(self.delay)
                if step[0] == "hang":
                    await asyncio.sleep(30)
                if step[0] == "ok":
                    res = (sess, True, "REPORTED")
                else:
                    res = (sess, False, step[1])
                self.returned.append(res)
                return res
            finally:
                self.active[sess] -= 1

        async def notify_report_stopped(uid, **kw):
            self.stop_notices.append(kw)

        def bump_report_usage(uid, n=1):
            self.used += n
            return {"hit": self.limit is not None and self.used >= self.limit}

        async def has_access(uid):
            return self.entitled

        async def send_message(uid, text, **k):
            self.bot_messages.append((uid, text))

        async def lock_account_(sess, uid):
            self.locked[sess] = uid

        async def unlock_account_(sess):
            self.locked.pop(sess, None)

        async def drop_account(sess, reason="", **k):
            self.dropped.append(sess)

        async def preflight_join_check(uid, pool, target):
            if self.stop_in_preflight:
                await ns["set_stop_flag"](uid)
            return {s: "joined" for s in pool}

        def preflight_keep_accounts(stats):
            return [s for s in stats if not str(s).startswith("__")], [], [], {}

        ns.update(
            {
                "txt": txt,
                "ensure_report_channel_member": true_,
                "is_report_limit_exhausted": lambda uid: False,
                "bump_report_usage": bump_report_usage,
                "get_effective_report_limit": lambda uid: self.limit,
                "get_report_used": lambda uid: self.used,
                "report_limit_reopen_in_seconds": lambda uid: None,
                "has_access": has_access,
                "ADMIN_IDS": self.admins,
                "bot": type("Bot", (), {"send_message": staticmethod(send_message)}),
                "REPORT_ACCESS_CHECK_EVERY": self.access_check_every,
                "enqueue_report_request": noop,
                "ctx_set": noop,
                "ctx_pop": noop,
                "_bot_can_resolve_target": lambda t: _aw((True, "ok")),
                "_parse_target": lambda t: ("username", "x"),
                "preflight_join_check": preflight_join_check,
                "_preflight_keep_accounts": preflight_keep_accounts,
                "_infer_entity_kind": lambda t, k=None: "channel",
                "sess_phone": lambda s: str(s),
                "notify_report_started": noop,
                "notify_report_stopped": notify_report_stopped,
                "can_use_unlimited_report": lambda uid: self.unlimited,
                "_needs_slow_pace": lambda ctx: False,
                "_account_op_timeout": lambda ctx: self.op_timeout,
                "_report_live_buttons": lambda uid: [],
                "_safe_edit_progress": noop,
                "_report_inter_delay": lambda ctx: 0.005,
                "_wait_for_report_interval": true_,
                "_report_log_bits": lambda *a, **k: "",
                "connect_session_client": connect_session_client,
                "run_path_with_client": run_path_with_client,
                "run_dialog_with_client": noop,
                "report_after_buttons": lambda *a, **k: _aw([]),
                "_start_next_queued_report": noop,
                "drop_account": drop_account,
                "_path_needs_channel_ban": lambda ctx: False,
                "lock_account": lock_account_,
                "unlock_account": unlock_account_,
            }
        )
        return ns

    def ctx(self, pool, run_mode, per_account=1):
        return {
            "mode": "msg",
            "target": "@target",
            "pool": list(pool),
            "skip_join": True,
            "comment_source": "text",
            "report_run_mode": run_mode,
            "reports_per_account": per_account,
            "msg_ids": [1],
            "path": [],
        }

    def run(self, ctx, uid=7, stop_after=None, limit=90):
        async def main():
            task = asyncio.create_task(
                self.ns["start_continuous_report"](self.event, uid, ctx, "msg", False)
            )
            if stop_after is not None:
                await asyncio.sleep(stop_after)
                await self.ns["set_stop_flag"](uid)
            await asyncio.wait_for(task, timeout=limit)

        asyncio.run(main())

    def summary(self):
        found = [kw for key, kw in self.txt_calls if key == "report_finished_summary"]
        return found[-1] if found else None

    def saved_stats(self, uid=7):
        raw = self.redis.kv.get(f"report_stats:{uid}")
        return json.loads(raw) if raw else None


def count(returned):
    ok = sum(1 for r in returned if r[1])
    return ok, len(returned) - ok


class FixedModeStats(unittest.TestCase):
    def test_mixed_outcomes_are_counted_exactly(self):
        sessions = [f"s{i}" for i in range(12)]
        plan = {s: [("ok",)] for s in sessions}
        plan["s6"] = [("fail", "NO_OPTION")]
        plan["s7"] = [("fail", "RPC_ERROR:CHAT_ADMIN_REQUIRED:400")]
        plan["s8"] = [("fail", "FLOODWAIT_1s"), ("ok",)]
        plan["s9"] = [("hang",), ("ok",)]
        plan["s10"] = [("ok",)]
        plan["s11"] = [("fail", "RPC_ERROR:FROZEN_METHOD_INVALID:400")]
        h = Harness(plan, dead_connect={"s10"})
        h.run(h.ctx(sessions, "fixed", per_account=3))
        ok, bad = count(h.returned)
        stats = h.saved_stats()
        self.assertEqual(stats["ok"], ok)
        self.assertEqual(stats["failed"], bad + 1 + h.connects["s10"])
        self.assertEqual(stats["ok"] + stats["failed"], stats["att"])
        self.assertEqual(stats["att"], stats["completed"])
        summary = h.summary()
        self.assertEqual((summary["ok"], summary["failed"]), (stats["ok"], stats["failed"]))
        self.assertEqual(h.locked, {})
        self.assertEqual(h.connects["s10"], 1)

    def test_every_healthy_account_gets_exact_attempts(self):
        sessions = [f"a{i}" for i in range(20)]
        plan = {s: [("ok",)] for s in sessions}
        h = Harness(plan)
        h.run(h.ctx(sessions, "fixed", per_account=4))
        stats = h.saved_stats()
        self.assertEqual(stats["ok"], 20 * 4)
        self.assertEqual(stats["failed"], 0)
        for s in sessions:
            self.assertEqual(h.calls[s], 4)

    def test_transient_connect_failure_counts_one_failure(self):
        sessions = ["c0", "c1"]
        plan = {s: [("ok",)] for s in sessions}
        h = Harness(plan, connect_flaky={"c0": 1})
        h.run(h.ctx(sessions, "fixed", per_account=2))
        stats = h.saved_stats()
        ok, bad = count(h.returned)
        self.assertEqual(stats["ok"], ok)
        self.assertEqual(stats["failed"], bad + 1)
        self.assertEqual(stats["ok"] + stats["failed"], stats["att"])

    def test_frozen_account_is_not_retried(self):
        sessions = ["f0", "f1", "f2", "f3"]
        plan = {s: [("ok",)] for s in sessions}
        plan["f0"] = [("fail", "RPC_ERROR:FROZEN_METHOD_INVALID:400")]
        h = Harness(plan)
        h.run(h.ctx(sessions, "fixed", per_account=5))
        self.assertEqual(h.calls["f0"], 1)
        stats = h.saved_stats()
        self.assertEqual(stats["ok"], 3 * 5)
        self.assertEqual(stats["failed"], 1)


class ConcurrencySafety(unittest.TestCase):
    def test_account_is_never_processed_twice_at_once(self):
        sessions = [f"x{i}" for i in range(24)]
        plan = {s: [("ok",)] for s in sessions}
        h = Harness(plan, delay=0.03)
        h.run(h.ctx(sessions, "fixed", per_account=3))
        self.assertEqual(max(h.max_active.values()), 1)
        stats = h.saved_stats()
        self.assertEqual(stats["ok"], 24 * 3)

    def test_stop_during_preparation_cancels_before_any_report(self):
        sessions = [f"p{i}" for i in range(6)]
        plan = {s: [("ok",)] for s in sessions}
        h = Harness(plan)
        h.stop_in_preflight = True
        ctx = h.ctx(sessions, "fixed", per_account=2)
        ctx["skip_join"] = False
        h.run(ctx)
        self.assertEqual(sum(h.calls.values()), 0)
        self.assertEqual(sum(h.connects.values()), 0)
        self.assertEqual(h.locked, {})
        self.assertNotIn("stop:7", h.redis.kv)
        self.assertIn("cancel", h.event.replies)

    def test_stale_stop_flag_does_not_block_a_new_run(self):
        sessions = ["q0", "q1"]
        plan = {s: [("ok",)] for s in sessions}
        h = Harness(plan)
        h.redis.kv["stop:7"] = "1"
        h.run(h.ctx(sessions, "fixed", per_account=2))
        stats = h.saved_stats()
        self.assertEqual(stats["ok"], 4)


class ReportLimit(unittest.TestCase):
    def sessions(self, n, failing=()):
        names = [f"q{i}" for i in range(n)]
        plan = {s: [("fail", "NO_OPTION")] if s in failing else [("ok",)] for s in names}
        return names, plan

    def test_limit_is_exact_with_many_workers(self):
        names, plan = self.sessions(30)
        h = Harness(plan, delay=0.02)
        h.limit = 10
        h.run(h.ctx(names, "loop"), limit=40)
        stats = h.saved_stats()
        self.assertEqual(stats["ok"], 10)
        self.assertEqual(h.used, 10)
        self.assertEqual(len([m for m in h.bot_messages if m[1] == "report_limit_reached"]), 1)

    def test_failed_attempts_do_not_use_the_limit(self):
        plan = {"q0": [("fail", "NO_OPTION")] * 4 + [("ok",)]}
        h = Harness(plan, delay=0.02)
        h.limit = 3
        h.run(h.ctx(["q0"], "loop"), limit=40)
        stats = h.saved_stats()
        self.assertEqual(stats["ok"], 3)
        self.assertEqual(stats["failed"], 4)
        self.assertEqual(h.used, 3)

    def test_previous_usage_counts_toward_the_limit(self):
        names, plan = self.sessions(10)
        h = Harness(plan, delay=0.02)
        h.limit = 10
        h.used = 7
        h.run(h.ctx(names, "loop"), limit=40)
        self.assertEqual(h.saved_stats()["ok"], 3)
        self.assertEqual(h.used, 10)

    def test_no_limit_means_no_gate(self):
        names, plan = self.sessions(6)
        h = Harness(plan, delay=0.02)
        h.run(h.ctx(names, "loop"), stop_after=1.0)
        ok, bad = count(h.returned)
        self.assertGreater(ok, 6)
        self.assertEqual(h.saved_stats()["ok"], ok)


class TotalTarget(unittest.TestCase):
    def names(self, n):
        names = [f"t{i}" for i in range(n)]
        return names, {s: [("ok",)] for s in names}

    def test_target_is_reported_exactly_the_requested_number_of_times(self):
        names, plan = self.names(30)
        h = Harness(plan, delay=0.02)
        ctx = h.ctx(names, "loop")
        ctx["total_reports"] = 15
        h.run(ctx, limit=40)
        stats = h.saved_stats()
        self.assertEqual(stats["ok"], 15)
        self.assertEqual(sum(1 for r in h.returned if r[1]), 15)
        self.assertFalse(h.stop_notices[-1]["stopped"])
        self.assertIn(("report_started_total", {"count": 15}), h.txt_calls)

    def test_failures_do_not_count_toward_the_target(self):
        plan = {"t0": [("fail", "NO_OPTION")] * 4 + [("ok",)]}
        h = Harness(plan, delay=0.02)
        ctx = h.ctx(["t0"], "loop")
        ctx["total_reports"] = 5
        h.run(ctx, limit=60)
        stats = h.saved_stats()
        self.assertEqual(stats["ok"], 5)
        self.assertEqual(stats["failed"], 4)

    def test_smaller_report_limit_wins_over_target(self):
        names, plan = self.names(20)
        h = Harness(plan, delay=0.02)
        h.limit = 6
        ctx = h.ctx(names, "loop")
        ctx["total_reports"] = 15
        h.run(ctx, limit=40)
        self.assertEqual(h.saved_stats()["ok"], 6)
        self.assertEqual(len([m for m in h.bot_messages if m[1] == "report_limit_reached"]), 1)

    def test_unlimited_mode_is_blocked_without_permission(self):
        names, plan = self.names(5)
        h = Harness(plan, delay=0.02)
        h.unlimited = False
        h.run(h.ctx(names, "loop"), limit=20)
        self.assertEqual(sum(h.calls.values()), 0)
        self.assertIn("report_unlimited_not_allowed", h.event.replies)
        self.assertEqual(h.locked, {})

    def test_counted_loop_is_allowed_without_unlimited_permission(self):
        names, plan = self.names(5)
        h = Harness(plan, delay=0.02)
        h.unlimited = False
        ctx = h.ctx(names, "loop")
        ctx["total_reports"] = 4
        h.run(ctx, limit=20)
        self.assertEqual(h.saved_stats()["ok"], 4)

    def test_fixed_per_account_mode_is_not_affected(self):
        names, plan = self.names(4)
        h = Harness(plan, delay=0.02)
        h.unlimited = False
        h.run(h.ctx(names, "fixed", per_account=3), limit=20)
        self.assertEqual(h.saved_stats()["ok"], 12)


class SubscriptionEnds(unittest.TestCase):
    def test_report_stops_when_subscription_ends(self):
        names = [f"e{i}" for i in range(6)]
        plan = {s: [("ok",)] for s in names}
        h = Harness(plan, delay=0.03)
        h.entitled = False
        h.ns["REPORT_ACCESS_CHECK_EVERY"] = 1
        started = time_mod.monotonic()
        h.run(h.ctx(names, "loop"), limit=40, uid=7)
        self.assertLess(time_mod.monotonic() - started, 20)
        ok, bad = count(h.returned)
        stats = h.saved_stats()
        self.assertEqual((stats["ok"], stats["failed"]), (ok, bad))
        self.assertIn((7, "report_stopped_expired"), h.bot_messages)
        self.assertEqual(h.locked, {})

    def test_admin_report_is_never_stopped_by_expiry(self):
        names = [f"a{i}" for i in range(4)]
        plan = {s: [("ok",)] for s in names}
        h = Harness(plan, delay=0.03)
        h.entitled = False
        h.ns["REPORT_ACCESS_CHECK_EVERY"] = 1
        h.run(h.ctx(names, "loop"), uid=1, stop_after=2.5)
        self.assertNotIn((1, "report_stopped_expired"), h.bot_messages)
        self.assertGreater(h.saved_stats(1)["ok"], 4)


class LoopModeStats(unittest.TestCase):
    def test_stop_counts_every_finished_report(self):
        sessions = [f"l{i}" for i in range(8)]
        plan = {s: [("ok",)] for s in sessions}
        h = Harness(plan, delay=0.05)
        h.run(h.ctx(sessions, "loop"), stop_after=1.5)
        ok, bad = count(h.returned)
        stats = h.saved_stats()
        self.assertGreater(ok, 8)
        self.assertEqual(stats["ok"], ok)
        self.assertEqual(stats["failed"], bad)
        self.assertEqual(h.locked, {})
        self.assertNotIn("report_active:7", h.redis.kv)
        self.assertNotIn("stop:7", h.redis.kv)

    def test_all_dead_accounts_end_the_run(self):
        sessions = [f"d{i}" for i in range(5)]
        plan = {s: [("ok",)] for s in sessions}
        h = Harness(plan, dead_connect=set(sessions))
        h.run(h.ctx(sessions, "loop"), limit=30)
        stats = h.saved_stats()
        self.assertEqual(stats["ok"], 0)
        self.assertEqual(stats["failed"], 5)
        for s in sessions:
            self.assertEqual(h.connects[s], 1)

    def test_mixed_failures_in_loop_are_counted(self):
        sessions = [f"m{i}" for i in range(6)]
        plan = {s: [("ok",)] for s in sessions}
        plan["m0"] = [("fail", "NO_OPTION")]
        plan["m1"] = [("ok",), ("fail", "CONN_TimeoutError")]
        h = Harness(plan, delay=0.02)
        h.run(h.ctx(sessions, "loop"), stop_after=1.2)
        ok, bad = count(h.returned)
        stats = h.saved_stats()
        self.assertEqual((stats["ok"], stats["failed"]), (ok, bad))


if __name__ == "__main__":
    unittest.main()
