from __future__ import annotations

import json

from ..db import redis
from .access import is_admin

async def list_active_reports(viewer_uid: int) -> list[dict]:
    viewer_uid = int(viewer_uid)
    found: dict[int, dict] = {}
    try:
        async for key in redis.scan_iter(match="report_active:*"):
            try:
                owner = int(str(key).split(":")[-1])
            except Exception:
                continue
            if not is_admin(viewer_uid) and owner != viewer_uid:
                continue
            stats = {}
            raw = await redis.get(f"report_stats:{owner}")
            if raw:
                try:
                    stats = json.loads(raw)
                except Exception:
                    stats = {}
            found[owner] = {
                "uid": owner,
                "active": True,
                "mode": stats.get("mode") or stats.get("kind") or "",
                "target": stats.get("target") or "",
                "ok": int(stats.get("ok") or stats.get("success") or 0),
                "fail": int(stats.get("fail") or stats.get("failed") or 0),
                "total": int(
                    stats.get("total_accounts") or stats.get("total") or 0
                ),
                "accounts": int(
                    stats.get("total_accounts") or stats.get("accounts") or 0
                ),
                "run_mode": stats.get("run_mode") or "",
                "started_at": stats.get("started_at"),
            }
    except Exception:
        pass
    return list(found.values())

async def get_my_report(uid: int) -> dict | None:
    uid = int(uid)
    active = await redis.get(f"report_active:{uid}")
    if not active:
        return None
    stats = {}
    raw = await redis.get(f"report_stats:{uid}")
    if raw:
        try:
            stats = json.loads(raw)
        except Exception:
            stats = {}
    return {
        "uid": uid,
        "active": True,
        "mode": stats.get("mode") or stats.get("kind") or "",
        "target": stats.get("target") or "",
        "ok": int(stats.get("ok") or stats.get("success") or 0),
        "fail": int(stats.get("fail") or stats.get("failed") or 0),
        "total": int(stats.get("total_accounts") or stats.get("total") or 0),
        "accounts": int(stats.get("total_accounts") or stats.get("accounts") or 0),
        "run_mode": stats.get("run_mode") or "",
        "started_at": stats.get("started_at"),
    }

async def request_stop(uid: int, target_uid: int | None = None) -> bool:
    uid = int(uid)
    owner = int(target_uid or uid)
    if owner != uid and not is_admin(uid):
        return False
    await redis.set(f"stop:{owner}", "1", ex=3600)
    return True
