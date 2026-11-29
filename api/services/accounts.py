from __future__ import annotations

import io
import json
import os
import re
import sqlite3
import tempfile
import zipfile

from bson.objectid import ObjectId
from telethon.crypto import AuthKey
from telethon.sessions import StringSession

from ..db import ACCOUNTS_COL, SETTINGS_COL
from .access import can_use_accounts, is_admin

PROXY_FAIL_DISABLE_AT = 8
# Decompression limits; a small ZIP can otherwise expand to many gigabytes.
_SESSION_ZIP_MAX_FILES = 1000
_SESSION_ZIP_MAX_ENTRY_BYTES = 5 * 1024 * 1024
_SESSION_ZIP_MAX_TOTAL_BYTES = 200 * 1024 * 1024

def _pick_sticky_proxy_id() -> str | None:
    """Least-used enabled proxy from DB panel settings (no proxy.txt fallback)."""
    try:
        doc = SETTINGS_COL.find_one({"key": "proxy_config"}) or {}
    except Exception:
        return None
    if not doc.get("enabled"):
        return None
    enabled = []
    for p in doc.get("proxies") or []:
        if not isinstance(p, dict):
            continue
        if not p.get("enabled", True):
            continue
        if int(p.get("fails") or 0) >= PROXY_FAIL_DISABLE_AT:
            continue
        if p.get("id"):
            enabled.append(p)
    if not enabled:
        return None
    usage: dict[str, int] = {}
    try:
        for row in ACCOUNTS_COL.find(
            {"proxy_id": {"$exists": True, "$nin": [None, ""]}}, {"proxy_id": 1}
        ):
            k = row.get("proxy_id")
            if k:
                usage[str(k)] = usage.get(str(k), 0) + 1
    except Exception:
        pass
    enabled.sort(key=lambda p: usage.get(str(p.get("id")), 0))
    return str(enabled[0]["id"])

_SQLITE_MAGIC = b"SQLite format 3\x00"
_TELEGRAM_DC_IPV4 = {
    1: "149.154.175.53",
    2: "149.154.167.51",
    3: "149.154.175.100",
    4: "149.154.167.91",
    5: "91.108.56.130",
}

# Same definition as the Telegram bot's report pool. Plant accounts are isolated;
# older reporting accounts may not have a pool_kind field at all.
_REPORT_POOL = {"pool_kind": {"$ne": "plant"}}

def _owner_filter(uid: int) -> dict:
    uid = int(uid)
    return {"admin_id": {"$in": [uid, str(uid)]}}

def _phone_from_name(name: str) -> str:
    stem = os.path.splitext(os.path.basename(name or ""))[0]
    digits = re.sub(r"\D", "", stem)
    return "+" + digits if 8 <= len(digits) <= 15 else ""

def _string_session_from_sqlite(raw_bytes: bytes) -> str | None:
    if not raw_bytes or not raw_bytes.startswith(_SQLITE_MAGIC):
        return None
    fd, path = tempfile.mkstemp(suffix=".session")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw_bytes)
        con = sqlite3.connect(path)
        try:
            cols = {r[1] for r in con.execute("pragma table_info(sessions)")}
            if {"server_address", "port", "auth_key"} <= cols:
                row = con.execute(
                    "select dc_id, server_address, port, auth_key from sessions"
                ).fetchone()
            elif {"dc_id", "auth_key"} <= cols:
                # Pyrogram's session schema does not contain host/port.
                test_col = "test_mode" if "test_mode" in cols else "0"
                r = con.execute(
                    f"select dc_id, auth_key, {test_col} from sessions"
                ).fetchone()
                if not r or r[2]:
                    row = None
                else:
                    addr = _TELEGRAM_DC_IPV4.get(int(r[0]))
                    row = (r[0], addr, 443, r[1]) if addr else None
            else:
                row = None
        finally:
            con.close()
        if not row or not row[3] or len(bytes(row[3])) != 256:
            return None
        dc_id, address, port, auth_key = row
        ss = StringSession()
        ss.set_dc(int(dc_id), str(address), int(port))
        ss.auth_key = AuthKey(data=bytes(auth_key))
        return ss.save()
    except Exception:
        return None
    finally:
        try:
            os.remove(path)
        except OSError:
            pass

