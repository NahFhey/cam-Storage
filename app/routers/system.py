"""Health, runtime configuration, CSV exports and database backup/restore."""
import logging
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path
from datetime import datetime

import aiosqlite
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.background import BackgroundTask

import config
from app.cache import cache
from app.backup import backup_sqlite, drawing_counts, export_archive, stage_archive
from app.drawings import drawings_dir
from app.deps import get_admin_user, get_current_user
from app.schemas import ConfigUpdate
from app.utils import csv_response, fetch_one
from database import get_config_value, get_db, migrate_database, reset_pool, set_config_value

logger = logging.getLogger(__name__)
router = APIRouter()

APP_VERSION = "2.0.0"
MAX_IMPORT_BYTES = config.MAX_DB_IMPORT_BYTES
REQUIRED_TABLES = {'jobs', 'cam_items', 'moves'}


@router.get("/health")
async def health_check(db: aiosqlite.Connection = Depends(get_db)):
    """Service status, database connectivity and disk space."""
    try:
        disk = shutil.disk_usage(os.path.dirname(os.path.abspath(config.DATABASE_PATH)))
        counts = await fetch_one(db, """
            SELECT (SELECT COUNT(*) FROM jobs) as jobs_count,
                   (SELECT COUNT(*) FROM cam_items) as cams_count,
                   (SELECT COUNT(*) FROM moves WHERE undone = 0) as moves_count""")
        gb = 1024 ** 3
        return {
            "status": "healthy",
            "timestamp": datetime.now().isoformat(),
            "database": {"status": "connected", **counts},
            "disk": {
                "free_gb": round(disk.free / gb, 2),
                "total_gb": round(disk.total / gb, 2),
                "used_percent": round((1 - disk.free / disk.total) * 100, 1)
            },
            "version": APP_VERSION
        }
    except Exception as e:
        logger.error(f"Health check failed: {e}")
        return JSONResponse({"status": "unhealthy"}, status_code=503)


# ========== Configuration ==========

async def _read_config(db) -> dict:
    auto_bump = await get_config_value('auto_bump_enabled', 'false', db=db)
    default_life = await get_config_value('default_material_life', str(config.DEFAULT_MATERIAL_LIFE), db=db)
    return {
        "auto_bump_enabled": auto_bump.lower() == 'true',
        "default_material_life": float(default_life),
        "demo_mode": config.DEMO_MODE
    }


@router.get("/api/config")
async def get_config(db: aiosqlite.Connection = Depends(get_db)):
    return await _read_config(db)


@router.patch("/api/config")
async def update_config(config_update: ConfigUpdate, db: aiosqlite.Connection = Depends(get_db),
                        admin_user: dict = Depends(get_admin_user)):
    if config.DEMO_MODE and config_update.default_material_life is not None:
        raise HTTPException(status_code=403, detail="Disabled in the demo")
    if config_update.auto_bump_enabled is not None:
        await set_config_value('auto_bump_enabled', 'true' if config_update.auto_bump_enabled else 'false', db=db)
    if config_update.default_material_life is not None:
        await set_config_value('default_material_life', str(config_update.default_material_life), db=db)
    await db.commit()
    return await _read_config(db)


# ========== CSV Exports ==========

@router.get("/api/export/jobs/csv")
async def export_jobs_csv(user: dict = Depends(get_current_user)):
    columns = ['id', 's_number', 'title', 'priority_level', 'created_at', 'notes']
    return csv_response(
        "jobs.csv", columns,
        f"SELECT {', '.join(columns)} FROM jobs ORDER BY s_number",
        lambda r: [r[c] for c in columns]
    )


@router.get("/api/export/cam-items/csv")
async def export_cam_items_csv(user: dict = Depends(get_current_user)):
    columns = ['s_number', 'set_no', 'cam_no', 'die_position', 'status_station', 'status_updated_at',
               'enter_die_steel', 'exit_die_steel', 'max_material_life', 'eol_cycles_expected',
               'created_at', 'notes']
    return csv_response(
        "cam_items.csv", columns,
        """SELECT j.s_number, c.set_no, c.cam_no, c.die_position, c.status_station, c.status_updated_at,
                  c.enter_die_steel, c.exit_die_steel, c.max_material_life, c.eol_cycles_expected,
                  c.created_at, c.notes
           FROM cam_items c JOIN jobs j ON c.job_id = j.id
           ORDER BY j.s_number, c.set_no, c.cam_no""",
        lambda r: [r[c] for c in columns]
    )


@router.get("/api/export/moves/csv")
async def export_moves_csv(user: dict = Depends(get_current_user)):
    columns = ['s_number', 'set_no', 'cam_no', 'from_station', 'to_station',
               'moved_at', 'operator', 'material_removed', 'notes', 'undone']
    return csv_response(
        "moves.csv", columns,
        """SELECT j.s_number, c.set_no, c.cam_no, m.from_station, m.to_station,
                  m.moved_at, m.operator, m.material_removed, m.notes, m.undone
           FROM moves m
           JOIN cam_items c ON m.cam_item_id = c.id
           JOIN jobs j ON c.job_id = j.id
           ORDER BY m.moved_at DESC, m.id DESC""",
        lambda r: [r[c] for c in columns]
    )


