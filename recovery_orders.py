import logging
import re
from datetime import datetime, timedelta, timezone

import httpx
from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from telethon import Button, errors, events, functions

from service_bot_api import BotAPIError

log = logging.getLogger("bot")

SERVICES = {
    "group": "رفع فیلتر گروه",
    "account": "رفع فریز اکانت",
}
FIELDS = {
    "price": ("قیمت به استارز (۰ یعنی توقف خریدهای جدید)", 5),
    "description": ("توضیحات قبل از پرداخت", 650),
    "email": ("آدرس ایمیل", 254),
    "subject": ("موضوع ایمیل", 160),
    "body": ("متن ایمیل", 1400),
    "instructions": ("راهنمای ارسال ایمیل", 350),
    "completion": ("پیام تکمیل سفارش", 350),
}
RECEIPT_PRICE = ("قیمت کارت‌به‌کارت به تومان (۰ برای توقف فروش)", 10)
STATUS = {
    "awaiting_receipt": "منتظر تصویر رسید",
    "receipt_review": "منتظر تایید رسید",
    "receipt_rejected": "رسید تایید نشد",
    "paid": "پرداخت‌شده، منتظر توضیحات",
    "submitted": "در انتظار بررسی ادمین",
    "completed": "انجام شد",
}
PAYLOAD_PREFIX = b"recovery_stars:"
CALLBACK_PATTERN = (
    rb"^rec:(?:(?:orders|queue|archive)(?::\d{1,5})?|admin|config:(?:group|account)"
    rb"|set:(?:group|account):(?:price|description|email|subject|body|instructions|completion)|set:account:receipt_price"
    rb"|(?:pay|receipt|approve_receipt|reject_receipt|details|view|reply|review):[0-9a-f]{24})$"
)


def _button(text, action):
    return Button.inline(text, f"rec:{action}".encode())


def _now():
    return datetime.now(timezone.utc)


def is_recovery_payload(payload):
    if isinstance(payload, str):
        return payload.startswith(PAYLOAD_PREFIX.decode())
    return isinstance(payload, bytes) and payload.startswith(PAYLOAD_PREFIX)


def _payload_id(payload):
    if is_recovery_payload(payload):
        identifier = payload[len(PAYLOAD_PREFIX):]
        if isinstance(identifier, bytes):
            identifier = identifier.decode("ascii", errors="replace")
        if ObjectId.is_valid(identifier):
            return ObjectId(identifier)
    return None


