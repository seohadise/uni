import ast, asyncio, pathlib, re, types as pytypes, unittest

SRC = (pathlib.Path(__file__).parent.parent / "main-v6.py").read_text(encoding="utf-8")
TREE = ast.parse(SRC)

REASON_CLASSES = (
    "InputReportReasonSpam", "InputReportReasonViolence", "InputReportReasonPornography",
    "InputReportReasonChildAbuse", "InputReportReasonFake", "InputReportReasonIllegalDrugs",
    "InputReportReasonPersonalDetails", "InputReportReasonCopyright", "InputReportReasonOther",
    "InputReportReasonGeoIrrelevant",
)
# Mirrors real Telethon: there is no InputReportReasonScam.
FakeTypes = pytypes.SimpleNamespace(**{n: type(n, (), {}) for n in REASON_CLASSES})


def load(names, extra=None):
    ns = {"re": re, "types": FakeTypes, "asyncio": asyncio}
    ns.update(extra or {})
    for node in TREE.body:
        if isinstance(node, ast.Assign):
            hit = any(isinstance(t, ast.Name) and t.id in names for t in node.targets)
        else:
            hit = getattr(node, "name", None) in names
        if hit:
            exec(compile(ast.Module([node], []), "main-v6", "exec"), ns)
    return ns


class ReportPeerRequest:
    def __init__(self, peer, reason, message):
        self.peer, self.reason, self.message = peer, reason, message


class FakeClient:
    def __init__(self):
        self.calls = []

    async def __call__(self, req):
        self.calls.append(req)
        return True


PROFILE_NAMES = (
    "_report_peer_legacy", "_send_peer_report", "_peer_reason_for_code",
    "_resolve_peer_reason_cls", "_reason_spec", "REPORT_REASON_SPECS", "_ReasonSpec",
    "_SCAM_ROOT", "_IMPERSONATION_ALIASES", "_SCAM_ONLY_ALIASES", "_reason_code_from_path",
    "_norm_option", "_peer_report_message", "_SCAM_PEER_PREFIX", "REPORT_API_LIMIT_SCAM",
    "REPORT_REASON_CODES",
)

EXPECTED = {
    "spam": "InputReportReasonSpam",
    "violence": "InputReportReasonViolence",
    "porn": "InputReportReasonPornography",
    "child": "InputReportReasonChildAbuse",
    "fake": "InputReportReasonFake",
    "scam": "InputReportReasonOther",
    "drugs": "InputReportReasonIllegalDrugs",
    "personal": "InputReportReasonPersonalDetails",
    "copyright": "InputReportReasonCopyright",
    "other": "InputReportReasonOther",
}


class ProfileReasons(unittest.TestCase):
    def make(self, scam_result=(False, "MESSAGE_ID_REQUIRED_FOR_SCAM")):
        scam_calls = []

        async def scam_via(cli, sess, peer, path, ctx, msg_ids=None, **kwargs):
            scam_calls.append(ctx)
            return scam_result

        async def pick_comment(ctx, need_comment=False):
            return "test comment"

        noop = lambda *a, **k: None
        ns = load(PROFILE_NAMES, {
            "functions": pytypes.SimpleNamespace(
                account=pytypes.SimpleNamespace(ReportPeerRequest=ReportPeerRequest)
            ),
            "errors": pytypes.SimpleNamespace(RPCError=type("RPCError", (Exception,), {})),
            "logger": pytypes.SimpleNamespace(info=noop, warning=noop),
            "_scam_via_messages_report": scam_via,
            "_pick_comment": pick_comment,
            "_report_rpc_fail": lambda *a, **k: "RPC_FAIL",
            "_report_ok_log": noop,
            "_peer_log": lambda p: "peer",
            "_b64d": lambda s: s.encode(),
        })
        return ns, scam_calls

    def run_reason(self, code, **kw):
        ns, scam_calls = self.make(**kw)
        cli = FakeClient()
        path = [{"option": f"pr:{code}".encode(), "text": code}]
        ok, info = asyncio.run(
            ns["_report_peer_legacy"](cli, object(), path, {"mode": "profile"}, sess_id="s1")
        )
        return ok, info, cli.calls, scam_calls, ns

    def test_all_ten_reasons_on_profile(self):
        ns, _ = self.make()
        self.assertEqual(set(ns["REPORT_REASON_CODES"]), set(EXPECTED))
        for code, cls_name in EXPECTED.items():
            with self.subTest(reason=code):
                ok, info, calls, _, _ = self.run_reason(code)
                if code == "scam":
                    # A missing reportable message is an error, not a reason to
                    # silently send an unrelated peer complaint.
                    self.assertEqual((ok, info), (False, "MESSAGE_ID_REQUIRED_FOR_SCAM"))
                    self.assertEqual(calls, [])
                else:
                    self.assertTrue(ok, f"{code} failed: {info}")
                    self.assertEqual(len(calls), 1)
                    self.assertEqual(type(calls[0].reason).__name__, cls_name)

    def test_scam_profile_without_message_returns_an_explicit_error(self):
        ok, info, calls, scam_calls, ns = self.run_reason("scam")
        self.assertEqual((ok, info), (False, "MESSAGE_ID_REQUIRED_FOR_SCAM"))
        self.assertEqual(len(scam_calls), 1)
        self.assertEqual(calls, [])

    def test_scam_with_message_uses_messages_report_only(self):
        ok, info, calls, scam_calls, _ = self.run_reason("scam", scam_result=(True, "OK"))
        self.assertTrue(ok)
        self.assertEqual(calls, [])

    def test_scam_other_failure_is_not_masked(self):
        ok, info, calls, _, _ = self.run_reason("scam", scam_result=(False, "FLOOD_WAIT"))
        self.assertFalse(ok)
        self.assertEqual(info, "FLOOD_WAIT")
        self.assertEqual(calls, [])


