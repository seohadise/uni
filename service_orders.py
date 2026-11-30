import asyncio
import re
from datetime import datetime, timezone

from bson import ObjectId
from telethon import Button, events
from telethon.errors import RPCError

from group_cleanup import TelegramCleanupError


SERVICES = {"filter": "خرید رفع فیلتر گروه", "freeze": "خرید رفع فریز اکانت"}
CLEANUP = "پاکسازی گروه"
MY_ORDERS = "سفارش‌های من"
ENTRY_LABELS = {CLEANUP, MY_ORDERS, *SERVICES.values()}
FIELDS = {
    "price": "قیمت به تومان",
    "description": "توضیحات خدمت",
    "email": "آدرس ایمیل",
    "subject": "موضوع ایمیل",
    "body": "متن ایمیل",
    "guide": "راهنمای ارسال ایمیل",
    "finish": "پیام پایان سفارش",
}
STATUS = {
    "receipt": "در انتظار رسید",
    "review": "در انتظار بررسی رسید",
    "details": "در انتظار توضیح مشکل",
    "processing": "در دست بررسی",
    "rejected": "رسید رد شد",
    "done": "تکمیل‌شده",
}
ORDER_REGISTERED = "سفارش شما ثبت شد، لطفا صبور باشید"
DETAILS_PROMPT = "توضیح مشکل را بفرستید. شماره تلفن، کد ورود و رمز دومرحله‌ای را در ربات وارد نکنید."


def user_buttons(cleanup=False):
    rows = [[Button.text(label, resize=True) for label in SERVICES.values()]]
    row = [Button.text(MY_ORDERS, resize=True)]
    if cleanup:
        row.append(Button.text(CLEANUP, resize=True))
    return rows + [row]


def inline(label, action):
    return Button.inline(label, f"sv:{action}".encode())


def now():
    return datetime.now(timezone.utc)


