"""Deterministic shop data for the hosted demo; never used by production tests."""
import json
import hashlib
import secrets
import sqlite3
import struct
import uuid
import zlib
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from database import hash_pin
from app.drawings import CONTENT_TYPES, STORED_NAME, delete_drawing_file, drawings_dir

JOBS = [
    ('1793', 'Door reinforcement bracket', 'top'),
    ('1842', 'Seat rail mounting plate', 'urgent'),
    ('1906', 'Battery tray corner', 'high'),
    ('2017', 'Hinge support channel', 'medium'),
    ('2088', 'Crossmember end cap', 'low'),
    ('2140', 'Console support gusset', 'high'),
    ('2215', 'Wheelhouse attachment', 'medium'),
    ('2301', 'Latch striker plate', 'urgent'),
    ('2416', 'Roof rail connector', 'top'),
]
# Customer schedules that change the order among non-emergency jobs.
MODIFIERS = {
    '2017': (15, 'Prepare tooling for the next scheduled hinge run'),
    '2088': (60, 'Customer requested an earlier crossmember delivery'),
    '2215': (30, 'Bring the wheelhouse order forward for assembly'),
}
OPERATORS = ['Maya', 'Luis', 'Owen', 'Nina', 'Elena']
SHOP_TIMEZONE = ZoneInfo('America/New_York')


def _demo_png(label):
    """Small bitmap lettering keeps the sample drawing dependency-free."""
    glyphs = dict(zip('ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-', [
        '01110/10001/10001/11111/10001/10001/10001', '11110/10001/10001/11110/10001/10001/11110',
        '01111/10000/10000/10000/10000/10000/01111', '11110/10001/10001/10001/10001/10001/11110',
        '11111/10000/10000/11110/10000/10000/11111', '11111/10000/10000/11110/10000/10000/10000',
        '01111/10000/10000/10111/10001/10001/01111', '10001/10001/10001/11111/10001/10001/10001',
        '11111/00100/00100/00100/00100/00100/11111', '00111/00010/00010/00010/10010/10010/01100',
        '10001/10010/10100/11000/10100/10010/10001', '10000/10000/10000/10000/10000/10000/11111',
        '10001/11011/10101/10101/10001/10001/10001', '10001/11001/10101/10011/10001/10001/10001',
        '01110/10001/10001/10001/10001/10001/01110', '11110/10001/10001/11110/10000/10000/10000',
        '01110/10001/10001/10001/10101/10010/01101', '11110/10001/10001/11110/10100/10010/10001',
        '01111/10000/10000/01110/00001/00001/11110', '11111/00100/00100/00100/00100/00100/00100',
        '10001/10001/10001/10001/10001/10001/01110', '10001/10001/10001/10001/10001/01010/00100',
        '10001/10001/10001/10101/10101/10101/01010', '10001/10001/01010/00100/01010/10001/10001',
        '10001/10001/01010/00100/00100/00100/00100', '11111/00001/00010/00100/01000/10000/11111',
        '01110/10001/10011/10101/11001/10001/01110', '00100/01100/00100/00100/00100/00100/01110',
        '01110/10001/00001/00010/00100/01000/11111', '11110/00001/00001/01110/00001/00001/11110',
        '00010/00110/01010/10010/11111/00010/00010', '11111/10000/10000/11110/00001/00001/11110',
        '01110/10000/10000/11110/10001/10001/01110', '11111/00001/00010/00100/01000/01000/01000',
        '01110/10001/10001/01110/10001/10001/01110', '01110/10001/10001/01111/00001/00001/01110',
        '00000/00000/00000/11111/00000/00000/00000']))
    width, height = 620, 160
    pixels = bytearray(b'\xf5\xf5\xf5' * width * height)
    for line, text in enumerate(('Demo placeholder drawing', label)):
        for i, char in enumerate(text.upper()):
            for y, row in enumerate(glyphs.get(char, '00000/' * 6 + '00000').split('/')):
                for x, value in enumerate(row):
                    if value == '1':
                        for dy in range(3):
                            for dx in range(3):
                                offset = ((20 + line * 60 + y * 3 + dy) * width + 20 + i * 21 + x * 3 + dx) * 3
                                pixels[offset:offset+3] = b'\x20\x30\x40'
    def chunk(kind, data):
        return struct.pack('!I', len(data)) + kind + data + struct.pack('!I', zlib.crc32(kind + data))
    scan = b''.join(b'\0' + pixels[y*width*3:(y+1)*width*3] for y in range(height))
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('!2I5B', width, height, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(scan)) + chunk(b'IEND', b'')


