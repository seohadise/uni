                                                                                  
from __future__ import annotations

import hashlib

import os
import time
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from reporter_controls import get_report_delay_seconds, set_report_delay_seconds, MAX_REPORT_DELAY_SECONDS

from .auth import require_user
from .services import access, accounts, reports, social
from .services.queue import enqueue, get_job, list_user_jobs
from .db import (
    ADMIN_IDS,
    SUBS_COL,
    SETTINGS_COL,
    ACCOUNTS_COL,
)

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "miniapp" / "dist"
MAX_UPLOAD_BYTES = int(os.getenv("MINIAPP_MAX_UPLOAD_BYTES", str(25 * 1024 * 1024)))
_CORS_RAW = os.getenv(
    "MINIAPP_CORS_ORIGINS",
    "https://mini.reportertm.ir,https://web.telegram.org",
)
CORS_ORIGINS = [o.strip() for o in _CORS_RAW.split(",") if o.strip()]

app = FastAPI(title="Reporter Mini App API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS or ["https://mini.reportertm.ir"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Telegram-Init-Data"],
)

def _uid(auth: dict) -> int:
    return int(auth["user"]["id"])

def _require_access(uid: int):
    if not access.has_access(uid):
        raise HTTPException(status_code=403, detail="no_access")

def _require_admin(uid: int):
    if not access.is_admin(uid):
        raise HTTPException(status_code=403, detail="admin_only")

                                                               

@app.get("/api/v1/me")
async def me(auth: dict = Depends(require_user)):
    uid = _uid(auth)
    user = auth["user"]
    snap = access.credit_snapshot(uid)
    return {
        "id": uid,
        "first_name": user.get("first_name") or "",
        "last_name": user.get("last_name") or "",
        "username": user.get("username") or "",
        "photo_url": user.get("photo_url") or "",
        "language": access.get_user_lang(uid),
        "permissions": {
            a: access.has_panel_permission(uid, a)
            for a in access.PANEL_PERMISSION_ACTIONS
        },
        **snap,
    }

class LangBody(BaseModel):
    language: str

@app.patch("/api/v1/settings/language")
async def patch_language(body: LangBody, auth: dict = Depends(require_user)):
    uid = _uid(auth)
    lang = access.set_user_lang(uid, body.language)
    return {"language": lang}

@app.get("/api/v1/credit")
async def credit(auth: dict = Depends(require_user)):
    return access.credit_snapshot(_uid(auth))

                                                               

@app.get("/api/v1/accounts")
async def get_accounts(auth: dict = Depends(require_user)):
    uid = _uid(auth)
    _require_access(uid)
    if not access.can_use_accounts(uid) and not access.is_admin(uid):
        raise HTTPException(status_code=403, detail="accounts_not_allowed")
    return {"items": accounts.list_accounts(uid)}

@app.delete("/api/v1/accounts/{account_id}")
async def remove_account(account_id: str, auth: dict = Depends(require_user)):
    uid = _uid(auth)
    _require_access(uid)
    ok = accounts.delete_account(uid, account_id)
    if not ok:
        raise HTTPException(status_code=404, detail="not_found")
    return {"ok": True}

@app.post("/api/v1/accounts/upload")
async def upload_sessions(
    auth: dict = Depends(require_user),
    file: UploadFile | None = File(default=None),
    text: str = Form(default=""),
):
    uid = _uid(auth)
    _require_access(uid)
    if not access.can_use_accounts(uid) and not access.is_admin(uid):
        raise HTTPException(status_code=403, detail="accounts_not_allowed")
    raw = None
    filename = ""
    if file is not None:
        filename = file.filename or ""
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="file_too_large")
            chunks.append(chunk)
        raw = b"".join(chunks)
    if text and len(text) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="text_too_large")
    try:
        sessions = accounts.extract_sessions(filename or "", raw, text or "")
    except ValueError as exc:
        # The archive is unsafe or exceeds its decompressed-size limits.
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    if not sessions:
        raise HTTPException(status_code=400, detail="session_file_invalid")
    added, exists, failed = [], [], []
    for s in sessions:
        doc, err = accounts.insert_session_account(uid, s)
        if err == "phone_exists":
            exists.append(s.get("name") or s.get("phone") or "")
        elif err or not doc:
            failed.append({"name": s.get("name"), "error": err or "failed"})
        else:
            added.append(doc)
    return {
        "added": added,
        "exists": exists,
        "failed": failed,
        "counts": {
            "added": len(added),
            "exists": len(exists),
            "failed": len(failed),
            "pending_verification": len(added),
        },
        "warning": "Imported sessions are not verified online; run account health check before use.",
    }

                                                               

