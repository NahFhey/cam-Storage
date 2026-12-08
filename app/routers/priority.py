"""Hot list, Top 5 management and the priority-change audit log."""
import json
from datetime import datetime, timedelta, timezone
from typing import Optional

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException
from pydantic import TypeAdapter

import config
from app.cache import cache
from app.deps import get_admin_user
from app.schemas import PriorityModifier, Top5Update
from app.utils import fetch_all, fetch_one, record_priority_change
from business_logic import (PRIORITY_ALWAYS_WITH, PRIORITY_BOOST_RULES, PRIORITY_EMERGENCY_KEYS,
                            PRIORITY_MUTUALLY_EXCLUSIVE, calculate_priority,
                            generate_all_jobs_ranked, generate_hot_list)
from database import get_config_value, get_db, set_config_value

router = APIRouter(prefix="/api")

TOP5_SIZE = 5


_EMERGENCY_LABELS = {rule['label'] for rule in PRIORITY_BOOST_RULES
                     if rule['key'] in PRIORITY_EMERGENCY_KEYS}


def _score_breakdown_segments(breakdown, score):
    """The one home of the score formula shown to users.

    Returns [{'kind', 'text'}] segments for admin rows and public worked
    examples. Kinds: level, modifier, boost, emergency, op, score. The client
    colors each segment by kind; joining the texts gives the plain formula.
    """
    terms = [('level', f"{breakdown['level']} Priority Level"),
             ('modifier', f"{breakdown['modifier']} Top 5 Modifier")]
    terms.extend(('emergency' if boost['label'] in _EMERGENCY_LABELS else 'boost',
                  f'{boost["points"]} "{boost["label"]}"') for boost in breakdown['boosts'])
    segments = []
    for kind, text in terms:
        if segments:
            segments.append({'kind': 'op', 'text': ' + '})
        segments.append({'kind': kind, 'text': text})
    segments.append({'kind': 'op', 'text': ' = '})
    segments.append({'kind': 'score', 'text': str(score)})
    return segments


def _score_breakdown_text(segments):
    return ''.join(segment['text'] for segment in segments)


@router.get("/priority-rules")
async def get_priority_rules():
    """Public scoring reference, computed without reading or changing job data."""
    modifier_schema = TypeAdapter(PriorityModifier).json_schema()
    boosts_by_key = {rule['key']: rule for rule in PRIORITY_BOOST_RULES}
    # Both emergency rules must have the same boost to describe a single value.
    emergency_points, = {rule['points'] for rule in PRIORITY_BOOST_RULES
                         if rule['key'] in PRIORITY_EMERGENCY_KEYS}
    example_inputs = (
        ('Medium, one set ready', 'A Medium job has one complete set ready and no Top 5 Modifier.',
         dict(available_sets=1, refill_count=0, priority_level='medium', priority_modifier=0)),
        ('Low, Top 5 Modifier', 'A Low job has Top 5 Modifier 60 and one complete set ready.',
         dict(available_sets=1, refill_count=0, priority_level='low', priority_modifier=60)),
        ('Top, waiting on stock', 'A Top job has no sets ready and 3 tools in Refill.',
         dict(available_sets=0, refill_count=3, priority_level='top', priority_modifier=0)),
        ('Urgent, blocked position', 'An Urgent job has a blocked cam position: an emergency.',
         dict(available_sets=0, refill_count=0, priority_level='urgent',
              priority_modifier=0, has_blocked_position=True)),
    )
    examples = []
    for name, description, inputs in example_inputs:
        _, score, _, breakdown = calculate_priority(**inputs)
        segments = _score_breakdown_segments(breakdown, score)
        examples.append(dict(name=name, description=description, inputs=inputs,
                             score=score, breakdown=breakdown,
                             segments=segments, text=_score_breakdown_text(segments)))
    return {
        'levels': [{'key': key, 'label': config.PRIORITY_LABELS[key], 'points': points}
                   for key, points in sorted(config.PRIORITY_VALUES.items(), key=lambda item: item[1])],
        'modifier': {'min': modifier_schema['minimum'], 'max': modifier_schema['maximum']},
        'boosts': PRIORITY_BOOST_RULES,
        'mutually_exclusive': PRIORITY_MUTUALLY_EXCLUSIVE,
        'always_with': [{'key': key, 'with': other,
                         'points': boosts_by_key[key]['points'] + boosts_by_key[other]['points']}
                        for key, other in PRIORITY_ALWAYS_WITH],
        'emergency_keys': PRIORITY_EMERGENCY_KEYS,
        'emergency_points': emergency_points,
        'examples': examples,
    }


