"""Hot list, Top 5 management and the priority-change audit log."""
from datetime import datetime, timedelta
from typing import Optional

import aiosqlite
from fastapi import APIRouter, Depends

from app.cache import cache
from app.deps import get_admin_user
from app.utils import fetch_all, fetch_one
from business_logic import generate_all_jobs_ranked, generate_hot_list
from database import get_db

router = APIRouter(prefix="/api")

TOP5_SIZE = 5


@router.get("/hot-list")
async def get_hot_list(db: aiosqlite.Connection = Depends(get_db)):
    """The priority hot list (cached for 30s)."""
    hot_list = cache.get("hot_list")
    if hot_list is None:
        hot_list = [
            {key: value for key, value in item.items()
             if key not in ('priority_modifier', 'score_breakdown')}
            for item in await generate_hot_list(db)
        ]
        cache.set("hot_list", hot_list)
    return hot_list


@router.get("/top5")
async def get_top5(db: aiosqlite.Connection = Depends(get_db), admin_user: dict = Depends(get_admin_user)):
    """The five highest-scoring jobs, followed by the rest of the hot list."""
    all_ranked = await generate_all_jobs_ranked(db)
    top5 = all_ranked[:TOP5_SIZE]
    top5_ids = {item['job_id'] for item in top5}
    return {
        "top5": top5,
        "remaining_hot_list": [item for item in await generate_hot_list(db)
                               if item['job_id'] not in top5_ids],
    }


@router.get("/priority-changes")
async def get_priority_changes(job_id: Optional[int] = None, limit: int = 50, skip: int = 0,
                               db: aiosqlite.Connection = Depends(get_db),
                               admin_user: dict = Depends(get_admin_user)):
    """Priority change audit log, optionally filtered by job."""
    where, params = ("WHERE pc.job_id = ?", [job_id]) if job_id is not None else ("", [])
    items = await fetch_all(
        db,
        f"""SELECT pc.id, pc.job_id, pc.changed_by_user_id, pc.changed_by_username,
                   pc.old_priority, pc.new_priority, pc.reason, pc.source, pc.kind, pc.changed_at,
                   j.s_number, j.title
            FROM priority_changes pc
            JOIN jobs j ON pc.job_id = j.id
            {where}
            ORDER BY pc.changed_at DESC, pc.id DESC
            LIMIT ? OFFSET ?""",
        params + [limit, skip]
    )
    total = (await fetch_one(db, f"SELECT COUNT(*) as total FROM priority_changes pc {where}", params))['total']
    return {"items": items, "total": total}


@router.get("/priority-changes/analytics")
async def get_priority_analytics(days: int = 30, db: aiosqlite.Connection = Depends(get_db),
                                 admin_user: dict = Depends(get_admin_user)):
    """Priority change trends, most-escalated jobs and transition counts."""
    cutoff = (datetime.now() - timedelta(days=days)).isoformat()
    params = (cutoff,)

    return {
        "period_days": days,
        "total_changes": (await fetch_one(
            db, "SELECT COUNT(*) as total FROM priority_changes WHERE changed_at >= ?", params))['total'],
        "daily_counts": await fetch_all(db, """
            SELECT DATE(changed_at) as day, COUNT(*) as count
            FROM priority_changes WHERE changed_at >= ?
            GROUP BY DATE(changed_at) ORDER BY day""", params),
        "most_changed_jobs": await fetch_all(db, """
            SELECT j.id, j.s_number, j.title, j.priority_level,
                   COUNT(*) as change_count,
                   COUNT(CASE WHEN pc.kind = 'level' AND pc.new_priority IN ('urgent', 'top') THEN 1 END) as escalation_count
            FROM priority_changes pc
            JOIN jobs j ON pc.job_id = j.id
            WHERE pc.changed_at >= ?
            GROUP BY pc.job_id
            ORDER BY escalation_count DESC, change_count DESC
            LIMIT 10""", params),
        "transitions": await fetch_all(db, """
            SELECT old_priority, new_priority, COUNT(*) as count
            FROM priority_changes WHERE changed_at >= ? AND kind = 'level'
            GROUP BY old_priority, new_priority ORDER BY count DESC""", params),
        "by_source": await fetch_all(db, """
            SELECT source, COUNT(*) as count
            FROM priority_changes WHERE changed_at >= ?
            GROUP BY source""", params),
    }