REPORT_KINDS = {
    "msg",
    "story",
    "bot",
    "scam",
    "fake",
    "profile",
}

KIND_PERM = {
    "msg": "report_msg",
    "story": "report_story",
    "bot": "report_bot",
    "scam": "report_scam",
    "fake": "report_fake",
    "profile": "report_profile",
}

DEST_KINDS = {"pub_channel", "prv_channel", "pub_group", "prv_group"}
REPORT_REASONS = {
    "spam",
    "violence",
    "pornography",
    "child_abuse",
    "copyright",
    "fake",
    "scam",
    "illegal_drugs",
    "personal_details",
    "other",
}
ALLOWED_REASONS = REPORT_REASONS | {
    "porn",
    "child",
    "drugs",
    "personal",
    "msg",
    "story",
    "bot",
    "profile",
}
IDS_REQUIRED_KINDS = {"msg", "scam", "fake"}

class StartReportBody(BaseModel):
    target: str = ""
    dest_kind: Literal["pub_channel", "prv_channel", "pub_group", "prv_group"] = "pub_channel"
    invite: str = ""
    message_ids: list[int] = Field(default_factory=list, max_length=200)
    reason: str = "scam"
    comment: str = ""
    pool: Literal["mine", "all"] = "mine"
    run_mode: Literal["loop", "fixed"] = "loop"
    fixed_count: int = Field(default=0, ge=0, le=5000)
    story_ids: list[int] = Field(default_factory=list, max_length=200)

    @field_validator("message_ids", "story_ids")
    @classmethod
    def _positive_ids(cls, v: list[int]) -> list[int]:
        out = []
        for x in v or []:
            try:
                n = int(x)
            except Exception:
                continue
            if n > 0 and n not in out:
                out.append(n)
        return out

    @field_validator("reason")
    @classmethod
    def _reason_ok(cls, v: str) -> str:
        code = (v or "scam").strip().lower()[:80]
        if code not in ALLOWED_REASONS:
            raise ValueError("bad_reason")
        return code

def report_dedupe_key(kind: str, payload: dict) -> str:
    return "|".join(
        [
            kind,
            str(payload.get("target") or "").lower(),
            str(payload.get("dest_kind") or ""),
            str(payload.get("invite") or "").lower(),
            str(payload.get("reason") or ""),
            hashlib.sha256(str(payload.get("comment") or "").encode("utf-8")).hexdigest()[:16],
            str(payload.get("pool") or ""),
            str(payload.get("run_mode") or ""),
            str(int(payload.get("fixed_count") or 0)),
            ",".join(map(str, sorted(set(payload.get("message_ids") or [])))),
            ",".join(map(str, sorted(set(payload.get("story_ids") or [])))),
        ]
    )

@app.get("/api/v1/reports/active")
async def active_reports(auth: dict = Depends(require_user)):
    uid = _uid(auth)
    _require_access(uid)
    mine = await reports.get_my_report(uid)
    all_items = await reports.list_active_reports(uid) if access.is_admin(uid) else ([mine] if mine else [])
    return {"mine": mine, "items": [i for i in all_items if i]}

