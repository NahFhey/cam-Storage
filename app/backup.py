"""Bounded backup archives. Validate and stage everything before replacing data."""
import sqlite3
import stat
import zipfile
from contextlib import closing
from pathlib import Path

from fastapi import HTTPException

import config
from app.drawings import STORED_NAME, drawing_path


def backup_sqlite(source, target):
    with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)


def export_archive(directory):
    snapshot = directory / 'cam_tracking.db'
    backup_sqlite(config.DATABASE_PATH, snapshot)
    archive = directory / 'cam_tracking_backup.zip'
    with closing(sqlite3.connect(snapshot)) as db, zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as out:
        out.write(snapshot, 'cam_tracking.db')
        for (name,) in db.execute('SELECT stored_name FROM cam_drawings'):
            path = drawing_path(name)
            if path.is_file():
                out.write(path, 'drawings/' + name)
    return archive


def stage_archive(upload, directory, inspect_database):
    """Reject traversal, links, duplicates, extra paths and bombs before any live write."""
    directory = Path(directory)
    (directory / 'drawings').mkdir()
    total = 0
    seen = set()
    try:
        with zipfile.ZipFile(upload) as archive:
            for member in archive.infolist():
                name = member.filename
                mode = member.external_attr >> 16
                if (name in seen or '\\' in name or '\x00' in member.orig_filename or name.startswith('/') or
                        '..' in name.split('/') or stat.S_ISLNK(mode)):
                    raise HTTPException(400, 'Invalid backup ZIP member path or duplicate')
                seen.add(name)
                if name == 'drawings/' and member.is_dir():
                    if member.file_size or stat.S_IFMT(mode) not in (0, stat.S_IFDIR):
                        raise HTTPException(400, 'Invalid drawings directory entry')
                    continue
                is_db = name == 'cam_tracking.db'
                if (not is_db and not (name.startswith('drawings/') and
                                       STORED_NAME.fullmatch(name[len('drawings/'):]))):
                    raise HTTPException(400, 'Unexpected backup ZIP member: ' + name)
                if member.is_dir() or (stat.S_IFMT(mode) not in (0, stat.S_IFREG)):
                    raise HTTPException(400, 'Backup ZIP members must be regular files')
                limit = config.MAX_DB_IMPORT_BYTES if is_db else config.MAX_DRAWING_BYTES
                total += member.file_size
                if member.file_size > limit or total > config.MAX_ZIP_IMPORT_BYTES:
                    raise HTTPException(400, 'Backup ZIP member exceeds size limit (database: 100 MB, drawings: 20 MB)')
            if 'cam_tracking.db' not in seen:
                raise HTTPException(400, 'Backup ZIP requires exactly one root cam_tracking.db')
            actual_total = 0
            for member in archive.infolist():
                if member.is_dir():
                    continue
                limit = (config.MAX_DB_IMPORT_BYTES if member.filename == 'cam_tracking.db'
                         else config.MAX_DRAWING_BYTES)
                actual = 0
                with archive.open(member) as src, open(directory / member.filename, 'wb') as dst:
                    while chunk := src.read(64 * 1024):
                        actual += len(chunk)
                        actual_total += len(chunk)
                        if actual > limit or actual_total > config.MAX_ZIP_IMPORT_BYTES:
                            raise HTTPException(400, 'Backup ZIP actual size exceeds limit')
                        dst.write(chunk)
                if actual != member.file_size:
                    raise HTTPException(400, 'Backup ZIP member size mismatch')
        return inspect_database(str(directory / 'cam_tracking.db'))
    except (zipfile.BadZipFile, RuntimeError, EOFError, OSError, NotImplementedError, ValueError) as exc:
        raise HTTPException(400, f'Invalid backup ZIP: {exc}') from exc


def drawing_counts():
    with closing(sqlite3.connect(config.DATABASE_PATH)) as db:
        names = [row[0] for row in db.execute('SELECT stored_name FROM cam_drawings')]
    missing = 0
    for name in names:
        try:
            missing += not drawing_path(name).is_file()
        except HTTPException:
            missing += 1
    return len(names) - missing, missing
