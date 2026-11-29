import asyncio
import os
import re
import sys
import time

from test_option_walk import (
    SRC,
    FakeTypes,
    FakeErrors,
    Opt,
    ReportResultAddComment,
    ReportResultChooseOption,
    ReportResultReported,
    build,
)
from test_report_stats import Harness


class UpdateStatusRequest:
    def __init__(self, **kw):
        self.kw = kw


class ReportRequest:
    def __init__(self, **kw):
        self.kw = kw


FUNCTIONS = type(
    "F",
    (),
    {
        "account": type("A", (), {"UpdateStatusRequest": UpdateStatusRequest}),
        "messages": type("M", (), {"ReportRequest": ReportRequest}),
    },
)

ROOT_MENU = [("2", "Child abuse"), ("7", "Scam or fraud"), ("9", "Spam")]
SUB_MENU = [("71", "Impersonation"), ("72", "Deceptive or unrealistic financial claims"), ("73", "Malware, phishing")]


class LatencyCli:
    def __init__(self, rtt):
        self.rtt = rtt

    def is_connected(self):
        return True

    async def disconnect(self):
        pass

    async def __call__(self, req):
        await asyncio.sleep(self.rtt)
        if isinstance(req, UpdateStatusRequest):
            return True
        option = req.kw["option"]
        if option == b"":
            return ReportResultChooseOption([Opt(k, t) for k, t in ROOT_MENU])
        if option == b"7":
            return ReportResultChooseOption([Opt(k, t) for k, t in SUB_MENU])
        if option == b"72":
            return ReportResultAddComment(option=b"72c")
        return ReportResultReported()


def measure(accounts, rtt, mongo_ms, seconds):
    sessions = [f"s{i}" for i in range(accounts)]
    h = Harness({s: [("ok",)] for s in sessions}, op_timeout=30)

    async def connect_session_client(sess):
        await asyncio.sleep(rtt)
        return LatencyCli(rtt), None

    async def noop(*a, **k):
        return None

    async def join_group(cli, target, sess, skip_join=False):
        await asyncio.sleep(rtt)
        return object()

    def bump(uid, n=1):
        time.sleep(mongo_ms * 4 / 1000.0)
        return {"hit": False}

    default_conc = re.search(r'REPORT_CONCURRENCY = int\(os.getenv\("REPORT_CONCURRENCY", "(\d+)"\)\)', SRC).group(1)
    h.ns["REPORT_CONCURRENCY"] = int(os.getenv("REPORT_CONCURRENCY", default_conc))
    h.ns["connect_session_client"] = connect_session_client
    h.ns["bump_report_usage"] = bump
    h.ns["_account_op_timeout"] = lambda ctx: 30.0
    h.ns["_report_inter_delay"] = None

    prov = dict(h.ns)
    prov.pop("run_path_with_client", None)
    prov.pop("_report_inter_delay", None)
    prov.pop("_account_op_timeout", None)
    prov.update(
        {
            "types": FakeTypes(),
            "errors": FakeErrors,
            "functions": FUNCTIONS,
            "join_group": join_group,
            "_resolve_story_peer": noop,
            "drop_account": noop,
            "_is_frozen": lambda e: False,
            "_is_unauthorized_like": lambda e: False,
            "_peer_cache_pop": noop,
            "_join_fail_reason": lambda peer: None,
            "_run_scam_report": noop,
            "_run_fake_report": noop,
            "_report_rpc_fail": lambda *a, **k: "RPC_ERROR",
            "_report_ok_log": lambda *a, **k: None,
            "_report_log_bits": lambda *a, **k: "",
            "_pick_comment": lambda ctx, need_comment=True: _aw("comment"),
            "_is_valid_peer": lambda peer: True,
            "get_user_lang": lambda uid: "fa",
            "REPORT_OPT_TRANSLATIONS": {},
        }
    )
    built = build(
        ["run_path_with_client", "_report_inter_delay", "_account_op_timeout"], prov
    )
    h.ns["run_path_with_client"] = built["run_path_with_client"]
    h.ns["_report_inter_delay"] = built["_report_inter_delay"]
    h.ns["_account_op_timeout"] = lambda ctx: 30.0

    ctx = h.ctx(sessions, "loop")
    ctx["path"] = [
        {"text": "Scam or fraud", "raw_text": "Scam or fraud", "option": b"7", "key": "7"},
        {"text": "Deceptive", "raw_text": "Deceptive or unrealistic financial claims", "option": b"72", "key": "72"},
    ]
    ctx["msg_ids"] = [5]
    started = time.monotonic()
    h.run(ctx, stop_after=seconds, limit=seconds + 60)
    elapsed = time.monotonic() - started
    stats = h.saved_stats()
    return stats["ok"], stats["failed"], elapsed


async def _aw_inner(v):
    return v


def _aw(v):
    return _aw_inner(v)


if __name__ == "__main__":
    accounts = int(sys.argv[1]) if len(sys.argv) > 1 else 40
    rtt = float(sys.argv[2]) if len(sys.argv) > 2 else 0.15
    mongo_ms = float(sys.argv[3]) if len(sys.argv) > 3 else 5.0
    seconds = float(sys.argv[4]) if len(sys.argv) > 4 else 15.0
    ok, failed, elapsed = measure(accounts, rtt, mongo_ms, seconds)
    print(
        f"accounts={accounts} rtt={rtt}s mongo={mongo_ms}ms/op "
        f"ok={ok} failed={failed} run={elapsed:.1f}s rate={ok / seconds:.1f} reports/s"
    )
