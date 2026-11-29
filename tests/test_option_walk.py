import ast
import asyncio
import base64
import difflib
import json
import logging
import os
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).parent.parent
SRC = pathlib.Path(os.environ.get("BOT_SRC") or ROOT / "main-v6.py").read_text(encoding="utf-8")
TREE = ast.parse(SRC)
REPORT_OPT = json.loads((ROOT / "report_options_translations.json").read_text(encoding="utf-8"))


class ReportResultChooseOption:
    def __init__(self, options):
        self.options = options


class ReportResultAddComment:
    def __init__(self, option):
        self.option = option


class ReportResultReported:
    pass


class _Dummy:
    pass


class FakeTypes:
    ReportResultChooseOption = ReportResultChooseOption
    ReportResultAddComment = ReportResultAddComment
    ReportResultReported = ReportResultReported
    InputPeerChannel = type("InputPeerChannel", (), {})
    Channel = type("Channel", (), {})
    MessageService = type("MessageService", (), {})

    def __getattr__(self, name):
        return type(name, (), {})


class RPCError(Exception):
    pass


class FakeErrors:
    RPCError = RPCError
    FloodWaitError = type("FloodWaitError", (RPCError,), {})
    ChannelPrivateError = type("ChannelPrivateError", (RPCError,), {})


def top_level_defs():
    defs = {}
    for node in TREE.body:
        if isinstance(node, ast.Assign):
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names = [node.target.id]
        else:
            names = [getattr(node, "name", None)]
        for n in names:
            if n:
                defs[n] = node
    return defs


def build(roots, provided):
    defs = top_level_defs()
    ns = dict(provided)
    seen = set()
    order = []

    def visit(name):
        if name in ns or name in seen or name not in defs:
            return
        seen.add(name)
        node = defs[name]
        for sub in ast.walk(node):
            if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load):
                visit(sub.id)
        order.append(node)

    for r in roots:
        visit(r)
    for node in order:
        exec(compile(ast.Module([node], []), "main-v6", "exec"), ns)
    return ns


class Opt:
    def __init__(self, key, text):
        self.option = key.encode() if isinstance(key, str) else key
        self.text = text


def menu_en():
    return {
        "": [("2", "Child abuse"), ("3", "Violence"), ("4", "Illegal goods and services"), ("5", "Illegal adult content"), ("6", "Personal data"), ("7", "Scam or fraud"), ("8", "Copyright"), ("9", "Spam"), ("a", "Other")],
        "2": [("21", "Child sexual abuse"), ("22", "Child physical abuse")],
        "3": [("31", "Insults or false information"), ("32", "Graphic or disturbing content"), ("33", "Extreme violence, dismemberment"), ("34", "Hate speech or symbols"), ("35", "Calling for violence"), ("36", "Organized crime"), ("37", "Terrorism"), ("38", "Animal abuse")],
        "4": [("41", "Weapons"), ("42", "Drugs"), ("43", "Fake documents"), ("44", "Counterfeit money"), ("45", "Hacking tools and malware"), ("46", "Counterfeit goods"), ("47", "Other goods and services")],
        "42": [("421", "Nicotine products"), ("422", "Illegal drugs"), ("423", "Other substances")],
        "5": [("52", "Illegal sexual services"), ("53", "Non-consensual sexual images"), ("54", "Other illegal sexual content"), ("55", "Animal abuse"), ("56", "Child abuse"), ("57", "Pornography")],
        "6": [("61", "Private images"), ("62", "Phone number"), ("63", "Address"), ("64", "Stolen data or credentials"), ("65", "Other personal information")],
        "7": [("71", "Impersonation"), ("72", "Deceptive or unrealistic financial claims"), ("73", "Malware, phishing"), ("74", "Fraudulent seller, product or service")],
        "9": [("91", "Promoting illegal content"), ("92", "Promoting other content"), ("93", "Insults or false information")],
        "a": [("a1", "False information or defamation"), ("a2", "Something else"), ("a4", "Illegal adult content")],
    }


