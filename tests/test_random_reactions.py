"""Offline tests for the bot's random reactions; no Telegram token/network needed."""
import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace
import unittest

import httpx

from random_reactions import RandomReactionService, should_react_to_user_message


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def post(self, url, json):
        self.calls.append((url, json))
        return self.responses.pop(0)


def response(code=200, **kwargs):
    return httpx.Response(code, json=kwargs)


class EventChecks(unittest.TestCase):
    def event(self, **overrides):
        defaults = dict(
            is_private=True, is_group=False, out=False, sender_id=42,
            chat_id=42, id=89, sender=SimpleNamespace(bot=False),
            message=SimpleNamespace(action=None, media='photo'),
        )
        defaults.update(overrides)
        return SimpleNamespace(**defaults)

    def test_reacts_to_private_media_and_commands(self):
        self.assertTrue(should_react_to_user_message(self.event()))
        self.assertTrue(should_react_to_user_message(self.event(message=SimpleNamespace(action=None, text='/start'))))

    def test_reacts_to_group_user_message(self):
        self.assertTrue(should_react_to_user_message(self.event(is_private=False, is_group=True, chat_id=-100123)))

    def test_does_not_react_to_service_outgoing_channels_and_bots(self):
        variations = (
            dict(message=SimpleNamespace(action='new_member')),
            dict(out=True),
            dict(is_private=False, is_group=False),
            dict(sender=SimpleNamespace(bot=True)),
            dict(sender_id=-100),
            dict(sender_id=None),
            dict(id=0),
        )
        for change in variations:
            with self.subTest(change=change):
                self.assertFalse(should_react_to_user_message(self.event(**change)))


class SendTests(unittest.IsolatedAsyncioTestCase):
    def service(self, **kwargs):
        return RandomReactionService("test-only-token", reactions=("🎉",), **kwargs)

    async def test_official_bot_api_payload_and_success(self):
        service = self.service()
        client = FakeClient([response(200, ok=True, result=True)])
        self.assertTrue(await service._send_one(client, 123, 42, "🎉"))
        self.assertEqual(client.calls[0][1], {
            'chat_id': 123, 'message_id': 42,
            'reaction': [{'type': 'emoji', 'emoji': '🎉'}],
            'is_big': False,
        })
        self.assertTrue(client.calls[0][0].endswith('/setMessageReaction'))

    async def test_duplicate_message_only_queued_once(self):
        service = self.service()
        self.assertTrue(service.submit(123, 42))
        self.assertFalse(service.submit(123, 42))
        self.assertTrue(service.submit(123, 43))
        self.assertEqual(service._queue.qsize(), 2)

    async def test_full_queue_does_not_block_bot(self):
        service = self.service(max_pending=1)
        self.assertTrue(service.submit(123, 42))
        self.assertFalse(service.submit(123, 43))
        self.assertEqual(service._queue.qsize(), 1)

    async def test_invalid_reaction_falls_back_to_thumb(self):
        service = self.service()
        client = FakeClient([
            response(400, ok=False, error_code=400, description='Bad Request: REACTION_INVALID'),
            response(200, ok=True, result=True),
        ])
        self.assertTrue(await service._send_one(client, 123, 45, '🎉'))
        self.assertEqual(client.calls[1][1]['reaction'][0]['emoji'], '👍')

    async def test_unrelated_api_error_does_not_fallback(self):
        service = self.service()
        client = FakeClient([response(403, ok=False, error_code=403, description='Forbidden: bot was blocked')])
        self.assertFalse(await service._send_one(client, 123, 42, '🎉'))
        self.assertEqual(len(client.calls), 1)

    async def test_short_rate_limit_retries(self):
        service = self.service()
        client = FakeClient([
            response(429, ok=False, error_code=429, description='Too Many Requests', parameters={'retry_after': 1}),
            response(200, ok=True, result=True),
        ])
        self.assertTrue(await service._send_one(client, 123, 45, '🎉'))
        self.assertEqual(len(client.calls), 2)

    async def test_worker_processes_background_queue(self):
        service = self.service()
        client = FakeClient([response(200, ok=True, result=True)])
        self.assertTrue(service.submit(123, 42))
        task = asyncio.create_task(service._worker(client))
        try:
            await asyncio.wait_for(service._queue.join(), timeout=1)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(len(client.calls), 1)


class IntegrationChecks(unittest.TestCase):
    def test_main_has_incoming_handler_and_starts_worker(self):
        source = (Path(__file__).resolve().parents[1] / 'main-v6.py').read_text('utf-8')
        tree = ast.parse(source)
        fn = next(node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == '_react_to_incoming_user_message')
        self.assertTrue(any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                            and n.func.attr == 'NewMessage' for d in fn.decorator_list
                            for n in ast.walk(d)))
        self.assertIn('bg_tasks.append(loop.create_task(_AUTO_REACTIONS.run()))', source)
        self.assertIn('should_react_to_user_message(event)', source)


if __name__ == '__main__':
    unittest.main()