class ServiceOrders:
    def __init__(
        self, bot, db, cleanup, *, admins, has_access, ensure_join, bank_info,
        ctx_get, ctx_set, ctx_pop, interrupt_conversation, is_menu_or_command, logger,
    ):
        self.bot = bot
        self.orders = db["support_service_orders"]
        self.settings = db["support_service_settings"]
        self.cleanup = cleanup
        self.admins = admins
        self.has_access = has_access
        self.ensure_join = ensure_join
        self.bank_info = bank_info
        self.ctx_get = ctx_get
        self.ctx_set = ctx_set
        self.ctx_pop = ctx_pop
        self.interrupt_conversation = interrupt_conversation
        self.is_menu_or_command = is_menu_or_command
        self.logger = logger
        bot.add_event_handler(self.on_message, events.NewMessage(incoming=True))
        bot.add_event_handler(self.on_callback, events.CallbackQuery(pattern=rb"^sv:"))

    async def set_step(self, uid, step, **values):
        await self.interrupt_conversation(uid)
        await self.ctx_set(uid, {"mode": "support_services", "step": step, **values})

    async def reply(self, event, text, buttons=None):
        return await event.respond(text, buttons=buttons, parse_mode=None)

    async def notify(self, uid, text, buttons=None):
        try:
            await self.bot.send_message(uid, text, buttons=buttons, parse_mode=None)
        except (RPCError, OSError, ValueError) as error:
            self.logger.warning("Service order notification failed uid=%s error=%s", uid, type(error).__name__)

    async def config(self, service):
        return await asyncio.to_thread(self.settings.find_one, {"_id": service}) or {}

    async def order(self, order_id, uid=None):
        if not ObjectId.is_valid(order_id):
            return None
        query = {"_id": ObjectId(order_id)}
        if uid is not None:
            query["uid"] = uid
        return await asyncio.to_thread(self.orders.find_one, query)

    async def advance(self, order, old_status, new_status, **values):
        result = await asyncio.to_thread(
            self.orders.update_one,
            {"_id": order["_id"], "status": old_status},
            {"$set": {"status": new_status, "updated": now(), **values}},
        )
        return bool(result.modified_count)

    async def list_orders(self, event, uid, admin=False, page=0):
        query = {"status": {"$in": ["review", "processing"]}} if admin else {"uid": uid}

        def fetch():
            return list(self.orders.find(query).sort([("updated", -1), ("_id", -1)]).skip(page * 10).limit(11))

        orders = await asyncio.to_thread(fetch)
        action = "adminorder" if admin else "order"
        rows = [
            [inline(f"{SERVICES[o['service']]} · {STATUS[o['status']]}", f"{action}:{o['_id']}")]
            for o in orders[:10]
        ]
        navigation = []
        list_action = "queue" if admin else "mine"
        if page:
            navigation.append(inline("قبلی", f"{list_action}:{page - 1}"))
        if len(orders) > 10:
            navigation.append(inline("بعدی", f"{list_action}:{page + 1}"))
        if navigation:
            rows.append(navigation)
        await self.reply(event, "سفارش‌ها" if rows else "سفارشی در این صفحه وجود ندارد.", rows or None)

    async def show_service(self, event, service):
        cfg = await self.config(service)
        bank = await asyncio.to_thread(self.bank_info)
        price = cfg.get("price")
        if not price or not bank.get("card_number"):
            return await self.reply(event, "فروش این خدمت هنوز فعال نشده است.")
        await self.reply(
            event,
            f"{SERVICES[service]}\n{cfg.get('description', '')}\nمبلغ: {price:,} تومان",
            [[inline("ثبت سفارش و پرداخت", f"buy:{service}:{price}:{ObjectId()}")]],
        )

    async def buy(self, event, uid, service, quoted_price, quote_id):
        if not await self.ensure_join(event, uid):
            return
        order_id = ObjectId(quote_id)
        existing = await self.order(quote_id, uid)
        if existing:
            return await self.show_order(event, uid, existing, False)
        if (now() - order_id.generation_time).total_seconds() > 900:
            return await self.reply(event, "مهلت این قیمت تمام شده است. دوباره خدمت را انتخاب کنید.")
        cfg = await self.config(service)
        bank = await asyncio.to_thread(self.bank_info)
        price = cfg.get("price")
        if not price or str(price) != quoted_price or not bank.get("card_number"):
            return await self.reply(event, "اطلاعات پرداخت تغییر کرده است. دوباره خدمت را انتخاب کنید.")
        order = {
            "uid": uid, "service": service, "status": "receipt", "price": price,
            "card_number": bank["card_number"], "card_holder": bank.get("card_holder", ""),
            "instructions": {key: cfg[key] for key in ("email", "subject", "body", "guide", "finish") if cfg.get(key)},
            "updated": now(),
        }
        await asyncio.to_thread(
            self.orders.update_one, {"_id": order_id}, {"$setOnInsert": order}, upsert=True,
        )
        saved = await self.order(quote_id, uid)
        if saved:
            await self.show_order(event, uid, saved, False)

    async def show_order(self, event, uid, order, admin):
        order_id = order["_id"]
        status = order["status"]
        text = f"سفارش {order_id}\n{SERVICES[order['service']]} · {STATUS[status]}\nمبلغ: {order['price']:,} تومان"
        buttons = None
        if admin:
            text += f"\nآیدی کاربر: {order['uid']}"
            if status == "review":
                reject = inline("رد رسید", f"reject:{order_id}")
                try:
                    forwarded = await self.bot.forward_messages(
                        event.chat_id, order["receipt_id"], from_peer=order["uid"]
                    )
                except (RPCError, OSError, ValueError):
                    forwarded = None
                if not forwarded:
                    text += "\nدریافت عکس رسید ممکن نشد. دوباره سفارش را باز کنید یا رسید را رد کنید."
                    buttons = [[reject]]
                else:
                    buttons = [[inline("تأیید رسید", f"approve:{order_id}"), reject]]
            elif status == "processing":
                text += "\n\n" + order["details"]
                buttons = [[inline("ارسال پاسخ و نتیجه", f"finish:{order_id}")]]
        elif status in ("receipt", "details"):
            await self.set_step(uid, status, order_id=str(order_id))
            if status == "receipt":
                text += (
                    f"\nشماره کارت: {order['card_number']}\nبه نام: {order['card_holder']}"
                    "\nپس از پرداخت عکس رسید را بفرستید."
                )
                buttons = [[inline("ادامهٔ ارسال رسید", f"order:{order_id}")]]
            else:
                text += "\n\n" + DETAILS_PROMPT
        elif status == "done":
            text += "\n\n" + self.result_text(order)
        await self.reply(event, text, buttons)

    @staticmethod
    def result_text(order):
        fields = order.get("instructions", {})
        parts = [f"نتیجه سفارش: {order['result']}"]
        for key in ("email", "subject", "body", "guide"):
            if fields.get(key):
                parts.append(f"{FIELDS[key]}: {fields[key]}")
        parts.append(fields.get("finish") or "سفارش شما به پایان رسید.")
        return "\n\n".join(parts)

    async def alert_admins(self, order, message):
        order_id = order["_id"]
        buttons = [[inline("مشاهده سفارش", f"adminorder:{order_id}")]]
        await asyncio.gather(*(self.notify(uid, message, buttons) for uid in tuple(self.admins)))

    async def process_order_message(self, event, uid, state):
        step = state["step"]
        admin = step == "finish"
        if admin and uid not in self.admins:
            return
        order = await self.order(state["order_id"], None if admin else uid)
        expected = "processing" if admin else step
        if not order or order["status"] != expected:
            await self.ctx_pop(uid)
            return await self.reply(event, "وضعیت سفارش تغییر کرده است. سفارش‌ها را دوباره باز کنید.")
        text = (event.raw_text or "").strip()
        if step == "receipt":
            mime = getattr(getattr(event, "document", None), "mime_type", "") or ""
            if not event.photo and not mime.lower().startswith("image/"):
                return await self.reply(event, "رسید را به صورت عکس بفرستید.")
            new_status, values = "review", {"receipt_id": event.id}
        else:
            if not text or len(text) > 700:
                return await self.reply(event, "متنی بین ۱ تا ۷۰۰ نویسه بفرستید.")
            new_status, values = ("done", {"result": text}) if admin else ("processing", {"details": text})
        if not await self.advance(order, expected, new_status, **values):
            return await self.reply(event, "وضعیت سفارش تغییر کرده است.")
        await self.ctx_pop(uid)
        if admin:
            await self.notify(order["uid"], self.result_text({**order, **values}))
            return await self.reply(event, "نتیجه ثبت شد و در «سفارش‌های من» در دسترس کاربر است.")
        await self.reply(event, "عکس رسید ثبت شد و منتظر بررسی ادمین است." if step == "receipt" else "توضیح مشکل ثبت شد.")
        await self.alert_admins(order, "رسید جدید برای بررسی" if step == "receipt" else "توضیح جدید برای سفارش")

    async def on_message(self, event):
        if not event.is_private:
            if event.is_group:
                await self.cleanup.record(event)
            return
        uid = event.sender_id
        text = (event.raw_text or "").strip()
        if text in ENTRY_LABELS:
            if text in SERVICES.values() and not await self.ensure_join(event, uid):
                raise events.StopPropagation
            await self.ctx_pop(uid)
            if text == CLEANUP:
                if await self.has_access(uid):
                    await self.set_step(uid, "group")
                    await self.reply(event, "ربات را ادمین گروه کنید و لینک عمومی، لینک یک پیام گروه یا آیدی عددی گروه را بفرستید.")
                else:
                    await self.reply(event, "پاکسازی برای ادمین ربات و مشترک فعال در دسترس است.")
            elif text == MY_ORDERS:
                await self.list_orders(event, uid)
            else:
                service = next(key for key, label in SERVICES.items() if label == text)
                await self.show_service(event, service)
            raise events.StopPropagation

        state = await self.ctx_get(uid)
        if not state or state.get("mode") != "support_services":
            return
        if self.is_menu_or_command(event):
            await self.ctx_pop(uid)
            if text == "/cancel":
                await self.reply(event, "مرحله لغو شد.")
                raise events.StopPropagation
            return
        step = state["step"]
        if step == "setting":
            await self.save_setting(event, uid, state, text)
        elif step == "group":
            await self.preview_cleanup(event, uid, text)
        elif step == "confirm":
            await self.reply(event, "برای ادامه دکمهٔ تأیید یا انصراف را بزنید.")
        else:
            await self.process_order_message(event, uid, state)
        raise events.StopPropagation

    async def preview_cleanup(self, event, uid, text):
        if not await self.has_access(uid):
            return await self.ctx_pop(uid)
        confirm_id = str(ObjectId())
        try:
            chat, count = await self.cleanup.preview(text, uid, confirm_id)
        except TelegramCleanupError as error:
            return await self.reply(event, str(error))
        if not count:
            return await self.reply(event, "پیام ثبت‌شده‌ای در بازهٔ ۴۸ ساعت اخیر برای این گروه وجود ندارد.")
        await self.set_step(uid, "confirm", chat_id=chat["id"], confirm_id=confirm_id)
        await self.reply(
            event,
            f"گروه: {chat['title']} ({chat['id']})\nپیام‌های ثبت‌شدهٔ اخیر: {count}\n"
            "حذف بازگشت‌پذیر نیست. تعداد حذف موفق پس از اجرای درخواست اعلام می‌شود.",
            [[inline("تأیید حذف", f"clean:{confirm_id}"), inline("انصراف", f"cancel:{confirm_id}")]],
        )

    async def confirm_cleanup(self, event, uid, action, confirm_id):
        state = await self.ctx_get(uid)
        if not state or state.get("mode") != "support_services" or state.get("confirm_id") != confirm_id:
            return await self.reply(event, "این تأیید منقضی شده است. دوباره پاکسازی را انتخاب کنید.")
        if not await self.cleanup.redis.set(f"group_cleanup:confirm:{confirm_id}", "1", nx=True, ex=3600):
            return
        await self.ctx_pop(uid)
        if action == "cancel":
            return await self.reply(event, "پاکسازی لغو شد.")
        if not await self.has_access(uid):
            return await self.reply(event, "دسترسی پاکسازی دیگر فعال نیست.")
        try:
            deleted, skipped, note = await self.cleanup.run(state["chat_id"], uid, confirm_id)
        except TelegramCleanupError as error:
            return await self.reply(event, str(error))
        await self.reply(event, f"تعداد حذف‌شده: {deleted}\nتلاش‌های ناموفق: {skipped}" + (f"\n{note}" if note else ""))

    async def save_setting(self, event, uid, state, text):
        if uid not in self.admins:
            return
        field = state["field"]
        value = text
        if field == "price":
            if not re.fullmatch(r"[0-9۰-۹٠-٩]{1,10}", text):
                return await self.reply(event, "قیمت را به تومان و فقط با رقم وارد کنید. صفر یعنی غیرفعال.")
            value = int(text)
        elif field == "email" and text != "-" and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", text):
            return await self.reply(event, "آدرس ایمیل معتبر وارد کنید یا برای پاک کردن مقدار، یک خط تیره بفرستید.")
        elif not text or len(text) > 600:
            return await self.reply(event, "متنی بین ۱ تا ۶۰۰ نویسه وارد کنید.")
        update = {"$unset": {field: ""}} if text == "-" else {"$set": {field: value}}
        await asyncio.to_thread(self.settings.update_one, {"_id": state["service"]}, update, upsert=True)
        await self.ctx_pop(uid)
        await self.reply(event, "تنظیم ذخیره شد.", [[inline("تنظیمات خدمت", f"config:{state['service']}")]])

    async def on_callback(self, event):
        if not event.is_private:
            return
        uid = event.sender_id
        action, *args = event.data.decode().split(":")[1:]
        admin_actions = {"admin", "config", "setting", "queue", "adminorder", "approve", "reject", "finish"}
        if action in admin_actions and uid not in self.admins:
            await event.answer("دسترسی ادمین لازم است.", alert=True)
            raise events.StopPropagation
        await event.answer()
        if action == "admin" and not args:
            buttons = [[inline(label, f"config:{key}")] for key, label in SERVICES.items()]
            buttons.append([inline("صف سفارش‌ها", "queue:0")])
            await self.reply(event, "مدیریت خدمات", buttons)
        elif action == "config" and len(args) == 1 and args[0] in SERVICES:
            service = args[0]
            cfg = await self.config(service)
            buttons = [[inline(label, f"setting:{service}:{field}")] for field, label in FIELDS.items()]
            summary = "\n".join(f"{label}: {str(cfg.get(field, 'تنظیم نشده'))[:90]}" for field, label in FIELDS.items())
            await self.reply(event, f"{SERVICES[service]}\n\n{summary}", buttons)
        elif action == "setting" and len(args) == 2 and args[0] in SERVICES and args[1] in FIELDS:
            service, field = args
            await self.set_step(uid, "setting", service=service, field=field)
            await self.reply(event, f"مقدار جدید «{FIELDS[field]}» را بفرستید. برای لغو /cancel را بزنید.")
        elif action == "buy" and len(args) == 3 and args[0] in SERVICES and ObjectId.is_valid(args[2]):
            await self.buy(event, uid, *args)
        elif action in ("mine", "queue") and len(args) == 1 and re.fullmatch(r"[0-9]{1,5}", args[0]):
            await self.list_orders(event, uid, action == "queue", int(args[0]))
        elif action in ("clean", "cancel") and len(args) == 1:
            await self.confirm_cleanup(event, uid, action, args[0])
        elif action in ("order", "adminorder", "approve", "reject", "finish") and len(args) == 1:
            order = await self.order(args[0], uid if action == "order" else None)
            if order is None:
                await self.reply(event, "سفارش پیدا نشد.")
            elif action in ("order", "adminorder"):
                await self.show_order(event, uid, order, action == "adminorder")
            elif action == "finish" and order["status"] == "processing":
                await self.set_step(uid, "finish", order_id=args[0])
                await self.reply(event, "پاسخ نهایی را بفرستید. برای لغو /cancel را بزنید.")
            elif action in ("approve", "reject"):
                await self.review(event, uid, order, action == "approve")
        raise events.StopPropagation

    async def review(self, event, uid, order, approved):
        status = "details" if approved else "rejected"
        if not await self.advance(order, "review", status, reviewed_by=uid):
            return await self.reply(event, "این رسید قبلاً بررسی شده است.")
        button = [[inline("ارسال توضیح مشکل" if approved else "مشاهده سفارش", f"order:{order['_id']}")]]
        message = f"{ORDER_REGISTERED}\nبرای ارسال توضیح مشکل، دکمهٔ زیر را بزنید."
        await self.notify(order["uid"], message if approved else "رسید سفارش توسط ادمین رد شد.", button)
        await self.reply(event, "تأیید رسید ثبت شد." if approved else "رد رسید ثبت شد.")
