"""Admin drawing uploads and public, content-typed drawing reads."""
import hashlib
import os
import tempfile
import uuid

import aiosqlite
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

import config
from app.deps import get_admin_user
from app.drawings import (CONTENT_TYPES, SVG_CSP, content_disposition, delete_drawing_file,
                          drawing_info, drawing_path, drawings_dir, sanitize_filename, sniff_kind)
from app.utils import fetch_all, fetch_one, require_one
from database import get_db

router = APIRouter(prefix='/api')


@router.get('/jobs/{job_id}/drawings')
async def list_drawings(job_id: int, db: aiosqlite.Connection = Depends(get_db)):
    await require_one(db, 'SELECT id FROM jobs WHERE id = ?', (job_id,), 'Job not found')
    return [drawing_info(row) for row in await fetch_all(
        db, 'SELECT * FROM cam_drawings WHERE job_id = ? ORDER BY cam_no', (job_id,))]


@router.put('/jobs/{job_id}/drawings/{cam_no}')
async def upload_drawing(job_id: int, cam_no: int, file: UploadFile = File(...),
                         db: aiosqlite.Connection = Depends(get_db), admin=Depends(get_admin_user)):
    if config.DEMO_MODE:
        raise HTTPException(status_code=403, detail="Drawing uploads are disabled in the demo")
    await require_one(db, 'SELECT id FROM cam_items WHERE job_id = ? AND cam_no = ?',
                      (job_id, cam_no), 'Job or cam position not found')
    directory = drawings_dir()
    directory.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix='.upload-', dir=directory)
    new_path = None
    committed = False
    try:
        size = 0
        digest = hashlib.sha256()
        with os.fdopen(fd, 'wb') as target:
            while chunk := await file.read(64 * 1024):
                size += len(chunk)
                if size > config.MAX_DRAWING_BYTES:
                    raise HTTPException(413, 'Drawing too large. Maximum size is 20 MB')
                digest.update(chunk)
                target.write(chunk)
        if not size:
            raise HTTPException(400, 'Drawing file is empty')
        filename = sanitize_filename(file.filename)
        with open(temp_name, 'rb') as source:
            kind = sniff_kind(source.read(config.MAX_DRAWING_BYTES), filename)
        stored_name = f'{job_id}-{cam_no}-{uuid.uuid4().hex}.{kind if kind != "other" else "bin"}'
        new_path = drawing_path(stored_name)
        os.replace(temp_name, new_path)
        # Serialize replacements so each committed predecessor is deleted exactly once.
        await db.execute('BEGIN IMMEDIATE')
        old = await fetch_one(db, 'SELECT stored_name FROM cam_drawings WHERE job_id = ? AND cam_no = ?', (job_id, cam_no))
        await db.execute('''INSERT INTO cam_drawings
            (job_id, cam_no, stored_name, original_filename, kind, content_type, size_bytes, sha256, uploaded_by_user_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(job_id, cam_no) DO UPDATE SET stored_name=excluded.stored_name,
            original_filename=excluded.original_filename, kind=excluded.kind, content_type=excluded.content_type,
            size_bytes=excluded.size_bytes, sha256=excluded.sha256,
            uploaded_by_user_id=excluded.uploaded_by_user_id, uploaded_at=CURRENT_TIMESTAMP''',
            (job_id, cam_no, stored_name, filename, kind, CONTENT_TYPES[kind], size, digest.hexdigest(), admin['user_id']))
        await db.commit()
        committed = True
        if old:
            delete_drawing_file(old['stored_name'])
        return drawing_info(await fetch_one(db, 'SELECT * FROM cam_drawings WHERE job_id = ? AND cam_no = ?', (job_id, cam_no)))
    except Exception:
        if not committed:
            await db.rollback()
        raise
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
        if new_path and not committed:
            new_path.unlink(missing_ok=True)
        await file.close()


@router.get('/drawings/{drawing_id}/file')
async def serve_drawing(drawing_id: int, db: aiosqlite.Connection = Depends(get_db)):
    row = await require_one(db, 'SELECT * FROM cam_drawings WHERE id = ?', (drawing_id,), 'Drawing not found')
    path = drawing_path(row['stored_name'])
    if not path.is_file():
        raise HTTPException(404, 'Drawing file missing')
    headers = {'X-Content-Type-Options': 'nosniff',
               'Content-Disposition': content_disposition(row['kind'], row['original_filename'])}
    if row['kind'] == 'svg':
        headers['Content-Security-Policy'] = SVG_CSP
    return FileResponse(path, media_type=CONTENT_TYPES[row['kind']], headers=headers)