class RecoveryOrders:
    def __init__(self, bot, db, api, has_access, is_admin, admin_ids, ask_text, ask_receipt=None):
        self.bot = bot
        self.api = api
        self.has_access = has_access
        self.is_admin = is_admin
        self.admin_ids = admin_ids
        self.ask_text = ask_text
        self.ask_receipt = ask_receipt
        self.settings = db["settings"]
        self.orders = db["recovery_orders"]

    def initialize(self):
        self.orders.create_index("charge_id", unique=True, sparse=True)
        self.orders.create_index([("user_id", 1), ("_id", -1)])
        self.orders.create_index([("status", 1), ("_id", 1)])
        self.orders.create_index("purge_at", expireAfterSeconds=0)

    def _config(self, kind):
        row = self.settings.find_one({"key": f"recovery_{kind}"}) or {}
        return row.get("value") or {}

    async def offer(self, event, kind):
        uid = event.sender_id
        if not await self.has_access(uid):
            await event.respond("برای خرید، اشتراک فعال لازم است.")
            return
        cfg = self._config(kind)
        buttons = [[_button("سفارش‌های من", "orders")]]
        title = SERVICES[kind]
        manual = kind == "account"
        price = cfg.get("receipt_price" if manual else "price")
        bank = (self.settings.find_one({"key": "bank_info"}) or {}).get("value", {}) if manual else {}
        if not price or (manual and not bank.get("card_number")):
            await event.respond(f"فروش «{title}» فعلاً فعال نیست.", buttons=buttons)
            return
        now = _now()
        rid = self.orders.insert_one({
            "user_id": uid, "kind": kind, "terms": cfg,
            "status": "awaiting_receipt" if manual else "quoted",
            "expires_at": now + timedelta(hours=24),
            "purge_at": now + timedelta(days=30),
            **({"payment_method": "receipt", "bank": bank} if manual else {}),
        }).inserted_id
        if manual:
            await self._view(event, rid)
            return
        buttons.insert(0, [_button(f"پرداخت {price} استارز", f"pay:{rid}")])
        await event.respond(
            f"{title}\n\n{cfg.get('description') or ''}\n\nهزینه: {cfg['price']} استارز\n"
            "بعد از پرداخت، موضوع و توضیحات سفارش را بفرستید تا ادمین بررسی کند. "
            "تصمیم نهایی دربارهٔ بازیابی با تلگرام است.",
            buttons=buttons, parse_mode=None, link_preview=False,
        )

    async def _invoice(self, event, rid):
        uid = event.sender_id
        if not await self.has_access(uid):
            await event.respond("برای خرید، اشتراک فعال لازم است.")
            return
        query = {"_id": rid, "user_id": uid, "status": "quoted", "expires_at": {"$gt": _now()}}
        order = self.orders.find_one_and_update(
            query, {"$set": {"status": "invoice_open"}}, return_document=ReturnDocument.AFTER,
        )
        if not order:
            await event.respond("مهلت خرید گذشته یا فاکتور قبلاً فرستاده شده است.")
            return
        cfg = order["terms"]
        title = SERVICES[order["kind"]]
        description = cfg.get("description", "").encode("utf-16-le")[:500].decode("utf-16-le", errors="ignore")
        try:
            async with httpx.AsyncClient(timeout=15) as http:
                await self.api.call(
                    http, "sendInvoice", chat_id=uid, title=title,
                    description=description or title,
                    payload=f"{PAYLOAD_PREFIX.decode()}{rid}", currency="XTR", provider_token="",
                    prices=[{"label": title, "amount": cfg["price"]}],
                    start_parameter=f"recovery_{rid}",
                )
        except BotAPIError as exc:
            log.warning("Recovery invoice %s failed with Bot API code %s", rid, exc.code)
            if 400 <= exc.code < 500:
                self.orders.update_one(
                    {"_id": rid, "status": "invoice_open"}, {"$set": {"status": "quoted"}},
                )
            await event.respond(
                "ارسال فاکتور تأیید نشد. اگر فاکتور را در چت نمی‌بینید، دوباره از منو خرید را شروع کنید."
            )

    def _invoice_query(self, payload, uid, currency, amount):
        rid = _payload_id(payload)
        if rid is None or currency != "XTR" or not uid:
            return None
        return {"_id": rid, "user_id": uid, "terms.price": amount}

    async def precheckout(self, update):
        valid = False
        try:
            query = self._invoice_query(update.payload, update.user_id, update.currency, update.total_amount)
            if query and await self.has_access(update.user_id):
                accepted = self.orders.find_one_and_update(
                    {**query, "$or": [
                        {"status": "invoice_open", "expires_at": {"$gt": _now()}},
                        {"status": "checkout", "checkout_id": update.query_id},
                    ]},
                    {"$set": {"status": "checkout", "checkout_id": update.query_id},
                     "$unset": {"purge_at": ""}},
                )
                valid = accepted is not None
        except Exception:
            log.exception("Recovery order pre-checkout validation failed")
        await self.bot(functions.messages.SetBotPrecheckoutResultsRequest(
            query_id=update.query_id, success=valid,
            error=None if valid else "این فاکتور معتبر نیست. لطفاً خرید را دوباره شروع کنید.",
        ))

    async def payment_received(self, uid, payment):
        query = self._invoice_query(payment.payload, uid, payment.currency, payment.total_amount)
        charge = getattr(payment.charge, "id", "")
        if not query or not charge:
            log.warning("Recovery payment did not match an invoice for user %s", uid)
            return
        try:
            order = self.orders.find_one_and_update(
                {**query, "status": "checkout"},
                {"$set": {"status": "paid", "charge_id": charge, "paid_at": _now()}},
                return_document=ReturnDocument.AFTER,
            )
        except DuplicateKeyError:
            log.error("Duplicate charge prevented for recovery order %s", query["_id"])
            return
        if not order:
            if not self.orders.find_one({**query, "charge_id": charge}, {"_id": 1}):
                log.error("Recovery payment for order %s requires review", query["_id"])
            return
        rid = order["_id"]
        await self._notify(
            uid, f"پرداخت ثبت شد.\nشناسهٔ سفارش: {rid}\nحالا موضوع و توضیحات سفارش را بفرستید.",
            [[_button("ثبت توضیحات سفارش", f"details:{rid}")]],
        )

    async def _notify(self, uid, text, buttons=None):
        try:
            await self.bot.send_message(uid, text, buttons=buttons, parse_mode=None, link_preview=False)
            return True
        except Exception as exc:
            log.warning("Recovery order notification to %s failed (%s)", uid, type(exc).__name__)
            return False

    async def _receipt(self, event, rid):
        query = {
            "_id": rid, "user_id": event.sender_id, "status": "awaiting_receipt",
            "expires_at": {"$gt": _now()},
        }
        if not self.orders.find_one(query):
            await event.respond("مهلت ارسال این رسید گذشته یا رسید قبلا ثبت شده است.")
            return
        message_id = await self.ask_receipt(
            event, "عکس رسید را بفرستید. رمز کارت، کد ورود و رمز تلگرام را نفرستید.",
        )
        if message_id is None:
            return
        query["expires_at"]["$gt"] = _now()
        if not self.orders.update_one(
            query,
            {"$set": {"status": "receipt_review", "receipt_message_id": message_id, "receipt_at": _now()},
             "$unset": {"purge_at": ""}},
        ).modified_count:
            await event.respond("رسید ثبت نشد. مهلت و وضعیت سفارش را بررسی کنید.")
            return
        await event.respond("رسید ثبت شد. منتظر تایید پرداخت توسط ادمین باشید.")
        for uid in list(self.admin_ids()):
            await self._notify(
                uid, f"رسید سفارش رفع فریز برای بررسی آماده است.\nشناسه سفارش: {rid}",
                [[_button("بررسی رسید", f"review:{rid}")]],
            )

    async def _decide_receipt(self, event, rid, approved):
        if not self.is_admin(event.sender_id):
            return
        order = self.orders.find_one_and_update(
            {"_id": rid, "status": "receipt_review", "payment_method": "receipt"},
            {"$set": {
                "status": "paid" if approved else "receipt_rejected",
                "receipt_reviewed_by": event.sender_id, "receipt_reviewed_at": _now(),
            }},
            return_document=ReturnDocument.AFTER,
        )
        if not order:
            await event.respond("این رسید قبلا بررسی شده است.")
            return
        if approved:
            await self._notify(
                order["user_id"], "پرداخت تایید شد. نام کاربری و توضیح مشکل را بفرستید تا سفارش ثبت شود.",
                [[_button("ثبت توضیحات سفارش", f"details:{rid}")]],
            )
        else:
            await self._notify(
                order["user_id"], f"رسید سفارش {rid} تایید نشد. برای پیگیری با ادمین تماس بگیرید.",
            )
        await event.respond("نتیجه بررسی رسید ثبت شد.")

    async def show_orders(self, event, section="orders", page=0):
        admin = section != "orders"
        if section == "queue":
            query = {"status": {"$in": ["submitted", "paid", "receipt_review"]}}
            sort = [("status", -1), ("_id", 1)]
            heading = "صف سفارش‌ها"
        elif section == "archive":
            query = {"status": "completed"}
            sort = [("_id", -1)]
            heading = "سفارش‌های انجام‌شده"
        else:
            query = {"user_id": event.sender_id, "status": {"$in": list(STATUS)}}
            sort = [("_id", -1)]
            heading = "سفارش‌های من"
        page_size = 10
        orders = list(self.orders.find(query).sort(sort).skip(page * page_size).limit(page_size + 1))
        buttons = [
            [_button(
                f"{SERVICES[row['kind']]} · {STATUS[row['status']]} · {str(row['_id'])[-6:]}",
                f"{'review' if admin else 'view'}:{row['_id']}",
            )]
            for row in orders[:page_size]
        ]
        nav = []
        if page:
            nav.append(_button("صفحه قبل", f"{section}:{page - 1}"))
        if len(orders) > page_size:
            nav.append(_button("صفحه بعد", f"{section}:{page + 1}"))
        if nav:
            buttons.append(nav)
        await event.respond(
            heading if orders else "هنوز سفارشی در این بخش نیست.",
            buttons=buttons or None,
        )

    @staticmethod
    def _completion_text(order):
        cfg = order["terms"]
        parts = [f"سفارش «{SERVICES[order['kind']]}» تکمیل شد.\nشناسهٔ سفارش: {order['_id']}"]
        for key in ("completion", "email", "subject", "body", "instructions"):
            if cfg.get(key):
                parts.append(f"{FIELDS[key][0]}\n{cfg[key]}" if key in ("email", "subject", "body") else cfg[key])
        parts.append(f"پاسخ ادمین\n{order['admin_reply']}")
        return "\n\n".join(parts)

    async def _view(self, event, rid, admin=False):
        query = {"_id": rid, "status": {"$in": list(STATUS)}}
        if not admin:
            query["user_id"] = event.sender_id
        row = self.orders.find_one(query)
        if not row:
            await event.respond("سفارش پیدا نشد.")
            return
        state = row["status"]
        manual = row.get("payment_method") == "receipt"
        cost = f"{row['terms']['receipt_price']:,} تومان" if manual else f"{row['terms']['price']} استارز"
        summary = (
            f"سفارش «{SERVICES[row['kind']]}»\nشناسهٔ سفارش: {rid}\n"
            f"وضعیت: {STATUS[state]}\nهزینه: {cost}"
        )
        if admin:
            summary += f"\nشناسهٔ کاربر: {row['user_id']}"
            if row.get("charge_id"):
                summary += f"\nشناسهٔ تراکنش: {row['charge_id']}"
        if row.get("details"):
            summary += f"\n\nموضوع و توضیحات کاربر\n{row['details']}"
        buttons = None
        if state == "awaiting_receipt" and not admin:
            if row["expires_at"].replace(tzinfo=timezone.utc) <= _now():
                summary += "\nمهلت این سفارش گذشته است. اگر پرداخت کرده‌اید، با ادمین تماس بگیرید."
            else:
                bank = row["bank"]
                description = row["terms"].get("description")
                if description:
                    summary += f"\n\n{description}\n"
                summary += f"\nشماره کارت: {bank['card_number']}\nصاحب کارت: {bank.get('card_holder', '')}"
                summary += "\nبعد از پرداخت، تصویر رسید را بفرستید. تصمیم دربارهٔ رفع محدودیت با تلگرام است."
                buttons = [[_button("ارسال رسید", f"receipt:{rid}")]]
        if state == "receipt_review" and admin:
            try:
                receipt = await self.bot.get_messages(row["user_id"], ids=row["receipt_message_id"])
            except (errors.RPCError, ValueError):
                receipt = None
            if receipt and receipt.photo:
                await event.respond(file=receipt.media)
                summary += "\nقبل از تایید، مبلغ و شماره پیگیری را با تراکنش بانکی تطبیق دهید."
                buttons = [[_button("تایید پرداخت", f"approve_receipt:{rid}"),
                            _button("رد رسید", f"reject_receipt:{rid}")]]
            else:
                summary += "\nتصویر رسید در دسترس نیست."
                buttons = [[_button("رد رسید", f"reject_receipt:{rid}")]]
        if admin and state == "submitted":
            buttons = [[_button("پاسخ و تکمیل سفارش", f"reply:{rid}")]]
        if not admin and state == "paid":
            buttons = [[_button("ثبت توضیحات سفارش", f"details:{rid}")]]
        await event.respond(summary, buttons=buttons, parse_mode=None, link_preview=False)
        if state == "completed":
            await event.respond(self._completion_text(row), parse_mode=None, link_preview=False)

    async def _details(self, event, rid):
        query = {"_id": rid, "user_id": event.sender_id, "status": "paid"}
        row = self.orders.find_one(query)
        if not row:
            await event.respond("در حال حاضر نمی‌توانید برای این سفارش توضیح ثبت کنید.")
            return
        details = await self.ask_text(
            event,
            "نام کاربری و توضیح مشکل را در یک پیام بفرستید. کد ورود و رمز را نفرستید."
            if row["kind"] == "account" else
            "موضوع و توضیحات را در یک پیام بفرستید. رمز عبور یا کد ورود نفرستید.",
            1200,
        )
        if details is None:
            return
        updated = self.orders.update_one(
            query, {"$set": {"details": details, "status": "submitted", "submitted_at": _now()}},
        )
        if not updated.modified_count:
            await event.respond("توضیحات قبلاً ثبت شده است.")
            return
        for uid in list(self.admin_ids()):
            await self._notify(
                uid,
                f"سفارش «{SERVICES[row['kind']]}»\nشناسهٔ سفارش: {rid}\n"
                f"شناسهٔ کاربر: {row['user_id']}\n\nموضوع و توضیحات\n{details}",
                [[_button("بررسی و پاسخ", f"review:{rid}")]],
            )
        await event.respond("سفارش شما ثبت شد. لطفا تا بررسی ادمین صبور باشید.")

    async def _reply(self, event, rid):
        query = {"_id": rid, "status": "submitted"}
        if not self.orders.find_one(query):
            await event.respond("این سفارش در انتظار پاسخ نیست.")
            return
        reply = await self.ask_text(
            event, "پاسخ را بفرستید تا برای کاربر ارسال شود و سفارش بسته شود.", 600,
        )
        if reply is None or not self.is_admin(event.sender_id):
            return
        finished = self.orders.find_one_and_update(
            query, {"$set": {"status": "completed", "admin_reply": reply,
                             "completed_by": event.sender_id, "completed_at": _now()}},
            return_document=ReturnDocument.AFTER,
        )
        if not finished:
            await event.respond("سفارش قبلاً تکمیل شده است.")
            return
        delivered = await self._notify(
            finished["user_id"], self._completion_text(finished),
            [[_button("مشاهده سفارش", f"view:{rid}")]],
        )
        await event.respond(
            "سفارش تکمیل شد و پاسخ برای کاربر فرستاده شد." if delivered else
            "سفارش تکمیل شد، اما ارسال پیام تأیید نشد. کاربر می‌تواند پاسخ را در «سفارش‌های من» ببیند."
        )

    async def _show_config(self, event, kind):
        cfg = self._config(kind)
        fields = {**FIELDS, "receipt_price": RECEIPT_PRICE} if kind == "account" else FIELDS
        buttons = [[_button(label, f"set:{kind}:{key}")] for key, (label, _) in fields.items()]
        summary = [SERVICES[kind]]
        for key, (label, _) in fields.items():
            summary.append(f"{label}\n{cfg.get(key) or 'تنظیم نشده'}")
        await event.respond("\n\n".join(summary), buttons=buttons, parse_mode=None, link_preview=False)

    async def _set_config(self, event, kind, key):
        label, limit = RECEIPT_PRICE if key == "receipt_price" else FIELDS[key]
        if key == "price":
            prompt = "قیمت را به استارز بفرستید. برای توقف خریدهای جدید، ۰ بفرستید."
        elif key == "receipt_price":
            prompt = "مبلغ کارت‌به‌کارت را به تومان بفرستید. برای توقف فروش ۰ بفرستید."
        else:
            prompt = f"{label} را بفرستید. برای پاک کردن متن قبلی، «-» بفرستید."
        value = await self.ask_text(event, prompt, limit)
        if value is None or not self.is_admin(event.sender_id):
            return
        if key == "price":
            if not re.fullmatch(r"\d{1,5}", value):
                await event.respond("قیمت باید یک عدد صحیح بین ۰ و ۹۹۹۹۹ استارز باشد.")
                return
            value = int(value)
        elif key == "receipt_price":
            if not re.fullmatch(r"\d{1,10}", value):
                await event.respond("مبلغ را با عدد و به تومان بفرستید.")
                return
            value = int(value)
        elif value == "-":
            value = ""
        elif key == "email" and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            await event.respond("آدرس ایمیل معتبر نیست.")
            return
        elif key == "subject" and len(value.splitlines()) != 1:
            await event.respond("موضوع ایمیل باید یک خط باشد.")
            return
        setting_key = f"recovery_{kind}"
        existing = self.settings.find_one({"key": setting_key}, {"_id": 1})
        setting_id = existing["_id"] if existing else setting_key
        self.settings.update_one(
            {"_id": setting_id}, {"$set": {"key": setting_key, f"value.{key}": value}}, upsert=True,
        )
        await self._show_config(event, kind)

    async def callback(self, event):
        if not event.is_private:
            raise events.StopPropagation
        _, action, *args = event.data.decode().split(":")
        if action in {"admin", "queue", "archive", "config", "set", "review", "reply",
                      "approve_receipt", "reject_receipt"}:
            if not self.is_admin(event.sender_id):
                await event.answer("دسترسی ادمین لازم است.", alert=True)
                raise events.StopPropagation
        await event.answer()
        if action == "admin":
            await event.respond("مدیریت سفارش‌های بازیابی", buttons=[
                [_button(title, f"config:{kind}")] for kind, title in SERVICES.items()
            ] + [[_button("صف سفارش‌ها", "queue"), _button("سفارش‌های انجام‌شده", "archive")]])
        elif action in {"queue", "archive", "orders"}:
            await self.show_orders(event, action, int(args[0]) if args else 0)
        elif action == "config":
            await self._show_config(event, args[0])
        elif action == "set":
            await self._set_config(event, args[0], args[1])
        elif action in {"view", "review"}:
            await self._view(event, ObjectId(args[0]), admin=action == "review")
        elif action == "pay":
            await self._invoice(event, ObjectId(args[0]))
        elif action == "receipt":
            await self._receipt(event, ObjectId(args[0]))
        elif action in {"approve_receipt", "reject_receipt"}:
            await self._decide_receipt(event, ObjectId(args[0]), action == "approve_receipt")
        elif action == "details":
            await self._details(event, ObjectId(args[0]))
        elif action == "reply":
            await self._reply(event, ObjectId(args[0]))
        raise events.StopPropagation