@app.post("/api/v1/reports/{kind}/start")
async def start_report(kind: str, body: StartReportBody, auth: dict = Depends(require_user)):
    uid = _uid(auth)
    _require_access(uid)
    kind = kind.lower().strip()
    if kind not in REPORT_KINDS:
        raise HTTPException(status_code=400, detail="bad_kind")
    perm = KIND_PERM[kind]
    if not access.has_panel_permission(uid, perm):
        raise HTTPException(status_code=403, detail="no_permission")
    if body.pool == "all" and not access.is_admin(uid):
        raise HTTPException(status_code=403, detail="pool_all_admin_only")
    if not (body.target or "").strip() and not body.message_ids:
        raise HTTPException(status_code=400, detail="target_required")
    if body.dest_kind not in DEST_KINDS:
        raise HTTPException(status_code=400, detail="bad_dest_kind")
    invite = body.invite.strip()
    if body.dest_kind.startswith("prv_") and not invite:
        raise HTTPException(status_code=400, detail="invite_required")
    if kind in IDS_REQUIRED_KINDS and not body.message_ids:
        raise HTTPException(status_code=400, detail="message_ids_required")
    if kind == "story" and not body.story_ids:
        raise HTTPException(status_code=400, detail="story_ids_required")
    reason = (body.reason or kind).strip().lower()[:80]
    if reason not in ALLOWED_REASONS:
        raise HTTPException(status_code=400, detail="bad_reason")
    if body.run_mode == "fixed" and int(body.fixed_count or 0) < 1:
        raise HTTPException(status_code=400, detail="fixed_count_required")
    payload = {
        "kind": kind,
        "target": body.target.strip(),
        "dest_kind": body.dest_kind,
        "invite": invite,
        "message_ids": body.message_ids,
        "reason": reason,
        "comment": (body.comment or "").strip()[:4000],
        "pool": body.pool,
        "run_mode": body.run_mode,
        "fixed_count": int(body.fixed_count or 0),
        "story_ids": body.story_ids,
    }
    job = await enqueue(
        "start_report", uid, payload, dedupe_key=report_dedupe_key(kind, payload)
    )
    return {"job": job}

@app.post("/api/v1/reports/stop")
async def stop_report(auth: dict = Depends(require_user), target_uid: int | None = None):
    uid = _uid(auth)
    _require_access(uid)
    ok = await reports.request_stop(uid, target_uid)
    if not ok:
        raise HTTPException(status_code=403, detail="forbidden")
    job = await enqueue("stop_report", uid, {"target_uid": int(target_uid or uid)})
    return {"ok": True, "job": job}

@app.get("/api/v1/jobs/{job_id}")
async def job_status(job_id: str, auth: dict = Depends(require_user)):
    uid = _uid(auth)
    job = await get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="not_found")
    owner = int(job.get("uid") or 0)
    if owner != uid and not access.is_admin(uid):
        raise HTTPException(status_code=403, detail="forbidden")
    return job

@app.get("/api/v1/jobs")
async def my_jobs(auth: dict = Depends(require_user)):
    uid = _uid(auth)
    return {"items": await list_user_jobs(uid)}

                                                               

class JoinBody(BaseModel):
    invite: str
    count: int = 10

@app.post("/api/v1/join-requests")
async def join_request(body: JoinBody, auth: dict = Depends(require_user)):
    uid = _uid(auth)
    _require_access(uid)
    if not access.has_panel_permission(uid, "join_request"):
        raise HTTPException(status_code=403, detail="no_permission")
    if not body.invite.strip():
        raise HTTPException(status_code=400, detail="invite_required")
    job = await enqueue(
        "join_request",
        uid,
        {"invite": body.invite.strip(), "count": max(1, min(500, int(body.count)))},
    )
    return {"job": job}

class SendPvBody(BaseModel):
    text: str
    pool: Literal["mine", "all"] = "mine"

@app.post("/api/v1/send-pv")
async def send_pv(body: SendPvBody, auth: dict = Depends(require_user)):
    uid = _uid(auth)
    _require_access(uid)
    if not body.text.strip():
        raise HTTPException(status_code=400, detail="text_required")
    if body.pool == "all" and not access.is_admin(uid):
        raise HTTPException(status_code=403, detail="pool_all_admin_only")
    job = await enqueue(
        "send_pv",
        uid,
        {"text": body.text.strip(), "pool": body.pool},
        dedupe_key=f"pv|{body.pool}|{body.text.strip()[:120]}",
    )
    return {"job": job}

class AiBody(BaseModel):
    target: str
    pool: Literal["mine", "all"] = "mine"

