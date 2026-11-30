import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from bson import ObjectId
from telethon import events

from group_cleanup import GroupCleanup, TelegramCleanupError
from service_orders import DETAILS_PROMPT, ORDER_REGISTERED, SERVICES, ServiceOrders


def callback_data(button):
    return getattr(button, "type", button).data


class ServiceOrderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = Mock()
        self.service = ServiceOrders(
            self.bot, {"support_service_orders": Mock(), "support_service_settings": Mock()},
            Mock(), admins={1}, has_access=AsyncMock(return_value=True),
            ensure_join=AsyncMock(return_value=True), bank_info=Mock(),
            ctx_get=AsyncMock(), ctx_set=AsyncMock(), ctx_pop=AsyncMock(),
            interrupt_conversation=AsyncMock(),
            is_menu_or_command=Mock(return_value=False), logger=Mock(),
        )
        self.service.reply = AsyncMock()
        self.service.notify = AsyncMock()
        self.service.alert_admins = AsyncMock()
        self.order = {"_id": ObjectId(), "uid": 2, "service": "freeze", "status": "receipt", "price": 100}
        self.event = SimpleNamespace(id=42, raw_text="", photo=object())

    async def test_receipt_approval_details_and_result(self):
        self.service.order = AsyncMock(return_value=self.order)
        self.service.advance = AsyncMock(return_value=True)
        state = {"step": "receipt", "order_id": str(self.order["_id"])}
        await self.service.process_order_message(self.event, 2, state)
        self.service.advance.assert_awaited_once_with(self.order, "receipt", "review", receipt_id=42)

        self.order["status"] = "review"
        await self.service.review(self.event, 1, self.order, True)
        self.service.advance.assert_awaited_with(self.order, "review", "details", reviewed_by=1)
        uid, message, buttons = self.service.notify.await_args.args
        self.assertEqual(uid, 2)
        self.assertTrue(message.startswith(ORDER_REGISTERED))
        data = callback_data(buttons[0][0])
        self.assertEqual(data, f"sv:order:{self.order['_id']}".encode())

        self.order["status"] = "details"
        callback = SimpleNamespace(is_private=True, sender_id=2, data=data, answer=AsyncMock())
        with self.assertRaises(events.StopPropagation):
            await self.service.on_callback(callback)
        self.assertIn(DETAILS_PROMPT, self.service.reply.await_args.args[1])
        self.service.interrupt_conversation.assert_awaited_once_with(2)
        self.service.ctx_set.assert_awaited_once_with(
            2, {"mode": "support_services", "step": "details", "order_id": str(self.order["_id"])}
        )
        state["step"] = "details"
        self.event.raw_text = "حساب محدود شده است"
        await self.service.process_order_message(self.event, 2, state)
        self.service.advance.assert_awaited_with(self.order, "details", "processing", details=self.event.raw_text)

        self.order["status"] = "processing"
        state["step"] = "finish"
        self.event.raw_text = "درخواست بررسی شد."
        await self.service.process_order_message(self.event, 1, state)
        self.service.advance.assert_awaited_with(self.order, "processing", "done", result=self.event.raw_text)
        self.assertIn(self.event.raw_text, self.service.notify.await_args.args[1])

    async def test_service_prices_and_checkout_are_independent(self):
        settings = {
            "filter": {"price": 1200, "description": "Group support", "email": "group@example.com"},
            "freeze": {"price": 2400, "description": "Account support", "email": "account@example.com"},
        }
        self.service.settings.find_one.side_effect = lambda query: settings[query["_id"]]
        self.service.bank_info.return_value = {"card_number": "local-test-card", "card_holder": "Test"}
        for service, price, description in (("filter", "1,200", "Group support"), ("freeze", "2,400", "Account support")):
            await self.service.show_service(self.event, service)
            _, text, buttons = self.service.reply.await_args.args
            self.assertIn(SERVICES[service], text)
            self.assertIn(price, text)
            self.assertIn(description, text)
            data = callback_data(buttons[0][0])
            self.assertTrue(data.startswith(f"sv:buy:{service}:".encode()))
        event = SimpleNamespace(is_private=True, sender_id=2, data=data, answer=AsyncMock())
        quote_id = ObjectId(event.data.decode().rsplit(":", 1)[1])
        self.service.orders.find_one.side_effect = [
            None, {"_id": quote_id, "uid": 2, "service": "freeze", "status": "receipt", "price": 2400,
                   "card_number": "local-test-card", "card_holder": "Test"},
        ]
        with self.assertRaises(events.StopPropagation):
            await self.service.on_callback(event)
        query, update = self.service.orders.update_one.call_args.args
        self.assertEqual(query, {"_id": quote_id})
        self.assertEqual(update["$setOnInsert"]["instructions"], {"email": "account@example.com"})
        self.assertEqual(self.service.ctx_set.await_args.args[1]["step"], "receipt")

    async def test_image_uploaded_as_document_counts_as_a_receipt(self):
        self.service.order = AsyncMock(return_value=self.order)
        self.service.advance = AsyncMock(return_value=True)
        self.event.photo = None
        self.event.document = SimpleNamespace(mime_type="image/png")
        await self.service.process_order_message(
            self.event, 2, {"step": "receipt", "order_id": str(self.order["_id"])}
        )
        self.service.advance.assert_awaited_once_with(self.order, "receipt", "review", receipt_id=42)

    async def test_admin_can_approve_only_after_receipt_is_shown(self):
        order = {**self.order, "status": "review", "receipt_id": 42}
        event = SimpleNamespace(chat_id=1)
        self.bot.forward_messages = AsyncMock(side_effect=[None, object()])
        order_id = order["_id"]
        for actions in (["reject"], ["approve", "reject"]):
            await self.service.show_order(event, 1, order, True)
            buttons = self.service.reply.await_args.args[2][0]
            self.assertEqual(
                [callback_data(button) for button in buttons],
                [f"sv:{action}:{order_id}".encode() for action in actions],
            )

    async def test_other_users_cannot_view_receipt_or_approve(self):
        self.service.order = AsyncMock(return_value=None)
        event = SimpleNamespace(
            is_private=True, sender_id=3, data=f"sv:order:{self.order['_id']}".encode(), answer=AsyncMock(),
        )
        with self.assertRaises(events.StopPropagation):
            await self.service.on_callback(event)
        self.service.order.assert_awaited_once_with(str(self.order["_id"]), 3)
        self.service.order.reset_mock()
        event.data = f"sv:approve:{self.order['_id']}".encode()
        with self.assertRaises(events.StopPropagation):
            await self.service.on_callback(event)
        self.service.order.assert_not_awaited()

    async def test_review_race_does_not_notify_twice(self):
        self.service.advance = AsyncMock(return_value=False)
        await self.service.review(self.event, 1, self.order, True)
        self.service.notify.assert_not_awaited()


class GroupCleanupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.redis = Mock()
        self.cleanup = GroupCleanup(self.redis, "10:example")
        self.cleanup.client = Mock()
        self.cleanup.client.return_value.__aenter__ = AsyncMock()
        self.cleanup.client.return_value.__aexit__ = AsyncMock(return_value=False)

    async def test_requester_must_have_delete_permission(self):
        self.cleanup.request = AsyncMock(side_effect=[
            {"id": -10012, "type": "supergroup"},
            {"status": "administrator", "can_delete_messages": False},
            {"status": "administrator", "can_delete_messages": True},
        ])
        with self.assertRaises(TelegramCleanupError):
            await self.cleanup.authorize(Mock(), -10012, 3)

    async def test_run_counts_only_confirmed_deletions(self):
        self.redis.get = AsyncMock(return_value="[11, 12, 13]")
        self.redis.zrem = AsyncMock()
        lock = self.redis.lock.return_value
        lock.__aenter__ = AsyncMock()
        lock.__aexit__ = AsyncMock(return_value=False)
        self.cleanup.authorize = AsyncMock()
        self.cleanup.request = AsyncMock(side_effect=[True, False, TelegramCleanupError("rate limited")])
        self.assertEqual(await self.cleanup.run(-10012, 3, "confirm"), (1, 1, "rate limited"))
        self.cleanup.authorize.assert_awaited_once()
        self.assertEqual([call.args[1] for call in self.redis.zrem.await_args_list], [11, 12])

    async def test_preview_freezes_the_message_set_until_confirmation(self):
        self.redis.zrangebyscore = AsyncMock(return_value=["11", "12"])
        self.redis.set = AsyncMock()
        self.redis.get = AsyncMock()
        self.redis.zrem = AsyncMock()
        lock = self.redis.lock.return_value
        lock.__aenter__ = AsyncMock()
        lock.__aexit__ = AsyncMock(return_value=False)
        chat = {"id": -10012, "type": "supergroup"}
        self.cleanup.authorize = AsyncMock(return_value=chat)
        self.cleanup.request = AsyncMock(return_value=True)
        self.assertEqual(await self.cleanup.preview("-10012", 3, "confirm"), (chat, 2))
        key, snapshot = self.redis.set.await_args.args
        self.assertEqual(json.loads(snapshot), [11, 12])
        self.redis.get.return_value = snapshot
        self.redis.zrangebyscore.return_value = ["11", "12", "13"]
        self.assertEqual(await self.cleanup.run(-10012, 3, "confirm"), (2, 0, ""))
        self.redis.get.assert_awaited_once_with(key)
        self.assertEqual([call.kwargs["message_id"] for call in self.cleanup.request.await_args_list], [11, 12])

    def test_supported_group_links(self):
        self.assertEqual(self.cleanup.target("https://t.me/examplegroup"), "@examplegroup")
        self.assertEqual(self.cleanup.target("https://t.me/c/12345/100"), -10012345)
        self.assertEqual(self.cleanup.target("https://t.me/c/12345/10/100"), -10012345)
        self.assertEqual(self.cleanup.target("-12345"), -12345)
        with self.assertRaises(TelegramCleanupError):
            self.cleanup.target("https://example.com/examplegroup")
