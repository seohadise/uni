from __future__ import annotations

import hashlib
import json
import os
import time
import uuid

from ..db import redis, QUEUE_KEY

DEDUPE_TTL_SEC = 45
JOB_TTL_SEC = int(os.getenv("MINIAPP_JOB_TTL_SEC", "86400") or 86400)
PROCESSING_KEY = "miniapp:processing"
MAX_ATTEMPTS = int(os.getenv("MINIAPP_JOB_MAX_ATTEMPTS", "3") or 3)


async def enqueue(
    job_type: str,
    uid: int,
    payload: dict | None = None,
    *,
    dedupe_key: str | None = None,
) -> dict:
    payload = payload or {}
    job = {
        "id": str(uuid.uuid4()),
        "type": job_type,
        "uid": int(uid),
        "payload": payload,
        "created_at": int(time.time()),
        "status": "queued",
        "attempts": 0,
    }

    if dedupe_key:
        digest = hashlib.sha256(dedupe_key.encode("utf-8")).hexdigest()[:40]
        lock = f"miniapp:dedupe:{int(uid)}:{job_type}:{digest}"
        claimed = await redis.set(lock, job["id"], nx=True, ex=DEDUPE_TTL_SEC)
        if not claimed:
            owner_id = str(await redis.get(lock) or "")
            if owner_id and owner_id not in ("1", "pending", job["id"]):
                existing = await get_job(owner_id)
                if existing and existing.get("status") in ("queued", "running"):
                    return existing
            await redis.set(lock, job["id"], ex=DEDUPE_TTL_SEC)

    await redis.set(
        f"miniapp:job:{job['id']}",
        json.dumps(job, ensure_ascii=False),
        ex=JOB_TTL_SEC,
    )
    await redis.rpush(QUEUE_KEY, json.dumps(job, ensure_ascii=False))
    return job


async def get_job(job_id: str) -> dict | None:
    raw = await redis.get(f"miniapp:job:{job_id}")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


async def set_job_status(job_id: str, status: str, result: dict | None = None):
    job = await get_job(job_id) or {"id": job_id}
    job["status"] = status
    if result is not None:
        job["result"] = result
    job["updated_at"] = int(time.time())
    await redis.set(
        f"miniapp:job:{job_id}",
        json.dumps(job, ensure_ascii=False),
        ex=JOB_TTL_SEC,
    )
    return job


SCAN_JOB_CAP = 500


async def list_user_jobs(uid: int, limit: int = 20) -> list[dict]:
    out: list[dict] = []
    seen = 0
    async for key in redis.scan_iter(match="miniapp:job:*", count=100):
        seen += 1
        if seen > SCAN_JOB_CAP:
            break
        raw = await redis.get(key)
        if not raw:
            continue
        try:
            job = json.loads(raw)
        except Exception:
            continue
        if int(job.get("uid") or 0) != int(uid):
            continue
        out.append(job)
    out.sort(key=lambda j: int(j.get("created_at") or 0), reverse=True)
    return out[: max(1, int(limit))]
