                                                      
from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

from fastapi import Header, HTTPException

from .db import BOT_TOKEN

_MAX_AGE_SEC = 86400
_FUTURE_SKEW_SEC = 120

def validate_init_data(init_data: str, bot_token: str | None = None) -> dict:
    token = (bot_token or BOT_TOKEN or "").strip()
    if not token:
        raise HTTPException(status_code=500, detail="Bot token not configured")
    if not init_data or not isinstance(init_data, str):
        raise HTTPException(status_code=401, detail="Missing init data")

    parsed = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = parsed.pop("hash", None)
    if not received_hash:
        raise HTTPException(status_code=401, detail="Missing hash")

    data_check = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret_key = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret_key, data_check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, received_hash):
        raise HTTPException(status_code=401, detail="Invalid init data signature")

    raw_auth = parsed.get("auth_date")
    if raw_auth is None or str(raw_auth).strip() == "":
        raise HTTPException(status_code=401, detail="Missing auth_date")
    try:
        auth_date = int(raw_auth)
    except (TypeError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid auth_date")
    if auth_date <= 0:
        raise HTTPException(status_code=401, detail="Invalid auth_date")
    now = time.time()
    if auth_date > now + _FUTURE_SKEW_SEC:
        raise HTTPException(status_code=401, detail="Invalid auth_date")
    if (now - auth_date) > _MAX_AGE_SEC:
        raise HTTPException(status_code=401, detail="Init data expired")

    user_raw = parsed.get("user") or "{}"
    try:
        user = json.loads(user_raw)
    except json.JSONDecodeError as e:
        raise HTTPException(status_code=401, detail="Invalid user payload") from e

    uid = user.get("id")
    if not uid:
        raise HTTPException(status_code=401, detail="No user id")
    user["id"] = int(uid)
    return {"user": user, "auth_date": auth_date, "raw": parsed}

async def require_user(
    x_telegram_init_data: str | None = Header(default=None, alias="X-Telegram-Init-Data"),
) -> dict:
    if not x_telegram_init_data:
        raise HTTPException(status_code=401, detail="X-Telegram-Init-Data required")
    return validate_init_data(x_telegram_init_data)
