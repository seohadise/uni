import asyncio
import logging
import random
import re
import unittest

from test_option_walk import build, REPORT_OPT, FakeTypes


def make_ns():
    async def no_ai(kind, target="", reason=""):
        return None

    provided = {
        "types": FakeTypes(),
        "logger": logging.getLogger("t"),
        "re": re,
        "random": random,
        "REPORT_OPT_TRANSLATIONS": REPORT_OPT,
        "_get_ai_cached_comment": no_ai,
        "get_user_lang": lambda uid: "fa",
    }
    return build(["_pick_comment", "_ai_kind_for_ctx", "_path_needs_channel_ban"], provided)


def step(key, text):
    return {"key": key, "text": text, "raw_text": text, "option": key.encode()}


def ctx(*steps, mode="msg"):
    return {"mode": mode, "path": list(steps), "comment_source": "text", "target": "@t"}


class DefaultComments(unittest.TestCase):
    def setUp(self):
        self.ns = make_ns()

    def comment(self, c):
        outs = {asyncio.run(self.ns["_pick_comment"](c, True)).lower() for _ in range(12)}
        return " || ".join(outs)

    def test_child_sexual_abuse_is_not_described_as_porn(self):
        c = ctx(step("2", "Child abuse"), step("21", "Child sexual abuse"))
        text = self.comment(c)
        self.assertIn("child", text)
        self.assertNotIn("pornograph", text)
        self.assertEqual(self.ns["_ai_kind_for_ctx"](c), "child")

    def test_child_persian_labels(self):
        c = ctx(step("2", "سوءاستفاده از کودکان"), step("21", "سوءاستفاده جنسی از کودک"))
        self.assertIn("child", self.comment(c))
        self.assertEqual(self.ns["_ai_kind_for_ctx"](c), "child")

    def test_child_physical_abuse(self):
        c = ctx(step("2", "Child abuse"), step("22", "Child physical abuse"))
        self.assertIn("child", self.comment(c))
        self.assertTrue(self.ns["_path_needs_channel_ban"](c))

    def test_child_under_adult_menu(self):
        c = ctx(step("5", "Illegal adult content"), step("56", "Child abuse"))
        self.assertIn("child", self.comment(c))
        self.assertEqual(self.ns["_ai_kind_for_ctx"](c), "child")

    def test_porn_stays_porn(self):
        c = ctx(step("5", "Illegal adult content"), step("57", "Pornography"))
        self.assertIn("pornograph", self.comment(c))
        self.assertEqual(self.ns["_ai_kind_for_ctx"](c), "porn")

    def test_drugs_only_for_drug_paths(self):
        c = ctx(step("4", "Illegal goods and services"), step("42", "Drugs"), step("422", "Illegal drugs"))
        self.assertIn("drug", self.comment(c))
        self.assertEqual(self.ns["_ai_kind_for_ctx"](c), "drugs")

    def test_weapons_and_fakes_are_not_described_as_drugs(self):
        for key, label in (("41", "Weapons"), ("43", "Fake documents"), ("45", "Hacking tools and malware")):
            c = ctx(step("4", "Illegal goods and services"), step(key, label))
            text = self.comment(c)
            self.assertIn("illegal goods", text, label)
            self.assertNotIn("narcotics", text, label)
            self.assertEqual(self.ns["_ai_kind_for_ctx"](c), "goods", label)

    def test_violence_and_personal(self):
        v = ctx(step("3", "Violence"), step("32", "Graphic or disturbing content"))
        self.assertIn("violen", self.comment(v))
        p = ctx(step("6", "Personal data"), step("62", "Phone number"))
        self.assertIn("personal", self.comment(p))

    def test_scam_and_fake_modes(self):
        s = ctx(step("7", "Scam or fraud"), step("72", "Deceptive or unrealistic financial claims"), mode="scam")
        self.assertIn("scam", self.comment(s))
        f = ctx(step("7", "Scam or fraud"), step("71", "Impersonation"), mode="fake")
        self.assertIn("impersonat", self.comment(f))

    def test_spam_gets_reason_summary(self):
        c = ctx(step("9", "Spam"), step("92", "Promoting other content"))
        self.assertIn("spam", self.comment(c))


if __name__ == "__main__":
    unittest.main()
