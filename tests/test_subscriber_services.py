import ast
import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from bson import ObjectId
from telethon import events, functions, types

import recovery_orders
from cleanup_history import cleanup_history
from group_cleanup import GroupCleanup
from recovery_orders import PAYLOAD_PREFIX, RecoveryOrders
from service_bot_api import BotAPIError


class CleanupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = {key: Mock() for key in ("cleanup_jobs", "cleanup_groups", "cleanup_messages")}
        self.api = SimpleNamespace(call=AsyncMock())
        self.bot = SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(id=8)))
        self.cleanup = GroupCleanup(self.bot, self.db, self.api, AsyncMock(return_value=True),
                                    AsyncMock(), Mock())
        self.chat = {"id": -100123, "type": "supergroup"}
        self.event = SimpleNamespace(sender_id=4, respond=AsyncMock())
        self.rid = ObjectId()

    async def test_requires_delete_rights_for_the_requester_and_the_bot(self):
        admin = {"status": "administrator", "can_delete_messages": True}
        for members in ((admin, {"status": "member"}), ({"status": "member"}, admin)):
            self.api.call.side_effect = members
            self.assertFalse(await self.cleanup._verify(None, self.chat, self.event.sender_id))
        self.api.call.side_effect = (admin, {"status": "creator"})
        self.assertTrue(await self.cleanup._verify(None, self.chat, self.event.sender_id))
        self.assertFalse(await self.cleanup._verify(None, {"type": "channel"}, self.event.sender_id))

    async def test_unowned_confirmation_never_reaches_telegram(self):
        self.cleanup.jobs.find_one.return_value = None
        await self.cleanup._run(self.event, self.rid)
        query = self.cleanup.jobs.find_one.call_args.args[0]
        self.assertEqual(query["user_id"], self.event.sender_id)
        self.assertEqual(query["status"], "preview")
        self.api.call.assert_not_awaited()

    async def test_cleanup_only_counts_confirmed_deletions(self):
        now = datetime.now(timezone.utc)
        self.cleanup.jobs.find_one.return_value = {
            "_id": self.rid, "group_id": self.chat["id"], "cutoff": now,
            "title": "Test Group", "total": 2, "deleted": 0,
        }
        self.cleanup.jobs.update_one.return_value.modified_count = 1
        self.cleanup.messages.find.return_value.sort.return_value = [
            {"_id": index, "message_id": index, "expires_at": now + timedelta(hours=1)}
            for index in (10, 12)
        ]
        admin = {"status": "creator"}
        self.api.call.side_effect = [
            self.chat, admin, admin, admin, admin, True,
            BotAPIError(400, "Bad Request: message to delete not found"),
        ]
        await self.cleanup._run(self.event, self.rid)
        deletions = [
            call.kwargs["message_id"] for call in self.api.call.await_args_list
            if call.args[1] == "deleteMessage"
        ]
        self.assertEqual(deletions, [10, 12])
        self.cleanup.messages.delete_one.assert_called_once_with({"_id": 10})
        self.assertEqual(self.cleanup.messages.find.call_args.args[0]["seen_at"], {"$lt": now})
        self.assertEqual(self.cleanup.jobs.update_one.call_args.args[1], {"$set": {"status": "partial"}})
        self.assertIn("1 از 2", self.event.respond.await_args.args[0])


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.rid = ObjectId()
        self.payload = PAYLOAD_PREFIX + str(self.rid).encode()
        self.bot = AsyncMock()
        self.bot.send_message = AsyncMock()
        db = {key: Mock() for key in ("settings", "recovery_orders")}
        self.service = RecoveryOrders(self.bot, db, Mock(), AsyncMock(return_value=True),
                                      Mock(return_value=False), lambda: [1], AsyncMock())
        self.payment = SimpleNamespace(
            payload=self.payload, currency="XTR", total_amount=60,
            charge=SimpleNamespace(id="test_charge"),
        )

    async def test_checkout_checks_invoice_owner_amount_and_claim(self):
        self.service.orders.find_one_and_update.side_effect = [{}, None]
        for checkout_id in (10, 11):
            await self.service.precheckout(SimpleNamespace(
                payload=self.payload, currency="XTR", total_amount=60, user_id=2,
                query_id=checkout_id,
            ))
        query = self.service.orders.find_one_and_update.call_args.args[0]
        self.assertEqual((query["_id"], query["user_id"], query["terms.price"]), (self.rid, 2, 60))
        self.assertEqual(query["$or"][0]["status"], "invoice_open")
        self.assertEqual(query["$or"][1], {"status": "checkout", "checkout_id": 11})
        self.assertEqual([call.args[0].success for call in self.bot.await_args_list], [True, False])

    async def test_duplicate_success_notifies_once_and_matches_charge(self):
        self.service.orders.find_one_and_update.side_effect = [{"_id": self.rid}, None]
        self.service.orders.find_one.return_value = {"_id": self.rid}
        await self.service.payment_received(2, self.payment)
        await self.service.payment_received(2, self.payment)
        self.bot.send_message.assert_awaited_once()
        query, update = self.service.orders.find_one_and_update.call_args.args
        self.assertEqual(query, {
            "_id": self.rid, "user_id": 2, "terms.price": 60, "status": "checkout",
        })
        self.assertEqual(update["$set"]["charge_id"], "test_charge")
        self.assertEqual(update["$set"]["status"], "paid")

    async def test_buyer_cannot_read_another_order_or_use_admin_callback(self):
        event = SimpleNamespace(
            is_private=True, sender_id=20, respond=AsyncMock(), answer=AsyncMock(),
            data=f"rec:review:{self.rid}".encode(),
        )
        with self.assertRaises(events.StopPropagation):
            await self.service.callback(event)
        self.service.orders.find_one.assert_not_called()
        self.service.orders.find_one.return_value = None
        await self.service._view(event, self.rid)
        self.assertEqual(self.service.orders.find_one.call_args.args[0]["user_id"], 20)

    async def test_paid_details_can_be_submitted_after_subscription_expires(self):
        self.service.has_access.return_value = False
        self.service.ask_text.return_value = "Order details from buyer"
        self.service.orders.find_one.return_value = {"kind": "account", "user_id": 2}
        self.service.orders.update_one.return_value.modified_count = 1
        event = SimpleNamespace(sender_id=2, respond=AsyncMock())
        await self.service._details(event, self.rid)
        query, update = self.service.orders.update_one.call_args.args
        self.assertEqual(query, {"_id": self.rid, "user_id": 2, "status": "paid"})
        self.assertEqual(update["$set"]["status"], "submitted")
        self.assertEqual(self.bot.send_message.await_args.args[0], 1)

    async def test_admin_completion_includes_the_purchased_instructions(self):
        self.service.is_admin.return_value = True
        self.service.ask_text.return_value = "Individual response"
        self.service.orders.find_one.return_value = {"_id": self.rid}
        self.service.orders.find_one_and_update.return_value = {
            "_id": self.rid, "kind": "group", "user_id": 2, "admin_reply": "Individual response",
            "terms": {
                "email": "appeals@example.com", "subject": "Appeal subject",
                "body": "Appeal body", "instructions": "Send this appeal",
                "completion": "Completion note",
            },
        }
        event = SimpleNamespace(sender_id=1, respond=AsyncMock())
        await self.service._reply(event, self.rid)
        query, update = self.service.orders.find_one_and_update.call_args.args
        self.assertEqual(query, {"_id": self.rid, "status": "submitted"})
        self.assertEqual(update["$set"]["status"], "completed")
        uid, message = self.bot.send_message.await_args.args
        self.assertEqual(uid, 2)
        for text in ("appeals@example.com", "Appeal subject", "Appeal body", "Send this appeal",
                     "Completion note", "Individual response"):
            self.assertIn(text, message)

    async def test_invoice_description_fits_telegram_limit_with_emoji(self):
        event = SimpleNamespace(sender_id=2, respond=AsyncMock())
        self.service.api.call = AsyncMock()
        self.service.orders.find_one_and_update.return_value = {
            "kind": "group", "terms": {"description": "🙂" * 300, "price": 60},
        }
        await self.service._invoice(event, self.rid)
        invoice = self.service.api.call.await_args.kwargs
        self.assertEqual(invoice["currency"], "XTR")
        self.assertEqual(invoice["description"], "🙂" * 125)

    async def test_config_edits_preserve_existing_documents_and_use_a_stable_id_for_new_ones(self):
        self.service.is_admin.return_value = True
        self.service.ask_text.return_value = "۶۰"
        self.service._show_config = AsyncMock()
        event = SimpleNamespace(sender_id=1)
        for existing, expected_id in (({"_id": self.rid}, self.rid), (None, "recovery_group")):
            self.service.settings.find_one.return_value = existing
            await self.service._set_config(event, "group", "price")
            self.service.settings.update_one.assert_called_with(
                {"_id": expected_id}, {"$set": {"key": "recovery_group", "value.price": 60}}, upsert=True,
            )


    async def test_receipt_is_reviewed_before_details_are_unlocked(self):
        buyer = SimpleNamespace(sender_id=2, respond=AsyncMock())
        admin = SimpleNamespace(sender_id=1, respond=AsyncMock())
        self.service.ask_receipt = AsyncMock(return_value=77)
        self.service.orders.find_one.return_value = {"_id": self.rid}
        self.service.orders.update_one.return_value.modified_count = 1
        await self.service._receipt(buyer, self.rid)
        query, change = self.service.orders.update_one.call_args.args
        self.assertEqual(query["user_id"], 2)
        self.assertEqual(query["status"], "awaiting_receipt")
        self.assertEqual(change["$set"]["receipt_message_id"], 77)
        self.assertEqual(change["$set"]["status"], "receipt_review")
        await self.service._decide_receipt(buyer, self.rid, True)
        self.service.orders.find_one_and_update.assert_not_called()

        self.service.is_admin.return_value = True
        self.service.orders.find_one_and_update.side_effect = [{"user_id": 2}, None]
        await self.service._decide_receipt(admin, self.rid, True)
        await self.service._decide_receipt(admin, self.rid, True)
        self.assertEqual(
            self.service.orders.find_one_and_update.call_args.args[0],
            {"_id": self.rid, "status": "receipt_review", "payment_method": "receipt"},
        )
        self.assertEqual(self.bot.send_message.await_count, 2)
        self.assertEqual(self.bot.send_message.await_args.args[0], 2)


class HistoryCleanupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = client = AsyncMock()
        client.get_entity.return_value = types.Channel(
            id=42, title="Test group", photo=types.ChatPhotoEmpty(), date=datetime.now(timezone.utc),
            megagroup=True,
        )
        client.get_messages.return_value = [SimpleNamespace(id=8)]
        client.return_value = SimpleNamespace(
            participant=types.ChannelParticipantCreator(2, types.ChatAdminRights()),
        )

        async def messages(*args, **kwargs):
            yield SimpleNamespace(id=8)

        client.iter_messages = messages

    async def test_preview_and_cancel_do_not_delete_history(self):
        client = self.client
        await cleanup_history(client, "@test_group")
        await cleanup_history(client, "@test_group", execute=True, confirm=lambda prompt: "cancel")
        self.assertEqual(client.await_count, 2)
        self.assertTrue(all(isinstance(a.args[0], functions.channels.GetParticipantRequest)
                            for a in client.await_args_list))

    async def test_confirmation_sends_only_the_visible_history_boundary(self):
        await cleanup_history(self.client, "@test_group", execute=True,
                              confirm=lambda prompt: "DELETE -1000000000042 8")
        request = self.client.await_args.args[0]
        self.assertIsInstance(request, functions.channels.DeleteHistoryRequest)
        self.assertEqual(request.max_id, 8)
        self.assertTrue(request.for_everyone)


class ServiceRoutingTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(__file__).resolve().parents[1] / "main-v6.py"
        names = {
            "_route_service_form", "_standard_conversation_router", "_cancel_service_form",
            "stars_payment_received", "stars_precheckout_update",
        }
        nodes = [
            node for node in ast.parse(source.read_text(encoding="utf-8")).body
            if isinstance(node, ast.AsyncFunctionDef) and node.name in names
        ]
        for node in nodes:
            node.decorator_list = []
        cls.code = compile(ast.Module(body=nodes, type_ignores=[]), str(source), "exec")

    def setUp(self):
        self.conversation = SimpleNamespace(active=True, private_only=True, prompt_id=49, queue=asyncio.Queue(maxsize=1))
        self.recovery = SimpleNamespace(precheckout=AsyncMock(), payment_received=AsyncMock())
        self.scope = {
            "asyncio": asyncio, "events": events, "types": types,
            "PENDING_CONVERSATIONS": {2: self.conversation}, "MenuInterrupt": RuntimeError,
            "_conv_key": int, "UID": lambda event: event.sender_id,
            "_is_requested_peer_action": lambda action: False, "_is_image_receipt": lambda event: False,
            "ctx_get": AsyncMock(return_value={"mode": "add_package"}),
            "ctx_pop": AsyncMock(), "is_menu_or_command": lambda event: False,
            "_recovery_ready": True, "_recovery_orders": self.recovery,
            "recovery_orders": recovery_orders, "_stars_request": Mock(return_value={"status": "pending_stars"}),
            "bot": AsyncMock(),
            "functions": functions,
        }
        exec(self.code, self.scope)

    async def test_service_form_routes_early_without_overwriting_legacy_context(self):
        group_event = SimpleNamespace(sender_id=2, is_private=False)
        await self.scope["_standard_conversation_router"](group_event)
        self.assertTrue(self.conversation.queue.empty())
        private_event = SimpleNamespace(sender_id=2, is_private=True)
        with self.assertRaises(events.StopPropagation):
            await self.scope["_route_service_form"](private_event)
        self.assertIs(self.conversation.queue.get_nowait(), private_event)
        self.scope["ctx_pop"].assert_not_awaited()
        self.conversation.private_only = False
        await self.scope["_route_service_form"](private_event)
        self.assertTrue(self.conversation.queue.empty())

    async def test_cancel_only_matches_its_current_service_prompt(self):
        event = SimpleNamespace(sender_id=2, is_private=True, message_id=48, answer=AsyncMock())
        cancel = self.scope["_cancel_service_form"]
        with self.assertRaises(events.StopPropagation):
            await cancel(event)
        self.assertTrue(self.conversation.active)
        self.assertTrue(self.conversation.queue.empty())
        event.message_id = 49
        with self.assertRaises(events.StopPropagation):
            await cancel(event)
        self.assertFalse(self.conversation.active)
        self.assertIsInstance(self.conversation.queue.get_nowait(), RuntimeError)
        self.scope["ctx_pop"].assert_not_awaited()

    async def test_precheckout_routes_recovery_and_existing_subscriptions_separately(self):
        handler = self.scope["stars_precheckout_update"]
        update = types.UpdateBotPrecheckoutQuery(9, 2, PAYLOAD_PREFIX + b"test", "XTR", 60)
        await handler(update)
        self.recovery.precheckout.assert_awaited_once_with(update)
        self.scope["_stars_request"].assert_not_called()
        subscription = types.UpdateBotPrecheckoutQuery(10, 2, b"rpt_stars:test", "XTR", 60)
        await handler(subscription)
        self.scope["_stars_request"].assert_called_once_with(subscription.payload, 2, 60)
        self.assertTrue(self.scope["bot"].await_args.args[0].success)

    async def test_incoming_private_recovery_payment_reaches_new_handler(self):
        payment = types.MessageActionPaymentSentMe(
            "XTR", 60, PAYLOAD_PREFIX + b"test", types.PaymentCharge("charge", ""),
        )
        msg = types.MessageService(id=9, peer_id=types.PeerUser(2), from_id=types.PeerUser(2), action=payment)
        update = types.UpdateNewMessage(msg, 1, 1)
        await self.scope["stars_payment_received"](update)
        self.recovery.payment_received.assert_awaited_once_with(2, payment)
        self.scope["_stars_request"].assert_not_called()
