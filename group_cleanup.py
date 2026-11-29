import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone

import httpx
from bson import ObjectId
from pymongo import ASCENDING
from pymongo.errors import DuplicateKeyError
from telethon import Button, errors, events, functions, types, utils

from service_bot_api import BotAPIError

log = logging.getLogger("bot")
GROUP_TYPES = {"group", "supergroup"}
CALLBACK_PATTERN = rb"^gclean:(?:new|run:[0-9a-f]{24}|cancel:[0-9a-f]{24})$"
REGISTER_COMMAND = re.compile(
    r"^(?:/start(?:@(\w+))?\s+cleanup|/cleanup_register(?:@(\w+))?)$", re.IGNORECASE
)


def can_delete_in_chat(member, chat_type):
    if member["status"] == "creator":
        return True
    if member["status"] != "administrator":
        return False
    return member.get("can_delete_messages", chat_type == "group") is True


class GroupCleanup:
    def __init__(self, bot, db, api, has_access, ask_text, parse_target):
        self.bot = bot
        self.api = api
        self.has_access = has_access
        self.ask_text = ask_text
        self.parse_target = parse_target
        self.groups = db["cleanup_groups"]
        self.messages = db["cleanup_messages"]
        self.jobs = db["cleanup_jobs"]
        self.registered_groups = set()

    def initialize(self):
        self.messages.create_index("expires_at", expireAfterSeconds=0)
        self.messages.create_index([("group_id", ASCENDING), ("message_id", ASCENDING)], unique=True)
        self.jobs.create_index([("user_id", ASCENDING), ("_id", ASCENDING)])
        self.jobs.create_index("confirm_until", expireAfterSeconds=0)
        self.jobs.create_index("group_id", unique=True, partialFilterExpression={"status": "running"})
        self.jobs.update_many({"status": "running"}, {"$set": {"status": "interrupted"}})
        self.registered_groups = set(self.groups.distinct("_id"))

    def _register(self, group_id):
        self.groups.update_one({"_id": group_id}, {"$setOnInsert": {"registered": True}}, upsert=True)
        self.registered_groups.add(group_id)

    async def maybe_register(self, event):
        match = REGISTER_COMMAND.fullmatch((event.raw_text or "").strip())
        if not match:
            return
        username = match.group(1) or match.group(2)
        if username and username.lower() != ((await self.bot.get_me()).username or "").lower():
            return
        uid = event.sender_id
        if uid and uid > 0 and await self.has_access(uid):
            async with httpx.AsyncClient(timeout=12) as http:
                try:
                    chat = await self.api.call(http, "getChat", chat_id=event.chat_id)
                    allowed = await self._verify(http, chat, uid)
                except (BotAPIError, errors.RPCError):
                    allowed = False
            if allowed:
                self._register(event.chat_id)
                await event.respond(
                    f"گروه ثبت شد. شناسهٔ گروه: {event.chat_id}\n"
                    "از اینجا به بعد فقط شناسه و زمان پیام‌های جدید ثبت می‌شود. "
                    "برای پاکسازی، شناسهٔ گروه را در چت خصوصی ربات بفرستید."
                )
                raise events.StopPropagation
        await event.respond("برای ثبت گروه، اشتراک فعال و مجوز حذف پیام برای خودتان و ربات لازم است.")
        raise events.StopPropagation

    async def observe(self, event):
        if event.chat_id not in self.registered_groups or not isinstance(event.message, types.Message):
            return
        sent = event.message.date
        expires = sent + timedelta(hours=48)
        now = datetime.now(timezone.utc)
        if expires <= now:
            return
        try:
            self.messages.update_one(
                {"group_id": event.chat_id, "message_id": event.id},
                {"$setOnInsert": {"seen_at": now, "expires_at": expires}},
                upsert=True,
            )
        except DuplicateKeyError:
            pass

    async def _resolve(self, http, raw):
        kind, value = self.parse_target(raw)
        if kind == "username":
            chat_id = f"@{value}"
        elif kind == "id":
            chat_id = int(value)
            if chat_id > 0:
                chat_id = -chat_id if re.fullmatch(r"100\d{10,}", value) else -int(f"100{value}")
        elif kind == "invite":
            invite = await self.bot(functions.messages.CheckChatInviteRequest(hash=value))
            if not isinstance(invite, types.ChatInviteAlready):
                raise ValueError
            chat_id = utils.get_peer_id(invite.chat)
        else:
            raise ValueError
        return await self.api.call(http, "getChat", chat_id=chat_id)

    async def _verify(self, http, chat, user_id):
        if chat["type"] not in GROUP_TYPES:
            return False
        me = await self.bot.get_me()
        for uid in (me.id, user_id):
            member = await self.api.call(http, "getChatMember", chat_id=chat["id"], user_id=uid)
            if not can_delete_in_chat(member, chat["type"]):
                return False
        return True

    async def show(self, event):
        uid = event.sender_id
        if not await self.has_access(uid):
            await event.respond("برای پاکسازی، اشتراک فعال لازم است.")
            return
        me = await self.bot.get_me()
        buttons = [[Button.inline("انتخاب گروه", b"gclean:new")]]
        if me.username:
            buttons.insert(0, [Button.url(
                "افزودن ربات به گروه", f"https://t.me/{me.username}?startgroup=cleanup&admin=delete_messages"
            )])
        results = list(self.jobs.find({
            "user_id": uid, "status": {"$in": ["completed", "partial", "interrupted"]},
        }).sort("_id", -1).limit(3))
        recent = ""
        if results:
            recent = "\n\nآخرین گزارش‌ها\n" + "\n".join(self._summary(row) for row in results)
        await event.respond(
            "ربات را به گروه اضافه کنید و به آن مجوز حذف پیام بدهید. "
            "خودتان هم باید در گروه مجوز حذف پیام داشته باشید. بعد شناسه یا لینک گروه را بفرستید.\n\n"
            "ربات فقط پیام‌هایی را می‌تواند پاک کند که بعد از ثبت گروه دیده و کمتر از ۴۸ ساعت "
            "از ارسالشان گذشته باشد.\n"
            "برای ثبت گروه و دیدن شناسهٔ آن، می‌توانید /cleanup_register را داخل همان گروه بفرستید.\n"
            "پاکسازی پیام‌های قدیمی با ابزار محلی پروژه و حساب ادمین دارای مجوز حذف انجام می‌شود."
            + recent,
            buttons=buttons, parse_mode=None, link_preview=False,
        )

    async def _select(self, event):
        raw = await self.ask_text(event, "لینک گروه یا شناسهٔ عددی آن را با علامت منفی بفرستید.", 256)
        if raw is None:
            return
        uid = event.sender_id
        if not await self.has_access(uid):
            await event.respond("برای پاکسازی، اشتراک فعال لازم است.")
            return
        async with httpx.AsyncClient(timeout=12) as http:
            try:
                chat = await self._resolve(http, raw)
                allowed = await self._verify(http, chat, uid)
            except (BotAPIError, ValueError, errors.RPCError):
                await event.respond(
                    "ربات نتوانست گروه یا دسترسی آن را بررسی کند. مطمئن شوید ربات ادمین گروه است. "
                    "اگر لینک کار نکرد، شناسهٔ عددی گروه را بفرستید."
                )
                return
        if not allowed:
            await event.respond("هم شما و هم ربات باید در این گروه مجوز حذف پیام داشته باشید.")
            return
        group_id = chat["id"]
        self._register(group_id)
        now = datetime.now(timezone.utc)
        scope = {"group_id": group_id, "seen_at": {"$lt": now}, "expires_at": {"$gt": now}}
        count = self.messages.count_documents(scope)
        if not count:
            await event.respond(
                "گروه ثبت شد. فعلاً پیامی برای پاکسازی نیست. "
                "بعد از اینکه پیام جدیدی در گروه آمد، دوباره همین گروه را انتخاب کنید."
            )
            return
        title = (chat.get("title") or str(group_id))[:120]
        rid = self.jobs.insert_one({
            "user_id": uid, "group_id": group_id, "title": title,
            "status": "preview", "cutoff": now, "confirm_until": now + timedelta(minutes=10),
            "total": count, "deleted": 0,
        }).inserted_id
        await event.respond(
            f"گروه: {title} ({group_id})\nتعداد پیام‌های این نوبت: {count}\n"
            "پیام‌ها برای همهٔ اعضا حذف می‌شوند و برنمی‌گردند. حذف را تأیید می‌کنید؟",
            buttons=[[
                Button.inline("تأیید حذف", f"gclean:run:{rid}".encode()),
                Button.inline("انصراف", f"gclean:cancel:{rid}".encode()),
            ]],
            parse_mode=None, link_preview=False,
        )

    @staticmethod
    def _summary(job):
        state = {"completed": "پاکسازی تمام شد", "partial": "پاکسازی کامل نشد", "interrupted": "پاکسازی متوقف شد"}
        return (
            f"{job['title']} ({job['group_id']}) — {state[job['status']]}\n"
            f"تعداد پیام‌های حذف‌شده: {job['deleted']} از {job['total']}\n"
            f"پیام‌هایی که حذفشان تأیید نشد: {max(0, job['total'] - job['deleted'])}"
        )

    async def _delete(self, http, group_id, message_id):
        for attempt in range(2):
            try:
                return await self.api.call(
                    http, "deleteMessage", chat_id=group_id, message_id=message_id
                ) is True
            except BotAPIError as exc:
                if exc.code == 400 and exc.description.lower() in {
                    "bad request: message to delete not found",
                    "bad request: message can't be deleted",
                    "bad request: message can't be deleted for everyone",
                }:
                    return False
                if attempt or exc.code != 429 or not 0 < exc.retry_after <= 30:
                    raise
                await asyncio.sleep(exc.retry_after)

    async def _run(self, event, rid):
        query = {"_id": rid, "user_id": event.sender_id, "status": "preview",
                 "confirm_until": {"$gt": datetime.now(timezone.utc)}}
        job = self.jobs.find_one(query)
        if not job:
            await event.respond("مهلت تأیید گذشته یا این پاکسازی قبلاً شروع شده است.")
            return
        group_id = job["group_id"]
        async with httpx.AsyncClient(timeout=12) as http:
            try:
                chat = await self.api.call(http, "getChat", chat_id=group_id)
                allowed = await self._verify(http, chat, event.sender_id)
            except (BotAPIError, errors.RPCError):
                allowed = False
            if not allowed:
                await event.respond("دسترسی حذف تأیید نشد. مجوز خودتان و ربات را بررسی کنید.")
                return
            query["confirm_until"]["$gt"] = datetime.now(timezone.utc)
            try:
                claimed = self.jobs.update_one(
                    query, {"$set": {"status": "running"}, "$unset": {"confirm_until": ""}},
                )
                if not claimed.modified_count:
                    await event.respond("این درخواست دیگر فعال نیست. دوباره گروه را انتخاب کنید.")
                    return
            except DuplicateKeyError:
                await event.respond("پاکسازی دیگری در این گروه در جریان است.")
                return
            running = {"_id": rid, "status": "running"}
            state = "interrupted"
            try:
                await event.respond("پاکسازی شروع شد. نتیجه را همین‌جا می‌فرستم.")
                scope = {"group_id": group_id, "seen_at": {"$lt": job["cutoff"]},
                         "expires_at": {"$gt": datetime.now(timezone.utc)}}
                for index, row in enumerate(self.messages.find(scope).sort("message_id", ASCENDING)):
                    if index % 25 == 0 and (
                        not await self.has_access(event.sender_id)
                        or not await self._verify(http, chat, event.sender_id)
                    ):
                        break
                    if row["expires_at"].replace(tzinfo=timezone.utc) <= datetime.now(timezone.utc):
                        continue
                    deleted = await self._delete(http, group_id, row["message_id"])
                    if deleted:
                        job["deleted"] += 1
                        self.jobs.update_one(running, {"$inc": {"deleted": 1}})
                        self.messages.delete_one({"_id": row["_id"]})
                state = "completed" if job["total"] == job["deleted"] else "partial"
            except (BotAPIError, errors.RPCError) as exc:
                log.warning("Cleanup interrupted for group %s (%s)", group_id, type(exc).__name__)
                state = "partial"
            finally:
                self.jobs.update_one(running, {"$set": {"status": state}})
            job["status"] = state
            await event.respond(self._summary(job), parse_mode=None, link_preview=False)

    async def callback(self, event):
        if not event.is_private:
            raise events.StopPropagation
        uid = event.sender_id
        if not await self.has_access(uid):
            await event.answer("برای پاکسازی، اشتراک فعال لازم است.", alert=True)
            raise events.StopPropagation
        await event.answer()
        _, action, *args = event.data.decode().split(":")
        if action == "new":
            await self._select(event)
        elif action == "run":
            await self._run(event, ObjectId(args[0]))
        else:
            cancelled = self.jobs.update_one(
                {"_id": ObjectId(args[0]), "user_id": uid, "status": "preview"},
                {"$set": {"status": "cancelled"}},
            ).modified_count
            await event.respond("پاکسازی لغو شد." if cancelled else "این درخواست دیگر قابل لغو نیست.")
        raise events.StopPropagation