def _parse_json_session(raw_text: str) -> dict | None:
    try:
        data = json.loads(raw_text)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    session_str = (
        data.get("StringSession")
        or data.get("session_string")
        or data.get("session")
        or data.get("string_session")
    )
    if not session_str:
        return None
    return {
        "api_id": data.get("api_id") or data.get("app_id"),
        "api_hash": data.get("api_hash") or data.get("app_hash"),
        "phone": str(data.get("phone") or "").replace(".", ""),
        "StringSession": session_str,
    }

def extract_sessions(
    filename: str, raw_bytes: bytes | None, raw_text: str = ""
) -> list[dict]:
    name = (filename or "").lower()
    out: list[dict] = []

    if raw_bytes and (name.endswith(".zip") or raw_bytes[:2] == b"PK"):
        try:
            zf = zipfile.ZipFile(io.BytesIO(raw_bytes))
        except zipfile.BadZipFile:
            return []
        with zf:
            files: dict[str, bytes] = {}
            total = 0
            entries = 0
            for info in zf.infolist():
                if info.is_dir():
                    continue
                base = os.path.basename(info.filename.replace("\\", "/"))
                if not base or base.startswith(".") or "__MACOSX" in info.filename:
                    continue
                if not base.lower().endswith((".session", ".json")):
                    continue  # exclude journals and unrelated attachments
                entries += 1
                if entries > _SESSION_ZIP_MAX_FILES:
                    raise ValueError("session_zip_too_many_files")
                size = int(info.file_size)
                if size < 0 or size > _SESSION_ZIP_MAX_ENTRY_BYTES:
                    raise ValueError("session_zip_entry_too_large")
                total += size
                if total > _SESSION_ZIP_MAX_TOTAL_BYTES:
                    raise ValueError("session_zip_too_large")
                if info.flag_bits & 0x1:
                    continue  # encrypted file, cannot inspect without password
                try:
                    with zf.open(info) as member:
                        payload = member.read(size + 1)
                    if len(payload) != size:
                        continue
                    files[info.filename] = payload
                except (OSError, RuntimeError, zipfile.BadZipFile, EOFError):
                    continue
        by_stem: dict[str, dict] = {}
        for path, data in files.items():
            base = os.path.basename(path.replace("\\", "/"))
            stem, ext = os.path.splitext(base)
            key = path.replace("\\", "/").rsplit(".", 1)[0]
            bucket = by_stem.setdefault(key, {"session": None, "json": None, "name": base})
            if ext.lower() == ".session" or data.startswith(_SQLITE_MAGIC):
                bucket["session"] = data
                bucket["name"] = base
            elif ext.lower() == ".json":
                bucket["json"] = data
        for bucket in by_stem.values():
            meta = {}
            if bucket.get("json"):
                try:
                    meta = json.loads(bucket["json"].decode("utf-8"))
                except Exception:
                    meta = {}
            if bucket.get("session"):
                ss = _string_session_from_sqlite(bucket["session"])
                if ss:
                    phone = str(meta.get("phone") or "") or _phone_from_name(bucket["name"])
                    out.append(
                        {
                            "phone": phone if phone.startswith("+") or not phone else "+" + phone,
                            "StringSession": ss,
                            "api_id": meta.get("api_id") or meta.get("app_id"),
                            "api_hash": meta.get("api_hash") or meta.get("app_hash"),
                            "name": bucket["name"],
                        }
                    )
            elif bucket.get("json"):
                parsed = _parse_json_session(bucket["json"].decode("utf-8", errors="ignore"))
                if parsed:
                    parsed["name"] = bucket["name"]
                    out.append(parsed)
        return out

    if raw_bytes and (
        name.endswith(".session") or raw_bytes.startswith(_SQLITE_MAGIC)
    ):
        ss = _string_session_from_sqlite(raw_bytes)
        if ss:
            phone = _phone_from_name(filename)
            return [{"phone": phone, "StringSession": ss, "name": filename}]
        return []

    text = raw_text or ""
    if raw_bytes and not text:
        try:
            text = raw_bytes.decode("utf-8")
        except Exception:
            text = ""
    parsed = _parse_json_session(text) if text else None
    if parsed:
        parsed["name"] = filename or "text"
        return [parsed]
    if text and len(text.strip()) > 20 and "\n" not in text.strip():
        return [
            {
                "phone": _phone_from_name(filename),
                "StringSession": text.strip(),
                "name": filename or "text",
            }
        ]
    return []