class FakeCol:
    def __init__(self, doc):
        self.doc = doc

    def find_one(self, _flt):
        return self.doc


SUB_NAMES = (
    "get_plus_subscription", "_get_plus_subscription_raw", "_has_active_paid_normal_sub",
    "_is_referral_plus", "_PAID_PLUS_SOURCES", "_sub_is_referral", "can_use_accounts",
)

FUTURE = 10**12


class SubscriptionPrecedence(unittest.TestCase):
    def make(self, plus, sub):
        return load(SUB_NAMES, {
            "PLUS_SUBS_COL": FakeCol(plus),
            "SUBS_COL": FakeCol(sub),
            "_user_id_filter": lambda u: {"user_id": u},
            "_days_left": lambda ts: 30 if ts > 0 else 0,
            "_as_expiry_ts": lambda v: v,
            "ADMIN_IDS": set(),
            "IS_RESELLER": False,
            "ACCOUNTS_MIN_SUB_DAYS": 7,
            "is_access_revoked": lambda u: False,
            "is_partner_sync": lambda u: False,
        })

    REF_PLUS = {"user_id": 1, "expires_at": FUTURE, "source": "referral", "max_accounts": 0}
    PAID_PLUS = {"user_id": 1, "expires_at": FUTURE, "source": "paid", "max_accounts": 10}
    NORMAL = {"user_id": 1, "expires_at": FUTURE, "note": "purchase:abc",
              "grant_days": 30, "accounts_allowed": True, "max_accounts": 30}

    def test_normal_purchase_overrides_leftover_referral_plus(self):
        ns = self.make(self.REF_PLUS, self.NORMAL)
        self.assertIsNone(ns["get_plus_subscription"](1))
        self.assertTrue(ns["can_use_accounts"](1))

    def test_raw_getter_still_sees_referral_plus(self):
        ns = self.make(self.REF_PLUS, self.NORMAL)
        self.assertIsNotNone(ns["_get_plus_subscription_raw"](1))

    def test_referral_plus_alone_unchanged(self):
        ns = self.make(self.REF_PLUS, None)
        self.assertIsNotNone(ns["get_plus_subscription"](1))
        self.assertFalse(ns["can_use_accounts"](1))

    def test_paid_plus_still_wins(self):
        ns = self.make(self.PAID_PLUS, self.NORMAL)
        self.assertIsNotNone(ns["get_plus_subscription"](1))

    def test_expired_normal_sub_does_not_hide_referral_plus(self):
        ns = self.make(self.REF_PLUS, {**self.NORMAL, "expires_at": 0})
        self.assertIsNotNone(ns["get_plus_subscription"](1))


if __name__ == "__main__":
    unittest.main()
