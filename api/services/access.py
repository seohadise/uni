from __future__ import annotations

import math
import time
import datetime as dt

from ..db import (
    refresh_admin_ids,
    ACCESS_REVOKED_COL,
    ACCOUNTS_COL,
    BLOCKED_USERS_COL,
    PARTNERS_COL,
    PLUS_SUBS_COL,
    SUBS_COL,
    USER_SETTINGS_COL,
    SETTINGS_COL,
)

ACCOUNTS_MIN_SUB_DAYS = 4
DEFAULT_LANG = "fa"
PANEL_PERMISSION_ACTIONS = {
    "accounts",
    "report_msg",
    "report_story",
    "report_bot",
    "report_scam",
    "report_fake",
    "report_profile",
    "join_request",
    "partners",
}

def user_id_filter(uid) -> dict:
    try:
        i = int(uid)
    except Exception:
        return {"user_id": uid}
    return {"$or": [{"user_id": i}, {"user_id": str(i)}]}

def as_expiry_ts(v) -> int:
    if v is None:
        return 0
    if isinstance(v, (int, float)):
        return int(v)
    if isinstance(v, dt.datetime):
        try:
            return int(v.timestamp())
        except Exception:
            return 0
    try:
        return int(v)
    except Exception:
        return 0

def days_left(expires_ts: int) -> int:
    rem = as_expiry_ts(expires_ts) - int(time.time())
    return max(0, math.ceil(rem / 86400))

def is_admin(uid: int) -> bool:
    return int(uid) in refresh_admin_ids()

def is_access_revoked(uid: int) -> bool:
    if is_admin(uid):
        return False
    if BLOCKED_USERS_COL.find_one({"user_id": int(uid)}, {"_id": 1}) is not None:
        return True
    return ACCESS_REVOKED_COL.find_one({"user_id": int(uid)}) is not None

def get_plus_subscription(uid: int) -> dict | None:
    doc = PLUS_SUBS_COL.find_one(user_id_filter(uid))
    if doc and days_left(as_expiry_ts(doc.get("expires_at", 0))) > 0:
        return doc
    return None

def is_partner(uid: int) -> bool:
    try:
        return PARTNERS_COL.find_one({"partner_user_id": int(uid)}) is not None
    except Exception:
        return False

def get_user_lang(uid: int) -> str:
    doc = USER_SETTINGS_COL.find_one({"user_id": int(uid)})
    return (doc or {}).get("language") or DEFAULT_LANG

def set_user_lang(uid: int, lang: str) -> str:
    lang = lang if lang in ("fa", "ar", "en") else DEFAULT_LANG
    USER_SETTINGS_COL.update_one(
        {"user_id": int(uid)}, {"$set": {"language": lang}}, upsert=True
    )
    return lang

def get_panel_permissions() -> dict:
    doc = SETTINGS_COL.find_one({"key": "panel_permissions"})
    val = (doc or {}).get("value") or {}
    if not isinstance(val, dict):
        val = {}
    return {
        "normal": list(val.get("normal") or list(PANEL_PERMISSION_ACTIONS)),
        "special": list(val.get("special") or list(PANEL_PERMISSION_ACTIONS)),
    }

def get_user_plan(uid: int) -> str:
    return "special" if get_plus_subscription(uid) else "normal"

REPORT_SECTION_ACTIONS = {
    "filtering": ("report_msg", "report_story", "report_bot", "report_profile"),
    "scam": ("report_scam", "report_fake"),
}

def get_user_report_section(uid: int) -> str:
    try:
        doc = USER_SETTINGS_COL.find_one({"user_id": int(uid)}) or {}
    except Exception:
        return "both"
    val = str(doc.get("report_section") or "both").strip().lower()
    return val if val in ("both", "filtering", "scam") else "both"

def has_panel_permission(uid: int, action: str) -> bool:
    if is_admin(uid):
        return True
    if action not in PANEL_PERMISSION_ACTIONS:
        return True
    for section, actions in REPORT_SECTION_ACTIONS.items():
        if action in actions and get_user_report_section(uid) not in ("both", section):
            return False
    plan = get_user_plan(uid)
    perms = get_panel_permissions()
    return action in perms.get(plan, [])

def can_use_accounts(uid: int) -> bool:
    uid = int(uid)
    if is_admin(uid):
        return True
    if is_access_revoked(uid):
        return False
    if is_partner(uid):
        return False
    if get_plus_subscription(uid):
        return False
    sub = SUBS_COL.find_one(user_id_filter(uid))
    if not sub:
        return False
    left = days_left(as_expiry_ts(sub.get("expires_at", 0)))
    if left <= 0:
        return False
    note = str(sub.get("note") or "").lower()
    is_referral = (
        "referral" in note
        or bool(sub.get("last_referral_note"))
        or int(sub.get("referral_days") or 0) > 0
    )
    if is_referral:
        if "accounts_allowed" in sub:
            return bool(sub.get("accounts_allowed"))
        return True
    if left < ACCOUNTS_MIN_SUB_DAYS:
        return False
    grant = int(sub.get("grant_days") or 0)
    if 0 < grant < ACCOUNTS_MIN_SUB_DAYS:
        return False
    if "accounts_allowed" in sub and not bool(sub.get("accounts_allowed")):
        return False
    return True

def has_access(uid: int) -> bool:
    uid = int(uid)
    if is_admin(uid):
        return True
    if is_access_revoked(uid):
        return False
    sub = SUBS_COL.find_one(user_id_filter(uid))
    if sub and days_left(as_expiry_ts(sub.get("expires_at", 0))) > 0:
        return True
    if ACCOUNTS_COL.count_documents({"admin_id": uid}) > 0:
        return True
    for p in PARTNERS_COL.find({"partner_user_id": uid}):
        main_id = p.get("owner_user_id") or p.get("main_user_id") or p.get("user_id")
        if main_id and ACCOUNTS_COL.count_documents({"admin_id": int(main_id)}) > 0:
            return True
    return bool(get_plus_subscription(uid))

def credit_snapshot(uid: int) -> dict:
    uid = int(uid)
    sub = SUBS_COL.find_one(user_id_filter(uid)) or {}
    plus = get_plus_subscription(uid)
    normal_exp = as_expiry_ts(sub.get("expires_at", 0))
    plus_exp = as_expiry_ts((plus or {}).get("expires_at", 0)) if plus else 0
    return {
        "has_access": has_access(uid),
        "can_use_accounts": can_use_accounts(uid),
        "is_admin": is_admin(uid),
        "is_partner": is_partner(uid),
        "plan": get_user_plan(uid),
        "normal": {
            "active": days_left(normal_exp) > 0,
            "expires_at": normal_exp,
            "days_left": days_left(normal_exp),
            "max_accounts": int(sub.get("max_accounts") or 0),
            "accounts_allowed": bool(sub.get("accounts_allowed", True)),
        },
        "plus": {
            "active": bool(plus),
            "expires_at": plus_exp,
            "days_left": days_left(plus_exp),
            "max_accounts": int((plus or {}).get("max_accounts") or 0),
        },
        "accounts_count": ACCOUNTS_COL.count_documents({"admin_id": uid}),
    }