def menu_fa():
    fa = {k: v.get("fa") for k, v in REPORT_OPT.items()}
    fa["72"] = "ادعاهای مالی فریبنده یا غیرواقعی"
    fa["74"] = "فروشنده، محصول یا خدمت جعلی"
    en = menu_en()
    return {parent: [(k, fa.get(k) or t) for k, t in items] for parent, items in en.items()}


def menu_opaque_fa():
    base = menu_fa()
    return {
        ("k" + parent if parent else ""): [("k" + k, t) for k, t in items]
        for parent, items in base.items()
    }


class FakeCli:
    pass


class Walk:
    def __init__(self, menu, terminal_comment=True):
        self.menu = menu
        self.terminal_comment = terminal_comment
        self.requested = []

    async def report_req(self, cli, peer, ids, option, message="", **kwargs):
        option = bytes(option or b"")
        key = option.decode()
        self.requested.append((key, message))
        if key.endswith("#c"):
            return ReportResultReported()
        if key == "":
            items = self.menu[""]
        elif key in self.menu:
            items = self.menu[key]
        else:
            if self.terminal_comment:
                return ReportResultAddComment(option=(key + "#c").encode())
            return ReportResultReported()
        return ReportResultChooseOption([Opt(k, t) for k, t in items])


def make_ns(walk, menu_keys_prefix=""):
    async def pick_comment(ctx, need_comment=True):
        return "comment"

    async def noop(*a, **k):
        return None

    async def ensure_id(cli, peer):
        return 5

    provided = {
        "types": FakeTypes(),
        "errors": FakeErrors,
        "logger": logging.getLogger("t"),
        "re": re,
        "asyncio": asyncio,
        "json": json,
        "base64": base64,
        "difflib": difflib,
        "os": os,
        "REPORT_OPT_TRANSLATIONS": REPORT_OPT,
        "_pick_comment": pick_comment,
        "_report_req": walk.report_req,
        "_report_step_pause": noop,
        "_mark_channel_posts_seen": noop,
        "_ensure_reportable_msg_id": ensure_id,
        "_report_peer_legacy": noop,
        "_is_valid_peer": lambda peer: True,
        "_join_fail_reason": lambda peer: None,
        "_report_rpc_fail": lambda *a, **k: "RPC_ERROR",
        "_report_ok_log": lambda *a, **k: None,
        "get_user_lang": lambda uid: "fa",
        "txt": lambda uid, key, **kw: key,
    }
    return build(["_walk_messages_report", "_walked_reason_conflict", "_reason_code_from_path"], provided)


def run_walk(menu, reason, path=None):
    walk = Walk(menu)
    ns = make_ns(walk)
    ok, info = asyncio.run(
        ns["_walk_messages_report"](
            FakeCli(), object(), path or [], {"mode": "msg"}, [5], sess_id="s", reason_code=reason
        )
    )
    keys = [k for k, _ in walk.requested if k and not k.endswith("#c")]
    return ok, info, keys, walk


EXPECTED = {
    "spam": ["9", "92"],
    "violence": ["3", "32"],
    "porn": ["5", "57"],
    "child": ["2", "21"],
    "fake": ["7", "71"],
    "scam": ["7", "72"],
    "drugs": ["4", "42", "422"],
    "personal": ["6", "65"],
    "copyright": ["8"],
    "other": ["a", "a2"],
}


