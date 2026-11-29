                                                                                    
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from pymongo import MongoClient
from redis.asyncio import Redis

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import ADMINS, NAME_DB, MONGOURL, bot_token              

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")

mongo = MongoClient(MONGOURL, serverSelectionTimeoutMS=8000)
db = mongo[NAME_DB]
redis = Redis.from_url(REDIS_URL, encoding="utf-8", decode_responses=True)

CONFIG_ADMIN_IDS: set[int] = (
    set(int(x) for x in ADMINS)
    if isinstance(ADMINS, (list, tuple, set))
    else ({int(ADMINS)} if ADMINS else set())
)
ADMIN_IDS: set[int] = set(CONFIG_ADMIN_IDS)

_ADMIN_CACHE_TTL = 30.0
_admin_cache: dict[str, float] = {"at": 0.0}


def refresh_admin_ids(force: bool = False) -> set[int]:
    now = time.monotonic()
    if not force and (now - _admin_cache["at"]) < _ADMIN_CACHE_TTL:
        return ADMIN_IDS
    _admin_cache["at"] = now
    fresh = set(CONFIG_ADMIN_IDS)
    try:
        for doc in db["admins"].find({}, {"user_id": 1}):
            uid = doc.get("user_id")
            if uid:
                fresh.add(int(uid))
    except Exception:
        return ADMIN_IDS
    ADMIN_IDS.clear()
    ADMIN_IDS.update(fresh)
    return ADMIN_IDS


refresh_admin_ids(force=True)

BOT_TOKEN = str(bot_token or "").strip()

SUBS_COL = db["subs_users"]
PLUS_SUBS_COL = db["plus_subscriptions"]
USER_SETTINGS_COL = db["user_settings"]
ACCESS_REVOKED_COL = db["access_revoked"]
BLOCKED_USERS_COL = db["blocked_users"]
ACCOUNTS_COL = db["accounts"]
PARTNERS_COL = db["partners"]
PARTNER_REQUESTS_COL = db["partner_requests"]
BOT_USERS_COL = db["bot_users"]
REFERRER_STATS_COL = db["referrer_stats"]
JOIN_REQUESTS_COL = db["join_requests"]
SETTINGS_COL = db["settings"]
QUEUE_KEY = "miniapp:queue"