def _demo_pdf(label):
    stream = f'BT /F1 20 Tf 40 160 Td (Demo placeholder drawing) Tj 0 -40 Td ({label}) Tj ET'.encode()
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 620 240] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
               b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
               f'<< /Length {len(stream)} >>\nstream\n'.encode() + stream + b'\nendstream']
    out, offsets = b'%PDF-1.4\n', [0]
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += f'{i} 0 obj\n'.encode() + obj + b'\nendobj\n'
    xref = len(out)
    out += b'xref\n0 6\n0000000000 65535 f \n' + b''.join(f'{offset:010d} 00000 n \n'.encode() for offset in offsets[1:])
    return out + f'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode()


def _seed_drawings(db, directory):
    tour = db.execute('''SELECT c.job_id, c.cam_no FROM cam_items c
        WHERE c.status_station='cabinet' AND EXISTS (SELECT 1 FROM cam_items a
        WHERE a.job_id=c.job_id AND a.set_no!=c.set_no AND a.die_position=c.die_position
        AND a.status_station='active') ORDER BY c.id LIMIT 1''').fetchone()
    positions = [(tour[0], tour[1], 'svg'), (2, 1, 'png'), (3, 1, 'pdf')]
    directory.mkdir(parents=True, exist_ok=True)
    for job, cam, kind in positions:
        number = db.execute('SELECT s_number FROM jobs WHERE id=?', (job,)).fetchone()[0]
        label = f'S{number} Cam {cam}'
        data = (_demo_png(label) if kind == 'png' else _demo_pdf(label) if kind == 'pdf' else
                f'<svg xmlns="http://www.w3.org/2000/svg" width="620" height="240" viewBox="0 0 620 240"><rect width="620" height="240" fill="#f5f5f5"/><path d="M40 160 L100 100 H400 L490 160 Z" fill="none" stroke="#203040" stroke-width="3"/><text x="30" y="40" font-size="24">Demo placeholder drawing</text><text x="30" y="75" font-size="20">{label}</text></svg>'.encode())
        name = f'{job}-{cam}-{uuid.uuid4().hex}.{kind}'
        (directory / name).write_bytes(data)
        db.execute('''INSERT INTO cam_drawings (job_id,cam_no,stored_name,original_filename,kind,
            content_type,size_bytes,sha256,uploaded_by_user_id) VALUES (?,?,?,?,?,?,?,?,1)''',
            (job, cam, name, f'{label}.{kind}', kind, CONTENT_TYPES[kind], len(data), hashlib.sha256(data).hexdigest()))


def _cam_history(cid, target):
    """Plan an older tool's whole history in working-day offsets."""
    period = 4 + cid % 5
    removal_mils = 14 + cid % 3
    capacity = 375 // removal_mils
    if target == 'refill':
        sharpenings = capacity
    elif cid == 1:
        sharpenings = 23  # This older tool earned its wear over months.
    elif cid % 7 == 0:
        sharpenings = capacity + 1 + cid % 4
    else:
        sharpenings = 5 + cid % 18

    history = [(0, 'cabinet', None)]
    active_day, life_sharpenings = 1, 0
    for _ in range(sharpenings):
        history.append((active_day, 'active', None))
        if life_sharpenings == capacity:
            # A replacement takes an extra shift before the next use.
            if cid % 4:
                history.append((active_day + period - 2, 'sharpen', None))
            history.append((active_day + period - 1, 'refill', None))
            history.append((active_day + period, 'cabinet', None))
            active_day += period + 1
            life_sharpenings = 0
            history.append((active_day, 'active', None))
        history.append((active_day + period - 2, 'sharpen', None))
        history.append((active_day + period - 1, 'cabinet', removal_mils / 1000))
        active_day += period
        life_sharpenings += 1

    if target != 'cabinet':
        history.append((active_day, 'active', None))
        if target == 'sharpen' or (target == 'refill' and cid % 4):
            history.append((active_day + period - 2, 'sharpen', None))
        if target == 'refill':
            history.append((active_day + period - 1, 'refill', None))
    return history