class OptionWalk(unittest.TestCase):
    def check_menu(self, menu, strip_prefix=""):
        for reason, expected in EXPECTED.items():
            ok, info, keys, walk = run_walk(menu, reason)
            keys = [k[len(strip_prefix):] if strip_prefix and k.startswith(strip_prefix) else k for k in keys]
            self.assertTrue(ok, (reason, info, keys))
            self.assertEqual(keys, expected, reason)

    def test_english_menu_every_reason(self):
        self.check_menu(menu_en())

    def test_persian_menu_every_reason(self):
        self.check_menu(menu_fa())

    def test_unknown_option_keys_still_pick_right_text(self):
        menu = menu_opaque_fa()
        for reason, expected in EXPECTED.items():
            walk = Walk(menu)
            ns = make_ns(walk)
            ok, info = asyncio.run(
                ns["_walk_messages_report"](
                    FakeCli(), object(), [], {"mode": "msg"}, [5], sess_id="s", reason_code=reason
                )
            )
            keys = [k[1:] for k, _ in walk.requested if k and not k.endswith("#c")]
            self.assertTrue(ok, (reason, info))
            self.assertEqual(keys, expected, reason)

    def test_scam_never_picks_phishing_or_impersonation_in_persian(self):
        ok, info, keys, _ = run_walk(menu_fa(), "scam")
        self.assertEqual(keys[-1], "72")

    def test_scam_report_sends_comment_on_final_step(self):
        ok, info, keys, walk = run_walk(menu_fa(), "scam")
        self.assertTrue(ok)
        self.assertEqual(walk.requested[-1][1], "comment")

    def test_recorded_path_is_followed_exactly(self):
        menu = menu_fa()
        path = [
            {"text": "کلاهبرداری یا فریب", "raw_text": "کلاهبرداری یا فریب", "option": b"7", "key": "7"},
            {"text": "x", "raw_text": "ادعاهای مالی فریبنده یا غیرواقعی", "option": b"73", "key": "73"},
        ]
        ok, info, keys, _ = run_walk(menu, "scam", path)
        self.assertEqual(keys, ["7", "73"])
        self.assertTrue(ok)

    def test_wrong_reason_is_not_reported_as_success(self):
        menu = menu_en()
        path = [
            {"text": "Violence", "raw_text": "Violence", "option": b"3", "key": "3"},
            {"text": "Graphic", "raw_text": "Graphic or disturbing content", "option": b"32", "key": "32"},
        ]
        ok, info, keys, _ = run_walk(menu, "child", path)
        self.assertFalse(ok)
        self.assertTrue(info.startswith("REASON_MISMATCH") or info in ("NO_OPTION", "PATH_MISMATCH"), info)


class ConflictRule(unittest.TestCase):
    def setUp(self):
        self.ns = make_ns(Walk(menu_en()))

    def step(self, key, text):
        return {"text": text, "raw_text": text, "option": key.encode(), "key": key}

    def test_same_reason_has_no_conflict(self):
        f = self.ns["_walked_reason_conflict"]
        self.assertIsNone(f("scam", [self.step("7", "Scam or fraud"), self.step("72", "Deceptive or unrealistic financial claims")]))
        self.assertIsNone(f("fake", [self.step("7", "Scam or fraud"), self.step("71", "Impersonation")]))
        self.assertIsNone(f("child", [self.step("2", "Child abuse"), self.step("21", "Child sexual abuse")]))
        self.assertIsNone(f("drugs", [self.step("4", "Illegal goods and services"), self.step("42", "Drugs"), self.step("422", "Illegal drugs")]))

    def test_different_reason_is_a_conflict(self):
        f = self.ns["_walked_reason_conflict"]
        self.assertEqual(f("child", [self.step("3", "Violence"), self.step("32", "Graphic")]), "violence")
        self.assertEqual(f("scam", [self.step("9", "Spam"), self.step("92", "x")]), "spam")
        self.assertEqual(f("porn", [self.step("5", "Illegal adult content"), self.step("56", "Child abuse")]), "child")

    def test_unknown_path_is_not_blamed(self):
        f = self.ns["_walked_reason_conflict"]
        self.assertIsNone(f("scam", []))
        self.assertIsNone(f("", [self.step("3", "Violence")]))


if __name__ == "__main__":
    unittest.main()
