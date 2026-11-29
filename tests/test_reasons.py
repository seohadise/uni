import ast, asyncio, pathlib, re, types as pytypes, unittest

SRC = (pathlib.Path(__file__).parent.parent / "main-v6.py").read_text(encoding="utf-8")
TREE = ast.parse(SRC)

class Any_:
    def __getattr__(self, name):
        return type(name, (), {})

def load(*names):
    ns = {"re": re, "types": Any_(), "asyncio": asyncio, "json": __import__("json")}
    for node in TREE.body:
        if isinstance(node, ast.Assign):
            tn = [t.id for t in node.targets if isinstance(t, ast.Name)]
            hit = any(n in names for n in tn)
        else:
            hit = getattr(node, "name", None) in names
        if hit:
            exec(compile(ast.Module([node], []), "main-v6", "exec"), ns)
    return ns

NAMES = (
    "_fold_opt_text", "_text_has_alias", "_option_key", "_option_text_folded",
    "_option_forbidden_for", "_pick_reason_option", "_reason_spec", "REPORT_REASON_SPECS",
    "_ReasonSpec", "_SCAM_ROOT", "_IMPERSONATION_ALIASES", "_SCAM_ONLY_ALIASES",
)

class Opt:
    def __init__(self, key, text):
        self.option = key.encode()
        self.text = text

class ReasonPick(unittest.TestCase):
    def setUp(self):
        self.ns = load(*NAMES)

    def pick(self, code, level, opts):
        o = self.ns["_pick_reason_option"](opts, code, level)
        return None if o is None else o.option.decode()

    def test_scam_persian_screenshot_picks_financial_claims(self):
        opts = [
            Opt("71", "جعل هویت"),
            Opt("72", "ادعاهای مالی فریبنده یا غیرواقعی"),
            Opt("73", "بدافزار، فیشینگ"),
            Opt("74", "فروشنده، محصول یا خدمت جعلی"),
        ]
        self.assertEqual(self.pick("scam", 1, opts), "72")

    def test_scam_english(self):
        opts = [
            Opt("71", "Impersonation"),
            Opt("74", "Fraudulent seller, product or service"),
            Opt("72", "Deceptive or unrealistic financial claims"),
            Opt("73", "Malware, phishing"),
        ]
        self.assertEqual(self.pick("scam", 1, opts), "72")

    def test_scam_never_impersonation(self):
        opts = [Opt("71", "جعل هویت")]
        self.assertIsNone(self.pick("scam", 1, opts))

    def test_fake_picks_impersonation_not_scam_options(self):
        opts = [
            Opt("71", "جعل هویت"),
            Opt("72", "ادعاهای مالی فریبنده یا غیرواقعی"),
            Opt("74", "فروشنده، محصول یا خدمت جعلی"),
        ]
        self.assertEqual(self.pick("fake", 1, opts), "71")

    def test_scam_root_and_child(self):
        root = [Opt("2", "Child abuse"), Opt("7", "Scam or fraud"), Opt("9", "Spam")]
        self.assertEqual(self.pick("scam", 0, root), "7")
        self.assertEqual(self.pick("child", 0, root), "2")
        self.assertEqual(self.pick("child", 1, [Opt("21", "Child sexual abuse"), Opt("22", "Child physical abuse")]), "21")

    def test_child_persian(self):
        root = [Opt("2", "سوءاستفاده از کودکان"), Opt("5", "محتوای بزرگسال غیرقانونی")]
        self.assertEqual(self.pick("child", 0, root), "2")
        self.assertEqual(self.pick("porn", 0, root), "5")

class StaleLock(unittest.TestCase):
    def run_filter(self, locks, live, active):
        ns = load("_filter_unlocked_sessions")
        unlocked = []
        class R:
            async def get(self, k):
                if k.startswith("active_pool:"):
                    v = active.get(int(k.split(":")[1]))
                    return __import__("json").dumps(v) if v is not None else None
        ns["redis"] = R()
        ns["_blocked_account_ids"] = lambda: set()
        async def owner(s): return locks.get(s)
        ns["_lock_owner"] = owner
        async def running(o): return live[o]
        ns["is_report_really_running"] = running
        async def unlock(s): unlocked.append(s)
        ns["unlock_account"] = unlock
        ns["logger"] = pytypes.SimpleNamespace(warning=lambda *a, **k: None)
        res = asyncio.run(ns["_filter_unlocked_sessions"](["a", "b", "c"], 1))
        return res, unlocked

    def test_lock_in_running_pool_is_busy(self):
        res, _ = self.run_filter({"a": 9}, {9: True}, {9: ["a"]})
        self.assertEqual(res, ["b", "c"])

    def test_stale_lock_of_running_owner_is_free(self):
        res, un = self.run_filter({"a": 9}, {9: True}, {9: ["z"]})
        self.assertEqual(res, ["a", "b", "c"]); self.assertEqual(un, ["a"])

    def test_lock_of_finished_owner_is_free(self):
        res, _ = self.run_filter({"a": 9}, {9: False}, {})
        self.assertEqual(res, ["a", "b", "c"])

    def test_running_owner_without_pool_info_stays_busy(self):
        res, _ = self.run_filter({"a": 9}, {9: True}, {})
        self.assertEqual(res, ["b", "c"])

if __name__ == "__main__":
    unittest.main()