def _is_emergency(job):
    return job['all_in_sharpen'] or job['has_blocked_position']


async def _write_top5(db, stored):
    await set_config_value('top5_list', json.dumps(stored), db=db)


async def _read_or_seed_top5(db, ranked):
    """Read the admin list, seeding only a missing key (caller commits)."""
    value = await get_config_value('top5_list', db=db)
    if value is not None:
        return json.loads(value)
    stored = {
        'job_ids': [job['job_id'] for job in ranked if not _is_emergency(job)][:TOP5_SIZE],
        'set_by': None,
        'set_at': None,
    }
    await _write_top5(db, stored)
    return stored


def _top5_payload(ranked, stored):
    jobs = {job['job_id']: job for job in ranked}
    selected = [jobs[job_id] for job_id in stored['job_ids'] if job_id in jobs]
    candidate_fields = ('job_id', 's_number', 'title', 'priority_level',
                        'priority_modifier', 'priority_score')
    top5 = []
    for slot, job in enumerate(selected, 1):
        segments = _score_breakdown_segments(job['score_breakdown'], job['priority_score'])
        top5.append(dict(job, slot=slot, score_breakdown_segments=segments,
                         score_breakdown_text=_score_breakdown_text(segments)))
    return {
        'top5': top5,
        'candidates': [dict({key: job[key] for key in candidate_fields},
                            is_emergency=_is_emergency(job)) for job in ranked],
        'set_by': stored['set_by'],
        'set_at': stored['set_at'],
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
    """The admin's stored jobs in slot order, plus every ranked candidate."""
    try:
        # Serialize first-run seeding with saves so a GET cannot overwrite a save.
        await db.execute("BEGIN IMMEDIATE")
        ranked = await generate_all_jobs_ranked(db)
        stored = await _read_or_seed_top5(db, ranked)
        payload = _top5_payload(ranked, stored)
        await db.commit()
        return payload
    except Exception:
        await db.rollback()
        raise


@router.put("/top5")
async def set_top5(body: Top5Update, db: aiosqlite.Connection = Depends(get_db),
                   admin_user: dict = Depends(get_admin_user)):
    """Store row order and apply modifier changes in one audited transaction."""
    try:
        await db.execute("BEGIN IMMEDIATE")
        ranked = await generate_all_jobs_ranked(db)
        stored = await _read_or_seed_top5(db, ranked)
        row_ids = [row.job_id for row in body.rows]
        if len(set(row_ids)) != len(row_ids):
            raise HTTPException(status_code=400, detail="Duplicate job in Top 5")

        jobs = {job['job_id']: job for job in ranked}
        targets = {row.job_id: row.priority_modifier for row in body.rows}
        for job_id in targets:
            if job_id not in jobs:
                raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
        targets.update({job_id: 0 for job_id in stored['job_ids']
                        if job_id not in targets and job_id in jobs})

        changes = [dict(job_id=job_id, s_number=jobs[job_id]['s_number'],
                        old=jobs[job_id]['priority_modifier'], new=value)
                   for job_id, value in targets.items()
                   if jobs[job_id]['priority_modifier'] != value]
        reason = (body.reason or '').strip()
        if changes and not reason:
            raise HTTPException(status_code=400, detail="Reason is required when changing the Top 5 Modifier")
        for change in changes:
            await record_priority_change(db, change['job_id'], admin_user,
                                         str(change['old']), str(change['new']), reason,
                                         source='top5', kind='modifier')
        if changes or row_ids != stored['job_ids']:
            stored = {'job_ids': row_ids,
                      'set_by': admin_user.get('display_name') or admin_user['username'],
                      'set_at': datetime.now(timezone.utc).isoformat()}
            await _write_top5(db, stored)
        if changes:
            ranked = await generate_all_jobs_ranked(db)
        payload = _top5_payload(ranked, stored)
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    cache.invalidate()
    return {'success': True, 'changes': changes, 'top5': payload['top5'],
            'set_by': payload['set_by'], 'set_at': payload['set_at']}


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
