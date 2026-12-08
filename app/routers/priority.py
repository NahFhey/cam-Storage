"""Hot list, Top 5 management and the priority-change audit log."""
from datetime import datetime, timedelta
from typing import Optional

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException

from app.cache import cache
from app.deps import get_admin_user
from app.schemas import Top5Update
from app.utils import fetch_all, fetch_one, record_priority_change
from business_logic import generate_all_jobs_ranked, generate_hot_list
from database import get_db

router = APIRouter(prefix="/api")

TOP5_SIZE = 5


def _top5_payload(ranked):
    eligible = [job for job in ranked
                if not (job['all_in_sharpen'] or job['has_blocked_position'])]
    candidate_fields = ('job_id', 's_number', 'title', 'priority_level',
                        'priority_modifier', 'priority_score')
    return {
        'top5': eligible[:TOP5_SIZE],
        'candidates': [{key: job[key] for key in candidate_fields} for job in eligible],
    }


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
    """The five highest-scoring non-emergency jobs and all eligible candidates."""
    return _top5_payload(await generate_all_jobs_ranked(db))


@router.put("/top5")
async def set_top5(body: Top5Update, db: aiosqlite.Connection = Depends(get_db),
                   admin_user: dict = Depends(get_admin_user)):
    """Apply the row modifiers and reset removed jobs in one audited transaction."""
    try:
        await db.execute("BEGIN IMMEDIATE")
        row_ids = [row.job_id for row in body.rows]
        if len(set(row_ids)) != len(row_ids) or set(row_ids) & set(body.removed):
            raise HTTPException(status_code=400, detail="Duplicate job in Top 5")

        ranked = await generate_all_jobs_ranked(db)
        jobs = {job['job_id']: job for job in ranked}
        targets = {row.job_id: row.priority_modifier for row in body.rows}
        targets.update({job_id: 0 for job_id in body.removed})
        for job_id in targets:
            if job_id not in jobs:
                raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
        eligible_ids = {job['job_id'] for job in _top5_payload(ranked)['candidates']}
        for job_id in row_ids:
            if job_id not in eligible_ids:
                raise HTTPException(status_code=400, detail=(
                    f"S{jobs[job_id]['s_number']} is a stopped line and cannot be in the Top 5"))

        changes = [dict(job_id=job_id, s_number=jobs[job_id]['s_number'],
                        old=jobs[job_id]['priority_modifier'], new=value)
                   for job_id, value in targets.items()
                   if jobs[job_id]['priority_modifier'] != value]
        reason = (body.reason or '').strip()
        if changes and not reason:
            raise HTTPException(status_code=400, detail="Reason is required when changing the priority modifier")
        for change in changes:
            await record_priority_change(db, change['job_id'], admin_user,
                                         str(change['old']), str(change['new']), reason,
                                         source='top5', kind='modifier')
        top5 = _top5_payload(await generate_all_jobs_ranked(db))['top5']
        displaced_by = [{'job_id': job['job_id'], 's_number': job['s_number']}
                        for job in top5 if job['job_id'] not in row_ids]
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    cache.invalidate()
    return {'success': True, 'changes': changes, 'top5': top5, 'displaced_by': displaced_by}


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