def seed_if_empty(path):
    with sqlite3.connect(path) as db:
        empty = db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0] == 0
    if empty:
        seed_demo(path)


def seed_demo(path, *, now=None):
    """Replace demo contents in one SQLite transaction, preserving the schema."""
    today = (now or datetime.now(timezone.utc)).astimezone(SHOP_TIMEZONE).date()
    directory = drawings_dir(path)
    old_files = {p.name for p in directory.iterdir() if STORED_NAME.fullmatch(p.name)} if directory.exists() else set()
    working_days = []

    def stamp(days_ago, hour=8, minute=0, saturday=False):
        # Use completed shifts, so even an early-morning reset has no future moves.
        day = working_days[-1] if working_days else today
        while len(working_days) <= days_ago:
            day -= timedelta(days=1)
            if day.weekday() < 5:
                working_days.append(day)
        day = working_days[days_ago]
        # A few Monday sharpening returns are finished on Saturday instead.
        if saturday and day.weekday() == 0:
            day -= timedelta(days=2)
        local = datetime.combine(day, time(hour, minute), tzinfo=SHOP_TIMEZONE)
        return local.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')

    try:
        with sqlite3.connect(path) as db:
            db.execute('PRAGMA foreign_keys = ON')
            db.execute('BEGIN IMMEDIATE')
            for table in ('cam_drawings', 'sessions', 'priority_changes', 'moves', 'tool_lifespans', 'cam_items', 'jobs', 'users', 'config'):
                db.execute(f'DELETE FROM {table}')
            # Stable IDs make tour links and resets repeatable.
            db.execute('DELETE FROM sqlite_sequence')
            db.executemany('INSERT INTO config (key, value) VALUES (?, ?)',
                           [('auto_bump_enabled', 'true'), ('default_material_life', '0.375'), ('default_operator', 'Demo visitor')])
            db.execute("INSERT INTO users (username, display_name, pin_hash, role) VALUES ('demo', 'Demo visitor', ?, 'admin')",
                       (hash_pin(secrets.token_hex(20)),))
            for i, name in enumerate(OPERATORS):
                db.execute('INSERT INTO users (username, display_name, pin_hash, role) VALUES (?, ?, ?, ?)',
                           (name.lower(), name, hash_pin(str(6100+i)), 'user'))
            job_ids = {}
            for j, (number, title, priority) in enumerate(JOBS):
                job = db.execute('INSERT INTO jobs (s_number, title, priority_level, created_at) VALUES (?, ?, ?, ?)',
                                 (number, title, priority, stamp(0))).lastrowid
                job_ids[number] = job
                db.execute("""INSERT INTO priority_changes
                    (job_id, changed_by_user_id, changed_by_username, old_priority, new_priority,
                     reason, source, kind, changed_at) VALUES (?, 1, 'demo', ?, ?, ?, 'all_jobs', 'level', ?)""",
                    (job, 'medium' if priority == 'low' else 'low', priority,
                     'Reviewed the production schedule', stamp(3)))
                if number in MODIFIERS:
                    modifier, reason = MODIFIERS[number]
                    db.execute('UPDATE jobs SET priority_modifier = ? WHERE id = ?', (modifier, job))
                    db.execute("""INSERT INTO priority_changes
                        (job_id, changed_by_user_id, changed_by_username, old_priority, new_priority,
                         reason, source, kind, changed_at) VALUES (?, 1, 'demo', '0', ?, ?, 'top5', 'modifier', ?)""",
                        (job, str(modifier), reason, stamp(1)))
                for set_no in range(1, 3 + j % 3):
                    for cam_no in range(1, 5 + j % 3):
                        die = 'upper' if cam_no % 2 else 'lower'
                        steel = 'enter' if cam_no % 4 in (1, 2) else 'exit'
                        cid = db.execute('''INSERT INTO cam_items
                            (job_id, set_no, cam_no, die_position, enter_die_steel, status_station, created_at, profile_params)
                            VALUES (?, ?, ?, ?, ?, 'cabinet', ?, ?)''',
                            (job, set_no, cam_no, die, steel, stamp(0), json.dumps({'length': 105+j*4, 'height': 32+cam_no*2, 'bevel_deg': 25+j*3}))).lastrowid
                        # A separate job supplies full Sharpen sets for the guided tour.
                        # The other jobs supply Cabinet/Active pairs at the same cam position.
                        # Other jobs have a complete active set and mostly cabinet stock,
                        # with one cam awaiting sharpening and one awaiting new steels.
                        if number == '2416':
                            # Every copy of cam position 1 needs new steels; none
                            # of this stopped job's tools can be sharpened yet.
                            target = 'refill' if cam_no == 1 else 'cabinet'
                        elif j == 1:
                            target = 'sharpen'
                        elif set_no == 1:
                            target = 'active'
                        elif set_no == 2 and cam_no == 1:
                            target = 'sharpen'
                        elif set_no == 2 and cam_no == 2:
                            target = 'refill'
                        else:
                            target = 'cabinet'
                        history = _cam_history(cid, target)
                        if target == 'active':
                            age = cid % (2 + cid % 5)
                        else:
                            age = cid % (2 if target == 'sharpen' else 4)
                        station, lifespan_number = 'new', 0
                        for step, (day, to, removal) in enumerate(history):
                            last_time = stamp(age + history[-1][0] - day,
                                              6 + (cid * 3 + step * 7) % 10,
                                              (cid * 7 + step * 13) % 60,
                                              saturday=station == 'sharpen' and to == 'cabinet' and cid % 11 == 0)
                            db.execute('''INSERT INTO moves (cam_item_id, from_station, to_station, moved_at, operator, material_removed)
                                          VALUES (?, ?, ?, ?, ?, ?)''',
                                       (cid, station, to, last_time, OPERATORS[(cid+day) % len(OPERATORS)], removal))
                            if station in ('new', 'refill'):
                                completed = [r[0] for r in db.execute('''SELECT total_material_removed FROM tool_lifespans
                                    WHERE cam_item_id = ? AND ended_at IS NOT NULL ORDER BY lifespan_number DESC LIMIT 3''', (cid,))]
                                expected_life = round((sum(completed) + .375 * (3 - len(completed))) / 3, 4)
                                lifespan_number += 1
                                db.execute('''INSERT INTO tool_lifespans
                                    (cam_item_id, lifespan_number, started_at, max_material_life) VALUES (?, ?, ?, ?)''',
                                           (cid, lifespan_number, last_time, expected_life))
                            if removal is not None:
                                db.execute('''UPDATE tool_lifespans SET total_material_removed = ROUND(total_material_removed + ?, 3),
                                    sharpen_count = sharpen_count + 1 WHERE cam_item_id = ? AND ended_at IS NULL''', (removal, cid))
                            if to == 'refill':
                                db.execute('UPDATE tool_lifespans SET ended_at = ? WHERE cam_item_id = ? AND ended_at IS NULL', (last_time, cid))
                            if station == 'new':
                                db.execute('UPDATE cam_items SET created_at = ? WHERE id = ?', (last_time, cid))
                            station = to
                        db.execute('UPDATE cam_items SET status_station = ?, status_updated_at = ? WHERE id = ?', (station, last_time, cid))
                db.execute('UPDATE jobs SET created_at = (SELECT MIN(created_at) FROM cam_items WHERE job_id = ?) WHERE id = ?', (job, job))
            db.execute("INSERT INTO config (key, value) VALUES ('top5_list', ?)",
                       (json.dumps({'job_ids': [job_ids[number] for number in (*MODIFIERS, '1793', '2301')],
                                    'set_by': 'Demo visitor',
                                    'set_at': (now or datetime.now(timezone.utc)).isoformat()}),))
            _seed_drawings(db, directory)
            retained = {row[0] for row in db.execute('SELECT stored_name FROM cam_drawings')}
    except Exception:
        # Rollback preserves old rows; remove only files created by this attempt.
        if directory.exists():
            for candidate in directory.iterdir():
                if STORED_NAME.fullmatch(candidate.name) and candidate.name not in old_files:
                    delete_drawing_file(candidate.name, directory)
        raise
    # The context manager has committed before any old drawing is removed.
    for name in old_files - retained:
        delete_drawing_file(name, directory)