def list_accounts(uid: int) -> list[dict]:
    uid = int(uid)
    if is_admin(uid):
        cur = ACCOUNTS_COL.find(_REPORT_POOL, {"StringSession": 0, "api_hash": 0}).sort("phone", 1)
    else:
        if not can_use_accounts(uid):
            return []
        cur = ACCOUNTS_COL.find(
            {**_owner_filter(uid), **_REPORT_POOL},
            {"StringSession": 0, "api_hash": 0},
        ).sort("phone", 1)
    items = []
    for doc in cur:
        items.append(
            {
                "id": str(doc["_id"]),
                "phone": doc.get("phone") or "",
                "admin_id": doc.get("admin_id"),
                "proxy_id": doc.get("proxy_id"),
                "health_status": doc.get("health_status") or "pending",
            }
        )
    return items

def delete_account(uid: int, account_id: str) -> bool:
    uid = int(uid)
    try:
        oid = ObjectId(account_id)
    except Exception:
        return False
    if is_admin(uid):
        res = ACCOUNTS_COL.delete_one({"_id": oid})
    else:
        if not can_use_accounts(uid):
            return False
        res = ACCOUNTS_COL.delete_one({"_id": oid, **_owner_filter(uid), **_REPORT_POOL})
    return res.deleted_count > 0

def insert_session_account(uid: int, session_data: dict) -> tuple[dict | None, str | None]:
                                                                                    
    from config import api_id_admin, api_hash_admin

    uid = int(uid)
    if not is_admin(uid) and not can_use_accounts(uid):
        return None, "accounts_not_allowed"
    ss = session_data.get("StringSession")
    if not ss:
        return None, "session_file_invalid"
    # Do not claim success for malformed strings that cannot even be opened by
    # Telethon. Online authorization will still be tested when reporting.
    try:
        StringSession(str(ss))
    except Exception:
        return None, "session_file_invalid"
    phone = str(session_data.get("phone") or "").replace(" ", "").replace(".", "")
    if phone and not phone.startswith("+"):
        phone = "+" + phone
    if phone and ACCOUNTS_COL.find_one({"phone": phone}):
        return None, "phone_exists"
    doc = {
        "api_id": int(session_data.get("api_id") or api_id_admin),
        "api_hash": session_data.get("api_hash") or api_hash_admin,
        "phone": phone or f"session_{uid}_{ObjectId()}",
        "StringSession": ss,
        "admin_id": uid,
        "pool_kind": "report",
        "health_status": "pending",
        "health_detail": "miniapp imported; Telegram authorization not checked",
    }
    sticky = _pick_sticky_proxy_id()
    if sticky:
        doc["proxy_id"] = sticky
    try:
        res = ACCOUNTS_COL.insert_one(doc)
    except Exception as e:
        from pymongo.errors import DuplicateKeyError

        if isinstance(e, DuplicateKeyError) or "duplicate" in str(e).lower():
            return None, "phone_exists"
        return None, "insert_failed"
    return {
        "id": str(res.inserted_id),
        "phone": doc["phone"],
        "admin_id": uid,
        "proxy_id": doc.get("proxy_id"),
        "health_status": "pending",
    }, None