@router.get("/api/export/tool-lifespans/csv")
async def export_tool_lifespans_csv(user: dict = Depends(get_current_user)):
    columns = ['s_number', 'set_no', 'cam_no', 'lifespan_number', 'started_at', 'ended_at',
               'sharpen_count', 'total_material_removed', 'max_material_life', 'percent_used', 'status',
               'exclude_from_avg', 'early_refill_note']
    return csv_response(
        "tool_lifespans.csv", columns,
        """SELECT j.s_number, c.set_no, c.cam_no, tl.lifespan_number, tl.started_at, tl.ended_at,
                  tl.sharpen_count, tl.total_material_removed, tl.max_material_life, tl.exclude_from_avg,
                  CASE WHEN tl.max_material_life > 0
                       THEN ROUND((tl.total_material_removed / tl.max_material_life) * 100, 1)
                       ELSE 0 END as percent_used,
                  CASE WHEN tl.ended_at IS NULL THEN 'active' ELSE 'completed' END as status,
                  COALESCE(m.notes, '') AS early_refill_note
           FROM tool_lifespans tl
           JOIN cam_items c ON tl.cam_item_id = c.id
           JOIN jobs j ON c.job_id = j.id
           LEFT JOIN moves m ON (
               m.cam_item_id = tl.cam_item_id
               AND m.to_station = 'refill'
               AND m.notes LIKE 'Early refill:%'
               AND ABS(julianday(tl.ended_at) - julianday(m.moved_at)) * 86400 < 2
           )
           ORDER BY j.s_number, c.set_no, c.cam_no, tl.lifespan_number""",
        lambda r: [r[c] for c in columns]
    )


@router.get("/api/export/priority-changes/csv")
async def export_priority_changes_csv(admin_user: dict = Depends(get_admin_user)):
    columns = ['s_number', 'title', 'changed_by', 'old_priority', 'new_priority', 'reason', 'source', 'changed_at']
    return csv_response(
        "priority_changes.csv", columns,
        """SELECT j.s_number, j.title, pc.changed_by_username AS changed_by, pc.old_priority,
                  pc.new_priority, pc.reason, pc.source, pc.changed_at
           FROM priority_changes pc
           JOIN jobs j ON pc.job_id = j.id
           ORDER BY pc.changed_at DESC, pc.id DESC""",
        lambda r: [r[c] for c in columns]
    )


# ========== Database Backup / Restore ==========

@router.get("/api/export/database")
async def export_database(admin_user: dict = Depends(get_admin_user)):
    """Download a consistent SQLite snapshot with its referenced drawings."""
    if config.DEMO_MODE:
        raise HTTPException(status_code=403, detail="Disabled in the demo")
    directory = tempfile.mkdtemp(prefix='cam-export-')
    try:
        archive = export_archive(Path(directory))
        return FileResponse(archive, media_type='application/zip', filename='cam_tracking_backup.zip',
                            background=BackgroundTask(shutil.rmtree, directory))
    except Exception:
        shutil.rmtree(directory)
        raise


def _inspect_database(path: str) -> dict:
    """Validate an uploaded file is a CAM tracking database and count its rows."""
    try:
        conn = sqlite3.connect(path)
        try:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            missing = REQUIRED_TABLES - tables
            if missing:
                raise HTTPException(status_code=400,
                                    detail=f"Invalid database: missing required tables: {', '.join(sorted(missing))}")
            return {f"{t}_count": conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in REQUIRED_TABLES}
        finally:
            conn.close()
    except sqlite3.DatabaseError as e:
        raise HTTPException(status_code=400, detail=f"Invalid SQLite database file: {e}")


