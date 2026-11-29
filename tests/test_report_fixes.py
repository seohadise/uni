import ast, asyncio, pathlib, types as pytypes, unittest

SRC = (pathlib.Path(__file__).parent.parent / "main-v6.py").read_text(encoding="utf-8")
TREE = ast.parse(SRC)

def grab(*names):
    ns = {"asyncio": asyncio, "INT32_MAX": 2147483647, "INT32_MIN": -2147483648,
          "REPORT_MSG_IDS_PER_ACCOUNT": 1}
    for node in TREE.body:
        n = getattr(node, "name", None)
        if n in names:
            exec(compile(ast.Module([node], []), "main-v6", "exec"), ns)
    return ns

class IdTests(unittest.TestCase):
    def test_dedupe_and_range(self):
        ns = grab("_safe_int32_ids")
        self.assertEqual(ns["_safe_int32_ids"]([5, 3, 5, "3", 2**40, "x", 7]), [5, 3, 7])

    def test_all_ids_covered_across_sessions(self):
        ns = grab("_safe_int32_ids", "_pick_msg_ids_for_session")
        ctx = {"msg_ids": [10, 11, 12, 13]}
        got = [ns["_pick_msg_ids_for_session"](ctx, f"s{i}")[0] for i in range(4)]
        self.assertEqual(sorted(got), [10, 11, 12, 13])
        self.assertEqual(ns["_pick_msg_ids_for_session"](ctx, "s0")[0], got[0])

class ReportableIds(unittest.TestCase):
    def test_skips_own_and_service(self):
        class MS: pass
        ns = grab("_reportable_ids_in_order")
        ns["types"] = pytypes.SimpleNamespace(MessageService=MS)
        m = lambda i, out=False, action=None: pytypes.SimpleNamespace(id=i, out=out, action=action)
        svc = MS(); svc.id = 9; svc.out = False; svc.action = None
        self.assertEqual(ns["_reportable_ids_in_order"]([m(1, out=True), m(2), svc, m(3, action=1), m(4)]), [2, 4])

class ScamNeverOther(unittest.TestCase):
    def setUp(self):
        self.ns = grab("_run_scam_report", "_scam_via_messages_report", "_send_peer_report")
        ns = self.ns
        ns["_reason_code_from_path"] = lambda p: "scam"
        ns["_safe_int32_ids"] = lambda l: [int(x) for x in l or []]
        ns["_path_keys_for_log"] = lambda p: []
        ns["_report_log_bits"] = lambda *a, **k: ""
        ns["logger"] = pytypes.SimpleNamespace(error=lambda *a, **k: None, warning=lambda *a, **k: None, info=lambda *a, **k: None)
        ns["peer_calls"] = 0
        async def pick(*a, **k): return "c"
        ns["_pick_comment"] = pick
        async def ensure(cli, peer): return 5
        ns["_ensure_reportable_msg_id"] = ensure

    def run_scam(self, walk_ok, ctx):
        ns = self.ns
        async def walk(*a, **k): return (walk_ok, "REPORTED" if walk_ok else "NO_OPTION")
        ns["_walk_messages_report"] = walk
        async def target_posts(cli, sid, peer, path, c, pc, *, reason_code):
            return (walk_ok, "REPORTED" if walk_ok else "NO_OPTION", peer, [1])
        ns["_report_target_posts"] = target_posts
        sent = []
        async def send(*a, **k): sent.append(a); return (True, "REPORTED_PEER")
        ns["_send_peer_report"] = send
        res = asyncio.run(ns["_run_scam_report"](None, "s", object(), [], ctx, {}))
        return res, sent

    def test_failure_is_failure_and_no_other_report(self):
        for ctx in ({"peer_only": True}, {"msg_ids": [1]}):
            res, sent = self.run_scam(False, ctx)
            self.assertFalse(res[1], ctx); self.assertEqual(sent, [])

    def test_success_sends_no_extra_other(self):
        for ctx in ({"peer_only": True}, {"msg_ids": [1]}):
            res, sent = self.run_scam(True, ctx)
            self.assertTrue(res[1]); self.assertEqual(sent, [])


class NoResendOnTimeout(unittest.TestCase):
    def test_timeout_single_attempt(self):
        ns = grab("_report_req")
        calls = []
        class FakeReq:
            def __init__(self, **k): pass
        ns["functions"] = pytypes.SimpleNamespace(messages=pytypes.SimpleNamespace(ReportRequest=FakeReq))
        ns["types"] = pytypes.SimpleNamespace(); ns["REPORT_RPC_TIMEOUT"] = 0.05
        ns["_is_valid_peer"] = lambda p: True
        ns["_safe_int32_ids"] = lambda l: list(l)
        ns["_norm_option"] = lambda o: o
        async def gate(): pass
        ns["_global_report_gate"] = gate
        async def cli(req):
            calls.append(1); await asyncio.sleep(1)
        cli.is_connected = lambda: True
        with self.assertRaises(asyncio.TimeoutError):
            asyncio.run(ns["_report_req"](cli, object(), [1], b"", ""))
        self.assertEqual(len(calls), 1)

if __name__ == "__main__":
    unittest.main()