@app.post("/api/v1/ai/analyze")
async def ai_analyze(body: AiBody, auth: dict = Depends(require_user)):
    uid = _uid(auth)
    _require_access(uid)
    if not body.target.strip():
        raise HTTPException(status_code=400, detail="target_required")
    if body.pool == "all" and not access.is_admin(uid):
        raise HTTPException(status_code=403, detail="pool_all_admin_only")
    job = await enqueue(
        "ai_analyze",
        uid,
        {"target": body.target.strip(), "pool": body.pool},
        dedupe_key=f"ai|{body.pool}|{body.target.strip()}",
    )
    return {"job": job}

                                                               

@app.get("/api/v1/referral")
async def referral(auth: dict = Depends(require_user)):
    uid = _uid(auth)
    bot_uname = social.get_bot_username_setting()
    return social.referral_info(uid, bot_uname)

@app.get("/api/v1/partners")
async def partners(auth: dict = Depends(require_user)):
    uid = _uid(auth)
    _require_access(uid)
    return {
        "items": social.list_partners(uid),
        "requests": social.list_partner_requests(uid),
    }

class PartnerRequestBody(BaseModel):
    partner_user_id: int

@app.post("/api/v1/partners/request")
async def partner_request(body: PartnerRequestBody, auth: dict = Depends(require_user)):
    uid = _uid(auth)
    _require_access(uid)
    if not access.has_panel_permission(uid, "partners"):
        raise HTTPException(status_code=403, detail="no_permission")
    job = await enqueue(
        "partner_request",
        uid,
        {"partner_user_id": int(body.partner_user_id)},
    )
    return {"job": job}

                                                               

@app.get("/api/v1/admin/users")
async def admin_users(page: int = 0, auth: dict = Depends(require_user)):
    uid = _uid(auth)
    _require_admin(uid)
    page = max(0, int(page))
    size = 20
    total = SUBS_COL.count_documents({})
    cur = (
        SUBS_COL.find({}, {"_id": 0})
        .sort("user_id", 1)
        .skip(page * size)
        .limit(size)
    )
    items = []
    for rec in cur:
        exp = access.as_expiry_ts(rec.get("expires_at", 0))
        items.append(
            {
                "user_id": rec.get("user_id"),
                "expires_at": exp,
                "days_left": access.days_left(exp),
                "note": rec.get("note") or "",
                "max_accounts": int(rec.get("max_accounts") or 0),
            }
        )
    return {"total": total, "page": page, "items": items}

class AdminDaysBody(BaseModel):
    user_id: int
    days: int = Field(ge=0, le=3650)
    mode: Literal["extend", "set"] = "extend"

@app.post("/api/v1/admin/users/days")
async def admin_set_days(body: AdminDaysBody, auth: dict = Depends(require_user)):
    uid = _uid(auth)
    _require_admin(uid)
    job = await enqueue(
        "admin_set_days",
        uid,
        {
            "user_id": int(body.user_id),
            "days": int(body.days),
            "mode": body.mode,
        },
    )
    return {"job": job}

@app.delete("/api/v1/admin/users/{user_id}")
async def admin_del_user(user_id: int, auth: dict = Depends(require_user)):
    uid = _uid(auth)
    _require_admin(uid)
    job = await enqueue("admin_del_user", uid, {"user_id": int(user_id)})
    return {"job": job}

class BroadcastBody(BaseModel):
    text: str = Field(min_length=1, max_length=4000)

@app.post("/api/v1/admin/broadcast")
async def admin_broadcast(body: BroadcastBody, auth: dict = Depends(require_user)):
    uid = _uid(auth)
    _require_admin(uid)
    if not body.text.strip():
        raise HTTPException(status_code=400, detail="text_required")
    job = await enqueue("admin_broadcast", uid, {"text": body.text.strip()})
    return {"job": job}

@app.get("/api/v1/admin/proxies")
async def admin_proxies(auth: dict = Depends(require_user)):
    uid = _uid(auth)
    _require_admin(uid)
    doc = SETTINGS_COL.find_one({"key": "proxy_config"}) or {}
    items = []
    for p in doc.get("proxies") or []:
        if not isinstance(p, dict):
            continue
        items.append(
            {
                "id": p.get("id") or "",
                "type": p.get("type") or "socks5",
                "host": p.get("host") or "",
                "port": p.get("port"),
                "enabled": bool(p.get("enabled", True)),
                "fails": int(p.get("fails") or 0),
                "auth": bool(p.get("username") or p.get("secret")),
            }
        )
    return {
        "enabled": bool(doc.get("enabled", False)),
        "items": items,
        "count": len(items),
        "active": len([p for p in items if p["enabled"]]),
    }