@router.post("/api/import/database")
async def import_database(file: UploadFile = File(...), admin_user: dict = Depends(get_admin_user)):
    """Restore a validated ZIP or a legacy bare SQLite database."""
    if config.DEMO_MODE:
        raise HTTPException(status_code=403, detail="Disabled in the demo")
    suffix = Path(file.filename or '').suffix.lower()
    if suffix not in {'.zip', '.db', '.sqlite', '.sqlite3'}:
        raise HTTPException(400, 'Invalid file type. Choose .zip, .db, .sqlite or .sqlite3')
    is_zip = suffix == '.zip'
    limit = config.MAX_ZIP_IMPORT_BYTES if is_zip else MAX_IMPORT_BYTES
    directory = drawings_dir()
    directory.parent.mkdir(parents=True, exist_ok=True)
    backup_path = None
    drawings_backup = None
    with tempfile.TemporaryDirectory(prefix='.cam-restore-', dir=directory.parent) as work:
        work = Path(work)
        upload = work / 'upload'
        try:
            size = 0
            with upload.open('wb') as target:
                while chunk := await file.read(64 * 1024):
                    size += len(chunk)
                    if size > limit:
                        raise HTTPException(413, f'File too large. Maximum size is {limit // (1024 * 1024)} MB')
                    target.write(chunk)
            if not size:
                raise HTTPException(400, 'Uploaded file is empty')
            if is_zip:
                counts = stage_archive(upload, work, _inspect_database)
                replacement = work / 'cam_tracking.db'
            else:
                counts = _inspect_database(str(upload))
                replacement = upload
            stamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
            backup_path = f'{config.DATABASE_PATH}.backup.{stamp}'
            backup_sqlite(config.DATABASE_PATH, backup_path)
            await reset_pool()
            # The old WAL must never be replayed onto the restored database.
            for sidecar in ('-wal', '-shm'):
                Path(str(config.DATABASE_PATH) + sidecar).unlink(missing_ok=True)
            swapped = False
            try:
                if is_zip and directory.exists():
                    drawings_backup = directory.with_name(directory.name + '.backup.' + stamp)
                    os.replace(directory, drawings_backup)
                if is_zip:
                    os.replace(work / 'drawings', directory)
                    swapped = True
                # shutil.move also supports a database on a different filesystem.
                shutil.move(str(replacement), config.DATABASE_PATH)
                migrate_database()
            except Exception:
                for sidecar in ('-wal', '-shm'):
                    Path(str(config.DATABASE_PATH) + sidecar).unlink(missing_ok=True)
                shutil.copy2(backup_path, config.DATABASE_PATH)
                if swapped:
                    shutil.rmtree(directory)  # Only the staged, validated archive directory.
                if drawings_backup:
                    os.replace(drawings_backup, directory)
                raise
            cache.invalidate()
            restored, missing = drawing_counts()
        except HTTPException:
            raise
        except Exception as exc:
            logger.exception('Database import failed')
            raise HTTPException(500, f'Import failed: {exc}') from exc
        finally:
            await file.close()
    return {'message': 'Database imported successfully', 'backup_created': backup_path,
            'drawings_restored': restored if is_zip else 0, 'drawings_missing': missing, **counts}


async def demo_admin(request: Request, db: aiosqlite.Connection = Depends(get_db)):
    if not config.DEMO_MODE:
        raise HTTPException(status_code=404, detail="Not found")
    return await get_admin_user(await get_current_user(request, db))


@router.get("/api/demo/tour-scenario")
async def tour_scenario(db: aiosqlite.Connection = Depends(get_db)):
    """Resolve the story from current sample data, before the visitor signs in."""
    if not config.DEMO_MODE:
        raise HTTPException(status_code=404, detail="Not found")
    replacement = await fetch_one(db, """
        SELECT c.id, c.job_id, c.set_no, c.cam_no, c.die_position AS cam_position,
               j.s_number,
               (SELECT a.id FROM cam_items a WHERE a.job_id = c.job_id
                AND a.set_no != c.set_no AND a.die_position = c.die_position
                AND a.status_station = 'active' ORDER BY a.id LIMIT 1) AS paired_cam_id
        FROM cam_items c JOIN jobs j ON j.id = c.job_id
        WHERE c.status_station = 'cabinet' AND c.die_position IS NOT NULL
        AND EXISTS (SELECT 1 FROM cam_items a WHERE a.job_id = c.job_id
                    AND a.set_no != c.set_no AND a.die_position = c.die_position
                    AND a.status_station = 'active') ORDER BY c.id LIMIT 1""")
    sharpening = None
    if replacement:
        sharpening = await fetch_one(db, """
            SELECT c.job_id, c.set_no, MIN(c.cam_no) AS cam_no, j.s_number
            FROM cam_items c JOIN jobs j ON j.id = c.job_id WHERE c.job_id != ?
            GROUP BY c.job_id, c.set_no
            HAVING SUM(c.status_station != 'sharpen') = 0
            ORDER BY c.job_id, c.set_no LIMIT 1""", (replacement['job_id'],))
    if not replacement or not sharpening:
        return {"available": False, "replacement": None, "sharpening_set": None}
    for item in (replacement, sharpening):
        item['display_id'] = f"{item['s_number']}-{item['set_no']}-{item['cam_no']}"
    async with db.execute('SELECT id FROM cam_items WHERE job_id = ? AND set_no = ? ORDER BY cam_no',
                          (sharpening['job_id'], sharpening['set_no'])) as cursor:
        sharpening['cam_ids'] = [row['id'] for row in await cursor.fetchall()]
    return {"available": True, "replacement": replacement, "sharpening_set": sharpening}


@router.post("/api/demo/reset")
async def reset_demo(admin: dict = Depends(demo_admin)):
    if not config.DEMO_MODE:
        raise HTTPException(status_code=404, detail="Not found")
    from seed_demo import seed_demo
    seed_demo(config.DATABASE_PATH)
    cache.invalidate()
    return {"success": True, "message": "Demo reset; sign in again"}
