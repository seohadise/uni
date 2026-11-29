from __future__ import annotations

from ..db import (
    BOT_USERS_COL,
    REFERRER_STATS_COL,
    PARTNERS_COL,
    PARTNER_REQUESTS_COL,
    SETTINGS_COL,
)
from .access import is_admin

def get_referral_settings() -> dict:
    doc = SETTINGS_COL.find_one({"key": "referral_settings"})
    raw = (doc or {}).get("value") if doc else {}
    if not isinstance(raw, dict):
        raw = {}
    return {
        "enabled": bool(raw.get("enabled", True)),
        "required_invites": int(raw.get("required_invites") or 10),
        "reward_days": int(raw.get("reward_days") or 2),
        "reward_accounts": max(0, int(raw.get("reward_accounts") or 0)),
        "once_only": bool(raw.get("once_only", True)),
    }

def referral_info(uid: int, bot_username: str = "") -> dict:
    uid = int(uid)
    cfg = get_referral_settings()
    invited = int(BOT_USERS_COL.count_documents({"referred_by": uid}))
    stats = REFERRER_STATS_COL.find_one({"user_id": uid}) or {}
    required = max(1, int(cfg["required_invites"] or 1))
    reward = int(cfg["reward_days"] or 0)
    packs = int(stats.get("rewards_claimed") or 0)
    progress = invited % required
    left = required - progress if progress else required
    if invited == 0:
        progress = 0
        left = required
    uname = (bot_username or "").lstrip("@")
    link = f"https://t.me/{uname}?start=ref{uid}" if uname else f"ref{uid}"
    try:
        REFERRER_STATS_COL.update_one(
            {"user_id": uid},
            {
                "$set": {"user_id": uid, "total_invites": invited},
                "$setOnInsert": {"rewards_claimed": 0},
            },
            upsert=True,
        )
    except Exception:
        pass
    return {
        "enabled": cfg["enabled"],
        "link": link,
        "invited": invited,
        "progress": progress,
        "left": left,
        "rewards_claimed": packs,
        "earned_days": packs * reward,
        "required_invites": required,
        "reward_days": reward,
        "reward_accounts": cfg["reward_accounts"],
    }

def list_partners(uid: int) -> list[dict]:
    uid = int(uid)
    items = []
    for doc in PARTNERS_COL.find(
        {"$or": [{"owner_user_id": uid}, {"main_user_id": uid}, {"user_id": uid}, {"partner_user_id": uid}]}
    ):
        items.append(
            {
                "id": str(doc.get("_id")),
                "owner_user_id": doc.get("owner_user_id") or doc.get("main_user_id") or doc.get("user_id"),
                "partner_user_id": doc.get("partner_user_id"),
            }
        )
    return items

def list_partner_requests(uid: int) -> list[dict]:
    uid = int(uid)
    q = {
        "$or": [
            {"requester_id": uid},
            {"partner_id": uid},
            {"from_user_id": uid},
            {"to_user_id": uid},
        ]
    }
    if is_admin(uid):
        q = {}
    items = []
    for doc in PARTNER_REQUESTS_COL.find(q).sort("_id", -1).limit(50):
        items.append(
            {
                "id": str(doc.get("_id")),
                "from_user_id": doc.get("requester_id") or doc.get("from_user_id"),
                "to_user_id": doc.get("partner_id") or doc.get("to_user_id"),
                "status": doc.get("status") or "pending",
            }
        )
    return items

def get_miniapp_url() -> str:
    doc = SETTINGS_COL.find_one({"key": "miniapp_url"})
    if not doc:
        return ""
    val = doc.get("value")
    if isinstance(val, dict):
        return str(val.get("url") or "")
    return str(val or "")

def set_miniapp_url(url: str) -> str:
    url = (url or "").strip()
    SETTINGS_COL.update_one(
        {"key": "miniapp_url"},
        {"$set": {"key": "miniapp_url", "value": url}},
        upsert=True,
    )
    return url

def get_bot_username_setting() -> str:
    doc = SETTINGS_COL.find_one({"key": "bot_username"})
    if not doc:
        return ""
    val = doc.get("value")
    return str(val or "").lstrip("@")