class ProxyBody(BaseModel):
    line: str

@app.post("/api/v1/admin/proxies")
async def admin_add_proxy(body: ProxyBody, auth: dict = Depends(require_user)):
    uid = _uid(auth)
    _require_admin(uid)
    job = await enqueue("admin_add_proxy", uid, {"line": body.line.strip()})
    return {"job": job}

@app.get("/api/v1/admin/force-join")
async def admin_fj_get(auth: dict = Depends(require_user)):
    uid = _uid(auth)
    _require_admin(uid)
    doc = SETTINGS_COL.find_one({"key": "force_join"})
    val = (doc or {}).get("value")
    if not isinstance(val, dict):
        val = {"enabled": False, "channels": []}
    return {"value": val}

class ForceJoinBody(BaseModel):
    enabled: bool | None = None
    channels: list[Any] | None = None

@app.post("/api/v1/admin/force-join")
async def admin_fj_set(body: ForceJoinBody, auth: dict = Depends(require_user)):
    uid = _uid(auth)
    _require_admin(uid)
    job = await enqueue(
        "admin_force_join",
        uid,
        {"enabled": body.enabled, "channels": body.channels},
    )
    return {"job": job}

class MiniUrlBody(BaseModel):
    url: str

@app.get("/api/v1/admin/miniapp-url")
async def admin_mini_url_get(auth: dict = Depends(require_user)):
    _require_admin(_uid(auth))
    return {"url": social.get_miniapp_url()}

@app.post("/api/v1/admin/miniapp-url")
async def admin_mini_url_set(body: MiniUrlBody, auth: dict = Depends(require_user)):
    _require_admin(_uid(auth))
    url = social.set_miniapp_url(body.url)
    return {"url": url}

class ReportDelayBody(BaseModel):
    seconds: int = Field(ge=0, le=MAX_REPORT_DELAY_SECONDS)

@app.get("/api/v1/admin/report-delay")
async def admin_report_delay_get(auth: dict = Depends(require_user)):
    _require_admin(_uid(auth))
    return {"seconds": get_report_delay_seconds(SETTINGS_COL)}

@app.post("/api/v1/admin/report-delay")
async def admin_report_delay_set(body: ReportDelayBody, auth: dict = Depends(require_user)):
    _require_admin(_uid(auth))
    return {"seconds": set_report_delay_seconds(SETTINGS_COL, body.seconds)}

@app.get("/api/v1/admin/stats")
async def admin_stats(auth: dict = Depends(require_user)):
    uid = _uid(auth)
    _require_admin(uid)
    return {
        "admins": len(ADMIN_IDS),
        "subs": SUBS_COL.count_documents({}),
        "accounts": ACCOUNTS_COL.count_documents({}),
        "active_reports": len(await reports.list_active_reports(uid)),
        "server_time": int(time.time()),
    }

@app.get("/api/v1/health")
async def health():
    return {"ok": True, "ts": int(time.time())}

                                                               

if DIST.exists():
    assets = DIST / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

    def _spa_index_response():
        return FileResponse(
            DIST / "index.html",
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "Pragma": "no-cache",
            },
        )

    @app.get("/")
    async def spa_index():
        return _spa_index_response()

    DIST_ROOT = DIST.resolve()

    def _safe_dist_file(rel_path: str):
        if not rel_path or rel_path.startswith("/") or "\\" in rel_path:
            return None
        if any(part in ("", ".", "..") for part in rel_path.split("/")):
            return None
        try:
            candidate = (DIST_ROOT / rel_path).resolve()
        except (OSError, ValueError, RuntimeError):
            return None
        if candidate != DIST_ROOT and DIST_ROOT not in candidate.parents:
            return None
        return candidate if candidate.is_file() else None

    @app.get("/{full_path:path}")
    async def spa_fallback(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404)
        candidate = _safe_dist_file(full_path)
        if candidate is not None:
            if candidate.name == "index.html":
                return _spa_index_response()
            return FileResponse(
                candidate,
                headers={"Cache-Control": "public, max-age=31536000, immutable"},
            )
        return _spa_index_response()
