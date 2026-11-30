import asyncio
import json
import re
import time

import httpx
from redis.exceptions import LockError


WINDOW = 48 * 60 * 60
CONFIRMATION_TTL = 20 * 60


class TelegramCleanupError(Exception):
    pass


class GroupCleanup:
    def __init__(self, redis, token):
        self.redis = redis
        self.token = token

    @staticmethod
    def target(text):
        if re.fullmatch(r"-[0-9]{1,16}", text):
            return int(text)
        match = re.fullmatch(r"(?:https?://)?t\.me/c/([0-9]{1,12})(?:/[0-9]+){0,2}/?", text, re.I)
        if match:
            return int("-100" + match[1])
        match = re.fullmatch(
            r"(?:@|(?:https?://)?(?:t\.me|telegram\.me)/)([A-Za-z][A-Za-z0-9_]{3,31})(?:/[0-9]+){0,2}/?",
            text, re.I,
        )
        if match:
            return "@" + match[1]
        raise TelegramCleanupError("لینک عمومی، لینک یک پیام گروه یا آیدی عددی منفی گروه را بفرستید.")

    @staticmethod
    def key(chat_id):
        return f"group_cleanup:messages:{chat_id}"

    @staticmethod
    def confirmation_key(chat_id, confirmation_id):
        return f"group_cleanup:snapshot:{chat_id}:{confirmation_id}"

    async def record(self, event):
        if not event.is_group or event.chat_id is None:
            return
        key = self.key(event.chat_id)
        timestamp = event.date.timestamp()
        cutoff = time.time() - WINDOW
        if timestamp <= cutoff:
            return
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.zadd(key, {str(event.id): timestamp})
            pipe.zremrangebyscore(key, "-inf", cutoff)
            pipe.expire(key, WINDOW)
            await pipe.execute()

    async def request(self, client, method, **payload):
        try:
            response = await client.post(
                f"https://api.telegram.org/bot{self.token}/{method}", json=payload
            )
            body = response.json()
        except (httpx.HTTPError, ValueError):
            raise TelegramCleanupError("ارتباط با تلگرام برقرار نشد.") from None
        if body.get("ok"):
            return body["result"]
        if method == "deleteMessage" and body.get("error_code") == 400:
            return False
        if body.get("error_code") == 429:
            raise TelegramCleanupError("تلگرام موقتاً درخواست‌ها را محدود کرد. بعداً دوباره تلاش کنید.")
        raise TelegramCleanupError("تلگرام درخواست را رد کرد. دسترسی‌های گروه و ربات را بررسی کنید.")

    async def authorize(self, client, target, uid):
        chat = await self.request(client, "getChat", chat_id=target)
        if chat["type"] not in ("group", "supergroup"):
            raise TelegramCleanupError("پاکسازی فقط برای گروه‌ها در دسترس است.")
        chat_id = chat["id"]
        bot_id = int(self.token.partition(":")[0])
        member, bot_member = await asyncio.gather(
            self.request(client, "getChatMember", chat_id=chat_id, user_id=uid),
            self.request(client, "getChatMember", chat_id=chat_id, user_id=bot_id),
        )
        if member["status"] != "creator" and (
            member["status"] != "administrator"
            or (chat["type"] == "supergroup" and not member.get("can_delete_messages"))
        ):
            raise TelegramCleanupError("فقط ادمین‌های همان گروه با دسترسی حذف پیام می‌توانند پاکسازی کنند.")
        if bot_member["status"] != "creator" and (
            bot_member["status"] != "administrator"
            or (chat["type"] == "supergroup" and not bot_member.get("can_delete_messages"))
        ):
            raise TelegramCleanupError("ربات را با دسترسی حذف پیام به‌عنوان ادمین گروه اضافه کنید.")
        return chat

    def client(self):
        return httpx.AsyncClient(timeout=8)

    async def preview(self, target, uid, confirmation_id):
        async with self.client() as client:
            chat = await self.authorize(client, self.target(target), uid)
        now = time.time()
        chat_id = chat["id"]
        messages = await self.redis.zrangebyscore(self.key(chat_id), now - WINDOW, now)
        if messages:
            await self.redis.set(
                self.confirmation_key(chat_id, confirmation_id),
                json.dumps([int(message_id) for message_id in messages]),
                ex=CONFIRMATION_TTL,
            )
        return chat, len(messages)

    async def run(self, chat_id, uid, confirmation_id):
        key = self.key(chat_id)
        deleted = skipped = 0
        remaining = False
        try:
            async with self.redis.lock(f"group_cleanup:lock:{chat_id}", timeout=180, blocking=False):
                async with self.client() as client:
                    await self.authorize(client, chat_id, uid)
                    snapshot = await self.redis.get(self.confirmation_key(chat_id, confirmation_id))
                    if snapshot is None:
                        raise TelegramCleanupError("مهلت تأیید گذشته است. دوباره پاکسازی را انتخاب کنید.")
                    message_ids = json.loads(snapshot)
                    deadline = time.monotonic() + 120
                    for message_id in message_ids:
                        if time.monotonic() >= deadline:
                            remaining = True
                            break
                        try:
                            ok = await self.request(
                                client, "deleteMessage", chat_id=chat_id, message_id=int(message_id)
                            )
                        except TelegramCleanupError as error:
                            return deleted, skipped, str(error)
                        if ok is True:
                            deleted += 1
                        else:
                            skipped += 1
                        await self.redis.zrem(key, message_id)
        except LockError:
            raise TelegramCleanupError("پاکسازی این گروه در حال اجراست.") from None
        return deleted, skipped, "بخشی از پیام‌ها باقی ماند. برای ادامه دوباره پاکسازی را اجرا کنید." if remaining else ""
